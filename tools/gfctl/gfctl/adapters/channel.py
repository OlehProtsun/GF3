"""One bounded frame on a fixed Unix socket. Never accept client-controlled units, paths or addresses."""
import json
import os
import stat
import socket
import struct
import sys
from gfctl import PROTOCOL
from gfctl.contracts import canonical
from gfctl.core.lab import Blocked, Dependency

SOCKET="/run/gfctl-lab.sock"
MAX=32768
FIELDS={"snapshot":(set(),),"capabilities":(set(),),"plan":({"action"},{"action","backup_id"}),
        "apply":({"plan","request_id","confirm"},),"ops":(set(),),"attach":({"id"},),
        "show":({"id"},),"recheck-release":({"id"},),"page":({"id","cursor","limit"},),
        "log-checkpoints":(set(),),
        "backup-list":(set(),),"backup-page":({"number"},),"backup-verify":({"backup_id"},),"offsite-status":(set(),),"offsite-observations":(set(),)}

FIELDS.update({"storage-summary":(set(),),"storage-start":(set(),),"storage-show":({"id"},),"storage-cancel":({"id"},),
 "storage-plan":({"scan_id","ids"},),"storage-history":(set(),),"storage-result":({"id"},)})
FIELDS.update({"private-move-claim":({"request_id","plan_sha256"},),
               "private-move-status":({"request_id"},),
               "private-move-stage":({"request_id","plan_sha256"},)})

def read_frame(sock):
    data=bytearray()
    while len(data)<=MAX:
        piece=sock.recv(min(4096,MAX+1-len(data)))
        if not piece: break
        data.extend(piece)
        if b"\n" in piece: break
    if len(data)>MAX or not data.endswith(b"\n") or data.count(b"\n")!=1:
        raise Blocked("invalid local frame")
    def unique(pairs):
        out=dict(pairs)
        if len(out)!=len(pairs): raise Blocked("duplicate frame field")
        return out
    obj=json.loads(data,object_pairs_hook=unique)
    if type(obj) is not dict:
        raise Blocked("invalid response envelope")
    return obj

def send_frame(sock,obj):
    data=canonical(obj)+b"\n"
    if len(data)>MAX: raise Blocked("response over size budget; use a narrower view")
    sock.sendall(data)

def peer_uid(sock):
    if not sys_linux(): raise Dependency("verified Linux SO_PEERCRED required")
    return struct.unpack("3i",sock.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,struct.calcsize("3i")))[1]

def sys_linux():
    return sys.platform=="linux" and hasattr(socket,"SO_PEERCRED")

