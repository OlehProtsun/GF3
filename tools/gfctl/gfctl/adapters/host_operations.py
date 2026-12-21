"""Executable controller for approved two-VM moves. Never grants its own writer rights."""
from __future__ import annotations
from contextlib import closing
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import sqlite3
import socket
import sys
import tempfile

from gfctl.adapters import qualified_hosts as hosts, host_fence_channel as fence, cutover_authority
from gfctl.adapters.host_restore_peer import InstalledPeer, preflight, restore, require, ID, HEX, COPY
from gfctl.contracts import canonical, digest, utc
from gfctl.core.lab import Blocked, Dependency, Recovery, atomic_json, private_path, sync_dir

RID=r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}"
UUID=r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"


def reviewed(envelope):
    from gfctl.cli import parser
    from gfctl.cli.host_flow import make,check_approval
    if not isinstance(envelope,dict) or set(envelope)!={"protocol","request_id","plan","inventory_directory"} or \
       type(envelope["protocol"]) is not int or envelope["protocol"]!=1 or not re.fullmatch(RID,str(envelope["request_id"])):
        raise Blocked("not an approved controller request")
    rid,doc=envelope["request_id"],envelope["plan"]
    from gfctl.adapters.host_dispatch import INVENTORY
    root=hosts.inventory_root(envelope["inventory_directory"])
    require(root==INVENTORY,"dedicated controller inventory required")
    t=doc["target"]; a,b=doc["current"]["vms"]; pin=doc["consent"]["review_digest"]
    require(doc["action"]=="migrate" and t["scenario"]=="planned-move" and {a["host"],b["host"]}=={"lab-a","lab-b"}
            and t["source"]==a["host"] and t["destination"]==b["host"],"not an enrolled disposable two-host move")
    fresh=make(parser().parse_args(["migrate","--from",t["source"],"--to",t["destination"],"--controller-dir",str(root)]))
    check_approval(doc,fresh,pin)
    require(not fresh["policy"]["apply_blocks"],"cutover not admitted")
    require(Path(sys.argv[0])==hosts.CUTOVER,"execution is allowed only at the separately pinned controller path")
    hosts.pinned((hosts.CUTOVER,),t["controller"]["driver_sha256"],hosts.source_controller())
    # No creation or repair here. Only the public exact-approval entry point creates the two host claims.
    p=private_path(root/"host-requests.sqlite")
    with closing(sqlite3.connect(p.as_uri()+"?mode=ro",uri=True,timeout=5)) as db:
        row=db.execute("SELECT digest,result FROM operations WHERE id=?",(rid,)).fetchone()
        claims=db.execute("SELECT host FROM active_hosts WHERE id=? ORDER BY host",(rid,)).fetchall()
    require(row==(pin,None) and claims==[("lab-a",),("lab-b",)],"missing exact durable claims on both hosts")
    return root,rid,doc


def new_run(root,rid):
    require(bool(re.fullmatch(RID,rid)),"invalid host request")
    evidence=root/"host-evidence"
    try:
        evidence.mkdir(mode=0o700); sync_dir(root)
    except FileExistsError: pass
    private_path(evidence,directory=True)
    target=evidence/rid
    try: target.mkdir(mode=0o700)
    except FileExistsError as exc: raise Recovery("existing move evidence; reconcile, never replay physical actions") from exc
    sync_dir(evidence)
    return private_path(target,directory=True)


