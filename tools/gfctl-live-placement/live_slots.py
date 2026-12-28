"""Atomic passive tool lifecycle. Only HOME is writable; there is no app handover."""
from contextlib import contextmanager, nullcontext
import fcntl
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import uuid

from live_bundle import unpack
from live_policy import ACTIONS,PLACE,MANAGED_VIEW,approve_action
from live_wire import GEN,HEX32,HEX40,HEX64,HOME,MAX_BUNDLE,SCOPE,canonical,doc,match,need,opened,protected,read,sha,verify

STATE='state.json'
PPLAN='plan.json'
APROOF='approval.json'
BUNDLE='bundle.pyz'
NS='gfctl-live-passive-generation/1'
VIEW_NS='gfctl-live-managed-presentation-generation/1'
OP='operator-admission.json'
LAYOUT=r'current|gen-[0-9a-f]{64}|slot-[0-9a-f]{64}|claim-[0-9a-f]{32}\.json|\.stage-[A-Za-z0-9_-]+|\.switch-[a-f0-9]{32}'
MAX_PLAN=16384


def sync(p):
    with opened(p,directory=True) as (fd,_):os.fsync(fd)


def write(path,body,mode):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600)
    with os.fdopen(fd,'wb') as f:
        f.write(body);f.flush();os.fchmod(f.fileno(),mode);os.fsync(f.fileno())


def inspect_current():
    try:protected(HOME,directory=True)
    except FileNotFoundError:
        protected(HOME.parent,directory=True);return (None,None)
    with os.scandir(HOME) as entries:
        for i,e in enumerate(entries):
            need(i<180 and match(LAYOUT,e.name),'foreign-or-full-live-tool-namespace')
    ptr=HOME/'current'
    try:s=ptr.lstat()
    except FileNotFoundError:return (None,None)
    need(stat.S_ISLNK(s.st_mode) and s.st_uid==0,'untrusted-live-tool-pointer')
    name=os.readlink(ptr)
    need(match(GEN,name),'foreign-live-generation')
    return name,generation(name)


def generation(name):
    p=HOME/name
    need(match(GEN,name),'invalid-live-generation')
    protected(p,directory=True)
    d=doc(read(p/STATE,4096))
    need(set(d)=={'kind','plan_sha256','request_id','action','host_id','machine_sha256','firmware_sha256','boot_sha256',
        'slot','previous_slot','source_sha','approval_sha256','slot_metadata_sha256','activation_authorized','writer_authorized'}
      and d['kind'] in (NS,VIEW_NS) and match(HEX64,d['plan_sha256']) and name=='gen-'+d['plan_sha256'] and match(HEX32,d['request_id'])
      and d['action'] in ACTIONS and all(match(HEX64,d[k]) for k in ('machine_sha256','firmware_sha256','boot_sha256','approval_sha256'))
      and all(d[k] is None or match(HEX64,d[k]) for k in ('slot','previous_slot'))
      and ((d['slot'] is None and d['action']=='withdraw') or (d['slot'] is not None and d['action']!='withdraw'))
      and match(HEX40,d['source_sha']) and ((d['slot'] is None and d['slot_metadata_sha256'] is None) or
      (d['slot'] is not None and match(HEX64,d['slot_metadata_sha256']))) and d['activation_authorized'] is False and d['writer_authorized'] is False,
      'bad-live-generation-state')
    plan=read(p/PPLAN,MAX_PLAN);approval=read(p/APROOF,4096)
    receipt=doc(plan)
    need(sha(plan)==d['plan_sha256'] and sha(approval)==d['approval_sha256'] and receipt['target']==d['slot'] and
      receipt['action']==d['action'] and receipt['request_id']==d['request_id'] and receipt['machine_sha256']==d['machine_sha256'],
      'live-generation-receipt-differs')
    names={STATE,PPLAN,APROOF,APROOF+'.sig'}|({'gfctl','client.py'} if d['slot'] else set())
    if d['kind']==VIEW_NS:
        need(receipt.get('scope')==MANAGED_VIEW and receipt.get('kind')=='gfctl-managed-presentation-plan/1'
             and d['action'] in {'upgrade','tool-rollback'},'wrong-managed-presentation-state')
        names.update((OP,OP+'.sig'))
    else:need(receipt.get('scope')==SCOPE,'wrong-passive-generation-scope')
    with os.scandir(p) as files:
        need({x.name for i,x in enumerate(files) if i<32}==names,'unexpected-live-generation-member')
    read(p/(APROOF+'.sig'),2048)
    if d['slot']:
        for key in ('gfctl','client.py'):read(p/key,32768)
    return d


