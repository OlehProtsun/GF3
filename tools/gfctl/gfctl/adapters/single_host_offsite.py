"""One-host, disabled-until-enrolled backup orchestration. Never opens a live DB or overwrites a restore.
Effect authority comes from the concrete repository, not from TUI, labels or a caller-provided boolean.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
import json
import math
import os
from pathlib import Path
import tempfile
import time
import uuid

from gfctl.adapters import offsite_point as point, offsite_restic as transport
from gfctl.core import backup_fs as fs
from gfctl.core import single_host_retention as r
from gfctl.core.lab import atomic_json
from gfctl.core.locks import file_lock

HOME = Path("/var/lib/gfctl-v2-offsite")
EVENTS = {"backup-failed","restore-failed","capacity-hold","offsite-unavailable","verification-failed","unresolved-operation","backup-overdue",
          "high-water","no-restored-point","stale-observation","unavailable","operation-error",
          "weekly-verification-overdue","enrollment-renewal-due"}
RENEW_LEAD = timedelta(days=3)
# The hourly timer fires at :20; one cycle to capture and verify before alarming for a scheduled week.
WEEK_GRACE = timedelta(hours=1)
MAX_STATUS_AGE = 4200
STATUS_KEYS = ("observed_utc","last_success_utc","rpo_seconds","missed_hours","last_restore_utc","rto_seconds",
               "snapshots","weekly","used_bytes","free_bytes","capacity_bytes","high_water",
               "growth_bytes_per_day","days_to_full","last_gap","last_verified_weekly_utc","last_weekly_restore_utc","weekly_deadline_utc",
               "enrollment_expires_utc","pending_upload")
def unknown():
    return dict.fromkeys(STATUS_KEYS) | {"state":"unknown","reason":"unavailable","rpo_target_seconds":3600,"history":[]}


@contextmanager
def worker_lock(home):
    fs.private(home,True)
    # A legacy/quarantine marker is not authority to assume an earlier transaction finished.
    fs.need(not os.path.lexists(home/".gfctl-mutation"),"recovery of an interrupted request required")
    with file_lock(home/"worker.lock"):
        fs.private(home/"worker.lock")
        yield


def _state(home, repo):
    path = fs.private(home, True)/"ledger.json"
    legacy={"version","repo","points","drills","pending","samples"}
    if not os.path.lexists(path):
        return {"version":2,"repo":repo,"points":{},"drills":{},"pending":None,"samples":[],
                "first_hourly_utc":None,"last_gap":None}
    d=fs.read_json(fs.private(path),limit=32<<20)
    fs.need(type(d) is dict and type(d.get("version")) is int and
            ((d["version"]==1 and set(d)==legacy) or
             (d["version"]==2 and set(d)==legacy|{"first_hourly_utc","last_gap"})) and
            d["repo"]==repo and type(d["points"]) is dict and type(d["drills"]) is dict
            and type(d["samples"]) is list and len(d["samples"])<=31, "unknown or changed backup ledger")
    if d["version"]==1:
        # Legacy expiry can leave sparse receipts. Do not invent historical missed slots from those gaps.
        hours=[r.when(row["captured_utc"]) for row in d["points"].values() if "hourly" in row["classes"]]
        d.update(version=2,first_hourly_utc=r.stamp(min(hours)) if hours else None,last_gap=None)
    if d["first_hourly_utc"] is not None:r.when(d["first_hourly_utc"])
    if d["last_gap"] is not None:_valid_gap(d["last_gap"])
    return d


def _save(home,d):
    fs.need(len(r.canonical(d)) < 32<<20, "receipt ledger reached qualified capacity")
    atomic_json(home/"ledger.json",d)


def _ago(at,now):
    elapsed=(now-r.when(at)).total_seconds()
    fs.need(elapsed>=0,"future evidence")
    return int(elapsed)


def _gap(a,b):
    # Count whole unrepresented UTC slots, not seconds of execution jitter.
    start,end=r.when(a),r.when(b)
    fs.need(end>=start,"capture time moved backwards; receipt not reconciled")
    floor=lambda dt:dt.replace(minute=0,second=0,microsecond=0)
    missing=(floor(end)-floor(start))//timedelta(hours=1)-1
    return {"after_utc":a,"resumed_utc":b,"missing_slots":missing} if missing>0 else None


def _valid_gap(g):
    fs.need(type(g) is dict and set(g)=={"after_utc","resumed_utc","missing_slots"} and
            type(g["missing_slots"]) is int and _gap(g["after_utc"],g["resumed_utc"])==g,"invalid gap receipt")


def _weekly_deadline(anchor, policy, verified):
    t=r.when(anchor);p=r.policy(policy)
    # classes_at allows one completed weekly per ISO week. A newly signed later day/hour does not
    # create a second due weekly in a week already verified under the former policy.
    due=(t+timedelta(days=p["week_day_utc"]-t.weekday()+(7 if verified else 0))).replace(
        hour=p["night_hour_utc"],minute=0,second=0,microsecond=0)
    if not verified:due=max(due,t) # a genuinely new enrollment gets one timer cycle
    return r.stamp(due+WEEK_GRACE)


def _pending_projection(p):
    if type(p) is not dict or p.get("op")!="backup":return None
    r.when(p["captured_utc"]);r.labels(p["classes"],p["manifest"])
    return {"captured_utc":p["captured_utc"],"manifest":p["manifest"]}


def _warnings(value,now):
    if value["state"] not in ("ok","warning") or value["reason"] not in (None,"no-restored-point"):return
    if value["weekly_deadline_utc"] and now>=r.when(value["weekly_deadline_utc"]):
        value.update(state="warning",reason="weekly-verification-overdue")
    elif value["enrollment_expires_utc"] and r.when(value["enrollment_expires_utc"])-now<=RENEW_LEAD:
        value.update(state="warning",reason="enrollment-renewal-due")


def _summary(d, now, cap, raw, policy=r.DEFAULT, enrollment_expires_utc=None):
    out=unknown();out.update(state="ok",reason=None,observed_utc=r.stamp(now))
    ids = r.inventory(raw,d["repo"],d["points"])
    ordered=sorted(d["points"].values(),key=lambda x: (r.when(x["captured_utc"]),x["snapshot"]),reverse=True)
    drills=list(d["drills"].values())
    verified=max(drills,key=lambda x:(r.when(x["restored_utc"]),x["snapshot"]),default=None)
    out.update(snapshots=len(ids),weekly=sum("weekly" in x["classes"] for x in ordered))
    for x in ordered[:12]:
        out["history"].append({k:x[k] for k in ("snapshot","classes","captured_utc")} |
                              {"protected":bool({"weekly","pre-deploy"} & set(x["classes"])) or
                               bool(verified and verified["snapshot"]==x["snapshot"]) or x is ordered[0]})
    if ordered:
        at=ordered[0]["captured_utc"];s=_ago(at,now)
        out.update(last_success_utc=at,rpo_seconds=s,missed_hours=s//3600 if s>3600 else 0)
    if verified:
        out.update(last_restore_utc=verified["restored_utc"],rto_seconds=verified["rto_seconds"])
    weeks=[row for row in ordered if "weekly" in row["classes"] and row["snapshot"] in d["drills"]]
    if weeks:
        w=weeks[0];proof=d["drills"][w["snapshot"]]
        fs.need(proof["repo"]==d["repo"] and proof["snapshot"]==w["snapshot"] and proof["manifest"]==w["manifest"]
                and r.when(w["captured_utc"])<=r.when(proof["restored_utc"])<=now, "unbound weekly verification")
        out.update(last_verified_weekly_utc=w["captured_utc"],last_weekly_restore_utc=proof["restored_utc"])
    anchor=out["last_verified_weekly_utc"] or d.get("first_hourly_utc")
    if anchor:out["weekly_deadline_utc"]=_weekly_deadline(anchor,policy,bool(weeks))
    if d.get("last_gap") is not None:_valid_gap(d["last_gap"]);out["last_gap"]=d["last_gap"]
    if enrollment_expires_utc is not None:
        r.when(enrollment_expires_utc);out["enrollment_expires_utc"]=enrollment_expires_utc
    if cap is not None:
        used,free,total=cap
        fs.need(all(type(n) is int and n>=0 for n in cap) and total>0 and used+free<=total,
                "invalid observed quota")
        out.update(used_bytes=used,free_bytes=free,capacity_bytes=total,high_water=(free < total//5))
        samples={s[0]:s[1] for s in d["samples"]};samples[now.date().isoformat()]=used
        d["samples"]=[list(kv) for kv in sorted(samples.items())[-30:]]
        if len(d["samples"])>1:
            a,b=d["samples"][0],d["samples"][-1]
            days=(datetime.fromisoformat(b[0])-datetime.fromisoformat(a[0])).days
            if days>0:
                rate=(b[1]-a[1])/days
                out.update(growth_bytes_per_day=round(rate),days_to_full=round(free/rate,1) if rate>0 else None)
    if d["pending"]:out.update(state="hold",reason="unresolved-operation")
    elif not verified:out.update(state="warning",reason="no-restored-point")
    elif out["high_water"]:out.update(state="warning",reason="high-water")
    elif not ordered or out["rpo_seconds"]>3600:out.update(state="warning",reason="backup-overdue")
    _warnings(out,now)
    return out


def _project_status(value, now):
    """Treat the on-disk summary as untrusted input. Never pass arbitrary strings into TUI/mail."""
    u=unknown()
    additions={"last_gap","last_verified_weekly_utc","last_weekly_restore_utc","weekly_deadline_utc","enrollment_expires_utc","pending_upload"}
    if type(value) is dict and set(value)==set(u)-additions:
        value=value|dict.fromkeys(additions)  # legacy projection: no fabricated deadline or history
    fs.need(type(value) is dict and set(value)==set(u) and value["state"] in {"ok","unknown","warning","hold"}
            and (value["reason"] is None or value["reason"] in EVENTS) and value["rpo_target_seconds"]==3600,
            "invalid public summary")
    for k in ("weekly_deadline_utc","enrollment_expires_utc"):
        if value[k] is not None:r.when(value[k])
    if value["pending_upload"] is not None:
        pend=value["pending_upload"]
        fs.need(type(pend) is dict and set(pend)=={"captured_utc","manifest"} and
                type(pend["manifest"]) is str and r.HEX.fullmatch(pend["manifest"]),"invalid pending summary")
        _ago(pend["captured_utc"],now)
    if value["last_gap"] is not None:
        _valid_gap(value["last_gap"]);_ago(value["last_gap"]["resumed_utc"],now)
    for k in ("observed_utc","last_success_utc","last_restore_utc","last_verified_weekly_utc","last_weekly_restore_utc"):
        if value[k] is not None:_ago(value[k],now)
    for k in ("rpo_seconds","missed_hours","snapshots","weekly","used_bytes","free_bytes","capacity_bytes"):
        fs.need(value[k] is None or type(value[k]) is int and 0<=value[k]<2**63,"invalid statistic")
    for k in ("rto_seconds","days_to_full","growth_bytes_per_day"):
        fs.need(value[k] is None or type(value[k]) in (int,float) and math.isfinite(value[k]) and
                abs(value[k])<2**63 and (k=="growth_bytes_per_day" or value[k]>=0),"invalid estimate")
    fs.need(value["high_water"] is None or type(value["high_water"]) is bool,"invalid capacity state")
    fs.need(type(value["history"]) is list and len(value["history"])<=12,"invalid history")
    for x in value["history"]:
        fs.need(set(x)=={"snapshot","classes","captured_utc","protected"} and r.HEX.fullmatch(str(x["snapshot"]))
                and type(x["protected"]) is bool,"invalid history row")
        r.labels(x["classes"],"0"*64);_ago(x["captured_utc"],now)
    value=dict(value)
    if value["last_success_utc"] is not None:
        gap=_ago(value["last_success_utc"],now)
        value.update(rpo_seconds=gap,missed_hours=gap//3600 if gap>3600 else 0)
        if gap>3600 and value["state"]=="ok":value.update(state="warning",reason="backup-overdue")
    if value["observed_utc"] is None or _ago(value["observed_utc"],now)>MAX_STATUS_AGE:
        value.update(state="hold" if value["state"]=="hold" else "warning",reason="stale-observation",
                     used_bytes=None,free_bytes=None,capacity_bytes=None,snapshots=None,weekly=None,high_water=None,
                     days_to_full=None,growth_bytes_per_day=None)
    _warnings(value,now)
    return value


def read_status(now=None):
    """Nonblocking read; never runs a process, probes storage, or guesses an unreported value."""
    try:
        # Fixed root-owned ancestry; mode checked independently even if operator is nonroot.
        from gfctl.adapters.installed_identity import trusted_file
        value=json.loads(trusted_file(HOME/"status.json",16384),object_pairs_hook=fs.pairs)
        if now is None:now=datetime.now(timezone.utc)
        elif type(now) in (float,int):now=datetime.fromtimestamp(now,timezone.utc)
        return _project_status(value,now)
    except (ValueError,OSError,RuntimeError,TypeError,KeyError,OverflowError,RecursionError):return unknown()


def _publish_status(home, d, now, repo, policy=r.DEFAULT, enrollment_expires_utc=None):
    out=_summary(d,now,repo.capacity(),repo.inventory(),policy,enrollment_expires_utc)
    _save(home,d)
    atomic_json(home/"status.json",out)
    return out


def failure(home, now, code, enrollment_expires_utc=None, pending=None):
    fs.need(code in EVENTS,"unknown outcome")
    try:
        old=_project_status(fs.read_json(fs.private(home/"status.json"),16384),now)
    except (ValueError,OSError,TypeError,KeyError,RecursionError):old=unknown()
    if enrollment_expires_utc is not None:
        r.when(enrollment_expires_utc);old["enrollment_expires_utc"]=enrollment_expires_utc
    try:old["pending_upload"]=_pending_projection(pending)
    except (ValueError,TypeError,KeyError):old["pending_upload"]=None
    old.update(state="hold",reason=code,observed_utc=r.stamp(now),snapshots=None,weekly=None,used_bytes=None,
               capacity_bytes=None,free_bytes=None,high_water=None,growth_bytes_per_day=None,days_to_full=None)
    atomic_json(home/"status.json",old)


def _match(repo, row, raw):
    matches=[v["id"] for v in raw if v.get("hostname")=="gfctl-one-host" and
             sorted(v.get("tags",[]))==r.labels(row["classes"],row["manifest"]) and r.HEX.fullmatch(str(v.get("id")))]
    fs.need(len(matches)==1, "upload unconfirmed or ambiguous; never replay an uncertain write")
    sid=matches[0]
    raw_desc=repo.descriptor(sid)
    fs.need(type(raw_desc) is bytes and len(raw_desc)<=8<<20 and r.digest(raw_desc)==row["manifest"],
            "restored descriptor differs from the accepted point")
    desc=json.loads(raw_desc,object_pairs_hook=fs.pairs)
    fs.need(type(desc) is dict and desc.get("kind")=="gfctl-offsite-point/1" and
            desc.get("captured_utc")==row["captured_utc"] and desc.get("classes")==row["classes"],
            "remote capture time or classification differs from sealed intent")
    return sid


def _complete(home, d, repo):
    pending=d["pending"]
    # Bounded reconciliation: one full authenticated inventory, one descriptor, one local receipt.
    # No retry of upload. A missing/ambiguous/mismatching remote object is never evidence of no effect.
    keys={"op","repo","captured_utc","classes","manifest"}
    fs.need(type(pending) is dict and set(pending) in (keys,keys|{"reported"}) and pending["op"]=="backup" and
            pending["repo"]==d["repo"] and ("reported" not in pending or r.HEX.fullmatch(str(pending["reported"]))),
            "invalid pending upload receipt")
    raw=repo.inventory()
    r.inventory(raw,d["repo"],d["points"])
    sid=_match(repo,pending,raw)
    fs.need(sid not in d["points"] and pending.get("reported",sid)==sid,"conflicting upload receipt")
    if "hourly" in pending["classes"]:
        prev=max((r.when(row["captured_utc"]) for row in d["points"].values() if "hourly" in row["classes"]),default=None)
        at=pending["captured_utc"];r.when(at)
        if prev is not None:
            gap=_gap(r.stamp(prev),at)
            if gap:d["last_gap"]=gap
        if d["first_hourly_utc"] is None:d["first_hourly_utc"]=at
    d["points"][sid]={k:pending[k] for k in ("repo","captured_utc","classes","manifest")} | {"snapshot":sid,"status":"complete"}
    d["pending"]=None
    _save(home,d)
    return sid


def restore_locked(home, d, repo, sid, parent, now):
    """Restore only to a freshly allocated private location. Parent is independently prepared, never source."""
    start=time.monotonic()
    fs.private(parent,True);fs.need(sid in d["points"] and r.HEX.fullmatch(str(sid)) and not parent.is_relative_to(home)
                                    and not home.is_relative_to(parent), "fresh independent destination required")
    row=d["points"][sid];fs.need(_match(repo,row,repo.inventory())==sid,"different restore source")
    desc=json.loads(repo.descriptor(sid),object_pairs_hook=fs.pairs)
    sizes=[v[0] for v in desc["files"].values()]
    fs.need(all(type(n) is int and n>0 for n in sizes), "invalid restoration size")
    sv=os.statvfs(parent);r.reserve(sv.f_bavail*sv.f_frsize,sv.f_blocks*sv.f_frsize,sum(sizes)+65536)
    repo.check() # check data, not only indexes
    target=fs.mkdir(parent,"verified-"+uuid.uuid4().hex)
    repo.restore(sid,target)
    proof=point.verify(target,row["manifest"])
    fs.need(proof["classes"]==row["classes"] and proof["captured_utc"]==row["captured_utc"],"different restored lineage")
    evidence={"repo":d["repo"],"snapshot":sid,"manifest":row["manifest"],"restored_utc":r.stamp(now+timedelta(seconds=time.monotonic()-start)),
              "rto_seconds":round(time.monotonic()-start,3)}
    d["drills"][sid]=evidence;_save(home,d)
    return evidence,target


def tick(home, repo, policy, source, drill_parent, now, *, enrollment_expires_utc=None):
    """source is a held incumbent context yielding (APP ring point, release context, pinned templates, all media).
    Status/backup do NOT accept arbitrary Restic commands, destinations or cleanup actions.
    """
    fs.private(home,True);r.policy(policy);began=time.monotonic()
    with worker_lock(home):
        try:
            phase="offsite"
            expires=None if enrollment_expires_utc is None else r.when(enrollment_expires_utc)
            def still_current():
                if expires:transport.require_write_lease(now+timedelta(seconds=time.monotonic()-began),expires)
            still_current();rid=repo.identity();d=_state(home,rid)
            if d["pending"]:
                fs.need(d["pending"].get("op")=="backup", "unfinished retention requires explicit maintenance")
                sid=_complete(home,d,repo)
            else:
                r.inventory(repo.inventory(),rid,d["points"])
                phase="backup"
                # Complete the source proof (including the context manager's second identity/lock check)
                # before accepting ANY offsite job. Remote transfer uses only an independent, verified staging inode.
                with tempfile.TemporaryDirectory(prefix="stage-",dir=home) as tmp:
                    stage=Path(tmp);info=None
                    with source() as (src,ctx,templates,live_media):
                        meta=fs.read_json(src/point.META,65536);at=meta["createdAtUtc"]
                        fs.need(_ago(at,now)<=3600,"stale APP source; no duplicate recovery point")
                        slot=r.when(at).strftime("%Y%m%d%H")
                        same=[s for s,p in d["points"].items() if "hourly" in p["classes"]
                              and r.when(p["captured_utc"]).strftime("%Y%m%d%H")==slot]
                        fs.need(len(same)<=1,"ambiguous hourly slot")
                        if same:sid=same[0]
                        else:
                            classes=r.classes_at(at,policy,completed=d["points"].values())
                            source_bytes=fs.regular(src/point.db.DB).st_size+sum(fs.regular(src/point.db.MEDIA/n).st_size
                                for n in point.db._media_names(src/point.db.MEDIA))
                            if set(classes)-{"hourly"}:
                                source_bytes+=sum(fs.regular(live_media/n).st_size for n in point.db._media_names(live_media))
                            local=os.statvfs(home);r.reserve(local.f_bavail*local.f_frsize,local.f_blocks*local.f_frsize,source_bytes)
                            info=point.seal(stage,src,classes,ctx,templates if set(classes)-{"hourly"} else {},
                                            live_media=live_media)
                    if info is not None:
                        phase="offsite";_,free,total=repo.capacity()
                        r.reserve(free,total,sum(v[0] for v in info["files"].values())+fs.private(stage/point.DESC).stat().st_size)
                        still_current()
                        d["pending"]={"op":"backup","repo":rid,"captured_utc":at,"classes":classes,"manifest":point.hashpoint(stage)}
                        _save(home,d)  # before starting a non-idempotent remote operation
                        tags=r.labels(classes,d["pending"]["manifest"])
                        try:
                            still_current() # intent fsync may have crossed the signed expiry
                            sid_reported=repo.upload(stage,tags)
                        except transport.EnrollmentExpiredBeforeUpload:
                            # Only the trusted *local*, pre-launch check raises this specific exception.
                            # We own this exact new intent under lock. Never clear a recovered/uncertain intent.
                            d["pending"]=None;_save(home,d);raise
                        # Persist a returned receipt before validation: a mismatching ID stays a HOLD even on restart.
                        d["pending"]["reported"]=sid_reported if type(sid_reported) is str and r.HEX.fullmatch(sid_reported) else "invalid"
                        _save(home,d)
                        sid=_complete(home,d,repo)
            # A repeat/next invocation retries an unfinished weekly verification even after the slot changes.
            missed=[s for s,p in d["points"].items() if "weekly" in p["classes"] and s not in d["drills"]]
            if missed:
                phase="restore"
                fs.private(drill_parent,True)
                with tempfile.TemporaryDirectory(prefix="weekly-drill-",dir=drill_parent) as tmp:
                    restore_locked(home,d,repo,sorted(missed,key=lambda s:d["points"][s]["captured_utc"])[0],
                                   Path(tmp),now+timedelta(seconds=time.monotonic()-began))
            phase="offsite"
            out=_publish_status(home,d,now+timedelta(seconds=time.monotonic()-began),repo,policy,enrollment_expires_utc)
            return sid,out
        except Exception as exc:
            code="capacity-hold" if "insufficient offsite reserve" in str(exc) else ("unresolved-operation" if
                    'd' in locals() and d.get("pending") else {"backup":"backup-failed","restore":"restore-failed","offsite":"offsite-unavailable"}.get(locals().get("phase"),"operation-error"))
            failure(home,now,code,enrollment_expires_utc, d.get("pending") if 'd' in locals() else None);raise


def maintenance(home, repo, policy, *, approval=None, prune_approval=None, recheck=None):
    """Read-only plan by default. Exact, fresh approval + separate maintenance credential for effects.
    Production writer exposes neither forget nor prune. Stale/unknown/missing points never unlock cleanup.
    """
    with worker_lock(home):
        rid=repo.identity();d=_state(home,rid)
        fs.need(d["pending"] is None,"previous operation is unresolved")
        raw=repo.inventory();p=r.plan(raw,rid,d["points"],d["drills"],policy)
        if approval is None and prune_approval is None:return p
        fs.need(getattr(repo,"maintenance_authority",False) is True,"separate authenticated maintenance role required")
        _,free,total=repo.capacity();r.reserve(free,total,0)
        if prune_approval is not None:
            fs.need(approval is None and not p["remove"] and prune_approval==r.digest(r.canonical(["prune",p])),
                    "wrong prune approval or actual inventory differs")
            repo.check()
            fs.need(r.plan(repo.inventory(),rid,d["points"],d["drills"],policy)==p,"changed recovery set")
            d["pending"]={"op":"prune","protected":p["protected"]};_save(home,d)
            repo.prune()
            fs.need(r.plan(repo.inventory(),rid,d["points"],d["drills"],policy)==p,"protected point lost")
            repo.check();d["pending"]=None;_save(home,d)
            return p
        fs.need(approval==r.digest(r.canonical(p)) and p["remove"],"unapproved or empty expiry list")
        # No restore proof or under-capacity state is a safe time to perform repair/cleanup.
        repo.check()
        fs.need(r.plan(repo.inventory(),rid,d["points"],d["drills"],policy)==p,"changed recovery set")
        if recheck is not None:recheck()  # current grant is re-verified under lock directly before the effect
        d["pending"]={"op":"forget","remove":p["remove"],"protected":p["protected"]};_save(home,d)
        repo.forget(p["remove"])
        fs.need({x["id"] for x in repo.inventory()}==set(p["protected"]),"unexpected change; preserve pending state")
        for sid in p["remove"]:
            del d["points"][sid];d["drills"].pop(sid,None)
        d["pending"]=None;_save(home,d)
        return p


def authorized_expiry(home, repo, config, load_verified_grant, clock):
    """For a SEPARATE maintainer only. load_verified_grant must verify the owner's independent signature.
    The main machine never implements that maintainer or obtains its deletion key. No automatic prune.
    """
    def scope():
        g=load_verified_grant()
        fs.need(type(g) is dict and set(g)=={"kind","repo","policy_sha256","issued_utc","expires_utc","max_ids"}
                and g["kind"]=="gfctl-expire-ordinary-only/1" and g["repo"]==repo.identity() and
                g["policy_sha256"]==r.digest(r.canonical(r.policy(config))) and type(g["max_ids"]) is int and
                1<=g["max_ids"]<=256,"different standing retention authorization")
        start,end=r.when(g["issued_utc"]),r.when(g["expires_utc"])
        fs.need(start<=clock()<end and end-start<=timedelta(days=30),"stale retention authorization")
        return g
    g=scope();p=maintenance(home,repo,config)
    if not p["remove"]:return p
    fs.need(len(p["remove"])<=g["max_ids"] and scope()==g,"retirement count outside approved bound")
    def recheck():
        fs.need(scope()==g,"changed retention grant")
    return maintenance(home,repo,config,approval=r.digest(r.canonical(p)),recheck=recheck)