def dispatch(engine, frame, uid, allowed_uids):
    from gfctl.core import op_pages
    from gfctl.core.service_jobs import DurableService
    if type(uid) is not int or uid not in allowed_uids or uid<=0:
        raise Blocked("peer identity not authorized")
    if type(frame) is not dict or set(frame)!={"protocol","verb","payload"} or type(frame["protocol"]) is not int:
        raise Blocked("invalid local envelope")
    verb,body=frame["verb"],frame["payload"]
    if not isinstance(verb,str) or verb not in FIELDS or type(body) is not dict or set(body) not in FIELDS[verb]:
        raise Blocked("unknown local operation or arguments")
    if frame["protocol"] not in ({1,PROTOCOL} if verb in {"snapshot","ops","attach"} else {PROTOCOL}):
        raise Blocked("unsupported mutation protocol")
    if "backup_id" in body:
        import re
        if not isinstance(body["backup_id"],str) or not re.fullmatch("gf-[0-9a-f]{32}",body["backup_id"]):
            raise Blocked("invalid backup identifier")
        if verb=="plan" and body["action"] not in ("restore","offsite-upload","offsite-verify","offsite-restore"):
            raise Blocked("selection is not accepted for this operation")
    if isinstance(engine,DurableService):
        engine.permit(uid)
        if verb.startswith("storage-"):
            from gfctl.adapters.storage_cleanup import result
            st=getattr(engine,"storage",None)
            if st is None:raise Blocked("no installed storage observer; no fixture fallback")
            if verb=="storage-summary":return st.summary()
            if verb=="storage-start":return st.start(uid)
            if verb=="storage-show":return st.show(body["id"])
            if verb=="storage-history":return st.history()
            if verb=="storage-cancel":return st.cancel(uid,body["id"])
            if verb=="storage-result":return result(st,uid,body["id"])
            if verb=="storage-plan":
                engine.permit(uid,"cleanup")
                return engine.plan(uid,"cleanup",{"scan_id":body["scan_id"],"ids":st.confirm_options(body["scan_id"],body["ids"])})
            raise Blocked("unknown storage verb")
        if verb=="snapshot": return engine.snapshot()
        if verb=="capabilities": return engine.capabilities(uid)
        if verb=="ops": return engine.read(uid,op_pages.recent)
        if verb=="log-checkpoints": return engine.log_checkpoints(uid)
        if verb=="plan":
            if body["action"]=="private-move-restore":raise Blocked("dedicated private move claim required")
            return engine.plan(uid,body["action"],body.get("backup_id"))
        if verb=="apply":
            if type(body["plan"]) is dict and body["plan"].get("action")=="private-move-restore":
                raise Blocked("dedicated private move claim required")
            return engine.submit(uid,body["plan"],body["request_id"],body["confirm"])
        if verb=="show": return engine.read(uid,op_pages.show,body["id"])
        if verb=="recheck-release":return engine.recheck_release(uid,body["id"])
        if verb=="page": return engine.read(uid,op_pages.page,body["id"],body["cursor"],body["limit"])
        if verb=="attach":  # Compatibility with the previous bounded snapshot API; new clients use page.
            from gfctl.core.op_pages import bounded,resolve
            with engine.db() as db:
                op=resolve(db,body["id"])
                rows=db.execute("SELECT body FROM events WHERE op=? ORDER BY seq DESC LIMIT 20",(op,))
                return list(reversed([bounded(x[0],800) for x in rows]))
        if verb=="private-move-claim":
            from gfctl.adapters.cold_selection_claim import claim
            return claim(engine,uid,body["request_id"],body["plan_sha256"])
        if verb in {"private-move-stage","private-move-status"}:
            from gfctl.adapters.private_move_restore import stage, status
            return (stage(engine,uid,body["request_id"],body["plan_sha256"]) if verb=="private-move-stage" else
                    status(engine,uid,body["request_id"]))
        if verb=="offsite-observations":
            from gfctl.adapters.offsite_observations import cached
            return cached(engine.root)  # fixed private cache only; no journal, network or provider probes
        if verb in {"backup-list","backup-page","backup-verify","offsite-status"}:
            from gfctl.adapters.installed_backup import installed_backend
            if verb=='backup-page' and (type(body['number']) is not int or not 0<=body['number']<=1024):raise Blocked('invalid backup history page')
            adapter=installed_backend(engine.root,'backup-list' if verb=='backup-page' else verb,backup_id=body.get("backup_id"))
            if verb=='backup-page':return adapter.list_copies(body['number'])
            if verb=="offsite-status": return adapter.status()
            if verb=="backup-list": return adapter.list_copies()
            return adapter.verify_copy(body["backup_id"])
        raise Blocked("unknown service operation")
    # Old in-process adapter is kept for isolated fixture compatibility tests only.
    actor="uid-"+str(uid)
    if verb=="snapshot": return engine.snapshot()
    if verb=="plan" and "backup_id" not in body: return engine.make_plan(body["action"],actor=actor)
    if verb=="ops": return op_pages.local(engine.root,op_pages.recent)
    if verb=="attach": return engine.events(body["id"])[-20:]
    if verb=="apply": return engine.apply(body["plan"],request_id=body["request_id"],consent_digest=body["confirm"],actor=actor)
    raise Blocked("not available on the fixture compatibility channel")

def request(verb,payload=None,*,timeout=12):
    if not sys_linux():
        raise Dependency("Linux lab system service is unavailable")
    try:
        import grp, pwd
        supplied=os.lstat(SOCKET)
        if (not stat.S_ISSOCK(supplied.st_mode) or supplied.st_uid!=0 or stat.S_IMODE(supplied.st_mode)!=0o660
                or supplied.st_gid!=grp.getgrnam("gfctl-operators").gr_gid):
            raise Blocked("untrusted installed operator socket")
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as s:
            s.settimeout(timeout); s.connect(SOCKET)
            if peer_uid(s) not in {0,pwd.getpwnam("gfctl-runner").pw_uid}:
                raise Blocked("unexpected local service peer")
            send_frame(s,{"protocol":PROTOCOL,"verb":verb,"payload":payload or {}})
            return read_frame(s)
    except (TimeoutError,BrokenPipeError,ConnectionResetError) as exc:
        rid=(payload or {}).get("request_id")
        raise Dependency("client detached; do not repeat an effect; inspect request "+str(rid)) from exc
    except (FileNotFoundError,ConnectionRefusedError,PermissionError,KeyError) as exc:
        raise Dependency("fixed laboratory socket is not available to this operator") from exc
