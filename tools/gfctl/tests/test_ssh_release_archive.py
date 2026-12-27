"""Historical evidence tests. Fake verifier output is never a release authorization."""
import base64
import copy
import hashlib
import pathlib
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from gfctl.adapters import ssh_release_archive as a
from gfctl.adapters import ssh_release_consumer as m
from test_ssh_release_consumer import Backend


class HistoricalTests(unittest.TestCase):
    def setUp(self):
        self.ctx=tempfile.TemporaryDirectory();self.addCleanup(self.ctx.cleanup);self.base=pathlib.Path(self.ctx.name);self.repo=self.base/'git'
        self.git=lambda *args:subprocess.check_output(['git','-C',str(self.repo),*args],stderr=subprocess.DEVNULL)
        self.repo.mkdir();self.git('init','--quiet');self.git('config','user.name','Local qualification');self.git('config','user.email','lab@invalid')
        (self.repo/'.github'/'workflows').mkdir(parents=True);(self.repo/'.github'/'gfctl_publisher').mkdir()
        (self.repo/m.PUBLISHER).write_text('name: synthetic-test-fixture\n');(self.repo/'.github'/'gfctl_publisher'/'policy.py').write_text('# test-only\n')
        self.git('add','.');self.git('commit','--quiet','-m','Local Git inclusion witness'); s=self.git('rev-parse','HEAD').decode().strip()
        tree=self.git('rev-parse','HEAD:.github/gfctl_publisher').decode().strip();self.pin=hashlib.sha256((self.repo/m.PUBLISHER).read_bytes()).hexdigest()
        self.h=Backend();self.h.p['publisher_sha']=s;self.h.master['commit']['sha']=s;self.h.cert.update(buildSignerDigest=s,sourceRepositoryDigest=s)
        self.h.predicate['publisher']['sha']=s;self.h.pub_run['head_sha']=s;self.h.predicate['gate']['policy_revision']=tree
        api=self.h.api;self.h.api=lambda p:[{'path':'.github/gfctl_publisher','type':'dir','sha':tree}] if p.startswith('/contents/.github?ref=') else api(p)
        self.h.verified[0]['attestation']={'bundle':{'test-only':'NOT A REAL SIGNATURE'}}
        self.r=m.inspect(self.h);self.proof=a.read_git(lambda t,o:self.git('cat-file',t,o),self.r)

    def test_exact_five_original_git_objects_include_kernel_and_policy(self):
        a.check_lineage(self.proof,self.r,self.pin)
        for k in a.NAMES:
            mutated=dict(self.proof);mutated[k]=base64.b64encode(base64.b64decode(mutated[k])+b'X').decode()
            with self.subTest(k=k),self.assertRaises(m.ReleaseHold):a.check_lineage(mutated,self.r,self.pin)
        for kw in ({'publisher_sha':'4'*40},{'gate_policy_revision':'a'*40}):
            with self.assertRaises(m.ReleaseHold):a.check_lineage(self.proof,dict(self.r,**kw),self.pin)
        with self.assertRaises(m.ReleaseHold):a.check_lineage(self.proof,self.r,'5'*64)

    def test_selected_receipt_is_not_itself_a_signature_or_live_rollback_grant(self):
        d=self.base/'retained';expectedroot='a'*64
        def read(p,lim):
            if p==m.TRUST:return m.encoded(self.h.p)
            b=p.read_bytes();self.assertLessEqual(len(b),lim);return b
        with patch.object(a,'protected_dir',side_effect=lambda p:pathlib.Path(p)), patch.object(a,'root_pin'), \
             patch.object(m,'System',return_value=self.h), patch.object(a,'obtain_git',return_value=self.proof), \
             patch.object(m,'protected_bytes',side_effect=read),patch.object(a,'local_verify',return_value=self.h.verified) as verifier:
            self.assertEqual(a.capture_retained_release(self.r,d,kernel_sha256=self.pin,root_sha256=expectedroot),self.r)
            self.assertEqual({x.name for x in d.iterdir()},set(a.FILES));self.assertEqual(d.stat().st_mode&0o777,0o700)
            self.assertTrue(all(x.stat().st_mode&0o777==0o600 for x in d.iterdir()))
            # Original source is no longer HEAD: retained proof must not contact GitHub or decide rollback compatibility.
            self.h.branch['commit']['sha']='8'*40
            self.assertEqual(a.verify_retained_release(d,kernel_sha256=self.pin,root_sha256=expectedroot),self.r)
            with self.assertRaisesRegex(m.ReleaseHold,'destination exists'):a.capture_retained_release(self.r,d,kernel_sha256=self.pin,root_sha256=expectedroot)
            with patch.object(a,'local_verify',side_effect=m.ReleaseHold('real verifier refused')):
                with self.assertRaisesRegex(m.ReleaseHold,'real verifier refused'):a.verify_retained_release(d,kernel_sha256=self.pin,root_sha256=expectedroot)
            (d/'release.json').write_bytes(m.encoded(dict(self.r,rootfs_sha256='0'*64)))
            with self.assertRaisesRegex(m.ReleaseHold,'differs'):a.verify_retained_release(d,kernel_sha256=self.pin,root_sha256=expectedroot)
            self.assertGreaterEqual(verifier.call_count,3)

    def test_verifier_receives_own_root_and_raw_manifest_never_remote_tag(self):
        d=self.base/'retained'
        with patch.object(m,'bounded',return_value=b'[]') as f:a.local_verify(d,self.r)
        argv,env=f.call_args.args
        self.assertIn(str(d/'manifest.raw'),argv);self.assertEqual(argv[argv.index('--bundle')+1],str(d/'bundle.json'))
        self.assertEqual(argv[argv.index('--custom-trusted-root')+1],str(a.ROOT));self.assertEqual(argv[argv.index('--signer-digest')+1],self.r['publisher_sha'])
        self.assertEqual(argv[argv.index('--source-digest')+1],self.r['publisher_sha']);self.assertNotIn('GH_TOKEN',env)
        self.assertEqual(env['HTTPS_PROXY'],'http://127.0.0.1:9');self.assertFalse(any(x.startswith('oci://') for x in argv))

    def test_failed_local_signature_never_leaves_a_sealed_history_record(self):
        d=self.base/'retained'
        with patch.object(a,'protected_dir',side_effect=lambda p:pathlib.Path(p)),patch.object(a,'root_pin'),patch.object(m,'System',return_value=self.h),\
             patch.object(a,'obtain_git',return_value=self.proof),patch.object(a,'verify',side_effect=m.ReleaseHold('signature rejected')):
            with self.assertRaisesRegex(m.ReleaseHold,'signature rejected'):
                a.capture_retained_release(self.r,d,kernel_sha256=self.pin,root_sha256='a'*64)
        self.assertFalse(d.exists())


if __name__ == '__main__':unittest.main()
