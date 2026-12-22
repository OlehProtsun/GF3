"""Fixed native inactive readiness commands on read-only synthetic B/C fixture media."""
from __future__ import annotations

import hashlib
import importlib.util
import os
from pathlib import Path
import pwd
import re
import stat
import subprocess
import sys
from datetime import datetime, timedelta, timezone

CD=Path("/mnt/gfctl-dr-input")
spec=importlib.util.spec_from_file_location("stock_native_stage_fixture",CD/"native_guest.py")
stage=importlib.util.module_from_spec(spec);spec.loader.exec_module(stage)
f,h=stage.f,stage.h
ROLE="gfctl-restore-operator"
RUNNER="gfctl-runner"
ENROLL="gfctl-disposable-inactive-key-enrollment/1"
B_LIMIT=16384


def fw():
    wheel,=CD.glob("gfctl-*-py3-none-any.whl")
    stage.require(f.sha(wheel)==f.INFO["stage_wheel_sha256"])
    sys.path.insert(0,str(wheel))
    return wheel


def k_need(v):
    stage.require(v)


def blob(obj,key,n,exact=False):
    return stage.bytes_of(obj[key],n,exact=exact)


def uid_call(user,argv,stdin=None,timeout=22):
    import json
    a=pwd.getpwnam(user)
    k_need(a.pw_uid>0 and a.pw_gid>0)
    p=subprocess.run(argv,user=a.pw_uid,group=a.pw_gid,extra_groups=(),umask=0o077,cwd="/",
                     env={"PATH":"/usr/bin:/bin","LANG":"C"},
                     input=stdin,stdin=subprocess.DEVNULL if stdin is None else None,
                     capture_output=True,timeout=timeout)
    k_need(p.returncode==0 and not p.stderr and 0<len(p.stdout)<=B_LIMIT)
    from gfctl.adapters.cutover_authority import unique_json
    result=unique_json(p.stdout)
    k_need(type(result) is dict)
    return result


# Same boot, actual installed worker-owned files, no claim/submit/replay.
WORKER_VIEW=r"""
import json,sys
from pathlib import Path
sys.path.insert(0,sys.argv[1]);sys.path.insert(0,"/mnt/gfctl-dr-input")
import readiness as r
from gfctl.adapters import installed_identity as ii, cold_selection_claim as claim, independent_restic as ir
from gfctl.core.lab import read_private
conf=ii.guest();root=Path(conf["root"]);marker=ii.identity(root)
rid,uid=sys.argv[2:]
uid=int(uid)
if marker["host_id"]!="lab-b" or conf["roles"].get(str(uid))!=["view","restore"]:
    raise RuntimeError("unexpected installed B role")
raw=sys.stdin.buffer.read(16385)
if not 0<len(raw)<=16384:raise RuntimeError("unexpected stock status size")
role=json.loads(raw)
doc=claim.claim_record(root,marker,uid,rid)
receipt=read_private(claim.ledger(root)/"stage-receipt.json",limit=16384)
H=ir.read_ticket(root)
bound=r.binding(doc,receipt,role,H,ii.boot_id())
print(json.dumps({"binding":bound,"files":receipt["evidence"]["files"]},sort_keys=True))
"""


def primary_view():
    """Root-only typed fingerprint and H check; never pass a SQLite file or fd."""
    from gfctl.core.backup_fs import reader
    from gfctl.contracts import digest
    from gfctl.adapters.installed_identity import boot_id
    no_runtime=("/run/docker.sock","/run/containerd/containerd.sock","/etc/gfctl-v2/writer-boundary.json",
                "/run/gfctl-lab/writer-permit.json","/opt/gf")
    units=("docker.service","docker.socket","containerd.service","gf3-app.service","nginx.service")
    k_need(not any(os.path.lexists(p) for p in no_runtime))
    for u in units:
        k_need(f.run("/usr/bin/systemctl","is-active","--quiet",u,timeout=8,check=False).returncode in (3,4))
    # No argv/environ or application data is captured.
    forbidden={"dockerd","containerd","containerd-shim","dotnet","WebApi","nginx"}
    for comm in Path("/proc").glob("[0-9]*/comm"):
        try: q=comm.read_text().strip()
        except (FileNotFoundError,ProcessLookupError):continue
        k_need(q not in forbidden)
    path=f.DATA/"prepared"/"SQLite.db"
    with reader(path) as src:
        pre=os.fstat(src.fileno())
        k_need(pre.st_uid==0 and 0<pre.st_size<=1<<20)
        sha=hashlib.file_digest(src,"sha256").hexdigest()
        post=os.fstat(src.fileno())
    stamp=lambda st:(st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns)
    k_need(stamp(pre)==stamp(post)==stamp(path.lstat()) and path.stat().st_dev==f.DATA.stat().st_dev)
    H=h.held()
    k_need(H["writer_permit_absent"] is H["runtime_absent"] is True and H["primary_sha256"]==sha
           and H["primary_inode"]==pre.st_ino and H["primary_device"]==pre.st_dev)
    return {"kind":"gfctl-native-root-inactive-baseline/1","boot":boot_id(),"primary_sha256":sha,
            "primary_stat":list(stamp(pre)),"H_sha256":digest(H),"no_active_application":True,
            "no_writer_permit":True,"no_route":f.no_route()}


