"""Internal disposable-LAB F readiness proof; intentionally not a mover, app installer or writer."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone

from gfctl.adapters import cold_selection_claim as claim, cutover_authority as ca
from gfctl.adapters import independent_restic as ir
from gfctl.contracts import canonical, digest, utc
from gfctl.core import backup
from gfctl.core.backup_fs import private
from gfctl.core.lab import Blocked, Recovery, read_private, sync_dir

FENCE = "gfctl-disposable-inactive-fence/1"
GRANT = "gfctl-disposable-inactive-candidate-grant/1"
SCOPE = "verify-private-f-read-only-no-writer-no-route-no-activation"
NATIVE_SCOPE = SCOPE + "/native-baseline"
LATCH = "inactive-candidate"
UUID, HEX, SHORT = claim.UUID, claim.HEX, r"[a-f0-9]{32}"
BIND = {
    "request_id": claim.RID, "plan_sha256": HEX, "authority_epoch": SHORT, "run_id": SHORT,
    "destination_boot": UUID, "destination_installation": UUID, "destination_volume": r"vol-[a-f0-9]{32}",
    "destination_vm_uuid": UUID, "source_vm_uuid": UUID, "source_disk_uuid": UUID,
    "source_fence_sha256": HEX, "cold_point_sha256": HEX, "rehearsal_sha256": HEX,
    "final_selection_sha256": HEX, "repository_id": HEX, "snapshot": HEX, "manifest": HEX,
    "restore_operation_id": SHORT, "restore_event_sha256": HEX, "restore_receipt_sha256": HEX,
}
NATIVE_BIND = BIND | {"status_sha256":HEX,"baseline_sha256":HEX}
OBSERVED = {"source_powered_off": True, "source_disks_in_custody": True, "source_route_held": True,
            "destination_delivery_held": True, "delivery_count": 0, "writer_lease": False,
            "application_activated": False, "dest_route_released": False}


@dataclass(frozen=True)
class Authorities:
    """From separate, pinned enrollment; never deserialize keys from a grant/request."""
    site: bytes
    storage: bytes
    promotion: bytes


def enrolled_authorities():
    # The fixture must feed these public keys through independent root custody
    # before B's restore worker. New code cannot enroll or change them.
    return Authorities(*(ca.protected(p,4096) for p in (ca.PUBLIC_KEY,claim.STORAGE_KEY,
                       claim.POLICY/"inactive-promotion-public.pem")))


def need(ok):
    if not ok:
        raise Blocked("no exact independent inactive-candidate authority")


def exact(s,w):
    return type(s) is dict and set(s)==set(w) and all(type(s[k]) is type(v) and s[k]==v for k,v in w.items())


def fields(raw,keys):
    need(type(raw) is bytes and 0<len(raw)<=16384)
    obj=ca.unique_json(raw)
    need(type(obj) is dict and set(obj)==keys and canonical(obj)==raw)
    return obj


def binding(record, receipt, status, rehearsal, boot):
    """Call only with stock B claim, stand-alone receipt and actor-scoped fresh status.
    No user/CLI-selectable backup, device, destination or op.
    """
    need(type(record) is dict and set(record)==claim.RECORD and record["kind"]==claim.RECORD_KIND)
    need(type(receipt) is dict and set(receipt)=={"operation","target","evidence"})
    target,evidence=receipt["target"],receipt["evidence"]
    final=target["selection"]; op=receipt["operation"]
    need(type(rehearsal) is type(final) is dict and set(final)==set(rehearsal)==ir.SELECTION_FIELDS)
    need({k:v for k,v in rehearsal.items() if k not in claim.CHANGED}==
         {k:v for k,v in final.items() if k not in claim.CHANGED}
         and all(final[k]!=rehearsal[k] for k in ("backup_id","snapshot","manifest"))
         and final["backup_type"]=="full-dr" and final["source_host"]=="lab-a" and final["recovery_host"]=="lab-b"
         and final["source_vm_uuid"]!=final["recovery_vm_uuid"] and final["run_id"]==record["run_id"])
    need(record["destination_boot"]==boot and record["rehearsal_sha256"]==digest(rehearsal)
         and record["final_selection_sha256"]==digest(final) and target["manifest"]==final["manifest"]
         and target["host_id"]=="lab-b" and target["state"]=="stage-verified-final-to-fresh-private-volume"
         and target["backup_id"]==final["backup_id"] and target["repository"]==final["repository_id"])
    from gfctl.adapters.private_move_restore import ref_from,REF_KEYS,BASE_REF_KEYS
    ref=target.get("private_claim")
    need(type(ref) is dict and set(ref)==REF_KEYS and re.fullmatch(HEX,str(ref["stage_grant_sha256"]))
         and {k:ref[k] for k in BASE_REF_KEYS}==ref_from(record))
    summary={"state":"PRIVATE_STAGED","restore_dispatched":True,"writer_authorized":False,"data_only":True,
             "restore_operation_id":op,"restored_private_volume":"private-move-"+op,
             "restore_receipt_sha256":digest(receipt)}
    need(type(status) is dict and all(type(status.get(k)) is type(v) and status[k]==v for k,v in summary.items()))
    proof={"stage":"VERIFIED","full_media":True,"application_started":False,"external_offsite":False,
           "independent_lab_disk":True,"restore_tested":False,"backup":final["backup_id"],
           "snapshot":final["snapshot"],"manifest":final["manifest"],"private_volume":"private-move-"+op}
    need(type(evidence) is dict and all(type(evidence.get(k)) is type(v) and evidence[k]==v for k,v in proof.items()))
    need(all(type(evidence.get(k)) is int and evidence[k]>0 for k in ("files","bytes")))
    out={k:record[k] for k in BIND.keys()&record.keys()}
    out.update(restore_operation_id=op, restore_event_sha256=status["restore_event_sha256"],
               restore_receipt_sha256=summary["restore_receipt_sha256"], destination_vm_uuid=final["recovery_vm_uuid"],
               **{k:final[k] for k in ("source_vm_uuid","source_disk_uuid","repository_id","snapshot","manifest")})
    need(set(out)==set(BIND) and all(type(out[k]) is str and re.fullmatch(p,out[k]) for k,p in BIND.items()))
    return out


def admitted(bind, fence, fence_sig, grant, grant_sig, keys, now,*,native=False):
    required,scope=(NATIVE_BIND,NATIVE_SCOPE) if native is True else (BIND,SCOPE)
    need(set(bind)==set(required) and all(type(bind[k]) is str and re.fullmatch(p,bind[k]) for k,p in required.items()))
    need(isinstance(keys,Authorities) and len({claim.der(x) for x in (keys.site,keys.storage,keys.promotion)})==3)
    f=fields(fence,{"kind","scope","binding_sha256","observed_at","observations"})
    g=fields(grant,{"kind","scope","binding","fence_sha256","issued_at","expires_at"})
    ca.verify_bytes(fence,fence_sig,keys.site)
    ca.verify_bytes(grant,grant_sig,keys.promotion)
    need(f["kind"]==FENCE and f["scope"]==scope and f["binding_sha256"]==digest(bind)
         and exact(f["observations"],OBSERVED))
    need(g["kind"]==GRANT and g["scope"]==scope and exact(g["binding"],bind)
         and g["fence_sha256"]==ca.sha(fence))
    obs,start,end=map(utc,(f["observed_at"],g["issued_at"],g["expires_at"]))
    need(obs<=start<=now<end and 0<=(now-obs).total_seconds()<=30
         and 0<(end-start).total_seconds()<=30)
    return {"binding_sha256":digest(bind),"physical_fence_sha256":ca.sha(fence),
            "promotion_grant_sha256":ca.sha(grant)}


def exclusive(path, obj):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"wb") as stream:
        stream.write(canonical(obj));stream.flush();os.fsync(stream.fileno())
    sync_dir(path.parent)


def fingerprint(path):
    with backup.reader(path) as f:
        st=os.fstat(f.fileno())
        return (st.st_dev,st.st_ino,st.st_mtime_ns,st.st_size,hashlib.file_digest(f,"sha256").hexdigest())


def originals(work,primary,receipt,h):
    """Corroborate sealed H and materialized H, not just unchanged metadata."""
    prior=read_private(receipt,limit=16384)
    op=prior.get("operation")
    need(type(op) is str and re.fullmatch(SHORT,op)
         and prior.get("target",{}).get("selection")==h)
    e=prior["evidence"]
    need(e.get("application_started") is False and e.get("stage")=="VERIFIED"
         and e.get("manifest")==h["manifest"] and e.get("snapshot")==h["snapshot"]
         and e.get("private_volume")=="independent-"+op)
    bundle=work/"installed-restic"/"restores"/("drill-"+op)
    H=backup.verify(bundle,h["manifest"])
    vol=private(work/"installed-restores"/("independent-"+op),True)
    need({p.name for p in vol.iterdir()}=={backup.DB,backup.MEDIA}
         and {p.name for p in private(vol/backup.MEDIA,True).iterdir()}=={Path(g["name"]).name for g in H["files"][1:]})
    files=tuple(fingerprint(private(vol/g["name"])) for g in H["files"])
    need(all((i[3],i[4])==(g["size"],g["sha256"]) for i,g in zip(files,H["files"])))
    return (fingerprint(primary),fingerprint(receipt),fingerprint(private(bundle/backup.MANIFEST)),files)


# Always a disposable mount+network namespace. No persistent mount, app binary,
# arbitrary command runner, address, listening socket or activation path.
MOUNT=r"""
import errno,json,os,sqlite3,stat,subprocess,sys
from contextlib import closing
from pathlib import Path
wheel,work,leaf,target,manifest,host_ns,uid,gid=sys.argv[1:]
uid,gid=int(uid),int(gid)
sys.path.insert(0,wheel)
from gfctl.core import backup
from gfctl.core.backup_fs import private,digest_file,no_links
names={line.split(":",1)[0].strip() for line in Path("/proc/net/dev").read_text().splitlines()[2:] if ":" in line}
if str(Path("/proc/self/ns/net").stat().st_ino)==host_ns or names!={"lo"}:
    raise RuntimeError("no independent network namespace")
