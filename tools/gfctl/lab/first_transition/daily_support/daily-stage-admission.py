#!/usr/bin/env python3
"""Authorized narrow startup-pair staging. Existing stock locks and enrolled role signatures only; no Deploy."""
import contextlib,hashlib,json,os,re,secrets,stat,sys,time
from pathlib import Path

FILES=('qualification.json','qualification.json.sig','profile.json','profile.json.sig')
RCPT=('publisher-signing-receipt.json','publisher-signing-receipt.json.sig')
WHO='gf3-daily-site-stage-approval';NS='gf3-single-host-daily-site-stage-v1';KIND=NS+'/1'
PWHO='gf3-managed-startup-publisher';PNS='gf3-single-host-startup-qualification-v1';RNS='gf3-daily-publisher-receipt-v1'
SWHO='gf3-managed-startup-site';SNS='gf3-single-host-managed-startup-v1';KIND_PROFILE=SNS+'/1'

def need(ok,msg):
    if not ok:raise ValueError(msg)
def sha(b):return hashlib.sha256(b).hexdigest()
def hx(s,n=64):return type(s) is str and bool(re.fullmatch(r'[0-9a-f]{'+str(n)+'}',s)) and s!='0'*n
def canon(d):return (json.dumps(d,sort_keys=True,ensure_ascii=True,separators=(',',':'),allow_nan=False)+'\n').encode('ascii')
def pairs(rows):
    d=dict(rows);need(len(d)==len(rows),'duplicate field');return d
def obj(b):
    d=json.loads(b,object_pairs_hook=pairs);need(type(d) is dict and b==canon(d),'invalid canonical JSON');return d

def role_signature(ctrl,keyroot,uid,role,who,ns,raw,sig):
    materials={}
    for r in ('approval','publisher','site'):
        domain='stage-approval' if r=='approval' else r
        prefix=f'gf3-hook-{r} namespaces="gf3-same-host-managed-hooks-{domain}-v1" ssh-ed25519 '.encode('ascii');v=ctrl.sealed_read(keyroot/r,uid,512)
        need(v.startswith(prefix) and re.fullmatch(rb'[A-Za-z0-9+/]{68}\n',v[len(prefix):]),'unknown pre-enrolled role key');materials[r]=v[len(prefix):]
    need(len(set(materials.values()))==3,'site/publisher/approval roles must remain distinct')
    auth=(who+' namespaces="'+ns+'" ssh-ed25519 ').encode('ascii')+materials[role]
    ctrl._verify_purpose_signature(raw,sig,auth,who,ns)

def fingerprint(key):
    import base64
    s=key.split()[-1];return 'SHA256:'+base64.b64encode(hashlib.sha256(base64.b64decode(s,validate=True)).digest()).decode('ascii').rstrip('=')

