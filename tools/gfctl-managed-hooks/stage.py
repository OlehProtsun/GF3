"""Stage exact managed GF3 hook material. No commissioning, activation or service authority."""
from contextlib import contextmanager, ExitStack
import argparse
import fcntl
import hashlib
import json
from pathlib import Path
import os
import re
import stat
import subprocess
import time

from manifest import BASE, FORMAT, PAYLOAD, PRESERVED, PROFILE, PUBLISHER_NAMESPACE, canonical

MAX_SOURCE = 2 << 20
HEX32, HEX40, HEX64 = (f'[a-f0-9]{{{n}}}' for n in (32,40,64))
UUID = r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}'
SCOPE = 'gf3-signed-hook-staging-only'
STAGED = 'HOOK_MATERIAL_STAGED_V1_ONLY'
ROLES = {'publisher':PUBLISHER_NAMESPACE,'site':'gf3-same-host-managed-hooks-site-v1',
         'approval':'gf3-same-host-managed-hooks-stage-approval-v1'}
SIGNATURE_ROLES={**ROLES,'publication':'gf3-same-host-managed-hooks-committed-publication-v1',
                 'postboot':'gf3-same-host-managed-hooks-independent-postboot-v1'}
LIB = Path('/usr/local/libexec/gf3')
WORK = Path('/var/lib/gfctl-v2-managed-hooks')
INBOX = WORK/'inbox'
STAGING = WORK/'staged'
TRUST = Path('/etc/gfctl-v2-managed-hooks/trust')
STATE = Path('/var/lib/gf3-deploy')
LOCKS = (STATE/'gfctl-prepare.lock',Path('/run/lock/gf3-prod-deploy.lock'))
LEGACY = {r:LIB/n for r,(n,_) in {**PAYLOAD,**PRESERVED}.items() if not r.startswith('guard_')}
LEGACY.update(menu=Path('/opt/gf/ops/gfctl'),guard_service=Path('/etc/systemd/system/gf3-guard.service'),
              guard_timer=Path('/etc/systemd/system/gf3-guard.timer'))
MENU = {'582200f62900359d7e7593ba430c3d35ce10129e47842826bd585bab9b7b995a',
        'b54f28e0e4e4a36c2296e96e069d0f4cb0a179eb18847fda91eb8d88e6759313'}
STOCK_GATE = (LEGACY['control'],Path('/etc/gfctl/same-host-release-review.json'),STATE/'gfctl-same-host-control.json',
              STATE/'maintenance-active.json')
LAB_MARKERS = tuple(Path(p) for p in ('/etc/gfctl-disposable.json','/etc/gfctl-v2/disposable-lab.json',
                    '/etc/gfctl-r4/disposable-v1.json'))
ENV = {'HOME':'/nonexistent','LC_ALL':'C','PATH':'/usr/bin:/bin'}


class Refused(ValueError):
    pass


def need(ok,reason):
    if not ok: raise Refused(reason)


def pattern(regex,value): return type(value) is str and re.fullmatch(regex,value) is not None

def sha(raw): return hashlib.sha256(raw).hexdigest()


def decode(raw):
    data=json.loads(raw)
    need(type(data) is dict and canonical(data)==raw,'foreign-noncanonical-stage-record')
    return data


def stamp(s): return (s.st_dev,s.st_ino,s.st_uid,s.st_gid,s.st_mode,s.st_nlink,s.st_size,s.st_ctime_ns,s.st_mtime_ns)


def safe_dir(path,*,sticky=False):
    for node in (*path.parents,path):
        s=node.lstat();managed_sticky=sticky and node==Path('/run/lock') and bool(s.st_mode&stat.S_ISVTX)
        need(stat.S_ISDIR(s.st_mode) and s.st_uid==0 and s.st_gid==0 and (not s.st_mode&0o022 or managed_sticky),
             'untrusted-managed-directory')


@contextmanager
def opened(path,*,sticky=False):
    safe_dir(path.parent,sticky=sticky)
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    try:
        s=os.fstat(fd)
        need(s.st_uid==s.st_gid==0 and stat.S_ISREG(s.st_mode) and s.st_nlink==1 and not s.st_mode&0o022
             and stamp(s)==stamp(path.lstat()) and not {'system.posix_acl_access','system.posix_acl_default'}.intersection(os.listxattr(fd)),
             'untrusted-managed-file')
        yield fd,s
    finally:os.close(fd)