def current(wheel,rid):
    from gfctl.adapters import cold_selection_claim as claim
    from gfctl.contracts import canonical,digest
    cfg,c,H,uid=stage.receiver()
    k_need(claim.matches(claim.RID,rid) and rid=="native-stage-"+f.INFO["run"])
    root=Path(cfg["root"]);runner=pwd.getpwnam(RUNNER);op=pwd.getpwnam(ROLE)
    k_need(op.pw_uid==uid and runner.pw_uid!=uid and root.stat().st_uid==runner.pw_uid
           and root.stat().st_dev==f.DATA.stat().st_dev)
    state=uid_call(ROLE,["/usr/local/bin/gfctl-v2","offsite","private-move-status","--request-id",rid,"--json"])
    # The runner reads the actual protected historical F selection and verifies
    # identities. No source selector or target comes from a remote request.
    att=uid_call(RUNNER,["/usr/bin/python3","-IBu","-c",WORKER_VIEW,str(wheel),rid,str(uid)],canonical(state))
    k_need(set(att)=={"binding","files"} and type(att["files"]) is int and att["files"]==2)
    baseline=primary_view()
    k_need(baseline["boot"]==att["binding"]["destination_boot"] and baseline["no_route"] is True)
    bound=att["binding"] | {"status_sha256":digest(state),"baseline_sha256":digest(baseline)}
    return root/"work",runner,bound,baseline,att["files"]


def storage_key():
    from gfctl.adapters import cold_selection_claim as claim
    k_need(f.INFO["role"]=="storage" and (stage.KEYDIR/"review-to-sign.json").is_file())
    key=stage.KEYDIR/"inactive-promotion.pem"
    k_need(not os.path.lexists(key))
    f.run("/usr/bin/openssl","genpkey","-algorithm","ED25519","-out",key)
    key.chmod(0o600)
    pub=f.run("/usr/bin/openssl","pkey","-pubout","-in",key).stdout
    old=f.run("/usr/bin/openssl","pkey","-pubout","-in",stage.KEYDIR/"private.pem").stdout
    site=stage.bytes_of(f.INFO["stage_site_public"],4096)
    k_need(len({claim.der(x) for x in (pub,old,site)})==3)
    return {"promotion_public":stage.base64.b64encode(pub).decode("ascii")}


