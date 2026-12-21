"""Installed socket client, intentionally separate from FixtureConsoleAdapter and DemoAdapter."""
from dataclasses import dataclass
from datetime import datetime, timezone
import re
import time
from uuid import uuid4
from gfctl.contracts import digest, utc, validate
from gfctl.core.lab import Blocked,Dependency,Recovery
from .lab import LabAdapter
from .model import Row, View, rows, safe
from .postboot import boot_view, dashboard_boot_rows, guard_view

@dataclass(frozen=True)
class Review:
    document:dict
    @property
    def phrase(self):
        d=self.document; t=d["target"]
        return f"LAB {d['host_id']}/{t['component']} {d['id']}"

class InstalledConsoleAdapter(LabAdapter):
    mode="LAB SERVICE"
    installed_console=True
    job=None
    def __init__(self,call):
        super().__init__(lambda:call("snapshot"))
        self.call=call
        self.actions={}; self.plan=None; self.attached=None; self.job=None
        self.records=[];self.entries=[];self.cursor=0;self.subject=None
        self.error="";self.page_id="dashboard";self.last_request=None;self.copy_ids=[]
        self.latest=None;self.remote_ids=[];self._cap_until=0;self._cap_host=None

    def select(self,name):
        self.page_id=name

    def refresh(self):
        super().refresh()
        if not self.snapshot:
            self._cap_until=0;self.plan=None;self.actions={};self.records=[];self.entries=[];self.latest=None;self.subject=None;self.cursor=0;self.copy_ids=[];self.remote_ids=[]
            self.error="Service disconnected or identity unknown. No fixture fallback. Inspect the same request after reconnect."
            return
        if "collector_state" in self.snapshot and self.page_id in ("dashboard","monitor","database","containers","diagnostics","settings","postboot","guard"):
            self.actions={};self._cap_until=0;self.plan=None;self.error=""
            return  # These read-only pages never enumerate/verify mutation backends per viewer.
        try:
            if self.host!=self._cap_host or time.monotonic()>=self._cap_until:
                cap=self.call("capabilities")
                if cap.get("source")!="installed-service" or cap["host_id"]!=self.host:
                    raise Blocked("mismatched service capability source")
                self.actions={k:v.get("available") is True for k,v in cap["actions"].items()}
                self._cap_host,self._cap_until=self.host,time.monotonic()+5
            if self.error.startswith(("Service disconnected","Capabilities or journal unavailable")):self.error=""
            if self.page_id in ("history","progress","success","failure","logs"):
                self.records=self.call("ops")
                if self.attached and self.subject!=self.attached:
                    self.cursor=0;self.entries=[];self.subject=self.attached
                if self.attached and self.page_id in ("progress","success","failure"):
                    page=self.call("page",{"id":self.attached,"cursor":self.cursor,"limit":20})
                    if page.get("gap"):
                        self.error="Journal cursor gap; rereading from the verified beginning."
                        self.entries=[]
                    self.entries=(self.entries+page["events"])[-120:]
                    self.cursor=page["next_cursor"];self.latest=page
                if not self.attached:self.entries=[];self.cursor=0;self.subject=None;self.latest=None
            if self.page_id=="backups" and (self.actions.get("offsite-verify") or self.actions.get("offsite-restore")):
                inventory=self.call("offsite-status")
                values=inventory.get("selected_backup_ids",[]) if isinstance(inventory,dict) else []
                if isinstance(inventory,dict) and inventory.get("selected_backup_id"):values=[*values,inventory["selected_backup_id"]]
                self.remote_ids=[x for x in values if isinstance(x,str) and re.fullmatch("gf-[a-f0-9]{32}",x)][:20]
            if self.page_id=="backups" and (self.actions.get("restore") or self.actions.get("offsite-upload")):
                copies=self.call("backup-list").get("copies",[])
                keys=(copies.keys() if isinstance(copies,dict) else
                      (x.get("id") if isinstance(x,dict) else x for x in copies))
                self.copy_ids=[x for x in keys if isinstance(x,str) and re.fullmatch("gf-[a-f0-9]{32}",x)][:20]
        except (Blocked,Dependency,OSError,RuntimeError,ValueError,TypeError,KeyError):
            self._cap_until=0;self.actions={};self.copy_ids=[];self.remote_ids=[];self.plan=None;self.latest=None;self.state="Disconnected"
            self.error="Capabilities or journal unavailable. No action was resubmitted."

    def selection(self,row):
        if not isinstance(row,str): return None,None
        action,_,sel=row.partition(":")
        if action in ("offsite-verify","offsite-restore"):
            return (action,sel) if sel in self.remote_ids or sel in self.copy_ids else (None,None)
        if action in ("restore","offsite-upload"):
            return (action,sel) if sel in self.copy_ids else (None,None)
        from gfctl.adapters.installed_release import ACTIONS
        return (action,None) if action in ("app-start","app-stop","app-restart","observe-health","backup",*ACTIONS) and not sel else (None,None)

    def can_plan(self,row):
        a,_=self.selection(row)
        return bool(a and self.actions.get(a) and self.snapshot and self.state not in ("Disconnected","Denied","Stale"))

    def request_plan(self,row):
        self.plan=None; self.error=""
        a,sel=self.selection(row)
        if not self.can_plan(row):
            self.error="No qualified installed capability for this selection.";return None
        try:
            doc=validate(self.call("plan",{"action":a,**({"backup_id":sel} if sel else {})}))
            if doc["kind"]!="OperationPlan" or doc["environment"]!="lab" or doc["host_id"]!=self.host or doc["action"]!=a:
                raise Blocked("wrong plan identity")
            self.plan=Review(doc);return self.plan
        except (Blocked,Dependency,OSError,RuntimeError,ValueError):
            self.error="Service refused the plan; source, role or current state is not eligible."
            return None

    def reason(self,phrase):
        p=self.plan
        if not p:return "No active installed plan"
        d=p.document
        if (not self.snapshot or self.host!=d["host_id"] or self.state in ("Disconnected","Denied","Stale")
            or not self.actions.get(d["action"]) or not utc(d["timestamp"])<=datetime.now(timezone.utc)<utc(d["expires_at"])):
            return "Source or plan stale; review again."
        return "" if phrase==p.phrase else "Enter the exact environment, target and plan ID"

    def recovery_release(self):
        from gfctl.adapters.installed_release import ACTIONS
        if not self.attached or self.subject!=self.attached or not self.latest or self.latest.get("state")!="RECOVERY_REQUIRED":
            return False
        # A lost apply acknowledgement leaves a request ID, not the canonical operation ID.
        # Reading the bounded ops list alone also silently loses jobs older than its head limit.
        op=self.latest.get("operation_id")
        return bool(op and any(e.get("operation_id")==op and (e.get("result") or {}).get("action") in ACTIONS
                               for e in (*self.entries,*self.records)))
    def recheck(self):
        if not self.recovery_release():return
        try:
            view=self.call("recheck-release",{"id":self.attached});self.refresh()
            if view.get("state")=="RECOVERY_REQUIRED":
                self.error="The outcome is still unverified. No change was repeated. Do not restore an older database."
            elif view.get("state") in ("RECONCILED","FAILED_NO_EFFECT"):
                self.error=""
        except (Blocked,Dependency,OSError,RuntimeError,ValueError):
            self.error="No new independent release proof. No operation was repeated."

    def apply(self,phrase):
        self.error=self.reason(phrase)
        if self.error:return None
        doc=self.plan.document;self.plan=None;self.last_request=uuid4().hex;self.attached=self.last_request
        try:
            result=self.call("apply",{"plan":doc,"request_id":self.last_request,"confirm":digest(doc)})
            self.attached=result["operation_id"];return self.attached
        except (Blocked,Dependency,OSError,RuntimeError,ValueError,KeyError):
            self.error="Submission outcome unknown or blocked. Inspect request "+self.last_request+"; no automatic replay."
            return None

    def page(self,name,**opts):
        if name=="postboot":return boot_view(self.snapshot)
        if name=="guard":return guard_view(self.snapshot)
        if name=="dashboard":
            view=super().page(name,**opts)
            return View(view.subtitle,dashboard_boot_rows(self.snapshot)+view.rows,
                        "B: Post-reboot checks / G: Guard details. Opening either view only reads the shared cache.")
        if name=="confirm" and self.plan:
            p=self.plan;d=p.document;t=d["target"]
            extras=tuple(Row(key,label,safe((", ".join(t[key]) or "None") if key=="pending" else t[key],128),"Exact value from the reviewed server plan.") for key,label in (("from_release","From revision"),("release","To revision"),("platform_digest","Target platform manifest"),("schema_sha256","Target database schema"),("risk","Migration class"),("pending","Pending migrations"),("volume_id","Enrolled volume"),("ci_run_id","Qualification run"),("qualification_lane","Evidence (LAB is not a release)")) if key in t)
            return View("Installed LAB / review exact plan",rows(
                ("action","Operation",d["action"]),("target","Target",f"{d['host_id']} / {t['component']}"),
                ("change","Intended state",safe(t.get("state"))),("basis","Observed state",safe(d["current"].get("app"))),
                ("effect","Consequence",safe(d["risks"][0],120)),("recover","Recovery",safe(d["policy"].get("rollback"),120)),
                ("digest","Plan digest",digest(d)),("expires","Expires",d["expires_at"]))+extras,"Exact confirmation: "+p.phrase)
        if name=="server":
            items=tuple(Row(k,n,"Available / plan first" if self.can_plan(k) else "Unavailable",
                  "Only the installed service may authorize execution.")
                for k,n in (("app-start","Start GF"),("app-stop","Stop GF"),("app-restart","Restart GF"),
                            ("observe-health","Observe 125 seconds"),("power-on","External power on")))
            return View("Installed disposable guest / server capabilities",items+super().page(name,**opts).rows,
                        self.error or "Actual guest service, never a fixture. Review a plan before any change.")
        if name=="deploy":
            choices=(("release-rehearse","Rehearse on private copy"),("deploy","Deploy signed next release"),("rollback","Image-only rollback; preserve current data"),
                     ("maintenance-on","Enter maintenance; stop writer"),("maintenance-off","Leave maintenance; resume writer"))
            return View("Installed release controller",tuple(Row(k,n,"Review plan" if self.can_plan(k) else "Unavailable","Exact target, schema and consent required.") for k,n in choices),
                        self.error or "No automatic deploy or database rollback. Select an operation to see its exact target.")
        if name=="backups":
            items=[Row("backup","Capture backup","Available / plan first" if self.can_plan("backup") else "Unavailable","Installed data only.")]
            for key in self.copy_ids:
                for a,label in (("restore","Restore to new volume"),("offsite-upload","Upload sealed copy")):
                    sel=a+":"+key
                    items.append(Row(sel,label,"Available" if self.can_plan(sel) else "Unavailable",key))
            for key in dict.fromkeys(self.copy_ids+self.remote_ids):
                for a,label in (("offsite-verify","Verify remote copy"),("offsite-restore","Restore remote copy")):
                    sel=a+":"+key
                    items.append(Row(sel,label,"Available" if self.can_plan(sel) else "Unavailable",key))
            return View("Installed backup and restore capabilities",tuple(items),self.error or "No automatic test data is created.")
        if name=="history":
            return View("Durable operation heads",tuple(Row(e["operation_id"],e["operation_id"][:10],safe(e["phase"]),
                        safe(e.get("checkpoint"))) for e in reversed(self.records)),self.error or "Enter to attach; leaving does not cancel the job.")
        if name in ("progress","failure","success"):
            entries=tuple(Row("e"+str(e["seq"]),"Event "+str(e["seq"]),safe(e["phase"]),
                              safe(e["checkpoint"])+" / "+safe(e["timestamp"])) for e in self.entries)
            state=(self.latest or {}).get("state")
            summary=rows(("state","Verified job state",state)) if state and self.subject==self.attached else ()
            if state=="RECOVERY_REQUIRED":
                summary+=rows(("writes","Write boundary","Writes may have resumed" if any(e.get("writes")=="may_resume" for e in self.entries) else "Not independently resolved",
                               "Do not repeat the change or restore an older database. Recheck inspects the exact job."))
            return View("Installed job / "+safe(self.attached),summary+entries or (rows(("awaiting","Request",safe(self.attached),"Awaiting the first verified event page; no outcome assumed.")) if self.attached else ()),
                        self.error or "Last 120 observed events shown. CLI supports any verified cursor.")
        if name=="logs":
            return View("Installed journal checkpoints",tuple(Row(e["operation_id"],e["operation_id"][:10],safe(e["phase"]),
                        safe(e.get("checkpoint"))) for e in self.records),self.error or "These are job records, not container logs.")
        view=super().page(name,**opts)
        subtitle=("Shared measurements / "+self.state if name=="monitor" and "collector_state" in self.snapshot else view.subtitle)
        return View(subtitle,view.rows,"Only installed guest evidence is shown. Missing collectors remain unavailable; no fixture results.")
