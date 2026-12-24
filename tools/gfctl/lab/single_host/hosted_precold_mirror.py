"""Single disposable existing-v1 read-only boot setup BEFORE any cold scheduler certificate exists.
The complete ordinary scheduler envelope, including the unit and wanted link, is signed later.
This module can neither sign/resign a site grant nor change an existing authority.
"""
import os,time
from pathlib import Path
import qualification as q,hosted_owner_guest as owner,hosted_managed_release as rel
AREA=Path('/var/lib/gfctl-before-cold-view-lab')
PURPOSE={'enroll-existing-data':'gfctl-disposable-before-cold-fixed-startup-identity/1','prepare-readonly-view':'gfctl-disposable-before-first-cold-boot-view/1'}
def binding(g):
    q.need(g['verb'] in PURPOSE and g['action'] is None,'unreviewed-pre-cold-setup')
    start=g['verb']=='enroll-existing-data'
    return {'kind':PURPOSE[g['verb']],'product':q.SOURCE,'vm_uuid':g['vm_uuid'],'request':g['request'],
      'boot_sha256':g['boot_sha256'],'machine_sha256':g['machine_sha256'],'owner_grant_sha256':q.sha(q.canon(g)),'basis_sha256':g['basis_sha256'],
      'programs_sha256':g['programs_sha256'],'expires':g['expires'],'test_only':True,'production_authorized':False,'writer_authorized':False,
      'existing_authority_change':False,'scheduler_domain':'gf3-same-host-scheduler/3','unchecked_scheduler_exclusions':False,'create_fixed_volume_identity':start,'place_fixed_kernel_unit':not start,
      'activate_or_modify_existing_unit':False}
def validate(g,owner_key,keys,sig):
    mirror=q.read(q.KEYS/'pre-cold-mirror.pem',512);other=[q.read(q.KEYS/n,512) for n in ('managed-release.pem','managed-lifecycle.pem')]
    other.append(q.read(owner.DATA/'storage.pem',512))
    q.need(len({q.pub_id(k) for k in (mirror,owner_key,*keys,*other)})==7 and type(sig) is bytes and len(sig)==64
           and q.verify(q.canon(binding(g)),sig,mirror)==binding(g),'separate-immutable-readonly-kernel-producer-grant-required')

def immutable_helpers():
    from types import ModuleType
    data={}
    for n,filename in (('startup','startup-enroll.py'),('phase','setup-transactions.py')):
        path=rel.src.ROOT/filename;raw=q.read(path,128<<10)
        obj=ModuleType('_immutable_product_'+n);obj.__file__=str(path);exec(compile(raw,str(path),'exec'),obj.__dict__)
        data[n]=obj
    q.need(data['startup'].START==rel.ANCHOR and data['startup'].DATA==Path('/var/lib/docker/volumes/gf3-data/_data'),
           'different-fixed-product-enrollment')
    return data['startup'],data['phase']
def exact_addition(old,now,unit,link,unit_bytes,project):
    # The stock scheduler's *entire* pre/post rows with their original order are used.
    # Require exactly two new entries, and all old entries unaffected. No entries are filtered.
    a,b=str(unit),str(link);digest=q.sha(unit_bytes);o={r[0]:r for r in old};n={r[0]:r for r in now}
    q.need(len(o)==len(old) and len(n)==len(now) and a not in o and b not in o and set(n)==set(o)|{a,b}
           and all(n[k]==v for k,v in o.items()) and n[a]==[a,'file',0o644,digest] and n[b]==[b,'link',a,digest]
           and now==project(old,unit,link,unit_bytes,'place'),'unrelated-scheduler-change-or-unapproved-new-entries')
    return True
def workload_pair(basis):
    ids=[basis['workload'][k] for k in ('app','nginx')]
    q.need(len(set(ids))==2 and all(q.match(q.H64,i) for i in ids),'unknown-local-workload-for-full-raw-comparison')
    return q.sha(q.canon(ids))
