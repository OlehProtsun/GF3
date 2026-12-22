"""Physical LAB-only effects. No Control owner, release action, remote target, global deletion or production path.
A pre-existing-admitted v1 workload is read-only. Only a fixed, disposable test shelf/cache is writable.
"""
import contextlib
import fcntl
import json
import os
import stat
import time
from pathlib import Path
import qualification as q
import managed_backup_witness as independent

SCOPE='existing-v1-disposable-data-effects/1'
ROOT=Path('/var/lib/gfctl-existing-v1-data-rehearsal-lab')
LOCKS=(Path('/var/lib/gf3-deploy/gfctl-prepare.lock'),Path('/run/lock/gf3-prod-deploy.lock'))
CACHE_SIZE=12<<20

@contextlib.contextmanager
def held(paths):
    with contextlib.ExitStack() as stack:
        fds=[]
        for p in paths:
            q.need(p.is_absolute() and p==p.resolve(strict=True),'existing-v1-lock-redirected')
            fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC);stack.callback(os.close,fd);st=os.fstat(fd)
            q.need(stat.S_ISREG(st.st_mode) and st.st_uid==os.geteuid() and st.st_nlink==1 and not st.st_mode&0o022 and os.path.samestat(p.lstat(),st),'different-existing-v1-lock')
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB);fds.append((fd,p))
        def guard():
            q.need(all(os.path.samestat(os.fstat(fd),p.lstat()) and p.resolve(strict=True)==p for fd,p in fds),'existing-v1-lock-changed')
        guard();yield guard


def console_binding(raw,role,key,projection):
    return {'kind':'gfctl-disposable-qmp-data-role/1','scope':SCOPE,'product':q.SOURCE,
      'request_sha256':q.sha(raw),'witness_sha256':role['witness_sha256'],'data_role_sha256':q.sha(key),
      'guest_programs_sha256':projection['guest_programs_sha256'],'core_zip_sha256':projection['core_zip_sha256'],
      'vm_uuid':role['vm_uuid'],'boot_sha256':role['boot_sha256'],'expires':role['expires'],
      'incumbent_read_only':True,'private_test_subtree_only':True,'production_authorized':False,'writer_authorized':False}


def check_grant(raw,sig,key,old_keys,w,a,where,now,projection,link,link_sig):
    q.need(len(old_keys)==2 and len({q.pub_id(k) for k in (*old_keys,key)})==3,'separate-disposable-data-role-required')
    g=q.verify(raw,sig,key)
    q.need(q.shape(g,'kind scope product test_issuer_only production_authorized workload_writer_authorized release_eligible vm_uuid machine_sha256 boot_sha256 witness_sha256 issued expires verb request basis_sha256 challenge_sha256') and
       g['kind']=='gfctl-existing-v1-test-data-request/1' and g['scope']==SCOPE and g['product']==q.SOURCE and g['test_issuer_only'] is True and
       g['production_authorized'] is g['workload_writer_authorized'] is g['release_eligible'] is False and q.match(q.H32,g['request']) and g['request']!='0'*32,
       'wrong-disposable-data-request')
    q.need(w['scope']==a['scope']==q.SCOPE and w['kind']=='gfctl-v1-qualification-hypervisor/1' and w['production_authorized'] is False and
       w['kvm'] is w['restricted_network'] is True and type(w['default_routes']) is type(w['shared_mounts']) is int and w['default_routes']==w['shared_mounts']==0
       and a['verb']=='facts' and a['writer_authorized'] is a['activation_authorized'] is a['production_authorized'] is False and all(w[k]==where[k] for k in where)
       and all(g[k]==where[k] for k in ('vm_uuid','machine_sha256','boot_sha256')) and g['witness_sha256']==a['witness_sha256']==q.sha(q.canon(w)),
       'not-current-disposable-console')
    q.need(type(now) is type(g['issued']) is type(g['expires']) is int and max(a['issued'],w['issued'])<=g['issued']<=now<g['expires']<=min(w['expires'],a['expires'],g['issued']+90) and
       g['basis_sha256']==q.sha(q.canon(projection)) and g['verb'] in ('capture-and-stage-cache','clean-one-created-cache') and
       (g['challenge_sha256'] is None if g['verb']=='capture-and-stage-cache' else q.match(q.H64,g['challenge_sha256'])), 'changed-data-scope-or-stale-request')
    # Passive QMP facts alone cannot authorize even this limited test effect. Explicitly
    # bind the separate data signer AND its guard/core bytes to this exact console request.
    seal=q.verify(link,link_sig,old_keys[0]);q.need(q.match(q.H64,projection.get('guest_programs_sha256')) and q.match(q.H64,projection.get('core_zip_sha256')) and
         projection.get('data_role_sha256')==q.sha(key) and seal==console_binding(raw,g,key,projection),'data-role-was-not-independently-bound-by-QMP')
    return g


