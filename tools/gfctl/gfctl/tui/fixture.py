"""Operator interaction with the *explicit disposable fixture* core; never real services."""
from __future__ import annotations

from dataclasses import dataclass
from uuid import uuid4

from gfctl.contracts import digest
from gfctl.core.engine import Engine, FixtureAdapter
from gfctl.core.lab import Blocked, Recovery

from .lab import LabAdapter
from .model import Row, View, rows, safe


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
        if name in ("history","success","failure","logs","progress"):
            self.refresh()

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
                ("env","Environment",doc["environment"]),("target","Exact target",p.target),
                ("effect","Consequence","Only the local app fixture changes state. No system service or host power action."),
                ("time","Downtime","Unknown; this is not a real service measurement"),
                ("return","Return point","Prior fixture state "+safe(doc["current"].get("app"))+"; no DB restore."),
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