def profile_shape(p,q,raw,*,fresh=False,now=None):
    nodes=('volume_inode','database_inode','marker_inode','generation_file_inode','volume_file_inode');fields=set('kind scope machine_sha256 boot owner generation review before target volume before_schema expected_schema before_history expected_history stamp_sha256 qualification_sha256 volume_uid issued expires'.split())|set(nodes)
    need(set(p)==fields and p['kind']==KIND_PROFILE and p['scope']=='existing-gf3-data;two-readonly-binds;normal-verify-only' and p['owner']=='v2' and p['volume']=='gf3-data' and p['qualification_sha256']==sha(raw) and all(p[k]==q[k] for k in ('before','target','before_schema','expected_schema','before_history','expected_history')) and all(hx(p[k]) for k in ('review','stamp_sha256','machine_sha256')) and type(p['generation']) is int and p['generation']>0 and type(p['volume_uid']) is int and 0<=p['volume_uid']<2**32 and all(type(p[k]) is list and len(p[k])==2 and all(type(x) is int and x>0 for x in p[k]) for k in nodes) and type(p['boot']) is str and re.fullmatch(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}',p['boot']) and p['boot'].replace('-','')!='0'*32 and type(p['issued']) is type(p['expires']) is int and 0<p['issued']<p['expires']<=p['issued']+86400,'invalid signed site profile')
    if fresh:need(p['issued']<=now<p['expires'],'expired site lease')

def validate_pair(observer,ctrl,control,rows,*,fresh):
    need(type(rows) is dict and set(rows)==set(FILES) and all(type(v) is bytes and 0<len(v)<=(8192 if k.endswith('.sig') else 16384) for k,v in rows.items()),'incomplete/oversized startup pair')
    u=control.uid;key=ctrl.STARTUP_KEY;q=observer.qualification(rows['qualification.json'],same_schema=fresh);p=obj(rows['profile.json'])
    ctrl.verify_site_signature(rows['qualification.json'],rows['qualification.json.sig'],key.parent/'startup-qualification',uid=u,principal=PWHO,namespace=PNS,role='publisher')
    ctrl.verify_site_signature(rows['profile.json'],rows['profile.json.sig'],key,uid=u,principal=SWHO,namespace=SNS,role='site');profile_shape(p,q,rows['qualification.json'],fresh=fresh,now=int(time.time()));return q,p

def receipt(ctrl,control,rows,extras,obs,*,lab=False):
    need(type(extras) is dict and set(extras)==set(RCPT) and all(type(v) is bytes and 0<len(v)<=8192 for v in extras.values()),'signed exact publisher receipt required')
    raw=extras[RCPT[0]];sig=extras[RCPT[1]];r=obj(raw);role_signature(ctrl,ctrl.STARTUP_KEY.parent,control.uid,'publisher',PWHO,RNS,raw,sig)
    fields=set('kind qualification_sha256 observation_sha256 image_json_sha256 canonical_ci_sha256 archive_sha256 ci role_fingerprint site_machine_sha256 scope'.split())
    need(set(r)==fields and r['kind']=='gf3-daily-publisher-signing-receipt/1' and r['scope']==('isolated-lab;not-production' if lab else 'owner-local-qualification-only;not-install-or-deploy') and r['role_fingerprint']==fingerprint(ctrl.sealed_read(ctrl.STARTUP_KEY.parent/'publisher',control.uid,512)) and r['qualification_sha256']==sha(rows['qualification.json']) and r['site_machine_sha256']==obs['machine_sha256'] and type(r['ci']) is dict and set(r['ci'])==set(obs['ci']) and ((all(v is None for v in r['ci'].values())) if lab else all(type(r['ci'][k]) is int and r['ci'][k]==v for k,v in obs['ci'].items())) and all(hx(r[k]) for k in ('observation_sha256','image_json_sha256','canonical_ci_sha256','archive_sha256')),'publisher receipt changed or does not bind current canonical push and site');return r

def old_pair(observer,ctrl,control,root,p):
    present=[n for n in FILES if os.path.lexists(root/n)]
    need(not present or set(present)==set(FILES),'incomplete prior admission pair; stop for independent recovery')
    if not present:return {},{}
    old={n:ctrl.sealed_read(root/n,control.uid,8192 if n.endswith('.sig') else 16384,private=True) for n in FILES};q0,p0=validate_pair(observer,ctrl,control,old,fresh=False)
    need(p0['machine_sha256']==p['machine_sha256'] and p['before'] in (q0['before'],q0['target']),'unknown previous profile; do not overwrite')
    return old,{n:sha(b) for n,b in old.items()}

def plan_locked(observer,ctrl,control,rows,extras,*,fds,nonce=None,issued=None,lab=False):
    root=ctrl.STARTUP_ROOT;uid=control.uid;ctrl.trusted_directory(root,uid);now=int(time.time());st=root.lstat();need(st.st_uid==uid and stat.S_ISDIR(st.st_mode) and not st.st_mode&0o022,'untrusted startup root')
    pending=root/'daily-stage.pending';need(not os.path.lexists(pending),'previous staging interrupted; inspect protected recovery folder, no new changes')
    q,p=validate_pair(observer,ctrl,control,rows,fresh=True);o=observer.observe(ctrl,control,rows['qualification.json'],rows['qualification.json.sig'],fds=fds)
    need(all(p.get(k)==o[k] for k in ('before','target','machine_sha256','boot','owner','generation','review','volume','before_schema','before_history','volume_uid','volume_inode','database_inode','marker_inode','generation_file_inode','volume_file_inode','stamp_sha256','qualification_sha256')),'signed site profile no longer matches actual read-only facts')
    receipt(ctrl,control,rows,extras,o,lab=lab);old,previous=old_pair(observer,ctrl,control,root,p);need(any(old.get(k)!=rows[k] for k in FILES),'exact pair already staged; no new effect required')
    nonce=secrets.token_hex(16) if nonce is None else nonce;issued=now if issued is None else issued
    need(hx(nonce,32) and type(issued) is int and 0<issued<=now<issued+300 and issued+300<=p['expires'],'expired or invalid staging lease')
    value={'kind':KIND,'scope':('isolated-lab;' if lab else '')+'stage-four-startup-documents-only;no-deploy','request':nonce,'issued':issued,'expires':issued+300,'machine_sha256':o['machine_sha256'],'boot':o['boot'],'owner':'v2','generation':o['generation'],'review':o['review'],'before':o['before'],'target':o['target'],'ci':o['ci'],'ledger_sha256':o['ledger_sha256'],'workload_sha256':o['workload_sha256'],'ingress_sha256':o['ingress_sha256'],'startup_root_inode':[st.st_dev,st.st_ino],'prior':previous,'next':{k:sha(rows[k]) for k in FILES},'publisher_receipt':{k:sha(extras[k]) for k in RCPT}}
    return value,old

def locks(ctrl,control):
    stack=contextlib.ExitStack()
    try:fds=tuple(stack.enter_context(ctrl.locked(path,control.uid)) for path in (control.entry,control.prepare,control.deploy));return stack,fds
    except BaseException:stack.close();raise

def plan(observer,ctrl,control,rows,extras,*,lab=False):
    stack,fds=locks(ctrl,control)
    with stack:return plan_locked(observer,ctrl,control,rows,extras,fds=fds,lab=lab)[0]

def fsync_dir(p):
    fd=os.open(p,os.O_RDONLY|os.O_DIRECTORY|os.O_CLOEXEC)
    try:os.fsync(fd)
    finally:os.close(fd)

def write(path,raw):
    with os.fdopen(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600),'wb') as f:f.write(raw);f.flush();os.fsync(f.fileno())

