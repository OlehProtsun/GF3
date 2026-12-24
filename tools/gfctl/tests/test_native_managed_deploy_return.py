"""LAB-only terminal evidence: refused PTY never authorizes or retries a Deploy."""
from pathlib import Path
import errno
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock,patch

D=Path(__file__).resolve().parents[1]/'lab/single_host'
sys.path.insert(0,str(D))
import hosted_owner_driver as driver
import hosted_managed_release_driver as rel

RID='1'*32
STAGE='2'*32
OLD,NEW=rel.src.R3,rel.src.TWO
FLAGS={'same_host_lab_only':True,'production_authorized':False,'canonical_ci_authorized':False,'release_effect_authorized':False}
TRACE={'kind':rel.TRACE_KIND,'request':RID,'admission_authorized':False,'deployed':False,
       'refusal':None,'runner_failure':None,'phases':[{'phase':'after-activate-target','snapshot':None},
                                                     {'phase':'completed','snapshot':None}],**FLAGS}
RECEIPT={'kind':'LAB_INSTALLED_V2_TEST_DEPLOY/1','request':RID,'from':OLD,'to':NEW,
         'before_count':90,'after_count':92,'pending':['synthetic','test'],
         'source_legacy_ref_untouched':True,'health_and_db':True,'two_actual_private_rehearsals':True,
         'two_visible_readonly_inodes_checked':True,'real_fenced_point':'f'*64,'nginx_and_guard_unchanged':True,
         'to_image':'image','db_inode':'inode','volume':'volume','writer':'writer','schema':'schema',
         'final_observed':{'release':NEW,'https_db_ok':True,'app_image':'image','db_inode':'inode',
                           'volume':'volume','app':'writer','schema':'schema'},**FLAGS}

class WaitFailure(unittest.TestCase):
    def pty(self,raw=b'',display=(),exit_code=None):
        p=object.__new__(driver.Pty);p.raw=bytearray(raw)
        p.screen=SimpleNamespace(display=list(display));p.feed=Mock();p.master=-1
        p.proc=Mock();p.proc.poll.return_value=exit_code;return p

    def reason(self,kind,*,ready=None,read=None,exc=None,exit_code=None):
        p=self.pty(raw=b'PRIVATE RAW MUST NEVER BE REPORTED',exit_code=exit_code)
        ticks=[0,36,36] if kind=='deadline' else [0,.01,.02]
        with patch.object(driver.time,'monotonic',side_effect=ticks),\
             patch.object(driver.select,'select',return_value=([-1] if ready else [],[],[])),\
             patch.object(driver.os,'read',return_value=read,side_effect=exc):
            with self.assertRaisesRegex(ValueError,'fixed-LAB-owner-terminal-milestone-not-observed') as got:
                p.wait('PRIVATE LABEL')
        self.assertIs(type(got.exception),ValueError)
        self.assertEqual(got.exception.terminal_wait['reason'],kind)
        self.assertEqual(got.exception.terminal_wait['exit_code'],exit_code)
        safe=rel._terminal_failure('await-finished-menu',got.exception,.2)
        self.assertFalse(safe['terminal_completed']);self.assertFalse(safe['contains_raw_output'])
        self.assertNotIn('PRIVATE',str(safe))

    def test_deadline_child_exit_eof_eio_other_io_are_distinct(self):
        self.reason('deadline')
        self.reason('child-exit',ready=False,exit_code=7)
        self.reason('pty-eof',ready=True,read=b'')
        self.reason('pty-eio',ready=True,exc=OSError(errno.EIO,'private'))
        self.reason('pty-io',ready=True,exc=OSError(errno.EBADF,'private'))

    def test_old_visible_and_raw_milestones_and_specific_refusal_unchanged(self):
        for p in (self.pty(display=['LAB_V2_DEPLOY_FINISHED']),self.pty(raw=b'LAB_V2_DEPLOY_FINISHED')):
            with patch.object(driver.select,'select') as sel:
                self.assertIsNone(p.wait('LAB_V2_DEPLOY_FINISHED'));sel.assert_not_called()
        p=self.pty(raw=b'LAB_NATIVE_REFUSED terminal-unknown END')
        with self.assertRaisesRegex(ValueError,'lab-owner-terminal-terminal-unknown') as got:p.wait('other')
        self.assertFalse(hasattr(got.exception,'terminal_wait'))

    def test_unknown_or_malformed_wait_details_are_redacted(self):
        for bad in (None,{'kind':'wrong','raw':'secret'},
                    {'kind':'LAB_PTY_WAIT_FAILURE/1','reason':'deadline','elapsed_ms':True,'exit_code':None},
                    {'kind':'LAB_PTY_WAIT_FAILURE/1','reason':'deadline','elapsed_ms':1,'exit_code':'secret'}):
            fault=ValueError('PRIVATE');fault.terminal_wait=bad
            self.assertIsNone(rel._terminal_failure('await-engine-return',fault,1)['wait'])

