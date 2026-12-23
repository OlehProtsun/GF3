"""Materially distinct permission checks + real signed source manifests, full EF tool policy and a fresh isolated Git pack."""
import ast,base64,io,json,os,sqlite3,subprocess,sys,tempfile,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from itertools import permutations
from copy import deepcopy
from contextlib import ExitStack,closing
ROOT=Path(__file__).resolve().parents[3];D=ROOT/'tools/gfctl/lab/single_host'
sys.path.insert(0,str(D))
import qualification as q,hosted,hosted_owner_guest as owner,hosted_managed_release_inputs as src, hosted_managed_release as rel
from gfctl.core import migrations
from gfctl.adapters import single_host_rollback as rb

class Programs(unittest.TestCase):
    def test_before_migration_content_witness_reads_the_sealed_point(self):
        source=ast.parse((D/'hosted_managed_release.py').read_text())
        deploy=next(n for n in source.body if isinstance(n,ast.FunctionDef) and n.name=='deploy')
        witness=next(n.value for n in ast.walk(deploy) if isinstance(n,ast.Assign) and
                     any(isinstance(t,ast.Name) and t.id=='first_protected' for t in n.targets))
        self.assertEqual(ast.unparse(witness),'iv.sqlite_basis(point, sealed=True)[0]')
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)/'source'
            point=Path(td)/'point'
            root.mkdir()
            point.mkdir()
            with closing(sqlite3.connect(root/rel.iv.DB)) as connection:
                self.assertEqual(connection.execute('PRAGMA journal_mode=WAL').fetchone(),('wal',))
                connection.executescript(
                    'CREATE TABLE __EFMigrationsHistory(MigrationId TEXT, ProductVersion TEXT);'
                    "INSERT INTO __EFMigrationsHistory VALUES('20261223000000_LabFixture','10.0.0');"
                    'CREATE TABLE communication_message (gif_attachment_json TEXT);'
                )
            (point/rel.iv.DB).write_bytes((root/rel.iv.DB).read_bytes())
            proof=rel.iv.sqlite_basis(point,sealed=True)[0]
            self.assertEqual({p.name for p in root.iterdir()},{rel.iv.DB})
            self.assertEqual({p.name for p in point.iterdir()},{rel.iv.DB})
            self.assertEqual(proof,rel.iv.sqlite_basis(root,sealed=False)[0])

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

    def test_moby_destination_reordering_only_is_stable_across_all_five_real_nginx_bind_destinations(self):
        rows=[{'Type':'bind','Source':'/synthetic/'+str(i),'Destination':dst,'RW':rw,
               'Mode':'rw' if rw else 'ro','Propagation':'rprivate','future':{'v':i}}
              for i,(dst,rw) in enumerate(rel.NGINX_BIND_MODES.items())]
        ng={'State':{'Running':True,'StartedAt':'steady'},'Id':'nginx','Image':'img',
            'HostConfig':{'RestartPolicy':{'Name':'unless-stopped'},'ordered':['one','two']},'Mounts':rows}
        e=SimpleNamespace(container=lambda _:ng,NETWORK='net',timer_state=lambda:(True,True),
                    docker_json=lambda *_:[{'Name':'net','Id':'id','Internal':True,'Driver':'bridge'}])
        with patch.object(rel,'engine',return_value=e):
            guard=rel.protection();original=set();canonical=set()
            for order in permutations(rows):
                ng['Mounts']=list(order)
                original.add(q.sha(q.canon([ng['Mounts'],ng['HostConfig']])))
                canonical.add(q.sha(q.canon(rel.protection())))
            self.assertEqual((len(original),len(canonical)),(120,1))
            for key,changed in (('Source','/foreign/source'),('Propagation','shared'),('Mode','unexpected'),('future',{'v':999})):
                ng['Mounts']=deepcopy(rows);ng['Mounts'][0][key]=changed
                self.assertNotEqual(guard,rel.protection())
            ng['Mounts']=deepcopy(rows);ng['HostConfig']['ordered'].reverse()
            self.assertNotEqual(guard,rel.protection())
            for wrong in (rows[:-1],rows+[rows[0]],rows[:-1]+[{**rows[-1],'Destination':'/unexpected'}],
                          [{**rows[0],'RW':True},*rows[1:]],[{**rows[0],'Type':'volume'},*rows[1:]]):
                ng['Mounts']=wrong
                with self.assertRaises((ValueError, rb.Blocked)):rel.protection()
        lifecycle=ast.parse((D/'hosted_managed_lifecycle.py').read_text())
        self.assertIn('protected_nginx_mounts(ng[\'Mounts\'])',[ast.unparse(i) for i in ast.walk(lifecycle) if isinstance(i,ast.Call)])

    def test_every_accepted_release_guard_remains_fail_closed_at_a_distinct_sanitized_site(self):
        sites=set();protected={'nginx_fingerprint':'b'*64};view={'boot':'boot','protected':protected}
        for change in (None,'locks','latch','boot','state','ingress','window','protections','marker','isolation','incumbent'):
            def locked(fds):
                self.assertEqual(fds,('a','b'));q.need(change!='locks','generic-test-refusal')
            ct=SimpleNamespace(_app_locks_held=locked,boot_id=lambda:'wrong' if change=='boot' else 'boot',
                               load=lambda:{'owner':'wrong' if change=='state' else 'v2'},
                               ingress=lambda:'bad' if change=='ingress' else 'accepted')
            def fixed_read(path,size):
                if path == rel.LATCH:
                    self.assertEqual(size,2048);return b'wrong' if change=='latch' else b'bound'
                self.assertEqual((path,size),(q.MARKER,8192));return b'' if change=='marker' else b'marked'
            with ExitStack() as stack:
                for obj,attr,options in ((q,'read',{'side_effect':fixed_read}),(rel,'protection',{'return_value':{} if change=='protections' else protected}),
                       (rel,'fixed_origin',{'return_value':{} if change=='isolation' else {'machine':'same'}}),
                       (owner,'refs',{'return_value':{} if change=='incumbent' else owner.INSTALLED}),
                       (rel.time,'monotonic',{'return_value':1200 if change=='window' else 1})):
                    stack.enter_context(patch.object(obj,attr,**options))
                call=lambda:rel.accepted_release_custody(ct,('a','b'),b'bound',view,{'owner':'v2'},'accepted',0,{'machine':'same'})
                if change is None:self.assertIs(call(),True);continue
                try:call()
                except ValueError as fault:
                    site=owner.fault_site(fault);self.assertRegex(site,r'^release-[0-9]{1,4}$');sites.add(site)
                else:self.fail('required guard allowed '+change)
        self.assertEqual(len(sites),10)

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