def apply(observer,ctrl,control,rows,extras,approval,sig,*,lab=False):
    need(type(approval) is bytes and 0<len(approval)<=16384 and type(sig) is bytes and 0<len(sig)<=8192,'invalid detached stage approval')
    d=obj(approval);need(d.get('kind')==KIND and d.get('scope')==('isolated-lab;' if lab else '')+'stage-four-startup-documents-only;no-deploy' and hx(d.get('request'),32) and type(d.get('issued')) is int,'wrong staging approval purpose')
    role_signature(ctrl,ctrl.STARTUP_KEY.parent,control.uid,'approval',WHO,NS,approval,sig)
    root=ctrl.STARTUP_ROOT;stack,fds=locks(ctrl,control)
    with stack:
        value,old=plan_locked(observer,ctrl,control,rows,extras,fds=fds,nonce=d['request'],issued=d['issued'],lab=lab)
        need(canon(value)==approval,'stage plan or fresh live context changed; new consent required')
        # Preserve known prior bytes, new exact bytes, signed plan and signature in one protected recovery record.
        recovery=root/('daily-stage-'+d['request']);recovery.mkdir(mode=0o700,parents=False,exist_ok=False)
        prev=recovery/'before';nxt=recovery/'after';prev.mkdir(mode=0o700);nxt.mkdir(mode=0o700)
        for n,b in old.items():write(prev/n,b)
        for n,b in rows.items():write(nxt/n,b)
        for n,b in [('stage-approval.json',approval),('stage-approval.json.sig',sig)]:write(recovery/n,b)
        fsync_dir(prev);fsync_dir(nxt);fsync_dir(recovery);fsync_dir(root)
        pending=root/'daily-stage.pending';write(pending,canon({'kind':'gf3-daily-stage-pending/1','request':d['request'],'approval_sha256':sha(approval)}));fsync_dir(root)
        # Locks retained across every replacement. Put new qualification before profile, and profile signature last.
        # Stock requires mutual signed q hash and exact profile signature; any mixed pair therefore refuses.
        # Do not silently restore/overwrite on exceptions: preserve pending + prior and new receipt for inspection.
        need(int(time.time())<d['expires'],'approval expired before file effects')
        for n in FILES:
            src=recovery/(n+'.new');write(src,rows[n]);need(int(time.time())<d['expires'],'staging lease expired, stop with protected pending receipt');os.replace(src,root/n);fsync_dir(root)
        after={n:ctrl.sealed_read(root/n,control.uid,8192 if n.endswith('.sig') else 16384,private=True) for n in FILES};need(after==rows,'installed pair changed; protected pending must be inspected');validate_pair(observer,ctrl,control,after,fresh=True)
        # Read back actual live facts again with original retained locks before completion. A failed read leaves pending.
        live=observer.observe(ctrl,control,rows['qualification.json'],rows['qualification.json.sig'],fds=fds);q,p=validate_pair(observer,ctrl,control,after,fresh=True)
        need(all(p.get(k)==live[k] for k in ('before','target','machine_sha256','boot','generation','review','volume_inode','database_inode','marker_inode','generation_file_inode','volume_file_inode','before_schema','before_history','stamp_sha256')) and all(live[k]==d[k] for k in ('ledger_sha256','workload_sha256','ingress_sha256','ci')),'fresh readback changed, protected pending retained')
        result={'kind':'gf3-daily-stage-result/1','request':d['request'],'approval_sha256':sha(approval),'target':d['target'],'installed_pair':{n:sha(b) for n,b in after.items()},'deployment_performed':False,'installation_grants_other_than_profile':False}
        write(recovery/'result.json',canon(result));fsync_dir(recovery);pending.unlink();fsync_dir(root);return result

