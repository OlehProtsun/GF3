"""Fixed service adapter for a positively identified *disposable* Linux VM only.

The registry is operator-installed and root-owned. The repository ships no active registry.
There is no production profile, shell evaluation, Docker/SSH access or general unit control.
"""
import json
import os
import re
import socket
import stat
import subprocess
import sys
from pathlib import Path
from gfctl.core.lab import Blocked, Dependency, Recovery, atomic_json, read_private
from gfctl.core.engine import Engine, SUPPORTED
from gfctl.adapters.channel import dispatch, peer_uid, read_frame, send_frame

PROFILE=Path("/etc/gfctl-v2/disposable-lab.json")
UNIT="gfctl-synthetic-app.service"
SYSTEMCTL="/usr/bin/systemctl"
VERBS={"app-start":"start","app-stop":"stop","app-restart":"restart"}


def configure():
    if sys.platform!="linux" or os.geteuid()==0:
        raise Blocked("unprivileged installed Linux lab account required")
    # These are fixed VM paths. Do not initialize, discover a different host, or read project env.
    for p in (PROFILE.parent,PROFILE):
        s=p.lstat()
        if s.st_uid!=0 or s.st_mode&0o022 or stat.S_ISLNK(s.st_mode):
            raise Blocked("registry must be independently root-owned and non-writable")
    if not stat.S_ISREG(PROFILE.lstat().st_mode) or PROFILE.stat().st_size>8192:
        raise Blocked("invalid registry file")
    conf=json.loads(PROFILE.read_bytes())
    if set(conf)!={"host_id","machine_id","root","instance","allowed_uids","operator_console","isolated","v1_disabled"}:
        raise Blocked("unknown registry")
    if (conf["host_id"] not in {"lab-a","lab-b"} or conf["isolated"] is not True or conf["v1_disabled"] is not True
        or conf["operator_console"] is not True or not re.fullmatch(r"[a-f0-9]{32}",str(conf["machine_id"]))
        or Path("/etc/machine-id").read_text().strip()!=conf["machine_id"]):
        raise Blocked("disposable VM identity or isolation could not be proven")
    virt=subprocess.run(["/usr/bin/systemd-detect-virt","--vm","--quiet"],stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env={"LANG":"C"},timeout=3,check=False)
    if virt.returncode!=0:
        raise Blocked("confirmed disposable VM required")
    root=Path(conf["root"])
    if root.parent!=Path("/var/lib/gfctl-lab") or root!=root.resolve():
        raise Blocked("wrong disposable lab service root")
    from gfctl.core.lab import open_lab
    m=open_lab(root)
    if m["host_id"]!=conf["host_id"] or m["instance"]!=conf["instance"]:
        raise Blocked("lab slot identity mismatch")
    allow=conf["allowed_uids"]
    if not isinstance(allow,list) or not allow or any(type(i) is not int or i<=0 for i in allow):
        raise Blocked("explicit nonroot peer allowlist is required")
    return root,allow


class LinuxLabService:
    supported=SUPPORTED

    def __init__(self,root):
        self.root=root
        self.receipt=root/"work"/"linux-effect.json"

    def show(self):
        p=subprocess.run([SYSTEMCTL,"--system","--no-pager","show",UNIT,"--property=LoadState,ActiveState,InvocationID"],
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,stdin=subprocess.DEVNULL,
            timeout=10,check=True,env={"LANG":"C","PATH":"/usr/bin:/bin"})
        out=dict(line.split("=",1) for line in p.stdout.decode("ascii").splitlines() if "=" in line)
        if out.get("LoadState")!="loaded" or out.get("ActiveState") not in {"active","inactive"}:
            raise Blocked("synthetic Linux unit missing or indeterminate")
        return out

    def observe(self):
        row=self.show()
        receipt=read_private(self.receipt) if self.receipt.exists() else {}
        return {"identity":UNIT,"state":row["ActiveState"],"invocation":row.get("InvocationID"),
                "last_operation":receipt.get("operation")}

    def execute(self,action,op,target):
        # Even with a forged request neither the command, unit nor path is supplied by the UI.
        subprocess.run([SYSTEMCTL,"--system","--no-ask-password",VERBS[action],UNIT],check=True,
             stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,stdin=subprocess.DEVNULL,timeout=60,env={"LANG":"C","PATH":"/usr/bin:/bin"})
        after=self.show()
        if after["ActiveState"]!=("active" if target["state"]=="running" else "inactive"):
            raise Recovery("fixed unit state unknown")
        atomic_json(self.receipt,{"operation":op,"unit":UNIT,"state":after["ActiveState"],"invocation":after.get("InvocationID")})
        return {"source":"systemd readback of synthetic lab unit","health":None}

    def reconcile(self,op,target):
        if not self.receipt.exists():
            return False
        r=read_private(self.receipt)
        actual=self.show()
        return r["operation"]==op and r["state"]==actual["ActiveState"] and r["invocation"]==actual.get("InvocationID")


def serve():
    from gfctl.contracts import Invalid
    with socket.socket(fileno=os.dup(0)) as conn:
        conn.settimeout(8)
        try:
            root,allowed=configure()
            uid=peer_uid(conn)
            if uid not in allowed:
                raise Blocked("peer identity not authorized")
            boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip()
            obj=dispatch(Engine(root,adapter=LinuxLabService(root),boot_id=boot),read_frame(conn),uid,allowed)
            reply={"code":0,"value":obj}
        except Recovery:
            reply={"code":6,"error":"Recovery required; inspect before retrying."}
        except (Blocked,ValueError,TypeError):
            reply={"code":3,"error":"Request blocked by lab policy."}
        except Exception:
            reply={"code":5,"error":"Laboratory service unavailable."}
        try:
            send_frame(conn,reply)
        except (BrokenPipeError,ConnectionResetError):
            pass  # The job already completed and its durable journal is independent of SSH.
    return 0


if __name__=="__main__":
    sys.exit(serve())
