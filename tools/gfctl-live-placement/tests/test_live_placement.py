from contextlib import contextmanager, ExitStack, closing
from datetime import datetime
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import client
import live_wire as w
import live_policy as policy
import live_slots as slots
import main as entry
from build import FIXED,objects
from live_bundle import TOOL_MODULES,ASSETS,unpack

NOW=2000000000
H={'machine_sha256':'1'*64,'firmware_sha256':'2'*64,'boot_sha256':'3'*64}
SITE='gf3-live-fixture'
SRC='4'*40
RID='5'*32
PURE={'lib/gfctl/adapters/production_observer.py':b'x','lib/gfctl/tui/installed.py':b'y','lib/textual/__init__.py':b'z'}


def z(files):
    out=io.BytesIO()
    with zipfile.ZipFile(out,'w') as archive:
        for name,value in sorted(files.items()):archive.writestr(name,value)
    return out.getvalue()


def demo_bundle(source=SRC,extra=None):
    raw={x:b'test-fixture\n' for x in TOOL_MODULES|ASSETS}
    core='gfctl-2.0.0-py3-none-any.whl'
    raw['wheels/'+core]=z({'gfctl/adapters/production_observer.py':b'x','gfctl/tui/installed.py':b'y','gfctl/__init__.py':b''})
    lines=[]
    for i in range(9):
        n='wheel'+str(i)
        content=z({'textual/__init__.py':b'z'} if i==0 else {n+'/profile.txt':b'placeholder'})
        raw['wheels/'+n+'-1.0-py3-none-any.whl']=content;lines.append(n+'==1.0 --hash=sha256:'+w.sha(content))
    raw['assets/requirements-tui.lock']=('\n'.join(lines)+'\n').encode()
    if extra:raw.update(extra)
    raw['bundle.json']=w.canonical({'kind':'GF3-R4-LIVE-V1-PLACEMENT/1','source_sha':source,'core_wheel':core,
      'hashes':{k:w.sha(x) for k,x in raw.items()},'tool_only':True,'bootstrap':False,'management_activation':False})
    return z(raw)


def enroll(package,source=SRC):return {'kind':'gfctl-live-placement-enrollment/1','scope':w.SCOPE,'host_id':SITE,**{k:H[k] for k in ('machine_sha256','firmware_sha256')},
   'bundle_sha256':w.sha(package),'source_sha':source,'v1_profile':policy.V1_PROFILE,'issued':NOW-10,'expires':NOW+600}


def witness(base):return {'kind':'gfctl-live-v1-observation/1','scope':w.SCOPE,'host_id':SITE,
   'machine_sha256':H['machine_sha256'],'boot_sha256':H['boot_sha256'],'baseline_sha256':w.sha(w.canonical(base)),'v1_writer':'v1-only',
   'schema':'20261123140000_AddCommunicationContentBlocks','backup_id':'fixture-verified','backup_manifest_sha256':'6'*64,
   'backup_created':NOW-60,'restore_verified':True,'https_db_verified':True,'issued':NOW-10,'expires':NOW+120}


def approve(p):return {'kind':'gfctl-live-placement-approval/1','scope':w.SCOPE,'host_id':p['host_id'],'machine_sha256':p['machine_sha256'],
   'boot_sha256':p['boot_sha256'],'request_id':p['request_id'],'action':p['action'],'plan_sha256':w.sha(w.canonical(p)),
   'bundle_sha256':p['bundle_sha256'],'before':p['before'],'target':p['target'],'issued':NOW-1,'expires':p['expires'],
   'writer_authorized':False,'activation_authorized':False}


