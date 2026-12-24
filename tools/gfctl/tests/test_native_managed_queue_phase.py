"""Exact same-event stock queue diagnosis; no scheduler re-query or permission."""
import base64
from pathlib import Path
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock,patch

D=Path(__file__).resolve().parents[1]/'lab/single_host'
sys.path.insert(0,str(D))
import hosted_pty_boundary as b
import hosted_owner_driver as driver
import hosted_owner_guest as guest
import hosted_managed_release_driver as rel
import qualification as q

CODE='sc-q-f-0-0-0-0-1'
RAW=b'1234 private-unit-token.mount start waiting\n'
BOOT='11111111-2222-3333-4444-555555555555'
RID='1'*32
FLAGS={'production_authorized':False,'canonical_ci_authorized':False,'release_effect_authorized':False,'same_host_lab_only':True}
WHERE={'boot_sha256':q.local_binding('boot',BOOT),'machine_sha256':'b'*64,'vm_uuid':BOOT}
def result(raw=RAW):return subprocess.CompletedProcess(['fixed stock command'],0,stdout=raw)
def detail(raw=RAW,code=CODE):return b.queue_detail_from_result(result(raw),code)
def marker(row):return b'LAB_NATIVE_QUEUE_DETAIL '+base64.b64encode(q.canon(row))+b' END\n'

class QueueObservation(unittest.TestCase):
    def test_exact_hashes_and_known_labels_only(self):
        row=detail();item=row['rows'][0]
        self.assertEqual(item,{'unit_sha256':q.sha(b'private-unit-token.mount'),'job_id_sha256':q.sha(b'1234'),
            'job_type':'start','job_type_sha256':q.sha(b'start'),'state':'waiting','unit_class':'other',
            'unit_suffix':'mount','known_origin':None})
        self.assertFalse(row['contains_raw_output']);self.assertFalse(row['production_authorized'])
        self.assertNotIn('private-unit-token',str(row));self.assertNotIn("'1234'",str(row))
        self.assertEqual(b.checked_queue_detail(row,CODE),row)
        known=detail(b'1234 gfctl-owner-lab-pending.service start running\n')
        self.assertEqual(known['rows'][0]['known_origin'],'deliberate-LAB-negative')
        unknown=detail(b'1234 different.service opaque-secret-kind waiting\n')
        self.assertEqual(unknown['rows'][0]['job_type'],'unknown')
        self.assertNotIn('opaque-secret-kind',str(unknown))

    def test_only_exact_original_refusal_traceback_result_not_new_queue(self):
        # The same control frame naming as stock; exact observed subprocess bytes
        # are injected, not a real service/job or a replacement scanner.
        ns={'res_value':result(),'reason':b.QUEUE}
        exec(compile("def _quiet_scheduler():\n res=res_value\n raise ValueError(reason)\ndef _scheduler_inventory_rows():\n _quiet_scheduler()\n",
                     '/isolated-fixture/control.py','exec'),ns)
        with patch.object(b.subprocess,'run') as command:
            try:ns['_scheduler_inventory_rows']()
            except ValueError as fault:
                self.assertEqual(b.refusal(fault),CODE)
                self.assertEqual(b.queue_observation(fault),detail())
            command.assert_not_called()
        self.assertIsNone(b.queue_observation(ValueError(b.QUEUE)))

    def test_malformed_mismatch_empty_or_overbound_queue_cannot_create_record(self):
        for raw,code in ((b'wrong',CODE),(RAW,'sc-q-f-0-1-0-0-0'),(b'No jobs running.','sc-q-f-0-0-0-0-0'),
                         (b''.join(f'{i} a.service start waiting\n'.encode() for i in range(33)),
                          'sc-q-f-0-0-0-0-33'),(RAW,'sc-q-f-unknown')):
            self.assertIsNone(detail(raw,code))
        row=detail()
        for bad in ({**row,'rows_sha256':'1'*64},{**row,'raw':'private'}, {**row,'refusal':'sc-q-i-0-0-0-0-1'},
                    {**row,'rows':[{**row['rows'][0],'known_origin':'deliberate-LAB-negative'}]},
                    {**row,'rows':[{**row['rows'][0],'job_type':'secret'}]},
                    {**row,'production_authorized':True}):
            with self.assertRaises(ValueError):b.checked_queue_detail(bad,CODE)

    def test_marker_and_original_pty_refusal_no_raw_or_acceptance(self):
        row=detail()
        for raw,expected in ((marker(row),row),(marker(row)*2,None),(b'LAB_NATIVE_QUEUE_DETAIL invalid END\n',None),
                             (marker({**row,'refusal':'sc-q-i-0-0-0-0-1'}),None)):
            p=object.__new__(driver.Pty);p.raw=bytearray(raw+('LAB_NATIVE_REFUSED '+CODE+' END\n').encode())
            p.screen=SimpleNamespace(display=[]);p.proc=Mock()
            with patch.object(driver.select,'select') as select:
                with self.assertRaisesRegex(ValueError,'lab-owner-terminal-'+CODE) as err:p.wait('not-authorized')
                select.assert_not_called()
            self.assertIs(type(err.exception),ValueError);self.assertEqual(err.exception.queue_observation,expected)
            terminal=rel._terminal_failure('await-stage-lease',err.exception,.1)
            self.assertEqual(terminal['queue'],expected);self.assertFalse(terminal['terminal_completed'])
        self.assertIsNone(b.decode_queue_detail(marker(row),'sc-q-f-0-0-0-1-0'))

