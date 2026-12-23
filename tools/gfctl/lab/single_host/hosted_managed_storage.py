"""One exact-object exercise from an installed [S] in a disposable, offline KVM guest.
No CLI, producer enrollment, production authority, selectable path, command or remote storage."""
import base64
import hashlib
import json
import os
from pathlib import Path
import stat
import tarfile
import time
from types import SimpleNamespace

import qualification as q
import hosted_owner_contract as perm
import managed_backup_witness as iv

SITE = Path('/var/lib/gfctl-existing-v1-owner-rehearsal-lab')
BACKUPS,TRIALS='managed-local-backups','managed-restore-verification'
ROOT = SITE/'storage-fixture'
CACHE = ROOT/'private-cache'
VAULT = ROOT/'restore-verification'
STAGE = ROOT/'stage.json'
COMPLETE = ROOT/'complete.json'
PUB = q.MEDIA/'qualification/owner-inputs/storage.pem'
RELEASES = ('1f82a51cee51824bad63267abf14a879340bdbd6','4967efe8d66d1e5d27022ff944c54cdd83cb47d1')
ACTIONS = ('v2-storage-stage','v2-storage-clean')
SIZE = 12<<20
SCOPE = 'LAB_INSTALLED_EXISTING_V1_MANAGED_STORAGE/1'


def verify_storage_grant(raw, signature, owner_key, passive_keys):
    key=q.read(PUB,512)
    release=q.read(q.KEYS/'managed-release.pem',512)
    q.need(len(passive_keys)==2 and len({q.pub_id(k) for k in (key,release,owner_key,*passive_keys)})==5,
           'independent-single-use-storage-role-required')
    g=perm.shape(q.verify(raw,signature,key))
    q.need(g['verb']=='arm-terminal' and g['action'] in ACTIONS and g['test_issuer_only'] is True and
           all(g[k] is v for k,v in perm.DENIAL.items()),'not-an-explicit-LAB-storage-approval')
    return g


def staged_digest():
    if not os.path.lexists(ROOT):return None
    # Incomplete setup is deliberately not another clean slate. Never restage after uncertainty.
    q.need(os.path.lexists(STAGE),'incomplete-native-Storage-stage-no-replay')
    return q.sha(q.read(STAGE,16384))


def _free(path):
    v=os.statvfs(path);return v.f_bavail*v.f_frsize


def _node(path):
    return iv.node(path.lstat())


def resolved(where,observed):
    """Fixed stock-shaped active/prior pointer, never choose any two available images by tag."""
    import hosted_owner_guest as owner
    from gfctl.adapters import single_host_storage_images as si
    base=owner.PREEXISTING;active=base/'active';dest=active.resolve(strict=True)
    q.need(active.is_symlink() and dest.parent==base and dest.name.startswith('release-') and
           owner.lab_git('rev-parse','HEAD')==observed['release']==RELEASES[0], 'unexpected-native-storage-active-release')
    m=json.loads(q.read(dest/'release.json',1<<20),object_pairs_hook=iv.unique)
    prev=Path(m['previous'])
    q.need(m['sha']==RELEASES[0] and prev.parent==base and si.match(si.TAG,prev.name) and prev==prev.resolve(strict=True)
           and iv.directory(prev,private=True).st_uid==0,'native-storage-prior-path-is-not-stock-retained')
    prior=json.loads(q.read(prev/'release.json',1<<20),object_pairs_hook=iv.unique)
    q.need(prior['sha']==RELEASES[1] and prev!=dest,'native-prior-OCI-no-longer-retained')
    return ((m['sha'],observed['app_image']),(prior['sha'],'gf3-gf3-app:'+prev.name))


