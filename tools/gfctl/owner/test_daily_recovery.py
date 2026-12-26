"""Owner recovery and retired-receiver boundaries. No production connection, trusted input, credentials or Docker daemon required."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import patch

HERE=Path(__file__).resolve().parent
SUP=HERE.parent/'lab/first_transition/daily_support' if not (HERE/'daily-admission.py').is_file() else HERE

def mod(name,path):
    s=importlib.util.spec_from_file_location(name,path);obj=importlib.util.module_from_spec(s);s.loader.exec_module(obj);return obj
base=mod('original_owner_tests',HERE/'test_daily_owner.py');d=base.d;a=base.a
cc=mod('prepare_exact',SUP/'prepare_canonical.py');p=cc.p

def raw(x):return (json.dumps(x,sort_keys=True,separators=(',',':'))+'\n').encode('ascii')
def put(p,obj):p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(raw(obj));return p

class Recovery(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.home=Path(t.name).resolve();self.site={'host':'lab.invalid','machine_sha256':'5'*64};self.q={
            'kind':'gf3-daily-site-incumbent/1','scope':'read-only-before-publisher-consent','owner':'v2','before':'b'*40,'target':'c'*40,
            'machine_sha256':'5'*64,'boot':'2d14c8fa-aad7-4765-a2a5-7825adccf9d1','generation':9,'review':'6'*64,
            'ci':{'run':43423,'attempt':2},'observed_utc':int(time.time())};self.active=put(self.home/'active-admission.json',self.q)
        self.cfg=put(self.home/'daily.json',{'publisher':'split','results':'/never'});put(self.home/'site.json',self.site)
        self.run=self.home/'runs'/self.q['target'];self.review=self.run/'admission';self.calls=[];self.reply={}
    def through_entry(self):
        def child(name,verb,*args,**kw):
            self.calls.append(verb);self.assertEqual((name,verb),('daily-admission.py','stage-status'));self.assertEqual(args[args.index('--request')+1],'a'*32)
            return types.SimpleNamespace(stdout=raw(self.reply))
        with patch.object(d,'owner_terminal'),patch.object(d,'invoke',side_effect=child),patch.object(sys,'argv',['daily.py','reconcile','--config',str(self.cfg)]),contextlib.redirect_stdout(io.StringIO()) as out:
            d.main();return out.getvalue()
    def pre(self):put(self.review/'no-transfer-exit.json',d.expected_no_transfer(self.active.read_bytes(),self.q))
    def stage(self):
        args={k:self.q[k] for k in ('before','target','machine_sha256','boot','owner','generation','review')};prof={**args,'expires':int(time.time())+600}
        signed={n:raw(prof) if n=='profile.json' else b'LAB-FIXTURE-'+n.encode() for n in ('qualification.json','qualification.json.sig','profile.json','profile.json.sig')}
        (self.review/'site').mkdir(parents=True)
        for n,b in signed.items():(self.review/'site'/n).write_bytes(b)
        pair={n:d.digest(b) for n,b in signed.items()};rid='a'*32
        plan={**args,'kind':'gf3-single-host-daily-site-stage-v1/1','scope':'stage-four-startup-documents-only;no-deploy','request':rid,'ci':self.q['ci'],'next':pair}
        put(self.review/'stage-issued.json',plan);put(self.review/'intent-stage.json',{'kind':'stage','target':self.q['target'],'identity':rid,'state':'intent-not-a-receipt'})
        self.reply={'kind':'gf3-daily-stage-status/1','state':'EXACT_COMPLETED_CURRENT_PAIR','request':rid,'target':self.q['target'],'pending':False,'ready':True,
            'completed_receipt':True,'pair':'exact-new','deployment_performed':False,'terminal':{'kind':'gf3-daily-stage-result/1','request':rid,'target':self.q['target'],
            'approval_sha256':d.digest(raw(plan)),'installed_pair':pair,'deployment_performed':False,'installation_grants_other_than_profile':False}}
    def test_explicit_reconcile_of_no_effect_exit_archives_with_no_network_or_replay(self):
        self.pre();self.assertIn('до першої передачі',self.through_entry());self.assertFalse(self.active.exists());self.assertFalse(self.run.exists());self.assertEqual(self.calls,[])
        self.assertEqual(len(list((self.home/'closed-before-transfer').glob('*/admission/no-transfer-exit.json'))),1)
    def test_no_transfer_missing_or_other_subject_proof_never_unlocks(self):
        self.review.mkdir(parents=True)
        with self.assertRaises((ValueError,OSError)):self.through_entry()
        self.pre();self.q['ci']['attempt']=99;put(self.active,self.q)
        with self.assertRaises((ValueError,OSError)):self.through_entry()
        self.assertTrue(self.active.is_file());self.assertFalse(self.calls)
    def test_no_transfer_contradicted_by_intent_refused(self):
        self.pre();put(self.review/'intent-transfer.json',{'unexpected':True})
        with self.assertRaises(ValueError):self.through_entry()
        self.assertTrue(self.active.is_file());self.assertFalse(self.calls)
    def test_exact_lost_ack_closes_current_subject_after_new_readback_only(self):
        self.stage();self.assertIn('не виконувався',self.through_entry());self.assertFalse(self.active.exists());self.assertEqual(self.calls,['stage-status'])
        self.assertEqual(json.loads((self.review/'reconciled-terminal.json').read_bytes())['readback'],self.reply)
        self.assertFalse((self.review/'stage/stage-result.json').exists())  # never synthesize an apply result
    def test_pending_unknown_mismatch_no_receipt_wrong_pair_wrong_hash_or_numeric_flags_stay_held(self):
        self.stage();actual=raw(self.reply)
        for path,val in [('state','HOLD_LIVE_FACTS_CHANGED'),('pending',True),('completed_receipt',False),('ready',1),('pair','known-mixed'),('request','b'*32),
                         ('terminal.approval_sha256','f'*64),('terminal.request','d'*32),('terminal.installed_pair',{}),('terminal.deployment_performed',0)]:
            self.reply=json.loads(actual);obj=self.reply
            if '.' in path:sub,path=path.split('.');obj=self.reply[sub]
            obj[path]=val
            with self.subTest(path=path,val=val),self.assertRaises(ValueError):self.through_entry()
            self.assertTrue(self.active.exists());self.assertFalse((self.review/'reconciled-terminal.json').exists())
    def test_generation_or_expiry_or_other_boot_refused_before_any_remote_command(self):
        self.stage();pp=self.review/'site/profile.json';initial=pp.read_bytes()
        for k,v in [('generation',10),('boot','e'*36),('expires',int(time.time())-9),('before','f'*40)]:
            x=json.loads(initial);x[k]=v;put(pp,x)
            with self.subTest(k=k),self.assertRaises(ValueError):self.through_entry()
        self.assertTrue(self.active.is_file());self.assertFalse(self.calls)
    def test_readonly_status_never_closes_active(self):
        self.stage()
        with patch.object(d,'owner_terminal'),patch.object(d,'invoke') as call:d.owner(self.cfg,status=True)
        self.assertTrue(self.active.exists());self.assertEqual(call.call_args.args[1],'stage-status')
    def test_busy_owner_lock_refuses_second_mutating_launcher(self):
        self.pre()
        with d.session_lock(self.home),self.assertRaises(OSError):self.through_entry()
        self.assertTrue(self.active.is_file());self.assertEqual(self.calls,[])
    def test_normal_pretransfer_error_records_proof_but_effect_boundary_never_does(self):
        for started in (False,True):
            with self.subTest(started=started),tempfile.TemporaryDirectory() as td:
                h=Path(td).resolve();b=h/'runs'/self.q['target']/'admission';b.parent.mkdir(parents=True);ar=put(h/'active-admission.json',self.q);pin=h/'obs.pin';pin.write_text('1'*64+'\n')
                def stop(common,*unused):
                    if started:a.effect_intent(types.SimpleNamespace(journal=b),'transfer',self.q['target'],'2'*64)
                    raise ValueError('synthetic quota/refusal')
                args=types.SimpleNamespace(site=put(h/'site.json',self.site),keys=h/'public',observation_pin_file=pin,evidence=h/'evidence',previous_catalog=None,out=b,active_observation=ar)
                with patch.object(a,'terminal'),patch.object(a,'perform',side_effect=stop),patch.object(a,'importer_readback',return_value='HOLD_UNAVAILABLE'),self.assertRaises(ValueError):a.prepare_release(args)
                self.assertEqual((b/'no-transfer-exit.json').is_file(),not started)
                if not started:self.assertEqual(json.loads((b/'no-transfer-exit.json').read_bytes()),d.expected_no_transfer(raw(self.q),self.q))
    def test_fresh_no_effect_request_after_early_failure_has_no_poisoned_target(self):
        before=self.home/'previous';before.mkdir();cfg={'reader_gid':42,'builder':'local','builder_socket':'builder.sock','builder_root':'builder-root'};seen=[]
        def prebuild_refused(name,*args,**kw):
            req=Path(args[args.index('--incumbent')+1]);self.assertEqual(req.read_bytes(),raw(self.q));self.assertIn('--owner-managed-receiver',args)
            self.assertFalse((self.home/self.q['target']).exists());seen.append(req);raise subprocess.CalledProcessError(3,'refused before build')
        with patch.object(d,'GUEST',self.home),patch.object(d,'invoke',side_effect=prebuild_refused):
            for i in range(2):
                with self.assertRaises(subprocess.CalledProcessError):d.issue_locked(self.q,raw(self.q),self.home,before,self.home,cfg,0)
        self.assertEqual(len(seen),2);self.assertNotEqual(seen[0],seen[1]);self.assertFalse((self.home/self.q['target']).exists())
    def test_incomplete_or_nonnew_issuer_claim_never_rebuilds(self):
        (self.home/self.q['target']).mkdir();put(self.home/self.q['target']/'incumbent.json',self.q)
        with patch.object(d,'anchor',side_effect=lambda n,*args,**kw:n),patch.object(d,'invoke') as child,self.assertRaises(OSError):d.issue_locked(self.q,raw(self.q),self.home,self.home,self.home,{'reader_gid':42},0)
        child.assert_not_called()

@unittest.skipUnless(os.name=='posix','private Linux receiver tests')
class Lease(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.parent=Path(t.name)/'receivers';self.parent.mkdir(mode=0o700)
    @staticmethod
    @contextlib.contextmanager
    def create(home,retire,before_launch):
        assert retire;before_launch()
        (home/'data').mkdir();(home/'docker.sock').touch();yield home/'docker.sock',home/'data'
    def test_two_requests_retire_exact_different_roots_without_touching_neighbor(self):
        other=self.parent.parent/'protected';other.write_bytes(b'protected');seen=[]
        with patch.object(p,'_isolated_daemon',side_effect=self.create):
            for i in (0,1):
                with p._receiver_lease(self.parent) as (sock,root):
                    self.assertTrue(sock.exists());self.assertEqual(list(root.iterdir()),[]);(root/'image').write_bytes(bytes([i]));(root/'link').symlink_to(other);seen.append(sock)
                self.assertFalse(sock.parent.exists());self.assertEqual(list(self.parent.iterdir()),[])
        self.assertNotEqual(seen[0],seen[1]);self.assertEqual(other.read_bytes(),b'protected')
    def test_failing_work_retires_confirmed_quiet_receiver_only(self):
        with patch.object(p,'_isolated_daemon',side_effect=self.create),self.assertRaisesRegex(ValueError,'quota'):
            with p._receiver_lease(self.parent):raise ValueError('quota')
        self.assertFalse(list(self.parent.iterdir()))
    def test_orphan_or_overlapping_request_refused_without_shared_cleanup(self):
        with patch.object(p,'_isolated_daemon',side_effect=self.create) as launch:
            with p._receiver_lease(self.parent):
                with self.assertRaises(BlockingIOError),p._receiver_lease(self.parent):pass
            (self.parent/'orphan').mkdir()
            with self.assertRaises(ValueError),p._receiver_lease(self.parent):pass
            self.assertTrue((self.parent/'orphan').is_dir());self.assertEqual(launch.call_count,1)
    def test_prelaunch_refusal_never_poisons_empty_receiver_root(self):
        @contextlib.contextmanager
        def config_error(home,retire,before_launch):
            (home/'partial-config').write_bytes(b'unknown config');raise ValueError('no binary/config');yield
        for i in range(2):
            with patch.object(p,'_isolated_daemon',side_effect=config_error),self.assertRaises(ValueError),p._receiver_lease(self.parent):pass
            self.assertEqual(list(self.parent.iterdir()),[])
    def test_failed_real_shutdown_never_removes_receiver_root(self):
        @contextlib.contextmanager
        def shutdown(home,retire,before_launch):
            before_launch();yield home/'socket',home/'data';raise ValueError('unknown daemon exit')
        with patch.object(p,'_isolated_daemon',side_effect=shutdown),self.assertRaises(ValueError),p._receiver_lease(self.parent):pass
        self.assertEqual(len(list(self.parent.iterdir())),1)
    def test_verified_mount_left_under_receiver_refuses_cleanup(self):
        with patch.object(p,'_isolated_daemon',side_effect=self.create),patch.object(p,'_no_submounts',side_effect=ValueError('mounted')),self.assertRaises(ValueError),p._receiver_lease(self.parent):pass
        self.assertEqual(len(list(self.parent.iterdir())),1)
    def test_managed_receiver_refuses_unenrolled_nonroot_or_ci(self):
        with patch.dict(os.environ,{'CI':'true'}),patch.object(p,'_isolated_daemon') as launch,self.assertRaises((ValueError,OSError)),p.owner_receiver():pass
        launch.assert_not_called()
    def test_builder_preflight_or_git_input_failure_never_commits_claim(self):
        # Invoke actual build_once; external Docker/CI/Git are local test seams, not evidence of a real build.
        for at in ('ci','builder','git','docker'):
            with self.subTest(at=at),tempfile.TemporaryDirectory() as td:
                root=Path(td);target=root/('a'*40);out=target/'material';called=[]
                class Daemon:
                    def __init__(self,*args):pass
                    def command(self,*args,**kw):called.append(args[:2]);raise ValueError('uncertain build')
                def phase(when,ret):
                    def f(*x,**kw):
                        if at==when:raise ValueError('preflight')
                        return ret
                    return f
                with patch.object(p,'scope_guard'),patch.object(p,'tool_pin',return_value=root),patch.object(p,'Daemon',Daemon),patch.object(p,'canonical_ci',side_effect=phase('ci',{})),patch.object(p,'verify_builder',side_effect=phase('builder','known')),patch.object(p,'git_source',side_effect=phase('git',1)),self.assertRaises(ValueError):
                    p.build_once(root,'a'*40,out,tool=root,expected_tree='b'*40,scope='publisher-canonical',claim=lambda:target.mkdir(mode=0o700))
                self.assertEqual(target.exists(),at=='docker');self.assertEqual(called,[('buildx','build')] if at=='docker' else [])

if __name__=='__main__':unittest.main(verbosity=2)
