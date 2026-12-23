"""Private UID/mount namespace; real SQLite inode, fsync, anonymous-file publication and OpenSSH.
Docker's projected identity, scheduler, and boot here are fixtures, not a physical KVM result.
"""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import stat
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import sys

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
import startup_enroll as m
import test_preflight as prior
import preflight as k


@unittest.skipUnless(os.geteuid()==0,'isolated mapped-root Linux required')
class Physical(unittest.TestCase):
    def setUp(self):
        self.base=Path(self.enterContext(tempfile.TemporaryDirectory(dir=ROOT/'tests')))
        self.data=self.base/'_data';self.data.mkdir();self.start=self.base/'startup'
        self.db=self.data/'SQLite.db'
        with sqlite3.connect(self.db) as c:c.execute('create table evidence(v text)'); c.execute('insert into evidence values (?)',('kept',))
        c.close()
        self.gif=self.data/'fixture.gif';self.gif.write_bytes(b'GIF89a-local-evidence');self.token='f'*32;self.subject=m.physical(self.data)
    def place(self,**kw):return m._place_locked(self.start,self.data,self.token,self.subject,lambda:None,**kw)
    def test_exact_three_files_atomic_and_idempotent(self):
        db=(m.ids(self.db.stat()),self.db.read_bytes());g=(m.ids(self.gif.stat()),self.gif.read_bytes())
        self.assertEqual(self.place()['result'],'STARTUP_IDENTITY_PLACED_NO_HANDOVER');first=m.prefix(self.start,self.data,self.token)
        self.assertEqual(self.place()['result'],'STARTUP_IDENTITY_ALREADY_VERIFIED');self.assertEqual(m.prefix(self.start,self.data,self.token),first)
        self.assertEqual(set(x.name for x in self.data.iterdir()),{'SQLite.db','fixture.gif','.gfctl-volume-id'})
        self.assertEqual(set(x.name for x in self.start.iterdir()),{'enrolled-volume','enrolled-generation'})
        self.assertEqual((m.ids(self.db.stat()),self.db.read_bytes()),db);self.assertEqual((m.ids(self.gif.stat()),self.gif.read_bytes()),g)
        for p,n,b in m.slots(self.start,self.data,self.token):
            x=p/n;self.assertEqual(x.stat().st_mode&0o777,0o444);self.assertEqual(x.read_bytes(),b);self.assertEqual(x.stat().st_nlink,1)
    def test_preexisting_foreign_symlink_and_out_of_order_refuse_before_first_write(self):
        self.start.mkdir();mkr=self.data/'.gfctl-volume-id';mkr.symlink_to(self.gif)
        with self.assertRaises((ValueError,OSError)):self.place()
        self.assertFalse(any(self.start.iterdir()));self.assertTrue(mkr.is_symlink());mkr.unlink()
        gen=self.start/'enrolled-generation';gen.write_bytes(b'v2\n');gen.chmod(0o444)
        with self.assertRaisesRegex(ValueError,'nonprefix'):self.place()
        self.assertFalse(mkr.exists());self.assertEqual([x.name for x in self.start.iterdir()],['enrolled-generation'])
    def test_unknown_partial_or_source_replaced_refused_no_db_effect(self):
        self.start.mkdir();bad=self.start/'enrolled-volume';bad.write_bytes(b'3'*32+b'\n');bad.chmod(0o444)
        with self.assertRaisesRegex(ValueError,'conflicts'):self.place()
        self.assertEqual(bad.read_bytes(),b'3'*32+b'\n');self.assertFalse((self.data/'.gfctl-volume-id').exists());bad.unlink()
        saved=self.data/'old';self.db.rename(saved);self.db.write_bytes(saved.read_bytes())
        with self.assertRaisesRegex(ValueError,'replaced'):self.place()
        self.assertFalse(any(self.start.iterdir()))
    def test_real_child_exit_recovers_only_the_ordered_prefix(self):
        for idx,name in enumerate(m.NAMES):
            pid=os.fork()
            if not pid:
                self.place(checkpoint=lambda point:os._exit(79) if point==name else None);os._exit(90)
            self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid,0)[1]),79)
            self.assertEqual(sum(bool(x) for x in m.prefix(self.start,self.data,self.token)),idx+1)
        self.assertEqual(self.place()['result'],'STARTUP_IDENTITY_ALREADY_VERIFIED')
    def test_fixed_docker_projection_only_and_no_unhealthy_duplicate_or_foreign_volume(self):
        # A local socket inode suffices for the projected-CLI test, without opening/listening on any socket.
        path=self.base/'docker.sock';os.mknod(path,stat.S_IFSOCK|0o660);path.chmod(0o660)
        vr='gf3-data|local|local|'+str(m.DATA)+'|none';cr='a'*64+'|sha256:'+'1'*64+'|/gf3-gf3-app-1|gf3|gf3-app|true|healthy|2026-12-22T21:16:23.123Z|volume:gf3-data:'+str(m.DATA)+':true'
        def run(vr,cr):
            def fake(argv,**kw):
                self.assertEqual(argv[:3],('/usr/bin/docker','--host','unix:///run/docker.sock'))
                self.assertIn(argv[3:5],(('volume','inspect'),('container','inspect')));self.assertEqual(kw['env'],m.ENV)
                if argv[3]=='volume':self.assertIn('{{if .Options}}nonempty{{else}}none{{end}}',argv[-2])
                return SimpleNamespace(returncode=0,stdout=((vr if argv[3]=='volume' else cr)+'\n').encode())
            with patch.object(m,'SOCKET',path),patch.object(m.subprocess,'run',side_effect=fake):return m.docker_binding()
        self.assertEqual(run(vr,cr)['container'],'a'*64)
        for v,c in ((vr,cr.replace('healthy','unhealthy')),(vr,cr+'|volume:other:/tmp:true'),(vr.replace('local|local','nfs|local'),cr)):
            with self.assertRaises(ValueError):run(v,c)


