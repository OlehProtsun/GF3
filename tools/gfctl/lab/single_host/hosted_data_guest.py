#!/usr/bin/python3
"""One fixed, independently signed disposable copy/cache rehearsal. No general command or operator key exposure."""
import base64
import contextlib
import json
import os
import sqlite3
import sys
import time
from pathlib import Path
if __name__=='__main__':sys.path.insert(0,str(Path(__file__).parent))
import qualification as q
import managed_target_fixtures as fx
import managed_target_entry as entry
import managed_backup_witness as independent
import hosted_data_effects as eff

SELF=q.MEDIA/'qualification/hosted_data_guest.py';MD=entry.META;KEY=MD/'data-rehearsal.pem'
PROGRAMS=('qualification.py','managed_target_fixtures.py','managed_target_entry.py','managed_backup_witness.py','hosted_data_effects.py','hosted_data_guest.py','hosted_compose_probe.py')


def material(where):
    seen=entry.live(where['hostname']);ev=q.read(MD/'native.zip',fx.NATIVE[1]);old,new=[fx.slot(ev,k) for k in fx.REVS[:2]]
    q.need(seen['release']==old.release and seen['image_id'] in (old.config,old.platform) and tuple(seen['ef'])==old.ef_ids and seen['schema']==old.schema and
           all(s.guest_uuid!=where['vm_uuid'] and q.local_binding('machine',s.guest_machine)!=where['machine_sha256'] for s in (old,new)), 'not-real-existing-v1-immutable-incumbent')
    path=Path('/var/lib/docker/volumes')/('gf3-analogue-'+where['hostname'][-8:])/'_data';before=independent.basis(path);cont=before['content']
    q.need(cont['refs'] and all(entry[0]==migration for entry,migration in zip(cont['ef'],old.ef_ids,strict=True)), 'not-physical-source-data')
    kernel=fx.unpack(q.read(MD/'data-core-inventory.json',8192));q.need(kernel.get('product')==q.SOURCE and q.match(q.H64,kernel.get('zip_sha256')),'wrong-data-core-package')
    projection={'kind':'LAB_INCUMBENT_PREVIEW_NOT_MANAGEMENT/1','source_sha':q.SOURCE,'vm_uuid':where['vm_uuid'],'release':old.release,'current_container':seen['application_id'],
      'runtime_sha256':q.sha(q.canon(seen)),'db_inode':before['db_inode'],'volume':before['volume'],'source_basis_sha256':independent.digest(before),
      'logical_db_sha256':cont['logical_db_sha256'],'ef_count':len(old.ef_ids),'ef_ids_sha256':independent.digest([r[0] for r in cont['ef']]),'schema':old.schema,
      'media_set_sha256':independent.digest(cont['media']),'media_count':len(cont['media']),'referenced':len(cont['refs']),'target_ref':entry.REF+new.release,
      'guest_programs_sha256':q.sha(q.canon({n:q.sha(q.read(SELF.parent/n,160<<10)) for n in PROGRAMS})),
      'data_role_sha256':q.sha(q.read(KEY,512)),'target_archive_sha256':new.archive,'target_artifact':new.artifact,'core_zip_sha256':kernel['zip_sha256'],'production_authorized':False,'writer_authorized':False,'release_eligible':False}
    return path,before,(old,new),projection


def data_core(sha):
    raw=q.read(MD/'fixed-data-core.zip',2<<20);q.need(q.sha(raw)==sha,'data-core-bytes-differ-from-reviewed-package')
    @contextlib.contextmanager
    def loaded():
        with q.sealed(raw) as (fd,):
            at='/proc/self/fd/'+str(fd);q.need(not any(n=='gfctl' or n.startswith('gfctl.') for n in sys.modules),'foreign-workload-module-loaded');sys.path.insert(0,at)
            try:
                from gfctl.core import backup,backup_fs,storage_objects
                q.need(all(m.__file__.startswith(at+'/') for n,m in sys.modules.items() if n=='gfctl' or n.startswith('gfctl.')),'unbound-stock-data-effects')
                yield backup,backup_fs,storage_objects.Catalog
            finally:sys.path.remove(at)
    return loaded()


def run():
    q.need(len(sys.argv)==1 and Path(__file__)==SELF and sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode,'immutable-data-rehearsal-only')
    raw=sys.stdin.buffer.read(16385);q.need(0<len(raw)<=16384,'bounded-guest-data-envelope-required');args=q.record(raw)
    q.need(q.shape(args,'verb grant signature binding console_signature') and args['verb'] in ('basis','compose-config','capture-and-stage-cache','clean-one-created-cache'),'unknown-data-rehearsal-request')
    where,w,p,keys=q.admission();q.need(p['verb']=='facts','fresh-passive-facts-required')
    if args['verb']=='compose-config':
        q.need(args['grant'] is args['signature'] is args['binding'] is args['console_signature'] is None,'read-only-parser-has-no-grant')
        import hosted_compose_probe
        return hosted_compose_probe.run()
    live,before,slots,projection=material(where)
    if args['verb']=='basis':
        q.need(args['grant'] is args['signature'] is args['binding'] is args['console_signature'] is None,'read-only-basis-has-no-grant')
        q.need(fx.iso_oci(slots[1])==slots[1].archive,'native-target-archive-not-on-immutable-media');return projection
    signed=base64.b64decode(args['grant'],validate=True);sig=base64.b64decode(args['signature'],validate=True);pub=q.read(KEY,512)
    link=base64.b64decode(args['binding'],validate=True);link_sig=base64.b64decode(args['console_signature'],validate=True)
    q.need(q.pub_id(pub)!=q.pub_id(q.read(entry.SIGNER,512)),'preview-and-private-data-role-mixed')
    def guard():
        where2,w2,p2,k2=q.admission();q.need(where2==where and w==w2 and p==p2 and keys==k2,'current-native-facts-changed')
        g=eff.check_grant(signed,sig,pub,k2,w2,p2,where2,int(time.time()),projection,link,link_sig)
        q.need(g['verb']==args['verb'] and material(where2)[-1]==projection,'native-data-subject-changed');return True
    g=eff.check_grant(signed,sig,pub,keys,w,p,where,int(time.time()),projection,link,link_sig);q.need(g['verb']==args['verb'],'changed-data-operation');guard()
    with data_core(projection['core_zip_sha256']) as core:
        if g['verb']=='capture-and-stage-cache':return eff.staged(eff.ROOT,live,before,slots,g['request'],eff.LOCKS,guard,*core)
        return eff.cleaned(eff.ROOT,live,before,g['request'],g['challenge_sha256'],eff.LOCKS,guard,*core)


if __name__=='__main__':
    try:print(q.canon(run()).decode('ascii'))
    except (ValueError,TypeError,KeyError,OSError,RuntimeError,ImportError,sqlite3.Error,__import__('subprocess').SubprocessError) as fault:
        why=str(fault) if q.match(r'[a-z0-9-]{1,95}',str(fault)) else type(fault).__name__
        print(q.canon({'kind':'LAB_DATA_REFUSED','reason':why,'production_authorized':False}).decode());sys.exit(3)