class DurableDiagnostic(unittest.TestCase):
    def run_diag(self,trace=TRACE,receipt=RECEIPT,exc=None):
        second=Mock(return_value=receipt,side_effect=exc)
        return rel._completion_diagnostic(trace,second,RID,OLD,NEW,90),second

    def test_completed_same_request_only_one_independent_receipt_and_no_authority(self):
        report,second=self.run_diag()
        second.assert_called_once_with('release-readback',RID)
        self.assertEqual(report,{'state':'durable-receipt-observed','request':RID,
            'receipt_sha256':rel.q.sha(rel.q.canon(RECEIPT)),'terminal_completed':False,
            'admission_authorized':False,'contains_raw_output':False})

    def test_incomplete_foreign_wrong_scope_and_malformed_trace_never_read(self):
        variants=(None,{}, {**TRACE,'request':'9'*32}, {**TRACE,'production_authorized':True},
            {**TRACE,'runner_failure':{'unexpected':True}}, {**TRACE,'refusal':'unknown'},
            {**TRACE,'phases':[TRACE['phases'][0]]}, {**TRACE,'phases':[TRACE['phases'][-1]]},
            {**TRACE,'phases':TRACE['phases']+[TRACE['phases'][-1]]},
            {**TRACE,'phases':[None,TRACE['phases'][-1]]})
        for row in variants:
            report,second=self.run_diag(row)
            self.assertEqual(report['state'],'not-queried');second.assert_not_called()

    def test_receipt_mismatch_or_missing_is_unknown_not_negative_or_retry(self):
        for row in ({},{**RECEIPT,'request':'9'*32},{**RECEIPT,'to':'foreign'},
                    {**RECEIPT,'health_and_db':False},{**RECEIPT,'release_effect_authorized':True},
                    {**RECEIPT,'final_observed':{}},{**RECEIPT,'final_observed':{**RECEIPT['final_observed'],'db_inode':'wrong'}}):
            report,second=self.run_diag(receipt=row)
            self.assertEqual(report['state'],'receipt-unconfirmed')
            self.assertIsNone(report['receipt_sha256']);second.assert_called_once()
        report,second=self.run_diag(exc=ValueError('PRIVATE'))
        self.assertEqual(report['state'],'receipt-unconfirmed');self.assertNotIn('PRIVATE',str(report));second.assert_called_once()

class FailureFlow(unittest.TestCase):
    def exercise_at(self,index,trace=TRACE,*,checkpoint_error=False):
        fault=ValueError('original-terminal-refusal')
        stage=Mock();stage.__enter__=Mock(return_value=stage);stage.__exit__=Mock(return_value=False)
        effect=Mock();effect.__enter__=Mock(return_value=effect);effect.__exit__=Mock(return_value=False)
        calls=[]
        def action(*a,**kw):
            calls.append((a,kw))
            if len(calls)==index+1:raise fault
        effect.wait.side_effect=effect.send.side_effect=effect.ok.side_effect=action
        arm=Mock(side_effect=[STAGE,RID]);pty=Mock(side_effect=[stage,effect]);advance=Mock();check=Mock()
        if checkpoint_error:check.side_effect=[None,ValueError('cannot-save-diagnostic')]
        staged={'new_noncreating_compose_proved':True,'old_protected_diff_refused':True,'no_PROD2_ref_changed':True,
                'images':[[rel.src.TWO],[rel.src.COMPAT]]}
        ask=Mock(side_effect=[staged,trace]+([RECEIPT] if trace is TRACE else []))
        with self.assertRaises(ValueError) as got:
            rel.exercise(arm,None,None,pty,lambda *a:[],check,Mock(),ask,advance)
        self.assertIs(got.exception,fault)
        self.assertEqual(arm.call_count,2);self.assertEqual(pty.call_count,2);advance.assert_not_called()
        self.assertEqual(len(calls),index+1)
        self.assertEqual([x.args[0] for x in ask.call_args_list],
                         ['stage-readback','release-diagnostic']+(['release-readback'] if trace is TRACE else []))
        kwargs=check.call_args.kwargs
        self.assertEqual(check.call_args.args[0],'v2-deploy-ef92-refused')
        self.assertEqual(kwargs['terminal']['phase'],rel.TERMINAL_PHASES[index])
        self.assertFalse(kwargs['terminal']['terminal_completed'])
        self.assertFalse(kwargs['durable']['admission_authorized'])
        return kwargs

    def test_every_terminal_stage_preserves_failure_no_new_grant_or_advance(self):
        for index in range(len(rel.TERMINAL_PHASES)):
            with self.subTest(index=index):
                # Before an observed completion no receipt query; after the actual
                # completion trace, a separate read is possible but cannot pass PTY.
                trace=TRACE if index>=8 else {**TRACE,'phases':TRACE['phases'][:1]}
                row=self.exercise_at(index,trace)
                self.assertEqual(row['durable']['state'],'durable-receipt-observed' if index>=8 else 'not-queried')

    def test_diagnostic_write_error_never_masks_original_terminal_refusal(self):
        self.exercise_at(10,checkpoint_error=True)

    def test_real_textual_return_repaint_keeps_original_visible_note_and_keyboard_gate(self):
        guest=(D/'hosted_owner_guest.py').read_text(encoding='utf-8')
        marker="self.ownership=ct.load();self.note='LAB_V2_DEPLOY_FINISHED';self._draw()"
        self.assertEqual(guest.count(marker),1)
        after=guest[guest.index(marker):guest.index('self.push_screen',guest.index(marker))]
        self.assertIn('self.call_after_refresh(self.refresh,repaint=True,layout=True)',after)
        self.assertNotIn("print('LAB_V2_DEPLOY_FINISHED",guest)
        source=(D/'hosted_managed_release_driver.py').read_text(encoding='utf-8')
        self.assertLess(source.index("t.wait('LAB_V2_DEPLOY_FINISHED')"),source.index("phase='send-quit'"))
        self.assertLess(source.index("phase='await-clean-exit';t.ok()"),source.index("proof=_validate_deploy_receipt(second('release-readback',rid),rid,fr,to,from_n)",source.index("def exercise")))

if __name__=='__main__':unittest.main()
