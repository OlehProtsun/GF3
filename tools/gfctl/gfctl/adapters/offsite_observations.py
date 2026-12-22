"""Background read-only lab observations. Serving a viewer never contacts a provider or scans a journal."""
from __future__ import annotations
from datetime import datetime, timezone
from pathlib import Path
import heapq, math, json, os, re, sys, hashlib, subprocess
from gfctl.adapters.hourly_offsite import DEFAULT, tiers, need
from gfctl.core.lab import Blocked, atomic_json, read_private
from gfctl.contracts import offsite_access, offsite_history, offsite_inventory
from gfctl.adapters.installed_identity import guest, WITNESS, trusted_file

KIND="gfctl.offsite-observations"
LEGACY_CACHE="offsite-observations-v1.json"
V2_CACHE="offsite-observations-v2.json"
CACHE="offsite-observations-v3.json"
GROWTH="offsite-verified-growth-v1.json"
STORAGE=Path("/run/gfctl-offsite-independent")
PUB=Path("/etc/gfctl-lab-trust/storage-observer.gpg")
ALERTS={"hourly-policy-invalid","hourly-not-enrolled","no-verified-hourly-backup","missed-hourly-backup","clock-or-record-invalid",
        "observer-cache-missing","observer-cache-stale","journal-unavailable","storage-observation-not-enrolled",
        "storage-unreachable","storage-observation-stale","storage-observation-invalid","retention-insufficient-evidence",
        offsite_inventory.MISSING}
def utc(t):
    d=datetime.fromisoformat(t.replace("Z","+00:00"));need(d.tzinfo is not None,"timezone required");return d.astimezone(timezone.utc)
def stamp(now):return now.astimezone(timezone.utc).isoformat()
def age(now,t):
    v=(now-utc(t)).total_seconds();need(v>=0,"clock skew or future receipt");return int(v)
def unknown(*alerts):
    return {"kind":KIND,"version":1,"state":"unknown","as_of_utc":None,
      "source":{"declaration":"none","observation":"none","physical_offsite_verified":False},
      "usage":{"used_bytes":None,"capacity_bytes":None,"free_bytes":None,"observed_utc":None,"growth_samples":[]},
      "availability":{"state":"unknown","observed_utc":None},
      "history":{"capture_count":None,"verified_upload_count":None,"last_capture_utc":None,"last_verified_upload_utc":None,"missed_hours":None,"snapshot_count":None,"entries":[]},
      "verification":{"stage":"unknown","full_media":None,"independent_read_credentials":None,"writer_cannot_delete":None,
                      "last_private_restore_utc":None,"last_repo_check_utc":None,
                      "access_proof_scope":None,"read_proof_utc":None,"delete_proof_utc":None,"legacy_writer_cannot_delete":None},
      "rpo":{"target_seconds":3600,"verified_capture_age_seconds":None},"rto":{"measured_seconds":None,"scope":"not-measured"},
      "retention":{"audit_only":True,"eligible_for_deletion":False,"state":"insufficient","would_keep":None,"would_expire":None},"alerts":list(alerts)}

def retention_audit(items,limits,complete):
    from gfctl.adapters.restic_local import retention
    values=tiers(limits);base={"audit_only":True,"eligible_for_deletion":False,"state":"insufficient","would_keep":None,"would_expire":None}
    if not complete or len(items)<2 or len(items)>1024:return base
    need(all(type(x) is dict and set(x)=={"snapshot","captured_at","verified","restore_tested","held"} and re.fullmatch("[0-9a-f]{64}",str(x["snapshot"]))
             and all(type(x[k]) is bool for k in ("verified","restore_tested","held")) and not (x["restore_tested"] and not x["verified"]) for x in items),
         "invalid independent retention inventory")
    ids={x["snapshot"] for x in items};need(len(ids)==len(items),"duplicate inventory")
    good=sorted((utc(x["captured_at"]),x["snapshot"]) for x in items if x["verified"])
    tested=sorted((utc(x["captured_at"]),x["snapshot"]) for x in items if x["restore_tested"])
    if len(good)<2 or not tested:return base
    # Always preserve two known-good points, the newest actually drilled point, all holds, all unverified and the newest overall.
    held={v for _,v in good[-2:]}|{tested[-1][1]}|{x["snapshot"] for x in items if x["held"] or not x["verified"]}
    expire=retention(items,protected=held,tiers=values)
    need(len(ids)-len(expire)>=2 and not held.intersection(expire),"safety floor would be crossed")
    return {**base,"state":"audited-no-deletion","would_keep":len(ids)-len(expire),"would_expire":len(expire)}