def installed_files(where):
    m,helper=rel.mirror_inputs();volume,root=rel.volume(where)
    # Hash the actual approved file, including the stock canonical terminal LF. A LAB grant's wire encoding is different.
    raw=m.raw_file(m.CONFIG/'approved.json',4096,0o600);doc=m.record(raw);m._exact(doc,helper)
    q.need(doc==m.enrollment(volume,helper) and not os.path.lexists(m.ROOT) and m.mounts_at(m.ROOT)==[],
           'incomplete-or-unexpectedly-running-before-natural-boot')
    return {'enrollment_sha256':q.sha(raw),'source_dev':doc['source_dev'],'source_ino':doc['source_ino'],
            'installed_source_bytes':True,'activated_by_setup':False}
def receipt():return q.record(q.read(AREA/'finished.json',8192))
def volume_stamp(root,stamp):
    m,_=rel.mirror_inputs()
    q.need(q.match(q.H32,stamp.decode('ascii').removesuffix('\n')),'invalid-test-only-volume-stamp')
    return m.raw_file(root/'.gfctl-volume-id',64,0o444,data_leaf=True)==stamp and q.read(rel.ANCHOR/'enrolled-volume',64)==stamp
def same_nodes(enrollment,found,physical):
    q.need(type(found) is list and len(found)==3 and found==[enrollment['source_inodes'][0],enrollment['marker_inode'],enrollment['source_inodes'][1]]
           and all(type(x) is list and len(x)==2 and all(type(n) is int and n>0 for n in x) for x in found) and len({tuple(v) for v in found})==3
           and physical==enrollment['volume_identity'],'same-bytes-replacement-or-volume-move-after-startup-enrollment')
def identity_read(where):
    start,_=immutable_helpers();vol,root=rel.volume(where);raw=q.read(AREA/'identity-verified.json',8192);identity=q.record(raw)
    stamp=q.read(rel.ANCHOR/'enrolled-volume',64);token=stamp.decode('ascii').removesuffix('\n')
    q.need(identity['kind']=='LAB_FIXED_VOLUME_BEFORE_COLD/1' and stamp==(token+'\n').encode('ascii') and q.match(q.H32,token)
           and identity['token_sha256']==q.sha(stamp) and volume_stamp(root,stamp),'startup-enrollment-marker-or-source-drift')
    same_nodes(identity['startup_identity'],start.prefix(rel.ANCHOR,root,token),start.physical(root))
    return q.sha(raw),identity
