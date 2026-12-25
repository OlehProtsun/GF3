#!/usr/bin/env python3
"""Read-only, same-host startup admission observation. No effect, signature, install, fetch, or key access."""
import contextlib,hashlib,json,os,re,stat,sys,time
from pathlib import Path
from types import ModuleType

CONTROL_PATH=Path('/usr/local/libexec/gf3/gf3_same_host_control.py')
PINNED={'control':'12bfc2a040279bc194646c79b8c807e7f4509dc6bc575a752709e6c7a414da26','engine':'eb8bda51e88950fa4a3a7c4275e7d41e4e7e2a77f4e2eec72f689dbe90fd56c0','prepare':'154d002c5b91ff808e62007e09ee69a7e054a6e4dbfb9191fb808fd2b80b7ff8'}
QK='gf3-startup-observed-qualification/1';QWHO='gf3-managed-startup-publisher';QNS='gf3-single-host-startup-qualification-v1'
TYPE='gf3-daily-site-observation/1';SCOPE='read-only-existing-idle-v2;canonical-push;stock-observation'

def need(ok,msg):
    if not ok: raise ValueError(msg)
def sha(b):return hashlib.sha256(b).hexdigest()
def hx(s,n=64):return type(s) is str and bool(re.fullmatch(r'[a-f0-9]{'+str(n)+'}',s)) and s!='0'*n
def pos(v):return type(v) is int and v>0
def canon(d):return (json.dumps(d,sort_keys=True,ensure_ascii=True,separators=(',',':'),allow_nan=False)+'\n').encode('ascii')
def pairs(rows):
    d=dict(rows);need(len(d)==len(rows),'duplicate field');return d
def qualification(raw,*,same_schema=True):
    d=json.loads(raw,object_pairs_hook=pairs);need(type(d) is dict and raw==canon(d) and set(d)==set('kind before target before_schema expected_schema before_history expected_history normal release_image_id release_tree platform_digest config_digest id_semantics rootfs_sha256'.split()),'invalid signed qualification shape or bytes')
    need(d['kind']==QK and d['normal']=='observed-existing-enrolled-volume-verify-only' and all(hx(d[x],40) for x in ('before','target','release_tree')) and d['before']!=d['target'] and all(hx(d[x]) for x in ('before_schema','expected_schema','before_history','expected_history','rootfs_sha256')),'unknown qualification subject')
    if same_schema:need(d['before_schema']==d['expected_schema'] and d['before_history']==d['expected_history'],'separate maintenance evidence required for changed schema/history')
    ids=[d[k] for k in ('release_image_id','platform_digest','config_digest')];need(all(type(v) is str and v.startswith('sha256:') and hx(v[7:]) for v in ids) and ids[1]!=ids[2] and ((d['id_semantics']=='descriptor-platform-id' and ids[0]==ids[1]) or (d['id_semantics']=='config-id-match' and ids[0]==ids[2])),'invalid OCI identity semantics')
    return d

def boot_stock():
    need(os.getuid()==os.geteuid()==0 and sys.platform=='linux' and sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode,'requires already-authorized root Linux with python3 -I -S -B')
    for p in (CONTROL_PATH,*CONTROL_PATH.parents):
        s=p.lstat();need(s.st_uid==0 and not s.st_mode&0o022 and (stat.S_ISDIR(s.st_mode) if p!=CONTROL_PATH else stat.S_ISREG(s.st_mode) and s.st_nlink==1),'unprotected stock control source')
    fd=os.open(CONTROL_PATH,os.O_NOFOLLOW|os.O_NONBLOCK|os.O_RDONLY|os.O_CLOEXEC)
    with os.fdopen(fd,'rb') as f:raw=f.read(2<<20);s=os.fstat(f.fileno());need(s.st_size==len(raw) and s.st_uid==0 and os.path.samestat(s,CONTROL_PATH.lstat()) and sha(raw)==PINNED['control'],'unrecognized stock Control')
    m=ModuleType('_gfctl_observe_selected_control');m.__file__=str(CONTROL_PATH);exec(compile(raw,m.__file__,'exec'),m.__dict__)
    # External observer only. The installed control binary and its [11] transport are untouched.
    path=Path('/usr/local/libexec/gf3-publisher-import/daily_rest.py')
    for item in (path,*path.parents):
        s=item.lstat();need(s.st_uid==0 and not s.st_mode&0o022 and (stat.S_ISDIR(s.st_mode) if item!=path else stat.S_ISREG(s.st_mode) and s.st_nlink==1),'unprotected external transport')
    raw=path.read_bytes();need(len(raw)<65536 and sha(raw)=='e43346fe9008b9533fbfa87642ac1afd182af912b22fdec146e5ebf5420559df','unreviewed external transport')
    rest=ModuleType('_gfctl_readonly_rest');exec(compile(raw,str(path),'exec'),rest.__dict__)
    c=rest.use_control(m.Control());c.daily_stock_headroom=rest.stock_headroom;c.daily_entry_headroom=lambda target:rest.headroom_target(target,'site',entry=True)
    return m,c

