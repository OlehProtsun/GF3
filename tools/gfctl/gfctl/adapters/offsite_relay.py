"""Fixed single-destination TLS transport for installed Restic; no request-controlled host or port.

The gfctl main worker remains AF_UNIX-only. Its private systemd socket is accessible only
to the runner UID; the separate relay has no filesystem access to Restic or SSH credentials.
"""
from __future__ import annotations
import asyncio
import hashlib
import os
from pathlib import Path
import socket
import ssl
import stat
import struct
import sys

from gfctl.adapters.installed_identity import trusted_file
from gfctl.adapters.cutover_authority import unique_json
from gfctl.core.lab import Blocked

SOCKET=Path("/run/gfctl-lab-offsite.sock")
CONFIG=Path("/etc/gfctl-v2/offsite-relay-public.json")
CA=Path("/etc/gfctl-v2/offsite-ca.pem")
IP="192.0.2.13"
PORT=8443

def require(ok,why):
    if not ok: raise Blocked(why)

def endpoint():
    require(sys.platform=="linux", "the installed Linux socket is required")
    import grp,pwd
    require(os.geteuid()==pwd.getpwnam("gfctl-runner").pw_uid,
            "only the installed GF worker can select the offsite relay")
    for p in SOCKET.parents:
        s=p.lstat()
        require(stat.S_ISDIR(s.st_mode) and s.st_uid==0 and not s.st_mode&0o022,"untrusted offsite socket parent")
    s=SOCKET.lstat()
    require(stat.S_ISSOCK(s.st_mode) and s.st_uid==0 and s.st_gid==grp.getgrnam("gfctl-runner").gr_gid
            and s.st_nlink==1 and stat.S_IMODE(s.st_mode)==0o660,"no independently installed private offsite relay")
    return str(SOCKET)

def settings():
    import re
    d=unique_json(trusted_file(CONFIG,4096))
    require(isinstance(d,dict) and set(d)=={"policy","ca_sha256","host_id","grant_sha256"}
        and d["policy"]=="fixed-testnet-restic-tls13-v1" and d["host_id"] in {"lab-a","lab-b"}
        and all(isinstance(d[k],str) and re.fullmatch(r"[a-f0-9]{64}",d[k]) for k in ("ca_sha256","grant_sha256")),
        "unknown private offsite relay identity")
    ca=trusted_file(CA,8192)
    require(hashlib.sha256(ca).hexdigest()==d["ca_sha256"],"independent CA no longer matches approved relay")
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version=ssl.TLSVersion.TLSv1_3
    ctx.check_hostname=True
    ctx.hostname_checks_common_name=False
    ctx.load_verify_locations(cadata=ca.decode("ascii"))  # no global CA store, DNS or proxy
    return d["host_id"],ctx

async def forward(sock,host,ctx):
    import pwd
    # The only eligible peer is a direct local Restic process running under this managed service UID.
    require(sock.family==socket.AF_UNIX and sock.getsockname()==str(SOCKET) and
        struct.unpack("3i",sock.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,struct.calcsize("3i")))[1]
        ==pwd.getpwnam("gfctl-runner").pw_uid,"unexpected relay client")
    from gfctl.adapters.independent_restic import route_check
    route_check(host)  # verifies no default route and the enrolled private source IP; AF_INET only HERE.
    cr,cw=await asyncio.open_unix_connection(sock=sock)
    rw=None; tasks=[]
    try:
        # Use a numeric destination, explicit source, pinned CA and a required IP SAN.
        remote=socket.socket(socket.AF_INET,socket.SOCK_STREAM);remote.setblocking(False)
        try:
            remote.bind(({"lab-a":"192.0.2.11","lab-b":"192.0.2.12"}[host],0))
            await asyncio.wait_for(asyncio.get_running_loop().sock_connect(remote,(IP,PORT)),5)
            rr,rw=await asyncio.wait_for(asyncio.open_connection(sock=remote,ssl=ctx,server_hostname=IP,
                ssl_handshake_timeout=5),8)
        except BaseException:
            remote.close();raise
        async def copy(src,dst):
            while True:
                block=await asyncio.wait_for(src.read(65536),75)
                if not block: return
                dst.write(block);await asyncio.wait_for(dst.drain(),75)
        tasks=[asyncio.create_task(copy(cr,rw)),asyncio.create_task(copy(rr,cw))]
        ended,_=await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
        for t in ended: t.result()
        # A local half-close can follow a request with an explicit HTTP content length.
        # Let its peer finish the answer rather than returning a truncated successful response.
        if tasks[0] in ended and not tasks[1].done():
            try: await asyncio.wait_for(tasks[1],75)
            except TimeoutError: pass
    finally:
        for t in tasks:t.cancel()
        if tasks:await asyncio.gather(*tasks,return_exceptions=True)
        for w in (rw,cw):
            if w:
                w.close()
                try:await asyncio.wait_for(w.wait_closed(),3)
                except (OSError,ValueError,TimeoutError):pass

def main():
    try:
        require(sys.platform=="linux" and len(sys.argv)==1 and os.geteuid()>0,"nonroot activated transport required")
        import pwd,grp
        groups={os.getgid(),*os.getgroups()}
        require(pwd.getpwuid(os.geteuid()).pw_name=="gfctl-offsite-relay" and os.geteuid()!=pwd.getpwnam("gfctl-runner").pw_uid
            and groups.isdisjoint({grp.getgrnam("gfctl-runner").gr_gid,grp.getgrnam("gfctl-operators").gr_gid}),
            "offsite relay identity must have no access to credentials, journal or operator socket")
        host,ctx=settings()
        with socket.socket(fileno=os.dup(0)) as s:
            asyncio.run(asyncio.wait_for(forward(s,host,ctx),1200))
        return 0
    except (OSError,ValueError,KeyError,UnicodeError,Blocked,TimeoutError):
        print("Private offsite TLS relay unavailable; no fallback or external destination selected.",file=sys.stderr)
        return 3

if __name__=="__main__": raise SystemExit(main())