def authorize():
    from gfctl.adapters import cold_selection_claim as claim, cutover_authority as ca
    from gfctl.contracts import canonical,digest,utc
    import readiness as r
    k_need(f.INFO["role"]=="storage")
    x=stage.payload(("binding","fence","fence_sig"))
    bind=x["binding"]
    k_need(set(bind)==set(r.NATIVE_BIND) and all(claim.matches(p,bind[k]) for k,p in r.NATIVE_BIND.items()))
    fd=blob(x,"fence",16384);fs=blob(x,"fence_sig",64,True)
    site=stage.bytes_of(f.INFO["stage_site_public"],4096)
    ca.verify_bytes(fd,fs,site)
    observed=r.fields(fd,{"kind","scope","binding_sha256","observed_at","observations"})
    k_need(observed["kind"]==r.FENCE and observed["scope"]==r.NATIVE_SCOPE
           and observed["binding_sha256"]==digest(bind) and r.exact(observed["observations"],r.OBSERVED))
    # The same C which independently opened Restic and signed F must agree on
    # the exact prior request/epoch/fence and the selected F: no second selector.
    from gfctl.core.backup_fs import private
    review=claim.load(private(stage.KEYDIR/"review-to-sign.json").read_bytes(),claim.FINAL_FIELDS)
    F=review["final_selection"]
    k_need(all(bind[k]==review[k] for k in ("request_id","authority_epoch","plan_sha256","rehearsal_sha256",
                                           "destination_boot","destination_installation","destination_volume",
                                           "source_fence_sha256","cold_point_sha256"))
           and all(bind[k]==F[k] for k in ("run_id","source_vm_uuid","source_disk_uuid","repository_id","snapshot","manifest"))
           and bind["destination_vm_uuid"]==F["recovery_vm_uuid"] and bind["final_selection_sha256"]==digest(F)
           and F["storage_vm_uuid"]==f.INFO["vm_uuid"] and F["storage_disk_uuid"]==f.INFO["disk_uuid"])
    issued=datetime.now(timezone.utc);seen=utc(observed["observed_at"])
    k_need(0<=(issued-seen).total_seconds()<8)
    raw=canonical({"kind":r.GRANT,"scope":r.NATIVE_SCOPE,"binding":bind,"fence_sha256":ca.sha(fd),
                   "issued_at":issued.isoformat(),"expires_at":(seen+timedelta(seconds=29)).isoformat()})
    file=stage.KEYDIR/"inactive-signed-grant.json"
    stage.write_once(file,raw,0o600)
    key=private(stage.KEYDIR/"inactive-promotion.pem")
    s=f.run("/usr/bin/openssl","pkeyutl","-sign","-rawin","-inkey",key,"-in",file).stdout
    stage.require(len(s)==64)
    encode=lambda q:stage.base64.b64encode(q).decode("ascii")
    return {"grant":encode(raw),"grant_sig":encode(s)}


def enroll(wheel):
    from gfctl.adapters import cold_selection_claim as claim, cutover_authority as ca, independent_restic as ir
    from gfctl.contracts import digest,utc
    import readiness as r
    x=stage.payload(("request_id","promotion_public","enrollment","signature"))
    _,_,binding,_,_=current(wheel,x["request_id"])
    p=blob(x,"promotion_public",4096);raw=blob(x,"enrollment",16384)
    site=ca.protected(ca.PUBLIC_KEY,4096);storage=ca.protected(claim.STORAGE_KEY,4096)
    ca.verify_bytes(raw,blob(x,"signature",64,True),site)
    F=ir.trusted_json(ir.CONSOLE)["restore_selection"]  # immutable H, same C identities as F
    d=r.fields(raw,{"kind","scope","binding_sha256","key_sha256","storage_vm_uuid","storage_disk_uuid","issued_at"})
    now=datetime.now(timezone.utc)
    k_need(len({claim.der(p),claim.der(site),claim.der(storage)})==3 and d["kind"]==ENROLL and d["scope"]==r.NATIVE_SCOPE
           and d["binding_sha256"]==digest(binding) and d["key_sha256"]==ca.sha(p)
           and d["storage_vm_uuid"]==F["storage_vm_uuid"] and d["storage_disk_uuid"]==F["storage_disk_uuid"]
           and 0<=(now-utc(d["issued_at"])).total_seconds()<=20)
    pin=claim.POLICY/"inactive-promotion-public.pem"
    stage.write_once(pin,p)
    return {"enrolled":True,"key_sha256":ca.sha(p),"binding_sha256":digest(binding)}


def slot_path():
    return f.DATA/"inactive-candidate-native"


class InactivePolicyRefused(RuntimeError):
    """Exact separate-authority refusal observed only before any new latch."""