def prepare(stock,ct,g,where,w,p,keys,basis):
    q.need(g['verb'] in PURPOSE and g['action'] is None and basis['workload']['release']==rel.src.R3
         and basis['publication_sha256'] is basis['ledger_sha256'] is None and q.match(q.H64,basis['scheduler_sha256']),
         'before-first-cold-publication-only')
    m,helper=rel.mirror_inputs();vol,root=rel.volume(where);start,tx=immutable_helpers()
    expected=basis['scheduler_sha256']
    def live(fds):
        ct._app_locks_held(fds);ct.maintenance_idle()
        q.need(q.admission()==(where,w,p,keys) and int(time.time())<g['expires'] and not any(os.path.lexists(v) for v in
               (owner.STORE,stock.POLICY,stock.STATE,stock.FILES['control'],owner.PREEXISTING/'maintenance-active.json'))
               and owner.fixed_denial() and owner.refs()==owner.ORIGINAL and owner.scheduler(stock)==expected and owner.side(where)==basis['workload'],
               'different-stock-v1-owner-or-live-workload-before-cold')
    with ct.app_locks() as fds:
        live(fds)
        q.need(not any(os.path.lexists(path) for path in (m.CONFIG,m.ROOT,m.HELPER,m.UNITFILE,m.LINK))
               and owner.scheduler(stock)==basis['scheduler_sha256'],'unclean-early-readonly-preparation')
        if g['verb']=='enroll-existing-data':
            q.need(not any(os.path.lexists(path) for path in (AREA,rel.ANCHOR.parent,root/'.gfctl-volume-id'))
                   and basis['startup_identity_sha256'] is None,'fresh-existing-volume-enrollment-required')
            AREA.mkdir(mode=0o700);owner.fsync_dir(AREA.parent)
            owner.exclusive(AREA/'identity-intent.json',q.canon(binding(g)))  # Never enter again after ambiguity.
            rel.ANCHOR.parent.mkdir(mode=0o755);owner.fsync_dir(rel.ANCHOR.parent.parent)
            # Its own exact signed request, distinct from boot-unit placement. No GF3 DB or service changes.
            token=q.sha(q.canon(binding(g)))[:32];stamp=(token+'\n').encode()
            enrollment=start._place_locked(rel.ANCHOR,root,token,start.physical(root),lambda: live(fds))
            q.need(enrollment['result']=='STARTUP_IDENTITY_PLACED_NO_HANDOVER' and enrollment['handover'] is enrollment['writer_authorized'] is False
                  and volume_stamp(root,stamp) and q.read(rel.ANCHOR/'enrolled-generation',64)==b'v2\n','current-single-host-enrollment-not-verified')
            live(fds);done={'kind':'LAB_FIXED_VOLUME_BEFORE_COLD/1','request':g['request'],'owner':'untouched-v1',
                      'scheduler_unchanged':expected,'startup_identity':enrollment,'token_sha256':q.sha(stamp),**owner.perm.DENIAL}
            owner.exclusive(AREA/'identity-verified.json',q.canon(done));return done
        q.need(not os.path.lexists(AREA/'unit-intent.json') and not os.path.lexists(AREA/'finished.json'),'no-second-or-ambiguous-unit-placement')
        identity_sha,identity=identity_read(where)
        q.need(basis['startup_identity_sha256']==identity_sha and identity['request']!=g['request'] and
           identity['scheduler_unchanged']==expected,'earlier-independent-volume-identity-request-required')
        profile_before=stock._scheduler_inventory_rows();old=stock.scheduler_raw_observation_rows()
        q.need(basis['scheduler_domain']=='gf3-same-host-scheduler/3' and stock.scheduler_profile_digest(profile_before)==owner.scheduler(stock)==basis['scheduler_sha256'],
               'original-queue-changed-during-preparation')
        owner.exclusive(AREA/'unit-intent.json',q.canon(binding(g)));live(fds)
        doc=m.enrollment(vol,helper);m._place_files(doc,helper)
        now=stock.scheduler_raw_observation_rows();exact_addition(old,now,m.UNITFILE,m.LINK,m.UNIT,tx.mirror_scheduler_after)
        profile_after=stock._scheduler_inventory_rows();exact_addition(profile_before,profile_after,m.UNITFILE,m.LINK,m.UNIT,tx.mirror_scheduler_after)
        expected=stock.scheduler_profile_digest(profile_after);new=owner.scheduler(stock);physical=installed_files(where);live(fds)
        q.need(new==expected and new!=basis['scheduler_sha256'] and stock.scheduler_raw_observation_rows()==now,
               'new-complete-scheduler-not-distinct-stable-and-current')
        result={'kind':'LAB_BEFORE_COLD_MIRROR/2','owner':'untouched-v1','request':g['request'],'scheduler_before':basis['scheduler_sha256'],
           'scheduler_after':new,'scheduler_domain':'gf3-same-host-scheduler/3','raw_scheduler_before':stock.digest(old),'raw_scheduler_after':stock.digest(now),'raw_workload_pair':workload_pair(basis),'exact_two_scheduler_entries_added':True,'files':physical,'prepared_boot':ct.boot_id(),
           'startup_identity_sha256':identity_sha,'separate_role':True,'existing_cold_grant_changed':False,**owner.perm.DENIAL}
        owner.exclusive(AREA/'finished.json',q.canon(result));return result
def approvable(stock,where,basis):
    saved=receipt();now=installed_files(where)
    q.need(saved['raw_workload_pair']==workload_pair(basis) and q.match(q.H64,saved['raw_scheduler_before']) and
           saved['raw_scheduler_before']!=saved['raw_scheduler_after']==stock.digest(stock.scheduler_raw_observation_rows()),
           'different-pre-cold-physical-workload-or-complete-scheduler-rows')
    q.need(saved['kind']=='LAB_BEFORE_COLD_MIRROR/2' and saved['scheduler_domain']==basis['scheduler_domain']=='gf3-same-host-scheduler/3' and saved['exact_two_scheduler_entries_added'] is True and not os.path.lexists(owner.STORE)
           and basis['startup_identity_sha256']==saved['startup_identity_sha256']==identity_read(where)[0]
           and owner.refs()==owner.ORIGINAL and saved['files']==now and saved['scheduler_after']==basis['scheduler_sha256']==owner.scheduler(stock)
           and saved['scheduler_before']!=saved['scheduler_after'],'positive-cold-requires-approved-complete-post-mirror-inventory')
