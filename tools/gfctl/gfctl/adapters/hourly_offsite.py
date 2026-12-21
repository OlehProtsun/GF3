"""Fixed-source, signed, hourly laboratory scheduler. No provider credentials or deletion commands.

Only two allowed effects: make a complete local copy, then transfer exactly that copy via the
existing durable installed service. A lost acknowledgement permits observation only, never replay.
"""
from __future__ import annotations
from datetime import datetime, timezone
import hashlib, json, os, re, sys, time
from pathlib import Path
from gfctl.contracts import digest
from gfctl.core.lab import Blocked, atomic_json, private_path, read_private
from gfctl.core.locks import file_lock
from gfctl.adapters.installed_identity import PROFILE, WITNESS, guest, trusted_file

HOME=Path("/var/lib/gfctl-lab-hourly")
POLICY=Path("/etc/gfctl-v2/offsite-hourly.json")
FIELDS=("run_id","host_id","vm_uuid","machine_id","instance","installation_id","volume_id")
MINIMUM={"hour":24,"day":7,"week":4,"month":6}
DEFAULT={"hour":24,"day":7,"week":8,"month":12}
def need(test,msg):
    if not test:raise Blocked(msg)

def tiers(values):
    need(type(values) is dict and set(values)==set(MINIMUM) and all(type(values[k]) is int and MINIMUM[k]<=values[k]<=1000 for k in MINIMUM),
         "four positive retention tiers with independent safety floors are required")
    return dict(values)

def schedule_policy(doc,m,c,network):
    need(type(doc) is dict and set(doc)=={"kind","binding","repository_id","network_grant_sha256","cadence_seconds","capture","retention","allow_automatic_deletion"}
         and doc["kind"]=="gfctl-hourly-complete/1" and m["host_id"]=="lab-a" and m["scenario"]=="new"
         and doc["binding"]=={k:m[k] for k in FIELDS} and doc["repository_id"]==network["repository_id"]
         and re.fullmatch(r"[a-f0-9]{64}",doc["repository_id"]) and doc["network_grant_sha256"]==c.get("offsite_network_sha256")
         and re.fullmatch(r"[a-f0-9]{64}",str(doc["network_grant_sha256"])) and doc["cadence_seconds"]==3600
         and doc["capture"]=="full-dr" and doc["allow_automatic_deletion"] is False,
         "unreviewed or foreign hourly backup policy")
    tiers(doc["retention"]);return doc

def installed_policy():
    conf=guest();c=json.loads(trusted_file(WITNESS));buf=trusted_file(POLICY);p=json.loads(buf)
    # This file was installed byte-for-byte from a signed source. Compare it to the independent console again on every tick.
    need(hashlib.sha256(buf).hexdigest()==c.get("offsite_hourly_sha256"),"hourly policy is not independently pinned")
    m={**conf,"scenario":"new",**{k:c[k] for k in ("installation_id","volume_id")}}
    return schedule_policy(p,m,c,c.get("offsite",{}))

def service_call(verb,payload):
    from gfctl.adapters.channel import request
    r=request(verb,payload)
    need(r.get("code")==0 and type(r.get("value")) is dict,"fixed service action unavailable")
    return r["value"]

