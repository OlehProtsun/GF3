"""Hosted private QMP console signs only a baseline-specific copy and a separately observed one-item clean.
The ISO package contains no private keys, provider token, production reference or management role.
"""
import base64
import hashlib
import io
import json
import os
import secrets
import sys
import time
import zipfile
from pathlib import Path
import qualification as q
import managed_target_fixtures as fx
from managed_target_entry import META,REF
from hosted_data_effects import SCOPE,console_binding
from hosted_data_guest import PROGRAMS
from hosted_scope import require_hosted

CORE=('gfctl/__init__.py','gfctl/contracts/__init__.py','gfctl/core/__init__.py','gfctl/core/backup.py','gfctl/core/backup_fs.py',
      'gfctl/core/lab.py','gfctl/core/locks.py','gfctl/core/storage_objects.py')


def archive(checked,repo):
    q.need(checked('/usr/bin/git','-C',repo,'rev-parse','HEAD').decode().strip()==q.SOURCE,'exact-current-checkout-is-required')
    stream=io.BytesIO();inventory={}
    with zipfile.ZipFile(stream,'w',compression=zipfile.ZIP_STORED) as z:
        for path in CORE:
            raw=checked('/usr/bin/git','-C',repo,'show',q.SOURCE+':tools/gfctl/'+path);q.need(len(raw)<=512<<10,'unexpected-pinned-kernel-size')
            info=zipfile.ZipInfo(path,(2020,1,1,0,0,0));info.external_attr=0o100444<<16;z.writestr(info,raw);inventory[path]=q.sha(raw)
    raw=stream.getvalue();return raw,{'product':q.SOURCE,'files':inventory,'zip_sha256':q.sha(raw)}


def media(a,state,checked,save):
    root=require_hosted();q.need(a.tree==root/'gf3-r4-v1-qualification-kvm/second-media' and state==a.tree.parent/'test-authority','not-native-isolated-v1-data-job')
    qual=a.tree/'qualification';target=qual/'managed-fixtures';q.need(target.is_dir() and len(list((qual/'keys').glob('*.pem')))>=2,'missing-disposable-inputs')
    for name in ('hosted_data_guest.py','hosted_data_effects.py','hosted_compose_probe.py'):save(qual/name,(Path(__file__).parent/name).read_bytes())
    raw,index=archive(checked,Path.cwd()/'product');save(target/'fixed-data-core.zip',raw);save(target/'data-core-inventory.json',q.canon(index))
    key=state/'data-rehearsal';q.need(not os.path.lexists(key),'do-not-reuse-data-role');checked('/usr/bin/openssl','genpkey','-algorithm','ED25519','-out',key)
    public=checked('/usr/bin/openssl','pkey','-in',key,'-pubout')
    others=[(qual/'keys'/n).read_bytes() for n in ('hypervisor.pem','operator.pem')]+[(target/'expected-ref-operator.pem').read_bytes()]
    q.need(len({q.pub_id(v) for v in [public,*others]})==4,'data-signer-not-distinct');save(target/'data-rehearsal.pem',public)