class IntentReadback(unittest.TestCase):
    def fixture(self,*,folder=False,intent=False,consumed=False,foreign=False,partial=False,drift=False):
        root=Path('/synthetic-root-only-stage-diagnostic');arm=root/'terminal-arm.json';data=root/'owner-inputs'
        basis={'basis':{'test':'fixture-only'},'generation':1}
        state={'owner':'v2','active':None,'generation':1}
        g={'request':RID,'verb':'arm-terminal','action':'v2-stage-release-inputs','programs_sha256':'c'*64,
           'basis_sha256':q.sha(q.canon(basis['basis'])),**WHERE}
        document={'grant':base64.b64encode(q.canon(g)).decode(),'owner_signature':base64.b64encode(b'a'*64).decode(),
                  'console_signature':base64.b64encode(b'b'*64).decode()}
        intent_doc={'request':'9'*32 if foreign else RID,'owner_generation':1,'boot':BOOT,'basis':g['basis_sha256']}
        files={arm:q.canon(document),data/'owner.pem':b'owner-public'}
        if consumed:
            files[root/('terminal-used-'+RID)]=q.canon({'grant':q.sha(q.canon(document))})
            if not partial:files[root/('terminal-basis-'+RID)]=q.canon(basis)
        if intent:files[root/'source-staging/intent.json']=q.canon(intent_doc)
        dirs={root}|({root/'source-staging'} if folder else set())
        ct=Mock();ct.load.return_value=state;ct.boot_id.return_value=BOOT
        def stamp(path):
            if path not in dirs:raise FileNotFoundError()
            return ('stable',str(path))
        if drift:ct.boot_id.side_effect=[BOOT,'99999999-2222-3333-4444-555555555555']
        with patch.object(guest,'STORE',root),patch.object(guest,'ARM',arm),patch.object(guest,'DATA',data),\
             patch.object(guest,'_stage_dir_stamp',side_effect=stamp),patch.object(guest,'_stage_present',side_effect=lambda p:p in files or p in dirs),\
             patch.object(q,'read',side_effect=lambda p,n:files[p]),patch.object(q,'pub_id',side_effect=lambda k:k),\
             patch.object(q,'verify',return_value=g),patch.object(guest.perm,'shape',side_effect=lambda v:v),\
             patch.object(guest,'dependency_digest',return_value='c'*64),patch.object(guest,'role_signatures') as roles:
            value=guest.read_stage_intent(ct,WHERE,(b'console-public',b'attestor-public'),RID)
            roles.assert_called_once();ct.ingress.assert_not_called();ct.app_locks.assert_not_called()
            return value

    def test_bound_intent_or_current_absence_only_no_effect_claim(self):
        for kw,expected in (({},'absent-currently'),({'folder':True,'consumed':True},'directory-without-intent'),
                            ({'folder':True,'intent':True,'consumed':True},'observed-bound')):
            row=self.fixture(**kw)
            self.assertEqual(row['intent_state'],expected)
            self.assertFalse(row['terminal_completed']);self.assertFalse(row['admission_authorized'])
            self.assertEqual(row['intent_sha256'] is not None,expected=='observed-bound')
            second=Mock(return_value=row)
            self.assertEqual(rel._stage_intent_diagnostic(second,RID,BOOT),row)
            second.assert_called_once_with('stage-diagnostic',RID)

    def test_foreign_partial_unbound_or_changed_boot_refuse(self):
        for kw in ({'folder':True,'intent':True,'consumed':True,'foreign':True},
                   {'folder':True,'consumed':False},{'consumed':True,'partial':True},{'drift':True}):
            with self.subTest(kw=kw),self.assertRaises(ValueError):self.fixture(**kw)
        row=self.fixture()
        for bad in ({**row,'request':'9'*32},{**row,'boot_sha256':'0'*64},{**row,'production_authorized':True},
                    {**row,'intent_state':'observed-bound','intent_sha256':'a'*64,'terminal_consumed':False},
                    {**row,'intent_state':'directory-without-intent','terminal_consumed':False}):
            second=Mock(return_value=bad)
            self.assertEqual(rel._stage_intent_diagnostic(second,RID,BOOT)['intent_state'],'unknown')
            second.assert_called_once()
        with patch.object(guest,'read_stage_intent') as call:
            self.assertIsNotNone(call)  # No actual guest/service is required for these fixture tests.

