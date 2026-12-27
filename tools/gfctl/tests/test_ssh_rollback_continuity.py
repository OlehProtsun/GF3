"""Installed journal and accepted follow-up admission with REAL Git, locks, SQLite, media; Docker is projected."""
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from gfctl.adapters import ssh_rollback_continuity as follow
from gfctl.adapters import single_host_rollback as rb
from gfctl.core.lab import Blocked

if sys.platform == "linux":
    sys.path.insert(0,str(Path(__file__).resolve().parents[3] / "deploy/security/tests"))
    import test_gf3_same_host_rollback as lab


@unittest.skipUnless(sys.platform == "linux", "native file locks and WAL")
class Landed(unittest.TestCase):
    def setUp(self):
        base = lab.base.ControlTest
        self.write_private = base.write_private
        self.plan_switch = lambda a,i: base.plan(self,a,i)
        self.switch = lambda p: base.switch(self,p)
        base.setUp(self)
        lab.bp.Backup.init(self)
        class Physical(lab.Physical):
            def plan(s,req):
                return {**super().plan(req), 'source_bundle':s.old.name,'baseline': ['bridge', '172.28.0.0/16', 'gf3-data']}
            def candidate(s,n):
                return s.root/('release-'+s.prior[:12]+'-rollback'+n['request'])
            def db(s): return s.data
        self.rt = rt = Physical(self)
        self.prep = SimpleNamespace(release=SimpleNamespace(git=rt.git, container=self.read_app))
        # C genuinely reverts B to A's source tree while retaining B in its Git ancestry. No HEAD change.
        self.correct = rt.git('commit-tree',rt.t_tree,'-p',rt.head,'-m','Fix before rollout').strip()
        self.envelope = rb.plan(self.control,runtime=lambda _: rt)
        self.n = n = self.envelope['native']
        self.result = rb.apply(self.control,self.envelope,'ROLLBACK '+rt.prior,runtime=lambda _: rt)
        self.manifest={'sha':rt.prior,'baseline':n['baseline'],'managed_image_rollback':n['request'],
                       'source_sha':rt.head,'qualification_sha256':n['qualification']}
        self.container_id=self.result['container_id']; self.current_image=rt.priorid

    def read_app(self,name):
        self.assertEqual(name,'gf3-app')
        return {'Id':self.container_id,'Image':self.current_image,'State':{'Running':True,'Health':{'Status':'healthy'}},
                'Config':{'Labels':{'org.opencontainers.image.revision':self.rt.prior}}}

    def check(self,sha=None):
        reviewed=(self.rt.check(),self.rt.candidate(self.n),self.manifest,None,None,None,self.n['baseline'],[self.container_id])
        with patch.object(rb,'Installed',return_value=self.rt), self.control.app_locks():
            return follow.verify_landed_rollback(self.control,self.prep,reviewed,sha or self.correct)

    def test_return_to_A_then_corrected_C_no_head_or_ledger_repair_even_after_reboot_and_new_writes(self):
        self.assertEqual(self.rt.check(),self.rt.prior)
        self.live.execute("INSERT INTO records(token) VALUES('employee entered after rollback')");self.live.commit()
        self.boot.write_text('77777777-1111-4444-8888-222222222222\n')
        before=self.ledger.read_bytes(); events=list(self.rt.calls); protected=self.rt.protected()
        self.assertEqual(self.check(),self.result['result_sha256'])
        self.assertEqual(self.rt.check(),self.rt.prior);self.assertEqual(self.ledger.read_bytes(),before)
        self.assertEqual(self.rt.calls,events);self.assertEqual(self.rt.protected(),protected)
        self.assertEqual(self.live.execute("SELECT COUNT(*) FROM records WHERE token='employee entered after rollback'").fetchone(),(1,))
        self.assertEqual((self.media/self.gif).read_bytes(),self.payload)

    def test_C_retained_rollback_target_is_original_attested_A_not_a_new_approval(self):
        from gfctl.adapters import ssh_managed_site as s,ssh_managed_reverse as rev
        from gfctl.core import backup_fs as fs
        rt=self.rt;prep=SimpleNamespace(release=SimpleNamespace(STATE=rt.root))
        priorA=rt.root/('release-'+rt.prior[:12]+'-original');priorA.mkdir(mode=0o700)
        fs.write_json(priorA/'release.json',{'sha':rt.prior})
        physicalA=rt.candidate(self.n);fs.write_json(physicalA/'release.json',self.manifest)
        A={'landed':{'site':{'image':{'runtime_image_id':rt.priorid}}}}
        B={'before':{'bundle':priorA.name,'release':rt.prior},'landed':{'site':{'image':{'runtime_image_id':rt.oldid}}}}
        def authority(ctrl,p,folder,g): return {rt.old:B,priorA:A}[folder]
        events=list(rt.calls);before=self.ledger.read_bytes()
        with patch.object(s,'read',side_effect=lambda f,*_:fs.read_json(f)),patch.object(s,'subject',side_effect=authority),patch.object(rb,'Installed',return_value=rt):
            self.assertEqual(rev.historical_prior(self.control,prep,physicalA,rt.prior,{}),A)
            A['landed']['site']['image']['runtime_image_id']='sha256:'+'1'*64
            with self.assertRaises(Blocked):rev.historical_prior(self.control,prep,physicalA,rt.prior,{})
        self.assertEqual(self.ledger.read_bytes(),before);self.assertEqual(rt.calls,events)

    def test_B_cannot_be_retried_by_pressing_11_again(self):
        with self.assertRaisesRegex(Blocked,'withheld'): self.check(self.rt.head)

    def test_new_commit_with_identical_discarded_tree_or_noncanonical_ancestry_is_not_a_correction(self):
        empty=self.rt.git('commit-tree',self.rt.s_tree,'-p',self.rt.head,'-m','Empty change').strip()
        with self.assertRaisesRegex(Blocked,'discarded-tree'): self.check(empty)
        fork=self.rt.git('commit-tree',self.rt.t_tree,'-p',self.rt.prior,'-m','Separate branch').strip()
        with self.assertRaises(ValueError): self.check(fork)

    def test_missing_marker_or_stale_ledger_receipt_is_not_a_grant(self):
        self.manifest.pop('managed_image_rollback');
        with self.assertRaisesRegex(Blocked,'unidentified'): self.check()
        self.manifest['managed_image_rollback']=self.n['request']
        state=self.control.load();state['requests'][self.n['request']]['result_sha256']='e'*64
        self.write_private(self.ledger,state)
        with self.assertRaises(Blocked): self.check()

    def test_replaced_container_or_db_cannot_inherit_completed_receipt(self):
        self.container_id='c'*64
        with self.assertRaisesRegex(Blocked,'current-container'): self.check()
        self.container_id=self.result['container_id']
        other=self.root/'replaced.sqlite';other.write_bytes(b'not the verified database')
        with patch.object(self.rt,'db',return_value=other), self.assertRaisesRegex(Blocked,'storage-identity'): self.check()

    def test_normal_deployments_do_not_invoke_rollback_or_write_anything(self):
        raw=(self.rt.head,self.rt.old,{'sha':self.rt.head,'previous':'original'})
        with patch.object(rb,'Installed',side_effect=AssertionError('unexpected rollback action')):
            self.assertIsNone(follow.verify_landed_rollback(None,None,raw,self.correct))
        with self.assertRaisesRegex(Blocked,'no automatic repair'):
            follow.verify_landed_rollback(None,None,(self.rt.head,self.rt.old,{'sha':self.rt.prior}),self.correct)
