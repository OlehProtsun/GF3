"""Read-only presentation data and an isolated, deterministic in-memory simulator.

This module deliberately has no filesystem, network, process, SQL or adapter imports.
The demo clock advances only when tick() is called. A view never prepares a plan.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from gfctl.core.release_sequence import RELEASE_PHASES, completed_trace, project_release
from .evidence import DemoLedger


PAGES = {
    "dashboard": "Dashboard", "server": "Server management", "containers": "Containers",
    "database": "Database", "deploy": "Deployment center", "progress": "Deployment in progress",
    "success": "Success", "failure": "Failure", "backups": "Backup manager",
    "rollback": "Rollback manager", "logs": "Live logs", "monitor": "Monitoring",
    "diagnostics": "Diagnostics", "maintenance": "Maintenance", "confirm": "Confirmation",
    "settings": "Settings", "history": "Operation history",
}
STATES = ("Fresh", "Loading", "Empty", "Unknown", "Partial", "Stale", "Disconnected",
          "Denied", "Busy", "Recovery required")
# Labels only. The order and policy are owned by the core, not the UI.
PHASE_LABELS = {"prepared":"Plan prepared","approved":"Consent recorded","maintenance":"Enter maintenance",
    "drained":"Drain ingress","fenced":"Fence writers","final_backup":"Verified full checkpoint",
    "migrated":"Apply migration","schema_data_verified":"Verify schema and data",
    "private_healthy":"Private read-only health","WRITES_MAY_RESUME":"Persist WRITES_MAY_RESUME",
    "activated":"Start one writable process","ingress_open":"Open ingress","healthy":"Final public health","completed":"Complete"}
def phase_label(key):
    return PHASE_LABELS.get(key,key.replace("_"," ").capitalize())

ORIGIN = datetime(2026, 12, 19, 10, 0, tzinfo=timezone.utc)
UNKNOWN = "Unknown"
SOURCES = ("All", "app", "nginx", "guard", "jobs")


def safe(value, limit=120):
    """Treat all source strings as plain text; reject control and bidi formatting."""
    if value is None:
        return UNKNOWN
    if isinstance(value, (dict, list, tuple)):
        return UNKNOWN
    return "".join(c for c in str(value)[:limit * 2] if c.isprintable())[:limit] or UNKNOWN


@dataclass(frozen=True)
class Row:
    key: str
    caption: str
    value: str
    detail: str = ""


@dataclass(frozen=True)
class View:
    subtitle: str
    rows: tuple[Row, ...]
    note: str


def rows(*items):
    return tuple(Row(*item) for item in items)


def truth(value):
    return "Yes" if value is True else "No" if value is False else "Unknown"


def recovery_view(facts,title):
    def description(key):
        value=facts.get(key)
        return phase_label(value) if value in RELEASE_PHASES else UNKNOWN
    return View(title,rows(
        ("phase","Failed phase",description("failed_phase"),"Core phase: "+safe(facts.get("failed_phase"))+
            ". A failed health check is not a successful health observation."),
        ("last","Last proven phase",description("actual_phase"),"Last committed result: "+safe(facts.get("actual_phase"))),
        ("intent","Pending intent",description("intent_phase") if facts.get("intent_phase") or not facts.get("journal_verified") else "None",
         "Core intent: "+safe(facts.get("intent_phase"))+". An intent is not a committed result."),
        ("gate","Writes allowed now",truth(facts.get("current_writes_allowed")),"Direct current observation, not historical evidence."),
        ("boundary","Past writes possible",truth(facts.get("historical_writes_possible"))),
        ("marker","Durable write marker",truth(facts.get("durable_write_boundary"))),
        ("proof","Write evidence",safe(facts.get("write_proof"))+" / "+safe(facts.get("evidence_quality"))),
        ("rows","New rows observed",safe(facts.get("synthetic_new_rows")),"Direct read of synthetic records, independently of journal integrity."),
        ("userrows","Of which user rows",safe(facts.get("synthetic_user_rows")),"Confirmed synthetic user rows, distinct from any startup writes."),
        ("reverse","Replace old DB","BLOCKED / never automatic"),
        ("return","Proven pre-write path",truth(facts.get("pre_boundary_recovery_proven")),"Recovery to a new private volume only; not permission to overwrite the active DB.")),
        "An observed fence now does not erase the possibility of earlier writes.")


def graph(samples, ascii_mode=False):
    """Scale known points only; missing samples are gaps, not zeros."""
    domain = [n for n in samples if n is not None]
    if not domain:
        return "Unknown (no samples)"
    chars = ".:-=+*#@" if ascii_mode else "▁▂▃▄▅▆▇█"
    lo, hi = min(domain), max(domain)
    return "".join(" " if n is None else chars[round(7*(n-lo)/(hi-lo)) if hi != lo else 3]
                   for n in samples)


@dataclass(frozen=True)
class Plan:
    key: str
    verb: str
    target: str
    env: str
    expires: int
    generation: int
    host: str
    artifact: str
    recovery_point: str

    @property
    def phrase(self):
        return f"{self.env} {self.host} {self.target} {self.key}"


@dataclass
class Job:
    key: str
    verb: str
    target: str
    started: int
    phase: int = 0
    outcome: str = "Running"
    fail_next: bool = False
    finished: int | None = None
    summary: dict = field(default_factory=dict)

    phases: list[str] = field(default_factory=list)
    journal_verified: bool = True
    failed_phase: str | None = None
    current_writes_allowed: bool | None = False
    synthetic_new_rows: list[str] = field(default_factory=list)
    final_point: str | None = None
    gated_at: int | None = None
    reopened_at: int | None = None

    def facts(self):
        projected=project_release(phases=tuple(self.phases), current_writes_allowed=self.current_writes_allowed,
            journal_verified=self.journal_verified, synthetic_new_rows=len(self.synthetic_new_rows),
            no_unplanned_writes_proven=self.journal_verified and not self.synthetic_new_rows,
            failed_phase=self.failed_phase,final_copy_verified=self.final_point is not None)
        return {**projected,"synthetic_user_rows":len(self.synthetic_new_rows)}

    @property
    def writes(self):
        return self.facts()["historical_writes_possible"]


class DemoAdapter:
    mode, host, env = "DEMO", "demo-01", "DEMO"
    def __init__(self):
        self.now = 0
        self.generation = 1
        self.scenario="BASE"
        self.observed=0
        self.ledger=DemoLedger()
        self.candidate_digest="sha256:"+"b"*64
        self.compatibility={("a111111","089"):True}
        self.conflict=None
        self.state = "Fresh"
        self.plan = None
        self.serial = 0
        self.jobs: list[Job] = []
        self.recovery_job: Job | None = None
        self.selected_job: str | None = None
        self.attached: str | None = None
        self.active_release = "a111111"
        self.schema = "089"
        self.app_state = "Healthy"
        self.restarts = 0
        self.events = [
            (0, "app", "INFO", "Ready on slot A"), (0, "nginx", "INFO", "Ingress open"),
            (0, "guard", "INFO", "Writer lease held"),
        ]
        self.dropped = 0
        self.event("jobs","OK","Last verified restore: "+self.ledger.restore_text())

    @property
    def job(self):
        return next((j for j in reversed(self.jobs) if j.outcome == "Running"), None)

    def stamp(self, value=None, local=False):
        moment = ORIGIN + timedelta(seconds=self.now if value is None else value)
        return ((moment+timedelta(hours=1)).strftime("%H:%M:%S +01:00") if local
                else moment.strftime("%H:%M:%S UTC"))

    def event(self, source, level, text):
        self.events.append((self.now, source, level, text))
        if len(self.events) > 160:
            self.events.pop(0)
            self.dropped += 1

    def tick(self, elapsed=1):
        for _ in range(max(0, min(3600, int(elapsed)))):
            self.now += 1
            if self.now % 6 == 0:
                source = SOURCES[1 + (self.now//6 % 4)]
                self.event(source, "INFO", {"app":"Readiness heartbeat", "nginx":"Ingress sample",
                    "guard":"Lease observed", "jobs":"Journal reconciled"}[source])
            j = self.job
            if self.state not in ("Stale","Disconnected","Denied","Unknown","Loading"):
                self.observed=self.now
            if j and self.now-j.started>0 and (self.now-j.started)%4==0:
                steps=self.phase_names(j)
                following=steps[j.phase+1]
                j.phases.append("intent:"+following)
                if j.fail_next:
                    self._fail(j,following)
                    continue
                j.phase+=1
                if j.verb=="deploy":
                    # Fixtures obtain the verified intent/result pairs from the runner contract.
                    j.phases=completed_trace(following)
                else:
                    j.phases.append(following)
                if j.verb=="deploy":
                    if following=="drained": j.gated_at=self.now
                    if following=="final_backup":
                        j.final_point="F42"
                        self.ledger.capture("F42",self.now,"pre-release full",j.key)
                    if following=="migrated": self.schema="090"
                    if following=="activated":
                        if not j.facts()["durable_write_boundary"]:
                            raise RuntimeError("no verified write-boundary marker")
                        j.current_writes_allowed=True
                        self.active_release="b222222"
                    if following=="ingress_open": j.reopened_at=self.now
                self.event("jobs","INFO",f"{j.key}: {following}")
                if j.phase==len(steps)-1:
                    j.outcome,j.finished="Succeeded",self.now
                    if j.verb=="restart": self.restarts+=1
                    if j.verb=="stop-app": self.app_state="Stopped"
                    if j.verb=="restore": self.note_restore("R"+j.key[1:], j.target.removeprefix("backup-"), True)
                    down=f"{j.reopened_at-j.gated_at} s" if j.gated_at is not None and j.reopened_at is not None else UNKNOWN
                    j.summary={"release":self.active_release,"schema":self.schema,"health":self.app_state,
                               "downtime":down,"checkpoint":j.final_point or "Not created by this operation"}
                    self.event("jobs","OK",f"{j.key}: simulation completed")
                    self.generation+=1

    def _fail(self,j,key):
        j.outcome,j.finished,j.failed_phase="Failed",self.now,key
        # The observed current fence does not erase historical writes.
        j.current_writes_allowed=False
        self.recovery_job=j
        self.state="Recovery required"
        if j.verb=="restore": self.note_restore("R"+j.key[1:],j.target.removeprefix("backup-"),False)
        self.event("jobs","ERROR",f"{j.key}: synthetic failure at {key}")
        self.generation+=1

    def note_restore(self,ident,point,ok):
        self.ledger.note_restore(ident,point,self.now,ok)
        self.event("jobs","OK" if ok else "ERROR",f"{ident} / {point}: restore "+("verified" if ok else "failed"))
        self.event("jobs","INFO","Last verified restore: "+self.ledger.restore_text())

    def insert_test_row(self,j):
        if j.outcome!="Running" or not j.current_writes_allowed or j.writes is not True:
            raise ValueError("the demo writer is fenced")
        j.synthetic_new_rows.append("synthetic-post-marker")

    @staticmethod
    def phase_names(job):
        return RELEASE_PHASES if job.verb=="deploy" else ("prepared","performed","verified")

    def phase_name(self,job):
        return phase_label(self.phase_names(job)[job.phase])

    def request_plan(self, verb="deploy", target=None):
        """Only explicit preparation creates a plan. Allowlist all simulated operations."""
        targets = {"deploy":"slot-B@b222222", "restart":"demo-app", "stop-app":"demo-app",
                   "restore":"backup-"+self.ledger.regular.key, "release-maintenance":"demo-01"}
        eligible_restore=(verb=="restore" and isinstance(target,str) and target.startswith("backup-")
                          and any(p.key==target[7:] and p.full and p.kind=="routine full" for p in self.ledger.points))
        if verb not in targets or (target is not None and not eligible_restore and
            (verb != "restart" or target not in ("demo-app", "demo-nginx", "demo-guard"))):
            return None
        if self.state != "Fresh" or self.job or self.recovery_job or (verb == "deploy" and self.active_release == "b222222"):
            return None
        self.serial += 1
        self.plan = Plan(f"P{self.serial:03}", verb, target or targets[verb], self.env,
                         self.now+120, self.generation,self.host,self.candidate_digest if verb=="deploy" else (target or targets[verb]),self.ledger.regular.key)
        return self.plan

    def reason(self, phrase):
        p = self.plan
        if self.recovery_job:
            return f"Recovery required: inspect {self.recovery_job.key}"
        if self.state != "Fresh":
            return f"Blocked: {self.state}"
        if self.job:
            return f"Busy: {self.job.key}"
        if not p:
            return "No active plan"
        if p.expires <= self.now or p.generation != self.generation:
            return "Plan expired or target changed; prepare again"
        if p.host!=self.host or p.env!=self.env or (p.verb=="deploy" and p.artifact!=self.candidate_digest):
            return "Profile, host or artifact changed; replan"
        if phrase != p.phrase:
            return "Type the exact environment, host, target and plan ID"
        return ""

    def apply(self, phrase):
        if self.reason(phrase):
            return None
        p = self.plan
        self.plan = None  # consume before recording the job; repeat input cannot resubmit
        j = Job(f"J{self.serial:03}", p.verb, p.target, self.now)
        j.phases=completed_trace("prepared") if j.verb=="deploy" else ["intent:prepared","prepared"]
        self.jobs.append(j)
        self.attached = self.selected_job = j.key
        self.event("jobs", "INFO", f"{j.key}: explicitly confirmed {j.verb} simulation")
        return j

    def until(self,j,key):
        while self.phase_names(j)[j.phase]!=key and j.outcome=="Running":
            self.tick(4)

    def fixture(self,page,case=None):
        """Independent synthetic scenario, never an actual system operation."""
        case=case or {"confirm":"plan-ready","progress":"private-probe","success":"deploy-complete",
                       "failure":"early-failure"}.get(page,"baseline")
        self.scenario=case.upper()
        if case in ("offsite-lost","offsite-expired"):
            self.ledger.offsite_online=case!="offsite-lost"
            if case=="offsite-expired": self.now=self.observed=3*3600
        if case=="strict-rpo": self.ledger.profile,self.ledger.max_remote_minutes="lab-strict",60
        if case in ("newer-backup","restore-failed","restore-succeeded","history-details"):
            self.ledger.capture("B18",self.now)
            self.event("jobs","OK","Verified routine full point B18")
            if case!="newer-backup":
                self.tick(1)
                self.note_restore("R17","B18",case=="restore-succeeded")
        if case in ("disconnected","permission-denied"):
            self.tick(15)
            self.state="Disconnected" if case=="disconnected" else "Denied"
            self.tick(60)
        if case not in ("plan-ready","expired-plan","private-probe","deploy-complete","early-failure","after-write",
                        "uncertain-journal","active-maintenance","two-operations","rollback-after","unknown-compatibility"):
            return
        p=self.request_plan()
        if case in ("plan-ready","expired-plan"):
            if case=="expired-plan": self.tick(121)
            return
        j=self.apply(p.phrase)
        target={"private-probe":"private_healthy","active-maintenance":"fenced",
                "two-operations":"fenced","early-failure":"final_backup","after-write":"ingress_open",
                "uncertain-journal":"activated"}.get(case,"completed")
        self.until(j,target)
        if case in ("early-failure","after-write","uncertain-journal"):
            if case=="after-write": self.insert_test_row(j)
            if case=="uncertain-journal": j.journal_verified=False
            j.fail_next=True
            self.tick(4)
        if case=="rollback-after": self.compatibility[("a111111","090")]=False
        if case=="two-operations" and self.request_plan("restart","demo-app") is None:
            self.conflict="Request 2 rejected: lock owned by "+j.key+"; first operation remains active."

    def clipped_state(self, page):
        if self.state in ("Loading", "Empty", "Unknown", "Disconnected", "Denied") and page not in ("settings","history"):
            return View("Source unavailable", rows(("state", "Data state", self.state),
                    ("value","Observed value",UNKNOWN)), "Unknown is not zero. R retries reading; no job is cancelled.")
        return None

    def page(self, name, *, ascii_mode=False, log_source="All", query="", window=0, **_):
        override = self.clipped_state(name)
        if override:
            return override
        cur = self.job
        active = cur or self.recovery_job
        ingress = "Held" if active and active.gated_at is not None and (active.reopened_at is None or active.outcome=="Failed") else "Open"
        writers = "Closed" if active and active.verb=="deploy" and not active.current_writes_allowed else "Open"
        last = self.jobs[-1] if self.jobs else None
        prior=self.ledger.regular
        backup_age=(self.now-prior.at)//60
        findings=self.ledger.warnings(self.now)
        if name == "dashboard":
            return View("System overview  /  synthetic telemetry", rows(
                ("cpu","CPU",f"{14+self.now//3%9}%   "+graph([13,15,12,16,19,17,14],ascii_mode), "7 samples / percent; CPU load is not request latency."),
                ("ram","Memory / swap","2.4 / 8.0 GiB | 32 MiB", "Resident memory and used swap; sample from demo-01."),
                ("disk","Disk / free","38 / 80 GiB | 42 GiB"),
                ("io","Disk I/O","1.7 read / 0.6 write MiB/s"), ("net","Network","42 RX / 16 TX KiB/s"),
                ("services","Services",f"app {self.app_state} | nginx up | guard up"),
                ("up","Uptime","6d 04h"), ("version","Release / schema",f"{self.active_release} / {self.schema}"),
                ("backup","Routine full copy",f"{prior.key} | {backup_age} min old | VERIFIED"),
                ("restore","Verified restore",self.ledger.restore_text(),"Restore of the indicated source passed integrity, FK and media checks on a fresh target."),
                ("freshness","Source freshness",("Fresh" if self.now==self.observed else f"Stale / {self.now-self.observed}s")),
                ("coverage","Data coverage","Partial | I/O sample gap" if self.ledger.io_gap else "Complete"),
                ("overall","Overall health","Recovery required" if self.recovery_job else "Warning" if findings else "OK"),
                ("warning","System warnings",str(len(findings))+" / all Doctor findings","Same scope as Diagnostics: "+", ".join(x[1] for x in findings)),
                ("job","Running job",cur.key if cur else "None")), "Freshness describes age, not completeness or system health.")
        if name == "server":
            return View("Power and application boundaries", rows(
                ("app","Stop application",f"{self.app_state} | plan only","Stops application traffic; host remains online."),
                ("reboot","Reboot host","BLOCKED | no recovery console","The whole host restarts; not the same as restarting app."),
                ("shutdown","Shut down host","BLOCKED | cannot power on externally","Host stays offline until external power control. No external power-on configured."),
                ("console","Recovery console","Unavailable"), ("power","External power-on","Unavailable")),
                "Enter on Stop application prepares a DEMO plan. No host power action is implemented.")
        if name == "containers":
            return View("Services  /  reported as synthetic fixtures", rows(
                ("demo-app","demo-app",f"{self.app_state} | CPU 8% | 310 MiB",f"slot A | image={self.active_release} | restarts={self.restarts}"),
                ("demo-nginx","demo-nginx","Healthy | CPU 1% | 19 MiB","Image=nginx-demo1 | restart count=0 | ingress gateway"),
                ("demo-guard","demo-guard","Healthy | CPU 2% | 53 MiB","Image=guard-demo1 | restart count=0 | guard lease active")),
                "Enter prepares restart for the selected container. L opens its logs.")
        if name == "database":
            return View("SQLite engine and migration evidence", rows(
                ("engine","Engine","SQLite / WAL","Synthetic local file, not a path on this host."),
                ("writers","Writers",writers),("clients","Connections","4 readers; "+("0 writers" if writers=="Closed" else "1 writer")),
                ("ef","EF history",f"Prefix 001..{self.schema} verified"),
                ("target","Active -> target",f"{self.schema} -> 090"), ("lock","Migration lock","Held" if cur and cur.verb=="deploy" and self.phase_names(cur)[cur.phase]=="final_backup" else "Clear"),
                ("integrity","Integrity / FK","OK / 0 violations"),("check","Last check","09:56 UTC | fixture evidence DB15")),
                "A number alone is not schema compatibility. History prefix and expected provider must match.")
        if name == "deploy":
            return View("Candidate qualification  /  synthetic release", rows(
                ("active","Active",f"slot {'B' if self.active_release=='b222222' else 'A'} | {self.active_release}"),("candidate","Candidate","slot B | b222222"),
                ("digest","Image digest",self.candidate_digest[:19]+"...",self.candidate_digest),
                ("ci","Required CI","PASS | fixture run C42"),("migration","Change set","Add 1 schema step | 089 -> 090"),
                ("proof","Evidence","D42 / M42 / "+self.ledger.restore_text(),"Image D42, migration rehearsal M42 and the selected recovery proof."),
                ("downtime","Estimated downtime","24-40 s (forecast)"),
                ("block","Blockers", self.reason("") if cur or self.state!="Fresh" else
                    ("Already active" if self.active_release=="b222222" else "None in DEMO; real execution not connected"))),
                self.conflict or "P prepares the plan. Viewing never prepares or executes a change.")
        if name == "progress":
            j = next((x for x in self.jobs if x.key == self.attached),None)
            if not j:
                return View("Detached observer" if cur else "No attached operation",
                    rows(("job","Background operation",cur.key if cur else "None"),
                         ("watch","Observer","Detached" if cur else "Idle")),
                    "T attaches to a running job; Q closes only this client.")
            steps=self.phase_names(j)
            return View(f"{j.key} / {j.verb} / {j.outcome}",rows(
                ("elapsed","Elapsed",f"{(self.now if j.finished is None else j.finished)-j.started} s"),
                ("ingress","Ingress / writers",f"{ingress} / {writers}"),
                *((f"p{i}",phase_label(phase),("COMMITTED" if i<=j.phase else ("FAILED" if phase==j.failed_phase else
                     ("NEXT" if i==j.phase+1 else "Queued"))),
                   "Core phase: "+phase+(". Integrity, FK, migration history and old-data checks precede read-only private health." if phase=="private_healthy" else ""))
                   for i,phase in enumerate(steps)), ("journal","Last event",self.events[-1][3])),
                "T detaches the observer; the job keeps its ID.")
        if name in ("success","failure"):
            outcome="Succeeded" if name=="success" else "Failed"
            j=next((x for x in self.jobs if x.key==self.selected_job and x.outcome==outcome),None)
            if j is None: j=next((x for x in reversed(self.jobs) if x.outcome==outcome),None)
            if j is None: return View(f"No {outcome.lower()} operation",(),"No matching result is not proof of success.")
            if name=="success":
                return View(f"{j.key} / {j.verb} / SUCCEEDED",rows(
                    ("result","Release",j.summary["release"]),("time","Measured duration",f"{j.finished-j.started} s"),
                    ("down","Measured downtime",j.summary["downtime"]),("schema","Schema / health",f"{j.summary['schema']} | {j.summary['health']}"),
                    ("backup","Pre-release point",j.summary["checkpoint"],"Operation-scoped final copy, separate from a scheduled full point."),
                    ("regular","Routine point",prior.key),("ingress","Ingress","Reopened" if j.verb=="deploy" else "Not changed")),
                    "Observations from the completed operation, not a forecast.")
            if j.verb!="deploy":
                return View(f"{j.key} / {j.verb} / FAILED",rows(("phase","Failed at",safe(j.failed_phase))),"Inspect the failed operation.")
            return recovery_view(j.facts(),f"{j.key} / deploy / FAILED")
        if name=="backups":
            rpo,remote=self.ledger.rpo(self.now)
            points=tuple(Row(p.key,p.key+" / "+p.kind,("VERIFIED" if p.full else "INCOMPLETE")+
                        (" | local + offsite" if p.offsite and self.ledger.offsite_online else " | offsite unavailable" if p.offsite else " | local only"),
                        f"Source {p.origin}; captured {self.stamp(p.at)}; age {(self.now-p.at)//60} min. Verification does not constitute a restore.")
                        for p in sorted(self.ledger.points,key=lambda x:(x.full,x.at),reverse=True))
            return View("Verified inventory and independent recovery evidence",points+rows(
                ("restore","Verified restore",self.ledger.restore_text(),"Most recent successful restore; newer captures or failed attempts do not change it."),
                ("cadence","Capture cadence",f"{self.ledger.interval_minutes} min / scheduler"),
                ("remote","Remote full age",(f"{(self.now-remote.at)//60} min / {remote.key}" if remote and self.ledger.offsite_online else UNKNOWN)),
                ("rpo","RPO target",f"{self.ledger.max_remote_minutes} min / profile: {self.ledger.profile}"),
                ("goal","RPO status",rpo)), "Enter an eligible routine copy to inspect its restore plan.")
        if name=="rollback":
            compat=self.compatibility.get(("a111111",self.schema))
            last_deploy=next((j for j in reversed(self.jobs) if j.verb=="deploy"),None)
            return View("Previous image versus the current observed schema",rows(
                ("image","Previous image","A / a111111"),("schema","Active schema",self.schema),
                ("compat","Image A on "+self.schema,"Verified compatible" if compat is True else ("INCOMPATIBLE / BLOCKED" if compat is False else "UNKNOWN / BLOCKED"),
                 "Compatibility with 089 does not qualify A on 090. A new compatibility proof is required."),
                ("copy","Pre-release point",(last_deploy.final_point+" / pre-release full / "+last_deploy.key) if last_deploy and last_deploy.final_point else "Not created"),
                ("regular","Routine full",prior.key+" / scheduled; not the final pre-release copy"),
                ("boundary","Writes possible",truth(last_deploy.writes) if last_deploy else "No cutover in this scenario"),
                ("reverse","Old DB restore","BLOCKED / no automatic database replacement"),
                ("path","Next safe step","Inspect evidence; qualify a forward fix or a compatible image.")),
                "Image compatibility is not permission to replace data.")
        if name=="logs":
            items=tuple(Row(f"l{i+self.dropped}", f"{self.stamp(t)[:8]} {src}",f"{level}  {msg}",
                            "Source: synthetic "+src) for i,(t,src,level,msg) in enumerate(self.events)
                        if (log_source=="All" or src==log_source) and query.lower() in f"{src} {level} {msg}".lower())
            return View(f"Source: {log_source}  /  retained: {len(self.events)}  /  dropped: {self.dropped}",items,
                        "Verified restore: "+self.ledger.restore_text()+". C: source. Slash: search. Space: pause/follow.")
        if name=="monitor":
            scale=("1 min","15 min","1 hour")[window%3]
            sample=[4,5,7,6,9,None if self.ledger.io_gap else 7,8,7,6,9,10,8,7,6]
            return View(f"Time range: {scale}  /  gaps are missing samples", rows(
                *((k,label, graph([None if x is None else (x+i+(self.now//3+window)%4)%11 for x in sample],ascii_mode)+f"  {v} {unit}",
                   f"Source demo-sampler | unit {unit} | interval {scale} | gap = no sample")
                  for i,(k,label,v,unit) in enumerate((("cpu","CPU",18,"%"),("ram","Memory",2.4,"GiB"),("io","Disk I/O",2.3,"MiB/s"),
                                                     ("rx","RX",42,"KiB/s"),("tx","TX",16,"KiB/s"),("swap","Swap",32,"MiB")))),
                ("alert","Telemetry quality","Partial | 1 missing measurement" if self.ledger.io_gap else "Complete | all samples observed")),
                "W cycles the historical time scale. Space freezes the viewport, not the underlying job.")
        if name=="diagnostics":
            return View(f"System scope / {len(findings)} warnings",tuple(Row(k,caption,"WARN",desc) for k,caption,desc in findings)+rows(
                ("drift","Installed config","OK / matches pinned manifest","A deliberately different candidate version is not installed-configuration drift."),
                ("restore","Verified restore",self.ledger.restore_text(),"This is a restore attestation, separate from the most recent full capture.")),
                "Read-only diagnostics. Counts use the same all-system scope as Dashboard.")
        if name=="maintenance":
            return View("Maintenance ownership and ingress",rows(
                ("owner","Lease owner",active.key if active else "None"),("reason","Reason",active.verb if active else "Not in maintenance"),
                ("time","Lease duration",f"{self.now-active.started} s" if active else "Not active"),("ingress","Ingress",ingress),("writers","Writers",writers),
                ("unlock","Release conditions","Matching owner, verified health and durable boundary")),
                "No implicit unlock. Merely looking up maintenance makes no changes.")
        if name=="confirm":
            p=self.plan
            if not p:
                return View("No active plan",(), "Prepare a plan in Deployment center, Server, Containers or Backups first.")
            expired=p.expires<=self.now
            return View(f"{p.verb} / {p.key} / "+("EXPIRED" if expired else "Awaiting consent"),rows(
                ("env","Host / env",p.host+" / "+p.env),("target","Target",p.target),
                ("expires","Expiry",self.stamp(p.expires)+(" / EXPIRED" if expired else "")),
                ("artifact","Artifact identity",p.artifact[:19]+"..." if len(p.artifact)>22 else p.artifact,p.artifact),
                ("effect","Consequence",{"deploy":"Promote B; writes briefly unavailable","restart":"Selected container temporarily unavailable",
                     "stop-app":"App traffic stops; host stays online","restore":"Restore the specified synthetic full backup",
                     "release-maintenance":"Reopen ingress only after checks"}[p.verb]),
                ("outage","Expected downtime","24-40 s (forecast)" if p.verb=="deploy" else "Not measured"),
                ("current","Available copy",p.recovery_point+" / verified routine full"),
                ("return","Final checkpoint","Not yet created; required before migration" if p.verb=="deploy" else "No release checkpoint planned")),
                "Exact confirmation: "+p.phrase)
        if name=="history":
            events=[(j.started,Row(j.key,j.key,f"{j.verb} / {j.outcome}",f"Target {j.target} | Started {self.stamp(j.started)} | Last phase {self.phase_name(j)}"))
                    for j in self.jobs]
            events += [(a.at,Row(a.key,a.key+" / restore",a.point+" / "+("VERIFIED" if a.ok else "FAILED"),
                       f"Restore {a.key} from full source {a.point}. Result: "+("verified on a fresh target" if a.ok else "failed; does not replace last success")+
                       ". Latest verified restore: "+self.ledger.restore_text())) for a in self.ledger.attempts]
            return View("Journal / select an entry for its evidence",tuple(row for _,row in sorted(events,key=lambda item:item[0],reverse=True)),
                       "Verified restore: "+self.ledger.restore_text())
        return View("Local client preferences",(), "Session-only settings. Host policy is not editable.")
