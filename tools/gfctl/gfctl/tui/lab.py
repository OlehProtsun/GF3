"""A narrow projection of the *supplied* read-only lab provider. No discovery."""
from collections import Counter
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone

from .model import UNKNOWN, Row, View, safe

GROUPS = {
    "dashboard": ("cpu_percent","ram_used_percent","disk_free_percent","io_read_bps","io_write_bps","net_rx_bps","net_tx_bps","host_uptime_s","private_health","db_connectivity","backup_age_s","restore_age_s","release_state"),
    "server": ("host_uptime_s","private_health","public_health","proxy_health","nginx_state","nginx_cpu_one_core_percent","nginx_memory_bytes"),
    "containers": ("app_state","app_memory_bytes","app_cpu_one_core_percent","app_restart_count","containers_running","container_restarts_delta","protected_images","private_health","proxy_health"),
    "database": ("db_connectivity","sqlite_bytes","sqlite_wal_bytes","ef_applied_count","ef_applied_head","db_integrity","db_schema","ef_lock"),
    "deploy": ("release_state","manifest_drift","protected_images","db_schema","maintenance"),
    "progress": ("operation_idle_s","release_state","maintenance","ef_lock"),
    "success": ("release_state","db_schema","public_health","private_health","backup_age_s"),
    "failure": ("release_state","private_health","db_schema","maintenance"),
    "backups": ("backup_age_s","upload_age_s","restore_age_s","db_integrity"),
    "rollback": ("protected_images","db_schema","restore_age_s","manifest_drift"),
    "monitor": ("cpu_percent","ram_used_percent","ram_total_bytes","ram_available_bytes","swap_total_bytes","swap_used_bytes",
                "disk_available_bytes","inode_available_count","io_read_bps","io_write_bps","net_rx_bps","net_tx_bps",
                "app_state","app_memory_bytes","app_cpu_one_core_percent","app_restart_count","private_health","proxy_health","nginx_state","nginx_memory_bytes","nginx_cpu_one_core_percent","sqlite_bytes","sqlite_wal_bytes",
                "ef_applied_count","ef_applied_head","guard_timer_state","guard_completed_age_s","tls_remaining_days",
                "backup_retained_count","backup_age_s","restore_age_s"),
    "diagnostics": ("manifest_drift","db_integrity","public_health","guard_scan","timers"),
    "maintenance": ("maintenance","operation_idle_s","guard_skip","ef_lock"),
}
LABELS={"cpu_percent":"Host CPU","ram_used_percent":"RAM used","ram_total_bytes":"RAM total","ram_available_bytes":"RAM available",
        "app_state":"GF3 container","app_cpu_one_core_percent":"GF3 CPU (one core)","app_memory_bytes":"GF3 cgroup memory",
        "nginx_cpu_one_core_percent":"Nginx CPU (one core)","nginx_memory_bytes":"Nginx cgroup memory","nginx_state":"Nginx service",
        "ef_applied_count":"EF migrations applied","ef_applied_head":"EF latest migration","guard_completed_age_s":"Last successful Guard scan",
        "backup_retained_count":"Backups with pinned manifests","backup_age_s":"Latest retained backup age","restore_age_s":"Last verified restore age",
        "sqlite_wal_bytes":"SQLite WAL","sqlite_bytes":"SQLite file","disk_available_bytes":"Disk available","inode_available_count":"Inodes available"}

def display_number(value, unit):
    if type(value) not in (int,float):return safe(value),unit
    if unit in ("B","B/s"):
        suffix="/s" if unit=="B/s" else ""
        for u in ("B","KiB","MiB","GiB","TiB","PiB"):
            if abs(value)<1024 or u=="PiB":
                return f"{value:.2f}".rstrip("0").rstrip("."),u+suffix
            value/=1024
    return safe(value),unit

