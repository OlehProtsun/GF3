"""Durable detached Linux worker dispatch and read-only reattach. No automatic replay or unlock."""
from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3
import socket
import stat
import struct
import sys
import time

from gfctl.contracts import canonical
from gfctl.core.lab import Blocked, Recovery, private_path, read_private


INVENTORY=Path("/var/lib/gfctl-host-controller")
JOBS=Path("/run/gfctl-host-controller/jobs.sock")


def worker_endpoint():
    if not sys.platform.startswith("linux") or os.geteuid()==0 or not hasattr(socket,"SO_PEERCRED"):
        raise Blocked("dedicated nonroot Linux system-worker required")
    import grp,pwd
    if pwd.getpwuid(os.geteuid()).pw_name!="gfctl-host-operator":
        raise Blocked("use the dedicated controller operator identity")
    for p in JOBS.parents:
        st=p.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid!=0 or st.st_mode&0o022:
            raise Blocked("controller worker directory is not system-owned")
    st=JOBS.lstat()
    if not stat.S_ISSOCK(st.st_mode) or st.st_uid!=0 or st.st_nlink!=1 or stat.S_IMODE(st.st_mode)!=0o660 or \
       st.st_gid!=grp.getgrnam("gfctl-host-operators").gr_gid:
        raise Blocked("fixed trusted controller systemd socket is not available")
    return JOBS


def frame(sock,limit,seconds):
    from gfctl.adapters.host_fence_channel import recv_exact
    from gfctl.adapters.cutover_authority import unique_json
    until=time.monotonic()+seconds
    n=struct.unpack("!I",recv_exact(sock,4,until))[0]
    if not 0<n<=limit: raise Blocked("invalid controller frame")
    return unique_json(recv_exact(sock,n,until))


def send(sock,doc):
    raw=canonical(doc)
    if len(raw)>65536:raise Blocked("oversized host job")
    sock.sendall(struct.pack("!I",len(raw))+raw)


def peer_uid(sock):
    return struct.unpack("3i",sock.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,struct.calcsize("3i")))[1]


def dispatch(exe,root,plan,rid):
    from gfctl.adapters import qualified_hosts as hosts
    if exe!=hosts.CUTOVER or root!=INVENTORY:raise Blocked("not the enrolled fixed controller executable and inventory")
    # systemd owns both the listener and separate worker cgroup; SSH/caller death does not stop the job.
    envelope={"protocol":1,"request_id":rid,"plan":plan,"inventory_directory":str(root)}
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as s:
        s.settimeout(8);s.connect(str(worker_endpoint()))
        if peer_uid(s)!=0:raise Blocked("controller system worker socket is not system-owned")
        send(s,envelope)
        reply=frame(s,1024,30)
        if reply!={"status":"accepted","request_id":rid,"plan_digest":plan["consent"]["review_digest"]}:
            raise Recovery("no validated dispatcher acknowledgement; inspect, never submit again")
    end=time.monotonic()+3600
    while time.monotonic()<end:
        path=private_path(root/"host-requests.sqlite")
        with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=5)) as db:
            row=db.execute("SELECT digest,result FROM operations WHERE id=?",(rid,)).fetchone()
        if not row or row[0]!=plan["consent"]["review_digest"]:raise Recovery("request changed during dispatch")
        if row[1] is not None:
            return hosts.read_move_records(root,plan,rid,hosts.verified_move(json.loads(row[1]),plan,rid))
        if (root/"host-evidence"/rid/"failure.json").exists():
            raise Recovery("system worker stopped with incomplete external proof; do not unlock or retry")
        time.sleep(1)
    raise Recovery("worker may still be active; reattach, never restart it")