def status(observer,ctrl,control,rows,extras,request=None,*,lab=False):
    root=ctrl.STARTUP_ROOT;uid=control.uid;stack,fds=locks(ctrl,control)
    with stack:
        ctrl.trusted_directory(root,uid);q,p=validate_pair(observer,ctrl,control,rows,fresh=False)
        pend=root/'daily-stage.pending';pending=os.path.lexists(pend)
        if pending:
            record=obj(ctrl.sealed_read(pend,uid,2048,private=True));need(set(record)=={'kind','request','approval_sha256'} and record['kind']=='gf3-daily-stage-pending/1' and hx(record['request'],32) and hx(record['approval_sha256']),'unknown pending receipt')
            need(request is None or request==record['request'],'requested receipt differs from known interrupted stage');request=record['request']
        if request is None:return {'kind':'gf3-daily-stage-status/1','state':'NO_EXACT_REQUEST','ready':False,'pending':pending,'deployment_performed':False}
        need(hx(request,32),'exact receipt ID required');rdir=root/('daily-stage-'+request);ctrl.trusted_directory(rdir,uid);need(rdir.lstat().st_uid==uid and stat.S_IMODE(rdir.lstat().st_mode)==0o700,'unsafe protected stage recovery directory')
        ar=ctrl.sealed_read(rdir/'stage-approval.json',uid,16384,private=True);sig=ctrl.sealed_read(rdir/'stage-approval.json.sig',uid,8192,private=True);a=obj(ar);role_signature(ctrl,ctrl.STARTUP_KEY.parent,uid,'approval',WHO,NS,ar,sig)
        need(a.get('kind')==KIND and a.get('scope')==('isolated-lab;' if lab else '')+'stage-four-startup-documents-only;no-deploy' and a.get('request')==request and a.get('target')==q['target'] and a.get('next')=={k:sha(rows[k]) for k in FILES} and a.get('publisher_receipt')=={k:sha(extras[k]) for k in RCPT} and (not pending or record['approval_sha256']==sha(ar)),'unknown or unrelated staging recovery receipt')
        actual={n:sha(ctrl.sealed_read(root/n,uid,8192 if n.endswith('.sig') else 16384,private=True)) for n in FILES if os.path.lexists(root/n)}
        matches_new=actual==a['next'];matches_old=actual==a['prior'];known=all(actual.get(n) in {a['prior'].get(n),a['next'][n]} for n in FILES)
        resultfile=rdir/'result.json';done=os.path.lexists(resultfile);result=None
        if done:
            result=obj(ctrl.sealed_read(resultfile,uid,8192,private=True));need(result=={'kind':'gf3-daily-stage-result/1','request':request,'approval_sha256':sha(ar),'target':q['target'],'installed_pair':a['next'],'deployment_performed':False,'installation_grants_other_than_profile':False},'unrecognized terminal staging result')
        out={'kind':'gf3-daily-stage-status/1','request':request,'target':q['target'],'pending':pending,'completed_receipt':done,'pair':'exact-new' if matches_new else 'exact-previous' if matches_old else 'known-mixed' if known else 'unknown','ready':False,'deployment_performed':False}
        if pending:
            # Even a complete signed pair may be acceptable to stock c003 itself (it does not read
            # this external pending marker). Never emit ready or auto-repair/replay on uncertainty.
            return {**out,'state':'HOLD_PENDING_FULLY_WRITTEN' if matches_new else 'HOLD_PENDING_INSPECT'}
        if not (done and matches_new):return {**out,'state':'HOLD_MISSING_MATCHING_TERMINAL_RECEIPT'}
        try:
            validate_pair(observer,ctrl,control,rows,fresh=True);o=observer.observe(ctrl,control,rows['qualification.json'],rows['qualification.json.sig'],fds=fds);receipt(ctrl,control,rows,extras,o,lab=lab)
            need(all(p.get(k)==o[k] for k in ('before','target','machine_sha256','boot','owner','generation','review','volume','before_schema','before_history','volume_uid','volume_inode','database_inode','marker_inode','generation_file_inode','volume_file_inode','stamp_sha256','qualification_sha256')) and o['ci']==a['ci'],'staged pair no longer binds actual host')
        except Exception:return {**out,'state':'HOLD_LIVE_FACTS_CHANGED'}
        # The protected result is bound to the exact approval and all four signed hashes above.
        return {**out,'state':'EXACT_COMPLETED_CURRENT_PAIR','ready':True,'terminal':result}