QUALITY = ("fresh","stale","unknown","unavailable","partial","error","denied","loading","disconnected")
class LabAdapter:
    mode, env, host, now, job, plan, attached = "LAB READ-ONLY", "LAB", UNKNOWN, 0, None, None, None

    def __init__(self, provider=None):
        self.provider = provider
        self.snapshot = {}
        self.state = "Unknown"
        self.timeline = {}

    def refresh(self):
        if self.provider is None:
            return
        try:
            snap = self.provider()
        except Exception:
            # Do not expose paths/credentials in raw exceptions or mislabel the old value as fresh.
            self.state, self.snapshot = "Disconnected", {}
            self.timeline.clear()
            return
        if not isinstance(snap, Mapping) or str(snap.get("environment","")).lower() != "lab":
            self.state, self.snapshot, self.host = "Denied", {}, UNKNOWN
            self.timeline.clear()
            return
        if snap.get("schema_version") != 2 or snap.get("kind") != "StatusSnapshot" or not isinstance(snap.get("signals"),Mapping):
            self.state, self.snapshot, self.host = "Unknown", {}, UNKNOWN
            self.timeline.clear()
            return
        host = safe(snap.get("host_id"),40)
        if self.host != host:
            self.timeline.clear()
        self.snapshot, self.host = snap, host
        qualities = Counter(x.get("quality","unknown") for x in snap["signals"].values() if isinstance(x, Mapping))
        self.state = ("Fresh" if qualities and set(qualities)=={"fresh"} else "Stale" if qualities and set(qualities)=={"stale"}
                      else "Partial" if qualities.get("fresh") else "Unknown")
        if snap.get("collector_state") in ("unavailable","stale"):
            self.state="Disconnected" if snap["collector_state"]=="unavailable" else "Stale"
        for key in GROUPS["monitor"]:
            sig = snap["signals"].get(key,{})
            if isinstance(sig, Mapping):
                ts = safe(sig.get("observed_at"))
                val = sig.get("value") if sig.get("quality")=="fresh" else None
                if type(val) not in (int,float):
                    val = None
                hist=self.timeline.setdefault(key,[])
                if not hist or hist[-1][0]!=ts:
                    hist.append((ts,val))
                    del hist[:-60]

    def observation_time(self):
        return self.snapshot.get("timestamp")

    def observation_age(self):
        try:
            when=datetime.fromisoformat(safe(self.observation_time()).replace("Z","+00:00"))
            seconds=(datetime.now(timezone.utc)-when).total_seconds()
            return f"{int(seconds)}s" if seconds>=0 else "Unknown"
        except (KeyError,ValueError,TypeError):
            return "Unknown"

    def stamp(self, value=None, local=False):
        ts=safe(self.observation_time(),35)
        try:
            dt=datetime.fromisoformat(ts.replace("Z","+00:00"))
            return ((dt+timedelta(hours=1)).strftime("%H:%M:%S +01:00") if local else dt.strftime("%H:%M:%S UTC"))
        except (ValueError,TypeError):
            return UNKNOWN

    def page(self, name, *, ascii_mode=False, window=0, **_):
        from .model import graph
        if name=="diagnostics" and self.snapshot:
            from gfctl.monitoring import cli_view
            report = cli_view("doctor",self.snapshot)
            findings = report.get("findings",[])
            entries=[]
            for item in findings[:128]:
                if isinstance(item,Mapping):
                    code=safe(item.get("code"),48)
                    entries.append(Row(code,code,safe(item.get("severity")),safe(item.get("explanation"))+" / "+
                                       safe(item.get("source"))+" / "+safe(item.get("next_step"))))
            if entries:
                return View("Doctor / local evidence",tuple(entries),"Diagnosing never runs a repair.")
        entries=[]
        for key in GROUPS.get(name,()):
            sig=self.snapshot.get("signals",{}).get(key,{})
            if not isinstance(sig,Mapping):
                sig={}
            quality=sig.get("quality","unknown")
            if quality not in QUALITY:
                quality="unknown"
            value=safe(sig.get("value")) if quality in ("fresh","stale") else UNKNOWN
            unit=safe(sig.get("unit"),20) if sig.get("unit") else ""
            if quality in ("fresh","stale"):
                value,unit=display_number(sig.get("value"),unit)
            prefix=""
            if name=="monitor":
                n=(8,24,60)[window%3]
                history=[v for _,v in self.timeline.get(key,[])[-n:]]
                if any(v is not None for v in history):
                    prefix=graph(history,ascii_mode)+" "
            age=UNKNOWN
            try:
                seconds=(datetime.now(timezone.utc)-datetime.fromisoformat(sig["observed_at"].replace("Z","+00:00"))).total_seconds()
                if seconds>=0: age=f"{int(seconds)}s"
            except (TypeError,ValueError,KeyError,AttributeError,OverflowError): pass
            entries.append(Row(key,LABELS.get(key,key.replace("_"," ").title()),f"{prefix}{value} {unit} [{quality}]",
                 f"Observed: {safe(sig.get('observed_at'))} | Age: {age} | Source: {safe(sig.get('source'))} | Quality: {quality}"))
        message=("No job journal, process logs or executor was supplied. No synthetic results are shown."
                 if not entries else "Only supplied LAB evidence is shown. No system control is available in this read-only client.")
        return View("Local snapshot / "+self.state,tuple(entries),message)
