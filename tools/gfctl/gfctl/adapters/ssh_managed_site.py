"""One-host, purpose-bound management observations for releases actually landed through daily [11].

Never signs an observation, starts a container, or treats a stored boolean as source provenance.
The old independent, per-release signature path remains separate.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import time

from gfctl.adapters import single_host_deploy as stock, single_host_rollback as rb
from gfctl.adapters import single_host_lifecycle_workload as w
from gfctl.adapters.installed_identity import trusted_file
from gfctl.core import backup_fs as fs
from gfctl.core.lab import Blocked

HOME=Path('/etc/gfctl-v2/ssh-managed'); TRUST=Path('/etc/gfctl-v2/ssh-release-trust.json')
HOOKS=Path('/etc/gfctl-v2-managed-hooks'); ROOT=HOME/'trusted-root.jsonl'
KIND='gfctl-same-host-daily-management/1'; SCOPE=['rollback-retained-same-schema']
PINS={'machine','review','site_anchor_sha256','policy_sha256','issuer_kernel_sha256','sigstore_root_sha256','tool_slot_sha256'}
DAY=86400

def need(ok,why='single-host management evidence missing or changed'):
    if not ok: raise Blocked(why)

def sha(raw): return hashlib.sha256(raw).hexdigest()
def read(path,cap=16384): return w.json_bytes(trusted_file(path,cap))
def enabled(): return os.path.lexists(HOME/'management.json') or os.path.lexists(HOME/'management.site.sig') or os.path.lexists(HOME/'management.publisher.sig')

def check_grant(raw, signatures, keys, expected, now, verify=rb.images._signed_bytes):
    g=w.json_bytes(raw)
    need(type(g) is dict and set(g)==PINS|{'kind','scope','issued','expires'} and g['kind']==KIND and g['scope']==SCOPE
         and raw==stock.canonical(g)+b'\n' and set(expected)==PINS-{'issuer_kernel_sha256'}
         and all(stock.exact(g[k],64) for k in PINS) and all(g[k]==v for k,v in expected.items())
         and type(g['issued']) is type(g['expires']) is int and 0<g['issued']<=now<g['expires']<=g['issued']+366*DAY,
         'unapproved, expired or changed same-host management policy')
    pubs=[]
    for role in ('site','publisher'):
        old=f'gf3-hook-{role} namespaces="gf3-same-host-managed-hooks-{role}-v1" ssh-ed25519 '.encode('ascii')
        key=keys[role];need(key.startswith(old) and re.fullmatch(rb'[A-Za-z0-9+/]{68}\n',key[len(old):]),'unknown management authority')
        who='gfctl-ssh-management-'+role; ns=who+'-v1'; pubs.append(key[len(old):])
        # The existing signer key merely identifies the role. Its NEW explicit, purpose-specific signature grants scope.
        authority=(who+' namespaces="'+ns+'" ssh-ed25519 ').encode('ascii')+pubs[-1]
        verify(raw,authority,signatures[role],ns,who)
    need(pubs[0]!=pubs[1],'management site and publisher roles must remain independent')
    return g

def policy(ctrl):
    stock._retained_view()  # fixed, verified, already held shared live slot
    slot=stock.VIEW_HOME/'current'; target=os.readlink(slot)
    need(re.fullmatch(r'gen-[a-f0-9]{64}',target) and slot.lstat().st_uid==0)
    state=read(stock.VIEW_HOME/target/'state.json',4096)
    expect={'machine':sha(b'gf3-same-host-release-v1:'+trusted_file(ctrl.machine,64).strip()),'review':ctrl.load()['review'],
        'site_anchor_sha256':sha(trusted_file(HOOKS/'inbox/startup-identity/initial.json',8192)),
        'policy_sha256':sha(stock.canonical(read(TRUST,8192))),'sigstore_root_sha256':sha(trusted_file(ROOT,512<<10)),
        'tool_slot_sha256':state['slot']}
    raw=trusted_file(HOME/'management.json',8192)
    roles=('site','publisher')
    return check_grant(raw,{r:trusted_file(HOME/('management.'+r+'.sig'),8192) for r in roles},
                       {r:trusted_file(HOOKS/'trust'/r,512) for r in roles},expect,int(time.time()))

def _m(p,root,kind,rev):
    need(p.parent==root and stock.exact(rev,40) and re.fullmatch(kind+'-'+rev[:12]+r'-[a-zA-Z0-9_-]{1,72}',p.name));return fs.private(p,True)

def _already(ctrl,prep,fds,native,detail,candidate,bundle,mode):
    ctrl._app_locks_held(fds); state,row=ctrl._owned(native.plan['request'])
    target=detail['release']['target_sha']; need(state['owner']=='v2' and state['generation']==row['generation'] and
      row['action']=='deploy' and row['target']==target==native.plan['target'] and row['approval']==native.approval
      and row['status']==mode and row['ingress_sha256']==ctrl.current_v2_ingress())
    _m(candidate,prep.release.STATE,'release',target);_m(bundle,prep.release.STATE,'maintenance',target)

def _provenance():
    from gfctl.adapters import ssh_release_archive
    return ssh_release_archive

def _site_anchor(ctrl,prep):
    from gfctl.adapters import ssh_daily_site as d
    r=prep.release
    return d.anchor(ctrl,r.same_host_module(),prep,r.maintenance_database('gf3-data'))

def prepare(ctrl,prep,fds,native,detail,candidate,bundle,observed):
    """Must run after native candidate/daily-review creation and before ctrl.effect. No live service mutation."""
    _already(ctrl,prep,fds,native,detail,candidate,bundle,'running'); grant=policy(ctrl)
    r=prep.release; before,prior,meta=observed[:3]
    need(detail['before']==before==meta['sha'] and prep.active_release()==(prior,meta) and prep.check_checkout()==before
         and _site_anchor(ctrl,prep)==detail['anchor'] and prior.parent==r.STATE and prior.name not in ('.','..'))
    receipt=read(bundle/'daily-review.json');need(receipt['details_sha256']==sha(stock.canonical(detail)) and receipt['native']==native.approval)
    dest=fs.mkdir(bundle,'management')
    _provenance().capture_retained_release(detail['release'],dest/'issuer',kernel_sha256=grant['issuer_kernel_sha256'],root_sha256=grant['sigstore_root_sha256'])
    fs.write_json(dest/'review.json',detail); fs.write_json(dest/'before.json',{'bundle':prior.name,'release':before,'request':native.plan['request']})
    fs.sync_dir(dest);fs.sync_dir(bundle)
    need(_site_anchor(ctrl,prep)==detail['anchor'] and policy(ctrl)==grant and prep.active_release()==(prior,meta))

def local(ctrl,prep,current,release_id,schema,source_tree):
    r=prep.release; head=prep.check_checkout(); folder,meta=prep.active_release(); app,nginx=r.container('gf3-app'),r.container('nginx')
    db=r.maintenance_database('gf3-data'); ds=fs.regular(db);v=db.parent.lstat()
    need(head==meta['sha']==release_id and type(meta['baseline']) is list and meta['baseline'][2]=='gf3-data'
         and app['Id']==current['container'] and nginxdigest(nginx) and app['Image']==current['image']
         and app['Config']['Labels'].get('org.opencontainers.image.revision')==head and
         [v.st_dev,v.st_ino,ds.st_dev,ds.st_ino]==[current[k] for k in ('mount_dev','mount_ino','db_dev','db_ino')])
    return {'container':app['Id'],'image':{'release':head,'runtime_image_id':app['Image']},'source_tree':source_tree,
            'data_inodes':[v.st_dev,v.st_ino,ds.st_dev,ds.st_ino],'schema_sha256':schema,
            'compose_sha256':sha(trusted_file(folder/'compose.json',8<<20)),'nginx_id':nginx['Id'],'nginx_image':nginx['Image'],
            'network_id':meta['baseline'][0],'guard_sha256':w._guard(r)}

def nginxdigest(n): return stock.exact(n['Id'],64) and rb.images.match(rb.images.DIG,n['Image'])

def seal(ctrl,prep,fds,native,detail,candidate,bundle):
    """Post-cutover local readback only, while [11] still owns its exact live intent. No new writer or network source."""
    from gfctl.adapters import single_host_lifecycle as life, single_host_lifecycle_admission as a
    _already(ctrl,prep,fds,native,detail,candidate,bundle,'live-intent'); grant=policy(ctrl);r=prep.release
    e,p=detail['release'],detail['proof'];cur=life.read_current(); rid=native.plan['request']; dest=fs.private(bundle/'management',True)
    need(cur['state']=='running' and prep.active_release()[0]==candidate and _site_anchor(ctrl,prep)==detail['anchor'] and read(dest/'review.json',256<<10)==detail)
    physical=local(ctrl,prep,cur,e['target_sha'],p['schema'],e['tree']);need(physical['image']['runtime_image_id']==p['release_image_id'] and p['expected_history']==e['ef_history_sha256'])
    # Full fixed runtime including PID/cgroup, kernel RO enrollment inode and topology; nothing is signed by the host.
    a.runtime(ctrl,physical,cur,True)
    need(cur==life.read_current() and physical==local(ctrl,prep,cur,e['target_sha'],p['schema'],e['tree']) and policy(ctrl)==grant)
    fs.write_json(dest/'landed.json',{'site':physical,'request':rid,'native':native.approval,'anchor':detail['anchor'],'release':e['target_sha']})
    fs.sync_dir(dest);fs.sync_dir(bundle)

def subject(ctrl,prep,folder,grant):
    r=prep.release; fs.private(folder,True);m=read(folder/'release.json');target=m['sha'];_m(folder,r.STATE,'release',target)
    b=_m(Path(m['maintenance']),r.STATE,'maintenance',target);d=fs.private(b/'management',True)
    review=read(d/'review.json',256<<10);before=read(d/'before.json');land=read(d/'landed.json');receipt=read(b/'daily-review.json')
    j=read(b/'transaction.json',2<<20);state=ctrl.load();rid=receipt['request'];row=state['requests'].get(rid,{})
    need(stock.exact(rid,32) and row.get('status')=='release-completed' and row['action']=='deploy' and row['generation']==state['generation'] and
         row['target']==target==land['release']==receipt['target']==j['target'] and before['request']==land['request']==rid and
         row['approval']==land['native']==receipt['native'] and state['owner']=='v2' and j['phase']=='COMPLETED' and j['writes_may_resume'] is True and
         j['candidate']==str(folder) and j['bundle']==b.name and j['volume']=='gf3-data' and j['previous']==m['previous'] and
         before['release']==review['before']==receipt['before']==j['before'] and sha(stock.canonical(review))==receipt['details_sha256'] and
         land['anchor']==review['anchor']==_site_anchor(ctrl,prep) and j['image']==land['site']['image']['runtime_image_id'])
    e=_provenance().verify_retained_release(d/'issuer',kernel_sha256=grant['issuer_kernel_sha256'],root_sha256=grant['sigstore_root_sha256'])
    need(e==review['release'] and e['target_sha']==target and e['tree']==land['site']['source_tree'] and e['platform_digest']==receipt['digest']
         and e['ef_history_sha256']==review['proof']['expected_history'] and stock.exact(e['ef_catalog_sha256'],64))
    return {'folder':folder,'before':before,'review':review,'landed':land,'receipt':receipt,'transaction':j,'bundle':b,'source':e}
