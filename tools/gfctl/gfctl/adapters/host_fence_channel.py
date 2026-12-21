"""Protocol with a separately owned physical fence. Never sign, grant a lease, or run guest commands here."""
from __future__ import annotations
import base64
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import socket
import stat
import struct
import sys
import time

from gfctl.adapters import cutover_authority
from gfctl.contracts import canonical, utc
from gfctl.core.lab import Blocked, Dependency, Recovery, sync_dir

ENDPOINT=Path("/run/gfctl-lab-fence/authority-v1.sock")
STAGES=("private_target_verified","source_writers_and_senders_externally_fenced","final_source_point_verified",
        "target_restored_and_verified","old_routes_and_reboot_fenced","writes_may_resume_recorded",
        "single_target_writer_and_sender","commit_and_delivery_verified")
ACTIONS=("inspect-private-target","fence-source-and-senders","capture-quiesced-final-point",
         "verify-restored-private-volume","probe-old-route-and-reboot-interlock","persist-no-return-boundary",
         "release-only-destination","probe-one-commit-and-one-isolated-delivery")
FENCE="persistent-until-explicit-independent-release"


def baseline_gates(final):
    return ({"private_health":True,"target_writable":False,"target_delivery":False},
            {"old_writable":False,"old_delivery":False,"old_boot_fenced":True,"independent_fence":True},
            {"source_quiesced":True,"backup_manifest_sha256":final},
            {"backup_manifest_sha256":final,"database_verified":True,"media_verified":True},
            {"old_route_writable":False,"old_route_delivery":False,"reboot_writable":False},
            {"durable_boundary":"WRITES_MAY_RESUME","target_writable":False},
            {"writer":"destination","sender":"destination","old_writable":False},
            {"independent_commit_observed":True,"delivery_count":1,"old_route_writable":False})


def protected_endpoint():
    if not sys.platform.startswith("linux") or os.geteuid()==0 or not hasattr(socket,"SO_PEERCRED"):
        raise Dependency("requires an enrolled nonroot Linux host controller")
    for p in ENDPOINT.parents:
        st=p.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid!=0 or st.st_mode&0o022:
            raise Blocked("external fence directory is not protected independently")
    st=ENDPOINT.lstat()
    if not stat.S_ISSOCK(st.st_mode) or st.st_uid!=0 or st.st_nlink!=1 or st.st_mode&0o007:
        raise Blocked("external physical-fence socket missing or not independently protected")
    return ENDPOINT


def recv_exact(sock,n,deadline):
    out=bytearray()
    while len(out)<n:
        remaining=deadline-time.monotonic()
        if remaining<=0: raise TimeoutError("independent fence response timed out")
        sock.settimeout(remaining)
        part=sock.recv(n-len(out))
        if not part: raise Recovery("independent fence reply interrupted; never replay")
        out.extend(part)
    return bytes(out)


def exchange(request):
    """Client for the machine/storage/delivery authority, not its implementation or signing key."""
    path=protected_endpoint()
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as s:
        s.settimeout(5); s.connect(str(path))
        _,uid,_=struct.unpack("3i",s.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,struct.calcsize("3i")))
        if uid!=0: raise Blocked("untrusted physical fencing service peer")
        raw=canonical(request)
        if len(raw)>16384: raise Recovery("invalid fence request size")
        s.sendall(struct.pack("!I",len(raw))+raw)
        deadline=time.monotonic()+300
        n=struct.unpack("!I",recv_exact(s,4,deadline))[0]
        if not 0<n<=24576: raise Recovery("invalid independent witness frame")
        answer=cutover_authority.unique_json(recv_exact(s,n,deadline))
        if not isinstance(answer,dict) or set(answer)!={"record","signature"}: raise Recovery("invalid witness envelope")
        return tuple(base64.b64decode(answer[k],validate=True) for k in ("record","signature"))


def exact(obs,expected):
    return isinstance(obs,dict) and all(k in obs and type(obs[k]) is type(v) and obs[k]==v for k,v in expected.items())


def evidence(raw,sig,*,admission,identity,stage,previous,after,now,requirements):
    if not (isinstance(raw,bytes) and 0<len(raw)<=16384 and isinstance(sig,bytes) and len(sig)==64):
        raise Recovery("invalid independent attestation bytes")
    cutover_authority.verify_stage(raw,sig,admission)
    doc=cutover_authority.unique_json(raw)
    if not exact(doc,{**identity,"stage":stage,"authority_epoch":admission["authority_epoch"],"previous_evidence_sha256":previous}):
        raise Recovery("unrelated independent stage, request, host identities, epoch or chain")
    stamp=utc(doc.get("observed_at"))
    if not after<=stamp<=now or (now-stamp).total_seconds()>30:
        raise Recovery("stale, future or out-of-order independent witness")
    if not exact(doc.get("observations"),requirements):
        raise Recovery("physical fencing authority has not independently proved this gate")
    return doc,hashlib.sha256(raw).hexdigest(),stamp


def exclusive(path, data):
    fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    with os.fdopen(fd,"wb") as stream:
        stream.write(data); stream.flush(); os.fsync(stream.fileno())
    sync_dir(path.parent)