def daily_growth(now, prior, point=None):
    """Bounded historical facts only. Never infer a live quota from a historical sample."""
    need(isinstance(prior,(list,tuple)) and len(prior)<=30,"invalid growth history")
    by={}
    for row in (*prior,*(() if point is None else (point,))):
        need(type(row) is dict and set(row)=={"observed_utc","used_bytes"} and
             type(row["used_bytes"]) is int and 0<=row["used_bytes"]<=2**63-1,"invalid growth sample")
        when=row["observed_utc"];used=row["used_bytes"]
        need(isinstance(when,str) and 0<len(when)<=35,"invalid growth timestamp")
        if age(now,when)>31*86400:continue
        instant=utc(when)
        need(instant not in by or by[instant]["used_bytes"]==used,"ambiguous growth observation")
        by[instant]={"observed_utc":when,"used_bytes":used}
    days={}
    for when in sorted(by):days[when.date()]=by[when]
    return list(days.values())[-30:]

def growth_binding(conf,witness):
    """Do not carry history between differently enrolled stores or trust identities."""
    scope=witness.get("offsite") or {}
    fields=(conf.get("run_id"),scope.get("repository_id"),scope.get("storage_vm_uuid"),
            scope.get("storage_disk_uuid"),witness.get("offsite_observer_fingerprint"),
            witness.get("offsite_observer_key_sha256"))
    if not all(isinstance(s,str) and 0<len(s)<=128 for s in fields):return None
    return hashlib.sha256(json.dumps(fields,separators=(",",":")).encode("utf-8")).hexdigest()