def owned_directory(p):
    with opened(p,directory=True) as (_,s):
        need(s.st_gid==0 and stat.S_IMODE(s.st_mode)==0o755,'unexpected-live-slot-directory-mode')


def full_tree(p, wanted):
    owned_directory(p)
    expected_dirs={d.as_posix() for key in wanted for d in Path(key).parents if d!=Path('.')}
    seen=set()
    for here,dirs,fs in os.walk(p,followlinks=False):
        for name in dirs:
            sub=Path(here)/name
            need(sub.relative_to(p).as_posix() in expected_dirs,'foreign-live-slot-directory')
            owned_directory(sub)
        for name in fs:
            sub=Path(here)/name;key=sub.relative_to(p).as_posix()
            need(key in wanted,'foreign-live-slot-file');seen.add(key)
            raw,mode=wanted[key]
            info=sub.lstat()
            need(info.st_gid==0 and stat.S_IMODE(info.st_mode)==mode and read(sub,max(1,len(raw)),allow_empty=True)==raw,'foreign-live-slot-content-or-mode')
    need(seen==wanted.keys(),'incomplete-live-slot')


def tree(p, wanted, *, checkpoint=lambda _label:None):
    if not os.path.lexists(p):
        stage=Path(tempfile.mkdtemp(prefix='.stage-',dir=p.parent));dirs={stage}
        made=stage.lstat()
        try:
            for name,(raw,mode) in sorted(wanted.items()):
                leaf=stage/name
                for q in reversed(leaf.parents):
                    if stage in q.parents and q not in dirs:
                        q.mkdir(mode=0o755);q.chmod(0o755);dirs.add(q)
                write(leaf,raw,mode)
            for d in sorted(dirs,key=lambda q:len(q.parts),reverse=True):sync(d)
            stage.chmod(0o755);sync(stage)
            checkpoint('before-directory-publish')
            full_tree(stage,wanted)  # Do not publish a tree that the protected reader would refuse.
            os.rename(stage,p);sync(p.parent)
        finally:
            if os.path.lexists(stage):
                need(os.path.samestat(made,stage.lstat()),'unpublished-live-stage-identity-changed')
                shutil.rmtree(stage)  # Only this invocation's unrenamed exclusively created directory.
    full_tree(p,wanted)


def allowed_slot_bytes(payload,sig):
    m,data=unpack(payload)
    expected={n:(raw,0o555 if n=='gfctl' else 0o444) for n,raw in data.items()}
    expected.update({BUNDLE:(payload,0o444),BUNDLE+'.sig':(sig,0o444)})
    return m,expected


def load_slot(digest,release_key):
    need(match(HEX64,digest),'invalid-live-slot-id')
    p=HOME/('slot-'+digest);raw=read(p/BUNDLE,MAX_BUNDLE);sig=read(p/(BUNDLE+'.sig'),2048)
    need(sha(raw)==digest,'live-slot-address-mismatch')
    verify(raw,sig,release_key,'release');m,expected=allowed_slot_bytes(raw,sig)
    full_tree(p,expected)
    return m,expected