class StageTerminal(unittest.TestCase):
    def test_all_stage_terminal_phases_fail_closed_one_read_no_new_arm_or_effect(self):
        for index,phase in enumerate(rel.STAGE_PHASES):
            with self.subTest(phase=phase):
                fault=ValueError('lab-owner-terminal-'+CODE);fault.queue_observation=detail()
                tty=Mock();tty.__enter__=Mock(return_value=tty);tty.__exit__=Mock(return_value=False)
                calls=[]
                def action(*a,**kw):
                    calls.append(a)
                    if len(calls)==index+1:raise fault
                tty.wait.side_effect=tty.send.side_effect=tty.ok.side_effect=action
                arm=Mock(return_value=RID);pty=Mock(return_value=tty);advance=Mock();check=Mock();ask=Mock(side_effect=ValueError('private'))
                with self.assertRaises(ValueError) as caught:
                    rel.exercise(arm,{'boot_id':BOOT},None,pty,lambda *a:[],check,Mock(),ask,advance)
                self.assertIs(caught.exception,fault);arm.assert_called_once();pty.assert_called_once();advance.assert_not_called()
                self.assertEqual(len(calls),index+1);ask.assert_called_once_with('stage-diagnostic',RID.encode())
                check.assert_called_once();self.assertEqual(check.call_args.args[0],'v2-stage-release-inputs-refused')
                self.assertEqual(check.call_args.kwargs['terminal']['phase'],phase)
                self.assertEqual(check.call_args.kwargs['terminal']['queue'],detail())
                self.assertEqual(check.call_args.kwargs['intent']['intent_state'],'unknown')
                self.assertFalse(check.call_args.kwargs['terminal']['terminal_completed'])

if __name__=='__main__':unittest.main()