def observe(events,now,*,scheduled=False,provider=None,prior_samples=(),limits=None,repository_enrollment=None,access_scope=None):
    out=unknown();out.update(as_of_utc=stamp(now),state="observed")
    out["source"]["observation"]="installed-lab-ledger";res=out["verification"];hist=out["history"];alerts=[]
    out["usage"]["growth_samples"]=daily_growth(now,prior_samples)
    caps={};uploads={};historical_capture=None;rest=[];recent_check=[]
    current=offsite_inventory.Reconciliation.from_observation(provider,repository_enrollment,now)
    recent=[]
    def record(action,end,ordinal,media):
        at=utc(end)
        item=(at,ordinal,offsite_history.row(action,at,media))
        if len(recent)<offsite_history.LIMIT:heapq.heappush(recent,item)
        else:heapq.heappushpop(recent,item)
    # Existing unpaired records still count as upload history, never as current repository proof.
    for ordinal,entry in enumerate(events):
        event,intent=entry if type(entry) is tuple else (entry,None)
        if event.get("phase")!="succeeded" or event.get("checkpoint")!="observed-effect":continue
        r=event.get("result") or {};action=r.get("action")
        if action not in ("backup","offsite-upload","offsite-verify","offsite-restore"):continue
        end=event["timestamp"];age(now,end);bid=r.get("backup")
        if not re.fullmatch("gf-[0-9a-f]{32}",str(bid)):continue
        if action=="backup" and r.get("stage")=="CREATED" and re.fullmatch("[0-9a-f]{64}",str(r.get("manifest_digest"))):
            cap=r.get("captured_at")
            if cap:
                age(now,cap);caps[bid]=(utc(cap),cap,r.get("full_media") is True)
                if utc(cap)<=utc(end):record(action,end,ordinal,r.get("full_media"))
        if action=="offsite-upload" and r.get("verification")=="VERIFIED" and re.fullmatch("[0-9a-f]{64}",str(r.get("snapshot"))):
            cap=r.get("captured_at")
            if cap:
                need(utc(cap)<=utc(end),"upload predates capture");uploads[r["snapshot"]]=(utc(end),end,bid,r.get("full_media") is True)
                if r.get("full_media") is True:
                    captured=utc(cap)
                    if historical_capture is None or captured>historical_capture:historical_capture=captured
                if current is not None:current.upload(event,intent)
                record(action,end,ordinal,r.get("full_media"))
                recent_check.append((utc(end),end))
        if action in ("offsite-verify","offsite-restore") and r.get("stage")=="VERIFIED" and re.fullmatch("[0-9a-f]{64}",str(r.get("snapshot"))):
            recent_check.append((utc(end),end))
            if action=="offsite-verify":record(action,end,ordinal,r.get("full_media"))
            if action=="offsite-restore" and isinstance(r.get("private_volume"),str) and re.fullmatch("independent-[a-f0-9]{32}",r["private_volume"]):
                sec=r.get("duration_seconds")
                if type(sec) in (float,int) and math.isfinite(sec) and 0<=sec<=604800:
                    rest.append((utc(end),end,sec,r.get("full_media") is True))
                    record(action,end,ordinal,r.get("full_media"))
    hist.update(capture_count=len(caps),verified_upload_count=len(uploads),
                entries=[row for _,_,row in sorted(recent,reverse=True)])
    if caps:
        _,hist["last_capture_utc"],res["full_media"]=max(caps.values());res["stage"]="local-verified"
    if uploads:hist["last_verified_upload_utc"]=max(uploads.values())[1]
    if recent_check:res["last_repo_check_utc"]=max(recent_check)[1]
    if rest:
        _,res["last_private_restore_utc"],seconds,res["full_media"]=max(rest);res["stage"]="private-restore-verified"
        out["rto"]={"measured_seconds":seconds,"scope":"private-data-restore"}
    if not scheduled:alerts.append("hourly-not-enrolled")
    elif historical_capture is None:alerts.append("no-verified-hourly-backup")
    else:
        elapsed=int((now-historical_capture).total_seconds())
        hist["missed_hours"]=max(0,(elapsed-300)//3600)
        if hist["missed_hours"]:alerts.append("missed-hourly-backup")
    if provider is None:alerts.append("storage-observation-not-enrolled")
    else:
        t=provider["observed_utc"];n=age(now,t)
        out['availability']={'state':'stale' if n>4200 else ('reachable' if provider.get('reachable') is True else 'unreachable'),'observed_utc':t}
        if n>4200:alerts.append("storage-observation-stale")
        elif provider.get("reachable") is not True:alerts.append("storage-unreachable")
        else:
            used,cap,free=(provider[x] for x in ("used_bytes","capacity_bytes","free_bytes"))
            need(all(type(v) is int and 0<=v<=2**63-1 for v in (used,cap,free)) and cap>0 and used+free<=cap,"untrusted storage capacity")
            out["usage"]={"used_bytes":used,"capacity_bytes":cap,"free_bytes":free,"observed_utc":t,
                "growth_samples":daily_growth(now,prior_samples,{"observed_utc":t,"used_bytes":used})}
            count=provider["snapshot_count"];need(type(count) is int and 0<=count<=2**31,"unknown snapshot inventory")
            hist["snapshot_count"]=count
            rows=provider["snapshots"];need(type(rows) is list and len(rows)<=1024,"unbounded snapshot inventory")
            for x in rows:need(utc(x["captured_at"])<=utc(t),"future snapshot")
            out["retention"]=retention_audit(rows,limits or DEFAULT,provider.get("complete_inventory") is True and count==len(rows))
            independent=provider.get("private_drill")
            if independent is not None:
                # A normal source never possesses a B journal; accept only a separately endorsed verified ledger and exact selected snapshot.
                keys={"snapshot","completed_utc","duration_seconds","scope","full_media","independent_key_used","source_unavailable"}
                need(type(independent) is dict and set(independent) in (keys,keys|{"reader_id"})
                     and ("reader_id" not in independent or type(independent["reader_id"]) is str and re.fullmatch(r"[a-f0-9]{64}",independent["reader_id"]))
                     and independent["scope"]=="new-private-data-destination" and independent["independent_key_used"] is True
                     and independent["source_unavailable"] is True and type(independent["full_media"]) is bool
                     and any(x["snapshot"]==independent["snapshot"] and x["verified"] is True and x["restore_tested"] is True for x in rows)
                     and utc(independent["completed_utc"])<=utc(t) and type(independent["duration_seconds"]) in (int,float)
                     and math.isfinite(independent["duration_seconds"]) and 0<=independent["duration_seconds"]<=604800,
                     "unbound private restore evidence")
                if not res["last_private_restore_utc"] or utc(independent["completed_utc"])>=utc(res["last_private_restore_utc"]):
                    res.update(stage="private-restore-verified",full_media=independent["full_media"],last_private_restore_utc=independent["completed_utc"])
                    out["rto"]={"scope":"private-data-restore","measured_seconds":independent["duration_seconds"]}
            when=offsite_access.proof_time(provider.get("credential_exercise"),provider,access_scope)
            if when is not None:
                res.update(access_proof_scope=offsite_access.LABEL,delete_proof_utc=when,writer_cannot_delete=True)
                if independent is not None and independent.get("reader_id")==access_scope["reader_id"]:
                    # Independent key use for a verified private restore AND the scoped reader's access test.
                    read_at=min(utc(when),utc(independent["completed_utc"])).isoformat()
                    res.update(read_proof_utc=read_at,independent_read_credentials=True)
    if current is not None:
        out["source"]["observation"]=offsite_inventory.RECONCILED
        point_age=current.age(now)
        out["rpo"]["verified_capture_age_seconds"]=point_age
        if point_age is not None and res["stage"]!="private-restore-verified":
            res.update(stage="repository-verified",full_media=True)
        if current.missing:alerts.append(offsite_inventory.MISSING)
    if out["retention"]["state"]=="insufficient":alerts.append("retention-insufficient-evidence")
    if set(alerts)&{"missed-hourly-backup","storage-observation-stale","storage-unreachable","no-verified-hourly-backup",offsite_inventory.MISSING}:out["state"]="stale"
    out["alerts"]=alerts
    res["independent_read_credentials"],res["writer_cannot_delete"]=offsite_access.current(out,now)
    return out

def provider_observation(conf,c):
    """Fixed root-supplied receipt from a separately enrolled storage observer; never run SSH from a viewer or GF3."""
    fpr=c.get("offsite_observer_fingerprint")
    if fpr is None:return None
    need(re.fullmatch(r"[A-F0-9]{40,64}",str(fpr)) and fpr!=c.get("signer"),"distinct independent verifier required")
    p=STORAGE/"observation.json";sig=STORAGE/"observation.json.sig";raw=trusted_file(p,1<<20);trusted_file(sig);pub=trusted_file(PUB,128<<10)
    need(hashlib.sha256(pub).hexdigest()==c.get("offsite_observer_key_sha256"),"unexpected storage observer")
    proc=subprocess.run(["/usr/bin/gpgv","--homedir",str(PUB.parent),"--status-fd","1","--keyring",str(PUB),str(sig),"-"],
        input=raw,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=5,env={"LANG":"C"},check=False)
    status=proc.stdout.decode('ascii').splitlines();valid=[line.split() for line in status if line.startswith('[GNUPG:] VALIDSIG ')]
    rejected={'BADSIG','ERRSIG','EXPSIG','EXPKEYSIG','REVKEYSIG','KEYREVOKED','NO_PUBKEY','FAILURE'}
    need(not any(len(v.split())>=2 and v.split()[1] in rejected for v in status) and proc.returncode==0 and len(valid)==1 and (valid[0][2]==fpr or valid[0][-1]==fpr),"invalid independent observation signature")
    from gfctl.core.backup_fs import pairs
    d=json.loads(raw,object_pairs_hook=pairs);w=c.get("offsite",{})
    need(d["kind"]=="gfctl-storage-observer/1" and d["run_id"]==conf["run_id"] and
         all(d[k]==w.get(k) for k in ("repository_id","storage_vm_uuid","storage_disk_uuid")) and type(d["reachable"]) is bool,
         "storage observation from wrong site or repository")
    return d

def journal_observations(db):
    # The sealed terminal upload receipt does not repeat the repository identity.
    # Recover it only from the same operation's durable intent in the already
    # checksum/witness-validated read-only journal. The correlated lookup uses
    # events_by_operation; no queue replay or unbounded provider listing.
    query = """
    SELECT e.body, CASE WHEN json_extract(e.body,'$.result.action')='offsite-upload'
                      THEN (SELECT i.body FROM events i WHERE i.op=e.op ORDER BY i.seq LIMIT 1)
                      ELSE NULL END
    FROM events e WHERE json_extract(e.body,'$.phase')='succeeded' ORDER BY e.seq
    """
    for row in db.execute(query):
        yield json.loads(row[0]),json.loads(row[1]) if len(row)>1 and row[1] is not None else None


def older_report(d,*,entries):
    """Preserve old readers' known shape, not their previously overstated current claims."""
    inherited={"stage","full_media","independent_read_credentials","writer_cannot_delete","last_private_restore_utc","last_repo_check_utc"}
    ver={k:d["verification"][k] for k in inherited}
    ver.update(independent_read_credentials=None,writer_cannot_delete=None)
    legacy={**d,"history":dict(d["history"]),"verification":ver}
    if not entries:legacy["history"].pop("entries",None)
    # Older readers cannot express the independently reconciled inventory verdict or its alert.
    if d["source"]["observation"]==offsite_inventory.RECONCILED or offsite_inventory.MISSING in d["alerts"]:
        legacy.update(state="stale",source={**d["source"],"observation":"installed-lab-ledger"},
                      rpo={**d["rpo"],"verified_capture_age_seconds":None})
        legacy["history"]["missed_hours"]=None
        legacy["alerts"]=[item for item in d["alerts"] if item!=offsite_inventory.MISSING]
        if ver["stage"]=="repository-verified":
            ver.update(stage="local-verified" if d["history"].get("last_capture_utc") else "unknown",full_media=None)
    return legacy


def refresh(conf,root,now=None):
    from gfctl.core import journal
    from gfctl.adapters.hourly_offsite import installed_policy,POLICY
    now=now or datetime.now(timezone.utc);p=root/"work"/CACHE
    previous=[];binding=None;access_scope=None;history=p.with_name(GROWTH)
    expected=os.path.lexists(POLICY)
    try:pol=installed_policy()
    except Exception:pol=None
    bad=False;repository_enrollment=None
    try:
        witness=json.loads(trusted_file(WITNESS))
        expected=expected or "offsite_hourly_sha256" in witness
        binding=growth_binding(conf,witness)
        repository_enrollment=offsite_inventory.Enrollment.from_console(conf,witness)
        if binding:
            try:
                saved=read_private(history,limit=16384)
                if type(saved) is dict and set(saved)=={"binding","samples"} and saved["binding"]==binding:
                    previous=daily_growth(now,saved["samples"])
            except (OSError,ValueError,TypeError,OverflowError,KeyError,Blocked):
                # No trusted, bounded series for this enrollment. Do not import unbound old cache data.
                previous=[]
        ext=provider_observation(conf,witness)
        # Expected subject identities are pinned by the independent console, never elected by the report.
        access_scope=witness.get("offsite_access_scope")
    except Exception:ext=None;bad=True
    try:
        with journal.connect(root) as db:
            d=observe(journal_observations(db),now,scheduled=pol is not None or expected,provider=ext,
                      prior_samples=previous,limits=(pol or {}).get("retention"),repository_enrollment=repository_enrollment,access_scope=access_scope)
        if bad:d['state']='blocked';d["alerts"]=[k for k in d["alerts"] if k!="storage-observation-not-enrolled"]+["storage-observation-invalid"]
    except Exception:
        d=unknown("journal-unavailable");d.update(state="blocked",as_of_utc=stamp(now))
        d["usage"]["growth_samples"]=previous
    if expected and pol is None:d['state']='blocked';d['alerts'].append('hourly-policy-invalid')
    if binding and d["usage"]["observed_utc"] is not None:
        # Only a valid current provider observation advances history; a failed refresh cannot erase it.
        atomic_json(history,{"binding":binding,"samples":d["usage"]["growth_samples"]})
    # Publish compatible conservative reports first. Old readers do not know evidence's individual expiry.
    atomic_json(p.with_name(LEGACY_CACHE),older_report(d,entries=False))
    atomic_json(p.with_name(V2_CACHE),older_report(d,entries=True))
    atomic_json(p,d);return d

def cached_recovery_point(d,now,cache_fresh):
    """An old cache's ledger-derived age can never assert current availability."""
    availability=d["availability"]; read_at=availability["observed_utc"]
    marker=d["source"]["observation"]==offsite_inventory.RECONCILED
    observation=offsite_inventory.current_timestamp(read_at,now)
    as_of=offsite_inventory.when(d["as_of_utc"])
    current=(cache_fresh and marker and availability["state"]=="reachable" and d["state"] not in ("unknown","blocked")
             and observation is not None and as_of is not None and observation<=as_of)
    rpo=d["rpo"]; baseline=rpo["verified_capture_age_seconds"]
    if current and type(baseline) is int and baseline>=0:
        rpo["verified_capture_age_seconds"]=baseline+age(now,d["as_of_utc"])
    else:
        rpo["verified_capture_age_seconds"]=None
        if d["verification"]["stage"]=="repository-verified":
            d["verification"].update(stage="local-verified" if d["history"]["last_capture_utc"] else "unknown",full_media=None)
    if not current:
        d["alerts"]=[code for code in d["alerts"] if code!=offsite_inventory.MISSING]
    if marker and availability["state"]=="reachable" and observation is None:
        availability["state"]="stale"
        if d["state"]=="observed":d["state"]="stale"
        d["usage"].update(used_bytes=None,capacity_bytes=None,free_bytes=None)


def cached(root,now=None,require_fresh=True):
    """Only serve known schema and permitted short keys. A malformed cache cannot disclose text, paths or private records."""
    now=now or datetime.now(timezone.utc)
    try:
        p=root/"work"/CACHE
        if not os.path.lexists(p):p=p.with_name(V2_CACHE)
        if not os.path.lexists(p):p=p.with_name(LEGACY_CACHE)
        d=read_private(p,limit=16384);sample=unknown()
        if p.name==LEGACY_CACHE and type(d.get("history")) is dict:
            need("entries" not in d["history"],"unexpected legacy cache shape")
            d["history"]["entries"]=[]
        if p.name in (V2_CACHE,LEGACY_CACHE):
            ver=d["verification"]
            additions={"access_proof_scope","read_proof_utc","delete_proof_utc","legacy_writer_cannot_delete"}
            need(type(ver) is dict and set(ver)==set(sample["verification"])-additions,"unexpected old rights shape")
            ver.update({k:None for k in additions})
            ver.update(independent_read_credentials=None,writer_cannot_delete=None)
        def valid(out,template):
            need(type(out) is dict and set(out)==set(template),"report shape")
            for k,v in template.items():
                a=out[k]
                if type(v) is dict:valid(a,v)
                elif isinstance(v,list):
                    if k=="entries":
                        as_of=utc(d["as_of_utc"]) if d.get("as_of_utc") is not None else None
                        need(offsite_history.valid(a,as_of),"history entry shape or order")
                    elif k=="alerts":need(type(a) is list and len(a)<=len(ALERTS) and all(x in ALERTS for x in a),"alert type")
                    else:
                        need(type(a) is list and len(a)<=30,"growth limit")
                        for x in a:need(set(x)=={"observed_utc","used_bytes"} and age(now,x["observed_utc"])>=0 and type(x["used_bytes"]) is int and x["used_bytes"]>=0,"growth shape")
                elif k=="access_proof_scope":need(a is None or a==offsite_access.LABEL,"access proof scope")
                elif k=="legacy_writer_cannot_delete":need(a is None,"legacy access not verified by v2")
                elif k.endswith("_utc") and a is not None:need(isinstance(a,str) and len(a)<=35 and age(now,a)>=0,"timestamp")
                elif k in {"state","declaration","observation","stage","scope","kind"}:need(a in {KIND,"none","unknown","observed","stale","blocked","operator-reported","installed-lab-ledger",offsite_inventory.RECONCILED,"local-verified","repository-verified","private-restore-verified","not-measured","private-data-restore","insufficient","audited-no-deletion","reachable","unreachable"},"enum")
                elif k in {"physical_offsite_verified","audit_only","eligible_for_deletion"}:need(a is v,"policy flag")
                elif k in {"full_media","independent_read_credentials","writer_cannot_delete"}:need(a is None or type(a) is bool,"truth value")
                elif a is not None:need(type(a) in (int,float) and math.isfinite(a) and 0<=a<=2**63,"numeric value")
        valid(d,sample);need(d["kind"]==KIND and d["version"]==1 and d["rpo"]["target_seconds"]==3600,"version")
        fresh=offsite_access.within(now,d["as_of_utc"],offsite_access.CACHE_TTL)
        cached_recovery_point(d,now,fresh)
        v=d["verification"]
        # Historical readers must not expose expired current rights, even when require_fresh=False.
        v["independent_read_credentials"],v["writer_cannot_delete"]=offsite_access.current(d,now)
        if require_fresh and not fresh:
            # Keep historical observations/time, explicitly marked as stale; don't report an old age as current.
            d["state"]="stale";d["rpo"]["verified_capture_age_seconds"]=None;d["history"]["missed_hours"]=None
            if d["availability"]["observed_utc"] is not None:d["availability"]["state"]="stale"
            d["usage"].update(used_bytes=None,capacity_bytes=None,free_bytes=None)
            if "observer-cache-stale" not in d["alerts"]:d["alerts"].append("observer-cache-stale")
        return d
    except Exception:return unknown("observer-cache-missing")

def main(argv):
    from gfctl.adapters.installed_identity import identity
    need(not argv and sys.platform=="linux" and os.geteuid()>0,"fixed reporter only")
    conf=guest();root=Path(conf["root"]);identity(root);out=refresh(conf,root)
    # Journald sees only local bounded alert codes; no destinations, addresses or credentials.
    print(json.dumps({"state":out["state"],"alerts":out["alerts"]}));return 0 if out["state"]!="blocked" else 7
if __name__=="__main__":
    try:sys.exit(main(sys.argv[1:]))
    except Exception as e:print(json.dumps({"state":"blocked","category":type(e).__name__}));sys.exit(3)