def _blobs(stream, slot):
    """Read only the two signed OCI descriptors; never extract entries or accept links."""
    keys={x:'blobs/sha256/'+x.partition(':')[2] for x in (slot.platform,slot.config)}
    q.need(len(keys)==2 and all(q.match('sha256:'+q.H64,k) for k in keys),'ambiguous-native-OCI-digests')
    names={v:k for k,v in keys.items()};found={}
    with tarfile.open(fileobj=stream,mode='r:') as tar:
        for i,entry in enumerate(tar):
            q.need(i<768,'unbounded-native-OCI-table')
            name=entry.name.removeprefix('./')
            if name in names:
                want=names[name]
                q.need(want not in found and entry.isreg() and not entry.issparse() and 0<entry.size<=4<<20,
                       'ambiguous-native-OCI-descriptor')
                with tar.extractfile(entry) as f:raw=f.read(entry.size+1)
                q.need(len(raw)==entry.size and 'sha256:'+q.sha(raw)==want,'signed-native-descriptor-mismatch')
                found[want]=raw
    q.need(set(found)==set(keys),'signed-native-OCI-descriptors-absent')
    return found[slot.platform],found[slot.config]


def originals():
    from hosted_managed_release_inputs import slot, archive_path
    out=[]
    for rev in RELEASES:
        s=slot(rev);path=archive_path(s)
        q.need(s.release==rev and path==q.MEDIA/'qualification/managed-fixtures'/rev/'application.oci.tar'
               and path==path.resolve(strict=True) and path.stat().st_size==s.size and q.match(q.H64,s.archive),
               'signed-native-OCI-not-on-immutable-media')
        with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK),'rb') as f:
            st=os.fstat(f.fileno())
            q.need(stat.S_ISREG(st.st_mode) and not st.st_mode&0o022 and st.st_uid==0 and st.st_nlink==1 and
                   os.path.samestat(st,path.lstat()) and st.st_size==s.size,'unsafe-native-OCI')
            platform,config=_blobs(f,s)
        out.append((s,platform,config))
    return out


def _images(b,workload,where,observed,inputs):
    from gfctl.adapters import same_host_cache_cleanup as engine, single_host_storage_images as si
    from gfctl.contracts import canonical,digest
    start=time.monotonic_ns();pairs=resolved(where,observed);chosen=[]
    for (revision,ref),(s,platform,config) in zip(pairs,inputs,strict=True):
        view=si._projection(ref);cfg=json.loads(config,object_pairs_hook=iv.unique)
        cell={'release':s.release,'platform_digest':s.platform,'config_digest':s.config,'runtime_image_id':view[0],
              'id_semantics':('descriptor-platform-id' if view[-1] is not None else 'config-id-match'),
              'rootfs_chain_sha256':'sha256:'+q.sha(canonical(cfg['rootfs']['diff_ids']))}
        q.need(s.release==revision,'foreign-native-OCI');chain=si._source(cell,platform,config)
        si._local(cell,len(platform),chain,view)
        chosen.append((cell,s.archive,digest(view)))
    q.need(resolved(where,observed)==pairs and all(digest(si._projection(p[1]))==v[2] for p,v in zip(pairs,chosen))
           and time.monotonic_ns()-start<=engine.WITNESS_NS,'retained-images-changed-before-native-cleanup')
    a,p=(v[0] for v in chosen)
    return engine.VerifiedLocalImages(digest(b.current()),workload,start,digest(chosen),a['release'],a['runtime_image_id'],
                                      p['release'],p['runtime_image_id'],a['platform_digest'],p['platform_digest'])