def exercise(a,keys,ssh,refresh,prove,first,basis,logs,sign):
    rid=secrets.token_hex(16)
    def send(verb,g=None,link=None):
        s=q.canon(g) if g else None;payload={'verb':verb,'grant':base64.b64encode(s).decode() if s else None,
             'signature':base64.b64encode(sign(keys,'data-rehearsal',s)).decode() if s else None,
             'binding':base64.b64encode(link).decode() if link else None,'console_signature':base64.b64encode(sign(keys,'hypervisor',link)).decode() if link else None}
        r=ssh('sudo -n /usr/bin/python3 -I -S -B /run/gfctl-v1-fixture/qualification/hosted_data_guest.py',stdin=q.canon(payload),limit=110,check=False)
        q.need(r is not None and 0<len(r.stdout)<8192,'no-bounded-native-data-result');out=q.record(r.stdout.strip())
        if r.returncode!=0:raise ValueError('native-data-'+(out['reason'] if q.match(r'[a-z0-9-]{1,64}',out.get('reason')) else 'refused'))
        return out
    projection=None
    def authorize(verb,challenge):
        nonlocal projection
        t,p=refresh();proof=prove();pp=send('basis');now=int(time.time())
        q.need(pp['source_sha']==q.SOURCE and pp['vm_uuid']==proof['vm_uuid']==t['vm_uuid'] and pp['release']==first['release']==fx.REVS[0] and
          pp['current_container']==first['app'] and pp['source_basis_sha256']==basis['basis_sha256'] and pp['logical_db_sha256']==basis['logical_sqlite_sha256'] and
          pp['ef_ids_sha256']==basis['ef_ids_sha256'] and pp['schema']=='409025dbfc4154af603c0966cc9f5f390b5cf0ee4560695dab43deab6a002263' and pp['media_set_sha256']==basis['media_set_sha256'] and
          pp['db_inode']==basis['db_inode'] and pp['target_ref']==REF+fx.REVS[1] and pp['target_artifact']==17449959734 and
          pp['target_archive_sha256']=='c7d60f2ea908b9cc8ce062d784db229f80a2a9f287587df004c8bd1839c97a29' and
          all(pp[k] is False for k in ('production_authorized','writer_authorized','release_eligible')) and (projection is None or pp==projection),'console-and-incumbent-data-disagree')
        projection=pp;deadline=min(now+75,p['expires'],t['expires']);q.need(now+25<=deadline,'insufficient-live-grant-lifetime')
        g={'kind':'gfctl-existing-v1-test-data-request/1','scope':SCOPE,'product':q.SOURCE,'test_issuer_only':True,'production_authorized':False,
           'workload_writer_authorized':False,'release_eligible':False,**{k:t[k] for k in ('vm_uuid','machine_sha256','boot_sha256')},'witness_sha256':q.sha(q.canon(t)),
           'issued':now,'expires':deadline,'verb':verb,'request':rid,'basis_sha256':q.sha(q.canon(pp)),'challenge_sha256':challenge}
        media=a.tree/'qualification';key=(media/'managed-fixtures/data-rehearsal.pem').read_bytes()
        exact_code=q.sha(q.canon({n:q.sha((media/n).read_bytes()) for n in PROGRAMS}));index=q.record((media/'managed-fixtures/data-core-inventory.json').read_bytes())
        q.need(pp['guest_programs_sha256']==exact_code and pp['data_role_sha256']==q.sha(key) and pp['core_zip_sha256']==index['zip_sha256'] and index['product']==q.SOURCE,
          'console-refuses-different-key-or-native-effect-code')
        return send(verb,g,q.canon(console_binding(q.canon(g),g,key,pp)))
    c=authorize('capture-and-stage-cache',None);q.need(c['kind']=='LAB_EXISTING_V1_DATA_STAGE/1' and c['source_basis']==projection['source_basis_sha256'] and
      c['request']==rid and c['ownership_transferred'] is False and c['allocated']>=8<<20 and c['current']!=c['stale'] and q.match(q.H64,c['manifest_sha256']), 'not-distinct-native-backup-and-cache')
    # This separate second approval is for the precise current inode, data point and cache only.
    result=authorize('clean-one-created-cache',q.sha(q.canon(c)))
    q.need(result['kind']=='LAB_NATIVE_EXISTING_V1_SHARED_DATA_CORES/1' and result['manifest_sha256']==c['manifest_sha256'] and
      result['request']==rid and result['approval']==q.sha(q.canon(c)) and result['ef_count']==projection['ef_count'] and
      result['media_count']==projection['media_count'] and result['referenced']==projection['referenced'] and result['statvfs_delta']>=8<<20 and
      result['all_data_unchanged'] is result['copy_reopened_before_and_after'] is True and
      all(result[k] is False for k in ('existing_v1_ownership_transferred','installed_managed_operator_tested','application_deployed','independent_restore_tested','production_authorized')),
      'unverified-native-data-terminal')
    refresh();compose=send('compose-config');q.need(compose['kind']=='LAB_NATIVE_DAEMONLESS_COMPOSE_NORMALIZATION/1' and compose['release_qualified'] is False,'unexpected-compose-rehearsal-scope')
    return {**result,'daemonless_compose':compose,'source':q.SOURCE,'vm_uuid':projection['vm_uuid'],'incumbent_v1_release':projection['release'],'data_basis_sha256':projection['source_basis_sha256'],
       'kernel_sha256':projection['core_zip_sha256'],'immutable_lab_target':projection['target_ref'],'canonical_production_ci_claimed':False}