if any(r.strip() for r in Path("/proc/net/route").read_text().splitlines()[1:]):
    raise RuntimeError("IPv4 route unexpectedly present")
if any(row.split()[-1]!="lo" for row in Path("/proc/net/ipv6_route").read_text().splitlines() if row.strip()):
    raise RuntimeError("IPv6 interface unexpectedly present")
work=Path(work);src=no_links(work/"installed-restores"/("private-move-"+leaf));dst=no_links(Path(target))
if uid:
    owner,d=src.stat(),dst.stat()
    if (os.geteuid()!=0 or uid<=0 or gid<=0 or owner.st_uid!=uid or not stat.S_ISDIR(owner.st_mode)
            or stat.S_IMODE(owner.st_mode)!=0o700 or d.st_uid!=0 or not stat.S_ISDIR(d.st_mode)
            or any(dst.iterdir())):
        raise RuntimeError("native bind requires exact fixed B ownership before drop")
else:
    private(src,True);private(dst,True)
env={"PATH":"/usr/bin:/bin","LANG":"C"}
def run(argv):
    return subprocess.check_output(argv,stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10,env=env)
run(["/usr/bin/mount","--bind",str(src),str(dst)])
run(["/usr/bin/mount","-o","remount,bind,ro,nosuid,nodev,noexec",str(dst)])
opts=set(run(["/usr/bin/findmnt","-nr","-o","VFS-OPTIONS","-M",str(dst)]).decode("ascii").strip().split(","))
if not ({"ro","nosuid","nodev","noexec"}<=opts and "rw" not in opts and os.path.samefile(src,dst)):
    raise RuntimeError("kernel candidate mount is not sealed")
