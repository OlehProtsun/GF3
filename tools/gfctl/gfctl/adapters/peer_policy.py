"""Fresh, read-only host credential-policy testimony for an already-approved disposable release.
No command, path, account, permission, remediation or cached grant is accepted from a caller.
"""
import os
from pathlib import Path
import re
import secrets
import socket
import stat
import time

from gfctl.adapters.channel import peer_uid, read_frame, send_frame
from gfctl.core.lab import Blocked

SOCKET="/run/gfctl-lab-peer-policy.sock"
STAGES=("preflight","grant")

def need(ok):
    if not ok:raise Blocked("fresh host peer policy not proven")

def serve(rt,q,uid):
    from gfctl.adapters.release_broker import Controller,role
    need(type(uid) is int and uid==0 and type(q) is dict and set(q)=={"nonce","operation","approved","boot","stage"})
    for k,n in (("nonce",32),("operation",32),("approved",64)):
        need(type(q[k]) is str and re.fullmatch("[0-9a-f]{%d}"%n,q[k]))
    need(q["stage"] in STAGES and q["boot"]==rt.boot and rt.base["host_id"]=="lab-a" and rt.base["scenario"]=="new")
    ctrl=Controller(rt);h=rt.h;op=q["operation"];work=ctrl.job(op)
    # Fetch the reviewed target from the root-owned immutable journal, not the client.
    t=h.doc(work/"approved.json")["plan"]["target"]
    a=ctrl.approval(op,t);role(h,a["plan"])
    need(q["approved"]==a["approval_digest"] and t["boot_id"]==rt.boot and t["set_sha256"]==rt.checksum)
    need(t["action"] in ("deploy","rollback","maintenance-off"))
    slots=[s for s in rt.slots if s["release"]==t["release"]];need(len(slots)==1)
    m=rt.signed(slots[0]);keys=("host_id","vm_uuid","instance","installation_id","volume_id","db_device","db_inode","volume_device","volume_inode")
    need(all(m[k]==t[k]==rt.base[k] for k in keys))
    phase=ctrl.status(op)["phase"]
    if q["stage"]=="preflight":
        need(phase=="APPROVED" and not os.path.lexists(rt.inflight))
    else:
        need(phase==("APPROVED" if t["action"]=="maintenance-off" else "REPLACING_STOPPED_IMAGE"))
        need(h.doc(rt.inflight)=={"operation":op,"approved":q["approved"],"boot_id":rt.boot,"release":t["from_release"],"target":t["release"]})
    result=h.verify_peers(m)
    need(type(result) is dict and set(result)=={"peer_controls_verified"} and result["peer_controls_verified"] is True)
    return {"peer_controls_verified":True,"request":q}

def response(req,reply,elapsed):
    need(type(reply) is dict and set(reply)=={"peer_controls_verified","request"} and reply["peer_controls_verified"] is True
         and reply["request"]==req and 0<=elapsed<=45)

def prove(op,approved,boot,stage):
    need(os.geteuid()==0 and stage in STAGES)
    path=Path(SOCKET);p=path.parent.lstat();s=path.lstat()
    need(path.parent.resolve()==Path("/run") and stat.S_ISDIR(p.st_mode) and p.st_uid==0 and not p.st_mode&0o022)
    need(stat.S_ISSOCK(s.st_mode) and stat.S_IMODE(s.st_mode)==0o600 and s.st_uid==s.st_gid==0 and s.st_nlink==1)
    req={"nonce":secrets.token_hex(16),"operation":op,"approved":approved,"boot":boot,"stage":stage}
    start=time.monotonic()
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as conn:
        conn.settimeout(45);conn.connect(SOCKET);need(peer_uid(conn)==0)
        again=path.lstat();need((again.st_dev,again.st_ino)==(s.st_dev,s.st_ino))
        send_frame(conn,req);response(req,read_frame(conn),time.monotonic()-start)

def main():
    from gfctl.adapters.release_broker import load_helper
    from gfctl.adapters.release_runtime import Runtime
    need(os.geteuid()==0)
    with socket.socket(fileno=os.dup(0)) as conn:
        try:
            need(conn.family==socket.AF_UNIX and conn.getsockname()==SOCKET and peer_uid(conn)==0)
            conn.settimeout(5);q=read_frame(conn)
            out=serve(Runtime(load_helper()),q,peer_uid(conn))
        except Exception:out={"peer_controls_verified":False}
        try:send_frame(conn,out)
        except OSError:pass

if __name__=="__main__":main()