def read(path,cap,*,kernel=False):
    with opened(path) as (fd,s):
        with os.fdopen(os.dup(fd),'rb') as f:raw=f.read(cap+1)
        need(0<len(raw)<=cap and (kernel or s.st_size==len(raw)) and stamp(os.fstat(fd))==stamp(s)==stamp(path.lstat()),
             'managed-file-size-or-identity-changed')
    return raw


def site_facts():
    need(os.geteuid()==0 and os.uname().sysname=='Linux' and os.uname().machine=='x86_64','linux-amd64-root-required')
    need(not any(os.path.lexists(p) for p in LAB_MARKERS),'disposable-identity-refused')
    values={}
    for line in read(Path('/usr/lib/os-release'),8192).decode('ascii').splitlines():
        k,sep,v=line.partition('=')
        if sep and k in {'ID','VERSION_ID'}:
            need(k not in values,'duplicate-os-identity')
            values[k]=v[1:-1] if v.startswith('"') and v.endswith('"') else v
    need(values=={'ID':'ubuntu','VERSION_ID':'26.04'},'ubuntu-26-04-required')
    machine=read(Path('/etc/machine-id'),64).removesuffix(b'\n').decode('ascii')
    firm=read(Path('/sys/devices/virtual/dmi/id/product_uuid'),64,kernel=True).removesuffix(b'\n').decode('ascii').lower()
    boot=read(Path('/proc/sys/kernel/random/boot_id'),64,kernel=True).removesuffix(b'\n').decode('ascii')
    need(pattern(HEX32,machine) and machine!='0'*32 and pattern(UUID,firm) and firm not in {'00000000-0000-0000-0000-000000000000','ffffffff-ffff-ffff-ffff-ffffffffffff'}
         and pattern(UUID,boot) and boot!='00000000-0000-0000-0000-000000000000','unavailable-local-host-binding')
    return {'machine_sha256':sha(('gf3-same-host-release-v1:'+machine).encode('ascii')),
            'firmware_sha256':sha(('gf3-managed-hook-commissioning-firmware-v1:'+firm).encode('ascii')),
            'boot_sha256':sha(('gf3-managed-hook-commissioning-boot-v1:'+boot).encode('ascii'))}


def pin(raw,role):
    who='gf3-hook-'+role
    p=f'{who} namespaces="{SIGNATURE_ROLES[role]}" ssh-ed25519 '.encode('ascii')
    need(raw.startswith(p) and re.fullmatch(rb'[A-Za-z0-9+/]{68}\n',raw[len(p):]),'unexpected-managed-signer')
    return who,raw[len(p):-1]