def _restore_shelf(root,source,shelf,site):
    # This full trial predates Deploy. Reopen its own sealed [B] point, never today's business DB.
    rs=iv.directory(root,private=True);names=set()
    with os.scandir(root) as entries:
        for e in entries:
            q.need(len(names)<16,'unbounded-native-restore-shelf');names.add(e.name)
    trials={};ids={rid for rid in shelf if 'local-'+rid in names}
    q.need(ids and names=={'local-'+r for r in ids}|{'intent-'+r+'.json' for r in ids},
           'incomplete-or-unregistered-native-restore-shelf')
    for rid in sorted(ids):
        past=source/('local-'+rid);clone=root/past.name;intent=root/('intent-'+rid+'.json')
        info,raw=iv.fileinfo(intent,16384,private=True,body=True)
        q.need(json.loads(raw,object_pairs_hook=iv.unique)=={'kind':'gfctl-local-restore-copy-intent/1','request':rid,
               'manifest_sha256':shelf[rid][iv.MANIFEST][1]['sha256'],'source_site':site,'destination_parent':iv.node(rs)},
               'different-restored-point-or-intent')
        original=iv.basis(past,sealed=True);opened=iv.basis(clone,sealed=True)
        m,raw=iv.fileinfo(past/iv.MANIFEST,4<<20,private=True,body=True);doc=json.loads(raw,object_pairs_hook=iv.unique)
        files=[{'name':name,'mode':'0600',**shelf[rid][name][1]} for name in
               (iv.DB,*(iv.MEDIA+'/'+k for k in sorted(original['content']['media'])))]
        q.need(m==shelf[rid][iv.MANIFEST][1] and doc['point']==past.name and doc['ef_history']==original['content']['ef'] and
               doc['files']==files,'historical-manifest-does-not-attest-SQLite-and-GIF-bytes')
        q.need(original['content']==opened['content'] and original['volume']!=opened['volume'] and
               original['db_inode']!=opened['db_inode'] and set(os.listdir(clone))=={iv.MANIFEST,iv.DB,iv.MEDIA},
               'restored-historical-SQLite-or-referenced-GIF-diverged')
        nodes={}
        for rel,(inode,src_info) in shelf[rid].items():
            f=clone/rel;data,_=iv.fileinfo(f,iv.MAX_DB,private=True)
            q.need(_node(f)!=inode and data==src_info,'restored-member-is-not-a-separate-byte-exact-copy')
            nodes[rel]=[_node(f),data]
        trials[rid]=q.sha(q.canon([opened,nodes,_node(intent),info]))
    q.need(rs.st_ctime_ns==iv.directory(root,private=True).st_ctime_ns,'native-restore-shelf-changed')
    return trials


def _shelves(ct):
    shelf={}
    for rid,row in ct.load()['requests'].items():
        if row['action']=='backup-local':
            q.need(q.match(q.H32,rid) and row['status']=='backup-completed','unresolved-managed-backup')
            point=SITE/BACKUPS/('local-'+rid)
            files=(point/'backup-manifest.json',point/'SQLite.db',*(point/iv.MEDIA).iterdir())
            q.need(len(files)<=66 and len(files)>=3,'no-managed-SQLite-GIF-and-manifest')
            shelf[rid]={f.relative_to(point).as_posix():[_node(f),iv.fileinfo(f,iv.MAX_DB,private=True)[0]] for f in sorted(files)}
            q.need(shelf[rid][iv.MANIFEST][1]['sha256']==row['result_sha256'],
                   'native-storage-protected-backup-manifest-drift')
    q.need(shelf,'no-installed-managed-backup-on-this-VM')
    trials=_restore_shelf(SITE/TRIALS,SITE/BACKUPS,shelf,ct.backup_site())
    return shelf,trials


def _protected(ct,where,observed,reader,cat,current):
    import hosted_owner_guest as owner
    from gfctl.adapters.existing_backup import _stamps
    from gfctl.adapters import single_host_backup as backup,single_host_restore as restore
    q.need((backup.DEST,restore.ROOT)==(BACKUPS,TRIALS) and owner.side(where)==observed,'native-storage-live-workload-drift')
    bound=reader._bound();v=reader.candidates()
    q.need(v['state']=='present' and v['snapshots'],'no-real-stock-v1-automatic-backup-for-storage')
    latest=v['snapshots'][0];sid=latest['snapshot_id'];plan=reader.review(sid,latest['manifest_sha256'])['plan']
    data=plan['data'];stamps=_stamps(reader._root(sid),bound.volume_inode[0],bound.volume_owner)
    q.need(data['media_count']>0 and data['ef_count'] in (90,91,92) and observed['media_count']>0,
           'stock-backup-with-actual-sqlite-ef-and-linked-GIF-required')
    shelf,trials=_shelves(ct)
    excepted=[[_node(path),iv.fileinfo(path,1<<20,private=True)[0]] for path in
              (cat.objects/current,cat.objects/'unknown-protected')]
    return {'protected_digest':q.sha(q.canon([observed,owner.refs(),shelf,trials,latest['manifest_sha256'],data['members'],stamps,excepted])),
            'stock_media_count':data['media_count'],'stock_ef_count':data['ef_count'],'stock_snapshot':sid,
            'stock_manifest_sha256':latest['manifest_sha256'],'durable_v2_backup_count':len(shelf),'protected_restore_count':len(trials),
            'protected_restores_sha256':q.sha(q.canon(trials))}


