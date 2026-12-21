"""Pure bounded Guard policy. No unit command, HTTP, journal, or file access here."""
from __future__ import annotations

import math
import re

FEEDS = ("spamhaus-v4","spamhaus-v6","blocklist-strongips")
TOTALS = ("blocked","allowed","auto","manual","events","malformed","auto_bans")
ERRORS = ("unclassified","invalid-cache","feed-refresh-failed","nginx-command","nginx-reload",
          "docker-unavailable","lock-contended","guard-error",
          "exit-code","signal","timeout","watchdog","start-limit-hit","resources","protocol",
          "oom-kill","core-dump","exec-condition","dependency","failure")
FAIL_RESULTS = frozenset(ERRORS[8:]) - {"exec-condition"}
OUTCOMES = ("completed","failed","skipped")
CYCLES = ("first_scheduled","first_dispatch","running","completed","skipped","missed","failed",
          "not_installed","not_scheduled","unverified")
UNIT_STATE = ("active","inactive","failed","activating","deactivating","reloading","maintenance","refreshing")
UNIT_FILE = ("enabled","enabled-runtime","linked","linked-runtime","alias","masked","masked-runtime",
             "static","disabled","indirect","generated","transient","bad")
RESTART = ("no","always","unless-stopped","on-failure")
UTC = r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z"
FEED_TTL = 7 * 86400
CADENCE = 300_000_000  # 5 min, in microseconds on the timer's actual monotonic clock.
SLACK = 5_000_000
RUN_LIMIT = 360_000_000 # matches the bounded oneshot, not an extra delay before flagging failure.
MAX_RUNS = 16


def count(x):
    return type(x) is int and 0<=x<=10**9


def stamp(x):
    return type(x) in (float,int) and 0<x<5_000_000_000 and math.isfinite(x)


def usec(x):
    return type(x) is int and 0<=x<2**53


def is_utc(x):
    return type(x) is str and re.fullmatch(UTC,x) is not None


def error(x):
    return x is None or type(x) is str and x in ERRORS


def wire_run(d):
    return (type(d) is dict and set(d)=={"at","outcome","error","reloaded"}
            and is_utc(d["at"]) and type(d["outcome"]) is str and d["outcome"] in OUTCOMES
            and error(d["error"]) and (type(d["reloaded"]) is bool and d["error"] is None
                 if d["outcome"]=="completed" else d["reloaded"] is None))


def wire_details(d):
    if (type(d) is not dict or set(d)!={"journal","runs","scan","systemd_result"} or
        d["journal"] not in ("available","unavailable") or type(d["runs"]) is not list or
        len(d["runs"])>MAX_RUNS or not all(wire_run(v) for v in d["runs"]) or
        not error(d["systemd_result"]) and d["systemd_result"]!="success" or
        d["journal"]=="unavailable" and (d["runs"] or d["scan"] is not None)):
        return False
    s=d["scan"]
    if s is None:return True
    return (type(s) is dict and set(s)=={"at","reloaded","totals","feeds"} and is_utc(s["at"])
            and type(s["reloaded"]) is bool and type(s["totals"]) is dict and set(s["totals"])==set(TOTALS)
            and all(v is None or count(v) for v in s["totals"].values())
            and type(s["feeds"]) is dict and set(s["feeds"])<=set(FEEDS)
            and all(type(f) is dict and set(f)=={"age_at_scan_s","active_at_scan","state_at_scan","error"}
                    and (f["age_at_scan_s"] is None or count(f["age_at_scan_s"])) and count(f["active_at_scan"])
                    and f["state_at_scan"] in ("fresh","stale","unknown","inactive") and error(f["error"])
                    for f in s["feeds"].values()))


def assess(timer, service, *, now_us, schedule=None, execution=None, last=None, latest=None):
    """Assess one current-boot observation; absence of evidence never becomes a passing scan."""
    ta=timer.get("ActiveState");sa=service.get("ActiveState");result=service.get("Result")
    if timer.get("LoadState")=="not-found" or service.get("LoadState")=="not-found":
        return "not_installed"
    if ta=="failed" or sa=="failed" or result in FAIL_RESULTS:
        return "failed"
    if timer.get("LoadState")!="loaded" or service.get("LoadState")!="loaded":
        return "unverified"
    if result=="exec-condition" and sa=="inactive":
        return "skipped"
    if ta not in {"active","activating","reloading"}:
        return "not_scheduled" if ta=="inactive" else "unverified"
    if not schedule or not execution:return "unverified"
    start,exit_=execution
    activated,due,trigger,accuracy,cadence=schedule
    if not all(usec(v) for v in (activated,due,trigger,accuracy,start,exit_,now_us)):
        return "unverified"
    if not 0<activated<=now_us+SLACK or trigger>now_us+SLACK or start>now_us+SLACK or exit_>now_us+SLACK:
        return "unverified"

    in_progress=sa=="activating" or sa=="active" and service.get("SubState") in {"running","start","start-pre","start-post"}
    if in_progress:
        when=max(start,trigger)
        return "missed" if when and now_us>when+RUN_LIMIT+SLACK else "running"

    newest_start=max(start,trigger)
    if latest and (not newest_start or latest["monotonic_usec"]>=newest_start) and latest["outcome"] in {"failed","skipped"}:
        return latest["outcome"]
    if not cadence or result!="success":
        return "unverified"
    allowed=CADENCE+accuracy+SLACK
    if trigger==start==exit_==0 and last is None:
        # A future actual scheduled elapse AT the expected activation deadline is required.
        # An absent NextElapse, or a later rescheduled event, is not startup grace.
        earliest=activated+CADENCE-SLACK
        latest=activated+allowed
        if due and earliest<=due<=latest:
            if now_us<due:return "first_scheduled"
            # NextElapse is the earliest instant; systemd coalesces within AccuracySec.
            if now_us<=min(latest,due+accuracy+SLACK):return "first_dispatch"
            return "missed"
        return "missed" if now_us>latest else "unverified"

    if (not last or not newest_start or last["monotonic_usec"]<newest_start or not exit_
        or not start or exit_<start or last["monotonic_usec"]>exit_+SLACK):
        # A timer fire, ExecMainStatus=0, or a silently contended flock is not a completed Guard scan.
        return "missed" if (newest_start and now_us>newest_start+RUN_LIMIT+SLACK) or (due and now_us>due+accuracy+SLACK) else "unverified"
    if due and (now_us>due+accuracy+SLACK or due>max(activated,exit_)+allowed):
        return "missed"
    if now_us>max(activated,exit_)+allowed:
        return "missed"
    return "completed" if due else "unverified"