def admit_current(state,host,enrollment,release_key,action):
    if not state:return None
    need(state['host_id']==enrollment['host_id'] and state['machine_sha256']==host['machine_sha256']
      and state['firmware_sha256']==host['firmware_sha256'],'foreign-live-slot-machine')
    if state['slot'] and action!='withdraw':
        m,_=load_slot(state['slot'],release_key)
        need(state['source_sha']==m['source_sha'],'wrong-live-current-source')
    return state['slot']


def plan(context,action,request,expires,now):
    need(action in ACTIONS and match(HEX32,request) and request!='0'*32 and type(expires) is int and
      type(now) is int and now<expires<=now+120 and expires<=context['site']['expires'],'unbounded-live-plan')
    with opened(HOME.parent,directory=True):pass  # Refuse inherited ACL before proposing any write.
    name,state=inspect_current()
    before=admit_current(state,context['host'],context['site'],context['keys']['release'],action)
    previous=state['previous_slot'] if state else None
    selected=context['bundle_sha256'];source=context['bundle']['source_sha']
    if action=='place':
        need(before is None or before==selected,'active-live-tool-needs-explicit-upgrade');target=selected
    elif action=='upgrade':
        need(before is not None,'no-active-live-tool-to-upgrade');target=selected
    elif action=='tool-rollback':
        need(before is not None and previous is not None and before!=previous,'no-distinct-prior-live-slot')
        target=previous;old,_=load_slot(target,context['keys']['release']);source=old['source_sha']
    else:
        target=None
        if state:source=state['source_sha']
    obs=context.get('observation')
    if action in PLACE:
        need(obs and expires<=obs['expires'],'live-plan-outlives-v1-observation')
    else:
        need(obs is None,'withdraw-and-tool-rollback-must-not-use-app-witness')
    return {'kind':'gfctl-live-placement-plan/1','scope':SCOPE,'action':action,'request_id':request,
       'host_id':context['site']['host_id'],**context['host'],'source_sha':source,'bundle_sha256':selected,
       'before':name,'installed_before':before,'target':target,'previous_slot':previous,
       'site_enrollment_sha256':context['site_sha256'],'observation':obs,'authority_sha256':context['key_pins'],
       'expires':expires,'unchanged':before==target,'app_health_required':action in PLACE,
       'writer_authorized':False,'activation_authorized':False,'v1_replacement':False,'service_start':False}


def load_claim(request):
    p=HOME/('claim-'+request+'.json')
    try:return doc(read(p,4096))
    except FileNotFoundError:return None


@contextmanager
def exclusive_view():
    with opened(HOME,directory=True) as (fd,_):
        try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:need(False,'concurrent-live-tool-placement')
        yield fd


def publish_current(generation, *, request=None):
    """Publish a verified generation while holding the exclusive view lease."""
    need(match(GEN,generation),'invalid-live-generation')
    need(request is None or match(HEX32,request),'invalid-switch-request')
    ptr=HOME/('.switch-'+(request or uuid.uuid4().hex))
    os.symlink(generation,ptr);os.replace(ptr,HOME/'current');sync(HOME)


