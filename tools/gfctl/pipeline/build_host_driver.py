"""Produce a deterministic, self-contained host-operations-v1 from one explicitly pinned gfctl wheel.
No installation, external download, key, admission, writer grant, or production command.
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import zipfile


def build(wheel,expected,output):
    wheel,output=Path(wheel),Path(output)
    if not re.fullmatch(r"[a-f0-9]{64}",expected) or not re.fullmatch(r"gfctl-[0-9.]+-py3-none-any\.whl",wheel.name):
        raise ValueError("use a pinned gfctl wheel")
    if wheel.is_symlink() or not wheel.is_file() or wheel.stat().st_size>16<<20: raise ValueError("invalid wheel")
    data=wheel.read_bytes()
    if hashlib.sha256(data).hexdigest()!=expected: raise ValueError("wheel digest mismatch")
    files={"__main__.py":b"from gfctl.adapters.host_operations import main\nraise SystemExit(main())\n"}
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        seen=set(); members=archive.infolist()
        if len(members)>1024 or sum(i.file_size for i in members)>32<<20: raise ValueError("oversized wheel")
        for i in members:
            name=i.filename
            if name in seen or "\\" in name or not re.fullmatch(r"[A-Za-z0-9_./-]+",name) or \
                PurePosixPath(name).is_absolute() or any(s in {"",".",".."} for s in name.split("/")) or \
                stat.S_IFMT(i.external_attr>>16) not in (0,stat.S_IFREG):
                raise ValueError("unsafe or duplicate wheel member")
            seen.add(name)
            if name.startswith("gfctl/") and name.endswith(".py"): files[name]=archive.read(i)
    for name in ("gfctl/__init__.py","gfctl/adapters/host_operations.py","gfctl/cli/host_flow.py","gfctl/adapters/host_restore_peer.py"):
        if name not in files: raise ValueError("incomplete host driver wheel")
    blob=io.BytesIO(b"#!/usr/bin/python3 -I\n"); blob.seek(0,2)
    with zipfile.ZipFile(blob,"a",compression=zipfile.ZIP_STORED) as target:
        for name,value in sorted(files.items()):
            i=zipfile.ZipInfo(name,(1980,1,1,0,0,0)); i.create_system=3; i.external_attr=0o100644<<16
            target.writestr(i,value)
    raw=blob.getvalue()
    path=output/"host-operations-v1"
    with path.open("xb") as f: f.write(raw); f.flush(); os.fsync(f.fileno())
    path.chmod(0o555)
    return {"artifact":path.name,"bytes":len(raw),"sha256":hashlib.sha256(raw).hexdigest(),
            "wheel_sha256":expected,"scope":"disposable dedicated controller only; no physical authority supplied"}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel",type=Path,required=True); parser.add_argument("--sha256",required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    print(json.dumps(build(args.wheel,args.sha256,args.output),sort_keys=True))


if __name__=="__main__": main()
