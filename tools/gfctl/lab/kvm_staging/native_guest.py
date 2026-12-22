"""Fixed private-stage stimuli, admitted only inside the disposable Ubuntu KVM guests."""
from __future__ import annotations

import base64
import errno
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import pwd
import re
import stat
import subprocess
import sys

CD=Path("/mnt/gfctl-dr-input")
spec=importlib.util.spec_from_file_location("stock_fixture",CD/"guest.py")
f=importlib.util.module_from_spec(spec);spec.loader.exec_module(f)
held_spec=importlib.util.spec_from_file_location("unmodified_prelease_guest",CD/"held_guest.py")
h=importlib.util.module_from_spec(held_spec);held_spec.loader.exec_module(h)
KEYDIR=f.DATA/"private-stage-c-review-key"
MAX=65536


def require(value):
    f.need(value,"private stage fixture refused")


def bytes_of(value,size,*,exact=False):
    require(type(value) is str and 0<len(value)<=4*((size+2)//3))
    raw=base64.b64decode(value,validate=True)
    require(len(raw)==size if exact else 0<len(raw)<=size)
    return raw


def hex64(value):
    return type(value) is str and re.fullmatch("[a-f0-9]{64}",value) is not None


def load():
    f.wheel_load()
    wheel,=CD.glob("gfctl-*-py3-none-any.whl")
    require(f.sha(wheel)==f.INFO["stage_wheel_sha256"])
    from gfctl.adapters import cold_selection_claim as claim, cutover_authority as ca
    from gfctl.adapters import host_fence_channel as fc, private_move_restore as move
    return claim,ca,fc,move


def payload(names):
    raw=sys.stdin.buffer.read(MAX+1)
    require(0<len(raw)<=MAX)
    _,ca,_,_=load()
    obj=ca.unique_json(raw)
    require(type(obj) is dict and set(obj)==set(names))
    return obj


def write_once(path,content,mode=0o644):
    with path.open("xb") as stream:
        os.fchmod(stream.fileno(),mode)
        stream.write(content);stream.flush();os.fsync(stream.fileno())
    fd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
    try:os.fsync(fd)
    finally:os.close(fd)


def fresh_public_trust(path):
    # The harness itself is umask 077; the installed unprivileged worker must
    # traverse public trust directories without acquiring write permission.
    path.mkdir(mode=0o755)
    path.chmod(0o755)
    info=path.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid==0 and stat.S_IMODE(info.st_mode)==0o755)


def storage_key():
    require(f.INFO["role"]=="storage")
    load()
    KEYDIR.mkdir(mode=0o700)
    f.run("/usr/bin/openssl","genpkey","-algorithm","ED25519","-out",KEYDIR/"private.pem")
    key=KEYDIR/"private.pem";key.chmod(0o600)
    pub=f.run("/usr/bin/openssl","pkey","-in",key,"-pubout").stdout
    return {"storage_public":base64.b64encode(pub).decode("ascii")}


def storage_review():
    require(f.INFO["role"]=="storage")
    claim,ca,fc,_=load()
    data=payload(("review","physical","signatures","warm_snapshot","authority_deadline"))
    draft=bytes_of(data["review"],16384)
    review=claim.load(draft,claim.FINAL_FIELDS-{"issued_at","expires_at"})
    require(review["scope"]==claim.SCOPE and review["kind"]=="gfctl-disposable-final-selection/1")
    F=review["final_selection"]
    require(type(F) is dict and hex64(F.get("snapshot")) and hex64(data["warm_snapshot"]))
    require(type(data["physical"]) is list and type(data["signatures"]) is list and len(data["physical"])==len(data["signatures"])==3)
    key=bytes_of(f.INFO["stage_site_public"],4096)
    previous=None;pins=[];events=[]
    for i,(frame,sig) in enumerate(zip(data["physical"],data["signatures"])):
        body=bytes_of(frame,16384)
        ca.verify_bytes(body,bytes_of(sig,64,exact=True),key)
        event=claim.load(body,claim.EVENT)
        require(fc.exact(event,{"stage":fc.STAGES[i],"previous_evidence_sha256":previous,
                    "authority_epoch":review["authority_epoch"],"request_id":review["request_id"],
                    "plan_digest":review["plan_sha256"],"source_uuid":F["source_vm_uuid"],"destination_uuid":F["recovery_vm_uuid"]}))
        previous=hashlib.sha256(body).hexdigest();pins.append(previous);events.append(event)
    own=h.final(data["warm_snapshot"],F["snapshot"])  # native C Restic repository: check --read-data and all selected bytes
    require(review["source_fence_sha256"]==pins[1] and review["cold_point_sha256"]==pins[2])
    require(F["run_id"]==f.INFO["run"] and F["storage_vm_uuid"]==f.INFO["vm_uuid"] and F["storage_disk_uuid"]==f.INFO["disk_uuid"])
    require(fc.exact(F,{"backup_id":own["backup"],"manifest":own["manifest"],"snapshot":own["snapshot"],
                        "captured_at":own["captured_at"],"repository_id":own["repository"],"release":own["release"],
                        "image_digest":own["image"],"backup_type":"full-dr"}))
    require(fc.exact(events[1]["observations"],{"old_writable":False,"old_delivery":False,
                 "old_boot_fenced":True,"storage_fence":fc.FENCE,"delivery_fence":fc.FENCE}))
    require(fc.exact(events[2]["observations"],{"source_disk_fenced":True,"cold_snapshot_verified":True,
                 "source_quiesced":True,"backup_manifest_sha256":F["manifest"],"snapshot":F["snapshot"],
                 "repository_id":F["repository_id"],"captured_at":F["captured_at"]}))
    from datetime import datetime, timedelta, timezone
    from gfctl.contracts import canonical, utc
    require(utc(events[1]["observed_at"])<=utc(own["captured_at"])<=utc(events[2]["observed_at"]))
    # Start the stock short issuance window only AFTER the separate native Restic check.
    issued=datetime.now(timezone.utc)
    end=min(issued+timedelta(seconds=29),utc(data["authority_deadline"]))
    require(utc(events[2]["observed_at"])<=issued<end)
    raw=canonical(review | {"issued_at":issued.isoformat(),"expires_at":end.isoformat()})
    inpath=KEYDIR/"review-to-sign.json"
    write_once(inpath,raw,0o600)
    sig=f.run("/usr/bin/openssl","pkeyutl","-sign","-rawin","-inkey",KEYDIR/"private.pem","-in",inpath).stdout
    require(len(sig)==64)
    return {"review":base64.b64encode(raw).decode("ascii"),"signature":base64.b64encode(sig).decode("ascii"),"verified_manifest":own["manifest"],
            "files":len(own["files"]),"local_repository_checked":True}


def cold_gate():
    require(f.INFO["role"]=="a" and f.INFO["planned"])
    db=f.DATA/"source/state/SQLite.db"
    require(db.is_file() and f.run("blockdev","--getro","/dev/vdb").stdout.strip()==b"1")
    try:
        fd=os.open(db,os.O_WRONLY|os.O_NOFOLLOW)
    except OSError as exc:require(exc.errno==errno.EROFS)
    else:
        os.close(fd);raise RuntimeError("original database unexpectedly writable")
    try:f.deliver()
    except TimeoutError:pass
    else:raise RuntimeError("isolated old sender unexpectedly reached delivery sink")
    return {"write_denied":True,"delivery_denied":True}


def receiver():
    require(f.INFO["role"]=="b" and not Path("/run/docker.sock").exists())
    cfg=json.loads(Path("/etc/gfctl-v2/disposable-lab.json").read_bytes())
    c=json.loads(Path("/etc/gfctl-disposable.json").read_bytes())
    H=json.loads(Path("/etc/gfctl-v2/offsite-recovery.json").read_bytes())
    uid=pwd.getpwnam("gfctl-restore-operator").pw_uid
    require(cfg["roles"].get(str(uid))==["view","restore"] and c["restore_selection"]==H
            and c["run"]==f.INFO["run"] and c["uuid"]==f.INFO["vm_uuid"])
    return cfg,c,H,uid


def reserve():
    claim,ca,_,_=load()
    cfg,c,H,uid=receiver()
    data=payload(("site","storage","admission","admission_sig","reservation"))
    site=bytes_of(data["site"],4096);storage=bytes_of(data["storage"],4096)
    require(site==bytes_of(f.INFO["stage_site_public"],4096) and site!=storage)
    admission=bytes_of(data["admission"],16384);signature=bytes_of(data["admission_sig"],64,exact=True)
    ca.verify_bytes(admission,signature,site)
    raw=bytes_of(data["reservation"],16384);r=claim.load(raw,claim.RESERVED)
    from gfctl.contracts import digest
    require(r["scope"]==claim.SCOPE and r["restore_uid"]==uid and r["rehearsal_sha256"]==digest(H)
            and r["storage_key_sha256"]==ca.sha(storage) and r["admission_sha256"]==ca.sha(admission)
            and r["destination"]["installation_id"]==c["installation_id"] and r["destination"]["volume_id"]==c["volume_id"]
            and r["destination_boot"]==Path("/proc/sys/kernel/random/boot_id").read_text().strip())
    fresh_public_trust(ca.POLICY)
    fresh_public_trust(claim.POLICY)
    for p,b in ((ca.PUBLIC_KEY,site),(claim.STORAGE_KEY,storage),(ca.ADMISSION,admission),
                (ca.SIGNATURE,signature),(claim.RESERVATION,raw)):write_once(p,b)
    return {"enrolled":True,"restore_uid":uid,"rehearsal_sha256":digest(H)}


def publish_review():
    receiver()
    claim,ca,fc,_=load()
    data=payload(("review","signature","physical","signatures"))
    review=bytes_of(data["review"],16384)
    sig=bytes_of(data["signature"],64,exact=True)
    who=claim.load(review,claim.FINAL_FIELDS)
    require(who["scope"]==claim.SCOPE and who["kind"]=="gfctl-disposable-final-selection/1")
    ca.verify_bytes(review,sig,ca.protected(claim.STORAGE_KEY,4096))
    require(type(data["physical"]) is list and type(data["signatures"]) is list and len(data["physical"])==len(data["signatures"])==3)
    site=ca.protected(ca.PUBLIC_KEY,4096);previous=None
    for i,(p,s) in enumerate(claim.CHAIN):
        raw=bytes_of(data["physical"][i],16384);signature=bytes_of(data["signatures"][i],64,exact=True)
        ca.verify_bytes(raw,signature,site);ev=claim.load(raw,claim.EVENT)
        require(fc.exact(ev,{"stage":fc.STAGES[i],"previous_evidence_sha256":previous}))
        previous=ca.sha(raw)
        write_once(p,raw);write_once(s,signature)
    write_once(claim.FINAL,review);write_once(claim.FINAL_SIG,sig)
    return {"published":True,"final_selection_sha256":hashlib.sha256(review).hexdigest()}


def publish_grant():
    receiver()
    claim,ca,_,move=load()
    data=payload(("grant","sig"))
    raw=bytes_of(data["grant"],16384);sig=bytes_of(data["sig"],64,exact=True)
    ca.verify_bytes(raw,sig,ca.protected(ca.PUBLIC_KEY,4096))
    grant=claim.load(raw,move.GRANT_FIELDS)
    require(grant["kind"]==move.GRANT_KIND and grant["scope"]==move.GRANT_SCOPE)
    write_once(move.GRANT,raw);write_once(move.GRANT_SIG,sig)
    return {"published":True,"stage_grant_sha256":ca.sha(raw)}


# The stock backup verifier intentionally refuses a bundle owned by another UID.
# The outer root helper proves enrollment/custody; a separate, permanently
# dropped child checks the bytes as the actual installed owner on the same disk.
VERIFY_STAGE_BYTES=r"""
import hashlib,json,sqlite3,sys
from contextlib import closing
from pathlib import Path
sys.path.insert(0,sys.argv[1])  # explicit SHA-checked wheel on read-only LAB input media
from gfctl.core import backup
from gfctl.core.backup_fs import digest_file,private
work=Path(sys.argv[2]);op,manifest=sys.argv[3:]
try:
    b=backup.verify(work/"installed-move-private-restic"/"restores"/("drill-"+op),manifest)
except (OSError,ValueError,TypeError,KeyError):
    raise SystemExit(21)
try:
    vol=private(work/"installed-restores"/("private-move-"+op),True)
    if vol.stat().st_dev!=work.stat().st_dev or not all(
            digest_file(private(vol/g["name"]))==(g["size"],g["sha256"]) for g in b["files"]):
        raise ValueError
except (OSError,ValueError,TypeError,KeyError):
    raise SystemExit(22)
try:
    with closing(sqlite3.connect((vol/"SQLite.db").as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        rows=db.execute("SELECT title FROM communication_message").fetchall()
        ef=db.execute('SELECT COUNT(*) FROM "__EFMigrationsHistory"').fetchone()
        if len(rows)!=1 or ef!=(90,) or db.execute("PRAGMA integrity_check").fetchall()!=[("ok",)] or db.execute("PRAGMA foreign_key_check").fetchall():
            raise ValueError
        marker=hashlib.sha256(rows[0][0].encode()).hexdigest()
except (OSError,ValueError,TypeError,AttributeError,sqlite3.Error):
    raise SystemExit(23)
print(json.dumps({"private_volume_hashes":len(b["files"]),"marker_sha256":marker},sort_keys=True))
"""


class StageReadbackRefused(Exception):
    """An enumerated LAB refusal; never include command arguments or guest data."""


def stage_data():
    cfg,c,H,uid=receiver()
    data=payload(("operation","expected_manifest"))
    op,manifest=data["operation"],data["expected_manifest"]
    require(type(op) is str and re.fullmatch("[a-f0-9]{32}",op) and hex64(manifest))
    from gfctl.adapters import cold_selection_claim as claim
    root=Path(cfg["root"]);work=root/"work"
    runner=pwd.getpwnam("gfctl-runner")
    try:
        require(root==Path("/var/lib/gfctl-lab")/("gfctl-lab-"+cfg["instance"])
                and root.stat().st_uid==runner.pw_uid and runner.pw_uid not in (0,uid)
                and runner.pw_gid>0 and work.stat().st_dev==f.DATA.stat().st_dev)
        r=json.loads((work/claim.LEDGER/"stage-receipt.json").read_bytes())
        e=r["evidence"];sel=r["target"]["selection"]
        require(r["operation"]==op and sel["manifest"]==manifest and e["application_started"] is False
                and e["private_volume"]=="private-move-"+op and e["independent_lab_disk"] is True)
    except (OSError,ValueError,KeyError,TypeError,RuntimeError) as exc:
        raise StageReadbackRefused(24) from exc
    wheel,=CD.glob("gfctl-*-py3-none-any.whl")
    require(f.sha(wheel)==f.INFO["stage_wheel_sha256"])
    try:
        reply=subprocess.run(["/usr/bin/python3","-IBu","-c",VERIFY_STAGE_BYTES,str(wheel),str(work),op,manifest],
                user=runner.pw_uid,group=runner.pw_gid,extra_groups=(),umask=0o077,cwd="/",
                env={"PATH":"/usr/bin:/bin","LC_ALL":"C"},stdin=subprocess.DEVNULL,capture_output=True,timeout=140)
        if reply.returncode in (21,22,23):raise StageReadbackRefused(reply.returncode)
        require(reply.returncode==0 and 0<len(reply.stdout)<=512 and not reply.stderr)
        observed=json.loads(reply.stdout)
        require(set(observed)=={"private_volume_hashes","marker_sha256"} and hex64(observed["marker_sha256"])
                and type(observed["private_volume_hashes"]) is int and 0<observed["private_volume_hashes"]<=100000)
    except (OSError,ValueError,TypeError,RuntimeError,subprocess.TimeoutExpired) as exc:
        raise StageReadbackRefused(25) from exc
    return observed | {"materialized_manifest":manifest,"writer":False,"delivery_runtime":False,"old_H":h.held()}


if __name__=="__main__":
    os.umask(0o077)
    try:
        g=f.guard()
        require(len(sys.argv)==5 and f.INFO.get("native_private_stage") is True
                and sys.argv[2:]==[f.INFO["run"],g["vm_uuid"],g["disk"]])
        verbs={"storage-key":storage_key,"storage-review":storage_review,"cold-gate":cold_gate,
               "reserve":reserve,"publish-review":publish_review,"publish-grant":publish_grant,"stage-data":stage_data}
        verb=sys.argv[1]
        if verb in verbs:
            reply=verbs[verb]()
        else:
            require(f.INFO.get("native_inactive_readiness") is True)
            sys.path.insert(0,str(CD))
            import guest_readiness
            try:reply=guest_readiness.call(verb,g)
            except guest_readiness.InactivePolicyRefused:
                print("GFCTL_D05_INACTIVE_POLICY_REFUSED",file=sys.stderr)
                raise SystemExit(3)
        print(json.dumps(reply,sort_keys=True))
    except StageReadbackRefused as exc:
        code=exc.args[0]
        if code in (21,22,23,24,25):
            print("GFCTL_D05_READBACK_REFUSED",code,file=sys.stderr)
        raise SystemExit(3)
    except Exception as exc:
        # Never surface guest stdin, key/credential material, or file contents in hosted logs.
        print("GFCTL_D05_NATIVE_GUEST_REFUSAL",type(exc).__name__,file=sys.stderr)
        raise SystemExit(3)