@unittest.skipUnless(os.geteuid()==0 and prior.MATERIAL,'needs signed test kit and mapped-root Linux')
class SignedExistingV1(unittest.TestCase):
    def setUp(self):
        f=prior.KitPreflightTest('test_exact_signed_material_untouched_legacy_and_no_writes');f.setUp();self.addCleanup(f.doCleanups);self.f=f
        f.seed_slot();self.when=prior.NOW;self.docker={'container':'a'*64,'image':'sha256:'+'2'*64,'started':'fixture','socket_inode':[99,33]}
        self.data=f.home/'actual-volume';self.data.mkdir();self.db=self.data/'SQLite.db'
        with sqlite3.connect(self.db) as c:c.execute('create table facts(id integer primary key)')
        c.close()
        self.box=f.hook/'inbox/startup-identity';self.box.mkdir(parents=True)
        self.checkpoint=None
        @contextmanager
        def captured(items):
            with f.captured(items) as mods:
                for (n,_),mod in zip(items,mods):
                    if n=='gfctl_startup_enrollment_control':f.map_control(mod)
                    if n=='gfctl_onehost_startup_identity':
                        mod.DATA=self.data;mod.START=f.startup;mod.docker_binding=lambda:self.docker.copy()
                        if self.checkpoint:
                            before=mod._place_locked
                            def actual(a,b,c,d,e):return before(a,b,c,d,e,checkpoint=self.checkpoint)
                            mod._place_locked=actual
                yield mods
        self.enterContext(patch.object(k,'captured_modules',captured))
    def phase(self,action,**kw):
        with self.f.native((('txn',self.f.parts['transactions']),)) as (tx,):
            return tx.perform(k,SimpleNamespace(action=action,request=prior.REQUEST,**kw),k.sha((self.f.inbox/'kit.json').read_bytes()),clock=lambda:self.when)
    def sign(self,name,doc,role='hooks-site',ns=m.NS):
        p=self.box/(name+'.json');p.write_bytes(k.canonical(doc));self.f.sign(p,role,ns);return k.sha(p.read_bytes())
    def test_seed_has_separate_site_signature_and_never_opens_writer(self):
        plan=self.phase('startup-enroll-plan');self.assertEqual(plan['scope'],m.SCOPE);self.assertEqual(plan['already_present'],[None]*3)
        self.assertFalse(any(self.f.startup.iterdir()));self.assertFalse((self.data/'.gfctl-volume-id').exists())
        once=hashlib.sha256(self.db.read_bytes()).digest()
        for role,ns in (('hooks-approval',m.NS),('hooks-site','gf3-same-host-managed-hooks-site-v1')):
            h=self.sign('initial',plan,role,ns)
            with self.assertRaisesRegex(ValueError,'signature'):self.phase('startup-enroll',confirm=h)
            self.assertFalse(any(self.f.startup.iterdir()))
        h=self.sign('initial',plan);self.assertFalse(self.phase('startup-enroll',confirm=h)['writer_authorized'])
        one=m.prefix(self.f.startup,self.data,plan['token']);self.assertEqual(self.phase('startup-enroll',confirm=h)['result'],'STARTUP_IDENTITY_ALREADY_VERIFIED')
        self.assertEqual(once,hashlib.sha256(self.db.read_bytes()).digest());self.assertEqual(one,m.prefix(self.f.startup,self.data,plan['token']))
        self.assertFalse((self.f.owner/'state').exists());self.assertFalse((self.f.startup/'profile.json').exists())
    def test_partial_loss_expiry_separate_renewal_same_physical_db_and_nonreplay(self):
        plan=self.phase('startup-enroll-plan');h=self.sign('initial',plan)
        pid=os.fork()
        if not pid:
            self.checkpoint=lambda phase:os._exit(78) if phase==m.NAMES[1] else None
            self.phase('startup-enroll',confirm=h);os._exit(90)
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid,0)[1]),78);old=m.prefix(self.f.startup,self.data,plan['token']);self.assertEqual(sum(bool(v) for v in old),2)
        self.when+=303;self.f.boot.write_text('50505050-2222-3333-4444-555555555555\n')
        with self.assertRaisesRegex(ValueError,'expired-or-changed'):self.phase('startup-enroll',confirm=h)
        renewal=self.phase('startup-enroll-plan');self.assertEqual(renewal['already_present'],old);self.assertEqual(renewal['initial_sha256'],h)
        self.assertEqual(renewal['token'],plan['token']);self.assertNotEqual(renewal['live']['boot'],plan['live']['boot'])
        h2=self.sign('renewal',renewal);self.assertFalse(self.phase('startup-enroll',confirm=h2)['handover']);self.assertEqual(old[:2],m.prefix(self.f.startup,self.data,plan['token'])[:2])
    def test_docker_orphan_busy_lock_stale_inode_and_extra_scope_do_not_write(self):
        import fcntl
        plan=self.phase('startup-enroll-plan');h=self.sign('initial',plan)
        with self.f.locks[0].open('rb') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.assertRaisesRegex(ValueError,'busy'):self.phase('startup-enroll',confirm=h)
        journal=self.f.owner/'gfctl-v1-session.json';journal.write_text('unknown')
        with self.assertRaisesRegex(ValueError,'commissioned-v1'):self.phase('startup-enroll',confirm=h)
        journal.unlink();self.docker['container']='f'*64
        with self.assertRaisesRegex(ValueError,'expired-or-changed'):self.phase('startup-enroll',confirm=h)
        self.docker['container']='a'*64
        moved=self.db.with_suffix('.retained');self.db.rename(moved);self.db.write_bytes(moved.read_bytes())
        with self.assertRaisesRegex(ValueError,'different-signed'):self.phase('startup-enroll',confirm=h)
        self.assertFalse(any(self.f.startup.iterdir()));self.assertFalse((self.data/'.gfctl-volume-id').exists())
