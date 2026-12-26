#!/usr/bin/env python3
"""Fixed-path, explicit owner-approved incoming publisher image bytes. No install/import/deploy effect."""
import argparse,base64,hashlib,importlib.util,io,json,os,re,stat,sys,tarfile,time
from pathlib import Path

TOOL=Path('/usr/local/libexec/gf3-publisher-import');INBOX=Path('/var/lib/gf3-deploy/publisher-incoming');IMPORT_SHA='085c31bfb4e5caa6934aa22ba296830b9aa7337b21a42a46ae1c94ff465cd4ec'
KIND='gf3-publisher-incoming-manifest/1';MAX_ARCHIVE=20<<30;MAX_SMALL=16<<20

def need(ok,msg):
    if not ok:raise ValueError(msg)
def sha(b):return hashlib.sha256(b).hexdigest()
def hx(s,n=64):return type(s) is str and bool(re.fullmatch(r'[a-f0-9]{'+str(n)+'}',s)) and s!='0'*n
def canon(d):return (json.dumps(d,sort_keys=True,ensure_ascii=True,separators=(',',':'),allow_nan=False)+'\n').encode('ascii')
def pairs(rows):
    d=dict(rows);need(len(d)==len(rows),'duplicate field');return d
def obj(raw):
    d=json.loads(raw,object_pairs_hook=pairs);need(type(d) is dict and raw==canon(d),'invalid canonical delivery envelope');return d

def write(path,raw):
    with os.fdopen(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600),'wb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
def flush(path):
    fd=os.open(path,os.O_DIRECTORY|os.O_RDONLY|os.O_CLOEXEC)
    try:os.fsync(fd)
    finally:os.close(fd)

def publish_new(src,dst):
    # Linux atomic no-replace directory move. Never replace an unrelated empty or existing dir.
    import ctypes
    libc=ctypes.CDLL(None,use_errno=True);fn=libc.renameat2;fn.argtypes=(ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint);fn.restype=ctypes.c_int
    if fn(-100,os.fsencode(src),-100,os.fsencode(dst),1)!=0:
        err=ctypes.get_errno();raise OSError(err,'atomic new intake directory placement refused')

def boot():
    need(sys.platform=='linux' and os.getuid()==os.geteuid()==0 and sys.flags.isolated and sys.flags.dont_write_bytecode and Path(__file__).resolve().parent==TOOL,'fixed root-only independently installed importer support required')
    f=TOOL/'site_image_import.py'
    for p in (f,*f.parents):
        s=p.lstat();need(s.st_uid==0 and not s.st_mode&0o022 and (stat.S_ISDIR(s.st_mode) if p!=f else stat.S_ISREG(s.st_mode) and s.st_nlink==1),'unprotected importer dependency')
    need(sha(f.read_bytes())==IMPORT_SHA,'unreviewed importer')
    spec=importlib.util.spec_from_file_location('daily_receiver_importer',f);mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);c=mod.p.stock(TOOL,'deploy/security/gf3_same_host_control.py');ctl=mod.p.rest_transport().use_control(c.Control());d=mod.p.Daemon(Path('/var/run/docker.sock'),Path('/var/lib/docker'))
    c.trusted_directory(INBOX,ctl.uid);need(stat.S_IMODE(INBOX.stat().st_mode)==0o700 and INBOX.stat().st_uid==ctl.uid,'inbox not independently provisioned private root')
    need(not any(os.path.lexists(x) for x in ctl.labs),'real entrypoint cannot consume disposable LAB marker')
    return mod,c,ctl,d

def source(mod,c,ctl,target):
    state=ctl.load();need(state['owner']=='v2' and state['active'] is None,'owner not idle');ctl.maintenance_idle();ingress=ctl.current_v2_ingress();work=ctl.workload();p=ctl.stock_preparer();before=p.check_checkout();_,manifest=p.active_release()
    need(before==manifest['sha'] and before!=target and hx(before,40) and hx(ingress) and hx(work),'active release mismatch or same target');machine=c.sealed_read(ctl.machine,ctl.uid,64).decode('ascii').strip();need(hx(machine,32),'unknown machine');return {'before':before,'target':target,'machine_sha256':sha(('gf3-same-host-release-v1:'+machine).encode('ascii')),'boot':ctl.boot_id(),'owner':'v2','generation':state['generation'],'review':state['review'],'ledger_sha256':c.digest(state),'workload_sha256':work,'ingress_sha256':ingress}