def apply(initial,approval_blob,approval_sig,confirm,recheck,now,checkpoint=lambda _label:None,*,retained_view=None):
    """No authority to touch v1/application paths exists in this transaction."""
    need(os.geteuid()==0 and match(HEX64,confirm),'live-root-and-explicit-confirmation-required')
    p,context=initial
    need(sha(canonical(p))==confirm,'operator-digest-not-exact')
    approve_action(approval_blob,p,now())
    if p['unchanged']:return {'result':'NO_CHANGE','scope':SCOPE,'plan_sha256':confirm,'slot':p['target'],
                              'activation_authorized':False,'v1_changed':False}
    with opened(HOME.parent,directory=True):pass  # Independent of the earlier plan; no poisoned HOME or claim.
    try:
        HOME.mkdir(mode=0o755);HOME.chmod(0o755);sync(HOME.parent)
    except FileExistsError:pass
    protected(HOME,directory=True)
    if retained_view is not None:
        need(p['scope']==MANAGED_VIEW and type(retained_view) is int and
             os.path.samestat(os.fstat(retained_view),HOME.lstat()),'wrong-retained-view')
    with (exclusive_view() if retained_view is None else nullcontext(retained_view)) as fd:
        def again():
            need(os.path.samestat(os.fstat(fd),HOME.lstat()),'live-tool-lock-identity-changed')
            q,c,r,s=recheck()
            need(sha(canonical(q))==confirm and r==approval_blob and s==approval_sig,'stale-live-placement-after-approval')
            approve_action(r,q,now())
            return q,c
        p,context=again()
        req=p['request_id'];gen='gen-'+confirm
        claim={'kind':'gfctl-live-placement-claim/1','request_id':req,'machine_sha256':p['machine_sha256'],
               'boot_sha256':p['boot_sha256'],'plan_sha256':confirm,'approval_sha256':sha(approval_blob),'generation':gen}
        saved=load_claim(req)
        if saved is None:
            write(HOME/('claim-'+req+'.json'),canonical(claim),0o400);sync(HOME)
        else:need(saved==claim,'live-placement-request-reuse')
        checkpoint('claimed')
        if p['action'] in PLACE:
            raw,sig=context['package'],context['package_signature']
            need(sha(raw)==p['target'],'wrong-live-target-byte-identity')
            verify(raw,sig,context['keys']['release'],'release')
            m,files=allowed_slot_bytes(raw,sig)
            need(m['source_sha']==p['source_sha'],'wrong-target-source')
            tree(HOME/('slot-'+p['target']),files,checkpoint=checkpoint)
        elif p['target']:
            m,files=load_slot(p['target'],context['keys']['release'])
            need(m['source_sha']==p['source_sha'],'wrong-rollback-source')
        state={'kind':VIEW_NS if p['scope']==MANAGED_VIEW else NS,'plan_sha256':confirm,'request_id':req,'action':p['action'],'host_id':p['host_id'],
               'machine_sha256':p['machine_sha256'],'firmware_sha256':p['firmware_sha256'],'boot_sha256':p['boot_sha256'],
               'slot':p['target'],'previous_slot':p['installed_before'] or p['previous_slot'],'source_sha':p['source_sha'],
               'approval_sha256':sha(approval_blob),'slot_metadata_sha256':sha(files['package.json'][0]) if p['target'] else None,
               'activation_authorized':False,'writer_authorized':False}
        generation_files={STATE:(canonical(state),0o444),PPLAN:(canonical(p),0o400),APROOF:(approval_blob,0o400),APROOF+'.sig':(approval_sig,0o400)}
        if p['scope']==MANAGED_VIEW:
            # The fixed managed installer has already verified the independently signed normal operator
            # admission against this exact not-yet-selected generation. Publish it in the SAME directory.
            need(p['kind']=='gfctl-managed-presentation-plan/1' and p['action'] in ('upgrade','tool-rollback'),
                 'unexpected-managed-presentation-plan')
            generation_files.update({OP:(context['operator_record'],0o400),OP+'.sig':(context['operator_signature'],0o400)})
        if p['target']:generation_files.update({k:files[k] for k in ('gfctl','client.py')})
        tree(HOME/gen,generation_files,checkpoint=checkpoint)
        checkpoint('before-pointer-publish')
        again()
        publish_current(gen)
        checkpoint('after-pointer-publish')
        need(inspect_current()==(gen,state),'live-pointer-outcome-unknown-read-status')
        return {'result':{'place':'LIVE_TOOL_PLACED','upgrade':'LIVE_TOOL_UPGRADED','tool-rollback':'LIVE_TOOL_ROLLED_BACK',
                 'withdraw':'LIVE_TOOL_WITHDRAWN'}[p['action']], 'scope':p['scope'],'plan_sha256':confirm,'request_id':req,
                'slot':p['target'],'activation_authorized':False,'writer_authorized':False,'v1_changed':False,
                'application_data_changed':False,'service_started':False}
