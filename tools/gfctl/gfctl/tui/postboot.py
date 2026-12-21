"""Read-only installed views of the same reports used by CLI and the local socket cache."""
from __future__ import annotations

from gfctl.postboot import guard_report,postboot_report
from .lab import display_number
from .model import Row,View,UNKNOWN

CHECKS=(
 ("kernel_active","Running kernel"),("kernel_installed_count","Installed kernels (count)"),("kernel_installed","Installed kernel releases"),
 ("reboot_required","Ubuntu reboot marker"),("host_uptime_s","Uptime since this boot"),
 ("systemd_state","systemd status"),("systemd_failed_count","Failed units (count)"),("systemd_failed_units","Failed unit names"),
 ("docker_state","Docker service"),("docker_boot","Docker boot setting"),("containerd_state","containerd"),
 ("gf3_unit_state","GF3 unit"),("gf3_unit_boot","GF3 unit boot setting"),("app_state","Enrolled GF3 container"),
 ("app_restart_policy","GF3 Docker restart policy"),("containers_running","Enrolled running containers"),
 ("nginx_unit_state","Local Nginx"),("nginx_unit_boot","Nginx boot setting"),("ssh_socket_state","SSH socket"),
 ("ssh_socket_boot","SSH socket boot setting"),("ssh_service_state","SSH service"),
 ("private_health","GF3 private health"),("https_reachable","Verified local HTTPS"),("proxy_health","GF3 through local HTTPS"),
 ("gf3_db_health","GF3 database via API"),("db_connectivity","Independent SQLite access"),("public_health","External health"),
 ("auto_backup_latest_at","Latest automatic GF3 backup"),("auto_backup_age_s","Automatic backup age"),
 ("auto_backup_inventory","Automatic backup inventory"),("auto_backup_count","Automatic backup bundles"),
 ("backup_age_s","Latest gfctl vault backup age"),("upload_age_s","Verified off-host upload age"),("restore_age_s","Verified restore age"),
 ("cpu_percent","CPU"),("ram_used_percent","RAM used"),("ram_available_bytes","RAM available"),("ram_total_bytes","RAM total"),
 ("swap_used_bytes","Swap used"),("swap_total_bytes","Swap total"),("disk_available_bytes","Disk available"),
 ("disk_free_percent","Disk free"),("inode_available_count","Inodes available"),
)
GUARD=(
 ("guard_last_completed_at","Last completed run"),("guard_next_at","Next scheduled run"),("guard_due_by","Dispatch grace ends"),
 ("guard_last_trigger_at","Last timer trigger"),
 ("guard_timer_state","Guard timer state"),("guard_timer_boot","Guard timer boot setting"),("guard_service_state","Guard service"),
)
TOTALS=(
 ("blocked","Unique blocked networks"),("allowed","Unique allowed networks"),("auto","Active automatic bans"),
 ("manual","Active manual bans"),("events","Log events in last scan"),("malformed","Malformed events"),
 ("auto_bans","New automatic bans in last scan"),
)


def row(k,label,s,message=""):
    quality=s["quality"];v=s["value"]; unit=s["unit"]
    if quality not in ("fresh","stale") or v is None:
        text=UNKNOWN
    elif isinstance(v,list):
        text="None observed" if not v else ", ".join(v)
    elif unit=="s":
        val=int(v)
        text=f"{val//3600} h {(val//60)%60} min" if val>=3600 else f"{val//60} min {val%60} s" if val>=60 else f"{val} s"
    elif k=="reboot_required" and v=="not_requested":text="No reboot requested by Ubuntu"
    elif k=="reboot_required" and v=="required":text="Reboot required"
    else:
        text,u=display_number(v,unit)
        if u not in {"UTC","state","policy","release","release list","unit list"}:text+=f" {u}"
    return Row(k,label,text+(f" [{quality}]" if quality!="fresh" else ""),
               (message+" / " if message else "")+f"Source: {s['source']} / Observed: {s['observed_at'] or UNKNOWN}")


def status_row(k,label,report):
    return Row(k,label,report["state"].capitalize(),
               " ".join((report["failures"]+report["attention"]+report["unverified"])[:5]) or "Current boot diagnostics.")