def stream_receive(mod,c,ctl,daemon,tool,inbox,trust,target,manifest_sha,stream,*,scope='publisher-canonical'):
    # Tests may inject isolated paths through Python. No public socket/path/scope overrides.
    need(hx(target,40) and hx(manifest_sha),'exact immutable target and delivery manifest digest required');mod.secure_dir(c,ctl,inbox)
    final=inbox/target;staging=inbox/('.incoming-'+target);need(not os.path.lexists(final) and not os.path.lexists(staging),'exact subject already staged or previous transfer incomplete; inspect, never overwrite/replay blindly')
    with ctl.both_locks(switching=True):before=source(mod,c,ctl,target)
    # No stock lock is held during long upload to private unadmitted incoming files. No bytes can be imported from this hidden path.
    # Every file size/hash must be declared in a bounded first canonical manifest; metadata never extracted by tarfile.
    with tarfile.open(fileobj=stream,mode='r|') as ar:
        first=ar.next();need(first is not None and first.name=='delivery-manifest.json' and first.isfile() and 0<first.size<=32768,'missing bounded manifest')
        raw=ar.extractfile(first).read(32769);need(len(raw)==first.size and sha(raw)==manifest_sha,'delivery manifest digest differs');manifest=obj(raw)
        need(set(manifest)=={'kind','target','files'} and manifest['kind']==KIND and manifest['target']==target and type(manifest['files']) is dict,'wrong incoming manifest subject')
        files=manifest['files'];need(mod.ARTIFACTS<=set(files)<=mod.ARTIFACTS|{'baseline-compiled-catalog.json'},'unknown or incomplete incoming artifact roster')
        for n,v in files.items():need(type(v) is dict and set(v)=={'bytes','sha256'} and type(v['bytes']) is int and 0<v['bytes']<=(MAX_ARCHIVE if n=='image.oci.tar' else MAX_SMALL) and hx(v['sha256']),'wrong artifact size/type')
        total=sum(v['bytes'] for v in files.values());free=os.statvfs(inbox);need(free.f_bavail*free.f_frsize>=total+(128<<20),'insufficient incoming free space')
        staging.mkdir(mode=0o700,parents=False,exist_ok=False);seen=set()
        while True:
            member=ar.next()
            if member is None:break
            n=member.name;need(n in files and n not in seen and member.isfile() and files[n]['bytes']==member.size,'unknown duplicate/non-file artifact; incomplete transfer retained')
            v=files[n];h=hashlib.sha256();count=0
            with os.fdopen(os.open(staging/n,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600),'wb') as f:
                src=ar.extractfile(member)
                for b in iter(lambda:src.read(1<<20),b''):
                    h.update(b);count+=len(b);need(count<=v['bytes'],'artifact size changed');f.write(b)
                f.flush();os.fsync(f.fileno())
            need(count==v['bytes'] and h.hexdigest()==v['sha256'],'artifact digest mismatch; retain inert incomplete directory');seen.add(n)
        need(seen==set(files),'incoming artifact set incomplete');flush(staging);flush(inbox)
    # Independently revalidate immutable OCI and real signed publisher evidence/current site before atomic admission to fixed inbox.
    with ctl.both_locks(switching=True):
        row,q,ci,material=mod.verified_delivery(c,ctl,trust,staging,tool,scope)
        after=source(mod,c,ctl,target);need(before==after and q['before']==after['before'] and row['target']==target,'source/owner/boot/ledger changed during transfer; keep inert')
        subject,_=mod.local_owned(c,ctl,daemon,staging,row,q,ci,material,tool=tool,before_checkout=lambda:ctl.stock_preparer().check_checkout(),scope=scope)
        need(subject['machine_sha256']==before['machine_sha256'] and not os.path.lexists(final),'incoming site context changed');publish_new(staging,final);flush(inbox)
    return {'kind':'gf3-publisher-incoming-received/1','target':target,'manifest_sha256':manifest_sha,'machine_sha256':before['machine_sha256'],'archive_sha256':row['archive_sha256'],'files':len(files),'imported':False,'deploy_authorized':False}