def verify(payload,sig,authority,role):
    who,_=pin(authority,role)
    need(sig.startswith(b'-----BEGIN SSH SIGNATURE-----\n'),'invalid-managed-sshsig')
    flags=fcntl.F_SEAL_WRITE|fcntl.F_SEAL_SHRINK|fcntl.F_SEAL_GROW|fcntl.F_SEAL_SEAL
    fds=[]
    try:
        for raw in (authority,sig):
            fd=os.memfd_create('gf3-managed-signed-stage',os.MFD_ALLOW_SEALING|os.MFD_CLOEXEC);fds.append(fd)
            need(os.write(fd,raw)==len(raw),'managed-memfd-short-write');os.lseek(fd,0,os.SEEK_SET)
            fcntl.fcntl(fd,fcntl.F_ADD_SEALS,flags)
            need(fcntl.fcntl(fd,fcntl.F_GET_SEALS)&flags==flags,'unsealed-managed-authority')
        res=subprocess.run(['/usr/bin/ssh-keygen','-Y','verify','-I',who,'-n',SIGNATURE_ROLES[role],'-f',f'/proc/self/fd/{fds[0]}','-s',f'/proc/self/fd/{fds[1]}'],
              input=payload,env=ENV,cwd='/',pass_fds=tuple(fds),timeout=10,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        need(res.returncode==0,'managed-signature-refused')
    finally:
        for fd in fds:os.close(fd)


def binding_row(row,filename):
    need(type(row) is dict and set(row)=={'repository_path','git_blob','sha256','bytes'} and row['repository_path']==BASE+filename
         and pattern(HEX40,row['git_blob']) and pattern(HEX64,row['sha256']) and type(row['bytes']) is int
         and 0<row['bytes']<=MAX_SOURCE,'foreign-managed-payload-member')


def material(raw):
    b=decode(raw)
    before={r:value for r,(_,value) in PAYLOAD.items()}
    fixed={'kind':FORMAT,'unsigned':True,'installs':False,'activates':False,'service_enable':False,
        'intended_signature_namespace':PUBLISHER_NAMESPACE,'existing_v1_profile':PROFILE,
        'managed_replacements_expected_before':before,'scope':'publisher-material-only-no-site-or-writer-grant'}
    need(set(b)==set(fixed)|{'source_commit','source_tree','payload','must_preserve'} and all(b[k]==v for k,v in fixed.items())
         and all(type(b[k]) is bool for k in ('unsigned','installs','activates','service_enable'))
         and pattern(HEX40,b['source_commit']) and pattern(HEX40,b['source_tree'])
         and type(b['payload']) is type(b['must_preserve']) is dict and b['payload'].keys()==PAYLOAD.keys()
         and b['must_preserve'].keys()==PRESERVED.keys(),'foreign-managed-publisher-record')
    for key,(n,p) in PAYLOAD.items():
        binding_row(b['payload'][key],n);need(b['payload'][key]['sha256']!=p,'unmodified-managed-hook-target')
    for key,(n,p) in PRESERVED.items():
        binding_row(b['must_preserve'][key],n);need(b['must_preserve'][key]['sha256']==p,'legacy-component-not-preserved')
    return b


def stock():
    need(not any(os.path.lexists(p) for p in STOCK_GATE),'stock-maintenance-or-installed-gate-present')
    baseline={k:sha(read(p,MAX_SOURCE)) for k,p in LEGACY.items() if k!='control'}
    need(baseline['menu'] in MENU and all(baseline[k]==p for k,(_,p) in PAYLOAD.items() if p)
         and all(baseline[k]==p for k,(_,p) in PRESERVED.items()),'unrecognized-existing-v1-tooling')
    return baseline


def collect(now, *, publisher_material=None):
    # The unified kit supplies publisher bytes only. All trust roots, site review,
    # approval and their signatures still come from their original fixed host paths.
    if publisher_material is not None:
        need(type(publisher_material) is dict and publisher_material.keys()==
             {name for name,_ in PAYLOAD.values()}|{'manifest.json','manifest.json.sig'},
             'foreign-publisher-material-input')
    def item(name,cap):
        if publisher_material is not None and name in publisher_material:
            data=publisher_material[name]
            need(type(data) is bytes and 0<len(data)<=cap,'unbounded-publisher-material-input')
            return data
        return read(INBOX/name,cap)
    host=site_facts();baseline=stock();files={};keys={r:read(TRUST/r,512) for r in ROLES}
    need(len({pin(keys[r],r)[1] for r in keys})==len(keys),'managed-trust-roots-not-separated')
    for name,r in (('manifest.json','publisher'),('review.json','site'),('approval.json','approval')):
        raw,sig=item(name,8192),item(name+'.sig',2048)
        verify(raw,sig,keys[r],r);files[name]=raw;files[name+'.sig']=sig
    b=material(files['manifest.json']);review=decode(files['review.json']);op=decode(files['approval.json'])
    pay={}
    for role,(name,_) in PAYLOAD.items():
        body=item(name,MAX_SOURCE);p=b['payload'][role]
        gi=hashlib.sha1(f'blob {len(body)}\0'.encode('ascii')+body).hexdigest()
        need(len(body)==p['bytes'] and sha(body)==p['sha256'] and gi==p['git_blob'],'managed-hook-bytes-differ-from-manifest')
        files[name]=body;pay[role]=p['sha256']
    expected={'schema':1,'engine':'gf3-stock-same-host-release-v1','machine_sha256':host['machine_sha256'],
        'source':b['source_commit'],'sha256':{'menu':baseline['menu'],'maintenance':baseline['maintenance'],**pay}}
    need(review==expected and type(review['schema']) is int,'site-review-does-not-reflect-this-v1')
    fixed={'kind':'gf3-same-host-hook-stage-approval/1','scope':SCOPE,**host,'source':b['source_commit'],
       'package_sha256':sha(files['manifest.json']),'review_sha256':sha(files['review.json']),
       'legacy_sha256':sha(canonical(baseline)),'writer_authorized':False,'install_authorized':False,'service_start':False}
    need(set(op)==set(fixed)|{'request','issued','expires'} and all(op[k]==v for k,v in fixed.items())
         and all(op[k] is False for k in ('writer_authorized','install_authorized','service_start'))
         and pattern(HEX32,op['request']) and op['request']!='0'*32 and type(op['issued']) is type(op['expires']) is int
         and 0<op['issued']<=now<op['expires']<=op['issued']+120,'missing-exact-short-lived-stage-approval')
    need(site_facts()==host and stock()==baseline,'machine-boot-or-v1-changed-during-staging')
    return files,op


@contextmanager
def both_stock_locks():
    with ExitStack() as stack:
        held=[]
        for p in LOCKS:
            fd,s=stack.enter_context(opened(p,sticky=True))
            try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:raise Refused('existing-v1-lock-busy') from None
            held.append((p,fd,s))
        def stable():
            for p,fd,s in held:
                need(stamp(os.fstat(fd))==stamp(s)==stamp(p.lstat()),'existing-v1-lock-readback-changed')
        stable()
        yield stable


def syncdir(path,*,sticky=False):
    safe_dir(path,sticky=sticky)
    fd=os.open(path,os.O_DIRECTORY|os.O_NOFOLLOW|os.O_RDONLY|os.O_CLOEXEC)
    try:os.fsync(fd)
    finally:os.close(fd)


def put(path,body):
    with os.fdopen(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o400),'wb') as f:
        f.write(body);f.flush();os.fchmod(f.fileno(),0o400);os.fsync(f.fileno())