def tick(home,policy,call,now):
    """One bounded transition per call, no sleeping or remote I/O; service jobs survive the timer process."""
    private_path(home,directory=True);p=home/"slot.json"
    need(now.tzinfo is not None,"UTC clock required")
    slot=now.astimezone(timezone.utc).strftime("%Y%m%d%H");inst=policy["binding"]["instance"];pid=digest(policy)
    with file_lock(home/"advance.lock"):
        s=read_private(p) if p.exists() else None
        if s is not None:
            need(type(s) is dict and s.get("instance")==inst and s.get("policy")==pid and isinstance(s.get("slot"),str)
                 and re.fullmatch("[0-9]{10}",s["slot"]) and s["slot"]<=slot,"ambiguous or changed hourly state")
        if s is None or s["phase"]=="complete" and s["slot"]<slot:
            s={"version":1,"instance":inst,"policy":pid,"slot":slot,"phase":"new","backup":None,
               "request_id":None,"operation_id":None,"manifest":None,"snapshot":None}
            atomic_json(p,s)
        if s["phase"]=="complete":return {"status":"already-verified","slot":s["slot"],"snapshot":s["snapshot"]}
        if s["phase"] in ("new","captured"):
            action="backup" if s["phase"]=="new" else "offsite-upload"
            body={"action":action} if action=="backup" else {"action":action,"backup_id":s["backup"]}
            plan=call("plan",body);target=plan["target"]
            need(plan.get("action")==action and plan.get("host_id")=="lab-a" and target.get("host_id")=="lab-a" and target.get("instance")==inst,
                 "unrelated hourly plan")
            if action=="backup":
                need(target.get("component")=="installed-gf3" and target.get("state")=="capture-identified-gf3",
                     "not an enrolled GF3 volume")
            else:
                need(target.get("repository")==policy["repository_id"] and target.get("manifest")==s["manifest"] and target.get("backup_id")==s["backup"]
                     and target.get("component")=="append-only-lab-storage","wrong backup selected for transfer")
            rid="hourly-"+inst[:12]+"-"+s["slot"]+("-c" if action=="backup" else "-u")
            s.update(phase="observe-capture" if action=="backup" else "observe-transfer",request_id=rid,operation_id=None)
            atomic_json(p,s)  # commit BEFORE submit. If reply is lost, subsequent calls can only show this exact request.
            reply=call("apply",{"plan":plan,"confirm":digest(plan),"request_id":rid})
            need(reply.get("request_id")==rid and re.fullmatch("[0-9a-f]{32}",str(reply.get("operation_id"))),"unknown acceptance; observe only")
            s["operation_id"]=reply["operation_id"];atomic_json(p,s)
            return {"status":"accepted","slot":s["slot"],"request_id":rid}
        need(s["phase"] in ("observe-capture","observe-transfer"),"unknown scheduler phase")
        show=call("show",{"id":s["request_id"]})
        if show.get("state")=="UNKNOWN" and not show.get("operation_id"):
            return {"status":"unknown-acceptance-no-replay","slot":s["slot"]}
        need(show.get("request_id")==s["request_id"] and re.fullmatch("[0-9a-f]{32}",str(show.get("operation_id")))
             and s["operation_id"] in (None,show["operation_id"]),"observation changed identity")
        if not show.get("terminal"):return {"status":"waiting","slot":s["slot"]}
        e=show.get("event") or {};r=e.get("result") or {}
        need(show.get("state")=="SUCCEEDED" and e.get("phase")=="succeeded" and e.get("checkpoint")=="observed-effect",
             "unresolved job; inspect instead of replaying")
        if s["phase"]=="observe-capture":
            need(r.get("action")=="backup" and r.get("stage")=="CREATED" and r.get("full_media") is True
                 and re.fullmatch("gf-[0-9a-f]{32}",str(r.get("backup"))) and re.fullmatch("[0-9a-f]{64}",str(r.get("manifest_digest"))),
                 "incomplete capture; no upload")
            s.update(phase="captured",backup=r["backup"],manifest=r["manifest_digest"],operation_id=None)
        else:
            need(r.get("action")=="offsite-upload" and r.get("verification")=="VERIFIED" and r.get("full_media") is True
                 and r.get("backup")==s["backup"] and r.get("manifest")==s["manifest"] and re.fullmatch("[0-9a-f]{64}",str(r.get("snapshot"))),
                 "upload not verified against the captured point")
            s.update(phase="complete",snapshot=r["snapshot"])
        atomic_json(p,s);return {"status":s["phase"],"slot":s["slot"]}

def main(args):
    import pwd
    need(sys.platform=="linux" and os.geteuid()==pwd.getpwnam("gfctl-backup-operator").pw_uid and not args,"fixed nonroot backup peer required")
    p=installed_policy(); started=time.monotonic()
    while time.monotonic()-started<180:
        d=tick(HOME,p,service_call,datetime.now(timezone.utc))
        if d["status"] in ("complete","already-verified","unknown-acceptance-no-replay"):
            print(json.dumps(d,sort_keys=True));return 0 if d["status"]!="unknown-acceptance-no-replay" else 7
        time.sleep(2)
    print('{"status":"observing-active-job-no-replay"}');return 7
if __name__=="__main__":
    try: sys.exit(main(sys.argv[1:]))
    except Exception as exc:
        # Fixed category only; never print plan, external address, exception text or credential.
        print(json.dumps({"status":"hourly-blocked","category":type(exc).__name__}));sys.exit(3)