def stage_import_approval(mod,c,ctl,daemon,tool,inbox,trust,target,stream,*,scope='publisher-canonical'):
    raw=stream.read(100001);need(0<len(raw)<=100000,'bounded import approval envelope required');en=obj(raw);need(set(en)=={'approval','sig'} and all(type(en[k]) is str for k in en),'invalid import approval envelope')
    a=base64.b64decode(en['approval'],validate=True);sig=base64.b64decode(en['sig'],validate=True);need(0<len(a)<=65536 and 0<len(sig)<=8192,'invalid detached import approval sizes');doc=obj(a)
    box=inbox/target
    with ctl.both_locks(switching=True):
        mod.secure_dir(c,ctl,box);need(not any(os.path.lexists(box/n) for n in mod.SIGNAMES),'import approval exists/partial; no overwrite')
        row,q,ci,material=mod.verified_delivery(c,ctl,trust,box,tool,scope);need(row['target']==target,'wrong incoming target');subject,_=mod.local_owned(c,ctl,daemon,box,row,q,ci,material,tool=tool,before_checkout=lambda:ctl.stock_preparer().check_checkout(),scope=scope)
        mod.verify_role(c,ctl,trust,a,sig,'approval',mod.APPROVAL_PRINCIPAL,mod.APPROVAL_NAMESPACE);mod.check_plan(doc,subject,int(ctl.now()));write(box/'import-approval.json',a);flush(box);write(box/'import-approval.json.sig',sig);flush(box)
        need(c.sealed_read(box/'import-approval.json',ctl.uid,65536,private=True)==a and c.sealed_read(box/'import-approval.json.sig',ctl.uid,8192,private=True)==sig,'approval readback mismatch')
    return {'kind':'gf3-publisher-import-approval-received/1','target':target,'approval_sha256':sha(a),'imported':False,'deploy_authorized':False}