def checked_tree(final,files):
    safe_dir(final)
    seen=set()
    for i,p in enumerate(final.iterdir()):
        need(i<len(files) and p.name in files,'interrupted-or-foreign-stage-contents');seen.add(p.name)
    need(stat.S_IMODE(final.lstat().st_mode)==0o700 and seen==files.keys(),'interrupted-or-foreign-stage-contents')
    for name,body in files.items():
        p=final/name
        need(stat.S_IMODE(p.lstat().st_mode)==0o400 and read(p,len(body))==body,'staged-hook-readback-differs')


def stage(confirm,*,clock=time.time,checkpoint=lambda _phase:None,request=None,publisher_material=None):
    need(os.geteuid()==0 and pattern(HEX64,confirm),'explicit-root-exact-stage-confirmation-required')
    def current(): return collect(int(clock()),publisher_material=publisher_material)
    files,op=current();need(request is None or op['request']==request,'stage-request-mismatch');approval=sha(files['approval.json'])
    need(approval==confirm,'explicit-stage-confirmation-differs')
    with both_stock_locks() as stable_locks:
        need(current()==(files,op),'staged-inputs-drift-under-legacy-locks')
        return _publish_stage_locked(files,op,approval,current,stable_locks,checkpoint,staging=STAGING,scope=SCOPE,terminal=STAGED)


