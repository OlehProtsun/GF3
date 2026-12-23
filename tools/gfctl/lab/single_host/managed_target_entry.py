#!/usr/bin/python3
"""LAB-only, read-only expected-ref entry; never returns a worker, URL or production CI tuple.
The existing signed passive facts prove where we are, not that anyone is a writer.
Only an additional separately scoped signature can request an exact *preview*. The
native single-host transaction still needs an independently admitted LAB effect path.
"""
import contextlib
import os
import sqlite3
import stat
import sys
import time
from dataclasses import dataclass
from pathlib import Path
if __name__=='__main__':sys.path.insert(0,str(Path(__file__).parent))
import qualification as q
import managed_target_fixtures as fx

SCOPE='existing-v1-disposable-expected-ref/1'
REF='refs/gfctl-disposable/stock-oci/'
META=q.MEDIA/'qualification/managed-fixtures'
SIGNER=META/'expected-ref-operator.pem'
REQUEST=q.ROOT/'managed-authority/expected-ref.json'
LEDGER=Path('/var/lib/gf3-deploy/gfctl-same-host-control.json')
PINNED_SCHEMA_READER='f244d2aa346919e379fa11c6da6c468e7f1233486f813a61899f819a05c1cc7b'
TERMINALS={'deploy':{'release-completed','refused-before-live-intent','no-live-intent'},'rollback-image':{'rollback-completed','refused-before-live-intent'},
    'backup-local':{'backup-completed','backup-not-published','refused-before-live-intent'},'storage-clean-one':{'cache-completed','cache-refused','refused-before-live-intent'},
    **{k:{'lifecycle-completed','refused-before-live-intent'} for k in ('app-start','app-stop','app-restart')},
    **{k:{'release-completed','no-live-intent','refused-before-live-intent'} for k in ('legacy-prepare','legacy-engine')}}


def idle(raw,request):
    s=fx.unpack(raw);q.need(q.shape(s,'kind owner generation active review requests') and s['kind']=='gf3-same-host-control-v1' and
      s['owner']=='v2' and type(s['generation']) is int and 0<s['generation']<=4096 and s['active'] is None and q.match(q.H64,s['review']) and
      type(s['requests']) is dict and request not in s['requests'] and len(s['requests'])<=4096,'existing-owner-not-idle-or-request-consumed')
    changes={}
    for rid,row in s['requests'].items():
        q.need(q.match(q.H32,rid) and type(row) is dict and q.match(q.UUID,row.get('boot')) and type(row.get('generation')) is int and
               0<=row['generation']<=s['generation'],'unreadable-existing-receipt')
        action=row.get('action');g=row['generation']
        if action in ('activate-v2','return-v1'):
            q.need(g not in changes and row.get('status')=='applied' and q.match(q.H64,row.get('approval')),'ambiguous-owner-transfer');changes[g]=action
        else:q.need(row.get('status') in TERMINALS.get(action,set()),'existing-operation-not-terminal')
    q.need(list(sorted(changes))==list(range(s['generation'])) and s['generation']%2==1 and all(v==('activate-v2' if g%2==0 else 'return-v1') for g,v in changes.items()),'inactive-or-discontinuous-owner-generation')
    return s['generation'],q.sha(raw)


@dataclass(frozen=True)
class ReviewOnly:
    request:str; action:str; from_sha:str; expected_ref:str; target_artifact:int; ef_before:int; ef_target:int
    def as_record(self):
        return {'kind':'LAB_EXISTING_V1_EXPECTED_REF_ONLY/1','scope':SCOPE,'request':self.request,'action':self.action,'from':self.from_sha,
          'ref':self.expected_ref,'artifact_id':self.target_artifact,'ef_before':self.ef_before,'ef_target':self.ef_target,
          'production_authorized':False,'writer_authorized':False,'release_eligible':False,'effect_performed':False,'rehearsal_passed':False}