def finish(root,plan,rid,result):
    """Only the fully verified worker can finish without a connected operator or parent."""
    from gfctl.adapters import qualified_hosts as hosts
    result=hosts.read_move_records(root,plan,rid,hosts.verified_move(result,plan,rid))
    path=private_path(root/"host-requests.sqlite")
    with closing(sqlite3.connect(path.as_uri()+"?mode=rw",uri=True,timeout=5)) as db,db:
        db.execute("PRAGMA synchronous=FULL");db.execute("BEGIN IMMEDIATE")
        row=db.execute("SELECT digest,result FROM operations WHERE id=?",(rid,)).fetchone()
        owners=db.execute("SELECT host FROM active_hosts WHERE id=? ORDER BY host",(rid,)).fetchall()
        if not row or row[0]!=plan["consent"]["review_digest"]:raise Recovery("not the approved worker request")
        if row[1] is not None:
            if json.loads(row[1])!=result or owners: raise Recovery("different terminal result or held claims")
            return result
        if owners!=[("lab-a",),("lab-b",)]: raise Recovery("lost durable claims; no automatic unlock")
        db.execute("UPDATE operations SET result=? WHERE id=?",(canonical(result),rid))
        db.execute("DELETE FROM active_hosts WHERE id=?",(rid,))
    return result


def status(root,rid,source,destination):
    from gfctl.adapters import qualified_hosts as hosts
    from gfctl.cli.host_flow import review_digest
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}",rid) or {source,destination}!={"lab-a","lab-b"}:
        raise Blocked("unknown controller request/host pair")
    root=hosts.inventory_root(root)
    empty={"request_id":rid,"source":source,"destination":destination,"state":"UNKNOWN","verified_checkpoints":[],
           "writer_status":"not inferred","next_action":"do not retry a possibly dispatched operation"}
    path=root/"host-requests.sqlite"
    folder=root/"host-evidence"/rid
    # Dispatch records the ledger first. Observe possible orphan files before
    # taking the ledger snapshot so a concurrent dispatch cannot look orphaned.
    evidence_present=folder.exists() or folder.is_symlink()
    if not path.exists() and not path.is_symlink():
        if evidence_present: raise Recovery("orphan move evidence; independently reconcile")
        return empty
    private_path(path)
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=5)) as db:
        db.execute("BEGIN")
        row=db.execute("SELECT digest,result FROM operations WHERE id=?",(rid,)).fetchone()
        locks=[x[0] for x in db.execute("SELECT host FROM active_hosts WHERE id=? ORDER BY host",(rid,))]
    if not row:
        if locks or evidence_present: raise Recovery("orphan move evidence; independently reconcile")
        return empty
    if row[1] is None:
        if locks!=["lab-a","lab-b"]: raise Recovery("missing or inconsistent move claims; independently reconcile")
    elif locks:
        raise Recovery("terminal result retained with outstanding claims; independently reconcile")
    empty.update(state="RECONCILE_OR_STILL_RUNNING",locked_hosts=locks)
    approved=folder/"approved-plan.json"
    if folder.exists() or folder.is_symlink(): private_path(folder,directory=True)
    if not approved.exists() and not approved.is_symlink():
        if row[1] is not None: raise Recovery("terminal result missing reviewed move evidence; independently reconcile")
        return empty
    plan=read_private(approved,limit=32768)
    if row[0]!=review_digest(plan) or row[0]!=plan["consent"]["review_digest"] or (
            plan["target"]["source"],plan["target"]["destination"])!=(source,destination):
        raise Blocked("request is not for this exact reviewed direction and plan")
    if row[1] is None:
        failure=folder/"failure.json"
        if failure.exists():
            ended=read_private(failure,limit=2048)
            if ended=={"request_id":rid,"plan_digest":row[0],"state":"RECOVERY_REQUIRED","unlocked":False,"replayed":False}:
                empty["state"]="RECOVERY_REQUIRED"
        p=folder/"progress.json"
        if p.exists():
            last=read_private(p,limit=16384)
            name=last.get("next")
            if last.get("request_id")==rid and name in (*hosts.MOVE_STAGES,"restore-private-volume",None):
                empty.update(last_local_intent=name)
        return empty # an intent/request ACK is not proof that the external action completed
    verified=hosts.read_move_records(root,plan,rid,hosts.verified_move(json.loads(row[1]),plan,rid))
    return {**empty,"state":"VERIFIED_COMPLETED","verified_checkpoints":verified["checkpoints"],
            "final_backup_sha256":verified["final_backup_sha256"],"locked_hosts":[],
            "writer_status":"historical evidence, not current live state","next_action":"no replay"}
