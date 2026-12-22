"""Retained, sanitized installed Logs app view. No I/O or service arguments."""
from datetime import datetime, timezone

from gfctl.contracts import utc
from gfctl.core import guard_telemetry as g
from gfctl.core.lab import Blocked
from gfctl.core.log_evidence import CODES, HOSTS, checked_checkpoints
from gfctl.core.op_pages import STATES
from gfctl.monitor_signals import SPECS
from .model import Row, View

QUERY_LIMIT=96
APP="GF3 runtime logs unavailable: no verified sanitized source is enrolled."
NGINX="Nginx runtime logs unavailable: no verified sanitized source is enrolled."
GUARD_SOURCE=SPECS["guard_details"]
UNAVAILABLE="unavailable (no verified current evidence)"


def guard_events(snapshot,now):
    if (type(snapshot) is not dict or snapshot.get("kind")!="StatusSnapshot" or snapshot.get("schema_version")!=2
        or snapshot.get("host_id") not in HOSTS or snapshot.get("environment")!="lab"
        or type(snapshot.get("signals")) is not dict):
        return UNAVAILABLE, ()
    health=snapshot.get("collector_state")
    if health=="stale":
        return "stale (not shown)", ()
    if health!="live":
        return UNAVAILABLE, ()
    try:
        # Stock monitor marks its 2 s cache stale after three intervals; allow only
        # its subsecond UTC rounding and a small wall-clock skew at read time.
        age=(now-utc(snapshot["timestamp"])).total_seconds()
        if age>7:return "stale (not shown)", ()
        if age< -2:return UNAVAILABLE, ()
        sig=snapshot["signals"]["guard_details"]
        if (type(sig) is not dict or set(sig)!={"source","unit","observed_at","value","quality","error"}
            or sig["source"]!=GUARD_SOURCE.source or sig["unit"]!=GUARD_SOURCE.unit):
            return UNAVAILABLE, ()
        if sig["quality"]=="stale":
            return "stale (not shown)", ()
        if sig["quality"]!="fresh" or sig["error"] is not None:
            return UNAVAILABLE, ()
        seen_at=utc(sig["observed_at"]); age=(now-seen_at).total_seconds()
        if age>2*GUARD_SOURCE.interval:return "stale (not shown)", ()
        if age< -2:return UNAVAILABLE, ()
        details=sig["value"]
        if not g.wire_details(details) or details["journal"]!="available":
            return UNAVAILABLE, ()
        findings=[]; seen=set()
        for i,event in enumerate(reversed(details["runs"])):
            at=utc(event["at"])
            if not -2<=(seen_at-at).total_seconds()<=86402:
                return UNAVAILABLE, ()
            outcome=event["outcome"]
            status={"completed":"Completed","failed":"Failed","skipped":"Skipped"}[outcome]
            message=("Reload recorded" if event["reloaded"] else "Reload not recorded" if outcome=="completed"
                     else event["error"] or "No classified reason")
            key=f"guard-{event['at']}-{outcome}-{event['error']}-{event['reloaded']}"
            if key not in seen:
                seen.add(key)
                findings.append((at,i,Row(key,f"Guard / {status}",event["at"],message)))
        return ("current boot; sanitized runs" if findings else "current boot; no retained runs"), tuple(findings)
    except (ValueError,TypeError,KeyError,RecursionError):
        return UNAVAILABLE, ()


def job_events(snapshot,checkpoints,now):
    if (type(snapshot) is not dict or snapshot.get("kind")!="StatusSnapshot"
        or snapshot.get("schema_version")!=2 or snapshot.get("environment")!="lab"):
        return UNAVAILABLE, ()
    try:
        rows=checked_checkpoints(checkpoints,snapshot.get("host_id"),now=now)
        return ("retained durable heads" if rows else "no retained durable heads"), tuple(
            (utc(e["at"]),e["seq"],Row(f"job-{e['seq']}","Job / "+STATES[e["phase"]],e["at"],
                ((e["action"]+" / ") if e["action"] else "")+CODES.get(e["code"],"Recorded checkpoint")))
            for e in rows)
    except (Blocked,ValueError,TypeError,KeyError,RecursionError):
        return UNAVAILABLE, ()


def view(snapshot,checkpoints,*,log_source="All",query="",now=None,**_):
    if log_source in ("app","nginx"):
        return View("Installed LAB / "+("GF3 runtime" if log_source=="app" else "Nginx runtime"),(),
                    APP if log_source=="app" else NGINX)
    if log_source not in ("All","guard","jobs"):
        return View("Installed LAB / unknown source",(),"Unknown log source; unavailable.")
    now=datetime.now(timezone.utc) if now is None else now
    guard_state,guard_rows=guard_events(snapshot,now) if log_source!="jobs" else ("",())
    job_state,job_rows=job_events(snapshot,checkpoints,now) if log_source!="guard" else ("",())
    name={"All":"Available sanitized sources","guard":"Guard run events","jobs":"Job checkpoints"}[log_source]
    note="; ".join(k+": "+v for k,v in (("Guard",guard_state),("Jobs",job_state)) if v)+"."
    if log_source=="All":note+=" GF3/Nginx runtime logs unavailable."
    if log_source=="jobs":note+=" Not application logs; History opens an exact operation."
    if type(query) is not str or len(query)>QUERY_LIMIT:
        return View(name,(),note+" Search is limited to 96 characters on this screen.")
    needle=query.strip().casefold()
    rows=tuple(row for _,_,row in sorted((*guard_rows,*job_rows),key=lambda e:(e[0],e[1],e[2].key))
               if not needle or needle in f"{row.caption} {row.value} {row.detail}".casefold())
    if needle and not rows:note+=" No retained entries match this filter."
    return View(name,rows,note)
