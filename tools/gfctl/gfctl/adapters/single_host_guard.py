"""Read the pinned v1 Guard's current-boot journal without exposing native messages."""
from __future__ import annotations

import json
import re
import subprocess
import time

from gfctl.adapters.monitor_sources import reading
from gfctl.adapters.postboot_sources import run
from gfctl.core.backup_fs import pairs
from gfctl.core import guard_telemetry as g
from gfctl.core.lab import Blocked
from gfctl.monitor_signals import utc

UNIT="gf3-guard.service"
BOUND=32
DAY_US=86_400_000_000
RUN_ID=re.compile(r"[0-9a-f]{32}")
STAMP=re.compile(r"[0-9]{1,19}")
FILTER=r'("outcome": *"completed"|^GF3 guard: |^\{"status": "another guard run holds the lock"\}$)'


def need(v):
    if not v:
        raise Blocked("no verified Guard journal event")


def redact(raw, *, feed=False):
    if raw is None:
        return None
    if type(raw) is not str:
        return "unclassified"
    if feed:
        if raw=="invalid cache":
            return "invalid-cache"
        return "feed-refresh-failed" if raw.startswith("feed refresh failed (") else "unclassified"
    for prefix,label in (("Nginx command","nginx-command"),("Nginx did not start new workers","nginx-reload"),
                         ("Docker CLI unavailable","docker-unavailable"),("Deployment guard could not acquire","lock-contended")):
        if raw.startswith(prefix):
            return label
    return "guard-error"


def one(line, *, boot, now, mono):
    row=json.loads(line,object_pairs_hook=pairs)
    need(type(row) is dict and row.get("_BOOT_ID")==boot.replace("-",""))
    t=row.get("__REALTIME_TIMESTAMP")
    m=row.get("__MONOTONIC_TIMESTAMP")
    raw=row.get("MESSAGE")
    need(type(t) is str and STAMP.fullmatch(t) and type(m) is str and STAMP.fullmatch(m) and
         type(raw) is str and 0<len(raw)<=4096)
    at,us=int(t)/1e6,int(m)
    need(now-86400<at<=now+1 and 0<us<=mono and mono-us<=DAY_US and abs(now-at-(mono-us)/1e6)<=4)
    event={"at":utc(at),"outcome":"failed","error":None,"reloaded":None}
    if raw.startswith("GF3 guard: "):
        event["error"]=redact(raw[len("GF3 guard: "):])
        return us,event,None,None
    d=json.loads(raw,object_pairs_hook=pairs)
    need(type(d) is dict)
    if d=={"status":"another guard run holds the lock"}:
        event.update(outcome="skipped",error="lock-contended")
        return us,event,None,None
    need(d.get("outcome")=="completed" and "last_error" in d and type(d.get("last_run_id")) is str and
         RUN_ID.fullmatch(d["last_run_id"]) and type(d.get("reloaded")) is bool)
    event["error"]=redact(d["last_error"])
    if event["error"] is not None:
        return us,event,None,d["last_run_id"]
    event.update(outcome="completed",reloaded=d["reloaded"])
    totals={k:d.get(k) if g.count(d.get(k)) else None for k in g.TOTALS}
    feeds={}
    if type(d.get("sources")) is dict:
        for name in g.FEEDS:
            f=d["sources"].get(name)
            if (type(f) is not dict or not {"age_seconds","active","stale","last_error"}<=f.keys() or
                type(f["stale"]) is not bool or not g.count(f["active"]) or
                f["age_seconds"] is not None and not g.count(f["age_seconds"])):
                continue
            age=f["age_seconds"]
            state=("inactive" if not f["active"] else "stale" if f["stale"] else
                   "unknown" if age is None else "stale" if age>g.FEED_TTL else "fresh")
            feeds[name]={"age_at_scan_s":age,"active_at_scan":f["active"],
                         "state_at_scan":state,"error":redact(f["last_error"],feed=True)}
    return us,event,{"at":event["at"],"reloaded":event["reloaded"],"totals":totals,"feeds":feeds},d["last_run_id"]


def project(text, *, boot, now, mono):
    if type(text) is not str or len(text)>131072:
        return {}
    collected=[]
    for line in text.splitlines()[:BOUND]:
        if not 0<len(line)<=8192:
            continue
        try:
            collected.append(one(line,boot=boot,now=now,mono=mono))
        except (Blocked,ValueError,TypeError,KeyError,RecursionError):
            continue
    collected.sort(key=lambda t:t[0],reverse=True)
    ids=set(); seen=set(); events=[]; scan=None
    for usec,event,current,rid in collected:
        if usec in seen or rid is not None and rid in ids:
            continue
        seen.add(usec)
        if rid is not None:
            ids.add(rid)
        if len(events)<g.MAX_RUNS:
            events.append(event)
        if scan is None and current is not None:
            scan=current
    details={"journal":"available","runs":events,"scan":scan,"systemd_result":None}
    need(g.wire_details(details))
    out={"guard_details":reading(details,now)}
    if scan is not None:
        out["guard_last_completed_at"]=reading(scan["at"],now)
    return out


def capture(boot):
    now,mono=time.time(),time.monotonic_ns()//1000
    try:
        # Journal's trusted unit, transport, UID and *kernel* boot metadata are
        # filters; a user-supplied log message can never choose them.
        data=run(["/usr/bin/journalctl","--system","--boot","--no-pager","--since=-1day","--reverse",
                  "--lines=32","--output=json",
                  "--output-fields=MESSAGE,__REALTIME_TIMESTAMP,__MONOTONIC_TIMESTAMP,_BOOT_ID",
                  "--grep="+FILTER,f"_SYSTEMD_UNIT={UNIT}","_TRANSPORT=stdout","_UID=0"],
                 limit=131072)
        return project(data,boot=boot,now=now,mono=mono)
    except (Blocked,OSError,ValueError,TypeError,KeyError,RecursionError,subprocess.SubprocessError):
        return {}
