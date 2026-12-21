"""Build an unsigned operator package from one exact Git commit and nine pinned pure wheels."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[2]
ENV = {**os.environ,"GIT_OPTIONAL_LOCKS":"0","GIT_ALLOW_PROTOCOL":"","GIT_NO_LAZY_FETCH":"1",
       "GIT_TERMINAL_PROMPT":"0"}


def h(data): return hashlib.sha256(data).hexdigest()


def raw(repo, sha):
    if not re.fullmatch(r"[a-f0-9]{40}",sha): raise ValueError("use an exact commit")
    def git(*args):
        return subprocess.check_output(["git","-C",str(repo),*args],env=ENV,timeout=60)
    if git("rev-parse","--verify",sha+"^{commit}").decode().strip()!=sha: raise ValueError("unknown commit")
    table={}
    listing=git("ls-tree","-r","-z",sha,"--","tools/gfctl","tools/gfctl-install","tools/gfctl-observer","deploy/bootstrap")
    for row in listing.split(b"\0"):
        if not row: continue
        meta,n=row.split(b"\t",1);n=n.decode();mode,kind,oid=meta.split()
        if n.startswith("deploy/bootstrap/"):
            if not n.endswith((".py",".yml",".service",".timer",".socket",".conf",".json",".md",".example",
                               ".rules",".lock",".j2","/gfctl-installed")): raise ValueError("review new bootstrap member: "+n)
        elif not (n.startswith("tools/gfctl/gfctl/") and n.endswith((".py",".json",".tcss")) or
                  n in set(FIXED.values())|{"tools/gfctl/wheel_backend.py","tools/gfctl/pyproject.toml"}): continue
        if mode not in {b"100644",b"100755"} or kind!=b"blob": raise ValueError("nonregular source member")
        table[n]=oid
    proc=subprocess.run(["git","-C",str(repo),"cat-file","--batch"],env=ENV,
                        input=b"\n".join(table.values())+b"\n",stdout=subprocess.PIPE,check=True,timeout=60)
    stream=io.BytesIO(proc.stdout);out={}
    for n,oid in table.items():
        ident,kind,sz=stream.readline().rstrip(b"\n").split()
        if ident!=oid or kind!=b"blob" or not 0<=int(sz)<=8*1024**2: raise ValueError("source object mismatch")
        out[n]=stream.read(int(sz))
        if len(out[n])!=int(sz) or stream.read(1)!=b"\n": raise ValueError("short source object")
    if stream.read(): raise ValueError("unconsumed source objects")
    return out


FIXED={"__main__.py":"tools/gfctl-install/installer.py","compatibility.py":"tools/gfctl-observer/compatibility.py",
       "observer.py":"tools/gfctl-observer/observer.py","gfctl/__init__.py":"tools/gfctl/gfctl/__init__.py",
       "gfctl/contracts/__init__.py":"tools/gfctl/gfctl/contracts/__init__.py",
       "profile.py":"tools/gfctl-install/profile.py","slots.py":"tools/gfctl-install/slots.py",
       "payload.py":"tools/gfctl-install/payload.py","assets/client.py":"tools/gfctl-install/client.py",
       "assets/gfctl":"tools/gfctl-install/gfctl","assets/run-verified":"tools/gfctl-install/run-verified",
       "assets/README.uk.md":"tools/gfctl-install/README.uk.md","assets/requirements-tui.lock":"tools/gfctl/requirements-tui.lock"}


def locked(lock,wheels):
    out={}
    for line in lock.decode().splitlines():
        if not line.strip() or line.lstrip().startswith("#"): continue
        m=re.fullmatch(r"([A-Za-z0-9._-]+)==([0-9.]+) --hash=sha256:([a-f0-9]{64})",line)
        if not m: raise ValueError("invalid pinned wheel record")
        name,version,d=m.groups()
        filename=re.sub(r"[-_.]+","_",name).lower()+"-"+version+"-py3-none-any.whl"
        p=wheels/filename
        if p.is_symlink() or not p.is_file() or p.stat().st_size>8*1024**2: raise ValueError("missing pinned wheel "+filename)
        data=p.read_bytes()
        if h(data)!=d or filename in out: raise ValueError("wheel identity mismatch: "+filename)
        out[filename]=data
    if len(out)!=9: raise ValueError("expected nine reviewed TUI wheels")
    return out


def zipbytes(files):
    stream=io.BytesIO()
    with zipfile.ZipFile(stream,"w") as z:
        for name,data in sorted(files.items()):
            i=zipfile.ZipInfo(name,(1980,1,1,0,0,0));i.create_system=3;i.external_attr=0o100644<<16
            z.writestr(i,data,compress_type=zipfile.ZIP_DEFLATED,compresslevel=6)
    return stream.getvalue()


def build(repo,sha,wheels):
    objects=raw(repo,sha);files={dst:objects[name] for dst,name in FIXED.items()}
    select=locked(files["assets/requirements-tui.lock"],wheels)
    with tempfile.TemporaryDirectory(prefix="gfctl-wheel-build-") as temp:
        t=Path(temp); out=t/"out"; out.mkdir()
        for original,b in objects.items():
            if original.startswith("tools/gfctl/"):
                dest=t/original.removeprefix("tools/gfctl/");dest.parent.mkdir(parents=True,exist_ok=True)
                dest.write_bytes(b)
        code="import runpy,sys; runpy.run_path(sys.argv[1])['build_wheel'](sys.argv[2])"
        subprocess.run([sys.executable,"-I","-S","-B","-c",code,str(t/"wheel_backend.py"),str(out)],
                       cwd=t,check=True,timeout=30)
        [whl]=out.glob("gfctl-*-py3-none-any.whl");select[whl.name]=whl.read_bytes()
    for n,b in select.items(): files["wheels/"+n]=b
    for p,b in objects.items():
        if p.startswith("deploy/bootstrap/"): files[p]=b
    manifest={"format":1,"kind":"GF3-R4-OPERATOR-LAB","source":sha,"core_wheel":whl.name,
              "hashes":{n:h(b) for n,b in sorted(files.items())},"bootstrap":"payload only; not invoked by placement",
              "production":False}
    files["bundle.json"]=json.dumps(manifest,sort_keys=True,separators=(",",":")).encode()
    return zipbytes(files)


def main():
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument("--repo",type=Path,default=ROOT);p.add_argument("--revision",required=True)
    p.add_argument("--wheels",type=Path,required=True);p.add_argument("--out",type=Path,required=True)
    a=p.parse_args();body=build(a.repo,a.revision,a.wheels)
    with a.out.open("xb") as file:file.write(body)
    print(json.dumps({"name":a.out.name,"source":a.revision,"bytes":len(body),"sha256":h(body),
                      "unsigned":True,"production":False},sort_keys=True))


if __name__=="__main__": main()