def observe(ctrl,control,qraw,qsig,*,fds=None):
    # The only public caller uses boot_stock() fixed paths. Tests inject actual disposable LAB stock modules through Python only.
    q=qualification(qraw);need(type(qsig) is bytes and 0<len(qsig)<=8192,'invalid qualification signature')
    uid=control.uid;root=ctrl.STARTUP_ROOT;db=ctrl.STARTUP_DB;key=ctrl.STARTUP_KEY
    ctrl.verify_site_signature(qraw,qsig,key.parent/'startup-qualification',uid=uid,principal=QWHO,namespace=QNS,role='publisher')
    need(ctrl.sealed_read(key.parent/'site',uid,512).split()[-1]!=ctrl.sealed_read(key.parent/'publisher',uid,512).split()[-1],'site/publisher identities must differ')
    def facts():
        state=control.load();review,tools=control.reviewed_tools();need(all(sha(tools[k])==v for k,v in PINNED.items()),'installed hooks differ from audited daily tool')
        need(state['owner']=='v2' and state['active'] is None and state['review']==review and type(state['generation']) is int and state['generation']>0,'v2 authority is not idle')
        control.maintenance_idle();ingress=control.current_v2_ingress();workload=control.workload()
        need(hx(ingress) and hx(workload),'unreviewed stock workload or operator queue')
        m=ctrl.sealed_read(control.machine,uid,64).decode('ascii').strip();need(hx(m,32),'invalid machine identity')
        boot=control.boot_id();need(type(boot) is str and re.fullmatch(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}',boot) and boot.replace('-','')!='0'*32,'invalid boot identity')
        # Stock workload proves matching live healthy GF3, clean complete HEAD, active manifest & Guard. Explicitly repeat exact release checks.
        p=control.stock_preparer();r=p.release
        before=p.check_checkout();bundle,manifest=p.active_release()
        need(before==q['before']==manifest['sha'],'checkout/active release mismatch; reconcile before profile preparation')
        baseline=r.topology();need(baseline[2]=='gf3-data' and r.maintenance_database('gf3-data')==db,'unexpected database volume')
        app=r.container('gf3-app');need(app['Config']['Labels']['org.opencontainers.image.revision']==before and app['State']['Running'] is True and app['State']['Health']['Status']=='healthy','active application identity changed')
        maps=[x for x in app['Mounts'] if x['Destination']=='/data'];need(len(maps)==1 and maps[0]['Name']=='gf3-data' and maps[0]['Type']=='volume' and maps[0]['Source']==str(db.parent) and maps[0]['RW'] is True,'active volume is not the fixed enrolled data')
        # Keep all ordinary TUI release admission conditions, including immutable local target identity; no pulls.
        r.verify_profile_image(q)
        ctrl.trusted_directory(db.parent.parent,uid)
        v,x=db.parent.lstat(),db.lstat();need(stat.S_ISDIR(v.st_mode) and not v.st_mode&0o022 and stat.S_ISREG(x.st_mode) and x.st_nlink==1,'unsafe data or SQLite node')
        def inode(s):return [s.st_dev,s.st_ino]
        f={}
        for name in ('enrolled-generation','enrolled-volume'):
            path=root/name;old=path.lstat();raw=ctrl.sealed_read(path,uid,64);new=path.lstat()
            need(ctrl.stamp(old)==ctrl.stamp(new) and stat.S_IMODE(new.st_mode) in {0o444,0o644},'unreadable or changed enrollment file');f[name]=(raw,inode(new))
        token=f['enrolled-volume'][0];need(f['enrolled-generation'][0] in (b'v2',b'v2\n') and re.fullmatch(rb'[a-f0-9]{32}\n?',token) and token.rstrip(b'\n')!=b'0'*32,'invalid enrolled startup generation/token')
        marker=db.parent/'.gfctl-volume-id';fd=os.open(marker,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
        with os.fdopen(fd,'rb') as mfile:
            a=os.fstat(mfile.fileno());need(stat.S_ISREG(a.st_mode) and a.st_uid==uid and a.st_nlink==1 and stat.S_IMODE(a.st_mode) in {0o444,0o644} and mfile.read(65).removesuffix(b'\n')==token.removesuffix(b'\n') and ctrl.stamp(a)==ctrl.stamp(marker.lstat()),'incorrect enrolled-volume marker')
        pair=ctrl._startup_catalog(db,fenced=False);need(tuple(pair)==(q['before_schema'],q['before_history']) and inode(v)==inode(db.parent.lstat()) and inode(x)==inode(db.lstat()),'actual schema/history or volume inode drift')
        return {'kind':TYPE,'scope':SCOPE,'before':before,'target':q['target'],'machine_sha256':sha(('gf3-same-host-release-v1:'+m).encode('ascii')),'boot':boot,'owner':'v2','generation':state['generation'],'review':review,'volume':'gf3-data','before_schema':pair[0],'before_history':pair[1],'volume_inode':inode(v),'database_inode':inode(x),'marker_inode':inode(a),'generation_file_inode':f['enrolled-generation'][1],'volume_file_inode':f['enrolled-volume'][1],'volume_uid':v.st_uid,'stamp_sha256':sha(token.removesuffix(b'\n')),'qualification_sha256':sha(qraw),'ledger_sha256':ctrl.digest(state),'workload_sha256':workload,'ingress_sha256':ingress}
    # Nonblocking acquisition of actual existing entry, prepare, deploy locks. Stock paths never created by this observer.
    start=int(time.time())
    def held():
        need(type(fds) is tuple and len(fds)==3,'entry/prepare/deploy descriptors required')
        for path,fd in zip((control.entry,control.prepare,control.deploy),fds):ctrl.verify_held(path,fd,uid)
    if fds is not None:held()
    with (control.both_locks(switching=True) if fds is None else contextlib.nullcontext()):
        one=facts();tip,run,attempt=control.candidate(q['target']);need(tip==q['target'] and pos(run) and pos(attempt),'no current canonical push')
        two=facts();need(one==two and int(time.time())-start<=120,'site changed or read exceeded lease')
        if fds is not None:held()
    return {**one,'ci':{'run':run,'attempt':attempt},'observed_utc':int(time.time())}

def incumbent(ctrl,control,before,target):
    """Independent read-only source check *before* publisher signs, not a startup site grant."""
    need((before is None or hx(before,40)) and hx(target,40) and before!=target,'distinct exact release subjects required')
    def facts():
        review,tools=control.reviewed_tools();need(all(sha(tools[k])==v for k,v in PINNED.items()),'unrecognized stock hooks')
        state=control.load();need(state['owner']=='v2' and state['active'] is None and state['review']==review and pos(state['generation']),'v2 owner is not idle')
        control.maintenance_idle();ingress=control.current_v2_ingress();workload=control.workload();need(hx(ingress) and hx(workload),'unknown workload/queue')
        p=control.stock_preparer();r=p.release;head=p.check_checkout();_,manifest=p.active_release()
        need(head==manifest['sha'] and (before is None or before==head) and hx(head,40) and head!=target,'checkout/active release mismatch; reconcile before qualification')
        need(r.topology()[2]=='gf3-data' and r.maintenance_database('gf3-data')==ctrl.STARTUP_DB,'unexpected active data volume')
        schema,history=ctrl._startup_catalog(ctrl.STARTUP_DB,fenced=False)
        mid=ctrl.sealed_read(control.machine,control.uid,64).decode('ascii').strip();need(hx(mid,32),'invalid machine identity')
        return {'kind':'gf3-daily-site-incumbent/1','scope':'read-only-before-publisher-consent','owner':'v2','before':head,'target':target,'machine_sha256':sha(('gf3-same-host-release-v1:'+mid).encode('ascii')),'boot':control.boot_id(),'generation':state['generation'],'review':review,'before_schema':schema,'before_history':history,'workload_sha256':workload,'ingress_sha256':ingress,'ledger_sha256':ctrl.digest(state)}
    start=int(time.time())
    with control.both_locks(switching=True):
        one=facts();tip,run,attempt=control.candidate(target);need(tip==target and pos(run) and pos(attempt),'no canonical target CI');need(one==facts() and int(time.time())-start<=120,'incumbent changed or observation expired')
    return {**one,'ci':{'run':run,'attempt':attempt},'observed_utc':int(time.time())}

def main_incumbent(before,target):
    try:
        m,c=boot_stock()
        if before is None:c.daily_entry_headroom(target)
        sys.stdout.buffer.write(canon(incumbent(m,c,before,target)))
    except Exception as e:
        if re.fullmatch(r'GFCTL_QUOTA_HOLD [A-Za-z0-9_]{1,64} retry_after_s=[0-9]{1,4}',str(e)):print(str(e),file=sys.stdout)
        else:print('STOP: stock incumbent validation refused or unavailable ('+type(e).__name__+')',file=sys.stderr)
        raise SystemExit(2)

def main(qraw,qsig):
    try:
        m,c=boot_stock();result=observe(m,c,qraw,qsig);sys.stdout.buffer.write(canon(result))
    except Exception as e:
        # Keep secret-bearing process errors/paths private. No raw env, SQL, manifest or commands.
        if re.fullmatch(r'GFCTL_QUOTA_HOLD [A-Za-z0-9_]{1,64} retry_after_s=[0-9]{1,4}',str(e)):print(str(e),file=sys.stdout)
        else:print('STOP: stock site validation refused or unavailable ('+type(e).__name__+')',file=sys.stderr)
        raise SystemExit(2)

# Invocation by audited owner helper appends exact canonical input bytes and calls main.
# Direct execution with no supplied bytes deliberately prints no evidence.
