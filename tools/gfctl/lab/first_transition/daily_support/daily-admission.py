#!/usr/bin/env python3
"""Owner-local GF3 release preparation. Explicit role/operation approvals; never executes Deploy."""
import argparse,hashlib,json,os,re,socket,stat,subprocess,sys,tempfile,time
from contextvars import ContextVar
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import build_opener,ProxyHandler,HTTPRedirectHandler,Request

HERE=Path(__file__).resolve().parent
PINS={'daily_rest.py':'e43346fe9008b9533fbfa87642ac1afd182af912b22fdec146e5ebf5420559df','owner-sshsig.py':'3f8e91bd240e046716a25281a12de53ed885da61f067788106a5e8371872c671','inspect_oci.py':'7ce4843a2002ccedaa8475671c873d101bd36a846efc5a73982efc125fc0cfc7','ef-evidence.py':'f244d2aa346919e379fa11c6da6c468e7f1233486f813a61899f819a05c1cc7b','daily-site-observe.py':'9fb9c8a2ad4e41ed3f85109169ec6fafd90b33213c0e16f3bed573463110ad16','daily-stage-admission.py':'49663839195c1b248cf16b872e5a0e38888d59578490fa73c4445495c798fb24'}
QWHO='gf3-managed-startup-publisher';QNS='gf3-single-host-startup-qualification-v1';RECEIPT_NS='gf3-daily-publisher-receipt-v1';SWHO='gf3-managed-startup-site';SNS='gf3-single-host-managed-startup-v1';BASE='https://api.github.com/repos/OlehProtsun/GF3/';MAX_AGE=180

def need(ok,msg):
    if not ok:raise ValueError(msg)
def sha(b):return hashlib.sha256(b).hexdigest()
def hx(s,n=64):return type(s) is str and bool(re.fullmatch(r'[a-f0-9]{'+str(n)+'}',s)) and s!='0'*n
def pos(v):return type(v) is int and v>0
def canon(d):return (json.dumps(d,sort_keys=True,ensure_ascii=True,separators=(',',':'),allow_nan=False)+'\n').encode('ascii')
def pairs(rows):
    d=dict(rows);need(len(d)==len(rows),'duplicate field');return d
def obj(b,canonical=True):
    d=json.loads(b,object_pairs_hook=pairs);need(type(d) is dict and (not canonical or b==canon(d)),'invalid JSON or canonical bytes');return d

def stamp(s):return s.st_dev,s.st_ino,s.st_mode,s.st_size,s.st_ctime_ns,s.st_mtime_ns

def data(path,maxsize):
    p=Path(path);s=p.lstat();need(stat.S_ISREG(s.st_mode) and not p.is_symlink() and 0<s.st_size<=maxsize,'need a bounded ordinary local file')
    with p.open('rb') as f:
        t=os.fstat(f.fileno());b=f.read(maxsize+1);u=os.fstat(f.fileno())
    need(stamp(s)==stamp(t)==stamp(u)==stamp(p.lstat()) and len(b)==s.st_size,'input changed');return b

def dependency(n):
    raw=data(HERE/n,1<<20);need(sha(raw)==PINS[n],'reviewed dependency changed: '+n);return raw

def load(n):
    p=HERE/n;ns={'__name__':'gfctl_daily_'+n.replace('.','_'),'__file__':str(p)};exec(compile(dependency(n),str(p),'exec'),ns);return ns

def full_archive(path,size,pin,inspector,target):
    p=Path(path);s=p.lstat();need(stat.S_ISREG(s.st_mode) and not p.is_symlink() and type(size) is int and 0<size<=20<<30 and s.st_size==size and hx(pin),'unexpected immutable OCI size or type')
    h=hashlib.sha256();n=0
    with p.open('rb') as f:
        need(stamp(os.fstat(f.fileno()))==stamp(s),'archive identity changed')
        for b in iter(lambda:f.read(1<<20),b''):
            h.update(b);n+=len(b);need(n<=size,'archive size drift')
        need(stamp(s)==stamp(os.fstat(f.fileno())) and n==size and h.hexdigest()==pin,'archive bytes differ')
    captured={};r=inspector['inspect_archive'](p,target,metadata_out=captured)
    need(stamp(p.lstat())==stamp(s),'archive changed during verification');return r,captured,stamp(s)

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*_):return None

def gh(path,*,_entry=False,**params):
    u=BASE+path+('?' + urlencode(params) if params else '')
    q=Request(u,headers={'Accept':'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28','User-Agent':'gfctl-daily-owner','Cache-Control':'no-cache'})
    with load('daily_rest.py')['Transport']('owner',entry=_entry).open(q) as f:
        need(f.status==200 and f.geturl()==u,'unexpected GitHub response');b=f.read(4_000_001)
    need(0<len(b)<=4_000_000,'GitHub response exceeds bound');return obj(b,False)

def ci(target):
    def rows(d,key):
        a=d.get(key);need(type(a) is list and type(d.get('total_count')) is int and 0<len(a)==d['total_count']<=100 and all(type(x) is dict for x in a),'incomplete GitHub result set');return a
    ref=gh('git/ref/heads/PROD2');need(ref.get('ref')=='refs/heads/PROD2' and ref.get('object',{}).get('type')=='commit' and ref['object'].get('sha')==target,'canonical PROD2 head changed')
    repo='OlehProtsun/GF3';path='.github/workflows/ci.yml';runs=rows(gh('actions/workflows/306281689/runs',branch='PROD2',event='push',head_sha=target,per_page=100),'workflow_runs')
    need(all(r.get('workflow_id')==306281689 and r.get('name')=='CI' and r.get('path') in (path,path+'@refs/heads/PROD2') and r.get('head_branch')=='PROD2' and r.get('event')=='push' and r.get('head_sha')==target and all(r.get(k,{}).get('full_name')==repo for k in ('repository','head_repository')) and all(pos(r.get(k)) for k in ('id','run_number','run_attempt')) for r in runs) and len({r['run_number'] for r in runs})==len(runs),'no unambiguous canonical CI push')
    r=max(runs,key=lambda v:v['run_number']);need(r.get('status')=='completed' and r.get('conclusion')=='success','latest CI not green')
    ident={'run_id':r['id'],'run_attempt':r['run_attempt'],'head_sha':target,'head_branch':'PROD2','workflow_name':'CI','status':'completed','conclusion':'success'}
    jobs=rows(gh('actions/runs/{}/attempts/{}/jobs'.format(r['id'],r['run_attempt']),per_page=100),'jobs')
    for n in ('Build and test','Playwright smoke','Docker image'):
        one=[j for j in jobs if j.get('name')==n];need(len(one)==1 and all(type(one[0].get(k)) is type(v) and one[0][k]==v for k,v in ident.items()),'required job missing or differs from latest exact attempt')
    return {'run':r['id'],'attempt':r['run_attempt']}

def check_sig(binary,pub,who,ns,raw,sig):
    with tempfile.TemporaryDirectory(prefix='gfctl-daily-public-') as name:
        t=Path(name);a=t/'pub';s=t/'sig';a.write_bytes((who+' namespaces="'+ns+'" ').encode('ascii')+pub);s.write_bytes(sig)
        z=subprocess.run([binary,'-Y','verify','-I',who,'-n',ns,'-f',str(a),'-s',str(s)],input=raw,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10)
        need(z.returncode==0,'signature verification failed for '+who)

def roles(keys,*,stage=False):
    h=load('owner-sshsig.py');p=Path(keys);roster=obj(data(p/'pins.json',8192),False);out={};pins={}
    for role in (('site','publisher','approval') if stage else ('site','publisher')):
        out[role],pins[role]=h['public_bytes'](p/('managed-'+role+'.pub'));need(roster.get('managed-'+role)==pins[role],'public key differs from independently enrolled fingerprint')
    need(len(set(pins.values()))==len(pins),'enrolled publisher/site/approval roles must remain distinct');return h,out,pins

