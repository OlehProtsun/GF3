"""One pure diagnostic projection for installed CLI and TUI; never opens a service or file."""
from __future__ import annotations

import time

from gfctl.core import guard_telemetry as g
from gfctl.monitor_signals import epoch, sample, utc

HOST_FIELDS=("kernel_active","kernel_installed_count","kernel_installed","reboot_required","host_uptime_s",
             "systemd_state","systemd_failed_count","systemd_failed_units",
             "docker_state","docker_boot","containerd_state","containerd_boot",
             "gf3_unit_state","gf3_unit_boot","nginx_unit_state","nginx_unit_boot",
             "ssh_socket_state","ssh_socket_boot","ssh_service_state","ssh_service_boot",
             "containers_running","app_state","app_restart_policy","private_health","proxy_health",
             "https_reachable","gf3_db_health","db_connectivity","public_health",
             "backup_age_s","backup_retained_count","upload_age_s","restore_age_s",
             "auto_backup_inventory","auto_backup_count","auto_backup_age_s","auto_backup_latest_at",
             "cpu_percent","ram_used_percent","ram_available_bytes","ram_total_bytes",
             "swap_total_bytes","swap_used_bytes","disk_available_bytes","disk_free_percent","inode_available_count")
GUARD_FIELDS=("guard_timer_state","guard_timer_boot","guard_service_state","guard_cycle","guard_last_trigger_at",
              "guard_last_completed_at","guard_completed_age_s","guard_next_at","guard_due_by","guard_details")
FIRST_BACKUP_LIMIT = 2*3600  # 2 missed hourly publications, not a restored/off-host promise.

CYCLE_LABELS={
 "first_scheduled":"First run scheduled (normal startup)", "first_dispatch":"First run due; waiting for dispatch",
 "running":"Guard is running; completion not yet verified", "completed":"Completed and next run scheduled",
 "skipped":"Run skipped; no successful scan proved", "missed":"Expected Guard run not confirmed in time",
 "failed":"Guard failed", "not_installed":"Guard not installed for this profile",
 "not_scheduled":"Timer inactive; no scheduled Guard run", "unverified":"No current Guard result verified",
}

def value(signals,key):
    s=signals[key]
    return s["value"] if s["quality"]=="fresh" else None


def installed_signals(view, fields, now):
    """Cold, old and DEMO/portable evidence cannot claim a current boot state."""
    valid=(isinstance(view,dict) and view.get("schema_version")==2 and view.get("kind")=="StatusSnapshot"
           and view.get("environment")=="lab" and view.get("host_id") in ("lab-a","lab-b")
           and view.get("collector_state") in ("live","stale","unavailable"))
    source=view.get("signals") if valid and view["collector_state"]!="unavailable" else {}
    if not isinstance(source,dict):source={}
    signals={k:sample(k,source.get(k),now) for k in fields}
    if valid and view["collector_state"]!="live":
        for v in signals.values():
            if v["value"] is not None:v.update(quality="stale",error="collector_stopped_or_delayed")
    return (view["host_id"] if valid else None),signals


def guard_report(view, *, now=None):
    now=time.time() if now is None else now
    host,s=installed_signals(view,GUARD_FIELDS,now)
    cycle=value(s,"guard_cycle"); details=value(s,"guard_details")
    next_at=epoch(value(s,"guard_next_at"));due_by=epoch(value(s,"guard_due_by"))
    if cycle in {"first_scheduled","first_dispatch"}:
        # Even a fresh cache can straddle the observed due time between collector ticks.
        # Do not keep saying "scheduled in the future"; do not invent a missed run either.
        if next_at is None or due_by is None or due_by<next_at or value(s,"guard_last_completed_at") is not None or now>due_by:
            cycle="unverified"
        elif now>=next_at:
            cycle="first_dispatch"
    # Stale/foreign cache must not assert current freshness or leak earlier boot history.
    scan=(details or {}).get("scan")
    source_rows={}
    stamp=epoch(scan["at"]) if scan else None
    age=max(0,now-stamp) if stamp is not None and stamp<=now+1 else None
    for name in g.FEEDS:
        f=scan["feeds"].get(name) if scan else None
        row={"state":"unknown","age_as_of_now_s":None,"active_at_scan":None,"error":None}
        if f is not None:
            row.update(active_at_scan=f["active_at_scan"],error=f["error"])
            if age is not None and f["age_at_scan_s"] is not None:
                est=int(age+f["age_at_scan_s"])
                state=f["state_at_scan"]
                row.update(state="stale" if est>=g.FEED_TTL else state,age_as_of_now_s=est)
        source_rows[name]=row
    state=("failed" if cycle in {"failed","missed"} else "pending" if cycle in {"first_scheduled","first_dispatch","running"}
           else "attention" if cycle in {"skipped","not_scheduled"} else "partial")
    if cycle=="completed" and not all(x["state"]!="unknown" for x in source_rows.values()):state="partial"
    if cycle=="completed" and all(x["state"]!="unknown" for x in source_rows.values()):
        state="ok" if all(x["state"]=="fresh" and x["error"] is None for x in source_rows.values()) else "attention"
    if not any(v["quality"]=="fresh" for v in s.values()):state="unknown"
    if cycle=="unverified" and (details or {}).get("systemd_result") in g.FAIL_RESULTS:state="failed"
    return {"schema_version":2,"kind":"GuardReport","timestamp":utc(now),"host_id":host,"state":state,
            "cycle":cycle,"message":CYCLE_LABELS.get(cycle,"No current-boot Guard evidence"),
            "schedule":{k:s[k] for k in GUARD_FIELDS if k!="guard_details"},
            "last_scan":scan,
            "sources":source_rows,"journal_state":(details or {}).get("journal","unavailable"),
            "history":(details or {}).get("runs",[]),
            "systemd_result":(details or {}).get("systemd_result"),
            "limits":"Current boot, at most 16 sanitized notices. Counts describe the last scan, not HTTP denies. Silent lock/condition skips do not count as a successful run."}


