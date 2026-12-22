"""LAB-only exact-ref contracts. These tests do not activate any managed VM."""
import io
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'lab/single_host'))
import qualification as q
import managed_target_entry as e
import managed_target_fixtures as f
from test_single_host_v1_qualification import NOW,records


def opts():
    z=os.getenv('GFCTL_TEST_NATIVE_EXPORT');src=os.getenv('GFCTL_TEST_SYNTHETIC_GOLDEN')
    return (Path(z) if z else None,Path(src) if src else None)


@unittest.skipUnless(opts()[0],'requires original, double-signed hosted native-OCI receipts')
class Targets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw=opts()[0].read_bytes();cls.slots=[f.slot(cls.raw,r) for r in f.REVS]
    def setUp(self):
        self.tmp=Path(self.enterContext(tempfile.TemporaryDirectory()));self.keys={}
        for k in ('hypervisor','passive','preview','untrusted'):
            self.cmd('genpkey','-algorithm','ED25519','-out',k);self.keys[k]=self.cmd('pkey','-in',k,'-pubout')
        self.w,self.p,self.seen=records();self.p.update(verb='facts',action=None,request_id=None,placement_expires=None,plan_sha256=None)
        wr,pr=q.canon(self.w),q.canon(self.p)
        self.w,self.p=q.bound(wr,self.sig('hypervisor',wr),self.keys['hypervisor'],pr,self.sig('passive',pr),self.keys['passive'],self.seen,NOW)
        self.ledger={'kind':'gf3-same-host-control-v1','generation':1,'owner':'v2','active':None,'review':'0'*64,'requests':{
             '2'*32:{'action':'activate-v2','target':None,'generation':0,'boot':'11111111-2222-3333-4444-555555555555','issued':NOW-20,'approval':'f'*64,'status':'applied'}}}
        self.reset(1,2)
    def cmd(self,*args):return subprocess.check_output(['/usr/bin/openssl',*args],cwd=self.tmp,env=q.ENV,stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5)
    def sig(self,k,data):
        (self.tmp/'body').write_bytes(data);return self.cmd('pkeyutl','-sign','-rawin','-inkey',k,'-in','body')
    def reset(self,old,new,action='deploy'):
        o,n=self.slots[old],self.slots[new];self.runtime={'application_id':'2'*64,'image_id':o.platform,'release':o.release,'ef':list(o.ef_ids),'schema':o.schema}
        self.a={'kind':'gfctl-existing-v1-immutable-target/1','scope':e.SCOPE,'product':q.SOURCE,'native_bundle_sha256':f.NATIVE[2],'test_issuer_only':True,
          'production_authorized':False,'writer_authorized':False,'release_eligible':False,'issued':NOW,'expires':NOW+45,'witness_sha256':q.sha(q.canon(self.w)),
          'request':'f'*32,'preview':action,**{k:self.seen[k] for k in ('vm_uuid','boot_sha256','machine_sha256')},'generation':1,'ledger_sha256':q.sha(q.canon(self.ledger)),
          'runtime_sha256':q.sha(q.canon(self.runtime)),'current':o.release,'target':n.release,'ref':e.REF+n.release,'archive_sha256':n.archive}
    def run_review(self,a=None,sign='preview',as_key='preview',**kw):
        m=q.canon(self.a if a is None else a);args={'request':m,'sig':self.sig(sign,m),'key':self.keys[as_key],
           'passive_keys':[self.keys['hypervisor'],self.keys['passive']],'where':self.seen,'witness':self.w,'passive':self.p,'ledger':q.canon(self.ledger),
           'runtime':self.runtime,'now':NOW,'evidence':self.raw,'oci':lambda s:s.archive};args.update(kw);return e.choose(**args)
    def test_scoped_preview_uses_historic_artifacts_never_attests_canonical_ci_or_write(self):
        history=[]
        for old,new,action in [(0,1,'deploy'),(1,2,'deploy'),(2,3,'deploy'),(3,4,'deploy'),(4,3,'rollback')]:
            self.reset(old,new,action);r=self.run_review();self.assertIsInstance(r,e.ReviewOnly);doc=r.as_record()
            self.assertEqual(doc['ref'],e.REF+self.slots[new].release);history.append((r.ef_before,r.ef_target))
            self.assertTrue(all(doc[k] is False for k in ('writer_authorized','production_authorized','release_eligible','effect_performed','rehearsal_passed')))
            with self.assertRaises(TypeError):tuple(r)
        self.assertEqual(history,[(90,90),(90,91),(91,92),(92,92),(92,92)])
    def test_requires_fresh_new_signature_not_qmp_observer_or_other_public_key(self):
        for sign,key in [('passive','passive'),('hypervisor','hypervisor'),('untrusted','preview'),('preview','untrusted')]:
            with self.subTest(key=key,sign=sign),self.assertRaises(ValueError):self.run_review(sign=sign,as_key=key)
        for k,val in [('scope','production'),('kind','gfctl-live-placement-approval/1'),('production_authorized',True),('writer_authorized',True),('release_eligible',True),('test_issuer_only',False),('product','a'*40),('native_bundle_sha256','0'*64)]:
            with self.subTest(k=k),self.assertRaises(ValueError):self.run_review({**self.a,k:val})
    def test_historical_native_subject_substitution_ref_replay_candidate_or_downgrade_refuses(self):
        for k,val in [('ref','refs/heads/PROD2'),('ref','refs/heads/codex/gfctl'),('target','a'*40),('target',self.slots[-1].release),('archive_sha256','1'*64),('generation',3),('request','0'*32),('request','2'*32),('ledger_sha256','0'*64),('runtime_sha256','f'*64),('boot_sha256','9'*64),('vm_uuid','12345678-1000-0000-0000-000000000001')]:
            with self.subTest(k=k),self.assertRaises(ValueError):self.run_review({**self.a,k:val})
        for old,new,action in [(0,0,'deploy'),(0,2,'deploy'),(1,0,'rollback'),(2,1,'rollback'),(3,2,'rollback'),(0,1,'restore')]:
            self.reset(old,new,action)
            with self.subTest(old=old,new=new),self.assertRaises(ValueError):self.run_review()
        self.reset(1,2)
        with self.assertRaisesRegex(ValueError,'does-not-match'):self.run_review(oci=lambda s:'f'*64)
        with self.assertRaisesRegex(ValueError,'not-original'):self.run_review(evidence=self.raw+b'x')
    def test_queue_empty_is_not_implicit_authority_and_each_envelope_expires(self):
        for delta in ({'owner':'v1'},{'active':'f'*32},{'generation':3},{'requests':{}},{'requests':{**self.ledger['requests'],'4'*32:{'action':'deploy','status':'live-intent','generation':1,'boot':'11111111-2222-3333-4444-555555555555'}}}):
            l=q.canon({**self.ledger,**delta})
            with self.subTest(delta=list(delta)),self.assertRaises(ValueError):self.run_review({**self.a,'ledger_sha256':q.sha(l)},ledger=l)
        for now in (NOW-1,NOW+45,NOW+91):
            with self.subTest(now=now),self.assertRaises(ValueError):self.run_review(now=now)
        for bad in ({**self.w,'restricted_network':False},{**self.w,'default_routes':1},{**self.w,'shared_mounts':1}):
            a={**self.a,'witness_sha256':q.sha(q.canon(bad))};p={**self.p,'witness_sha256':a['witness_sha256']}
            with self.assertRaises(ValueError):self.run_review(a,witness=bad,passive=p)
        for bad in ({**self.p,'verb':'apply'},{**self.p,'activation_authorized':True}):
            with self.assertRaises(ValueError):self.run_review(passive=bad)
    def test_live_schema_not_just_number_of_migrations_runtime_identity_bound(self):
        for key,val in [('schema','0'*64),('ef',[*self.runtime['ef'][:-1],'same-length-foreign']),('image_id','sha256:'+'1'*64)]:
            r={**self.runtime,key:val};a={**self.a,'runtime_sha256':q.sha(q.canon(r))}
            with self.subTest(k=key),self.assertRaises(ValueError):self.run_review(a,runtime=r)
        for fail in (None,True,0,'a'*39):
            with self.subTest(value=fail),self.assertRaises(ValueError):self.run_review({**self.a,'target':fail})
    def test_signed_historical_native_and_source_keys_enforce_real_message_and_role(self):
        s=self.slots[0];self.assertNotEqual(s.platform,s.config)
        with zipfile.ZipFile(io.BytesIO(self.raw)) as z:
            body=z.read(s.release+'/offhost-oci.json');sig=z.read(s.release+'/offhost-oci.json.sig');src=z.read('source-issuer.gpg');runtime=z.read('r4-consumer.gpg')
            f.detached(sig,body,src,'source')
            for signature,raw,ring,role in [(sig,body+b'x',src,'source'),(sig,body,runtime,'runtime'),(sig,body,runtime,'source')]:
                with self.assertRaises(ValueError):f.detached(signature,raw,ring,role)
    @unittest.skipUnless(os.getenv('GFCTL_TEST_BACKUP_PRODUCT'),'requires exact product production and existing installed LAB gates')
    def test_last_known_installed_new_and_canonical_gates_refuse_even_valid_current_lab_preview(self):
        product=Path(os.environ['GFCTL_TEST_BACKUP_PRODUCT']);sys.path.insert(0,str(product/'tools/gfctl'))
        from gfctl.adapters import installed_ci
        from gfctl.core.lab import Blocked
        doc=self.run_review().as_record();slot={'release':self.slots[2].release,'ci_run_id':self.slots[2].run}
        with self.assertRaisesRegex(Blocked,'canonical CI release identity'):installed_ci.canonical(slot,doc)
        old={'host_id':'lab-a','scenario':'existing-v1','isolation':'internal-only-no-shares'}
        console={'kind':'gfctl-disposable-vm','independent_console':True,'block_external_egress':True,'delivery_sinks':'loopback-only','r4_release_lane':'isolated-qualification@1'}
        with self.assertRaisesRegex(Blocked,'only independently enrolled isolated'):installed_ci.isolated(None,old,slot,doc,None,console)
        with self.assertRaises(ValueError):
            from managed_target_stage import stage
            stage(None,None,None,None)   # outside owner-hosted KVM, before paths, keys or I/O
    def test_presence_in_user_namespace_is_not_guest_entry(self):
        with self.assertRaisesRegex(ValueError,'fixed-readonly'):e.guest_entry()
    @unittest.skipUnless(opts()[1] and os.getenv('GFCTL_TEST_BACKUP_PRODUCT'),'needs published GF3 seed + pinned stock schema reader')
    def test_actual_synthetic_90ef_database_matches_pinned_baseline_independently(self):
        import hashlib,importlib.util
        src=Path(os.environ['GFCTL_TEST_BACKUP_PRODUCT'])/'tools/gfctl/gfctl/core/migrations.py';self.assertEqual(q.sha(src.read_bytes()),e.PINNED_SCHEMA_READER)
        sp=importlib.util.spec_from_file_location('current_gfctl_schema',src);mod=importlib.util.module_from_spec(sp);sp.loader.exec_module(mod)
        with zipfile.ZipFile(opts()[1]) as z:blob=z.read('employee-hero/prefixes/prefix-1.db')
        p=self.tmp/'synthetic-stock.db';p.write_bytes(blob)
        with sqlite3.connect(p.as_uri()+'?mode=ro&immutable=1',uri=True) as db:
            self.assertEqual(mod.schema_stamp(db),self.slots[0].schema);self.assertEqual(mod.read_history(db),list(self.slots[0].ef_ids))
        db.close();self.assertEqual(hashlib.sha256(p.read_bytes()).digest(),hashlib.sha256(blob).digest())
    @unittest.skipUnless(os.getenv('GFCTL_TEST_STOCK_OCI_DIRECTORY'),'requires all five genuine previously exported OCI archives')
    def test_all_five_physical_OCI_archives_match_dual_signed_target_bytes(self):
        root=Path(os.environ['GFCTL_TEST_STOCK_OCI_DIRECTORY']);inputs=[]
        for part,s in zip(('r3','baseline','first','second','control'),self.slots):
            paths=list(root.glob('**/r4-lab-stock-'+part+'-oci-*zip'));self.assertEqual(len(paths),1)
            with zipfile.ZipFile(paths[0]) as z,z.open('application.oci.tar') as rd:
                self.assertEqual(z.getinfo('application.oci.tar').file_size,s.size);self.assertEqual(f.check_stream(rd,s),s.archive)
            inputs.append(s.size)
        self.assertGreater(sum(inputs),1500000000)
        if os.getenv('GFCTL_TEST_SHOW_SANITIZED_EVIDENCE')=='1':print('LAB-only source+runtime PGP verified: 5 OCI subjects,',sum(inputs),'unpacked archive bytes, schema counts 90/90/91/92/92; not admission nor applied deploy.')