def terminal():
    need(sys.stdin.isatty() and sys.stdout.isatty() and not any(os.environ.get(k) for k in ('SSH_CONNECTION','SSH_CLIENT','SSH_TTY','GITHUB_ACTIONS','CI')) and socket.gethostname().split('.')[0].lower()!='gf-prod-01','owner signing requires interactive local terminal not CI/remote/production')
    if os.name=='nt':
        import ctypes
        need(not ctypes.windll.shell32.IsUserAnAdmin(),'do not sign as administrator')
    else:need(os.getuid()==os.geteuid()!=0,'do not sign as root or setuid')

def output(out,n,raw,sig,extras=None):
    p=Path(out).absolute();need(not os.path.lexists(p) and p.parent.is_dir() and not str(p).startswith(('//','\\\\')),'choose NEW local private output directory')
    p.mkdir(mode=0o700,parents=False,exist_ok=False)
    for name,b in [(n+'.json',raw),(n+'.json.sig',sig),*((extras or {}).items())]:
        with os.fdopen(os.open(p/name,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'wb') as f:f.write(b);f.flush();os.fsync(f.fileno())

# Optional single-terminal UI: change only the human response label. The reviewed
# bytes, separate purpose approvals, fresh subject rechecks and signatures are unchanged.
OPERATOR_CONSOLE=ContextVar('gf3_single_owner_console',default=False)
class CanceledBeforeTransfer(ValueError):
    """Only raised before the first outward effect in the unified single-owner path."""

VERBS={'publisher':'PUBLISHER','approval-import':'IMPORT','site':'SITE','approval-stage':'STAGE'}

def confirm_label(verb,target,*,transfer=False):
    if OPERATOR_CONSOLE.get():
        need(hx(target,40) and (verb=='transfer' if transfer else verb in VERBS),'unknown approval operation')
        print('Точний APP:',target)
        label='TRANSFER' if transfer else VERBS[verb]
        if input('Підтвердьте ЛИШЕ цю дію словом '+label+' (Enter скасовує): ')!=label:
            if verb in ('publisher','transfer'):raise CanceledBeforeTransfer('canceled before remote effect')
            raise ValueError('canceled')
    elif transfer:
        need(input('Approve only this inert transfer. Type TRANSFER '+target[:12]+': ')=='TRANSFER '+target[:12],'transfer canceled')
    else:
        label='SIGN '+verb.upper()+' '+target[:12];need(input('Confirm actual reviewed evidence. Type '+label+': ')==label,'canceled')

def prompt(verb,target,raw,fingerprint):
    print(json.dumps(obj(raw),indent=2,sort_keys=True));print('Role',verb,'fingerprint',fingerprint,'canonical SHA256',sha(raw))
    confirm_label(verb,target)

def sign(h,pub,who,ns,raw,owner_key=None):
    binary=h['kg']();k=h['local_owner_key'](binary,owner_key,pub) if owner_key is not None else None
    sig=h['sshsig'](binary,pub,who,ns,raw,k);check_sig(binary,pub,who,ns,raw,sig);return sig

# Publisher bundle contract implemented below. Public signing calls accept only actual publisher-canonical scope.
def derive_qualification(evidence,observation_pin,scope='publisher-canonical',previous_catalog=None):
    e=Path(evidence);need(scope in ('publisher-canonical','isolated-lab') and hx(observation_pin),'independently verified observation digest required')
    def read(name,limit=1<<20,canonical=True):
        raw=data(e/name,limit);return raw,obj(raw,canonical)
    oraw,o=read('publisher-observation.json',8<<20);iraw,i=read('image.json');craw,c=read('canonical-ci.json')
    need(set(i)==set('kind scope target release_tree archive_sha256 archive_bytes platform_digest config_digest rootfs_sha256 rootfs_layers git_source_file_count provenance publisher_build_id'.split()) and set(o)==set('kind scope before target release_tree image_json_sha256 archive_sha256 image compiled_sha256 compiled_ids baseline_catalog_sha256 before_schema before_history expected_schema expected_history normal canonical_ci_sha256 canonical_push_verified'.split()),'unexpected publisher evidence fields')
    need(sha(oraw)==observation_pin and i.get('kind')=='gf3-publisher-oci/1' and i.get('provenance')=='independent-publisher-build-once' and o.get('kind')=='gf3-publisher-observation/1' and o.get('scope')==i.get('scope')==scope,'unverified publisher evidence origin/scope')
    need(all(hx(o.get(k),40) for k in ('before','target','release_tree')) and o['before']!=o['target'] and i.get('target')==o['target'] and i.get('release_tree')==o['release_tree'] and sha(iraw)==o.get('image_json_sha256') and i.get('archive_sha256')==o.get('archive_sha256') and sha(craw)==o.get('canonical_ci_sha256') and all(hx(o.get(k)) for k in ('before_schema','before_history','expected_schema','expected_history','compiled_sha256')),'unbound exact release/archive/CI/EF evidence')
    need(o['before_schema']==o['expected_schema'] and o['before_history']==o['expected_history'],'migration requires existing separate maintenance proof')
    # Peer verified complete OCI artifact; repeat byte + descriptor/uncompressed layer verification on these local immutable bytes.
    inspector=load('inspect_oci.py');r,captured,archstamp=full_archive(e/'image.oci.tar',i['archive_bytes'],i['archive_sha256'],inspector,o['target'])
    for n,raw in captured.items():need(data(e/n,4<<20)==raw,'raw OCI descriptor differs from the verified archive')
    cfg=obj(captured['installed-oci-config.json'],False);build_id=i.get('publisher_build_id');need(type(build_id) is str and re.fullmatch('publisher-'+o['target']+'-[a-f0-9]{24}',build_id) and cfg['config']['Labels']['io.gf3.publisher.build-id']==build_id,'publisher build identifier differs from actual OCI config');layers=cfg['rootfs']['diff_ids'];need(type(layers) is list and 0<len(layers)<=128 and all(type(v) is str and v.startswith('sha256:') and hx(v[7:]) for v in layers),'invalid OCI layer identity')
    rootfs=sha(json.dumps(layers,separators=(',',':')).encode('ascii'));qimage=o['image']
    need(i.get('platform_digest')==r['platform_digest']==qimage.get('platform_digest') and i.get('config_digest')==r['config_digest']==qimage.get('config_digest') and i.get('rootfs_sha256')==qimage.get('rootfs_sha256')==rootfs and i.get('rootfs_layers')==layers and pos(i.get('git_source_file_count')) and i['git_source_file_count']<=40000,'publisher image proof does not match exact archive contents')
    # Exact raw compiled EF from the observed candidate, not filenames or a claimed last ID.
    efraw,ef=read('compiled-catalog.json',16<<20,False);efmod=load('ef-evidence.py');ids=efmod['_catalog'](ef)
    need(sha(efraw)==o['compiled_sha256'] and ef.get('hasRuntimeSeed') is False and ids==o['compiled_ids'] and efmod['history_stamp'](ids)==o['before_history']==o['expected_history'],'compiled history does not prove actual no-migration before/after profile')
    if o['baseline_catalog_sha256'] is None:
        need(o['before']=='1a8d5da3f2a1e874bba2a8e59232fee01cec880f' and o['target']=='566390e0ac3be1c75311c712b7a52234b904e24f' and previous_catalog is None,'first route restricted to current exact reviewed APP SHA; changed merge SHA requires owner-approved full 13-path repin and actual canonical CI; ordinary daily needs actual previous catalog')
    else:
        oldraw=data(Path(previous_catalog) if previous_catalog else e/'baseline-compiled-catalog.json',16<<20);old= obj(oldraw,False)
        need(hx(o['baseline_catalog_sha256']) and sha(oldraw)==o['baseline_catalog_sha256'] and old==ef and efmod['_catalog'](old)==ids,'prior actual compiled catalog differs; separate maintenance proof required')
    normal=o['normal'];required={'argv_count':0,'network':'none','actual_exit_code':0,'http_status':200,'can_connect':True,'integrity_ok':True,'foreign_key_errors':0,'source_unchanged':True,'db_inode_unchanged':True,'media_unchanged':True}
    need(type(normal) is dict and set(normal)==set(required) and all(type(normal.get(k)) is type(v) and normal[k]==v for k,v in required.items()),'actual isolated normal startup evidence incomplete')
    need(c.get('kind')=='gf3-publisher-ci-subject/1' and c.get('target')==o['target'] and c.get('scope')==scope,'CI statement subject differs')
    if scope=='publisher-canonical':
        need(o.get('canonical_push_verified') is True and c.get('canonical_push_verified') is True and c.get('repository')=='OlehProtsun/GF3' and c.get('event')=='push' and c.get('branch')=='PROD2' and c.get('required_jobs')==['Build and test','Docker image','Playwright smoke'] and pos(c.get('run_id')) and pos(c.get('attempt')) and pos(c.get('observed_utc')) and c['observed_utc']<=int(time.time()),'publisher cannot produce a production qualification without actual canonical push')
    else:need(o.get('canonical_push_verified') is False and c.get('canonical_push_verified') is False and set(c)=={'kind','scope','target','canonical_push_verified'},'LAB must never claim canonical push')
    q={'kind':'gf3-startup-observed-qualification/1','normal':'observed-existing-enrolled-volume-verify-only',**{k:o[k] for k in ('before','target','release_tree','before_schema','expected_schema','before_history','expected_history')},**{k:qimage[k] for k in ('release_image_id','platform_digest','config_digest','id_semantics','rootfs_sha256')}}
    need(set(qimage)=={'release_image_id','platform_digest','config_digest','id_semantics','rootfs_sha256'},'unexpected image observation fields');raw=canon(q);load('daily-site-observe.py')['qualification'](raw)
    return raw, c, {'observation':sha(oraw),'image':sha(iraw),'ci':sha(craw),'compiled':sha(efraw),'baseline':o['baseline_catalog_sha256'],'archive_sha256':i['archive_sha256'],'archive_stamp':archstamp}

# Read-only site observer is serialized to reviewed Python source on the owner's existing trusted SSH route.
def quota_failure(raw):
    for line in raw.splitlines()[:8]:
        if re.fullmatch(rb'GFCTL_QUOTA_HOLD [A-Za-z0-9_]{1,64} retry_after_s=[0-9]{1,4}',line):
            raise ValueError(line.decode('ascii')+'; inspect exact recorded intent before retry')

def remote_source(host,call,source='daily-site-observe.py'):
    need(type(host) is str and re.fullmatch(r'(?:root@)?[A-Za-z0-9][A-Za-z0-9._-]{0,253}',host),'use the already verified root SSH alias/hostname, no ad-hoc flags')
    if os.name=='nt':
        import ctypes
        b=ctypes.create_unicode_buffer(32768);n=ctypes.windll.kernel32.GetSystemDirectoryW(b,len(b));need(0<n<len(b),'System OpenSSH required');exe=str(Path(b.value)/'OpenSSH'/'ssh.exe')
    else:exe='/usr/bin/ssh'
    payload=dependency(source)+b'\n'+call+b'\n'
    cmd=[exe,'-T','-o','StrictHostKeyChecking=yes','-o','ForwardAgent=no','-o','ClearAllForwardings=yes','-o','PermitLocalCommand=no','-o','BatchMode=yes','-o','ControlMaster=no','-o','ControlPath=none','-o','ProxyCommand=none','-o','ProxyJump=none','-o','CanonicalizeHostname=no','-o','RequestTTY=no','-o','ConnectTimeout=10','--',host,'/usr/bin/python3 -I -S -B -']
    r=subprocess.run(cmd,input=payload,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=145)
    if r.returncode:quota_failure(r.stdout[:4096])
    need(r.returncode==0 and 0<len(r.stdout)<=16384,'read-only trusted site observer refused or unavailable');return r.stdout

def make_profile(qraw,obsraw,machine,run,now):
    q=load('daily-site-observe.py')['qualification'](qraw);d=obj(obsraw)
    names=('volume_inode','database_inode','marker_inode','generation_file_inode','volume_file_inode')
    required=set('kind scope before target machine_sha256 boot owner generation review volume before_schema before_history volume_uid stamp_sha256 qualification_sha256 ledger_sha256 workload_sha256 ingress_sha256 observed_utc ci'.split())|set(names)
    need(set(d)==required and d['kind']=='gf3-daily-site-observation/1' and d['scope']=='read-only-existing-idle-v2;canonical-push;stock-observation' and hx(machine) and d['machine_sha256']==machine and d['owner']=='v2' and d['volume']=='gf3-data' and pos(d['generation']) and type(d['volume_uid']) is int and 0<=d['volume_uid']<2**32 and all(hx(d[k]) for k in ('review','stamp_sha256','ledger_sha256','ingress_sha256','workload_sha256')) and type(d['boot']) is str and re.fullmatch(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}',d['boot']) and d['boot'].replace('-','')!='0'*32,'site identity, owner or observation not admitted')
    need(all(type(d[k]) is list and len(d[k])==2 and all(pos(x) for x in d[k]) for k in names) and d['qualification_sha256']==sha(qraw) and all(d[k]==q[k] for k in ('before','target','before_schema','before_history')) and type(d['observed_utc']) is int and 0<=now-d['observed_utc']<=MAX_AGE and type(run) is dict and set(run)=={'run','attempt'} and all(pos(x) for x in run.values()) and type(d['ci']) is dict and set(d['ci'])==set(run) and all(type(d['ci'][k]) is int and d['ci'][k]==v for k,v in run.items()),'site proof changed, expired or is not bound to exact current CI/qualification')
    profile={'kind':SNS+'/1','scope':'existing-gf3-data;two-readonly-binds;normal-verify-only',**{k:d[k] for k in ('machine_sha256','boot','owner','generation','review','before','target','volume','before_schema','before_history','stamp_sha256','qualification_sha256','volume_uid',*names)},**{k:q[k] for k in ('expected_schema','expected_history')},'issued':now,'expires':now+1800}
    return canon(profile)


def remote_observation(host,qraw,qsig):
    return remote_source(host,b'main('+repr(qraw).encode('ascii')+b','+repr(qsig).encode('ascii')+b')')

def remote_incumbent(host,before,target):
    need(hx(before,40) and hx(target,40),'invalid exact release subjects')
    return remote_source(host,b'main_incumbent('+repr(before).encode('ascii')+b','+repr(target).encode('ascii')+b')')

def validate_incumbent(raw,q,machine,run,now):
    d=obj(raw);keys=set('kind scope owner before target machine_sha256 boot generation review before_schema before_history workload_sha256 ingress_sha256 ledger_sha256 ci observed_utc'.split())
    need(set(d)==keys and d['kind']=='gf3-daily-site-incumbent/1' and d['scope']=='read-only-before-publisher-consent' and d['owner']=='v2' and hx(machine) and d['machine_sha256']==machine and pos(d['generation']) and all(d[k]==q[k] for k in ('before','target','before_schema','before_history')) and all(hx(d[k]) for k in ('review','workload_sha256','ingress_sha256','ledger_sha256')) and type(d['boot']) is str and re.fullmatch(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}',d['boot']) and d['boot'].replace('-','')!='0'*32 and type(d['ci']) is dict and set(d['ci'])==set(run) and all(type(d['ci'][k]) is int and d['ci'][k]==v for k,v in run.items()) and type(d['observed_utc']) is int and 0<=now-d['observed_utc']<=MAX_AGE,'live incumbent mismatch/observation expired before publisher consent')
    return {k:v for k,v in d.items() if k!='observed_utc'}

def unchanged_evidence(a,stamp_):
    e=Path(a.evidence);need(all(sha(data(e/n,16<<20))==stamp_[k] for n,k in [('publisher-observation.json','observation'),('image.json','image'),('canonical-ci.json','ci'),('compiled-catalog.json','compiled')]) and stamp((e/'image.oci.tar').lstat())==stamp_['archive_stamp'],'publisher evidence changed during consent; repeat qualification')
    if stamp_['baseline'] is not None:need(sha(data(Path(a.previous_catalog) if a.previous_catalog else e/'baseline-compiled-catalog.json',16<<20))==stamp_['baseline'],'prior actual compiled catalog changed')

def make_publisher_receipt(qraw,meta,ci_doc,machine,fingerprint):
    q=load('daily-site-observe.py')['qualification'](qraw);need(hx(machine) and type(fingerprint) is str and re.fullmatch(r'SHA256:[A-Za-z0-9+/]{43}',fingerprint) and ci_doc.get('target')==q['target'] and all(hx(meta[k]) for k in ('observation','image','ci','archive_sha256')),'unbound publisher receipt inputs')
    if ci_doc.get('scope')=='isolated-lab':
        need(ci_doc.get('canonical_push_verified') is False and set(ci_doc)=={'kind','scope','target','canonical_push_verified'},'LAB must not claim canonical push');scope='isolated-lab;not-production';run={'run':None,'attempt':None}
    else:
        need(ci_doc.get('scope')=='publisher-canonical' and ci_doc.get('canonical_push_verified') is True and pos(ci_doc.get('run_id')) and pos(ci_doc.get('attempt')),'unverified canonical publication statement');scope='owner-local-qualification-only;not-install-or-deploy';run={'run':ci_doc['run_id'],'attempt':ci_doc['attempt']}
    return canon({'kind':'gf3-daily-publisher-signing-receipt/1','qualification_sha256':sha(qraw),'observation_sha256':meta['observation'],'image_json_sha256':meta['image'],'canonical_ci_sha256':meta['ci'],'archive_sha256':meta['archive_sha256'],'ci':run,'role_fingerprint':fingerprint,'site_machine_sha256':machine,'scope':scope})

def publisher(a):
    terminal();h,pub,fingerprint=roles(a.keys);raw,c,evidence=derive_qualification(a.evidence,a.observation_sha256,previous_catalog=a.previous_catalog);q=obj(raw);run={'run':c['run_id'],'attempt':c['attempt']};need(ci(q['target'])==run,'publisher CI differs from current canonical push')
    incumbent1=remote_incumbent(a.host,q['before'],q['target']);binding=validate_incumbent(incumbent1,q,a.machine_sha256,run,int(time.time()))
    print('Independent build-once evidence SHA256:',evidence['observation'],'canonical CI:',run,'actual incumbent machine SHA256:',a.machine_sha256)
    prompt('publisher',q['target'],raw,fingerprint['publisher'])
    def recheck():
        unchanged_evidence(a,evidence);need(ci(q['target'])==run and validate_incumbent(remote_incumbent(a.host,q['before'],q['target']),q,a.machine_sha256,run,int(time.time()))==binding,'source, canonical CI or owner generation changed')
    recheck();sig=sign(h,pub['publisher'],QWHO,QNS,raw,a.owner_key_file);recheck();rr=make_publisher_receipt(raw,evidence,c,a.machine_sha256,fingerprint['publisher']);rs=sign(h,pub['publisher'],QWHO,RECEIPT_NS,rr,a.owner_key_file);recheck();output(a.out,'qualification',raw,sig,{'publisher-signing-receipt.json':rr,'publisher-signing-receipt.json.sig':rs});print('Qualified exact publication only; no server write or deployment.')

def profile(a):
    terminal();h,pub,fingerprint=roles(a.keys);f=Path(a.qualification);raw=data(f/'qualification.json',16384);sig=data(f/'qualification.json.sig',8192);q=load('daily-site-observe.py')['qualification'](raw)
    check_sig(h['kg'](),pub['publisher'],QWHO,QNS,raw,sig);rr=data(f/'publisher-signing-receipt.json',8192);rs=data(f/'publisher-signing-receipt.json.sig',8192);check_sig(h['kg'](),pub['publisher'],QWHO,RECEIPT_NS,rr,rs);r=obj(rr);run=ci(q['target'])
    need(r['kind']=='gf3-daily-publisher-signing-receipt/1' and r['qualification_sha256']==sha(raw) and r['role_fingerprint']==fingerprint['publisher'] and r['ci']==run and r['site_machine_sha256']==a.machine_sha256 and all(hx(r[k]) for k in ('observation_sha256','image_json_sha256','canonical_ci_sha256','archive_sha256')),'missing exact reviewed publisher signing receipt/current CI')
    report=remote_observation(a.host,raw,sig);t=int(time.time());grant=make_profile(raw,report,a.machine_sha256,run,t);initial={k:v for k,v in obj(report).items() if k!='observed_utc'}
    print('Read-only stock site observation SHA256',sha(report),'canonical CI',run)
    prompt('site',q['target'],grant,fingerprint['site'])
    def recheck():
        seen=remote_observation(a.host,raw,sig);now=int(time.time());need(now<t+MAX_AGE and ci(q['target'])==run and data(f/'qualification.json',16384)==raw and data(f/'qualification.json.sig',8192)==sig and data(f/'publisher-signing-receipt.json',8192)==rr and data(f/'publisher-signing-receipt.json.sig',8192)==rs and {k:v for k,v in obj(seen).items() if k!='observed_utc'}==initial,'site/CI/qualification changed or consent exceeded freshness window')
        make_profile(raw,seen,a.machine_sha256,run,now)
    recheck();ss=sign(h,pub['site'],SWHO,SNS,grant,a.owner_key_file);recheck();output(a.out,'profile',grant,ss,{'qualification.json':raw,'qualification.json.sig':sig,'site-observation.json':report,'publisher-signing-receipt.json':rr,'publisher-signing-receipt.json.sig':rs});print('Exact signed local site and publisher documents ready. No install or deployment performed.')


STAGE_WHO='gf3-daily-site-stage-approval';STAGE_NS='gf3-single-host-daily-site-stage-v1';STAGE_FILES=('qualification.json','qualification.json.sig','profile.json','profile.json.sig');RECEIPT_FILES=('publisher-signing-receipt.json','publisher-signing-receipt.json.sig')

def stage_remote(host,mode,rows,extras,approval=None,sig=None):
    need(mode in ('plan','apply','status'),'unexpected stage mode');payload=repr((mode,rows,extras,approval,sig,dependency('daily-site-observe.py'))).encode('ascii')
    return remote_source(host,b'main(*'+payload+b')',source='daily-stage-admission.py')

def owner_record(path,doc):
    """Durably create a NEW owner-side evidence file; never replace an existing result."""
    raw=canon(doc);out=Path(path);tmp=out
    if os.name=='nt':
        import secrets
        tmp=out.with_name('.'+out.name+'.'+secrets.token_hex(12)+'.pending')
    with os.fdopen(os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_BINARY',0),0o600),'wb') as f:
        f.write(raw);f.flush();os.fsync(f.fileno())
    if os.name=='nt':
        import ctypes
        from ctypes import wintypes as w
        k=ctypes.WinDLL('kernel32.dll',use_last_error=True,winmode=0x800)
        k.MoveFileExW.argtypes=[w.LPCWSTR,w.LPCWSTR,w.DWORD];k.MoveFileExW.restype=w.BOOL
        # Same-directory, no MOVEFILE_REPLACE_EXISTING; leave the intent inert on any ambiguity.
        if not k.MoveFileExW(str(tmp.absolute()),str(out.absolute()),0x8):
            raise OSError('owner evidence publication not confirmed; inspect existing intent, no replay')
    else:
        fd=os.open(out.parent,os.O_DIRECTORY|os.O_RDONLY)
        try:os.fsync(fd)
        finally:os.close(fd)

def effect_intent(a,kind,target,proof):
    # Before each outward effect persist its exact subject. Never auto-replay after interruption.
    base=getattr(a,'journal',None)
    if base is None:return
    need(hx(target,40) and hx(proof,32 if kind=='stage' else 64),'unknown recovery identity')
    owner_record(base/('intent-'+kind+'.json'),{'kind':kind,'target':target,'identity':proof,'state':'intent-not-a-receipt'})
    print('READBACK ONLY after interruption:',kind,target,proof,flush=True)

def stage_local(a):
    terminal();h,pub,finger=roles(a.keys,stage=True);p=Path(a.profile);rows={n:data(p/n,8192 if n.endswith('.sig') else 16384) for n in STAGE_FILES};extras={n:data(p/n,8192) for n in RECEIPT_FILES};qraw=rows['qualification.json'];q=load('daily-site-observe.py')['qualification'](qraw);prof=obj(rows['profile.json']);rr=obj(extras[RECEIPT_FILES[0]])
    check_sig(h['kg'](),pub['publisher'],QWHO,QNS,qraw,rows['qualification.json.sig']);check_sig(h['kg'](),pub['site'],SWHO,SNS,rows['profile.json'],rows['profile.json.sig']);check_sig(h['kg'](),pub['publisher'],QWHO,RECEIPT_NS,extras[RECEIPT_FILES[0]],extras[RECEIPT_FILES[1]])
    run=ci(q['target']);need(rr['ci']==run and rr['qualification_sha256']==sha(qraw) and rr['site_machine_sha256']==prof['machine_sha256']==a.machine_sha256 and rr['role_fingerprint']==finger['publisher'] and prof['qualification_sha256']==sha(qraw),'stage subjects differ from signed current publisher/site pair')
    raw=stage_remote(a.host,'plan',rows,extras);d=obj(raw);now=int(time.time());keys=set('kind scope request issued expires machine_sha256 boot owner generation review before target ci ledger_sha256 workload_sha256 ingress_sha256 startup_root_inode prior next publisher_receipt'.split())
    need(set(d)==keys and d['kind']==STAGE_NS+'/1' and d['scope']=='stage-four-startup-documents-only;no-deploy' and hx(d['request'],32) and d['ci']==run and type(d['ci']) is dict and all(type(d['ci'][k]) is int for k in ('run','attempt')) and all(d[k]==prof[k] for k in ('before','target','machine_sha256','boot','owner','generation','review')) and type(d['issued']) is type(d['expires']) is int and 0<d['issued']<=now<d['expires']<=d['issued']+300 and type(d['startup_root_inode']) is list and len(d['startup_root_inode'])==2 and all(pos(x) for x in d['startup_root_inode']) and all(hx(d[k]) for k in ('ledger_sha256','workload_sha256','ingress_sha256')) and type(d['prior']) is dict and set(d['prior']) in (set(),set(STAGE_FILES)) and all(hx(v) for v in d['prior'].values()) and d['next']=={n:sha(b) for n,b in rows.items()} and d['publisher_receipt']=={n:sha(b) for n,b in extras.items()},'unrecognized, changed or overly broad stage plan')
    print('Stage ONLY the four explicitly shown signed startup admission files on this trusted host. No deploy/container restart.')
    prompt('approval-stage',q['target'],raw,finger['approval']);need(ci(q['target'])==run and int(time.time())<d['expires'],'current CI or stage consent changed')
    for n,b in {**rows,**extras}.items():need(data(p/n,16384)==b,'local exact signed input changed during consent')
    sig=sign(h,pub['approval'],STAGE_WHO,STAGE_NS,raw,a.owner_key_file);need(int(time.time())<d['expires'],'approval expired; no stage')
    if getattr(a,'journal',None) is not None:
        # Preserve the reviewed plan *before* apply: a lost ACK must never cause a second apply.
        owner_record(Path(a.journal)/'stage-issued.json',d)
    effect_intent(a,'stage',q['target'],d['request'])
    result=obj(stage_remote(a.host,'apply',rows,extras,raw,sig));need(result=={'kind':'gf3-daily-stage-result/1','request':d['request'],'approval_sha256':sha(raw),'target':q['target'],'installed_pair':d['next'],'deployment_performed':False,'installation_grants_other_than_profile':False},'unconfirmed stage effect; inspect protected remote receipt, do not replay')
    readback=obj(stage_remote(a.host,'status',rows,extras,d['request']));need(readback.get('kind')=='gf3-daily-stage-status/1' and readback.get('request')==d['request'] and readback.get('target')==q['target'] and readback.get('state')=='EXACT_COMPLETED_CURRENT_PAIR' and readback.get('ready') is True and readback.get('pending') is False and readback.get('completed_receipt') is True and readback.get('pair')=='exact-new' and readback.get('deployment_performed') is False,'no exact completed stage receipt/readback; no TUI guidance; inspect pending')
    if a.out:
        out=Path(a.out).absolute();need(not os.path.lexists(out) and out.parent.is_dir(),'use new local receipt directory');out.mkdir(mode=0o700)
        for n,b in [('stage-approval.json',raw),('stage-approval.json.sig',sig),('stage-result.json',canon(result)),('stage-status.json',canon(readback))]:
            with os.fdopen(os.open(out/n,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'wb') as f:f.write(b);f.flush();os.fsync(f.fileno())
    print('Verified exact startup pair staged; no deploy. Continue the separate installed TUI [11] review/confirmation.')
    return result


IMPORT_WHO='gf3-publisher-import-approval';IMPORT_NS='gf3-single-host-publisher-import-v1'
FIXED_SITE_TOOL='/usr/local/libexec/gf3-publisher-import'

# Future owner-approved direct transport to independently installed protected support; never an auto-bootstrap.
def ssh_command(host,remote):
    need(type(host) is str and re.fullmatch(r'(?:root@)?[A-Za-z0-9][A-Za-z0-9._-]{0,253}',host),'use previously verified direct root SSH target')
    if os.name=='nt':
        import ctypes
        b=ctypes.create_unicode_buffer(32768);n=ctypes.windll.kernel32.GetSystemDirectoryW(b,len(b));need(0<n<len(b),'System OpenSSH required');exe=str(Path(b.value)/'OpenSSH'/'ssh.exe')
    else:exe='/usr/bin/ssh'
    return [exe,'-T','-o','StrictHostKeyChecking=yes','-o','ForwardAgent=no','-o','ClearAllForwardings=yes','-o','PermitLocalCommand=no','-o','BatchMode=yes','-o','ControlMaster=no','-o','ControlPath=none','-o','ProxyCommand=none','-o','ProxyJump=none','-o','CanonicalizeHostname=no','-o','RequestTTY=no','-o','ConnectTimeout=10','-o','ServerAliveInterval=20','-o','ServerAliveCountMax=3','--',host,remote]

def importer_readback(host,kind,target,proof):
    need(kind in ('import','transfer') and hx(target,40) and hx(proof),'wrong readback identity')
    cmd=f'/usr/bin/python3 -I -S -B {FIXED_SITE_TOOL}/daily-inbox-receive.py readback --effect {kind} --target {target} --identity {proof}'
    p=subprocess.run(ssh_command(host,cmd),stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=420)
    need(p.returncode==0 and 0<len(p.stdout)<4096,'no protected readback')
    r=obj(p.stdout)
    accepted={'HOLD_INCOMPLETE_INBOX','HOLD_NO_INBOX_EVIDENCE','HOLD_DIFFERENT_INBOX','EXACT_INBOX_BYTES_NOT_AUTHORITY'} if kind=='transfer' else {'HOLD_INCOMPLETE_INBOX','HOLD_NO_INBOX_EVIDENCE','HOLD_NO_COMPLETE_IMPORT_APPROVAL','HOLD_DIFFERENT_APPROVAL','HOLD_EXACT_IMAGE_NOT_OBSERVED','EXACT_IMAGE_PRESENT_NOT_TERMINAL_RECEIPT'}
    need(set(r)=={'kind','effect','target','identity','authorization','state'} and r['kind']=='gf3-daily-effect-readback/1' and (r['effect'],r['target'],r['identity'])==(kind,target,proof) and r['authorization'] is False and r['state'] in accepted,'unexpected readback')
    return r['state']

def importer_remote(host,mode,target,extra=None,data_=None):
    need(hx(target,40) and mode in ('plan','apply','receive-approval'),'unsupported fixed publisher import operation')
    if mode=='receive-approval':
        need(extra is None and type(data_) is bytes and 0<len(data_)<=100000,'bounded approved import envelope required');remote=f'/usr/bin/python3 -I -S -B {FIXED_SITE_TOOL}/daily-inbox-receive.py receive-approval --target {target}'
    else:
        need(data_ is None and (extra is None if mode=='plan' else hx(extra)),'exact import plan digest required');remote=f'/usr/bin/python3 -I -S -B {FIXED_SITE_TOOL}/site_image_import.py {mode} --target {target}'+(f' --confirm {extra}' if mode=='apply' else '')
    p=subprocess.run(ssh_command(host,remote),input=data_,stdin=subprocess.DEVNULL if data_ is None else None,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=420)
    if p.returncode:quota_failure(p.stdout[:4096])
    need(p.returncode==0 and 0<len(p.stdout)<=65536,'fixed installed importer refused/unavailable; inspect existing inbox before retry')
    # Existing importer prints exact canonical JSON with one trailing LF.
    return obj(p.stdout)

def artifact_roster(evidence,qualification,previous=None):
    e=Path(evidence);q=Path(qualification);required=('image.oci.tar','image.json','installed-oci-manifest.json','installed-oci-config.json','canonical-ci.json','publisher-observation.json','compiled-catalog.json');paths={n:e/n for n in required}
    for n in ('qualification.json','qualification.json.sig','publisher-signing-receipt.json','publisher-signing-receipt.json.sig'):paths[n]=q/n
    o=obj(data(e/'publisher-observation.json',16<<20));old=o.get('baseline_catalog_sha256')
    if old is not None:paths['baseline-compiled-catalog.json']=Path(previous) if previous else e/'baseline-compiled-catalog.json'
    image=obj(data(e/'image.json',1<<20));r=obj(data(q/'publisher-signing-receipt.json',8192));rows={};stamps={}
    for n,p in paths.items():
        s=p.lstat();need(stat.S_ISREG(s.st_mode) and not p.is_symlink() and 0<s.st_size<=((20<<30) if n=='image.oci.tar' else 16<<20),'unexpected transfer input');h=hashlib.sha256();count=0
        with p.open('rb') as f:
            need(stamp(s)==stamp(os.fstat(f.fileno())),'input identity changed')
            for b in iter(lambda:f.read(1<<20),b''):count+=len(b);h.update(b);need(count<=s.st_size,'input size changed')
            need(stamp(s)==stamp(os.fstat(f.fileno())) and count==s.st_size,'input changed while reading')
        need(stamp(s)==stamp(p.lstat()),'artifact changed while hashing');rows[n]={'bytes':count,'sha256':h.hexdigest()};stamps[n]=stamp(s)
    need(rows['image.oci.tar']=={'bytes':image['archive_bytes'],'sha256':image['archive_sha256']} and rows['image.oci.tar']['sha256']==r['archive_sha256'] and rows['image.json']['sha256']==r['image_json_sha256'] and rows['publisher-observation.json']['sha256']==r['observation_sha256'] and rows['qualification.json']['sha256']==r['qualification_sha256'] and rows['canonical-ci.json']['sha256']==r['canonical_ci_sha256'] and rows['compiled-catalog.json']['sha256']==o['compiled_sha256'] and (old is None or rows['baseline-compiled-catalog.json']['sha256']==old),'transfer files not exact signed publisher materials')
    return paths,stamps,canon({'kind':'gf3-publisher-incoming-manifest/1','target':image['target'],'files':rows})

def transfer_remote(host,target,paths,stamps,manifest):
    import io,tarfile,threading
    need(hx(target,40) and obj(manifest)['target']==target,'wrong transfer target');r=obj(manifest)['files'];pin=sha(manifest);remote=f'/usr/bin/python3 -I -S -B {FIXED_SITE_TOOL}/daily-inbox-receive.py receive --target {target} --manifest-sha256 {pin}'
    class Checked:
        def __init__(self,f,expected):self.f=f;self.expected=expected;self.h=hashlib.sha256();self.n=0
        def read(self,n):
            b=self.f.read(n);self.h.update(b);self.n+=len(b);return b
        def verify(self):need(self.n==self.expected['bytes'] and self.h.hexdigest()==self.expected['sha256'],'source changed during exact delivery')
    proc=subprocess.Popen(ssh_command(host,remote),stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
    done=threading.Event()
    def watchdog():
        if not done.wait(3600):proc.kill()
    t=threading.Thread(target=watchdog,daemon=True);t.start()
    try:
        with tarfile.open(fileobj=proc.stdin,mode='w|',format=tarfile.USTAR_FORMAT) as ar:
            i=tarfile.TarInfo('delivery-manifest.json');i.size=len(manifest);i.mode=0o600;ar.addfile(i,io.BytesIO(manifest))
            for n,p in paths.items():
                i=tarfile.TarInfo(n);i.size=r[n]['bytes'];i.mode=0o600;need(stamp(p.lstat())==stamps[n],'source changed before transport')
                with p.open('rb') as f:
                    need(stamp(os.fstat(f.fileno()))==stamps[n],'source identity changed');x=Checked(f,r[n]);ar.addfile(i,x);x.verify();need(stamp(os.fstat(f.fileno()))==stamps[n]==stamp(p.lstat()),'source changed')
        proc.stdin.close();raw=proc.stdout.read(65537);rc=proc.wait(timeout=420)
        if rc:quota_failure(raw[:4096])
        need(rc==0 and 0<len(raw)<=65536,'transfer not confirmed; inspect existing/incomplete inbox; no replay');return obj(raw)
    except BrokenPipeError:
        raw=proc.stdout.read(4096);quota_failure(raw)
        raise ValueError('transfer interrupted; inspect exact immutable intake, no automatic retry') from None
    finally:
        done.set()
        if proc.poll() is None:proc.kill();proc.wait()
        if proc.stdin and not proc.stdin.closed:
            try:proc.stdin.close()
            except BrokenPipeError:pass
        if proc.stdout:proc.stdout.close()

def import_release(a,qualification):
    import base64
    h,pub,finger=roles(a.keys,stage=True);qdir=Path(qualification);qraw=data(qdir/'qualification.json',16384);q=load('daily-site-observe.py')['qualification'](qraw);qsig=data(qdir/'qualification.json.sig',8192);rrraw=data(qdir/'publisher-signing-receipt.json',8192);rrsig=data(qdir/'publisher-signing-receipt.json.sig',8192);rr=obj(rrraw)
    check_sig(h['kg'](),pub['publisher'],QWHO,QNS,qraw,qsig);check_sig(h['kg'](),pub['publisher'],QWHO,RECEIPT_NS,rrraw,rrsig);run=ci(q['target'])
    need(q['id_semantics']=='descriptor-platform-id' and q['release_image_id']==q['platform_digest'],'narrow site importer requires actual OCI descriptor-platform identity; no automatic tag workaround')
    need(rr['ci']==run and rr['site_machine_sha256']==a.machine_sha256 and rr['qualification_sha256']==sha(qraw),'publication consent is not current')
    paths,stamps,manifest=artifact_roster(a.evidence,qualification,a.previous_catalog)
    print('Transfer exact verified publisher bytes to NEW root-private inbox; no image import/deploy yet. Target',q['target'],'archive bytes',obj(manifest)['files']['image.oci.tar']['bytes'],'manifest SHA256',sha(manifest))
    confirm_label('transfer',q['target'],transfer=True)
    need(ci(q['target'])==run,'canonical CI changed before transfer');effect_intent(a,'transfer',q['target'],sha(manifest));result=transfer_remote(a.host,q['target'],paths,stamps,manifest)
    need(result=={'kind':'gf3-publisher-incoming-received/1','target':q['target'],'manifest_sha256':sha(manifest),'machine_sha256':a.machine_sha256,'archive_sha256':rr['archive_sha256'],'files':len(paths),'imported':False,'deploy_authorized':False},'unconfirmed private transfer; inspect inbox')
    plan=importer_remote(a.host,'plan',q['target']);need(set(plan)=={'kind','scope','subject','issued','expires'} and plan['kind']=='gf3-publisher-image-import-plan/1' and plan['scope']=='owner-approved-immutable-image-placement-only;no-deploy' and type(plan['issued']) is type(plan['expires']) is int and 0<plan['issued']<=int(time.time())<plan['expires']<=plan['issued']+300,'unrecognized or expired image import plan')
    sub=plan['subject'];keys=set('machine_sha256 boot generation review ledger_sha256 ingress_sha256 workload_sha256 before target release_tree docker_inventory_sha256 docker_socket_inode image_present canonical_ci publisher'.split());material=sub.get('publisher',{});image=obj(data(Path(a.evidence)/'image.json',1<<20));allowed=sorted(['gf3-publisher-local:'+q['target'],'docker.io/library/gf3-publisher-local:'+q['target']]);expected={'publisher_receipt_sha256':sha(rrraw),'qualification_sha256':sha(qraw),'observation_sha256':rr['observation_sha256'],'image_json_sha256':rr['image_json_sha256'],'canonical_ci_sha256':rr['canonical_ci_sha256'],'archive_sha256':rr['archive_sha256'],'archive_bytes':image['archive_bytes'],'possible_local_refs':allowed}
    need(set(sub)==keys and sub['machine_sha256']==a.machine_sha256 and all(sub[k]==q[k] for k in ('before','target','release_tree')) and sub['canonical_ci']==run and type(sub['canonical_ci']) is dict and all(type(sub['canonical_ci'][k]) is int for k in run) and material==expected and type(sub['image_present']) is bool and pos(sub['generation']) and all(hx(sub[k]) for k in ('review','ledger_sha256','ingress_sha256','workload_sha256','docker_inventory_sha256')) and type(sub['docker_socket_inode']) is list and len(sub['docker_socket_inode'])==2 and all(pos(x) for x in sub['docker_socket_inode']) and type(sub['boot']) is str and re.fullmatch(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}',sub['boot']),'site import subject differs from authenticated exact release')
    raw=canon(plan);prompt('approval-import',q['target'],raw,finger['approval']);need(ci(q['target'])==run and int(time.time())<plan['expires'],'import consent or CI expired');sig=sign(h,pub['approval'],IMPORT_WHO,IMPORT_NS,raw,a.owner_key_file)
    wrapped=canon({'approval':base64.b64encode(raw).decode('ascii'),'sig':base64.b64encode(sig).decode('ascii')});effect_intent(a,'import',q['target'],sha(raw));receipt=importer_remote(a.host,'receive-approval',q['target'],data_=wrapped)
    need(receipt=={'kind':'gf3-publisher-import-approval-received/1','target':q['target'],'approval_sha256':sha(raw),'imported':False,'deploy_authorized':False},'site import approval placement unconfirmed');res=importer_remote(a.host,'apply',q['target'],sha(raw))
    need(res.get('kind')=='gf3-publisher-image-placement/1' and res.get('result') in ('already-exact','imported-exact') and res.get('scope')=='publisher-canonical' and res.get('target')==q['target'] and res.get('approval_sha256')==sha(raw) and res.get('archive_sha256')==rr['archive_sha256'] and res.get('image')=={k:q[k] for k in ('release_image_id','platform_digest','config_digest','id_semantics','rootfs_sha256')} and res.get('old_images_preserved') is res.get('runtime_inventory_unchanged') is True and res.get('owner')=='v2' and res.get('boot')==sub['boot'] and res.get('generation')==sub['generation'] and res.get('site_profile_required_after_import') is True and res.get('deploy_authorized') is False,'import/readback not confirmed; do not stage or deploy')
    print('Exact immutable OCI local identity verified; no deployment. Now fresh site role signing.');return res

def publisher_request(a):
    site=obj(data(a.site,8192),False);need(set(site)=={'host','machine_sha256'} and type(site['host']) is str and hx(site['machine_sha256']),'use independently verified stored site identity')
    # No signature, no Git mutation, no Docker action. The local commander decides to run this read-only request.
    ref=gh('git/ref/heads/PROD2',_entry=True);target=ref.get('object',{}).get('sha');need(ref.get('ref')=='refs/heads/PROD2' and ref.get('object',{}).get('type')=='commit' and hx(target,40),'unknown exact canonical target');run=ci(target)
    raw=remote_source(site['host'],b'main_incumbent(None,'+repr(target).encode('ascii')+b')');v=obj(raw)
    subject={k:v[k] for k in ('before','target','before_schema','before_history')};need(hx(subject['before'],40) and hx(subject['target'],40) and subject['before']!=target==subject['target'] and all(hx(subject[k]) for k in ('before_schema','before_history')) and ci(target)==run,'invalid/incumbent changed');validate_incumbent(raw,subject,site['machine_sha256'],run,int(time.time()))
    p=Path(a.out).absolute();need(not os.path.lexists(p) and p.parent.is_dir(),'use new private owner request file');
    with os.fdopen(os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'wb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
    print('Observed exact canonical candidate and actual incumbent for independent publisher. No signatures, transfer, import or deploy. Request SHA256',sha(raw))

def prepare_release(a):
    # This command starts only after actual publisher build/clean-import/normal-rehearsal evidence and one-time approved support placement.
    # Single local custodian, distinct purpose keys; split-custody transfer/import is not implemented. Never share/forward private keys.
    terminal();site=obj(data(a.site,8192),False);need(set(site)=={'host','machine_sha256'} and type(site['host']) is str and hx(site['machine_sha256']),'use independently verified stored SSH site identity');pin=data(a.observation_pin_file,256).decode('ascii').strip();need(hx(pin),'use exact digest file from authenticated verified publisher result')
    base=Path(a.out).absolute();need(not os.path.lexists(base) and base.parent.is_dir(),'new local review output directory required');base.mkdir(mode=0o700)
    common={'journal':base,'host':site['host'],'machine_sha256':site['machine_sha256'],'keys':a.keys,'evidence':a.evidence,'observation_sha256':pin,'previous_catalog':a.previous_catalog}
    pubdir=base/'publisher';sitedir=base/'site';stageout=base/'stage'
    # For unified entry only: record a positive, subject-bound statement on *ordinary exit before
    # any outbound effect*. Absence of an intent after process death is not a no-effect receipt.
    active=getattr(a,'active_observation',None)
    observed=None if active is None else data(active,16384)
    if observed is not None:
        req=obj(observed);need(req.get('kind')=='gf3-daily-site-incumbent/1' and req.get('machine_sha256')==site['machine_sha256'] and
              hx(req.get('target'),40) and hx(req.get('before'),40) and Path(active).absolute()==base.parent.parent.parent/'active-admission.json' and
              base.parent.name==req['target'],'wrong active observation for admission journal')
    try:
        if os.name!="nt":
            fd=os.open(base.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            try:os.fsync(fd)  # publish the new journal directory before any outward operation
            finally:os.close(fd)
        return perform(common,base,pubdir,sitedir,stageout,a)
    except (ValueError,OSError,RuntimeError,KeyError,AttributeError,TypeError,subprocess.SubprocessError,EOFError,KeyboardInterrupt):
        if observed is not None and not any(os.path.lexists(base/('intent-'+kind+'.json')) for kind in ('transfer','import','stage')) and not os.path.lexists(base/'image-import-result.json'):
            need(data(active,16384)==observed,'active subject changed; no no-transfer proof')
            owner_record(base/'no-transfer-exit.json',{'kind':'gf3-owner-no-transfer-exit/1','subject_sha256':sha(observed),
              'target':req['target'],'machine_sha256':site['machine_sha256'],'any_outward_effect':False})
        # One read-only reconciliation, never repeat a transfer/import/stage. A dead SSH path may remain UNKNOWN.
        for kind in ('stage','import','transfer'):
            intent=base/('intent-'+kind+'.json')
            if not intent.exists():continue
            recorded=obj(data(intent,4096));target=recorded['target'];proof=recorded['identity'];state='HOLD_READBACK_UNAVAILABLE'
            try:
                if kind=='stage':
                    rows={n:data(sitedir/n,16384) for n in STAGE_FILES};extras={n:data(sitedir/n,8192) for n in RECEIPT_FILES}
                    rb=obj(stage_remote(common['host'],'status',rows,extras,proof));value=rb.get('state')
                    if rb.get('request')==proof and rb.get('target')==target and value in {'HOLD_PENDING_FULLY_WRITTEN','HOLD_PENDING_INSPECT','HOLD_MISSING_MATCHING_TERMINAL_RECEIPT','HOLD_LIVE_FACTS_CHANGED','EXACT_COMPLETED_CURRENT_PAIR'}:state=value
                else:state=importer_readback(common['host'],kind,target,proof)
            except Exception:pass
            path=base/'interrupted-readback.json'
            owner_record(path,{'effect':kind,'target':target,'identity':proof,'state':state,'replay_authorized':False})
            print('HOLD; readback only, no automatic retry:',state,kind,target,proof,flush=True)
            break
        raise

def perform(common,base,pubdir,sitedir,stageout,a):
    from types import SimpleNamespace
    publisher(SimpleNamespace(**common,out=pubdir,owner_key_file=a.publisher_key_file))
    receipt=import_release(SimpleNamespace(**common,owner_key_file=a.approval_key_file),pubdir)
    with (base/'image-import-result.json').open('xb') as f:f.write(canon(receipt))
    profile(SimpleNamespace(**common,qualification=pubdir,out=sitedir,owner_key_file=a.site_key_file))
    stage_local(SimpleNamespace(**common,profile=sitedir,out=stageout,owner_key_file=a.approval_key_file))

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__,allow_abbrev=False);sub=parser.add_subparsers(dest='operation',required=True)
    for verb in ('publisher','profile','stage','stage-status'):
        p=sub.add_parser(verb,allow_abbrev=False);p.add_argument('--host',required=True,help=('previously verified root SSH target; explicit staging only after approval' if verb=='stage' else 'previously verified direct root SSH target (read-only connection)'));p.add_argument('--machine-sha256',required=True,help='independently enrolled managed machine identity from genuine preflight; use stored value, no raw machine-id');p.add_argument('--keys',required=True,help='owner-local .pub files and independently recorded role pins.json');p.add_argument('--out',required=(verb in ('publisher','profile')),help='new private local output directory');p.add_argument('--owner-key-file',help='dedicated owner-local key fallback; no key copy/reading by Python')
        if verb=='publisher':
            p.add_argument('--evidence',required=True);p.add_argument('--observation-sha256',required=True,help='exact verified digest from authenticated actual publisher run, not caller booleans');p.add_argument('--previous-catalog',help='exact raw independently observed prior compiled catalog if not in evidence bundle')
        elif verb=='profile':p.add_argument('--qualification',required=True,help='local output from publisher signing role, with receipt')
        else:p.add_argument('--profile',required=True,help='exact local output from site sign step, with receipt')
        if verb=='stage-status':p.add_argument('--request',help='exact stage request ID from reviewed approval, optional if pending')
    p=sub.add_parser('publisher-request',allow_abbrev=False);p.add_argument('--site',required=True,help='private previously verified site.json with host and machine_sha256');p.add_argument('--out',required=True,help='new private read-only source request file')
    p=sub.add_parser('prepare-release',allow_abbrev=False);p.add_argument('--active-observation',help='optional exact local unified request for durable no-transfer exit proof');p.add_argument('--operator-console',action='store_true',help='show exact target and confirm each effect separately by its own verb, without retyping the SHA');p.add_argument('--site',required=True,help='private previously verified site.json with host and machine_sha256');p.add_argument('--keys',required=True);p.add_argument('--evidence',required=True,help='actual authenticated publisher output directory');p.add_argument('--observation-pin-file',required=True,help='SHA256 receipt text from authenticated exact publisher result, no hand typing');p.add_argument('--previous-catalog');p.add_argument('--out',required=True);p.add_argument('--publisher-key-file');p.add_argument('--site-key-file');p.add_argument('--approval-key-file')
    p=parser.parse_args(argv)
    if p.operation=='prepare-release':
        token=OPERATOR_CONSOLE.set(p.operator_console)
        try:prepare_release(p)
        finally:OPERATOR_CONSOLE.reset(token)
    elif p.operation=='publisher-request':publisher_request(p)
    else:
        need(hx(p.machine_sha256),'use independently verified machine digest')
        if p.operation=='stage-status':
            h,pub,_=roles(p.keys,stage=True);f=Path(p.profile);rows={n:data(f/n,16384) for n in STAGE_FILES};extras={n:data(f/n,8192) for n in RECEIPT_FILES};q=obj(rows['qualification.json']);site=obj(rows['profile.json']);need(site['machine_sha256']==p.machine_sha256 and (p.request is None or hx(p.request,32)),'status subject differs');check_sig(h['kg'](),pub['publisher'],QWHO,QNS,rows['qualification.json'],rows['qualification.json.sig']);check_sig(h['kg'](),pub['site'],SWHO,SNS,rows['profile.json'],rows['profile.json.sig']);r=obj(stage_remote(p.host,'status',rows,extras,p.request));need(r.get('kind')=='gf3-daily-stage-status/1','unknown stage status');print(json.dumps(r,sort_keys=True));return
        {'publisher':publisher,'profile':profile,'stage':stage_local}[p.operation](p)

if __name__=='__main__':
    try:main()
    except CanceledBeforeTransfer:
        print('CANCELED_BEFORE_FIRST_TRANSFER; no remote effect',file=sys.stderr);raise SystemExit(4)
    except (ValueError,OSError,RuntimeError,KeyError,AttributeError,TypeError,subprocess.SubprocessError,EOFError) as e:
        print('STOP:',str(e) if type(e) is ValueError or re.fullmatch(r'GFCTL_QUOTA_HOLD [A-Za-z0-9_]{1,64} retry_after_s=[0-9]{1,4}',str(e)) else type(e).__name__,file=sys.stderr);raise SystemExit(2)