def run(ct,g,where,observed):
    from gfctl.adapters import single_host_storage as ctl, same_host_cache_cleanup as eng
    from gfctl.adapters.existing_backup import BoundBackupSpace, ExistingBackup
    from gfctl.contracts import digest
    from gfctl.core.locks import ORDER
    from gfctl.core.storage_objects import Catalog
    from gfctl.tui.single_host_ops import _storage_dialog
    import hosted_owner_guest as owner
    role=owner.DATA/'owner.pem';where1,w,p,keys=q.admission()
    doc=q.record(q.read(owner.ARM,16384).removesuffix(b'\n'));arm_bytes=q.sha(q.canon(doc))
    raw=base64.b64decode(doc['grant'],validate=True);sig=base64.b64decode(doc['storage_signature'],validate=True)
    q.need(g==verify_storage_grant(raw,sig,q.read(role,512),keys) and where1==where and
           q.verify(raw,base64.b64decode(doc['owner_signature'],validate=True),q.read(role,512))==g and
           q.verify(raw,base64.b64decode(doc['console_signature'],validate=True),keys[0])==g and
           g['witness_sha256']==p['witness_sha256']==q.sha(q.canon(w)) and
           q.local_binding('boot',ct.boot_id())==where['boot_sha256']==g['boot_sha256'] and
           all(g[k]==where[k] for k in ('machine_sha256','vm_uuid')) and
           ct.state==SITE/'control.json' and owner.side(where)==observed and observed['release']==RELEASES[0],
           'not-the-admitted-installed-v2-Storage-VM')
    # Rebind the exact staged object/ledger at the terminal, not only when the owner session opened.
    # This is read-only. Once Control writes an intent, the immutable plan/lease takes over.
    basis=owner.inspect(where,w,owner.control_code())
    q.need(g['basis_sha256']==q.sha(q.canon(basis)) and 'storage_challenge_sha256' in basis and
           basis['storage_challenge_sha256']==staged_digest(),'reviewed-native-Storage-stage-or-ledger-changed')
    state=ct.load();action=g['action'];req=g['request'];cat=Catalog(CACHE)
    q.need(state['owner']=='v2' and state['active'] is None and not os.path.lexists(ctl.ROOT) and
           (staged_digest() is None if action==ACTIONS[0] else q.match(q.H64,staged_digest())) and
           not os.path.lexists(COMPLETE),'foreign-or-completed-native-Storage')
    vol=owner.VOL/('gf3-analogue-'+where['hostname'][-8:])/'_data'
    vi=_node(vol);q.need(vi==[observed['volume']['mount_device'],observed['volume']['mount_inode']] and vol==vol.resolve(strict=True),
                        'not-the-LAB-data-volume')
    vol_uid=vol.stat().st_uid
    def guard():
        now=int(time.time())
        q.need(os.getuid()==os.geteuid()==0 and g['issued']<=now<g['expires'] and q.read(owner.ARM,16384).rstrip(b'\n')==q.canon(doc).rstrip(b'\n')
               and q.sha(q.canon(doc))==arm_bytes and q.local_binding('boot',ct.boot_id())==g['boot_sha256']
               and q.record(q.read(q.MARKER,2048)).get('vm_uuid')==where['vm_uuid'] and
               ct.load()['owner']=='v2' and ct.load()['generation']==state['generation'] and
               ct.load()['review']==state['review'] and not os.path.lexists(ctl.ROOT) and _node(vol)==vi,
               'expired-or-changed-single-use-native-storage-role')
    def space():
        return BoundBackupSpace('synthetic-lab',where['hostname'],where['machine_sha256'],vol,tuple(vi),vol_uid,VAULT,tuple(_node(VAULT)))
    inputs=originals();guard()
    if action==ACTIONS[0]:
        # Exercise the installed operator's regular, read-only V before there is a registered cleanup namespace.
        # The protected mounts/paths are the witnessed disposable VM's, not production paths or caller input.
        from gfctl.adapters.single_host_storage_usage import collect
        from gfctl.core.storage_scan import filesystems
        reports=[]
        def usage(c):
            q.need(c is ct and not reports,'one-read-only-storage-sample')
            with ct.app_locks() as fds:
                guard();ct.current_v2_ingress();ct.maintenance_idle()
                q.need(owner.side(where)==observed and not os.path.lexists(ROOT),'not-empty-before-read-only-survey')
                report=collect(SimpleNamespace(path=vol,identity=observed['volume']),SITE)
                cats=report['categories']
                q.need(any('data' in v['roles'] for v in report['filesystems']) and
                       all(cats[k]['coverage']=='complete' and cats[k]['allocated_bytes']>0 for k in ('sqlite','media','v1-auto','v2-backups','v2-restore-checks')) and
                       owner.side(where)==observed and ct.load()==state and not os.path.lexists(ROOT),
                       'unproven-actual-native-protected-disk-usage')
                ct._app_locks_held(fds);guard();reports.append(report);return report
        def not_yet_enrolled(c):
            raise ValueError('no-native-Storage-catalog-before-approved-stage')
        q.need(_storage_dialog(ct,SimpleNamespace(usage=usage,view=not_yet_enrolled))==0 and len(reports)==1,
               'installed-native-read-only-V-not-observed')
        if input('Введіть STAGE для одного лабораторного кешу: ').strip()!='STAGE':return None
        with ct.app_locks() as fds:
            ct.current_v2_ingress();ct.maintenance_idle();ct._app_locks_held(fds);guard()
            q.need(ct.load()==state and not os.path.lexists(ROOT) and _free(SITE)>512<<20 and SITE==SITE.resolve(strict=True),
                   'existing-or-busy-native-storage-fixture')
            ROOT.mkdir(mode=0o700);owner.fsync_dir(SITE)
            for path in (CACHE,VAULT,CACHE/'locks'):path.mkdir(mode=0o700)
            for n in ORDER:owner.exclusive(CACHE/'locks'/(n+'.lock'),b'')
            reader=ExistingBackup(space);scan=hashlib.sha256(('native-storage-scan:'+req).encode()).hexdigest()[:32]
            # Only the disposable staging verb makes a real 12 MiB synthetic allocation; not a production estimate.
            old=cat.publish(req,[b'LAB-STORAGE-BLOCK'+bytes(65536-17)]*(SIZE//65536),ttl=0)
            fs,mapping=filesystems({'system':Path('/'),'data':vol,'docker':Path('/var/lib/docker'),'cache':CACHE,'stock-state':SITE})
            q.need(set(mapping)=={'system','data','docker','cache','stock-state'},'unknown-LAB-filesystem')
            cur=cat.publish(scan,[q.canon({'kind':'gfctl-v2-single-host-storage-capacity/1','utc':int(time.time()),'scan':scan,
                                          'volume_roles':mapping,'filesystems':fs})],ttl=86400)
            owner.exclusive(cat.objects/'unknown-protected',b'Never selectable. Native test sentinel.\n')
            with cat.lock(),cat.dirs() as (src,unused):
                d=cat.read();row,=cat.resolve(d,[old],src)
                q.need(d['current']==cur and 8<<20<=row['identity'][5]*512<=16<<20,'native-cache-physical-size-not-witnessed')
            b=eng.RegisteredCache(CACHE,eng.anchor(CACHE),where['machine_sha256'],ct.boot_id(),req,0,state['generation'],q.sha(raw),'isolated-owner-storage')
            images=_images(b,digest(observed),where,observed,inputs)
            signed={'kind':SCOPE,'request':req,'vm':where['vm_uuid'],'generation':state['generation'],'boot':ct.boot_id(),
                    'admission':q.sha(raw),'cache_anchor':list(b.root_identity),'vault':_node(VAULT),'volume':vi,'scan':scan,
                    'stale':old,'current':cur,'stale_inode':row['identity'][:2],'allocated':row['identity'][5]*512,
                    'operator_disk_usage':reports[0], 'ordered_images_sha256':images.signed_set_sha256,**_protected(ct,where,observed,reader,cat,cur),**perm.DENIAL}
            q.need(ct.load()==state and owner.side(where)==observed,'native-storage-stage-state-drift')
            ct._app_locks_held(fds);guard();owner.exclusive(STAGE,q.canon(signed))
        print('LAB_V2_STORAGE_STAGE_READY',flush=True)
        return signed
    saved=q.record(q.read(STAGE,16384));stage_hash=staged_digest()
    q.need(stage_hash==basis['storage_challenge_sha256'],'native-storage-challenge-changed-after-terminal-review')
    q.need(saved['kind']==SCOPE and saved['vm']==where['vm_uuid'] and saved['boot']==ct.boot_id() and
           saved['generation']==state['generation'] and req!=saved['request'] and q.match(q.H64,saved['admission']) and
           saved['volume']==vi and saved['vault']==_node(VAULT),'changed-native-storage-stage')
    def binding():
        guard();a=eng.anchor(CACHE)
        q.need(staged_digest()==stage_hash and list(a)==saved['cache_anchor'] and eng.anchor(ROOT)[2]==a[2]==eng.anchor(VAULT)[2]
               and CACHE==ROOT/'private-cache' and CACHE.resolve(strict=True)==CACHE and not CACHE.is_relative_to(vol)
               and a[:2]!=tuple(vi),'native-cache-root-or-arm-changed')
        return eng.RegisteredCache(CACHE,a,where['machine_sha256'],ct.boot_id(),saved['request'],0,state['generation'],
                                   saved['admission'],'isolated-owner-storage')
    reader=ExistingBackup(space)
    def parts(c,fds,lease):
        q.need(c is ct,'wrong-native-control')
        def read(b,work):
            guard();v=_images(b,work,where,observed,inputs)
            q.need(v.signed_set_sha256==saved['ordered_images_sha256'],'retained-OCI-projections-drift');return v
        class LabOnly(eng.CacheCleanup):
            # Stock registration requires the REAL enrolled host and must still deny this disposable VM.
            # This fixed test registration admits only the triple-signed synthetic cache in the marked guest.
            def _binding(self):return binding()
        return LabOnly(registered=binding,host_locks=lambda:ctl._held(ct,fds),
                       observe=eng.StockProtection(ct,reader,eng.VerifiedImageReader(read),lease))
    def view(c):
        q.need(c is ct,'wrong-native-control')
        with ct.app_locks() as fds:
            op=parts(c,fds,None)
            with op._locked() as (b,catalog,src,hold,same):
                op._idle(catalog,b,src,hold);d=catalog.read();items=catalog.inspect_locked(d,src,registered_limit=256);same()
                q.need(d['current']==saved['current'] and {x['id'] for x in items if x['selectable']}=={saved['stale']},
                       'not-one-exact-staged-disposable-cache')
                return {'scan':saved['scan'],'items':items}
    def plan(c,s,k):
        q.need(c is ct and (s,k)==(saved['scan'],saved['stale']),'native-storage-selection-drift')
        return ctl.plan(ct,s,k,parts=parts)
    completed=[]
    def apply(c,rev,confirm):
        guard()
        q.need(c is ct and not completed and rev['native']['object']==saved['stale'] and rev['native']['scan']==saved['scan']
               and rev['native']['amount_allocated_bytes']==saved['allocated'] and _node(cat.objects/saved['stale'])==saved['stale_inode']
               and confirm=='CLEAN '+saved['stale'],'native-clean-not-exactly-confirmed')
        prior=_protected(ct,where,observed,reader,cat,saved['current'])
        q.need(all(saved[k]==v for k,v in prior.items()),'native-protected-workload-changed')
        start_bytes=_free(CACHE);out=ctl.apply(ct,rev,confirm,parts=parts);delta=_free(CACHE)-start_bytes
        rid=rev['control']['request'];entry=ct.load()['requests'][rid]
        q.need(out['state']=='complete' and out['completed'] is True and not out['replay_allowed'] and entry['status']=='cache-completed'
               and out['estimated_bytes']==saved['allocated'] and out['free_bytes_delta']>=8<<20 and delta>=8<<20 and
               not os.path.lexists(cat.objects/saved['stale']) and prior==_protected(ct,where,observed,reader,cat,saved['current']) and
               ctl.inspect_request(ct,rid,parts=parts)['state']=='complete','no-verified-managed-storage-physical-free')
        result={'kind':SCOPE,'phase':'complete','stage':stage_hash,'terminal_request':req,'control_request':rid,'vm':where['vm_uuid'],
                'same_boot':ct.boot_id(),'owner':'v2','generation':ct.load()['generation'],'object':saved['stale'],
                'allocated_bytes':out['estimated_bytes'],'receipt_free_bytes_delta':out['free_bytes_delta'],'independent_statvfs_delta':delta,
                'current_release':RELEASES[0],'prior_release':RELEASES[1],'ordered_images_sha256':saved['ordered_images_sha256'],
                'operator_disk_usage':saved['operator_disk_usage'],
                'real_v1_source':True,'protected_unchanged':True,'scope':'one-expired-generated-LAB-cache',**prior,**perm.DENIAL}
        owner.exclusive(COMPLETE,q.canon(result));completed.append(result)
        return out
    api=SimpleNamespace(view=view,plan=plan,apply=apply)
    rc=_storage_dialog(ct,api)
    q.need(rc==0 and len(completed)==1,'native-clean-not-completed-via-installed-operator')
    return completed[0]


def terminal(ct,where):
    q.need(ct.state==SITE/'control.json' and q.match(q.H64,staged_digest()),'no-finished-native-storage-stage')
    s=q.record(q.read(STAGE,16384))
    q.need(s['kind']==SCOPE and s['vm']==where['vm_uuid'] and all(s[k] is v for k,v in perm.DENIAL.items()),'unrecognized-native-storage-result')
    if not os.path.lexists(COMPLETE):
        return {'kind':SCOPE,'phase':'staged','stale':s['stale'],'allocated_bytes':s['allocated'],'stage':staged_digest(),
                'request':s['request'],'owner':ct.load()['owner'],'generation':s['generation'],**perm.DENIAL}
    out=q.record(q.read(COMPLETE,16384));row=ct.load()['requests'][out['control_request']]
    q.need(out['kind']==SCOPE and out['phase']=='complete' and out['vm']==where['vm_uuid'] and out['stage']==staged_digest()
           and row['status']=='cache-completed' and row['action']=='storage-clean-one' and out['object']==s['stale'] and
           out['allocated_bytes']==s['allocated'] and not os.path.lexists(CACHE/'storage-v1'/'objects'/s['stale']) and
           all(out[k] is v for k,v in perm.DENIAL.items()),'inconsistent-native-storage-terminal-readback')
    _,reopened=_shelves(ct)  # Also on the explicit readbacks after reboot and handback to v1.
    q.need(len(reopened)==out.get('protected_restore_count')==s.get('protected_restore_count') and
           q.sha(q.canon(reopened))==out.get('protected_restores_sha256')==s.get('protected_restores_sha256'),
           'different-restore-shelf-after-native-cleanup')
    return out