if uid:
    os.setgroups([]);os.setresgid(gid,gid,gid);os.setresuid(uid,uid,uid)
    caps={k:v.strip() for k,v in (line.split(":",1) for line in Path("/proc/self/status").read_text().splitlines() if ":" in line)}
    if (os.getresuid()!=(uid,)*3 or os.getresgid()!=(gid,)*3 or os.getgroups()
            or any(int(caps[x],16) for x in ("CapEff","CapPrm","CapAmb"))):
        raise RuntimeError("native verifier did not permanently drop root")
private(src,True);private(dst,True)
bundle=work/"installed-move-private-restic"/"restores"/("drill-"+leaf)
doc=backup.verify(bundle,manifest)
if {p.name for p in dst.iterdir()}!={backup.DB,backup.MEDIA}:
    raise RuntimeError("foreign member on candidate view")
media=private(dst/backup.MEDIA,True)
if {p.name for p in media.iterdir()}!={Path(g["name"]).name for g in doc["files"][1:]}:
    raise RuntimeError("foreign media on candidate view")
for g in doc["files"]:
    f=private(dst/g["name"])
    if digest_file(f)!=(g["size"],g["sha256"]):
        raise RuntimeError("candidate bytes differ from F")
    try:fd=os.open(f,os.O_WRONLY|os.O_NOFOLLOW)
    except OSError as exc:
        if exc.errno!=errno.EROFS:raise
    else:
        os.close(fd)
        raise RuntimeError("candidate not read-only")