def main(mode,rows,extras,approval,sig,observer_raw):
    # Only owner-local exact streamed invocation; no path substitutions or LAB switch exposed.
    from types import ModuleType
    try:
        need(type(observer_raw) is bytes and sha(observer_raw)=='9fb9c8a2ad4e41ed3f85109169ec6fafd90b33213c0e16f3bed573463110ad16','reviewed observer bytes differ')
        observer=ModuleType('_gfctl_stage_observer');exec(compile(observer_raw,'daily-site-observe.py','exec'),observer.__dict__);ctrl,control=observer.boot_stock()
        need(mode in ('plan','apply','status'),'unknown staging action')
        if mode in ('plan','apply'):control.daily_stock_headroom(observer.qualification(rows['qualification.json'])['target'])
        if mode=='plan':need(approval is sig is None,'read-only plan cannot carry effect approval');answer=plan(observer,ctrl,control,rows,extras)
        elif mode=='status':need(sig is None and (approval is None or type(approval) is str),'status accepts only optional exact request ID');answer=status(observer,ctrl,control,rows,extras,approval)
        else:answer=apply(observer,ctrl,control,rows,extras,approval,sig)
        sys.stdout.buffer.write(canon(answer))
    except Exception as e:
        if re.fullmatch(r'GFCTL_QUOTA_HOLD [A-Za-z0-9_]{1,64} retry_after_s=[0-9]{1,4}',str(e)):print(str(e),file=sys.stdout)
        else:print('STOP: stock staging validation refused or unavailable ('+type(e).__name__+')',file=sys.stderr)
        raise SystemExit(2)