def native_probe(wheel):
    from gfctl.adapters import cutover_authority as ca
    from gfctl.contracts import digest
    from gfctl.core.lab import Blocked,Recovery,sync_dir
    import readiness as r
    x=stage.payload(("request_id","fence","fence_sig","grant","grant_sig"))
    key=r.enrolled_authorities()
    work,owner,binding,baseline,files=current(wheel,x["request_id"])
    args=(binding,blob(x,"fence",16384),blob(x,"fence_sig",64,True),blob(x,"grant",16384),blob(x,"grant_sig",64,True),key)
    slot=slot_path()
    try:
        pins=r.admitted(*args,datetime.now(timezone.utc),native=True)
    except (Blocked,ValueError,TypeError,KeyError,RecursionError) as exc:
        if os.path.lexists(slot):raise Recovery("inactive proof already began; no replay") from exc
        raise InactivePolicyRefused from exc
    try:slot.mkdir(mode=0o700)
    except FileExistsError as exc:raise Recovery("inactive proof already began; no replay") from exc
    intent={"kind":"gfctl-native-inactive-intent/1",**pins}
    r.exclusive(slot/"intent.json",intent);sync_dir(slot.parent)
    # Scope new empty view traversal only to this worker. No chmod to H, F,
    # primary or existing policy files, no kernel/AppArmor relaxation.
    os.chown(slot,0,owner.pw_gid);slot.chmod(0o710)
    view=slot/"view";view.mkdir(mode=0o700)
    observed=r.prove_mount(wheel,work,binding["restore_operation_id"],view,binding["manifest"],owner=(owner.pw_uid,owner.pw_gid))
    want={"read_only_mount":True,"database_verified":True,"media_verified":True,"network_namespace_separate":True,"files":files}
    live=current(wheel,x["request_id"])
    if not (r.exact(observed,want) and not any(view.iterdir()) and live[2]==binding and live[3]==baseline
            and r.admitted(*args,datetime.now(timezone.utc),native=True)==pins):
        raise Recovery("no proven inactive candidate; no retry")
    receipt={"kind":"gfctl-native-inactive-receipt/1",**pins,**observed,"business_primary_unchanged":True,
             "immutable_H":True,"mount_retained":False,"application_activated":False,"writer_lease":False,
             "dest_route_released":False,"stock_stage3":False,"app_private_smoke":False,"complete_D05":False}
    r.exclusive(slot/"receipt.json",receipt)
    return {"inactive_receipt_sha256":digest(receipt),"binding_sha256":pins["binding_sha256"],"files":files}


def native_history(wheel):
    from gfctl.adapters import cutover_authority as ca
    from gfctl.contracts import digest
    import readiness as r
    x=stage.payload(("request_id",))
    _,_,bind,baseline,files=current(wheel,x["request_id"])
    slot=slot_path()
    for p in (slot,slot/"view"):
        info=p.lstat()
        k_need(stat.S_ISDIR(info.st_mode) and info.st_uid==0 and not (info.st_mode&0o022))
    k_need(not any((slot/"view").iterdir()))
    receipt=ca.unique_json(ca.protected(slot/"receipt.json",8192))
    intent=ca.unique_json(ca.protected(slot/"intent.json",8192))
    k_need(receipt.get("kind")=="gfctl-native-inactive-receipt/1" and intent.get("kind")=="gfctl-native-inactive-intent/1"
           and all(receipt.get(k)==intent.get(k) and stage.hex64(receipt.get(k)) for k in
                   ("binding_sha256","physical_fence_sha256","promotion_grant_sha256"))
           and receipt["binding_sha256"]==digest(bind)
           and all(receipt.get(k) is False for k in ("application_activated","writer_lease","dest_route_released",
                                                     "mount_retained","stock_stage3","app_private_smoke","complete_D05")))
    return {"inactive_receipt_sha256":digest(receipt),"binding_sha256":receipt["binding_sha256"],"files":files}


def call(verb,g):
    k_need(os.geteuid()==0 and f.INFO.get("native_inactive_readiness") is True
           and g["vm_uuid"]==f.INFO["vm_uuid"] and g["disk"]==f.INFO["disk_uuid"])
    wheel=fw()
    if g["role"]=="storage":
        k_need(verb in {"inactive-key","inactive-authorize"})
        return storage_key() if verb=="inactive-key" else authorize()
    k_need(g["role"]=="b")
    if verb=="inactive-view":
        x=stage.payload(("request_id",))
        _,_,bind,_,files=current(wheel,x["request_id"])
        return {"binding":bind,"files":files}
    fixed={"inactive-enroll":enroll,"inactive-probe":native_probe,"inactive-history":native_history}
    k_need(verb in fixed)
    return fixed[verb](wheel)