def postboot_report(view, *, now=None):
    now=time.time() if now is None else now
    host,s=installed_signals(view,HOST_FIELDS,now)
    gd=guard_report(view,now=now)
    val=lambda k:value(s,k)
    problems=[]; attention=[]; needed=[]
    def expect(k,description):
        if val(k) is None:needed.append(description)
    def observed_failure(k,states,msg):
        if val(k) in states:problems.append(msg)
    observed_failure("systemd_state",{"degraded","maintenance","stopping","offline"},"systemd is not running normally.")
    failed=val("systemd_failed_count")
    if failed is not None and failed>0:problems.append("systemd reports failed units.")
    observed_failure("docker_state",{"inactive","failed"},"Docker is not running.")
    observed_failure("containerd_state",{"failed"},"containerd is in a failed state.")
    observed_failure("nginx_unit_state",{"failed"},"The installed Nginx proxy unit failed.")
    if val("reboot_required")=="required":attention.append("Ubuntu reports another reboot is required.")
    linux=val("kernel_active"); installed=val("kernel_installed")
    if linux is not None and installed is not None and val("kernel_installed_count")==len(installed) and linux not in installed:
        attention.append("The running kernel does not appear in the installed Linux image inventory.")
    if val("disk_free_percent") is not None and val("disk_free_percent")<=5:
        problems.append("Filesystem at or below 5% free.")
    elif val("disk_free_percent") is not None and val("disk_free_percent")<=15:
        attention.append("Filesystem at or below 15% free.")
    fenced=val("app_restart_policy")=="no" and val("gf3_unit_boot") in {"disabled","masked","static"}
    if fenced:attention.append("GF3 LAB writer does not autostart after reboot; the independent boot fence is intentional.")
    if val("app_state")=="stopped" and not fenced:
        problems.append("The enrolled GF3 container is not running.")
    if not (fenced and val("app_state")=="stopped"):
        observed_failure("private_health",{"fail"},"The GF3 app is not responding with verified health.")
        observed_failure("proxy_health",{"fail"},"The local TLS proxy does not deliver healthy GF3.")
        observed_failure("https_reachable",{"fail"},"Verified local HTTPS is unreachable.")
        observed_failure("gf3_db_health",{"fail"},"GF3 explicitly reports that its database is unavailable.")
    observed_failure("db_connectivity",{"fail"},"The independent read-only SQLite access failed.")
    if gd["state"]=="failed":problems.append(gd["message"])
    elif gd["state"]=="attention":attention.append(gd["message"] if gd["cycle"]!="completed" else "One or more Guard feeds need attention.")
    elif gd["state"] in {"unknown","partial"}:needed.append("Guard")
    inv=val("auto_backup_inventory"); b_age=val("auto_backup_age_s")
    if inv=="empty":
        attention.append("No committed automatic backup bundle found.")
    if inv=="partial":
        attention.append("The automatic backup inventory is incomplete or inconsistent.")
    if b_age is not None and b_age>FIRST_BACKUP_LIMIT:
        attention.append("Latest automatic GF3 backup is more than two hours old.")
    if inv is None:needed.append("current automatic GF3 backup metadata")
    for k,n in (("kernel_active","active kernel"),("kernel_installed","installed kernels"),("reboot_required","Ubuntu reboot marker"),
                ("systemd_state","systemd manager"),("systemd_failed_count","failed units"),
                ("docker_state","Docker service"),("docker_boot","Docker boot policy"),("app_state","GF3 running container"),
                ("app_restart_policy","GF3 restart policy"),("nginx_unit_state","Nginx unit"),("private_health","GF3 health"),
                ("https_reachable","local HTTPS"),("gf3_db_health","GF3 database health"),("cpu_percent","CPU"),
                ("ram_available_bytes","available RAM"),("swap_total_bytes","swap"),("disk_available_bytes","disk space")):
        expect(k,n)
    state=("failed" if problems else "attention" if attention else "unknown" if not any(e["quality"]=="fresh" for e in s.values())
           else "partial" if needed else "pending" if gd["state"]=="pending" else "ok")
    return {"schema_version":2,"kind":"PostbootReport","timestamp":utc(now),"host_id":host,"state":state,
            "signals":s,"guard":{"state":gd["state"],"cycle":gd["cycle"],"message":gd["message"],**gd["schedule"]},
            "failures":problems,"attention":attention,"unverified":needed,
            "scope":"Enrolled disposable workload only; Docker policy is not proof of future application start. HTTPS is local verified TLS, not Internet reachability. Retained metadata is not backup content verification, remote upload or restore proof."}