with closing(sqlite3.connect((dst/backup.DB).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA query_only=ON")
    history=[list(r) for r in db.execute('SELECT MigrationId,ProductVersion FROM "__EFMigrationsHistory" ORDER BY MigrationId')]
    if (history!=doc["compatibility"]["ef_prefix"] or db.execute("PRAGMA integrity_check").fetchall()!=[("ok",)]
            or db.execute("PRAGMA foreign_key_check").fetchone()):
        raise RuntimeError("candidate SQLite schema or integrity differs")
print(json.dumps({"read_only_mount":True,"database_verified":True,"media_verified":True,
                  "network_namespace_separate":True,"files":len(doc["files"])},sort_keys=True))
"""


def prove_mount(wheel,work,op,view,manifest,*,owner=None):
    # A worker may use a private user namespace if its disposable host allows
    # it. Never change host sysctls/profiles, disable isolation or try a fallback.
    if owner is not None:
        need(os.geteuid()==0 and len(owner)==2 and all(type(v) is int and v>0 for v in owner))
    uidmode=["--user","--map-root-user"] if os.geteuid() else []
    ug=tuple(map(str,owner or (0,0)))
    p=subprocess.run(["/usr/bin/unshare",*uidmode,"--mount","--net","--propagation","private","/usr/bin/python3",
                      "-IBu","-c",MOUNT,str(wheel),str(work),op,str(view),manifest,str(Path("/proc/self/ns/net").stat().st_ino),*ug],
                     stdin=subprocess.DEVNULL,capture_output=True,env={"PATH":"/usr/bin:/bin","LANG":"C"},cwd="/",timeout=140)
    if p.returncode!=0 or not 1<=len(p.stdout)<=1024 or p.stderr:
        raise Recovery("no independently verified inactive candidate mount; never reuse the claim")
    return ca.unique_json(p.stdout)


def qualify(*, work, wheel, wheel_pin, primary, rehearsal_receipt, record, receipt, status, rehearsal, keys,
            fence, fence_sig, grant, grant_sig):
    """Internal API for a pinned, independently admitted LAB fixture, never a public CLI.

    The caller obtains stock evidence, real physical witness and independent public
    keys from the local trusted enrollment. Fixture primary and working paths are fixed
    by its disposable B role, never supplied by a network client.
    """
    need(os.name=="posix" and not Path("/opt/gf").exists())
    work=private(work,True);private(rehearsal_receipt)
    need(rehearsal_receipt==work/"installed-independent-recovery.json" and fingerprint(wheel)[-1]==wheel_pin)
    live=Path("/proc/sys/kernel/random/boot_id")
    boot=live.read_text().strip()
    bind=binding(record,receipt,status,rehearsal,boot)
    pins=admitted(bind,fence,fence_sig,grant,grant_sig,keys,datetime.now(timezone.utc))
    same=originals(work,primary,rehearsal_receipt,rehearsal)
    slot=work/LATCH
    try:slot.mkdir(mode=0o700)
    except FileExistsError as exc:raise Recovery("inactive proof already began; inspect, never re-run") from exc
    private(slot,True);sync_dir(work)
    intent={"kind":"gfctl-disposable-inactive-intent/1",**pins}
    exclusive(slot/"intent.json",intent)
    view=slot/"view";view.mkdir(mode=0o700)
    op=bind["restore_operation_id"]
    got=prove_mount(wheel,work,op,view,bind["manifest"])
    want={"read_only_mount":True,"database_verified":True,"media_verified":True,"network_namespace_separate":True,
          "files":receipt["evidence"]["files"]}
    if not (exact(got,want) and not any(view.iterdir()) and live.read_text().strip()==boot
            and same==originals(work,primary,rehearsal_receipt,rehearsal)
            and admitted(bind,fence,fence_sig,grant,grant_sig,keys,datetime.now(timezone.utc))==pins):
        raise Recovery("no verified inactive candidate: original state or authority no longer matches")
    out={"kind":"gfctl-disposable-inactive-readiness/1",**pins,**got,
         "immutable_H":True,"business_primary_unchanged":True,"mount_retained":False,
         "application_activated":False,"writer_lease":False,"dest_route_released":False,"app_private_smoke":False,
         "stock_stage3":False,"complete_D05":False}
    exclusive(slot/"receipt.json",out)
    return out


def historical(work):
    """No executable intent, no remount, no writer authority, even after expiry."""
    slot=private(private(work,True)/LATCH,True)
    result=read_private(slot/"receipt.json",limit=8192)
    intent=read_private(slot/"intent.json",limit=8192)
    need(result.get("kind")=="gfctl-disposable-inactive-readiness/1"
         and intent.get("kind")=="gfctl-disposable-inactive-intent/1"
         and all(re.fullmatch(HEX,str(result.get(k))) and result[k]==intent.get(k)
                 for k in ("binding_sha256","physical_fence_sha256","promotion_grant_sha256"))
         and all(result.get(k) is False for k in ("application_activated","writer_lease","dest_route_released",
                                                  "mount_retained","app_private_smoke","stock_stage3","complete_D05")))
    return result | {"historical_only":True}
