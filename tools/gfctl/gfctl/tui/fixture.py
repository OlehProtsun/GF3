"""Operator interaction with the *explicit disposable fixture* core; never real services."""
from __future__ import annotations

from dataclasses import dataclass
from uuid import uuid4

from gfctl.contracts import digest
from gfctl.core.engine import Engine, FixtureAdapter
from gfctl.core.lab import Blocked, Recovery

from .lab import LabAdapter
from .model import Row, View, phase_label, recovery_view, rows, safe, truth


@dataclass(frozen=True)
class Prepared:
    document: dict

    @property
    def key(self):
        return self.document["id"]

    @property
    def target(self):
        t=self.document["target"]
        return f"{t['host_id']}/{t['instance']}/{t['component']}:{t['state']}"

    @property
    def phrase(self):
        return f"LAB {self.target} {self.key}"


class FixtureConsoleAdapter(LabAdapter):
    """Client of Engine. Every operation still passes the core approval and durable journal."""
    mode="LAB FIXTURE"
    fixture_only=True

    def __init__(self, provider, engine):
        if type(engine) is not Engine or type(engine.adapter) is not FixtureAdapter:
            raise ValueError("interactive writes require an isolated FixtureAdapter; no server or service adapter is accepted")
        super().__init__(provider)
        self.engine=engine
        self.plan=None
        self.attached=None
        self.error=""
        self.records=[]
        self.entries=[]
        self.page_id="dashboard"
        self.last_request=None
        self.release_facts=None

    def observation_time(self):
        # Never relabel a captured release readback as freshly observed merely
        # because an unrelated, cheaper host StatusSnapshot has refreshed.
        return (self.release_facts.get("observed_at") if self.release_facts is not None
                else super().observation_time())

    def refresh(self):
        super().refresh()
        if self.snapshot and self.host!=self.engine.marker["host_id"]:
            self.state,self.snapshot="Denied",{}
        if self.page_id in ("history","success","failure","logs","progress") and self.snapshot:
            try:
                self.records=list(self.engine.history())
                self.entries=self.engine.events(self.attached) if self.attached else []
            except Exception:
                self.records,self.entries=[],[]
                self.error="Lab journal unavailable; inspect with rescue. No operation was repeated."

    def select(self,name):
        self.page_id=name
        if name in ("history","success","failure","logs","progress","rollback","deploy"):
            self.refresh()
        self.release_facts=None
        if name in ("failure","progress","rollback","deploy") and self.snapshot:
            # Snapshot the explicitly selected release on navigation, not on every UI tick.
            if name=="progress" and (not self.attached or not self.entries or
                    (self.entries[0].get("result") or {}).get("action")!="deploy"):
                return
            from gfctl.adapters.release_cli import ReleaseAdapter
            try:
                opts={}
                if name=="failure":
                    head=next((x for x in reversed(self.records) if x.get("phase") in ("recovery","failed-no-effect")
                         and (self.attached is None or x.get("operation_id")==self.attached)),None)
                    if head is None:
                        return
                    events=self.engine.events(head["operation_id"])
                    first=(events[0].get("result") or {}) if events else {}
                    if first.get("action")!="deploy":
                        return
                    opts=dict(operation_id=head["operation_id"],operation_target=first.get("target"))
                elif name=="progress":
                    opts=dict(operation_id=self.attached,operation_target=(self.entries[0].get("result") or {}).get("target"))
                observer=ReleaseAdapter(self.engine.root)
                raw=observer.inspect_release(**opts)
                if name=="rollback" and raw.get("stage_state")=="attested" and not raw.get("rehearsal_copy"):
                    # This finite, independent stage read supplies the actual rehearsed
                    # regular copy; never substitute it for the operation's sealed final.
                    try:
                        raw={**raw,"rehearsal_copy":observer.stage_status().get("rehearsal_copy")}
                    except (Blocked,OSError,ValueError):
                        pass
                if raw.get("stage_state") not in ("not-prepared",):
                    self.release_facts=raw
            except (Blocked,OSError,ValueError):
                self.release_facts=None

    def request_plan(self,verb="deploy",target=None):
        self.error=""
        if not self.snapshot or self.host!=self.engine.marker["host_id"] or self.state in ("Disconnected","Denied","Stale"):
            self.error="No current verified lab identity. Refresh and recheck."
            return None
        if verb not in ("app-start","app-stop","app-restart"):
            self.error="No qualified interactive fixture executor for this operation."
            return None
        try:
            self.plan=Prepared(self.engine.make_plan(verb))
        except (Blocked,OSError,ValueError):
            self.error="Lab plan blocked or fixture unavailable. No action was submitted."
            self.plan=None
        return self.plan

    def reason(self,phrase):
        p=self.plan
        if not p:
            return "No active plan"
        if not self.snapshot or self.host!=p.document["host_id"] or self.state in ("Disconnected","Denied","Stale"):
            return "Source unverified or stale; replan."
        if phrase!=p.phrase:
            return "Enter the exact environment, target and plan ID"
        try:
            self.engine.check_plan(p.document)
        except (Blocked,ValueError,OSError):
            return "Lab state unavailable; replan."
        return ""

    def apply(self,phrase):
        self.error=self.reason(phrase)
        if self.error:
            return None
        document=self.plan.document
        self.plan=None  # never silently resend a failed, unknown, consumed or stale request
        self.last_request=uuid4().hex
        try:
            outcome=self.engine.apply(document,request_id=self.last_request,consent_digest=digest(document))
        except Recovery:
            self.error="Recovery required; inspect request "+self.last_request+". Do not replay."
            return None
        except (Blocked,OSError,ValueError):
            self.error="Lab action blocked. Inspect request "+self.last_request+" before preparing any new plan."
            return None
        self.attached=outcome["operation_id"]
        return self.attached

    def page(self,name,*,log_source="All",query="",**opts):
        if not self.snapshot:
            return super().page(name,**opts)
        release=self.release_facts
        if release is not None and name=="rollback":
            final=release.get("final_copy") or {}
            regular=release.get("rehearsal_copy") or {}
            return View("Isolated release / actual checkpoint evidence",rows(
                ("schema","Active schema",safe(release.get("active_schema"))),
                ("compat","Prior image works",truth(release.get("previous_image_compatible_with_active_schema")),"Qualification must match the observed active schema."),
                ("image","Image rollback","BLOCKED" if not release.get("rollback_image_allowed") else "Qualified"),
                ("point","Pre-release point",safe(final.get("id")),safe(final.get("kind"))+" / "+safe(final.get("state"))),
                ("regular","Routine DR source",safe(regular.get("id")),safe(regular.get("kind"))+" / "+safe(regular.get("state"))),
                ("writes","Past writes possible",truth(release.get("historical_writes_possible"))),
                ("old-db","Old DB replacement","BLOCKED / never automatic")),"Read-only release evidence; no recovery action is implied.")
        if release is not None and name=="failure":
            # The outer journal already proved this exact operation failed. A pending
            # inner intent is shown separately; it is not proof of the point of failure.
            return recovery_view(release, "Failed lab operation / "+safe(release.get("stage_state")))
        if release is not None and name=="progress":
            done=set(release.get("completed_phases",()))
            return View("Captured release / "+safe(self.attached),tuple(Row("phase-"+p,phase_label(p),
                    "COMMITTED" if p in done else "INTENT" if p==release.get("intent_phase") else
                    "Unknown" if not release.get("journal_verified") else "Not committed","Core phase: "+p)
                    for p in release.get("phase_order",())),
                    "R reads the latest release proof; automatic host sampling does not redo backup verification.")
        if release is not None and name=="deploy":
            return View("Actual release evidence / "+safe(release.get("stage_state")),rows(
                ("phase","Last proven phase",safe(release.get("actual_phase"))),
                ("schema","Observed schema",safe(release.get("active_schema"))),
                ("coverage","Evidence quality",safe(release.get("evidence_quality"))),
                ("health","Current write access",truth(release.get("current_writes_allowed")))),
                "Read-only status. No release plan or mutation is initiated.")
        if name=="server":
            src=super().page(name,**opts)
            return View("Isolated lab application fixture / host power unavailable",rows(
                ("app-start","Start app fixture","Prepare plan only"),("app-stop","Stop app fixture","Prepare plan only"),
                ("app-restart","Restart app fixture","Prepare plan only"),
                ("host-power","Host reboot/shutdown","BLOCKED | no host adapter or verified external recovery"))+src.rows,
                "Enter a fixture application row to inspect a time-limited plan. No host service is controlled.")
        if name=="confirm":
            p=self.plan
            if not p:
                return View("No active lab plan",(),"Return to Server management to prepare a fixture plan.")
            doc=p.document
            return View(doc["action"]+" / explicit disposable lab",rows(
                ("env","Host / environment",doc["host_id"]+" / "+doc["environment"]),("target","Exact target",p.target),
                ("identity","Plan identity",p.key,"Content digest: "+digest(doc)),
                ("effect","Consequence","Only the local app fixture changes state. No system service or host power action."),
                ("time","Downtime","Unknown; this is not a real service measurement"),
                ("return","Prior fixture state",safe(doc["current"].get("app"))),
                ("copy","Recovery checkpoint","Not applicable: this action changes only the app fixture; no backup created."),
                ("expires","Plan expires",doc["expires_at"])), "Exact confirmation: "+p.phrase)
        if name=="history":
            return View("Durable lab journal / operation heads",tuple(
                Row(x["operation_id"],x["operation_id"][:10],safe(x["phase"]),
                    "Operation "+x["operation_id"]+" / "+safe(x.get("checkpoint"))) for x in reversed(self.records)),
                self.error or "Enter an operation to inspect its committed checkpoints.")
        if name in ("success","failure"):
            ok=name=="success"
            event=next((x for x in reversed(self.records) if x["phase"] in
                (("succeeded","reconciled") if ok else ("recovery","failed-no-effect"))),None)
            if not event:
                return View("No matching verified result",(),"No lab journal evidence is not a pass.")
            res=event.get("result") or {}
            return View("Recorded operation "+event["operation_id"],rows(
                ("phase","Phase",safe(event["phase"])),("cp","Checkpoint",safe(event.get("checkpoint"))),
                ("src","Result source",safe(res.get("source"))),("op","Action",safe(res.get("action"))),
                ("duration","Duration (s)",safe(res.get("duration_seconds"))),("down","Downtime (s)",safe(res.get("downtime_seconds"))),
                ("write","Writes",safe(event.get("writes"))),("health","Health",safe(res.get("health")))),
                "Only values actually recorded by the executor are shown.")
        if name=="progress":
            return View("Operation "+(self.attached or "not attached"),tuple(
                Row("event-"+str(x["seq"]),f"Event {x['seq']}",safe(x["phase"]),
                    safe(x.get("checkpoint"))+" / "+safe(x.get("timestamp"))) for x in self.entries),
                self.error or "History opens an operation by ID. Detaching closes only this observer.")
        if name=="logs" and log_source in ("All","jobs"):
            return View("Local evidence / jobs only",tuple(
                Row(x["operation_id"],safe(x.get("timestamp")),safe(x["phase"]),
                    x["operation_id"]+" / "+safe(x.get("checkpoint"))) for x in self.records
                    if query.lower() in f"{x['operation_id']} {x['phase']} {x.get('checkpoint','')}".lower()),
                "Only job head events supplied by the durable lab journal. Other process log providers are not attached.")
        return super().page(name,**opts)