def bytes_free(p):
    v=os.statvfs(p);return v.f_bavail*v.f_frsize

def fsnode(p):
    s=p.lstat();return [s.st_dev,s.st_ino]

def saved(fs,p,doc):
    with fs.new_file(p) as out:out.write(q.canon(doc));out.flush();os.fsync(out.fileno())
    fs.sync_dir(p.parent)


def staged(root,live,before,slots,req,lockpaths,check,backup,fs,Catalog):
    """Use exactly the two shared physical cores, with no synthetic Control owner or mocked Docker identity."""
    with held(lockpaths) as lease:
        def guard(): lease();q.need(check() is True,'existing-v1-data-grant-changed');return True
        guard();q.need(not os.path.lexists(root) and root.is_absolute() and root.parent==root.parent.resolve(strict=True) and
                       q.match(q.H32,req) and before==independent.basis(live) and not root.is_relative_to(live) and not live.is_relative_to(root) and bytes_free(root.parent)>512<<20,
                       'trial-already-exists-or-source-is-ambiguous')
        # Exclusive root also prevents blind retry after an interrupted or partly published run.
        root.mkdir(mode=0o700);fs.private(root,True);fs.sync_dir(root.parent)
        vault=fs.mkdir(root,'local-backups');cache=fs.mkdir(root,'private-test-cache');guard()
        point=backup.capture(vault,live/'SQLite.db',release=slots[0].release,image_digest=slots[0].platform,kind='full-dr',source_guard=guard)
        manifest=backup.manifest_digest(point);doc=backup.verify(point,manifest);after=independent.basis(point,sealed=True)
        q.need(doc['backup_type']=='full-dr' and doc['compatibility']['release']==slots[0].release and after['content']==before['content'] and
               before['db_inode']!=after['db_inode'] and before==independent.basis(live),'real-copy-differs-from-incumbent')
        # This fresh tree contains no incumbent or other user's cache. The producer registers
        # one disposable allocation, supersedes it and leaves an independent unregistered sentinel.
        cat=Catalog(cache);chunk=b'GF3-LAB-ONLY-DISK-BLOCK\n'*256;size=(CACHE_SIZE//len(chunk))*len(chunk)
        stale=cat.publish(req,[chunk]*(size//len(chunk)),ttl=0);current=cat.publish('0'*32 if req!='0'*32 else '1'*32,[b'CURRENT-LAB-SENTINEL'])
        probe=cat.objects/'unknown-protected';saved(fs,probe,{'scope':'protect-even-if-not-registered'})
        with cat.lock(),cat.dirs() as (src,hold):
            d=cat.read();row,=cat.resolve(d,[stale],src);protected=cat.exact(d,current,src,rehash=True)
            q.need(d['current']==current and len(d['items'])==2 and row['identity'][2]==size and row['identity'][5]*512>=8<<20,'cache-not-allocated-or-not-superseded')
        challenge={'kind':'LAB_EXISTING_V1_DATA_STAGE/1','request':req,'source_basis':independent.digest(before),'point':point.name,'manifest_sha256':manifest,
                  'vault_node':fsnode(vault),'point_node':fsnode(point),'cache_node':fsnode(cache),'stale':stale,'stale_sha256':row['sha256'],'stale_node':row['identity'][:2],
                  'allocated':row['identity'][5]*512,'current':current,'current_sha256':protected['sha256'],'current_node':fsnode(cat.objects/current),
                  'unknown_sha256':fs.digest_file(probe)[1],'unknown_node':fsnode(probe),'effect_scope':SCOPE,'ownership_transferred':False}
        guard();saved(fs,root/'stage.json',challenge);return challenge


def cleaned(root,live,before,req,approved,lockpaths,check,backup,fs,Catalog):
    with held(lockpaths) as lease:
        def guard():lease();q.need(check() is True,'existing-v1-data-grant-changed');return True
        guard();fs.private(root,True);s=fs.read_json(fs.private(root/'stage.json'))
        q.need(q.sha(q.canon(s))==approved and s['kind']=='LAB_EXISTING_V1_DATA_STAGE/1' and s['request']==req and s['ownership_transferred'] is False and
               s['source_basis']==independent.digest(before) and before==independent.basis(live),'unapproved-or-changed-single-cache-challenge')
        # A second execution is never admitted, including a retry after the unlink but before result publication.
        saved(fs,root/'clean-intent.json',{'request':req,'approval':approved})
        vault=root/'local-backups';point=vault/fs.leaf(s['point']);cache=root/'private-test-cache';cat=Catalog(cache);probe=cat.objects/'unknown-protected'
        def verify():
            guard();q.need(fsnode(vault)==s['vault_node'] and fsnode(point)==s['point_node'] and fsnode(cache)==s['cache_node'] and
               backup.manifest_digest(point)==s['manifest_sha256'] and independent.basis(point,sealed=True)['content']==before['content'] and
               fsnode(probe)==s['unknown_node'] and fs.digest_file(probe)[1]==s['unknown_sha256'] and
               fsnode(cat.objects/s['current'])==s['current_node'] and fs.digest_file(cat.objects/s['current'])[1]==s['current_sha256'] and
               independent.basis(live)==before,'protected-lab-data-drift');backup.verify(point,s['manifest_sha256'])
        verify()
        with cat.lock(),cat.dirs() as (src,hold):
            d=cat.read();q.need(set(d['items'])=={s['stale'],s['current']} and d['current']==s['current'],'unrecognized-catalog-or-inode')
            row,=cat.resolve(d,[s['stale']],src);q.need(row['sha256']==s['stale_sha256'] and row['identity'][:2]==s['stale_node'] and row['identity'][5]*512==s['allocated'],'cache-inode-changed')
            free=bytes_free(cache)
            cat.remove_one(src,hold,req,row,before_unlink=verify)
            delta=bytes_free(cache)-free;del d['items'][s['stale']];cat.save(d)
        verify();q.need(not os.path.lexists(cat.objects/s['stale']) and delta>=8<<20 and len(cat.inspect())==2,'actual-disk-space-or-protection-not-witnessed')
        result={'kind':'LAB_NATIVE_EXISTING_V1_SHARED_DATA_CORES/1','request':req,'approval':approved,'manifest_sha256':s['manifest_sha256'],
              'ef_count':len(before['content']['ef']),'media_count':len(before['content']['media']),'referenced':len(before['content']['refs']),
              'all_data_unchanged':True,'copy_reopened_before_and_after':True,'allocated_bytes':s['allocated'],'statvfs_delta':delta,
              'old_and_current_cache_provenance_checked':True,'existing_v1_ownership_transferred':False,'installed_managed_operator_tested':False,
              'application_deployed':False,'independent_restore_tested':False,'production_authorized':False}
        saved(fs,root/'clean-terminal.json',result);return result
