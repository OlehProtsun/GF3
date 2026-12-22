"""Offline reproducible production-intended placement zipapp from exact Git blobs."""
import argparse
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

from live_bundle import lock,unpack
from live_wire import HEX40,canonical,match,need,sha

BASE='tools/gfctl-live-placement/'
FIXED={n:BASE+n for n in ('live_policy.py','live_wire.py','live_slots.py','live_bundle.py')}
FIXED.update({'__main__.py':BASE+'main.py','assets/client.py':BASE+'client.py','assets/gfctl':BASE+'gfctl','assets/run-verified':BASE+'run-verified',
   'assets/requirements-tui.lock':'tools/gfctl/requirements-tui.lock','observer.py':'tools/gfctl-observer/observer.py',
   'compatibility.py':'tools/gfctl-observer/compatibility.py','gfctl/__init__.py':'tools/gfctl/gfctl/__init__.py',
   'gfctl/contracts/__init__.py':'tools/gfctl/gfctl/contracts/__init__.py'})
ENV={'PATH':os.defpath,'LC_ALL':'C','HOME':'/nonexistent','GIT_OPTIONAL_LOCKS':'0',
     'GIT_ALLOW_PROTOCOL':'','GIT_NO_LAZY_FETCH':'1','GIT_TERMINAL_PROMPT':'0','GIT_NO_REPLACE_OBJECTS':'1',
     'GIT_CONFIG_GLOBAL':os.devnull,'GIT_CONFIG_NOSYSTEM':'1'}


def objects(repository,rev):
    def git(*args):return subprocess.check_output(['git','-C',str(repository),*args],env=ENV,timeout=60)
    need(match(HEX40,rev) and git('rev-parse','--verify',rev+'^{commit}').decode().strip()==rev,'exact-source-commit-only')
    captured={}
    for row in git('ls-tree','-r','-z',rev,'--','tools/gfctl','tools/gfctl-observer',BASE).split(b'\0'):
        if not row:continue
        hdr,path=row.split(b'\t',1);mode,kind,oid=hdr.split();p=path.decode('ascii')
        if p in FIXED.values() or p in ('tools/gfctl/wheel_backend.py','tools/gfctl/pyproject.toml') or (p.startswith('tools/gfctl/gfctl/') and p.endswith(('.py','.json','.tcss'))):
            need(mode in {b'100644',b'100755'} and kind==b'blob','nonregular-source-object')
            captured[p]=oid
    need(len(captured)<=250 and set(FIXED.values())<=captured.keys(),'source-incomplete')
    result=subprocess.run(['git','-C',str(repository),'cat-file','--batch'],input=b'\n'.join(captured.values())+b'\n',
                          env=ENV,capture_output=True,check=True,timeout=60)
    need(len(result.stdout)<=25<<20,'source-byte-cap')
    t=io.BytesIO(result.stdout);out={}
    for p,want in captured.items():
        ident,kind,n=t.readline().rstrip(b'\n').split();size=int(n)
        need(ident==want and kind==b'blob' and 0<=size<=4<<20,'source-object-mismatch')
        data=t.read(size);need(len(data)==size and t.read(1)==b'\n','short-source-object');out[p]=data
    need(not t.read(),'extra-source-object')
    return out


def build(repo,rev,wheels):
    all_raw=objects(repo,rev)
    out={k:all_raw[p] for k,p in FIXED.items()}
    for name,pin in lock(out['assets/requirements-tui.lock']).items():
        p=wheels/name
        need(not p.is_symlink() and p.is_file() and 0<p.stat().st_size<=8<<20,'missing-pinned-live-wheel')
        body=p.read_bytes();need(sha(body)==pin,'wrong-pinned-live-wheel')
        out['wheels/'+name]=body
    with tempfile.TemporaryDirectory(prefix='gfctl-live-offline-wheels-') as td:
        tmp=Path(td);dest=tmp/'dist';dest.mkdir()
        for p,b in all_raw.items():
            if p.startswith('tools/gfctl/'):
                x=tmp/p.removeprefix('tools/gfctl/');x.parent.mkdir(parents=True,exist_ok=True);x.write_bytes(b)
        code="import runpy,sys; runpy.run_path(sys.argv[1])['build_wheel'](sys.argv[2])"
        subprocess.run([sys.executable,'-I','-S','-B','-c',code,str(tmp/'wheel_backend.py'),str(dest)],cwd=tmp,check=True,timeout=30)
        wheel,=dest.glob('gfctl-*-py3-none-any.whl');name=wheel.name
        out['wheels/'+name]=wheel.read_bytes()
    out['bundle.json']=canonical({'kind':'GF3-R4-LIVE-V1-PLACEMENT/1','source_sha':rev,'core_wheel':name,
      'hashes':{k:sha(b) for k,b in out.items()},'tool_only':True,'bootstrap':False,'management_activation':False})
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,'w',allowZip64=False) as z:
        for key,b in sorted(out.items()):
            i=zipfile.ZipInfo(key,(1980,1,1,0,0,0));i.create_system=3;i.external_attr=0o100644<<16
            z.writestr(i,b,compress_type=zipfile.ZIP_DEFLATED,compresslevel=6)
    raw=buf.getvalue();unpack(raw);return raw


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument('--repo',type=Path,required=True);p.add_argument('--revision',required=True)
    p.add_argument('--wheels',type=Path,required=True);p.add_argument('--out',type=Path,required=True)
    a=p.parse_args();raw=build(a.repo,a.revision,a.wheels)
    with a.out.open('xb') as f:f.write(raw)
    print(canonical({'source_sha':a.revision,'sha256':sha(raw),'bytes':len(raw),'unsigned':True,'live_install_approved':False}).decode(),end='')