def local_readback(mod,c,ctl,daemon,tool,inbox,trust,target,kind,proof):
    """No CI, signatures issued, database access or mutation; evidence of PRESENT BYTES only."""
    need(kind in ('transfer','import') and hx(target,40) and hx(proof),'exact readback identity required')
    fields={'kind':'gf3-daily-effect-readback/1','effect':kind,'target':target,'identity':proof,'authorization':False}
    box=inbox/target
    with ctl.both_locks(switching=True):
        mod.secure_dir(c,ctl,inbox)
        if os.path.lexists(inbox/('.incoming-'+target)):return {**fields,'state':'HOLD_INCOMPLETE_INBOX'}
        if not os.path.lexists(box):return {**fields,'state':'HOLD_NO_INBOX_EVIDENCE'}
        mod.secure_dir(c,ctl,box)
        names={p.name for p in box.iterdir()}
        need(mod.ARTIFACTS<=names<=mod.ARTIFACTS|mod.SIGNAMES|{'baseline-compiled-catalog.json'},'unknown local readback inventory')
        if kind=='transfer':
            files={}
            for n in sorted(names-mod.SIGNAMES):
                p=box/n;s=p.lstat();need(s.st_uid==ctl.uid and not s.st_mode&0o022 and s.st_nlink==1 and stat.S_ISREG(s.st_mode),'unsafe readback entry')
                digest,size=mod.p.file_sha(p,MAX_ARCHIVE if n=='image.oci.tar' else MAX_SMALL)
                files[n]={'sha256':digest,'bytes':size}
            match=sha(canon({'kind':KIND,'target':target,'files':files}))==proof
            return {**fields,'state':'EXACT_INBOX_BYTES_NOT_AUTHORITY' if match else 'HOLD_DIFFERENT_INBOX'}
        if not mod.SIGNAMES<=names:return {**fields,'state':'HOLD_NO_COMPLETE_IMPORT_APPROVAL'}
        a,raw=mod.read_doc(c,ctl,box,'import-approval.json',65536)
        if sha(raw)!=proof:return {**fields,'state':'HOLD_DIFFERENT_APPROVAL'}
        mod.verify_role(c,ctl,trust,raw,c.sealed_read(box/'import-approval.json.sig',ctl.uid,8192),'approval',mod.APPROVAL_PRINCIPAL,mod.APPROVAL_NAMESPACE)
        q,qb=mod.read_doc(c,ctl,box,'qualification.json',16384)
        c.verify_site_signature(qb,c.sealed_read(box/'qualification.json.sig',ctl.uid,8192),trust/'startup-qualification',uid=ctl.uid,principal='gf3-managed-startup-publisher',namespace='gf3-single-host-startup-qualification-v1',role='publisher')
        subject=a['subject'];machine=c.sealed_read(ctl.machine,ctl.uid,64).decode('ascii').strip()
        need(hx(machine,32) and a['kind']=='gf3-publisher-image-import-plan/1' and subject['machine_sha256']==sha(('gf3-same-host-release-v1:'+machine).encode('ascii')) and subject['target']==q['target']==target and subject['publisher']['qualification_sha256']==sha(qb),'readback identity changed')
        image,ih=mod.p.canonical_file(box/'image.json')
        need(ih==subject['publisher']['image_json_sha256'] and q['id_semantics']=='descriptor-platform-id' and q['release_image_id']==image['platform_digest']==q['platform_digest'],'readback digest identity changed')
        image_present=daemon.inspect(q['release_image_id'])
        if image_present is None:return {**fields,'state':'HOLD_EXACT_IMAGE_NOT_OBSERVED'}
        need(mod.p.identity_for(box,daemon,tool,image)=={k:q[k] for k in mod.p.IDENTITY_FIELDS},'local image differs from approved bytes')
        return {**fields,'state':'EXACT_IMAGE_PRESENT_NOT_TERMINAL_RECEIPT'}

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('action',choices=('receive','receive-approval','readback'));parser.add_argument('--target',required=True);parser.add_argument('--manifest-sha256');parser.add_argument('--effect',choices=('transfer','import'));parser.add_argument('--identity');a=parser.parse_args();need(hx(a.target,40),'exact target required');mod,c,ctl,daemon=boot()
    if a.action=='readback':
        need(a.manifest_sha256 is None,'readback has no write parameters')
        sys.stdout.buffer.write(canon(local_readback(mod,c,ctl,daemon,TOOL,INBOX,mod.TRUST,a.target,a.effect,a.identity)));return
    need(a.effect is a.identity is None,'write cannot carry readback parameters')
    # Reserve anonymous headroom for untouched [11] before writing even inert intake.
    mod.p.rest_transport().stock_headroom(a.target)
    if a.action=='receive':mod.p.rest_transport().headroom_target(a.target,'site',entry='transfer')
    ctl.stock_candidate(a.target)
    if a.action=='receive':need(hx(a.manifest_sha256),'exact delivery manifest digest required');v=stream_receive(mod,c,ctl,daemon,TOOL,INBOX,mod.TRUST,a.target,a.manifest_sha256,sys.stdin.buffer)
    else:need(a.manifest_sha256 is None,'approval cannot carry artifact manifest');v=stage_import_approval(mod,c,ctl,daemon,TOOL,INBOX,mod.TRUST,a.target,sys.stdin.buffer)
    sys.stdout.buffer.write(canon(v))
if __name__=='__main__':
    try:main()
    except Exception as e:
        safe=str(e) if re.fullmatch(r'GFCTL_QUOTA_HOLD [A-Za-z0-9_]{1,64} retry_after_s=[0-9]{1,4}',str(e)) else ''
        print(safe or ('STOP: incoming publisher operation incomplete/refused ('+type(e).__name__+')'),file=sys.stdout if safe else sys.stderr);raise SystemExit(2)
