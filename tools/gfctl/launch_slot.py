"""Frozen lab slot launcher, installed separately from wheels. NO discovery or network.

The installed wheel entry point is the bootstrap CLI. To exercise activated slots use
this independent launcher. Rescue remains an independent, single-file reader.
"""
import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path


def checked(p,is_dir=False):
    st=p.lstat()
    if (stat.S_ISLNK(st.st_mode) or getattr(st,"st_file_attributes",0)&0x400 or
        (not stat.S_ISDIR(st.st_mode) if is_dir else not stat.S_ISREG(st.st_mode) or st.st_nlink!=1)
        or os.name=="posix" and (st.st_uid!=os.geteuid() or st.st_mode&0o077)):
        raise ValueError("foreign, shared, or linked slot")
    return p


def selected(root):
    if not root.is_absolute() or root!=root.resolve() or not root.name.startswith("gfctl-lab-"):
        raise ValueError("an explicit local fixture is required")
    checked(root,True)
    lab=json.loads(checked(root/".gfctl-lab.json").read_bytes())
    if (lab.get("environment")!="lab" or lab.get("host_id") not in {"lab-a","lab-b"}
        or lab.get("network")!="none" or lab.get("legacy_executor")!="disabled"):
        raise ValueError("no disposable lab identity")
    home=checked(root/"packages",True)
    entry=json.loads(checked(home/"active.json").read_bytes())["active"]
    if (entry.get("slot") not in {"a","b"} or entry.get("host_id")!=lab["host_id"] or entry.get("instance")!=lab["instance"]
        or not re.fullmatch(r"[a-f0-9]{64}",str(entry.get("sha256")))):
        raise ValueError("active pointer does not identify this lab")
    wheel=checked(home/("slot-"+entry["slot"]+".whl"))
    if wheel.stat().st_size>16*1024*1024 or hashlib.sha256(wheel.read_bytes()).hexdigest()!=entry["sha256"]:
        raise ValueError("slot fingerprint mismatch")
    trust=json.loads(checked(home/"trusted-tools.json").read_bytes())
    ok=trust["digests"][entry["sha256"]]
    if trust["origin"]!="gfctl-reviewed-tools" or ok["origin"]!=trust["origin"] or ok["version"]!=entry["version"] or ok["review_id"]!=entry["review_id"]:
        raise ValueError("slot no longer independently approved")
    return wheel


def main():
    parser=argparse.ArgumentParser(description="Launch exactly the independently approved active lab slot")
    parser.add_argument("--lab",required=True)
    parser.add_argument("arguments",nargs=argparse.REMAINDER)
    a=parser.parse_args()
    root=Path(a.lab)
    try:
        p=selected(root)
    except (OSError,ValueError,TypeError,KeyError) as exc:
        print("Slot unavailable: "+str(exc)+". Use the separate frozen gfctl rescue reader.",file=sys.stderr)
        return 6
    args=a.arguments[1:] if a.arguments[:1]==["--"] else a.arguments
    if any(s.split("=",1)[0] in ("--lab","--service") for s in args):
        parser.error("select this launcher lab only")
    code="import sys;sys.path.insert(0,sys.argv.pop(1));from gfctl.cli import main;raise SystemExit(main(sys.argv[1:]))"
    return subprocess.call([sys.executable,"-I","-B","-c",code,str(p),"--lab",str(root),*args])


if __name__=="__main__":
    sys.exit(main())
