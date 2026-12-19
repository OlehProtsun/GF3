"""Read-only presentation data and an isolated, deterministic in-memory simulator.

This module deliberately has no filesystem, network, process, SQL or adapter imports.
The demo clock advances only when tick() is called. A view never prepares a plan.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone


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
PHASES = ("Check plan", "Drain ingress", "Quiesce writers", "Verify full backup", "Apply migration",
          "Verify health", "Record write boundary", "Reopen ingress")
PHASE_INFO = ("Plan and target matched", "New traffic paused", "App writers closed",
              "Backup and restore evidence checked", "Candidate opens its new schema",
              "Probe immutable digest and readiness", "Durable commit before writes",
              "Traffic returns on the new slot")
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

    @property
    def phrase(self):
        return f"{self.env} {self.target} {self.key}"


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

    @property
    def writes(self):
        return self.phase >= 6


class DemoAdapter:
    mode, host, env = "DEMO", "demo-01", "DEMO"
    def __init__(self):
        self.now = 0
        self.generation = 1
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
            (0, "guard", "INFO", "Writer lease held"), (0, "jobs", "INFO", "Last verified restore: B17"),
        ]
        self.dropped = 0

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
            if j and self.now-j.started > 0 and (self.now-j.started) % 4 == 0:
                if j.fail_next:
                    j.outcome = "Failed"
                    j.finished = self.now
                    self.recovery_job = j
                    self.state = "Recovery required"
                    self.event("jobs", "ERROR", f"{j.key}: synthetic failure at {self.phase_name(j)}")
                    self.generation += 1
                elif j.phase + 1 == len(self.phase_names(j)):
                    j.outcome = "Succeeded"
                    j.finished = self.now
                    if j.verb == "deploy":
                        self.active_release, self.schema = "b222222", "090"
                    if j.verb == "restart":
                        self.restarts += 1
                    if j.verb == "stop-app":
                        self.app_state = "Stopped"
                    j.summary = {"release":self.active_release, "schema":self.schema, "health":self.app_state,
                                 "downtime":"24 s" if j.verb=="deploy" else UNKNOWN,
                                 "checkpoint":"F42 | verified" if j.verb=="deploy" else "Not created by this operation"}
                    self.event("jobs", "OK", f"{j.key}: simulation completed")
                    self.generation += 1
                else:
                    j.phase += 1
                    self.event("jobs", "INFO", f"{j.key}: {self.phase_name(j)}")

    @staticmethod
    def phase_names(job):
        return PHASES if job.verb == "deploy" else ("Check plan", "Simulate change", "Verify result")

    def phase_name(self, job):
        return self.phase_names(job)[job.phase]

    def request_plan(self, verb="deploy", target=None):
        """Only explicit preparation creates a plan. Allowlist all simulated operations."""
        targets = {"deploy":"slot-B@b222222", "restart":"demo-app", "stop-app":"demo-app",
                   "restore":"backup-B17", "release-maintenance":"demo-01"}
        if verb not in targets or (target is not None and
            (verb != "restart" or target not in ("demo-app", "demo-nginx", "demo-guard"))):
            return None
        if self.state != "Fresh" or self.job or self.recovery_job or (verb == "deploy" and self.active_release == "b222222"):
            return None
        self.serial += 1
        self.plan = Plan(f"P{self.serial:03}", verb, target or targets[verb], self.env,
                         self.now+120, self.generation)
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
        if p.env != self.env or phrase != p.phrase:
            return "Type the exact environment, target and plan ID"
        return ""

    def apply(self, phrase):
        if self.reason(phrase):
            return None
        p = self.plan
        self.plan = None  # consume before recording the job; repeat input cannot resubmit
        j = Job(f"J{self.serial:03}", p.verb, p.target, self.now)
        self.jobs.append(j)
        self.attached = self.selected_job = j.key
        self.event("jobs", "INFO", f"{j.key}: explicitly confirmed {j.verb} simulation")
        return j

    def fixture(self, page):
        """Read-only review scenario builder; never reachable through the operator's CLI."""
        if page in ("confirm","progress","success","failure"):
            self.request_plan()
        if page in ("progress","success","failure"):
            j = self.apply(self.plan.phrase)
            self.tick({"progress":16, "success":32, "failure":16}[page])
            if page == "failure":
                j.fail_next = True
                self.tick(4)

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
        ingress = "Held" if active and active.verb=="deploy" and 1<=active.phase<7 else "Open"
        writers = ("Unknown; preserve data" if self.recovery_job and self.recovery_job.writes else
                   ("Closed" if active and active.verb=="deploy" and 2<=active.phase<6 else "Open"))
        last = self.jobs[-1] if self.jobs else None
        backup_age = 30 + self.now//60
        if name == "dashboard":
            return View("System overview  /  synthetic telemetry", rows(
                ("cpu","CPU",f"{14+self.now//3%9}%   "+graph([13,15,12,16,19,17,14],ascii_mode), "7 samples / percent; CPU load is not request latency."),
                ("ram","Memory / swap","2.4 / 8.0 GiB | 32 MiB", "Resident memory and used swap; sample from demo-01."),
                ("disk","Disk / free","38 / 80 GiB | 42 GiB"),
                ("io","Disk I/O","1.7 read / 0.6 write MiB/s"), ("net","Network","42 RX / 16 TX KiB/s"),
                ("services","Services",f"app {self.app_state} | nginx up | guard up"),
                ("up","Uptime","6d 04h"), ("version","Release / schema",f"{self.active_release} / {self.schema}"),
                ("backup","Full backup",f"B17 | {backup_age} min old | VERIFIED"),
                ("restore","Last restore","R16 | 19 h ago | VERIFIED","Restored full B16 to an empty isolated target; integrity and attachment manifest matched."),
                ("warning","Warnings","1 | an I/O sample is missing"), ("job","Foreground job",cur.key if cur else "None")),
                "Select a metric for evidence. Sample stream includes intentional gaps.")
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
                ("writers","Writers",writers),("clients","Connections","4 readers; 1 writer"),
                ("ef","EF history",f"Prefix 001..{self.schema} verified"),
                ("target","Active -> target",f"{self.schema} -> 090"), ("lock","Migration lock","Held" if cur and cur.phase==4 else "Clear"),
                ("integrity","Integrity / FK","OK / 0 violations"),("check","Last check","09:56 UTC | fixture evidence DB15")),
                "A number alone is not schema compatibility. History prefix and expected provider must match.")
        if name == "deploy":
            return View("Candidate qualification  /  synthetic release", rows(
                ("active","Active",f"slot {'B' if self.active_release=='b222222' else 'A'} | {self.active_release}"),("candidate","Candidate","slot B | b222222"),
                ("digest","Image digest","sha256:"+"b"*12+"... (DEMO)","Synthetic immutable digest: sha256:"+"b"*64),
                ("ci","Required CI","PASS | fixture run C42"),("migration","Change set","Add 1 schema step | 089 -> 090"),
                ("proof","Qualification","D42, migration rehearsal M42 and restore R16"),
                ("downtime","Estimated downtime","24-40 s (forecast)"),
                ("block","Blockers", self.reason("") if cur or self.state!="Fresh" else
                    ("Already active" if self.active_release=="b222222" else "None in DEMO; real execution not connected"))),
                "P prepares the plan. Viewing this screen never prepares or executes a change.")
        if name == "progress":
            j = next((x for x in self.jobs if x.key == self.attached),None)
            if not j:
                return View("Detached observer" if cur else "No attached operation",
                    rows(("job","Background operation",cur.key if cur else "None"),
                         ("watch","Observer","Detached" if cur else "Idle")),
                    "T attaches to a running job; Q closes only this client.")
            return View(f"{j.key} / {j.verb} / {j.outcome}", rows(
                ("elapsed","Elapsed",f"{(self.now if j.finished is None else j.finished)-j.started} s"),
                ("ingress","Ingress / writers",f"{ingress} / {writers}"),
                *((f"p{i}",phase, "DONE" if i<j.phase or j.outcome=="Succeeded" else (j.outcome.upper() if i==j.phase else "Queued"),
                   PHASE_INFO[i] if j.verb=="deploy" else "Simulation only") for i,phase in enumerate(self.phase_names(j))),
                ("journal","Last journal entry",self.events[-1][3])),
                "T detaches without cancelling; F injects a synthetic failure into this DEMO job only.")
        if name in ("success","failure"):
            outcome = "Succeeded" if name=="success" else "Failed"
            j=next((x for x in reversed(self.jobs) if x.outcome==outcome),None)
            if not j:
                return View(f"No {outcome.lower()} operation in this session", (), "No result is not a successful result. See History.")
            if name=="success":
                return View(f"{j.key} / {j.verb} / SUCCEEDED", rows(
                    ("result","Release",j.summary["release"]),("time","Measured duration",f"{j.finished-j.started} s"),
                    ("down","Measured downtime",j.summary["downtime"]),("schema","Schema / health",f"{j.summary['schema']} | {j.summary['health']}"),
                    ("backup","Recovery copy",j.summary["checkpoint"]),("ingress","Ingress","Reopened" if j.verb=="deploy" else "Not changed by this job")),
                    "Synthetic observations from the finished operation, not a forecast.")
            return View(f"{j.key} / {j.verb} / FAILED",rows(
                ("phase","Failed at",self.phase_name(j)),("why","Cause","Synthetic injected failure"),
                ("confirmed","Last confirmed phase",self.phase_names(j)[max(0,j.phase-1)]),
                ("boundary","New writes", "Possible; preserve current data" if j.writes else "Closed; no new writes confirmed"),
                ("recovery","Next safe action","Forward recovery only" if j.writes else "Verify checkpoint before restore")),
                "Never restore an old DB automatically after new writes. H opens operation history.")
        if name=="backups":
            return View("Recovery points  /  inventory and restore proof", rows(
                ("B17","B17 / full",f"VERIFIED | local + offsite | {backup_age} min","Scope: SQLite consistent copy, media and manifest; restore test still references B16."),
                ("B16","B16 / full","RESTORED | local + offsite | 19 h","Restore job R16 completed on a fresh isolated target, ran DB integrity and checked media manifest."),
                ("I18","I18 / partial","INCOMPLETE | local only","Missing media: cannot serve as full restore checkpoint."),
                ("rpo","RPO goal","60 min | met for verified B17"),("restore","Last successful restore","R16 | B16 | 19 h ago")),
                "Only a verified full recovery point can prepare a restore. Enter on B17 previews that plan.")
        if name=="rollback":
            return View("Compatibility first  /  old data is not a silent fallback", rows(
                ("image","Previous image","slot A / a111111"),("compat","Image versus schema",
                     "INCOMPATIBLE with 090" if self.schema=="090" else "Read/write compatible with 089"),
                ("copy","Checkpoint","F42 | verified (fixture)" if any(j.verb=="deploy" and j.phase>=4 for j in self.jobs) else "B17 | full verified (fixture)"),("boundary","New writes since cutover",
                     "Possible" if self.schema=="090" or (last and last.writes) else "None confirmed in fixture"),
                ("reverse","Old database","BLOCKED whenever new writes are possible"),
                ("path","Recovery path","Use compatible image or forward recovery; never assume old DB is safe")),
                "No one-key rollback. Data-loss decisions are never implied by image compatibility.")
        if name=="logs":
            items=tuple(Row(f"l{i+self.dropped}", f"{self.stamp(t)[:8]} {src}",f"{level}  {msg}",
                            "Source: synthetic "+src) for i,(t,src,level,msg) in enumerate(self.events)
                        if (log_source=="All" or src==log_source) and query.lower() in f"{src} {level} {msg}".lower())
            return View(f"Source: {log_source}  /  retained: {len(self.events)}  /  dropped: {self.dropped}",items,
                        "C changes source. Slash searches. Space pauses/follows; missing records are counted.")
        if name=="monitor":
            scale=("1 min","15 min","1 hour")[window%3]
            sample=[4,5,7,6,9,None,8,7,6,9,10,8,7,6]
            return View(f"Time range: {scale}  /  gaps are missing samples", rows(
                *((k,label, graph([None if x is None else (x+i+(self.now//3+window)%4)%11 for x in sample],ascii_mode)+f"  {v} {unit}",
                   f"Source demo-sampler | unit {unit} | interval {scale} | gap = no sample")
                  for i,(k,label,v,unit) in enumerate((("cpu","CPU",18,"%"),("ram","Memory",2.4,"GiB"),("io","Disk I/O",2.3,"MiB/s"),
                                                     ("rx","RX",42,"KiB/s"),("tx","TX",16,"KiB/s"),("swap","Swap",32,"MiB")))),
                ("alert","Telemetry quality","Partial | 1 missing measurement")),
                "W cycles the historical time scale. Space freezes the viewport, not the underlying job.")
        if name=="diagnostics":
            return View("Doctor and drift  /  facts before action", rows(
                ("doctor","Telemetry gap","WARN | disk I/O snapshot","Source: demo-sampler. One missing I/O sample; no interpolation. Refresh before investigating."),
                ("drift","Configuration drift","WARN | candidate image differs","Source: demo-manifest / D42. Inspect the qualified candidate before any replacement."),
                ("restore","Restore proof","OK | R16 verified"),("console","Recovery console","WARN | unavailable","Source: host profile. Do not schedule power operations until recovery access is verified.")),
                "Doctor does not fix anything. Changes require separately prepared plans.")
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
            return View(f"{p.verb} / plan {p.key}",rows(
                ("env","Environment",p.env),("target","Exact target",p.target),
                ("effect","Consequences",{"deploy":"Promote B; writes briefly unavailable","restart":"Selected container temporarily unavailable",
                     "stop-app":"App traffic stops; host stays online","restore":"Replace simulated data from full B17",
                     "release-maintenance":"Reopen ingress only after checks"}[p.verb]),
                ("outage","Expected downtime", "24-40 s" if p.verb=="deploy" else "Operation-specific; not measured"),
                ("return","Return point","Verified full copy; never overwrite post-cutover writes"),
                ("expires","Expires",self.stamp(p.expires))),
                "Exact confirmation: "+p.phrase)
        if name=="history":
            return View("Journal  /  select an operation for details",
               tuple(Row(j.key,j.key,f"{j.verb} / {j.outcome}",f"Target {j.target} | Started {self.stamp(j.started)} | Last phase {self.phase_name(j)}")
                     for j in reversed(self.jobs)), "Enter attaches the selected operation, including a finished one (read-only).")
        return View("Local client preferences",(), "Session-only settings. Host policy is not editable.")
