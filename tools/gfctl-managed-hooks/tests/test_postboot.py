"""Mapped-root readback: exact raw 3af installed copies + real independent signatures, no real reboot."""
from contextlib import ExitStack, redirect_stdout, redirect_stderr
import io
import json
from pathlib import Path
import os
import shutil
import stat
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

import test_stage as rig
import postboot as p
import drain
import stage as s

REQUEST='2'*32
OLD=rig.HOST['boot_sha256']
NEW=s.sha(b'new-boot-fixture')


@unittest.skipUnless(os.geteuid()==0,'Mapped-root disposable fixture required')
class RetainedPublication(unittest.TestCase):
    def setUp(self):
        self.fx=rig.StagingTest();self.fx.setUp();self.addCleanup(self.fx.doCleanups)
        self.stack=ExitStack();self.addCleanup(self.stack.close)
        root=self.fx.p
        self.committed=root/'committed';self.committed.mkdir(mode=0o700)
        self.review=root/'existing-review.json';self.ledger=root/'existing-ledger.json'
        self.maintenance=root/'maintenance-active.json'
        for k,v in {'COMMITTED':self.committed,'REVIEW':self.review,'LEDGER':self.ledger,'MAINTENANCE':self.maintenance}.items():
            self.stack.enter_context(patch.object(p,k,v))
        for r,(name,_) in s.PAYLOAD.items():self.fx.leg[r].write_bytes(rig.raw(rig.SRC,name))
        review=s.canonical(self.fx.site);self.review.write_bytes(review);self.review.chmod(0o600)
        self.state={'kind':'gf3-same-host-control-v1','review':s.sha(review.removesuffix(b'\n')),
            'generation':0,'owner':'v1','active':None,'requests':{}}
        self.save_state()
        for r in ('publication','postboot'):
            key=self.fx.private/r
            subprocess.run(['/usr/bin/ssh-keygen','-q','-t','ed25519','-N','','-f',str(key)],check=True,timeout=10,capture_output=True)
            b=(self.fx.private/(r+'.pub')).read_bytes().split()[:2]
            (self.fx.trust/r).write_bytes(f'gf3-hook-{r} namespaces="{s.SIGNATURE_ROLES[r]}" '.encode('ascii')+b' '.join(b)+b'\n')
        for name in ('manifest.json','manifest.json.sig'):shutil.copyfile(self.fx.inbox/name,self.committed/name)
        rows={r:{'sha256':s.sha(v.read_bytes()),'bytes':v.stat().st_size,'mode':stat.S_IMODE(v.stat().st_mode)} for r,v in self.fx.leg.items()}
        layout=s.sha(s.canonical({'kind':'gf3-installed-reviewed-hook-layout/1','files':rows}))
        self.pub={'kind':p.KINDS['publication'],'scope':p.SCOPE,'firmware_sha256':rig.HOST['firmware_sha256'],
              'manifest_sha256':s.sha(self.fx.publisher),'service_start':False,'writer_authorized':False,
              'publication':{'kind':drain.KIND,'result':drain.PUBLISHED,'owner':'v1','durable':True,'writer_authorized':False,
              'service_start':False,'machine_sha256':rig.HOST['machine_sha256'],'installed_review_sha256':s.sha(review),
              'installed_layout_sha256':layout,'request':rig.RID,'source':rig.SRC,'publishing_boot_sha256':OLD,
              'managed_publish_plan_sha256':s.sha(b'only synthetic plan')}}
        self.seal('publication.json',self.pub,'publication')
        self.fx.host['boot_sha256']=NEW
        self.original={path:s.sha(path.read_bytes()) for path in (*self.fx.leg.values(),self.review,self.ledger)}

    def seal(self,name,body,role,key=None):
        raw=s.canonical(body);f=self.committed/name;sig=self.committed/(name+'.sig');f.write_bytes(raw)
        if sig.exists():sig.unlink()
        subprocess.run(['/usr/bin/ssh-keygen','-q','-Y','sign','-f',str(self.fx.private/(key or role)),
            '-n',s.SIGNATURE_ROLES[role],str(f)],check=True,timeout=10,capture_output=True)
        return raw

    def save_state(self):
        self.ledger.write_bytes(s.canonical(self.state));self.ledger.chmod(0o600)

    def approval(self,now=rig.NOW):
        return {'kind':p.KINDS['postboot'],'scope':p.SCOPE,'observation':p.observe(REQUEST),
                'issued':now-1,'expires':now+60,'activation_authorized':False}

    def test_exact_cli_challenge_then_independent_signed_postboot_proof_changes_nothing(self):
        for verb in ('challenge','verify-readback'):
            if verb=='verify-readback':
                self.seal('postboot.json',{'kind':p.KINDS['postboot'],'scope':p.SCOPE,'observation':raw,
                   'issued':int(time.time())-1,'expires':int(time.time())+60,'activation_authorized':False},'postboot')
            out=io.StringIO()
            with patch.object(sys,'argv',['postboot.py',verb,'--request',REQUEST]),redirect_stdout(out):self.assertEqual(p.main(),0)
            raw=json.loads(out.getvalue());self.assertIs(raw['activation_authorized'],False)
            self.assertIs(raw['legacy_ingress_certified'],False)
        self.assertEqual(raw['result'],'INDEPENDENT_POSTBOOT_READBACK_VERIFIED')
        self.assertEqual(raw['observation']['owner_state']['generation'],0)
        self.assertEqual(raw['observation']['owner_state']['owner'],'v1')
        self.assertIsNone(raw['observation']['owner_state']['active'])
        self.assertEqual({path:s.sha(path.read_bytes()) for path in self.original},self.original)

    def test_same_boot_wrong_machine_missing_committed_or_staged_only_proof_refuses(self):
        self.fx.host['boot_sha256']=OLD
        with self.assertRaisesRegex(s.Refused,'same-boot'):p.observe(REQUEST)
        self.fx.host['boot_sha256']=NEW
        self.fx.host['firmware_sha256']='a'*64
        with self.assertRaisesRegex(s.Refused,'wrong-exact-publication-binding'):p.observe(REQUEST)
        self.fx.host['firmware_sha256']=rig.HOST['firmware_sha256']
        self.seal('publication.json',{**self.pub,'publication':{**self.pub['publication'],'result':s.STAGED}},'publication')
        with self.assertRaisesRegex(s.Refused,'post-publication-proof'):p.observe(REQUEST)
        (self.committed/'publication.json').unlink()
        with self.assertRaises(FileNotFoundError):p.observe(REQUEST)

    def test_wrong_signature_wrong_request_expiry_or_typed_activation_claim_refuse(self):
        grant=self.approval()
        self.seal('postboot.json',grant,'postboot',key='publication')
        with self.assertRaisesRegex(s.Refused,'signature-refused'):p.check_signed(REQUEST,clock=lambda:rig.NOW)
        self.seal('postboot.json',grant,'postboot')
        with self.assertRaisesRegex(s.Refused,'mismatched'):p.check_signed('3'*32,clock=lambda:rig.NOW)
        with self.assertRaisesRegex(s.Refused,'stale'):p.check_signed(REQUEST,clock=lambda:rig.NOW+60)
        self.seal('postboot.json',{**grant,'activation_authorized':0},'postboot')
        with self.assertRaisesRegex(s.Refused,'mismatched'):p.check_signed(REQUEST,clock=lambda:rig.NOW)

    def test_current_hook_config_and_stock_state_drift_refuse_independently(self):
        engine=self.fx.leg['engine'];old=engine.read_bytes()
        engine.write_bytes(old+b'\n# private mutant')
        with self.assertRaisesRegex(s.Refused,'generation-differs'):p.observe(REQUEST)
        engine.write_bytes(old)
        self.review.chmod(0o644)
        with self.assertRaisesRegex(s.Refused,'ledger-mode'):p.observe(REQUEST)
        self.review.chmod(0o600)
        self.state['owner']='v2';self.save_state()
        with self.assertRaisesRegex(s.Refused,'stock-owner'):p.observe(REQUEST)
        self.state['owner']='v1';self.save_state();self.maintenance.symlink_to(self.fx.p/'absent')
        with self.assertRaisesRegex(s.Refused,'maintenance-is-unresolved'):p.observe(REQUEST)

    def test_closed_legacy_receipt_is_typed_but_unknown_write_intent_is_not_idle(self):
        row={'action':'legacy-engine','target':None,'generation':0,'boot':'2ab5dacf-4fdc-48af-a22f-4cae35485062',
             'issued':None,'approval':None,'status':'no-live-intent'}
        self.state['requests']['3'*32]=row;self.save_state()
        self.assertEqual(p.observe(REQUEST)['owner_state']['completed_legacy_receipts'],1)
        row['status']='live-intent';self.save_state()
        with self.assertRaisesRegex(s.Refused,'unresolved-legacy'):p.observe(REQUEST)

    def test_repeated_independent_witness_keys_and_non_readback_cli_are_refused(self):
        pub=(self.fx.trust/'publication').read_bytes().split()[-1]
        (self.fx.trust/'postboot').write_bytes(f'gf3-hook-postboot namespaces="{s.SIGNATURE_ROLES["postboot"]}" ssh-ed25519 '.encode()+pub+b'\n')
        with self.assertRaisesRegex(s.Refused,'roots-not-separated'):p.observe(REQUEST)
        for args in (['activate-v2'],['verify-readback','--request',REQUEST,'--override']):
            with patch.object(sys,'argv',['postboot.py',*args]),redirect_stderr(io.StringIO()),self.assertRaises(SystemExit) as code:p.main()
            self.assertEqual(code.exception.code,2)


if __name__=='__main__':unittest.main(verbosity=2)
