"""Installed socket client, intentionally separate from FixtureConsoleAdapter and DemoAdapter."""
from dataclasses import dataclass
from datetime import datetime, timezone
import re
import time
from uuid import uuid4
from gfctl.cli.storage import StorageEvidenceBlocked
from gfctl.contracts import IDENT, digest, utc, validate
from gfctl.core.lab import Blocked,Dependency,Recovery
from gfctl.core.op_pages import valid_id
from gfctl.core.log_evidence import HOSTS, PERIOD as LOG_PERIOD, checked_checkpoints
from .lab import LabAdapter
from .installed_logs import view as log_view
from .model import Row, View, rows, safe
from .postboot import boot_view, dashboard_boot_rows, guard_view
from .storage import StorageSession, quantity, epoch_display, items as storage_items, object_ids as storage_object_ids

ATTACHMENT_SOURCE_MISMATCH="Selected operation belongs to a different installed source. Inspect it there."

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
        self.detached_operation=None;self.attachment_host=None
        self.records=[];self.entries=[];self.cursor=0;self.subject=None
        self.error="";self.page_id="dashboard";self.last_request=None;self.copy_ids=[]
        self.latest=None;self.remote_ids=[];self._cap_until=0;self._cap_host=None
        self.storage=StorageSession()
        self.storage_request=None
        self._log_host=None;self._log_next=0;self._log_checkpoints=None

    def select(self,name):
        self.page_id=name

    def _clear_attachment_view(self):
        self.entries=[];self.cursor=0;self.subject=None;self.latest=None
        self.storage.result=None

    def _attachment_source(self):
        # The display label is sanitized/truncated; bind to the exact wire identity.
        host=self.snapshot.get("host_id")
        return host if isinstance(host,str) and IDENT.fullmatch(host) else None

    def attach_exact(self,key):
        try:valid_id(key)
        except Blocked:
            self.error="Select an exact operation in History."
            return False
        source=self._attachment_source()
        if source is None:
            self.error="Installed source unavailable. Inspect the same operation after reconnect."
            return False
        self.attached=key;self.detached_operation=None;self.attachment_host=source
        self._clear_attachment_view()
        self.error=""
        return True

    def toggle_attachment(self):
        source=self._attachment_source()
        if self.attached is not None:
            if self.attachment_host is None:self.attachment_host=source
            self.detached_operation,self.attached=self.attached,None
        elif self.detached_operation is None:
            self.error="No exact operation selected. Select an operation in History."
            return False
        elif source is not None and source!=self.attachment_host:
            self.error=ATTACHMENT_SOURCE_MISMATCH
            return False
        else:self.attached,self.detached_operation=self.detached_operation,None
        self._clear_attachment_view()
        if source is not None:self.error=""
        return True

    def _check_attachment_page(self,page):
        op=page["operation_id"]
        events=page["events"]
        if op is not None:
            valid_id(op)
        # A request alias can resolve to the canonical operation only through its
        # own journal event on first read; later cursor reads must stay bound.
        old=(self.latest or {}).get("operation_id")
        if (any(event.get("operation_id")!=op for event in events)
            or (old is not None and op!=old)
            or (op is None and events)
            or (op is not None and op!=self.attached and op!=old
                and not any(event.get("request_id")==self.attached for event in events))):
            self._clear_attachment_view()
            raise Blocked("journal page does not match the exact attachment")

    def refresh(self):
        super().refresh()
        if not self.snapshot:
            self._log_host=None;self._log_next=0;self._log_checkpoints=None
            self._cap_until=0;self.plan=None;self.actions={};self.records=[];self.entries=[];self.latest=None;self.subject=None;self.cursor=0;self.copy_ids=[];self.remote_ids=[]
            self.storage.reset()
            self.error="Service disconnected or identity unknown. No fixture fallback. Inspect the same request after reconnect."
            return
        if self.page_id=="storage":
            try:
                self.storage.refresh(self.call,self.host)
            except (Blocked,Dependency,OSError,RuntimeError,ValueError,TypeError,KeyError):
                self.storage.reset()
                self.error="Installed Storage is unavailable. No action was started or repeated."
            return
        if self.page_id=="logs":
            self.actions={};self._cap_until=0;self.plan=None
            source=self._attachment_source()
            if source!=self._log_host:
                self._log_host=source;self._log_next=0;self._log_checkpoints=None
            now=time.monotonic()
            if source in HOSTS and now>=self._log_next:
                self._log_next=now+LOG_PERIOD;self._log_checkpoints=None
                try:
                    doc=self.call("log-checkpoints")
                    checked_checkpoints(doc,source)
                    self._log_checkpoints=doc
                except (Blocked,Dependency,Recovery,OSError,RuntimeError,ValueError,TypeError,KeyError,RecursionError):
                    pass  # An older or unavailable service never falls back to raw ops.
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
            if self.page_id in ("history","progress","success","failure"):
                self.records=self.call("ops")
                reading_attachment=self.attached and self.page_id in ("progress","success","failure")
                if reading_attachment:
                    source=self._attachment_source()
                    if source is None or (self.attachment_host is not None and source!=self.attachment_host):
                        self._clear_attachment_view()
                        self.error=ATTACHMENT_SOURCE_MISMATCH
                        return
                    self.attachment_host=source
                    if self.error==ATTACHMENT_SOURCE_MISMATCH:self.error=""
                if self.attached and self.subject!=self.attached:
                    self.cursor=0;self.entries=[];self.subject=self.attached
                if reading_attachment:
                    page=self.call("page",{"id":self.attached,"cursor":self.cursor,"limit":20})
                    self._check_attachment_page(page)
                    if page.get("gap"):
                        self.error="Journal cursor gap; rereading from the verified beginning."
                        self.entries=[]
                    self.entries=(self.entries+page["events"])[-120:]
                    self.cursor=page["next_cursor"];self.latest=page
                    op=self.storage_job_id()
                    if op:
                        try:
                            result=self.call("storage-result",{"id":op})
                            if (isinstance(result,dict) and result.get("schema_version")==1
                                    and result.get("operation_id")==op and result.get("host_id")==self.host
                                    and result.get("environment")=="lab"):
                                self.storage.result=result
                        except (Blocked,Dependency,OSError,RuntimeError,ValueError,TypeError,KeyError):
                            self.storage.result=None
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

    def storage_key_available(self,key):
        # A cold collector can set UI status Disconnected/Stale even when the
        # fixed installed socket has returned an authenticated LAB snapshot.
        # Read-only analysis is safe in that case; approval remains fail-closed.
        if not self.snapshot or self.state=="Denied":return False
        if key=="cleanup-selected":return self.can_plan(key)
        if key=="scan-start":return self.storage.scan.get("state")!="running"
        if key=="scan-cancel":return self.storage.scan.get("state")=="running"
        if key=="storage-select":return bool(storage_object_ids(self.storage.scan))
        return True

    def storage_action(self,key):
        if not self.snapshot or self.state=="Denied":
            self.error="No verified installed identity; Storage action blocked."
            return ""
        try:
            self.error=""
            return self.storage.choose(key,self.call,self.host)
        except (Blocked,Dependency,OSError,RuntimeError,ValueError,TypeError,KeyError):
            self.error="Installed Storage action was blocked or unverified. It was not repeated."
            return ""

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
        if row=="cleanup-selected":
            return bool(self.storage.ready() and self.snapshot and self.state not in ("Disconnected","Denied","Stale"))
        a,_=self.selection(row)
        return bool(a and self.actions.get(a) and self.snapshot and self.state not in ("Disconnected","Denied","Stale"))

    def request_plan(self,row):
        self.plan=None; self.error=""
        if row=="cleanup-selected":
            if self.can_plan(row):
                try:
                    self.plan=Review(self.storage.review(self.call,self.host))
                    self.actions["cleanup"]=True
                    return self.plan
                except StorageEvidenceBlocked as e:
                    # Only the sealed, fixed vocabulary from the installed wire is displayed.
                    self.error=str(e)
                    return None
                except (Blocked,Dependency,OSError,RuntimeError,ValueError,TypeError,KeyError):
                    pass
            self.error="Cleanup plan unavailable. Recheck the scan, exact selection and installed role."
            return None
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

    def storage_job_id(self):
        if not (self.latest and self.subject==self.attached):
            return None
        op=self.latest.get("operation_id")
        if not isinstance(op,str) or not re.fullmatch(r"[a-f0-9]{32}",op):
            return None
        if any(e.get("operation_id")==op and (e.get("result") or {}).get("action")=="cleanup"
               for e in (*self.entries,*self.records)):
            return op
        if self.storage_request and self.latest.get("request_id")==self.storage_request:
            return op
        return None

    def cancel_storage_job(self):
        op=self.storage_job_id()
        if not op or self.latest.get("terminal") is True:
            return ""
        try:
            receipt=self.call("storage-cancel",{"id":op})
            if (not isinstance(receipt,dict) or receipt.get("schema_version")!=1 or receipt.get("kind")!="StorageCancel"
                    or receipt.get("id")!=op or receipt.get("state")!="cancellation-requested"):
                raise Blocked("Cancellation did not match the same operation")
            self.refresh()
            return "Cancellation requested. Already removed objects cannot be returned by cancellation."
        except (Blocked,Dependency,OSError,RuntimeError,ValueError,TypeError,KeyError):
            self.error="Cancellation could not be verified. Inspect the same job; do not reapply."
            return ""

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
        doc=self.plan.document;self.plan=None;self.last_request=uuid4().hex
        if not self.attach_exact(self.last_request):return None
        if doc["action"]=="cleanup":
            self.storage_request=self.last_request
            self.storage.selection.clear()
            self.storage.result=None
        try:
            result=self.call("apply",{"plan":doc,"request_id":self.last_request,"confirm":digest(doc)})
            if not self.attach_exact(result["operation_id"]):raise Blocked("unverified operation identity")
            return self.attached
        except (Blocked,Dependency,OSError,RuntimeError,ValueError,KeyError):
            self.error="Submission outcome unknown or blocked. Inspect request "+self.last_request+"; no automatic replay."
            return None

    def page(self,name,**opts):
        if name=="storage":return self.storage.page()
        if name=="postboot":return boot_view(self.snapshot)
        if name=="guard":return guard_view(self.snapshot)
        if name=="dashboard":
            view=super().page(name,**opts)
            return View(view.subtitle,dashboard_boot_rows(self.snapshot)+view.rows,
                        "B: Post-reboot checks / G: Guard details. Opening either view only reads the shared cache.")
        if name=="confirm" and self.plan:
            p=self.plan;d=p.document;t=d["target"]
            extras=tuple(Row(key,label,safe((", ".join(t[key]) or "None") if key=="pending" else t[key],128),"Exact value from the reviewed server plan.") for key,label in (("from_release","From revision"),("release","To revision"),("platform_digest","Target platform manifest"),("schema_sha256","Target database schema"),("risk","Migration class"),("pending","Pending migrations"),("volume_id","Enrolled volume"),("ci_run_id","Qualification run"),("qualification_lane","Evidence (LAB is not a release)")) if key in t)
            if d["action"]=="cleanup":
                extras+=tuple(Row("cleanup-object-"+str(i),safe(obj.get("label",obj.get("id")),32),
                    quantity(obj.get("allocated_bytes"))+" / "+safe(obj.get("id"),42),
                    "Created "+epoch_display(obj.get("created_epoch"))+"; expired "+epoch_display(obj.get("expires_epoch"))+
                    ". "+safe(obj.get("reason"),94)+" / "+
                    ("Reproducible" if obj.get("recoverable") is True else "Recovery not promised"))
                    for i,obj in enumerate(storage_items(t,"objects",bound=16)))
                extras+=rows(("cleanup-estimate","Estimated recovery",quantity(t.get("estimated_bytes")),
                    "Projected blocks, not newly free space. Already removed objects cannot be restored by cancelling."),
                    ("cleanup-fs","Filesystem",safe(t.get("filesystem"),40)),
                    ("cleanup-actor","Bound operator",safe(d["consent"].get("actor"),48)),
                    ("cleanup-scope","Scope",str(len(t.get("ids",[])))+" explicitly selected / nothing else",
                     "Protected, separate-review and unknown objects not selected are left untouched."))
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
            if self.attached is None and self.detached_operation is not None:
                return View("Installed job / detached",rows(("detached","Exact detached request or operation",
                            safe(self.detached_operation),"T reattaches to this identity only.")),
                            self.error or "No result is inferred while detached. No change was resubmitted.")
            entries=tuple(Row("e"+str(e["seq"]),"Event "+str(e["seq"]),safe(e["phase"]),
                              safe(e["checkpoint"])+" / "+safe(e["timestamp"])) for e in self.entries)
            state=(self.latest or {}).get("state")
            summary=rows(("state","Verified job state",state)) if state and self.subject==self.attached else ()
            if self.storage_job_id():
                result=self.storage.result or {}
                summary+=rows(("storage-forecast","Estimated recovery",quantity(result.get("estimated_bytes"))),
                    ("storage-actual","Observed free-space change",quantity(result.get("free_delta_bytes"),delta=True),
                     "The same filesystem was measured before and after; unrelated writes can affect the observation."),
                    ("storage-inodes","Observed free-inode change",safe(result.get("inode_delta"))),
                    ("storage-cancel-help","Stop remaining cleanup","Press U; already removed files remain removed."))
                for i,entry in enumerate(storage_items(result,"objects",bound=16)):
                    summary+=rows(("storage-result-"+str(i),safe(entry.get("id"),44),
                                   safe(entry.get("state"),36),safe(entry.get("reason"),100)))
            if state=="RECOVERY_REQUIRED":
                summary+=rows(("writes","Write boundary","Writes may have resumed" if any(e.get("writes")=="may_resume" for e in self.entries) else "Not independently resolved",
                               "Do not repeat the change or restore an older database. Recheck inspects the exact job."))
            return View("Installed job / "+safe(self.attached),summary+entries or (rows(("awaiting","Request",safe(self.attached),"Awaiting the first verified event page; no outcome assumed.")) if self.attached else ()),
                        self.error or "Last 120 observed events shown. CLI supports any verified cursor.")
        if name=="logs":
            return log_view(self.snapshot,self._log_checkpoints,**opts)
        view=super().page(name,**opts)
        subtitle=("Shared measurements / "+self.state if name=="monitor" and "collector_state" in self.snapshot else view.subtitle)
        return View(subtitle,view.rows,"Only installed guest evidence is shown. Missing collectors remain unavailable; no fixture results.")
