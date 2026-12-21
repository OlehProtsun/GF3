"""Narrow foreground viewer witness for explicitly listed operator processes on disposable Linux.

Never enumerates unrelated processes, parses customer data or emits command lines.
The independently controlled terminal provides the separate rendered-page evidence.
"""
import os
from pathlib import Path
import re
from gfctl.core.lab import Blocked

FRESH="/opt/gfctl-lab/verified/bin/python"
ROUTES={
 "fresh": (FRESH, "-I", "-B", "-m", "gfctl", "--service", "dashboard"),
 "side-by-side": ("/usr/bin/python3", "-I", "-S", "-B", "/opt/gfctl-v2-tool/current/client.py", "dashboard"),
}
SSHD=frozenset(("/usr/sbin/sshd", "/usr/lib/openssh/sshd-session", "/usr/libexec/openssh/sshd-session",
                "/usr/lib/ssh/sshd-session"))

def check(ok,why):
    if not ok:raise Blocked(why)

def bounded(p,limit):
    with p.open("rb") as f:d=f.read(limit+1)
    check(len(d)<=limit,"unexpected size in kernel process witness")
    return d

def witness(pid,route,roles,proc=Path("/proc")):
    check(type(pid) is int and 1<pid<=2**31-1 and route in ROUTES,"unexpected operator process")
    d=proc/str(pid); statparts=bounded(d/"stat",8192).rsplit(b")",1)[1].split()
    ids=next((v.split()[1:] for v in bounded(d/"status",16384).splitlines() if v.startswith(b"Uid:")),None)
    check(ids and len(ids)==4 and len(set(ids))==1 and ids[0]!=b"0" and
          "view" in roles.get(ids[0].decode("ascii"),[]),
          "explicit process is not the enrolled nonroot viewer")
    check(len(statparts)>=20 and int(statparts[4])!=0 and int(statparts[2])>0 and
          statparts[2]==statparts[5],"operator is not an active foreground terminal program")
    tty=os.readlink(d/"fd"/"0")
    check(re.fullmatch(r"/dev/pts/[0-9]+",tty) and os.readlink(d/"fd"/"1")==tty,"operator has no matching PTY")
    argv=bounded(d/"cmdline",512)
    check(argv == b"\0".join(v.encode("ascii") for v in ROUTES[route])+b"\0" and
          os.path.samefile(d/"exe",ROUTES[route][0]),"wrong CLI or launcher; legacy, demo and CLI-only views do not qualify")
    ancestor=int(statparts[1]);visited=set()
    for _ in range(12):
        if ancestor<=1 or ancestor in visited:break
        visited.add(ancestor);parent=proc/str(ancestor)
        if os.readlink(parent/"exe") in SSHD:return (pid,int(statparts[19]),tty)
        cells=bounded(parent/"stat",8192).rsplit(b")",1)[1].split()
        ancestor=int(cells[1])
    raise Blocked("no OpenSSH server in the specified foreground viewer ancestry")
