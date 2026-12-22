"""Private mapped-Linux test: real Git blobs/SSHSIG/stock-shaped locks, no live config."""
from contextlib import contextmanager, ExitStack, redirect_stderr, redirect_stdout
import fcntl
import io
import json
from pathlib import Path
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import drain
import manifest
import stage as s

REPO=Path(__file__).resolve().parents[3]
SRC='3af87317a18471f12dd0dc6406505da1799cc0d9'
BEFORE='8d0bb090a0275b424115034d98c6fbdf98572b46'
HOST={f'{k}_sha256':s.sha(k.encode('ascii')+b'-fixture') for k in ('machine','firmware','boot')}
RID='1'*32
NOW=2000000000


def raw(rev,name):
    return subprocess.check_output(['/usr/bin/git','-C',str(REPO),'show',rev+':deploy/security/'+name],
        env=manifest.ENV,stderr=subprocess.DEVNULL,timeout=10)


@unittest.skipUnless(os.geteuid()==0,'Mapped-root disposable test required; no host-scope work')
class StagingTest(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory(prefix='gfctl-managed-stage-fixture-');self.addCleanup(td.cleanup)
        self.p=Path(td.name);p=self.p
        self.inbox=p/'inbox';self.trust=p/'trust';self.private=p/'keys';self.q=p/'staged';self.original=p/'incumbent';self.runtime=p/'runtime'
        self.locks=(p/'gfctl-prepare.lock',p/'gf3-prod-deploy.lock');self.nonce=0
        for x in (self.inbox,self.trust,self.private,self.q,self.original,self.runtime):x.mkdir(mode=0o700)
        for x in self.locks:x.write_bytes(b'')
        self.leg={k:self.original/k for k in {*s.PAYLOAD,*s.PRESERVED,'menu'}}
        for r,(name,_) in {**s.PAYLOAD,**s.PRESERVED}.items():
            if r!='control':self.leg[r].write_bytes(raw(BEFORE,name))
        self.leg['menu'].write_bytes(b'GF3 v1 fixture menu, do not edit')
        for name,value in (('sqlite',b'not-read-fixture-live-SQLite'),('media',b'not-read-fixture-live-media'),('release',b'unchanged-release-fixture')):
            (self.runtime/name).write_bytes(value)
        self.incumbent=self.existing()
        for r in s.ROLES:
            key=self.private/r
            subprocess.run(['/usr/bin/ssh-keygen','-q','-t','ed25519','-N','','-f',str(key)],check=True,timeout=10,capture_output=True)
            b=(self.private/(r+'.pub')).read_bytes().split()[:2]
            (self.trust/r).write_bytes(f'gf3-hook-{r} namespaces="{s.ROLES[r]}" '.encode('ascii')+b' '.join(b)+b'\n')
        self.stack=ExitStack();self.addCleanup(self.stack.close)
        self.host=HOST.copy()
        for k,v in {'site_facts':lambda:self.host.copy(),'INBOX':self.inbox,'TRUST':self.trust,'STAGING':self.q,'LEGACY':self.leg,
            'MENU':{s.sha(self.leg['menu'].read_bytes())},'LOCKS':self.locks,'STOCK_GATE':(self.leg['control'],p/'maintenance-active.json')}.items():
            self.stack.enter_context(patch.object(s,k,v))
        self.b=manifest.source_material(REPO,SRC)
        self.publisher=self.seal('manifest.json',self.b,'publisher')
        for r,(name,_) in s.PAYLOAD.items():(self.inbox/name).write_bytes(raw(SRC,name))
        before=s.stock()
        self.site={'schema':1,'engine':'gf3-stock-same-host-release-v1','machine_sha256':HOST['machine_sha256'],'source':SRC,
          'sha256':{'menu':before['menu'],'maintenance':before['maintenance'],**{r:b['sha256'] for r,b in self.b['payload'].items()}}}
        signed_site=self.seal('review.json',self.site,'site')
        self.op={'kind':'gf3-same-host-hook-stage-approval/1','scope':s.SCOPE,**HOST,'source':SRC,
          'package_sha256':s.sha(self.publisher),'review_sha256':s.sha(signed_site),'legacy_sha256':s.sha(s.canonical(before)),
          'writer_authorized':False,'install_authorized':False,'service_start':False,'request':RID,'issued':NOW-1,'expires':NOW+60}
        self.approve=self.seal('approval.json',self.op,'approval')
        self.active=self.q/('request-'+RID);self.pending=self.q/('pending-'+RID)

    def seal(self,name,body,role,key=None):
        raw=s.canonical(body);f=self.inbox/name;sig=self.inbox/(name+'.sig');f.write_bytes(raw)
        if sig.exists():sig.unlink()
        subprocess.run(['/usr/bin/ssh-keygen','-q','-Y','sign','-f',str(self.private/(key or role)),'-n',s.ROLES[role],str(f)],
                       check=True,timeout=10,capture_output=True)
        return raw

    def existing(self):
        return {p.name:(p.stat().st_ino,stat.S_IMODE(p.stat().st_mode),s.sha(p.read_bytes())) for d in (self.original,self.runtime) for p in d.iterdir()}

    def do(self,**kwargs):
        kwargs.setdefault('clock',lambda:NOW)
        return s.stage(s.sha(self.approve),**kwargs)

    @contextmanager
    def independent_lock(self,path):
        body='import fcntl,sys; f=open(sys.argv[1],"rb"); fcntl.flock(f,fcntl.LOCK_EX); print("held",flush=True); sys.stdin.read()'
        p=subprocess.Popen([sys.executable,'-I','-S','-B','-c',body,str(path)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
        try:
            self.assertEqual(p.stdout.readline().strip(),'held');yield
        finally:p.communicate(timeout=10)

    def test_real_signatures_and_stock_locks_stage_exact_nonactive_payload(self):
        def locked(phase):
            if phase!='before-inert-publish':return
            for path in self.locks:
                with path.open('rb') as f,self.assertRaises(BlockingIOError):fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        result=self.do(checkpoint=locked)
        self.assertEqual(result['result'],s.STAGED)
        self.assertFalse(any(result[k] for k in ('readback_only','install_authorized','writer_authorized','service_start')))
        self.assertEqual(self.existing(),self.incumbent)
        self.assertTrue(all(stat.S_IMODE(p.stat().st_mode)==0o400 for p in self.active.iterdir()))
        self.assertEqual(s.status(RID)['files'],result['files'])
        self.assertTrue(self.do()['readback_only'])
        self.assertEqual(self.existing(),self.incumbent)

    def test_real_cli_parse_stage_and_status_return_only_inert_receipts(self):
        now=int(time.time())
        signed=self.seal('approval.json',{**self.op,'issued':now-1,'expires':now+60},'approval')
        for args in (['stage-only','--confirm',s.sha(signed)],['status','--request',RID]):
            capture=io.StringIO()
            with patch.object(sys,'argv',['stage.py',*args]),redirect_stdout(capture):
                self.assertEqual(s.main(),0)
            row=json.loads(capture.getvalue())
            self.assertEqual(row['result'],s.STAGED)
            self.assertFalse(any(row[x] for x in ('writer_authorized','install_authorized','service_start')))
        self.assertEqual(self.existing(),self.incumbent)

    def test_short_lived_authority_wrong_issuer_package_or_confirm_never_stages(self):
        self.seal('approval.json',self.op,'approval','site')
        with self.assertRaisesRegex(s.Refused,'managed-signature-refused'):self.do()
        self.approve=self.seal('approval.json',self.op,'approval')
        with self.assertRaisesRegex(s.Refused,'short-lived-stage-approval'):self.do(clock=lambda:NOW+60)
        with self.assertRaisesRegex(s.Refused,'confirmation-differs'):s.stage('b'*64,clock=lambda:NOW)
        p=self.inbox/'gf3_release.py';old=p.read_bytes();p.write_bytes(old+b'\n# private mutant')
        with self.assertRaisesRegex(s.Refused,'hook-bytes-differ'):self.do()
        p.unlink();p.symlink_to(self.leg['engine'])
        with self.assertRaises(OSError):self.do()
        self.assertEqual(tuple(self.q.iterdir()),())

    def test_real_independent_prepare_and_deploy_contention_refuse(self):
        for lock in self.locks:
            with self.subTest(lock=lock.name),self.independent_lock(lock),self.assertRaisesRegex(s.Refused,'v1-lock-busy'):
                self.do()
        self.assertEqual(tuple(self.q.iterdir()),());self.assertEqual(self.existing(),self.incumbent)

    def test_boot_or_legacy_change_refuses_and_there_is_no_install_entry(self):
        self.host['boot_sha256']='a'*64
        with self.assertRaisesRegex(s.Refused,'short-lived-stage-approval'):self.do()
        self.host=HOST.copy()
        guard=self.leg['guard'];guard.write_bytes(guard.read_bytes()+b'\n# drift fixture')
        with self.assertRaisesRegex(s.Refused,'unrecognized-existing-v1'):self.do()
        self.assertEqual(tuple(self.q.iterdir()),())
        for verb in ('install','activate-v2','apply'):
            with patch.object(sys,'argv',['stage.py',verb]),redirect_stderr(io.StringIO()),self.assertRaises(SystemExit) as code:s.main()
            self.assertEqual(code.exception.code,2)

    def test_prepublication_disconnect_never_marks_commissioned_and_touched_pending_refuses(self):
        def disconnect(phase):
            if phase=='before-inert-publish':raise RuntimeError('private fixture lost process')
        with self.assertRaises(RuntimeError):self.do(checkpoint=disconnect)
        self.assertFalse(self.active.exists());self.assertTrue(self.pending.exists())
        self.assertEqual(s.status(RID)['result'],'INERT_STAGE_NOT_PUBLISHED')
        (self.pending/'receipt.json').unlink()
        with self.assertRaisesRegex(s.Refused,'interrupted-or-foreign-stage'):self.do()
        self.assertFalse(self.active.exists());self.assertEqual(self.existing(),self.incumbent)

    def test_boot_changed_and_approval_expired_lost_reply_status_is_read_only(self):
        def disconnect(phase):
            if phase=='after-inert-publish':raise RuntimeError('private fixture lost ACK')
        with self.assertRaises(RuntimeError):self.do(checkpoint=disconnect)
        old=self.active.stat().st_mtime_ns
        self.host['boot_sha256']='a'*64
        self.assertTrue(s.status(RID)['readback_only'])
        with self.assertRaises(s.Refused):self.do(clock=lambda:NOW+80)
        self.assertEqual(self.active.stat().st_mtime_ns,old);self.assertEqual(self.existing(),self.incumbent)

    def test_lock_inode_drift_refuses_even_while_old_descriptor_is_held(self):
        def drift(phase):
            if phase=='before-inert-publish':
                fresh=self.p/'new-lock';fresh.write_bytes(b'');os.replace(fresh,self.locks[1])
        with self.assertRaisesRegex(s.Refused,'lock-readback-changed'):self.do(checkpoint=drift)
        self.assertFalse(self.active.exists());self.assertTrue(self.pending.exists());self.assertEqual(self.existing(),self.incumbent)

    def test_complete_pending_can_finish_only_the_exact_still_signed_stage(self):
        def disconnect(phase):
            if phase=='before-inert-publish':raise RuntimeError('private fixture lost process')
        with self.assertRaises(RuntimeError):self.do(checkpoint=disconnect)
        self.assertEqual(self.do()['result'],s.STAGED);self.assertFalse(self.pending.exists())


class BootBoundaryTest(unittest.TestCase):
    def test_stage_and_same_boot_are_not_managed_publication_or_drain_evidence(self):
        boots={'old':'a'*64,'new':'b'*64}
        pins={'machine_sha256':'c'*64,'installed_review_sha256':'d'*64,'installed_layout_sha256':'e'*64}
        d={'kind':drain.KIND,'result':drain.PUBLISHED,'owner':'v1','durable':True,'writer_authorized':False,'service_start':False,
           **pins,'request':RID,'source':SRC,'publishing_boot_sha256':boots['old'],'managed_publish_plan_sha256':'f'*64}
        def read(x,boot=boots['new'],**kw):return drain.cold_boundary(s.canonical(x),**{**pins,'boot_sha256':boot,'owner':'v1','idle':True,**kw})
        with self.assertRaisesRegex(s.Refused,'same-boot'):read(d,boots['old'])
        for change in ({'result':s.STAGED},{'durable':1},{'writer_authorized':True},{'installed_layout_sha256':'a'*64}):
            with self.subTest(change=change),self.assertRaises(s.Refused):read({**d,**change})
        for bad in ({'idle':False},{'owner':'v2'},{'boot_sha256':'0'*64}):
            with self.subTest(bad=bad),self.assertRaises(s.Refused):read(d,**bad)
        proof=read(d);self.assertEqual(proof['result'],'EARLIER_BOOT_DRAIN_WITNESSED')
        self.assertFalse(proof['activation_authorized']);self.assertTrue(proof['separate_activation_approval_needed'])


if __name__=='__main__':unittest.main(verbosity=2)
