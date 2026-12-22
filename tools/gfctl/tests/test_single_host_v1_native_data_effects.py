"""Physical cores on the public synthetic baseline. Component tests are not a native VM result."""
import fcntl
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import zipfile
from datetime import datetime,timezone,timedelta
from pathlib import Path
from types import SimpleNamespace

BASE=Path(__file__).resolve().parents[1]/'lab/single_host';sys.path.insert(0,str(BASE))
import qualification as q
import managed_target_fixtures as fx
import managed_target_entry as entry
import managed_backup_witness as independent
import hosted_data_effects as eff
from test_single_host_v1_qualification import NOW,records


def require():return all(os.getenv(k) for k in ('GFCTL_TEST_BACKUP_PRODUCT','GFCTL_TEST_NATIVE_EXPORT','GFCTL_TEST_SYNTHETIC_GOLDEN'))

@unittest.skipUnless(require(),'needs exact contained stock core, native source signatures and actual synthetic GF3 baseline')
class RealData(unittest.TestCase):
    def setUp(self):
        p=Path(os.environ['GFCTL_TEST_BACKUP_PRODUCT']).resolve(strict=True);sys.path.insert(0,str(p/'tools/gfctl'))
        from gfctl.core import backup,backup_fs,storage_objects
        self.core=(backup,backup_fs,storage_objects.Catalog)
        self.tmp=Path(self.enterContext(tempfile.TemporaryDirectory(dir=p/'deploy/security')))
        self.live=self.tmp/'volume';self.live.mkdir(0o700);m=self.live/'communication-gifs';m.mkdir(0o700);seed=Path(os.environ['GFCTL_TEST_SYNTHETIC_GOLDEN'])
        self.assertEqual(independent.fileinfo(seed,1<<20)[0]['sha256'],'62169273c9d0400c0f8a64f67ac5781c9b8facadcab3b3b28a0ee0e62d1fefae')
        name='aabbccddeeff00112233445566778899';db=self.live/'SQLite.db'
        with zipfile.ZipFile(seed) as z:db.write_bytes(z.read('employee-hero/prefixes/prefix-1.db'));gif=z.read('employee-hero/communication-gifs/'+name+'.gif')
        (m/(name+'.gif')).write_bytes(gif);(m/('e'*32+'.gif')).write_bytes(gif)
        c=sqlite3.connect(db);self.addCleanup(c.close);c.execute('pragma journal_mode=WAL');c.execute('pragma wal_autocheckpoint=0');instant=datetime.now(timezone.utc);now=instant.isoformat();deadline=(instant+timedelta(days=2)).isoformat();visible=(instant-timedelta(minutes=1)).isoformat()
        user=c.execute('insert into manager_account(language,username,display_name,password_hash,is_system,password_updated_at_utc,created_at_utc,updated_at_utc) values (?,?,?,?,?,?,?,?)',('en','fixture','Synthetic Only','!',0,now,now,now)).lastrowid
        c.execute('insert into communication_message(title,body,deadline_at_utc,created_at_utc,created_by_manager_id,created_by_manager_name,visible_from_utc,gif_attachment_json) values (?,?,?,?,?,?,?,?)',('Synthetic private fixture','committed WAL marker',deadline,now,user,'Synthetic Only',visible,json.dumps({'Key':name,'Size':len(gif)})));c.commit()
        self.id='a'*32;self.trial=self.tmp/'trial';self.before=independent.basis(self.live);self.locks=[self.tmp/'prepare.lock',self.tmp/'deploy.lock'];[p.touch(0o600) for p in self.locks]
        raw=Path(os.environ['GFCTL_TEST_NATIVE_EXPORT']).read_bytes();self.slots=tuple(fx.slot(raw,i) for i in fx.REVS[:2]);self.guard=lambda:True
        self.msg={'field':'local-fixture-projection-only','guest_programs_sha256':'5'*64,'core_zip_sha256':'6'*64}
    def stage(self):return eff.staged(self.trial,self.live,self.before,self.slots,self.id,self.locks,self.guard,*self.core)
    def clean(self,receipt):return eff.cleaned(self.trial,self.live,self.before,self.id,q.sha(q.canon(receipt)),self.locks,self.guard,*self.core)
    @unittest.skipUnless(os.getenv('GFCTL_TEST_NATIVE_CORE_ZIP'),'requires exact eight-module kernel package')
    def test_immutable_core_loads_standalone_but_nonKVM_namespace_cannot_use_native_guest_role(self):
        import hashlib
        z=Path(os.environ['GFCTL_TEST_NATIVE_CORE_ZIP']).resolve(strict=True);sha=hashlib.sha256(z.read_bytes()).hexdigest()
        base='/run/gfctl-v1-fixture/qualification';md=base+'/managed-fixtures'
        args=['/usr/bin/unshare','--user','--map-root-user','--net','/usr/bin/bwrap','--die-with-parent','--ro-bind','/usr','/usr','--symlink','usr/bin','/bin',
               '--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64','--proc','/proc','--dev','/dev','--tmpfs','/run','--dir',md,
               '--ro-bind',str(z),md+'/fixed-data-core.zip']
        for name in ('qualification.py','managed_target_fixtures.py','managed_target_entry.py','managed_backup_witness.py','hosted_data_effects.py','hosted_data_guest.py'):
            args+=['--ro-bind',str((BASE/name).resolve(strict=True)),base+'/'+name]
        py=[*args,'--','/usr/bin/python3','-I','-S','-B'];script='import sys;sys.path.insert(0,'+repr(base)+');import hosted_data_guest as g\nwith g.data_core('+repr(sha)+') as (b,fs,C): print(b.capture.__name__,b.verify.__name__,C.remove_one.__name__)'
        out=subprocess.run([*py,'-c',script],capture_output=True,env=q.ENV,timeout=10);self.assertEqual(out.returncode,0,out.stderr[:350]);self.assertEqual(out.stdout,b'capture verify remove_one\n')
        bad=subprocess.run([*py,base+'/hosted_data_guest.py'],input=q.canon({'verb':'basis','grant':None,'signature':None,'binding':None,'console_signature':None}),capture_output=True,env=q.ENV,timeout=10)
        self.assertEqual(bad.returncode,3);self.assertEqual(json.loads(bad.stdout)['kind'],'LAB_DATA_REFUSED')
    def test_compose_telemetry_never_admits_a_release_or_assumes_missing_options_are_false(self):
        import hosted_compose_probe as probe
        d=probe.sample();v=d['services']['gf3-app']['volumes'];v[1].pop('bind');v[2]['bind']={}
        r=probe.summarize('v2.39.4',q.canon(d));self.assertFalse(r['release_qualified']);self.assertEqual({i['normalization'] for i in r['binds']},{'bind-omitted','bind-empty'})
        v[1]['bind']={'create_host_path':True};v[2]['bind']={'create_host_path':False};r=probe.summarize('5.0.0',q.canon(d));self.assertFalse(r['release_qualified']);self.assertEqual({i['normalization'] for i in r['binds']},{'unsafe-explicit-true','explicit-false'})
        v[1]['source']='/nonexistent/foreign'
        with self.assertRaises(ValueError):probe.summarize('5.0.0',q.canon(d))
    def test_exact_capture_and_single_unlink_reopen_all_rows_and_protected_unknown_objects(self):
        c=self.stage();self.assertEqual(c['source_basis'],independent.digest(self.before));self.assertFalse(c['ownership_transferred'])
        d=self.clean(c);self.assertEqual((d['ef_count'],d['media_count'],d['referenced']),(90,2,1));self.assertGreaterEqual(d['statvfs_delta'],8<<20)
        self.assertFalse(d['existing_v1_ownership_transferred'] or d['installed_managed_operator_tested'] or d['application_deployed']);self.assertEqual(independent.basis(self.live),self.before)
        self.assertFalse((self.trial/'private-test-cache/storage-v1/objects'/c['stale']).exists());self.assertTrue((self.trial/'private-test-cache/storage-v1/objects'/c['current']).exists())
        with self.assertRaises((ValueError,OSError)):self.clean(c)
        with self.assertRaises((ValueError,OSError)):self.stage()
    def test_busy_v1_or_revoked_host_cannot_create_or_delete_a_cache(self):
        with self.locks[0].open('rb') as fd:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError):self.stage()
        self.assertFalse(self.trial.exists());c=self.stage();self.guard=lambda:False
        with self.assertRaisesRegex(ValueError,'grant-changed'):self.clean(c)
        self.assertTrue((self.trial/'private-test-cache/storage-v1/objects'/c['stale']).exists());self.assertFalse((self.trial/'clean-intent.json').exists())
    def test_changed_business_data_or_wrong_cache_receipt_is_not_authorized(self):
        c=self.stage()
        with self.assertRaisesRegex(ValueError,'unapproved-or-changed'):self.clean({**c,'allocated':1})
        self.assertFalse((self.trial/'clean-intent.json').exists())
        with sqlite3.connect(self.live/'SQLite.db') as db:db.execute("update communication_message set body='changed after copy'")
        db.close()
        with self.assertRaisesRegex(ValueError,'unapproved-or-changed'):self.clean(c)
        self.assertTrue((self.trial/'private-test-cache/storage-v1/objects'/c['stale']).is_file())
    def test_wrong_boot_host_scope_hypervisor_or_passive_issuer_cannot_authorize_effect(self):
        public={}
        def cmd(*args):return subprocess.check_output(['/usr/bin/openssl',*args],cwd=self.tmp,env=q.ENV,stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        for k in ('hypervisor','passive','data'):
            cmd('genpkey','-algorithm','ED25519','-out',k);public[k]=cmd('pkey','-in',k,'-pubout')
        def sign(k,raw): (self.tmp/'body').write_bytes(raw);return cmd('pkeyutl','-sign','-rawin','-inkey',k,'-in','body')
        w,p,where=records();p.update(verb='facts',action=None,request_id=None,placement_expires=None,plan_sha256=None)
        wr,pr=q.canon(w),q.canon(p);q.bound(wr,sign('hypervisor',wr),public['hypervisor'],pr,sign('passive',pr),public['passive'],where,NOW)
        self.msg['data_role_sha256']=q.sha(public['data'])
        g={'kind':'gfctl-existing-v1-test-data-request/1','scope':eff.SCOPE,'product':q.SOURCE,'test_issuer_only':True,'production_authorized':False,
           'workload_writer_authorized':False,'release_eligible':False,**{k:where[k] for k in ('vm_uuid','machine_sha256','boot_sha256')},'witness_sha256':q.sha(wr),
           'issued':NOW,'expires':NOW+40,'verb':'capture-and-stage-cache','request':self.id,'basis_sha256':q.sha(q.canon(self.msg)),'challenge_sha256':None}
        def check(g,s='data',key='data',when=NOW,console='hypervisor',mutate=False):
            raw=q.canon(g);lk=eff.console_binding(raw,g,public[key],self.msg);lk.update(guest_programs_sha256='e'*64) if mutate else None;link=q.canon(lk)
            return eff.check_grant(raw,sign(s,raw),public[key],[public['hypervisor'],public['passive']],w,p,where,when,self.msg,link,sign(console,link))
        self.assertEqual(check(g),g)
        with self.assertRaises(ValueError):check(g,console='data')
        with self.assertRaises(ValueError):check(g,mutate=True)
        for k,v in [('scope','production'),('verb','deploy'),('workload_writer_authorized',True),('production_authorized',True),('release_eligible',True),('vm_uuid','bad'),('boot_sha256','a'*64),('machine_sha256','8'*64),('request','0'*32),('basis_sha256','b'*64),('witness_sha256','e'*64),('verb','clean-one-created-cache')]:
            with self.subTest(field=k),self.assertRaises(ValueError):check({**g,k:v})
        for k in ('hypervisor','passive'):
            with self.assertRaises(ValueError):check(g,k,k)
            with self.assertRaises(ValueError):check(g,k,'data')
        with self.assertRaises(ValueError):check(g,when=NOW+40)
        self.assertFalse(self.trial.exists())
