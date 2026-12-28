"""Deterministic pure-wheel offline payload; no bootstrap or managed executable."""
import io
from pathlib import PurePosixPath
import re
import stat
import zipfile

from live_wire import HEX40,MAX_BUNDLE,canonical,doc,match,need,sha

TOOL_MODULES={'__main__.py','live_policy.py','live_wire.py','live_slots.py','live_bundle.py',
              'observer.py','compatibility.py','gfctl/__init__.py','gfctl/contracts/__init__.py'}
ASSETS={'assets/client.py','assets/gfctl','assets/requirements-tui.lock','assets/run-verified'}


def leaf(name):
    p=PurePosixPath(name)
    need(0<len(name)<=245 and '/'.join(p.parts)==name and not name.startswith('/') and
         all(x not in {'.','..'} and re.fullmatch(r'[A-Za-z0-9._+@-]+',x) for x in p.parts),'unsafe-live-package-path')
    return name


def files(raw, byte_limit, count, *, exact_mode=None):
    out={};fold=set();dirs=set()
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        entries=z.infolist()
        need(len(entries)<=count and sum(i.file_size for i in entries)<=byte_limit and not z.comment,'bounded-live-package')
        for i in entries:
            if exact_mode is not None:
                need(i.create_system == 3 and i.external_attr == exact_mode << 16 and not i.is_dir(),
                     "unexpected-tool-archive-mode")
            if i.is_dir():
                d=leaf(i.filename.removesuffix('/')).casefold()
                need(d not in fold and d not in dirs and i.file_size==0 and not i.flag_bits&1,'unexpected-archive-directory')
                dirs.add(d);continue
            n=leaf(i.filename);k=n.casefold()
            need(k not in fold and k not in dirs and not i.flag_bits&1 and
              stat.S_IFMT(i.external_attr>>16) in (0,stat.S_IFREG) and i.file_size<=12<<20,'duplicate-or-nonfile-live-package')
            value=z.read(i);need(len(value)==i.file_size,'short-package-member')
            out[n]=value;fold.add(k)
        need(not any('/'.join(n.casefold().split('/')[:i]) in fold for n in out for i in range(1,len(n.split('/')))),
             'file-directory-live-collision')
    return out


def lock(raw):
    pins={}
    for line in raw.decode('ascii').splitlines():
        if not line.strip() or line.lstrip().startswith('#'):continue
        m=re.fullmatch(r'([A-Za-z0-9._-]+)==([0-9.]+) --hash=sha256:([a-f0-9]{64})',line)
        need(m is not None,'foreign-pure-wheel-pin')
        filename=re.sub(r'[-_.]+','_',m[1]).lower()+'-'+m[2]+'-py3-none-any.whl'
        need(filename not in pins and not filename.startswith('gfctl-'),'duplicate-live-wheel-pin')
        pins[filename]=m[3]
    need(len(pins)==9,'exact-nine-live-wheel-pins')
    return pins


def unpack(raw):
    need(0<len(raw)<=MAX_BUNDLE,'live-package-size')
    outer=files(raw,MAX_BUNDLE,64)
    meta=doc(outer.pop('bundle.json'))
    need(set(meta)=={'kind','source_sha','core_wheel','hashes','tool_only','bootstrap','management_activation'} and
      meta['kind']=='GF3-R4-LIVE-V1-PLACEMENT/1' and meta['tool_only'] is True and meta['bootstrap'] is False
      and meta['management_activation'] is False and match(HEX40,meta['source_sha'])
      and meta['hashes']=={k:sha(x) for k,x in outer.items()},'foreign-live-package-manifest')
    core=meta['core_wheel']
    need(match(r'gfctl-[0-9.]+-py3-none-any\.whl',core),'foreign-core-wheel')
    expected=lock(outer['assets/requirements-tui.lock'])
    wheel_paths={'wheels/'+k for k in (*expected,core)}
    need(set(outer)==TOOL_MODULES|ASSETS|wheel_paths,'extra-bootstrap-or-unknown-member')
    need(all(sha(outer['wheels/'+n])==pin for n,pin in expected.items()),'unreviewed-live-wheel-bytes')
    runtime={};seen=set()
    for wp in sorted(wheel_paths):
        for p,data in files(outer[wp],24<<20,800).items():
            f='lib/'+p;k=f.casefold()
            need(k not in seen and not p.casefold().endswith(('.pth','.pyd','.so','.dll','.exe','.pyc')) and
                not re.search(r'\.data/|(^|/)(__pycache__|sitecustomize\.py|usercustomize\.py)(/|$)',p,re.I),
                'startup-native-or-duplicate-wheel-content')
            runtime[f]=data;seen.add(k)
    need(len(runtime)<=2200 and sum(map(len,runtime.values()))<=52<<20 and
      {'lib/gfctl/adapters/production_observer.py','lib/gfctl/tui/installed.py','lib/textual/__init__.py'}<=runtime.keys(),
      'incomplete-or-unbounded-live-tool-runtime')
    runtime.update({n:outer[n] for n in wheel_paths})
    runtime['client.py']=outer['assets/client.py']
    runtime['gfctl']=outer['assets/gfctl']
    lib_hashes={n:sha(b) for n,b in runtime.items() if n.startswith('lib/')}
    runtime['package.json']=canonical({'library_hashes':lib_hashes,'kind':'gfctl-live-passive-slot/1','source_sha':meta['source_sha'],
       'bundle_sha256':sha(raw),'core_wheel_sha256':sha(outer['wheels/'+core]),'management_activation':False})
    return meta,runtime