def choose(*,request,sig,key,passive_keys,where,witness,passive,now,ledger,runtime,evidence,oci):
    # No public CLI supplies any of these values. Guest entry obtains them only from the
    # already-attested guest/immutable ISO; the unit tests pass explicit component fixtures.
    q.need(len({q.pub_id(k) for k in (*passive_keys,key)})==3 and len(passive_keys)==2,'LAB-roles-not-separate')
    a=q.verify(request,sig,key)
    q.need(q.shape(a,'kind scope product native_bundle_sha256 test_issuer_only production_authorized writer_authorized release_eligible issued expires witness_sha256 request preview vm_uuid machine_sha256 boot_sha256 generation ledger_sha256 runtime_sha256 current target ref archive_sha256') and
       a['kind']=='gfctl-existing-v1-immutable-target/1' and a['scope']==SCOPE and a['product']==q.SOURCE and a['native_bundle_sha256']==fx.NATIVE[2] and
       a['test_issuer_only'] is True and a['production_authorized'] is a['writer_authorized'] is a['release_eligible'] is False,'wrong-target-role-or-release-domain')
    q.need(set(where)==set(('vm_uuid','hostname','machine_sha256','firmware_sha256','boot_sha256','inventory_sha256','runner_sha256')) and
       all(witness.get(k)==v for k,v in where.items()) and q.match(q.UUID,where['vm_uuid']) and q.match(r'gf3ev-adoption-[a-f0-9]{8}',where['hostname']) and
       witness.get('kind')=='gfctl-v1-qualification-hypervisor/1' and witness.get('scope')==q.SCOPE and witness.get('source_sha')==q.SOURCE and
       witness.get('bundle_sha256')==q.BUNDLE and witness.get('production_authorized') is False and witness.get('kvm') is True and
       witness.get('restricted_network') is True and type(witness.get('shared_mounts')) is type(witness.get('default_routes')) is int and witness['shared_mounts']==witness['default_routes']==0 and
       passive.get('kind')=='gfctl-v1-qualification-approval/1' and passive.get('scope')==q.SCOPE and passive.get('verb')=='facts' and
       passive.get('activation_authorized') is passive.get('writer_authorized') is passive.get('production_authorized') is False and
       passive.get('witness_sha256')==a['witness_sha256']==q.sha(q.canon(witness)) and all(a[k]==where[k] for k in ('vm_uuid','machine_sha256','boot_sha256')),
       'not-current-independent-disposable-guest')
    q.need(type(a['issued']) is type(a['expires']) is type(now) is int and max(witness['issued'],passive['issued'])<=a['issued']<=now<a['expires']<=min(witness['expires'],passive['expires'],a['issued']+90) and
       q.match(q.H32,a['request']) and a['request']!='0'*32 and a['preview'] in ('deploy','rollback'),'expired-or-unbound-target-review')
    generation,ledger_hash=idle(ledger,a['request'])
    q.need(type(a['generation']) is int and a['generation']==generation and a['ledger_sha256']==ledger_hash and a['runtime_sha256']==q.sha(q.canon(runtime)) and
       q.shape(runtime,'application_id image_id release ef schema') and q.match(q.H64,runtime['application_id']) and q.match('sha256:'+q.H64,runtime['image_id']) and
       a['current']==runtime['release'] and a['target'] in fx.REVS and a['current'] in fx.REVS and a['ref']==REF+a['target'],'wrong-ledger-or-live-subject')
    old,target=fx.slot(evidence,a['current']),fx.slot(evidence,a['target']);idx=fx.REVS.index(old.release);n=fx.REVS.index(target.release)
    for sl in (old,target):q.need(sl.guest_uuid!=where['vm_uuid'] and q.local_binding('machine',sl.guest_machine)!=where['machine_sha256'],'source-or-native-consumer-is-this-machine')
    q.need(runtime['image_id'] in (old.config,old.platform) and tuple(runtime['ef'])==old.ef_ids and runtime['schema']==old.schema and
       a['archive_sha256']==target.archive and (n==idx+1 if a['preview']=='deploy' else (idx,n)==(4,3) and
       old.schema==target.schema and old.compiled==target.compiled and old.ef_ids==target.ef_ids),'wrong-subject-or-incompatible-rollback')
    q.need(oci(target)==target.archive,'physical-OCI-does-not-match-signed-review')
    return ReviewOnly(a['request'],a['preview'],old.release,REF+target.release,target.artifact,len(old.ef_ids),len(target.ef_ids))