def _publish_stage_locked(files,op,approval,current,stable_locks,checkpoint,*,staging,scope,terminal):
    """Filesystem commit only. All public callers have already authenticated inputs and hold both stock locks.
    No CLI selects a path, receipt scope, clock or test credentials; the private LAB uses its own shelf and grant.
    """
    receipt={'kind':'gf3-same-host-hook-stage/1','result':terminal,'scope':scope,'request':op['request'],
       'approval_sha256':approval,'machine_sha256':op['machine_sha256'],'boot_sha256':op['boot_sha256'],
       'source':op['source'],'files':{k:sha(v) for k,v in sorted(files.items())},
       'writer_authorized':False,'install_authorized':False,'service_start':False}
    want={**files,'receipt.json':canonical(receipt)}
    safe_dir(staging)
    final=staging/('request-'+op['request'])
    if os.path.lexists(final):
        checked_tree(final,want);return {**receipt,'readback_only':True}
    pending=staging/('pending-'+op['request'])
    if os.path.lexists(pending):
        checked_tree(pending,want)  # Partial/foreign stage is never replayed, overwritten or deleted.
    else:
        pending.mkdir(mode=0o700);pending.chmod(0o700);syncdir(staging)
        for name,value in sorted(want.items()):put(pending/name,value)
    syncdir(pending)
    checkpoint('before-inert-publish')
    need(current()==(files,op) and not os.path.lexists(final),'staged-inputs-drift-before-publication')
    stable_locks()
    os.rename(pending,final);syncdir(staging)
    checkpoint('after-inert-publish')
    stable_locks();checked_tree(final,want);return {**receipt,'readback_only':False}


def status(request):
    need(os.geteuid()==0 and pattern(HEX32,request) and request!='0'*32,'exact-root-stage-request-required')
    safe_dir(STAGING)
    final=STAGING/('request-'+request)
    if not os.path.lexists(final):
        return {'result':'INERT_STAGE_NOT_PUBLISHED','request':request,'install_authorized':False,'writer_authorized':False}
    safe_dir(final)
    raw=read(final/'receipt.json',4096);d=decode(raw)
    names={'manifest.json','manifest.json.sig','approval.json','approval.json.sig','review.json','review.json.sig'}|{name for name,_ in PAYLOAD.values()}
    fixed={'kind':'gf3-same-host-hook-stage/1','result':STAGED,'scope':SCOPE,'request':request,
           'writer_authorized':False,'install_authorized':False,'service_start':False}
    need(set(d)==set(fixed)|{'approval_sha256','machine_sha256','boot_sha256','source','files'}
         and all(d[k]==v for k,v in fixed.items()) and all(d[k] is False for k in ('writer_authorized','install_authorized','service_start'))
         and all(pattern(HEX64,d[k]) for k in ('approval_sha256','machine_sha256','boot_sha256'))
         and pattern(HEX40,d['source']) and type(d['files']) is dict and d['files'].keys()==names,
         'untrusted-staged-hook-receipt')
    files={name:read(final/name,MAX_SOURCE if name.endswith('.py') else 8192) for name in names}
    need(d['files']=={name:sha(content) for name,content in files.items()} and sha(files['approval.json'])==d['approval_sha256'],
         'staged-hook-readback-differs')
    checked_tree(final,{**files,'receipt.json':raw})
    keys={r:read(TRUST/r,512) for r in ROLES}
    need(len({pin(keys[r],r)[1] for r in keys})==len(keys),'managed-trust-roots-not-separated')
    for name,r in (('manifest.json','publisher'),('review.json','site'),('approval.json','approval')):
        verify(files[name],files[name+'.sig'],keys[r],r)
    op=decode(files['approval.json'])
    need(op['request']==request and all(op[k]==d[k] for k in ('machine_sha256','boot_sha256','source'))
         and op['scope']==SCOPE and op['install_authorized'] is False and op['writer_authorized'] is False,
         'staged-hook-approval-readback-differs')
    return {**d,'readback_only':True}


def main():
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False);s=p.add_subparsers(dest='verb',required=True)
    a=s.add_parser('stage-only',allow_abbrev=False);a.add_argument('--confirm',required=True)
    st=s.add_parser('status',allow_abbrev=False);st.add_argument('--request',required=True)
    args=p.parse_args()
    try:
        r=stage(args.confirm) if args.verb=='stage-only' else status(args.request)
        print(canonical(r).decode('ascii'),end='');return 0
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError,subprocess.SubprocessError) as fault:
        reason=str(fault) if isinstance(fault,Refused) and pattern(r'[a-z0-9-]{1,90}',str(fault)) else 'stage-unavailable-or-invalid'
        print(canonical({'result':'MANAGED_HOOK_STAGE_REFUSED','reason':reason,'writer_authorized':False}).decode('ascii'),end='');return 3


if __name__=='__main__':raise SystemExit(main())
