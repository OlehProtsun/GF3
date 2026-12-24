"""Regression tests for the disposable SSH precheck; observations never replace stock authority."""
import ast
from pathlib import Path
import re
import sys
import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[3]
D=ROOT/'tools/gfctl/lab/single_host'
sys.path.insert(0,str(D))
import hosted_pty_boundary as boundary

SCOPE='session-42.scope'
STABLE={'docker-'+'a'*64+'.scope':'unchanged','known.service':'unchanged'}
def pt(stamp,rows):return ((1,2,3,4,5,6,stamp,stamp),rows)
def check_points(points,closing=lambda name,deadline:True,quiet=lambda:None):
    it=iter(points);end=points[-1];clock=[0.]
    def sleep(n):clock[0]+=max(n,.001)
    return boundary._settle(quiet,lambda:next(it,end),closing,lambda:clock[0],sleep)

class Boundary(unittest.TestCase):
    def test_only_preexisting_positive_closing_session_can_drain(self):
        initial={**STABLE,SCOPE:'original'}
        self.assertEqual(check_points([pt(0,initial),pt(0,initial),pt(1,STABLE)]),(1,1))
        self.assertEqual(check_points([pt(0,initial)],lambda *args:False),(1,0))
    def test_unknown_or_replaced_or_reappearing_unit_never_clears(self):
        initial={**STABLE,SCOPE:'old'}
        for row in ({**initial,'unreviewed.service':'x'}, {**initial,'known.service':'changed'},
                    {**initial,SCOPE:'replaced-id'}, {SCOPE:'old'}):
            with self.subTest(row=row),self.assertRaisesRegex(ValueError,'^sc-pre-'):
                check_points([pt(0,initial),pt(1,row)])
        with self.assertRaisesRegex(ValueError,'^sc-pre-replaced$'):
            check_points([pt(0,initial),pt(1,STABLE),pt(2,initial)])
        with self.assertRaisesRegex(ValueError,'^sc-pre-changing$'):
            check_points([pt(0,initial),pt(1,initial)])
        with self.assertRaisesRegex(ValueError,'^sc-pre-changing$'):
            check_points([pt(0,initial),pt(1,STABLE)],lambda *args:False)
    def test_active_queue_never_retried_even_if_next_observation_would_be_quiet(self):
        for at in (0,1,3):
            calls=[]
            def quiet():
                calls.append(1)
                if len(calls)-1==at:raise ValueError(boundary.QUEUE)
            with self.subTest(at=at),self.assertRaisesRegex(ValueError,'system scheduler transaction'):
                check_points([pt(0,{**STABLE,SCOPE:'known'})],quiet=quiet)
            self.assertEqual(len(calls),at+1)
    def test_unresolved_session_times_out_before_any_new_authority(self):
        with self.assertRaisesRegex(ValueError,'^sc-pre-timeout$'):
            check_points([pt(0,{**STABLE,SCOPE:'known'})])
    def test_fresh_guest_session_provenance_is_required_before_waiting(self):
        def answer(state='closing',service='sshd',name='gfctl-lab',remote='yes',scope=SCOPE):
            raw=f'State={state}\nService={service}\nScope={scope}\nName={name}\nRemote={remote}\n'.encode()
            return SimpleNamespace(returncode=0,stdout=raw)
        inputs=(answer(),answer(state='active'),answer(state='online'),answer(service='other'),
                answer(name='root'),answer(remote='no'),answer(scope='session-43.scope'),
                SimpleNamespace(returncode=1,stdout=b''))
        for i,result in enumerate(inputs):
            with self.subTest(i=i),patch.object(boundary.time,'monotonic',return_value=0.),patch.object(boundary.subprocess,'run',return_value=result) as runner:
                if i<3:self.assertEqual(boundary._closing(SCOPE,4),i==0)
                else:
                    with self.assertRaisesRegex(ValueError,'^sc-pre-unverified$'):boundary._closing(SCOPE,4)
                argv=runner.call_args.args[0]
                self.assertEqual(argv[:4],('/usr/bin/loginctl','--no-pager','show-session','42'))
                self.assertEqual(sorted(argv[4:]),sorted('--property='+k for k in ('State','Scope','Service','Name','Remote')))
    def test_precheck_command_errors_are_safe_fixed_refusals(self):
        for outcome,tag in ((subprocess.TimeoutExpired('private',2),'sc-pre-timeout'),
                            (FileNotFoundError('private'),'sc-pre-unverified'),
                            (SimpleNamespace(returncode=0,stdout=b'\xffprivate'),'sc-pre-unverified')):
            runner=({'side_effect':outcome} if isinstance(outcome,Exception) else {'return_value':outcome})
            with self.subTest(tag=tag),patch.object(boundary.time,'monotonic',return_value=0.),patch.object(boundary.subprocess,'run',**runner):
                with self.assertRaisesRegex(ValueError,'^'+tag+'$') as caught:boundary._closing(SCOPE,4.)
                self.assertEqual(boundary.refusal(caught.exception),tag)
    def test_exact_failing_query_only_counts_fixed_classes_and_distinguishes_initial_final(self):
        class Refused(ValueError):pass
        # These names mirror the immediate pinned stack. No re-query is allowed.
        code=("def _quiet_scheduler():\n res=actual\n raise Refused(reason)\n"
              "def scheduler_raw_observation_rows(): _quiet_scheduler()\n"
              "def _scheduler_inventory_rows(): (scheduler_raw_observation_rows if initial else _quiet_scheduler)()\n")
        secret='session-private-user-data.service'
        jobs=(f'7 {secret} stop waiting\n8 session-42.scope stop running\n9 gf3-guard.service start running\n').encode()
        for initial in (False,True):
            for reason,result,expected in (
                (boundary.QUEUE,SimpleNamespace(stdout=jobs,returncode=0),'sc-q-{}-1-1-0-0-1'),
                (boundary.QUEUE,SimpleNamespace(stdout=b'unparsed',returncode=0),'sc-q-{}-unknown'),
                (boundary.QUEUE,SimpleNamespace(stdout=jobs,returncode=1),'sc-q-{}-failed'),
                ('pending at/batch spool; no ownership change',None,'sc-at-spool'),
                ('something confidential',None,None)):
                with self.subTest(initial=initial,reason=reason):
                    ns={'actual':result,'initial':initial,'Refused':Refused,'reason':reason}
                    exec(compile(code,'control.py','exec'),ns)
                    try:ns['_scheduler_inventory_rows']()
                    except Refused as e:tag=boundary.refusal(e)
                    else:self.fail('required denial')
                    self.assertEqual(tag,expected and expected.format('i' if initial else 'f'))
                    if tag:
                        self.assertRegex(tag,'^'+boundary.PATTERN+'$')
                        self.assertNotIn(secret,tag)
        self.assertIsNone(boundary.refusal(ValueError('pending at/batch spool; no ownership change')))
    def test_pinned_guest_performs_one_original_stock_admission_after_precheck(self):
        body=ast.parse((D/'hosted_owner_guest.py').read_text(encoding='utf-8'))
        method=next(f for f in body.body if isinstance(f,ast.FunctionDef) and f.name=='read_terminal_guard')
        text=ast.unparse(method)
        self.assertLess(text.index('boundary.pre_terminal(stock)'),text.index('q.read(ARM,'))
        self.assertLess(text.index('boundary.pre_terminal(stock)'),text.index('ct.ingress()'))
        self.assertEqual(text.count('get_grant('),1)
        self.assertEqual(text.count('ct.ingress()'),1)
        self.assertFalse(any(isinstance(n,(ast.For,ast.While)) for n in ast.walk(method)))
        policy=next(f for f in body.body if isinstance(f,ast.FunctionDef) and f.name=='control')
        self.assertIn("scheduler(stock) == p['scheduler_sha256']",ast.unparse(policy))
        self.assertIn("'hosted_pty_boundary.py'",(D/'hosted_owner_driver.py').read_text(encoding='utf-8'))

if __name__=='__main__':unittest.main()