class WirePolicy(unittest.TestCase):
    def test_bootstrap_host_identity_only_accepts_typed_nonlab_platform(self):
        from types import SimpleNamespace
        machine=b'6'*32+b'\n';firmware='12ce8834-4ba5-3db5-8244-f485ef48c01b'
        os_release=b'ID=ubuntu\nVERSION_ID="26.04"\n'
        def read(p,limit):
            return {policy.OS_RELEASE:os_release,policy.MACHINE_ID:machine}[p]
        with patch.object(policy,'read',side_effect=read),patch.object(policy,'_kernel_identity',return_value=firmware) as k, \
             patch.object(os,'geteuid',return_value=0),patch.object(os,'uname',return_value=SimpleNamespace(machine='x86_64')), \
             patch.object(os.path,'lexists',return_value=False):
            document=policy.host_identity()
            self.assertEqual(document,{'machine_sha256':policy._binding('machine',machine.decode().strip()),
                  'firmware_sha256':policy._binding('firmware',firmware)})
            self.assertNotIn(firmware,json.dumps(document));k.assert_called_once_with(policy.PRODUCT_UUID)
            with patch.object(os.path,'lexists',side_effect=lambda p:p==policy.LAB_MARKERS[1]), \
                 self.assertRaisesRegex(w.Refused,'disposable-identity-refused'):policy.host_identity()
            with patch.object(os,'geteuid',return_value=1001),self.assertRaises(w.Refused):policy.host_identity()
            with patch.object(os,'uname',return_value=SimpleNamespace(machine='aarch64')), \
                 self.assertRaises(w.Refused):policy.host_identity()
            for bad in (b'',b'ID=debian\nVERSION_ID="13"\n',b'ID=ubuntu\nID=other\nVERSION_ID="26.04"\n'):
                with patch.object(policy,'read',return_value=bad),self.assertRaises(w.Refused):policy.host_identity()
            k.return_value='';self.assertRaises(w.Refused,policy.host_identity)
            k.return_value=firmware;machine=b'00000000000000000000000000000000\n'
            self.assertRaises(w.Refused,policy.host_identity)

    def test_host_bootstrap_verified_release_and_no_early_site_or_other_verbs(self):
        from types import SimpleNamespace
        raw=demo_bundle();sig=b'fixture-signature';argv=['/proc/self/fd/11','host-identity']
        def take(n,cap):
            return {'GFCTL_LIVE_ARCHIVE_FD':(raw,11),'GFCTL_LIVE_SIGNATURE_FD':(sig,12)}[n]
        with patch.object(sys,'argv',argv),patch.object(os,'geteuid',return_value=0), \
             patch.object(entry,'frozen',side_effect=take),patch.object(entry,'read',return_value=b'fixture-public') as read, \
             patch.object(entry,'verify') as verify,patch.object(entry,'emit') as emit, \
             patch.object(entry.policy,'host_identity',return_value={k:H[k] for k in ('machine_sha256','firmware_sha256')}) as host, \
             patch.object(entry,'context',side_effect=w.Refused('site-enrollment-required')) as site:
            entry.run(SimpleNamespace(verb='host-identity'))
            verify.assert_called_once_with(raw,sig,b'fixture-public','release');read.assert_called_once_with(entry.TRUST/'release',512)
            host.assert_called_once();site.assert_not_called();out=emit.call_args.args[0]
            self.assertEqual(set(out),{'result','source_sha','machine_sha256','firmware_sha256','release_signature_checked','site_enrollment_checked'})
            self.assertFalse(out['site_enrollment_checked']);self.assertTrue(out['release_signature_checked'])
            with self.assertRaisesRegex(w.Refused,'site-enrollment-required'):entry.run(SimpleNamespace(verb='facts'))
            with patch.object(entry,'verify',side_effect=w.Refused('wrong-signed-release')):
                with self.assertRaisesRegex(w.Refused,'wrong-signed-release'):entry.run(SimpleNamespace(verb='host-identity'))
            host.assert_called_once()
            with patch.object(entry,'frozen',side_effect=w.Refused('trusted-offline-bootstrap-required')):
                with self.assertRaisesRegex(w.Refused,'trusted-offline-bootstrap-required'):entry.run(SimpleNamespace(verb='host-identity'))
            with patch.object(sys,'argv',[*argv,'--path','/fixture/anything']),patch.object(sys,'stderr',io.StringIO()):
                with self.assertRaises(SystemExit) as failure:entry.main()
                self.assertEqual(failure.exception.code,2)

    def test_exact_site_fixture_production_and_not_lab_or_wrong_package(self):
        raw=demo_bundle();d=enroll(raw)
        self.assertEqual(policy.identify_enrollment(w.canonical(d),H,w.sha(raw),SRC,NOW),d)
        for k,bad in (('scope','disposable'),('host_id','lab-a'),('bundle_sha256','0'*64),('firmware_sha256','4'*64),('expires',NOW)):
            with self.subTest(field=k),self.assertRaises(w.Refused):policy.identify_enrollment(w.canonical({**d,k:bad}),H,w.sha(raw),SRC,NOW)
        with self.assertRaises(w.Refused):policy.identify_enrollment(w.canonical({**d,'role':'operator'}),H,w.sha(raw),SRC,NOW)

    def test_live_v1_evidence_expiry_identity_restore_and_https_not_inferred(self):
        base={'sqlite_file_identity':[1,55,1654,1654]};d=witness(base)
        self.assertEqual(policy.observe_compatibility(w.canonical(d),H,SITE,base,NOW),d)
        for k,bad in (('restore_verified',False),('v1_writer','unknown'),('https_db_verified',1),('expires',NOW),('backup_created',NOW-7201)):
            with self.subTest(field=k),self.assertRaises(w.Refused):policy.observe_compatibility(w.canonical({**d,k:bad}),H,SITE,base,NOW)
        with self.assertRaises(w.Refused):policy.observe_compatibility(w.canonical(d),H,SITE,{'sqlite_file_identity':[1,56,1654,1654]},NOW)

    def test_baseline_accepts_v1_content_writes_but_refuses_inode_replacement(self):
        from types import ModuleType
        with tempfile.TemporaryDirectory() as td:
            parent=Path(td)/'volumes';p=parent/'v1-volume'/'_data';p.mkdir(parents=True,mode=0o755)
            db=p/'SQLite.db';db.write_bytes(b'fixture')
            observer=ModuleType('observer');compat=ModuleType('compatibility')
            compat.V1_PROFILE=policy.V1_PROFILE;compat.blockers=lambda facts:[]
            observer.protected=lambda leaf,directory=False:self.assertEqual(leaf,p.parent)
            facts={k:'fixture' for k in policy.STABLE_FIELDS};facts['app']={'volume':'v1-volume'}
            observer.inventory=lambda: {**facts,'db_epoch':'first'}
            with patch.dict(sys.modules,{'observer':observer,'compatibility':compat}),patch.object(policy,'HOME_V1',parent):
                clean=policy.capture_baseline()
                inv=iter(({**facts,'db_epoch':'first'},{**facts,'db_epoch':'second'}))
                def write_same_inode():
                    row=next(inv)
                    if row['db_epoch']=='second':db.write_bytes(b'ordinary v1 activity')
                    return row
                observer.inventory=write_same_inode
                self.assertEqual(policy.capture_baseline(),clean)
                trial=iter((False,True))
                def replace_inode():
                    if next(trial):
                        other=p/'tmp-db';other.write_bytes(db.read_bytes());os.replace(other,db)
                    return {**facts,'db_epoch':'after'}
                observer.inventory=replace_inode
                with self.assertRaisesRegex(w.Refused,'identity-changed'):policy.capture_baseline()

    def test_raw_git_builder_ignores_local_replace_for_exact_commit(self):
        with tempfile.TemporaryDirectory() as td:
            repo=Path(td)
            env={'PATH':'/usr/bin:/bin','HOME':td,'GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':os.devnull}
            def git(*args):
                return subprocess.check_output(['git','-C',td,*args],env=env,stderr=subprocess.DEVNULL,timeout=10)
            def commit(label):
                git('add','.');git('-c','user.name=Local Fixture','-c','user.email=fixture@invalid.example',
                    '-c','commit.gpgsign=false','-c','core.hooksPath=/dev/null','commit','-m',label)
                return git('rev-parse','HEAD').decode().strip()
            git('init','--initial-branch=fixture')
            target=FIXED['assets/client.py']
            for path in FIXED.values():
                p=repo/path;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b'pinned-fixture\n')
            pinned=commit('Pinned source')
            (repo/target).write_bytes(b'unrelated newer fixture\n')
            newer=commit('Different local revision');git('replace',pinned,newer)
            self.assertEqual(git('show',pinned+':'+target),b'unrelated newer fixture\n')
            self.assertEqual(objects(repo,pinned)[target],b'pinned-fixture\n')

    def test_pure_wheels_exact_payload_and_no_bootstrap_or_extra_code(self):
        m,files=unpack(demo_bundle())
        self.assertEqual(len([n for n in files if n.startswith('wheels/')]),10)
        self.assertEqual(m['bootstrap'],False)
        self.assertEqual(json.loads(files['package.json'])['management_activation'],False)
        self.assertEqual(files['lib/gfctl/__init__.py'],b'')
        for name in ('deploy/bootstrap/controller.py','asset.env','assets/anything','unit.service'):
            with self.subTest(name=name),self.assertRaises(w.Refused):unpack(demo_bundle(extra={name:b'excluded'}))
        injected=z({'gfctl/adapters/production_observer.py':b'x','gfctl/tui/installed.py':b'y','run_me.pth':b'bad'})
        with self.assertRaises(w.Refused):unpack(demo_bundle(extra={'wheels/gfctl-2.0.0-py3-none-any.whl':injected}))

    def test_real_openssh_signatures_scope_freshness_identity_and_duplicate_json(self):
        if not all(hasattr(fcntl,x) for x in ('F_ADD_SEALS','F_GET_SEALS','F_SEAL_WRITE','F_SEAL_SEAL','F_SEAL_GROW','F_SEAL_SHRINK')):
            self.skipTest('native stdlib seals required; production boot fails closed if absent')
        with tempfile.TemporaryDirectory() as td:
            base=Path(td);key=base/'private-fixture-key';data=base/'binding'
            raw=w.canonical({'fixture':'passive-local-test-only'})
            who,ns=w.key_role('operation');data.write_bytes(raw)
            subprocess.run(['/usr/bin/ssh-keygen','-q','-t','ed25519','-N','','-f',str(key)],check=True,timeout=10,capture_output=True)
            pub=(base/'private-fixture-key.pub').read_bytes().split()[:2]
            allowed=(f'{who} namespaces="{ns}" '.encode()+b' '.join(pub)+b'\n')
            subprocess.run(['/usr/bin/ssh-keygen','-q','-Y','sign','-f',str(key),'-n',ns,str(data)],check=True,timeout=10,capture_output=True)
            signed=(base/'binding.sig').read_bytes()
            w.verify(raw,signed,allowed,'operation')
            with self.assertRaises(w.Refused):w.verify(raw+b'x',signed,allowed,'operation')
            site_who,site_ns=w.key_role('site');site=(f'{site_who} namespaces="{site_ns}" '.encode()+b' '.join(pub)+b'\n')
            with self.assertRaises(w.Refused):w.verify(raw,signed,site,'site')
            with self.assertRaises(w.Refused):w.doc(b'{"a":1,"a":1}\n')

    def test_passive_dashboard_requires_exact_tty_nonroot_and_direct_callable(self):
        from types import ModuleType, SimpleNamespace
        from unittest.mock import Mock
        p=Path('/production-fixture-current');g='gen-'+('f'*64);slot=Path('/synthetic-only-slot');fallback=ModuleType('gfctl.tui.single_host')
        fallback.run=Mock(return_value=7)
        lab_types=ModuleType('gfctl.core.lab')
        lab_types.Blocked=type('FixtureObserverBlocked',(Exception,),{})
        lib=Mock(return_value=slot/'lib')
        with ExitStack() as stack:
            for fake in (patch.dict(sys.modules,{'gfctl.tui.single_host':fallback,'gfctl.core.lab':lab_types}),patch.object(client,'selected',return_value=(p,g,slot,{},{})),
                         patch.object(client,'verify_lib',lib),patch.object(os,'readlink',return_value=g),
                         patch.object(sys,'flags',SimpleNamespace(isolated=True,no_site=True,dont_write_bytecode=True)),
                         patch.object(sys,'path',list(sys.path)),patch.object(os,'geteuid',return_value=1234),patch.object(os,'getuid',return_value=1234)):
                stack.enter_context(fake)
            for args in (['production','dashboard','--json'],['deploy'],['demo','tui']):
                with patch.object(sys,'argv',['client.py',*args]),patch('builtins.print'):
                    self.assertEqual(client.main(),2)
            with patch.object(sys,'argv',['client.py','production','dashboard']),patch('builtins.print') as output:
                with patch.object(sys,'stdin',SimpleNamespace(isatty=lambda:False)):
                    self.assertEqual(client.main(),2)
                lib.assert_not_called();fallback.run.assert_not_called()
                t=SimpleNamespace(isatty=lambda:True)
                with patch.object(sys,'stdin',t),patch.object(sys,'stdout',t):
                    with patch.object(os,'geteuid',return_value=0),self.assertRaises(ValueError):client.main()
                    self.assertEqual(client.main(),7)
                    lib.assert_called_once_with(slot,{})
                    fallback.run.assert_called_once_with()
                    fallback.run.side_effect=lab_types.Blocked('synthetic unavailable admission, never raw output')
                    self.assertEqual(client.main(),3)
                    self.assertEqual(json.loads(output.call_args.args[0])['result'],'OBSERVATION_NOT_ADMITTED')
                    self.assertNotIn('synthetic unavailable',output.call_args.args[0])

    def test_preexec_frozen_pyzip_imports_and_only_exact_fd_bytes(self):
        if not hasattr(fcntl,'F_ADD_SEALS'):self.skipTest('native constants required')
        raw=z({'__main__.py':b'print("VERIFIED_ZIPAPP_FD_FIXTURE")'})
        fd=os.memfd_create('live-zipapp-test',os.MFD_ALLOW_SEALING|os.MFD_CLOEXEC)
        try:
            os.write(fd,raw);fcntl.fcntl(fd,fcntl.F_ADD_SEALS,0xf)
            p=subprocess.run(['/usr/bin/python3','-I','-S','-B',f'/proc/self/fd/{fd}'],capture_output=True,check=True,
                             pass_fds=(fd,),timeout=10)
            self.assertEqual(p.stdout,b'VERIFIED_ZIPAPP_FD_FIXTURE\n')
            with self.assertRaises(OSError):os.pwrite(fd,b'bad',0)
        finally:os.close(fd)


