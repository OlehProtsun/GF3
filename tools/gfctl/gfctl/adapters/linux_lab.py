"""Persistent socket-activated local service on a pre-verified disposable systemd guest only."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import socket
import sys
import threading
from gfctl.adapters.channel import SOCKET,dispatch,peer_uid,read_frame,send_frame
from gfctl.adapters.installed_identity import boot_id,current_view_grant,guest,identity,initialize_state,shared_lock
from gfctl.core.lab import Blocked,Dependency,Recovery
from gfctl.core.locks import file_lock
from gfctl.core.storage_objects import EvidenceUnavailable
from gfctl.core.service_jobs import DurableService

def make_service():
    from gfctl.adapters.installed_app import InstalledApp
    from gfctl.adapters.installed_monitor import cached_snapshot
    conf=guest(); root=Path(conf["root"]); identity(root)
    enrolled_boot=boot_id()
    def authorize(uid,role):
        if role=="view":
            return current_view_grant(conf,uid,enrolled_boot)
        current=guest()
        return current==conf and role in current["roles"].get(str(uid),[])
    from gfctl.adapters.installed_storage import Storage
    from gfctl.adapters.storage_cleanup import Cleanup
    storage=Storage(root,identity,lambda:cached_snapshot(conf,enrolled_boot),enrolled_boot)
    def factory(action,selection):
        if action=="private-move-restore":
            from gfctl.adapters.private_move_restore import PrivateMoveRestore
            return PrivateMoveRestore(root,selection)
        if action=="cleanup":return Cleanup(storage,selection)
        from gfctl.adapters.installed_release import ACTIONS,InstalledRelease
        if action in ACTIONS and selection is None:return InstalledRelease(action)
        if action in InstalledApp.supported and selection is None:
            return InstalledApp(root)
        if action in ("backup","restore","offsite-upload","offsite-verify","offsite-restore"):
            try:
                from gfctl.adapters.installed_backup import installed_backend
            except ImportError as exc:
                raise Dependency("verified installed backup adapter unavailable") from exc
            return installed_backend(root,action,backup_id=selection)
        raise Blocked("no verified fixed adapter")
    from contextlib import nullcontext
    from gfctl.adapters.installed_release import ACTIONS
    # The independent privileged socket worker holds the same legacy lock until its effect completes.
    def outer_lock(action): return nullcontext() if action in ACTIONS else shared_lock(action)
    service=DurableService(root,factory=factory,identity=identity,boot_id=enrolled_boot,authorize=authorize,
        snapshot=lambda:cached_snapshot(conf,enrolled_boot),external_lock=outer_lock)
    service.storage=storage
    return service,{int(x) for x in conf["roles"]}

def handle(conn,service,allow):
    with conn:
        conn.settimeout(8)
        try:
            uid=peer_uid(conn)
            if uid not in allow:raise Blocked("unauthorized peer")
            frame=read_frame(conn)
            reply={"code":0,"value":dispatch(service,frame,uid,allow)}
        except Recovery:
            reply={"code":6,"error":"Recovery required; inspect before retrying."}
        except EvidenceUnavailable as e:
            reply={"code":3,"error":str(e),"reason_code":e.reason_code}
        except (Blocked,ValueError,TypeError,KeyError,RecursionError):
            reply={"code":3,"error":"Request blocked by lab policy; inspect identity, state and role."}
        except Dependency:
            reply={"code":4,"error":"Verified laboratory dependency unavailable."}
        except Exception:
            reply={"code":5,"error":"Laboratory service unavailable."}
        try:
            try:send_frame(conn,reply)
            except Blocked:send_frame(conn,{"code":7,"error":"Result exceeds the bounded view; narrower inspection required."})
        except (OSError,ValueError):
            pass  # Kernel client disconnection does not cancel anything in the service-owned pool.

def serve():
    if os.environ.get("LISTEN_PID")!=str(os.getpid()) or os.environ.get("LISTEN_FDS")!="1":
        raise Blocked("start using the fixed systemd listening socket")
    with socket.socket(fileno=os.dup(3)) as listener:
        if (listener.family!=socket.AF_UNIX or listener.getsockname()!=SOCKET or
                not listener.getsockopt(socket.SOL_SOCKET,socket.SO_ACCEPTCONN)):
            raise Blocked("wrong listening socket")
        service,allow=make_service()
        # At most eight bounded connection handlers, independent of the job pool.
        slots=threading.BoundedSemaphore(8)
        with file_lock(service.root/"locks"/"installed-worker.lock"),ThreadPoolExecutor(max_workers=8) as clients:
            try:
                try: service.inspect_interrupted()
                except (Recovery,Blocked): service.quarantined=True  # live read-only status remains available
                while True:
                    conn,_=listener.accept()
                    if not slots.acquire(False):
                        conn.close(); continue
                    future=clients.submit(handle,conn,service,allow)
                    future.add_done_callback(lambda _:slots.release())
            finally:service.close()

def main(args=None):
    args=sys.argv[1:] if args is None else args
    if args==["init-state"]:initialize_state(); return 0
    if args:raise Blocked("unsupported service mode")
    return serve()

if __name__=="__main__":
    try:sys.exit(main())
    except (OSError,Blocked,Dependency,ValueError):
        sys.exit("verified disposable service unavailable; no fallback")