def boot_view(snap):
    d=postboot_report(snap);s=d["signals"];gd=d["guard"]
    quantities=[]
    for k,n in CHECKS:
        if k=="kernel_installed" and s["kernel_installed_count"]["value"] is not None and type(s[k]["value"]) is list:
            total=s["kernel_installed_count"]["value"]
            m=f"Showing {len(s[k]['value'])} of {total} installed images. Inventory is not bootability proof."
        elif k=="systemd_failed_units" and s["systemd_failed_count"]["value"] is not None and type(s[k]["value"]) is list:
            total=s["systemd_failed_count"]["value"]; m=f"Showing {len(s[k]['value'])} of {total} failed units."
        elif k=="app_restart_policy":m="From the observed enrolled container, not Compose defaults."
        elif k in {"auto_backup_count","auto_backup_latest_at","auto_backup_age_s","backup_age_s"}:
            m="Metadata only: file sizes/inventory, not a hash check or test restore."
        else:m=""
        quantities.append(row(k,n,s[k],m))
    guard_rows=tuple(row(k,n,gd[k], "Timer trigger alone is not a successful Guard run.") for k,n in GUARD[:4])
    return View("Automatic read-only post-reboot checks",(
        status_row("postboot-summary","Post-reboot result",d),Row("guard-boot","Guard startup",gd["message"],"Press G for feed details and run history."),
        *guard_rows,*quantities),"Local observations only. No restarts, resets, backups, or deploys are triggered by opening this view.")


def dashboard_boot_rows(snap):
    d=postboot_report(snap);gd=d["guard"]
    return (status_row("postboot-summary","Post-reboot checks (B)",d),Row("guard-boot","Guard startup (G)",gd["message"],"Open Guard to see its schedule and latest successful scan."))


def guard_view(snap):
    d=guard_report(snap);s=d["schedule"]; view=[
       Row("guard-summary","Guard status",d["message"],d["limits"]),
       *[row(k,n,s[k],"A timer trigger can be skipped.") for k,n in GUARD],
       Row("guard-systemd","systemd result",d["systemd_result"] or UNKNOWN,"Execution result only. Exit 0 without Guard JSON does not prove a scan."),
    ]
    scan=d["last_scan"]
    view.append(Row("guard-totals","Counts as of",scan["at"] if scan else UNKNOWN,
                    "The totals describe the latest known completed scan. Blocked is a network count, not denied HTTP traffic."))
    for k,n in TOTALS:
        v=scan["totals"][k] if scan else None
        view.append(Row(k,n,str(v) if v is not None else UNKNOWN,"As of the completed Guard scan, not a rolling request total."))
    for name,r in d["sources"].items():
        age=r["age_as_of_now_s"]
        age_text=f"{age//86400}d {(age%86400)//3600}h {(age%3600)//60}m" if age is not None else UNKNOWN
        count=r["active_at_scan"]; n=str(count) if count is not None else UNKNOWN
        view.append(Row("feed:"+name,name,r["state"].capitalize()+" / "+age_text,
                        f"Active networks at last scan: {n} / Source error: {r['error'] or ('none' if count is not None else UNKNOWN)}"))
    if scan:
        view.append(Row("guard-reload","Configuration reload","Reloaded" if scan["reloaded"] else "Not needed",
                        "A non-skipped completed scan need not reload unchanged rules."))
    view.append(Row("guard-history","Current-boot history",str(len(d["history"])) if d["journal_state"]=="available" else UNKNOWN,d["limits"]))
    for i,r in enumerate(d["history"]):
        view.append(Row("guard-run-"+str(i),r["outcome"].capitalize(),r["at"],
                        "Error: "+r["error"] if r["error"] else "Reload applied" if r["reloaded"] else
                        "Rules unchanged" if r["outcome"]=="completed" else "No completed scan verified"))
    return View("Guard schedule, sources and bounded executions",tuple(view),
                "No raw logs, IPs, rule contents, feed downloads or Guard starts. Source age is updated from the last successful observation.")
