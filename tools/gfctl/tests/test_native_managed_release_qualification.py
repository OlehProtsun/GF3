"""Materially distinct permission checks + real signed source manifests, full EF tool policy and a fresh isolated Git pack."""
import ast,base64,io,json,os,subprocess,sys,tempfile,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[3];D=ROOT/'tools/gfctl/lab/single_host'
sys.path.insert(0,str(D))
import qualification as q,hosted,hosted_owner_guest as owner,hosted_managed_release_inputs as src, hosted_managed_release as rel
from gfctl.core import migrations
from gfctl.adapters import single_host_rollback as rb

class Programs(unittest.TestCase):
    def test_exact_basis_requires_distinct_role_and_cannot_move_to_another_action(self):
        with tempfile.TemporaryDirectory() as d:
            k=Path(d);pub={}
            for n in ('release','owner','op','hyp'):
                hosted.checked('/usr/bin/openssl','genpkey','-algorithm','ED25519','-out',k/n)
                pub[n]=hosted.checked('/usr/bin/openssl','pkey','-in',k/n,'-pubout')
            g={'verb':'arm-terminal','action':'v2-deploy-ef92','vm_uuid':'d'*36,'boot_sha256':'5'*64,'machine_sha256':'6'*64,
               'request':'9'*32,'basis_sha256':'2'*64,'expires':100}
            raw=q.canon(g);sig=hosted.lab_sign(k,'release',q.canon(rel.binding(g,None)))
            doc={n:'existing-outer' for n in ('grant','owner_signature','console_signature')}
            shape={**doc,'release_signature':base64.b64encode(sig).decode()}
            with patch.object(rel.q,'read',return_value=pub['release']):
                owner.role_signatures(shape,g,raw,pub['owner'],[pub['hyp'],pub['op']])
                for other,key,env in ((g,pub['release'],shape),({**g,'action':'v2-deploy-compatible'},pub['owner'],shape),
                     ({**g,'request':'7'*32},pub['owner'],shape),(g,pub['owner'],doc),(g,pub['owner'],{**shape,'another':'no'})):
                    with self.assertRaises((ValueError,RuntimeError)):
                        owner.role_signatures(env,other,q.canon(other),key,[pub['hyp'],pub['op']])
    def test_all_physical_host_checkpoint_calls_bind_valid_arguments(self):
        for path in [D/n for n in ('hosted_managed_release_driver.py','hosted_owner_driver.py','hosted_managed_lifecycle_driver.py','hosted_managed_storage_driver.py')]:
            t=ast.parse(path.read_text())
            for call in ast.walk(t):
                if isinstance(call,ast.Call) and isinstance(call.func,ast.Name) and call.func.id=='checkpoint':
                    self.assertEqual(len(call.args),1);self.assertNotIn('stage',[i.arg for i in call.keywords])
    def test_failure_diagnostics_are_only_fixed_source_labels_and_lines(self):
        for fn,expected in (('not-our-unknown-secret-file.py',None),('/private/not-logged/hosted_managed_release.py','release-1')):
            try:exec(compile("raise ValueError('never-print-untrusted-args')",fn,'exec'),{})
            except ValueError as fault:self.assertEqual(owner.fault_site(fault),expected)

    def test_incomplete_or_expired_host_effect_cannot_be_a_durable_pass(self):
        self.assertIn("observed['release']==src.R3", (D/'hosted_managed_release.py').read_text())
        self.assertNotIn('PROD2',(D/'hosted_managed_canary.py').read_text())
        self.assertNotIn("git('reset'",(D/'hosted_managed_release.py').read_text())
        for a,b in rel.ARROW.values():
            self.assertRegex(a,r'^[a-f0-9]{40}$');self.assertRegex(b,r'^[a-f0-9]{40}$')

@unittest.skipUnless(all(os.environ.get(n) for n in ('GFCTL_NATIVE_HISTORIC','GFCTL_NATIVE_CONSUMER','GFCTL_NATIVE_HISTORY')), 'real immutable LAB evidence required')
class FromRecordedArtifacts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.h=Path(os.environ['GFCTL_NATIVE_HISTORIC']).read_bytes();cls.c=Path(os.environ['GFCTL_NATIVE_CONSUMER']).read_bytes()
        cls.old=zipfile.ZipFile(io.BytesIO(cls.h));cls.fresh=zipfile.ZipFile(io.BytesIO(cls.c))
        cls.sl={v:src.slot_from(v,cls.h,cls.c) for v in (src.R3,src.BASE,src.ONE,src.TWO,src.PROTECTED,src.COMPAT)}
        cls.catalogs={v:json.loads(cls.old.read(v+'/compiled-ef.json') if v!=src.COMPAT else cls.fresh.read('compiled-ef.json')) for v in cls.sl}
        cls.his=Path(os.environ['GFCTL_NATIVE_HISTORY']).resolve()
    @classmethod
    def tearDownClass(cls):
        cls.old.close();cls.fresh.close()
    def test_actual_compiled_catalogs_with_provenance_match_stock_policy_and_refuse_newer_live_history(self):
        for a,b,n,ok,risk in [(src.R3,src.TWO,2,True,'A'),(src.TWO,src.COMPAT,0,True,'N'),(src.COMPAT,src.TWO,0,True,'N'),(src.COMPAT,src.ONE,0,False,'C')]:
            old=self.sl[a];got=migrations.plan(self.catalogs[a],self.catalogs[b],old.ef_ids,baseline_schema=old.schema,observed_schema=old.schema)
            self.assertEqual((len(got['pending']),got['eligible'],got['risk']),(n,ok,risk))
        damaged=self.c[:-1]+bytes([self.c[-1]^1])
        with self.assertRaises(ValueError):src.slot_from(src.COMPAT,self.h,damaged)
    def test_actual_guest_shallow_ancestry_classifies_protected_diff_and_safe_asset(self):
        with tempfile.TemporaryDirectory() as d:
            temp=Path(d);pool=set()
            for s in self.sl.values():
                args=['git','-C',str(self.his),'rev-list','--objects','--no-object-names',s.release+'^{tree}']
                pool.update(subprocess.check_output(args).splitlines());pool.add(s.release.encode())
            pack=subprocess.check_output(['git','-C',str(self.his),'pack-objects','--stdout','--threads=1','--no-reuse-delta'],input=b'\n'.join(sorted(pool))+b'\n')
            self.assertLess(len(pack),90<<20)
            def git(*args):
                return subprocess.check_output(['git','-C',str(temp),'-c','core.hooksPath=/dev/null',*args],stderr=subprocess.DEVNULL).decode().removesuffix('\n')
            git('init','--initial-branch=PROD2','-q')
            subprocess.run(['git','-C',str(temp),'index-pack','--stdin'],input=pack,stdout=subprocess.DEVNULL,check=True)
            (temp/'.git/shallow').write_text(src.R3+'\n'+src.BASE+'\n')
            git('fsck','--strict','--no-reflogs','--no-dangling',src.R3,src.PROTECTED,src.COMPAT)
            for x in (src.PROTECTED,src.COMPAT):self.assertEqual(git('merge-base',src.TWO,x),src.TWO)
            self.assertEqual(rb.git_pair(git,src.COMPAT,src.TWO,self.sl[src.COMPAT].tree,self.sl[src.TWO].tree),['FrontEnd/public/gfctl-rollback-lab.txt'])
            for source,target in ((src.PROTECTED,src.TWO),(src.COMPAT,src.ONE)):
                with self.assertRaises(rb.Blocked):rb.git_pair(git,source,target,self.sl[source].tree,self.sl[target].tree)
