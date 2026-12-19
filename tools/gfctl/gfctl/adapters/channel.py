"""One JSON frame per connection, fixed local Unix socket; no commands or paths from clients."""
import json
import os
import socket
import struct
from pathlib import Path
from gfctl import PROTOCOL
from gfctl.contracts import canonical
from gfctl.core.lab import Blocked, Dependency

SOCKET="/run/gfctl-lab.sock"
MAX=32768
FIELDS={"snapshot":set(),"plan":{"action"},"apply":{"plan","request_id","confirm"},"ops":set(),"attach":{"id"}}


def read_frame(sock):
    data=bytearray()
    while len(data)<=MAX:
        piece=sock.recv(min(4096,MAX+1-len(data)))
        if not piece:
            break
        data.extend(piece)
        if b"\n" in piece:
            break
    if len(data)>MAX or not data.endswith(b"\n") or data.count(b"\n")!=1:
        raise Blocked("invalid local frame")
    obj=json.loads(data)
    if type(obj) is not dict:
        raise Blocked("invalid response envelope")
    return obj


def send_frame(sock,obj):
    data=canonical(obj)+b"\n"
    if len(data)>MAX:
        raise Blocked("response over size budget; use a narrower view")
    sock.sendall(data)


def peer_uid(sock):
    if not sys_linux():
        raise Dependency("verified Linux SO_PEERCRED required")
    return struct.unpack("3i",sock.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,struct.calcsize("3i")))[1]


def sys_linux():
    import sys
    return sys.platform=="linux" and hasattr(socket,"SO_PEERCRED")


def dispatch(engine, frame, uid, allowed_uids):
    if type(uid) is not int or uid not in allowed_uids:
        raise Blocked("peer identity not authorized")
    if set(frame)!={"protocol","verb","payload"} or type(frame["protocol"]) is not int:
        raise Blocked("invalid local envelope")
    verb,body=frame["verb"],frame["payload"]
    if verb not in FIELDS or type(body) is not dict or set(body)!=FIELDS[verb]:
        raise Blocked("unknown local operation or arguments")
    if frame["protocol"] not in ({1,PROTOCOL} if verb in {"snapshot","ops","attach"} else {PROTOCOL}):
        raise Blocked("unsupported mutation protocol")
    actor="uid-"+str(uid)
    if verb=="snapshot":
        return engine.snapshot()
    if verb=="plan":
        return engine.make_plan(body["action"],actor=actor)
    if verb=="ops":
        return engine.history()[-20:]
    if verb=="attach":
        return engine.events(body["id"])[-20:]
    return engine.apply(body["plan"],request_id=body["request_id"],consent_digest=body["confirm"],actor=actor)


def request(verb,payload=None,*,timeout=10):
    if not sys_linux():
        raise Dependency("Linux lab system service is unavailable")
    try:
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(SOCKET)
            send_frame(s,{"protocol":PROTOCOL,"verb":verb,"payload":payload or {}})
            return read_frame(s)
    except socket.timeout as exc:
        rid=(payload or {}).get("request_id")
        raise Dependency("client detached; do not resubmit, inspect request "+str(rid)) from exc
    except (FileNotFoundError,ConnectionRefusedError) as exc:
        raise Dependency("laboratory socket is not installed") from exc