@unittest.skipUnless(os.geteuid()==0, "real Linux symlink ownership requires a disposable mapped-root fixture")
class IsolatedPlacement(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        p=Path(self.temp.name);self.home=p/'tool';self.v1=p/'v1';self.v1.mkdir()
        (self.v1/'menu').write_bytes(b'unchanged-v1-menu');(self.v1/'sqlite').write_bytes(b'unchanged-v1-data')
        def guard(x,directory=False):
            need=x.absolute().is_relative_to(p) and not x.is_symlink() and (x.is_dir() if directory else x.is_file())
            if not need:
                if not x.exists():raise FileNotFoundError(x)
                raise w.Refused('non-fixture-path')
            return x
        @contextmanager
        def opened(path,*,directory=False,**kw):
            guard(path,directory)
            fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|(os.O_DIRECTORY if directory else 0))
            try:yield fd,os.fstat(fd)
            finally:os.close(fd)
        def read(p,limit,**kw):
            with opened(p) as (fd,_):
                raw=os.pread(fd,limit+1,0)
                if len(raw)>limit:raise w.Refused('fixture-limit')
                return raw
        self.stack=ExitStack();self.addCleanup(self.stack.close)
        for field,value in {'HOME':self.home,'protected':guard,'opened':opened,'read':read,'verify':lambda *args,**kw:None}.items():
            self.stack.enter_context(patch.object(slots,field,value))

    def context(self,package,act):
        m,_=unpack(package);d=enroll(package,m['source_sha'])
        return {'host':H,'site':d,'site_sha256':w.sha(w.canonical(d)),'bundle':m,'bundle_sha256':w.sha(package),'package':package,
                'keys':{'release':b'synthetic-authority'},'key_pins':{'release':'8'*64,'operation':'9'*64},'package_signature':b'fixture',
                'observation':{'expires':NOW+120,'baseline_sha256':'a'*64} if act in policy.PLACE else None}

    def apply(self,act,pkg,request=RID,checkpoint=lambda _:None,different=None):
        c=self.context(pkg,act)
        p=slots.plan(c,act,request,NOW+60,NOW)
        ok=w.canonical(approve(p));sign=b'op-fixture'
        def recheck():
            q=slots.plan(c,act,request,NOW+60,NOW)
            return (q,c,ok,sign if different is None else different)
        r=slots.apply((p,c),ok,sign,w.sha(w.canonical(p)),recheck,lambda:NOW,checkpoint)
        self.assertEqual((self.v1/'menu').read_bytes(),b'unchanged-v1-menu')
        self.assertEqual((self.v1/'sqlite').read_bytes(),b'unchanged-v1-data')
        return r

    def test_kernel_identity_reader_refuses_untrusted_shape_and_paths(self):
        p=self.v1/'firmware';p.write_bytes(b'validated-fixture\n')
        self.assertEqual(policy._kernel_identity(p),'validated-fixture')
        linked=self.v1/'linked';linked.symlink_to(p)
        with self.assertRaises(w.Refused):policy._kernel_identity(linked)
        p.chmod(0o666)
        with self.assertRaises(w.Refused):policy._kernel_identity(p)
        p.chmod(0o600);p.write_bytes(b'f'*65)
        with self.assertRaises(w.Refused):policy._kernel_identity(p)
        p.write_bytes(b'')
        with self.assertRaises(w.Refused):policy._kernel_identity(p)

    def test_real_atomic_install_upgrade_rollback_and_withdraw_coexisting_v1(self):
        a=demo_bundle();b=demo_bundle('b'*40)
        self.assertEqual(self.apply('place',a)['slot'],w.sha(a))
        g,_=slots.inspect_current();self.assertTrue((self.home/g/'gfctl').is_file())
        self.assertEqual(self.apply('upgrade',b,'6'*32)['slot'],w.sha(b))
        self.assertEqual(self.apply('tool-rollback',b,'7'*32)['slot'],w.sha(a))
        self.assertEqual(self.apply('withdraw',b,'8'*32)['result'],'LIVE_TOOL_WITHDRAWN')
        g,s=slots.inspect_current();self.assertIsNone(s['slot']);self.assertFalse((self.home/g/'gfctl').exists())
        self.assertTrue((self.home/('slot-'+w.sha(a))).exists())

    def test_pre_pointer_interruption_never_replaces_v1_or_publishes_stale_tool(self):
        a=demo_bundle()
        def crash(stage):
            if stage=='before-pointer-publish':raise RuntimeError('synthetic interruption')
        with self.assertRaises(RuntimeError):self.apply('place',a,checkpoint=crash)
        self.assertEqual(slots.inspect_current(),(None,None))
        self.assertTrue((self.home/('claim-'+RID+'.json')).exists())
        self.assertEqual(self.apply('place',a)['result'],'LIVE_TOOL_PLACED')

    def test_reapproval_drift_concurrent_lock_and_exact_request_reuse_refuse(self):
        a=demo_bundle(); b=demo_bundle('b'*40)
        with self.assertRaises(w.Refused):self.apply('place',a,different=b'changed-approval')
        self.assertEqual(slots.inspect_current(),(None,None))
        fd=os.open(self.home,os.O_RDONLY|os.O_DIRECTORY)
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.assertRaisesRegex(w.Refused,'concurrent'):self.apply('place',a)
        finally:os.close(fd)
        self.assertEqual(self.apply('place',a)['result'],'LIVE_TOOL_PLACED')
        with self.assertRaisesRegex(w.Refused,'request-reuse'):self.apply('upgrade',b,RID)
        self.assertEqual(slots.inspect_current()[1]['slot'],w.sha(a))

    def test_empty_withdraw_does_not_create_namespace_and_degraded_withdraw_no_fresh_health(self):
        raw=demo_bundle()
        self.assertEqual(self.apply('withdraw',raw)['result'],'NO_CHANGE');self.assertFalse(self.home.exists())
        self.apply('place',raw,'6'*32)
        with patch.object(policy,'capture_baseline',side_effect=AssertionError('withdraw should not consult live writer')):
            self.assertEqual(self.apply('withdraw',raw,'7'*32)['result'],'LIVE_TOOL_WITHDRAWN')

if __name__=='__main__':unittest.main(verbosity=2)
