"""Pinned independent tooling slots. Never accept a wheel or approval from an app release."""
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from gfctl import PROTOCOL, SCHEMA
from gfctl.core.lab import Blocked, Recovery, atomic_json, private_path, read_private, sync_dir

ORIGIN = "gfctl-reviewed-tools"
LIMIT = 16*1024*1024


def fingerprint(path):
    private_path(path)
    if path.stat().st_size>LIMIT:
        raise Blocked("wheel exceeds offline budget")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inspect(path, approvals, journal_version):
    sha=fingerprint(path)
    permit=approvals.get("digests",{}).get(sha,{})
    if (approvals.get("origin")!=ORIGIN or permit.get("origin")!=ORIGIN
        or not permit.get("version") or not permit.get("review_id")):
        raise Blocked("wheel lacks independent approved origin/digest")
    try:
        with zipfile.ZipFile(path) as wheel:
            files=wheel.infolist()
            if len(files)>2000 or sum(f.file_size for f in files)>LIMIT or len({f.filename for f in files})!=len(files):
                raise Blocked("wheel size/name constraints failed")
            for f in files:
                p=PurePosixPath(f.filename)
                mode=(f.external_attr>>16)&0o170000
                if (p.is_absolute() or ".." in p.parts or "\\" in f.filename or mode==stat.S_IFLNK
                    or not (p.parts[0]=="gfctl" or p.parts[0].endswith(".dist-info"))):
                    raise Blocked("non-package path in wheel")
            if wheel.testzip() is not None:
                raise Blocked("wheel CRC failed")
            meta=json.loads(wheel.read("gfctl/package-info.json"))
            if not {"gfctl/cli/__init__.py","gfctl/core/engine.py","gfctl/__init__.py"}.issubset(wheel.namelist()):
                raise Blocked("missing core modules in wheel")
            if (meta["origin"]!=ORIGIN or meta["distribution"]!="gfctl" or meta["package_version"]!=permit["version"]
                or not meta["protocol_min"]<=PROTOCOL<=meta["protocol_max"]
                or journal_version not in meta["journal_read"] or meta["journal_write"]!=journal_version):
                raise Blocked("incompatible package, protocol, or journal")
    except (OSError, KeyError, ValueError, zipfile.BadZipFile, TypeError) as exc:
        raise Blocked("cannot verify wheel") from exc
    return {"sha256":sha,"version":meta["package_version"],"review_id":permit["review_id"]}


class SlotAdapter:
    supported={"self-update":"activate","self-rollback":"previous"}

    def __init__(self,root):
        self.home=Path(root)/"packages"
        self.root=Path(root)

    def state(self):
        p=self.home/"active.json"
        return read_private(p) if p.exists() else {"active":None,"previous":None,"last_operation":None}

    def observe(self):
        private_path(self.home,directory=True)
        a=self.state()
        trust=read_private(self.home/"trusted-tools.json")
        return {"active":a["active"],"previous":a["previous"],"last_operation":a["last_operation"],
                "trust":hashlib.sha256(json.dumps(trust,sort_keys=True).encode()).hexdigest(),
                "candidate":fingerprint(self.home/"candidate.whl") if (self.home/"candidate.whl").exists() else None}

    def target(self,action, marker):
        state=self.state()
        if action=="self-rollback" and not state["previous"]:
            raise Blocked("no separately verified previous slot")
        slot=("b" if (state["active"] or {}).get("slot")=="a" else "a") if action=="self-update" else state["previous"]["slot"]
        if slot not in ("a","b"):
            raise Blocked("unknown fixed slot")
        wheel=self.home/("candidate.whl" if action=="self-update" else "slot-"+slot+".whl")
        trust=read_private(self.home/"trusted-tools.json")
        info=inspect(wheel,trust,SCHEMA)
        if action=="self-update" and (state.get("active") or {}).get("sha256")==info["sha256"]:
            raise Blocked("reviewed candidate is already active; no update needed")
        if action=="self-rollback" and info["sha256"]!=state["previous"]["sha256"]:
            raise Blocked("previous wheel changed")
        return {"host_id":marker["host_id"],"instance":marker["instance"],"component":"gfctl-package","slot":slot,**info}

    def execute(self,action,op,target):
        slot=target["slot"]
        p=self.home/("slot-"+slot+".whl")
        if action=="self-update":
            fd,tmp=tempfile.mkstemp(prefix=".candidate-",dir=self.home)
            try:
                with os.fdopen(fd,"wb") as out,(self.home/"candidate.whl").open("rb") as src:
                    shutil.copyfileobj(src,out)
                    out.flush()
                    os.fsync(out.fileno())
                if fingerprint(Path(tmp))!=target["sha256"]:
                    raise Recovery("wheel changed during staging")
                os.replace(tmp,p)
                sync_dir(self.home)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
        if fingerprint(p)!=target["sha256"]:
            raise Recovery("candidate changed before self-check")
        code=("import sys;sys.path.insert(0,sys.argv[1]);"
              "from gfctl.cli import main;raise SystemExit(main(['self','check','--json']))")
        env={"PYTHONDONTWRITEBYTECODE":"1"}
        if os.name=="nt":
            env["SystemRoot"]=os.environ.get("SystemRoot",r"C:\Windows")
        check=subprocess.run([sys.executable,"-I","-S","-B","-c",code,str(p)],cwd=self.root/"work",
                 env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=10,check=False)
        if check.returncode!=0 or json.loads(check.stdout).get("package_version")!=target["version"]:
            raise Recovery("independent self-check failed; active pointer unchanged")
        s=self.state()
        atomic_json(self.home/"active.json",{"active":target,"previous":s["active"],"last_operation":op})
        return {"source":"isolated-package-slot","slot":slot,"package_version":target["version"]}

    def reconcile(self,op,target):
        a=self.state()
        return a["last_operation"]==op and a["active"]==target and fingerprint(self.home/("slot-"+target["slot"]+".whl"))==target["sha256"]
