"""Passive installed client. No action dispatcher or service socket."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys

HOME=Path('/opt/gfctl-v2-live-tool')


def need(ok):
    if not ok:raise ValueError('untrusted-passive-tool-selection')


def protected(p,directory=False):
    for n in (p,*p.parents):
        s=n.lstat()
        need(s.st_uid==0 and not s.st_mode&0o022 and (stat.S_ISDIR(s.st_mode) if n!=p or directory else
            stat.S_ISREG(s.st_mode) and s.st_nlink==1))


def read(p,limit):
    protected(p)
    fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    with os.fdopen(fd,'rb') as f:
        s=os.fstat(fd);need(s.st_uid==0 and stat.S_ISREG(s.st_mode) and s.st_nlink==1 and not s.st_mode&0o022 and s.st_size<=limit
           and os.path.samestat(s,p.lstat()))
        raw=f.read(limit+1);t=os.fstat(fd)
        need(len(raw)==s.st_size==t.st_size and s.st_mtime_ns==t.st_mtime_ns and s.st_ctime_ns==t.st_ctime_ns)
    return raw


def sha(raw):return hashlib.sha256(raw).hexdigest()


def selected():
    p=HOME/'current';protected(HOME,True);s=p.lstat()
    need(stat.S_ISLNK(s.st_mode) and s.st_uid==0)
    g=os.readlink(p);need(re.fullmatch(r'gen-[a-f0-9]{64}',g) and Path(__file__).resolve()==HOME/g/'client.py')
    state=json.loads(read(HOME/g/'state.json',4096));slot_id=state.get('slot')
    need(state.get('kind') in ('gfctl-live-passive-generation/1','gfctl-live-managed-presentation-generation/1') and state.get('plan_sha256')==g[4:]
         and state.get('management_activation',False) is False and state.get('activation_authorized') is False
         and state.get('writer_authorized') is False and type(slot_id) is str and re.fullmatch(r'[a-f0-9]{64}',slot_id))
    slot=HOME/('slot-'+slot_id)
    raw=read(slot/'package.json',384<<10)
    need(sha(raw)==state.get('slot_metadata_sha256'))
    meta=json.loads(raw)
    need(meta.get('kind')=='gfctl-live-passive-slot/1' and meta.get('bundle_sha256')==slot_id
      and meta.get('source_sha')==state.get('source_sha') and meta.get('management_activation') is False)
    return p,g,slot,state,meta


def verify_lib(slot,meta):
    lib=slot/'lib';protected(lib,True)
    expected=meta.get('library_hashes')
    need(type(expected) is dict and 0<len(expected)<=2200)
    dirs={p.as_posix() for f in expected for p in Path(f).parents if p!=Path('.')}
    found=set()
    for here,children,names in os.walk(lib,followlinks=False):
        for n in children:
            p=Path(here)/n;need(p.relative_to(slot).as_posix() in dirs);protected(p,True)
        for n in names:
            p=Path(here)/n;rel=p.relative_to(slot).as_posix()
            need(rel in expected and sha(read(p,12<<20))==expected[rel]);found.add(rel)
    need(found==expected.keys())
    return lib


def main():
    need(sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode)
    ptr,g,slot,state,meta=selected()
    args=sys.argv[1:]
    if args in ([],['identity'],['identity','--json']):
        print(json.dumps({'scope':'tool-only','source_sha':state['source_sha'],'bundle_sha256':state['slot'],
              'generation':g,'v1_replaced':False,'writer_authorized':False,'activation_authorized':False},sort_keys=True))
        return 0
    dashboard=args==['production','dashboard']
    if args!=['production','status','--json'] and not dashboard:
        print('{"result":"REFUSED","scope":"tool-only","activation_authorized":false}')
        return 2
    if dashboard and not (sys.stdin.isatty() and sys.stdout.isatty()):
        print('{"result":"INTERACTIVE_TERMINAL_REQUIRED","scope":"tool-only","activation_authorized":false}')
        return 2
    need(0<os.geteuid()==os.getuid())
    sys.path.insert(0,str(verify_lib(slot,meta)))
    need(os.readlink(ptr)==g)
    # Neither route goes through the generic CLI or imports the worker.
    from gfctl.core.lab import Blocked
    try:
        if dashboard:
            from gfctl.tui.single_host import run
            return run()
        from gfctl.adapters.production_observer import observe
        result=observe()
    except Blocked:
        print('{"result":"OBSERVATION_NOT_ADMITTED","scope":"tool-only","activation_authorized":false}')
        return 3
    print(json.dumps(result,sort_keys=True,allow_nan=False))
    return 7


if __name__=='__main__':
    try:raise SystemExit(main())
    except (OSError,ValueError,KeyError,AttributeError,ImportError):
        print('{"result":"PASSIVE_TOOL_BLOCKED","scope":"tool-only","activation_authorized":false}')
        raise SystemExit(3)