def drive(root,rid,doc,peer,*,exchange=fence.exchange,now=lambda:datetime.now(timezone.utc),folder=None):
    if folder is None: folder=new_run(root,rid)
    fence.exclusive(folder/"approved-plan.json",canonical(doc))
    a,b=doc["current"]["vms"]; adm=doc["target"]["controller"]["admission"]
    identity=dict(request_id=rid,plan_digest=doc["consent"]["review_digest"],source_uuid=a["uuid"],destination_uuid=b["uuid"],
                  source_volume=a["volume_id"],destination_volume=b["volume_id"],fence_authority=a["fence_authority"])
    checks=[]; previous=None; stamp=utc(doc["timestamp"]); point={}; restored={}; final=None
    for i,stage in enumerate(fence.STAGES):
        # The independent site interlock owns source disks, external delivery and writer release.
        # It must never auto-reenable the old VM when SSH is lost, the program exits or a lease times out.
        if i==3:
            atomic_json(folder/"progress.json",{"request_id":rid,"next":"restore-private-volume","checkpoints":checks})
            restored=restore(peer,rid,doc,point)
            fence.exclusive(folder/"installed-restore.json",canonical(restored))
        if i==6:
            require((now()-stamp).total_seconds()<=15,"durable writer boundary no longer fresh; do not activate or replay")
        request={"protocol":1,"scope":"disposable-two-vm","action":fence.ACTIONS[i],"stage":stage,**identity,
                 "authority_epoch":adm["authority_epoch"],"previous_evidence_sha256":previous,
                 "source":a["host"],"destination":b["host"],"driver_sha256":doc["target"]["controller"]["driver_sha256"],
                 "admission_sha256":adm["admission_sha256"],"source_receipt_sha256":a["receipt_sha256"],
                 "destination_receipt_sha256":b["receipt_sha256"],"final_point":point,"installed_restore":restored}
        # Persist intent before sending: crash/lost ACK is never a reason to reissue any stage.
        fence.exclusive(folder/(stage+".intent.json"),canonical(request))
        atomic_json(folder/"progress.json",{"request_id":rid,"next":stage,"checkpoints":checks})
        raw,sig=exchange(request)
        facts={}
        if i==2:
            # Values are not used in any action before evidence() authenticates the exact bytes below.
            facts=cutover_authority.unique_json(raw)["observations"]
            final=facts.get("backup_manifest_sha256")
            require(re.fullmatch(HEX,str(final)) and re.fullmatch(COPY,str(facts.get("backup_id"))) and
                    all(re.fullmatch(HEX,str(facts.get(k))) for k in ("snapshot","repository_id")) and
                    all(re.fullmatch(UUID,str(facts.get(k))) for k in ("source_disk_uuid","storage_vm_uuid","storage_disk_uuid"))
                    and re.fullmatch(ID,str(facts.get("source_instance"))) and
                    facts["source_disk_uuid"]!=facts["storage_disk_uuid"] and facts["storage_vm_uuid"] not in (a["uuid"],b["uuid"]),
                    "final recovery point lacks independent storage and source identities")
        rules=(
            {"source_receipt_sha256":a["receipt_sha256"],"destination_receipt_sha256":b["receipt_sha256"],
             "hardware_fence_ready":True,"restore_role_enrolled":True},
            {"storage_fence":fence.FENCE,"delivery_fence":fence.FENCE,"old_reboot_delivery":False},
            {"source_disk_fenced":True,"capture_source":"physically-fenced-source","cold_snapshot_verified":True},
            {**restored,"target_writable":False,"target_delivery":False,"selected_volume_is_staged_primary":True,
             "app_private_smoke":True,"outbox_held":True},
            {"reboot_delivery":False,"old_boot_fenced":True,"storage_fence":fence.FENCE,"delivery_fence":fence.FENCE},
            {"old_writable":False,"old_delivery":False,"old_boot_fenced":True,"target_delivery":False,
             "storage_fence":fence.FENCE,"delivery_fence":fence.FENCE,"restore_event_sha256":restored.get("restore_event_sha256")},
            {"old_delivery":False,"old_boot_fenced":True,"only_destination_has_writer_lease":True,
             "restore_event_sha256":restored.get("restore_event_sha256")},
            {"old_route_delivery":False,"source_remains_physically_fenced":True,"reboot_delivery":False,
             "delivery_sink":"isolated-receipt-only","restore_event_sha256":restored.get("restore_event_sha256")})
        event,sha,observed=fence.evidence(raw,sig,admission=adm,identity=identity,stage=stage,previous=previous,
              after=stamp,now=now(),requirements={**fence.baseline_gates(final)[i],**rules[i]})
        if i==0: preflight(peer,doc,event["observations"].get("rehearsal_backup_id"))
        if i==2:
            capture=utc(facts["captured_at"])
            require(stamp<=capture<=observed,"final captured data predates the independent source fence")
            point={k:facts[k] for k in ("backup_id","snapshot","repository_id","backup_manifest_sha256","captured_at",
                                         "source_disk_uuid","storage_vm_uuid","storage_disk_uuid","source_instance")}
        fence.exclusive(folder/(stage+".json"),raw); fence.exclusive(folder/(stage+".sig"),sig)
        checks.append({"stage":stage,"evidence_sha256":sha}); previous,stamp=sha,observed
    receipt={**identity,"action":"migrate","source":a["host"],"destination":b["host"],"status":"migrated",
             "final_backup_sha256":final,"checkpoints":checks}
    verified=hosts.read_move_records(root,doc,rid,hosts.verified_move(receipt,doc,rid))
    fence.exclusive(folder/"result.json",canonical(verified))
    atomic_json(folder/"progress.json",{"request_id":rid,"next":None,"checkpoints":checks})
    return verified


def serve(sock):
    from gfctl.adapters import host_dispatch as jobs
    if not sys.platform.startswith("linux") or os.geteuid()==0 or sock.family!=socket.AF_UNIX or jobs.peer_uid(sock)!=os.geteuid():
        raise Blocked("a system-managed controller socket and same dedicated operator UID are required")
    jobs.worker_endpoint()
    root,rid,doc=reviewed(jobs.frame(sock,65536,8))
    # Acquire request ownership before ACK. A second connection can never take another worker's failure/finish path.
    folder=new_run(root,rid)
    try:
        try:jobs.send(sock,{"status":"accepted","request_id":rid,"plan_digest":doc["consent"]["review_digest"]})
        except (BrokenPipeError,ConnectionResetError):pass # durable intent stays valid when the client disappears
        with tempfile.TemporaryDirectory(prefix="gfctl-installed-restore-") as home:
            result=drive(root,rid,doc,InstalledPeer(root,doc["current"]["vms"][1],home),folder=folder)
        return jobs.finish(root,doc,rid,result)
    except Exception:
        fence.exclusive(folder/"failure.json",canonical({"request_id":rid,"plan_digest":doc["consent"]["review_digest"],
                        "state":"RECOVERY_REQUIRED","unlocked":False,"replayed":False}))
        raise


def main(args=None):
    args=sys.argv[1:] if args is None else args
    if args==["--self-check"]:
        print('{"driver":"host-operations-v1","scope":"isolated-two-VM","protocol":1,"writer_authority":"external-only","live_check":false}')
        return 0
    if args!=["apply-reviewed-move"]: return 2
    try:
        if not sys.platform.startswith("linux"):raise Blocked("requires Linux system socket")
        with socket.socket(fileno=os.dup(sys.stdin.fileno())) as sock:
            serve(sock)
        return 0
    except (OSError,ValueError,TypeError,KeyError,IndexError,RuntimeError,sqlite3.Error,TimeoutError):
        print("Cutover refused or interrupted. Inspect retained host evidence; never replay or reopen source.",file=sys.stderr)
        return 3


if __name__=="__main__": raise SystemExit(main())