def live(hostname):
    from hosted_managed_release_inputs import COMPAT
    q.need(q.match(r'gf3ev-adoption-[a-f0-9]{8}',hostname) and q.query('/usr/bin/systemctl','is-active','docker.service')=='active' and
           q.query('/usr/bin/systemctl','is-active','containerd.service')=='active','native-workload-not-started')
    volume='gf3-analogue-'+hostname[-8:]
    fmt='{{.Id}}|{{.Image}}|{{index .Config.Labels "org.opencontainers.image.revision"}}|{{.State.Status}}|{{with index .State "Health"}}{{.Status}}{{end}}|{{range .Mounts}}{{if eq .Destination "/data"}}{{.Type}}:{{.Name}}:{{.Source}}{{end}}{{end}}'
    fields=q.query('/usr/bin/docker','--host=unix:///run/docker.sock','container','inspect','--format',fmt,'--','gf3-gf3-app-1').split('|')
    path=Path('/var/lib/docker/volumes')/volume/'_data'/'SQLite.db'
    q.need(len(fields)==6 and q.match(q.H64,fields[0]) and q.match('sha256:'+q.H64,fields[1]) and fields[2] in (*fx.REVS,COMPAT) and fields[3:5]==['running','healthy'] and
           fields[5]=='volume:'+volume+':'+str(path.parent) and path==path.resolve(strict=True),'different-disposable-workload-or-mount')
    st=path.lstat();q.need(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and 0<st.st_size<=128<<20,'not-disposable-active-db')
    # Reviewed common EF reader is immutable ISO source, pinned independently of candidate application.
    raw=q.read(META/'migrations-reader.py',1<<20);q.need(q.sha(raw)==PINNED_SCHEMA_READER,'different-immutable-schema-reader')
    namespace={'__name__':'gfctl_fixed_ef_reader'};exec(compile(raw,'<fixed-ef-reader>','exec'),namespace)
    with contextlib.closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
        db.execute('pragma query_only=ON');db.execute('pragma trusted_schema=OFF');db.execute('begin')
        ids=namespace['read_history'](db);schema=namespace['schema_stamp'](db)
    q.need(os.path.samestat(st,path.lstat()) and len(ids)<=128 and all(type(i) is str and 0<len(i)<180 for i in ids),'disposable-data-changed')
    return {'application_id':fields[0],'image_id':fields[1],'release':fields[2],'ef':ids,'schema':schema}


def guest_entry():
    q.need(len(sys.argv)==1 and Path(__file__)==q.MEDIA/'qualification/managed_target_entry.py','fixed-readonly-lab-entry-only')
    where,w,p,keys=q.admission()  # actual QMP, read-only media, SSH, role, boot, marker and no-egress checks.
    req=q.read(REQUEST,8192);sig=q.read(REQUEST.with_suffix('.json.sig'),128);key=q.read(SIGNER,512)
    raw=q.read(META/'native.zip',fx.NATIVE[1]);q.need(stat.S_IMODE(LEDGER.lstat().st_mode)==0o600,'not-private-lab-ledger');ledger=q.read(LEDGER,2<<20)
    start=live(where['hostname']);out=choose(request=req,sig=sig,key=key,passive_keys=keys,where=where,witness=w,passive=p,now=int(time.time()),
                                    ledger=ledger,runtime=start,evidence=raw,oci=fx.iso_oci)
    q.need(q.guest()==where and live(where['hostname'])==start and q.read(LEDGER,2<<20)==ledger and q.read(REQUEST,8192)==req and
           int(time.time())<min(w['expires'],p['expires'],q.record(req)['expires']),'state-changed-during-target-preview')
    return out.as_record()


if __name__=='__main__':
    try:print(q.canon(guest_entry()).decode('ascii'))
    except (ValueError,OSError,RuntimeError,KeyError,TypeError,sqlite3.Error,__import__('subprocess').SubprocessError):
        print('{"kind":"LAB_TARGET_REFUSED","writer_authorized":false}');sys.exit(3)
