"""Regression tests for the disposable SSH precheck; observations never replace stock authority."""
import ast
import json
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


class PostView(unittest.TestCase):
    approved='a'*64
    @staticmethod
    def canon(x):return json.dumps(x,sort_keys=True,separators=(',',':'),ensure_ascii=True).encode('ascii')
    @classmethod
    def parse(cls,wire):
        val=json.loads(wire)
        if type(val) is not dict or cls.canon(val)!=wire:raise ValueError('invalid')
        return val
    def test_exact_failing_query_is_not_lost_or_retried_and_not_added_to_signed_basis(self):
        class Refused(Exception):pass
        f={'Refused':Refused,'code':boundary.QUEUE,'r':SimpleNamespace(returncode=0,stdout=b'6 session-2.scope stop running\n41 hidden-name.service start waiting\n')}
        src=('def _quiet_scheduler():\n res=r\n raise Refused(code)\n'
             'def scheduler_raw_observation_rows(): _quiet_scheduler()\n'
             'def _scheduler_inventory_rows(s): scheduler_raw_observation_rows()\n')
        exec(compile(src,'control.py','exec'),f)
        stock=SimpleNamespace(Refused=Refused)
        calls=[]
        def read(s):
            calls.append(1)
            return f['_scheduler_inventory_rows'](s)
        self.assertIsNone(boundary.observe_scheduler(stock,read))
        reasons=[]
        self.assertIsNone(boundary.observe_scheduler(stock,read,reasons))
        self.assertEqual((len(calls),reasons),(2,['sc-q-i-1-0-0-0-1']))
        reasons=[]
        self.assertEqual(boundary.observe_scheduler(stock,lambda s:self.approved,reasons),self.approved)
        self.assertEqual(reasons,[])
        f['code']='private input not publishable'
        self.assertIsNone(boundary.observe_scheduler(stock,read,reasons))
        self.assertEqual(reasons,['sc-unclassified'])
    def test_one_transport_fixed_command_requires_success_complete_records_and_complete_readback(self):
        facts={k:'synthetic' for k in boundary.FACTS_RECORDS}
        payload=self.canon({'action':'records','identity':{},'records':facts})
        first=self.canon({'count':4,'production_authorized':False,'result':'LAB_RECORDS_STAGED'})
        second=self.canon({'kind':boundary.POST_VIEW_KIND,'basis':{},'scheduler_refusal':None})
        right=first+b'\n'+second+b'\n'
        cases=((0,right,True),(3,right,False),(1,first+b'\n',False),(0,first+b'\n',False),
               (0,second+b'\n',False),(0,second+b'\n'+first+b'\n',False),(0,right[:-1],False),
               (0,right.replace(b'\n',b'\r\n'),False),(0,right+first+b'\n',False),(0,first+b'\n'+b'not-json\n',False),
               (0,first.replace(b':4',b':3')+b'\n'+second+b'\n',False),
               (0,first+b'\n'+second.replace(b'LAB_PRECOMMISSION',b'FOREIGN_PRECOMMISSION')+b'\n',False))
        for code,data,accepted in cases:
            calls=[]
            def ssh(command,**kwargs):
                calls.append((command,kwargs))
                return SimpleNamespace(returncode=code,stdout=data)
            with self.subTest(code=code,accepted=accepted):
                if accepted:self.assertEqual(boundary.post_view_transport(ssh,payload,self.parse),self.parse(second))
                else:
                    with self.assertRaises(ValueError):boundary.post_view_transport(ssh,payload,self.parse)
                self.assertEqual(calls,[(boundary.POST_VIEW_COMMAND,{'stdin':payload,'limit':60,'check':False})])
        self.assertEqual(boundary.POST_VIEW_COMMAND,('/usr/bin/sudo -n /usr/bin/python3 -I -S -B /run/gfctl-v1-fixture/qualification/hosted_guest.py'
            ' && exec /usr/bin/sudo -n /usr/bin/python3 -I -S -B /run/gfctl-v1-fixture/qualification/hosted_owner_guest.py post-view-basis'))
        for req in ({'action':'records','records':{'operation.json':'x'}},{'action':'apply','records':facts}):
            with self.assertRaisesRegex(ValueError,'not-facts-only'):
                boundary.post_view_transport(lambda *a,**k:self.fail('unsafe request reached SSH'),self.canon(req),self.parse)
    def test_nonzero_fixed_refusal_never_returns_a_basis_or_exports_private_text(self):
        facts={k:'p' for k in boundary.FACTS_RECORDS}
        payload=self.canon({'action':'records','records':facts})
        first=self.canon({'count':4,'production_authorized':False,'result':'LAB_RECORDS_STAGED'})
        for tag,expected in (('sc-q-i-timeout','sc-q-i-timeout'),('private-token','transport-failed')):
            denial=self.canon({'kind':'LAB_OWNER_REFUSED','production_authorized':False,'effect_site':tag})
            calls=[]
            def run(*a,**kw):
                calls.append(1)
                return SimpleNamespace(returncode=3,stdout=first+b'\n'+denial+b'\n')
            with self.assertRaisesRegex(ValueError,'^lab-owner-post-view-'+expected+'$'):
                boundary.post_view_transport(run,payload,self.parse)
            self.assertEqual(len(calls),1)
    def test_all_fixed_diagnostic_classes_are_only_legal_on_a_missing_scheduler(self):
        for tag in (*boundary.CODES.values(),*boundary.PRE,'sc-unclassified','sc-q-i-unknown','sc-q-i-failed','sc-q-i-timeout','sc-q-i-io','sc-q-i-0-0-0-0-1'):
            base={'scheduler_sha256':None,'publication_sha256':None,'ledger_sha256':None}
            self.assertIs(boundary.custody_observation(base,self.approved,tag)['scheduler_present'],False)
            with self.assertRaisesRegex(ValueError,'invalid-observation'):
                boundary.custody_observation({**base,'scheduler_sha256':self.approved},self.approved,tag)
    def test_original_gate_positive_negative_matrix_is_preserved_and_diagnostic_cannot_grant(self):
        for observed,cause in ((self.approved,None),('b'*64,None),(None,'sc-q-i-1-0-0-0-1'),(None,'sc-unclassified')):
            for pub in (None,'d'*64):
                for ledger in (None,'e'*64):
                    basis={'scheduler_sha256':observed,'publication_sha256':pub,'ledger_sha256':ledger}
                    metadata=boundary.custody_observation(basis,self.approved,cause)
                    unchanged=(observed==self.approved and pub is None and ledger is None)
                    self.assertEqual(unchanged,all(metadata[k] for k in ('scheduler_present','scheduler_matches_mirror','publication_absent','ledger_absent')))
                    self.assertEqual(metadata['scheduler_refusal'],cause)
        for observed,cause in ((None,None),(self.approved,'sc-unclassified'),(None,'confidential'),('??',None)):
            with self.assertRaisesRegex(ValueError,'invalid-observation'):
                boundary.custody_observation({'scheduler_sha256':observed,'publication_sha256':None,'ledger_sha256':None},self.approved,cause)
        h=ast.parse((D/'hosted_owner_driver.py').read_text(encoding='utf-8'));run=next(f for f in h.body if isinstance(f,ast.FunctionDef) and f.name=='run')
        old=next(c for c in ast.walk(run) if isinstance(c,ast.Call) and len(c.args)==2 and isinstance(c.args[1],ast.Constant) and c.args[1].value=='no-full-post-view-precommission-custody')
        self.assertEqual(ast.unparse(old.args[0]),"fresh_basis['scheduler_sha256'] == mirror['scheduler_after'] and fresh_basis['publication_sha256'] is None and (fresh_basis['ledger_sha256'] is None)")
        header=ast.unparse(run);self.assertLess(header.index('pre-cold-mirror-prepared'),header.index('post_view_facts()'))
        self.assertLess(header.index('pre-cold-fresh-custody-observed'),header.index('no-full-post-view-precommission-custody'))
        self.assertLess(header.index('no-full-post-view-precommission-custody'),header.index("pub = op('publish')"))
        self.assertIn('validate_context(current, t, p, fresh_basis, before, prg)',header)

class OwnClosureAndBasis(unittest.TestCase):
    BOOT="bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb\n"
    MASTER="session-1.scope"
    OWN="session-42.scope"

    def test_exact_pty_identity_and_marker(self):
        cgroup="0::/user.slice/user-1000.slice/session-42.scope\n"
        props="Name=gfctl-lab\nService=sshd\nRemote=yes\nScope=session-42.scope\nUser=1000\nState=active"
        digest=boundary.scope_digest(self.BOOT,self.OWN)
        self.assertEqual(boundary.session_digest(cgroup,props,self.BOOT),digest)
        for bad in (props.replace("gfctl-lab","other"),props.replace("sshd","login"),props.replace("yes","no"),
                    props.replace("1000","0"),props.replace("active","closing"),props.replace("42","43"),props+"\nState=active"):
            with self.assertRaises(ValueError):boundary.session_digest(cgroup,bad,self.BOOT)
        marker=b"LAB_PTY_SCOPE_"+digest.encode()+b"_END"
        self.assertEqual(boundary.terminal_scope(b"prefix\r\n"+marker),digest)
        for raw in (b"",marker+marker,marker.replace(b"_END",b"_BAD")):
            with self.assertRaises(ValueError):boundary.terminal_scope(raw)

    def test_own_absence_requires_all_three_positive_master_sources(self):
        master=boundary.scope_digest(self.BOOT,self.MASTER);own=boundary.scope_digest(self.BOOT,self.OWN)
        rows=[["1 1000 gfctl-lab tty"],[self.MASTER],[self.MASTER]]
        self.assertTrue(boundary.session_absent(self.BOOT,master,own,*rows))
        for i,extra in enumerate(("42 1000 gfctl-lab pts","session-42.scope.d","session-42.scope")):
            observed=[r[:] for r in rows];observed[i].append(extra)
            self.assertFalse(boundary.session_absent(self.BOOT,master,own,*observed))
            absent=[r[:] for r in rows];absent[i]=[]
            with self.assertRaises(ValueError):boundary.session_absent(self.BOOT,master,own,*absent)
        with self.assertRaises(ValueError):boundary.session_absent(self.BOOT,master,master,*rows)

    def test_only_exact_known_scope_waits_boundedly_no_retry_unknown(self):
        target="a"*64;boot="b"*64;clock=[0.];calls=[]
        def sleep(n):clock[0]+=n
        def read(sid):
            calls.append(sid)
            return {"kind":boundary.CLOSURE_KIND,"sid":sid,"boot_sha256":boot,"absent":len(calls)==3}
        boundary.await_own_closure(read,target,boot,lambda:clock[0],sleep)
        self.assertEqual(calls,[target]*3)
        for bad in ({"absent":None},{"boot_sha256":"c"*64},{"sid":"c"*64},{"kind":"wrong"}):
            calls=[]
            def invalid(sid):
                calls.append(sid)
                return {**{"kind":boundary.CLOSURE_KIND,"sid":sid,"boot_sha256":boot,"absent":False},**bad}
            with self.assertRaises(ValueError):boundary.await_own_closure(invalid,target,boot,lambda:clock[0],sleep)
            self.assertEqual(calls,[target])
        clock[:]=[0.];calls=[]
        def unfinished(sid):
            calls.append(sid)
            return {"kind":boundary.CLOSURE_KIND,"sid":sid,"boot_sha256":boot,"absent":False}
        with self.assertRaisesRegex(ValueError,"closure-timeout"):boundary.await_own_closure(unfinished,target,boot,lambda:clock[0],sleep)
        self.assertEqual(len(calls),24)
        calls=[]
        def refused(sid):calls.append(sid);raise ValueError("unknown-queue")
        with self.assertRaisesRegex(ValueError,"unknown-queue"):boundary.await_own_closure(refused,target,boot,lambda:clock[0],sleep)
        self.assertEqual(calls,[target])

    def test_basis_diagnostic_exact_field_hashes_null_not_equal_and_no_raw(self):
        import qualification as q
        a={k:"never-publish-secret" for k in boundary.BASIS_FIELDS}
        a["scheduler_sha256"]="a"*64
        report=boundary.basis_report(a,None)
        self.assertEqual(report["fields"]["workload"],q.sha(q.canon(a["workload"])))
        self.assertEqual(set(boundary.basis_delta(report,report)["field_state"].values()),{"same"})
        b={**a,"scheduler_sha256":None,"workload":{"secret":"not-public"}}
        result=boundary.basis_delta(report,boundary.basis_report(b,"sc-q-f-2-0-0-0-0"))
        self.assertEqual(result["field_state"]["scheduler_sha256"],"observed-null")
        self.assertEqual(result["field_state"]["workload"],"changed")
        self.assertEqual(result["observed_scheduler_refusal"],"sc-q-f-2-0-0-0-0")
        self.assertEqual(boundary.basis_delta(boundary.basis_report(b,"sc-q-f-2-0-0-0-0"),report)["field_state"]["scheduler_sha256"],"expected-null")
        self.assertNotIn("secret",json.dumps(result))
        self.assertFalse(result["production_authorized"])
        for bad in ({**report,"fields":{**report["fields"],"workload":"unhashed-secret"}},{**report,"scheduler_refusal":"sc-unclassified"},
                    {"fields":{**report["fields"],"scheduler_sha256":None},"scheduler_refusal":None},
                    {"fields":{**report["fields"],"unknown":"a"*64},"scheduler_refusal":None}):
            with self.assertRaises(ValueError):boundary.basis_delta(report,bad)

    def test_signed_basis_report_exactly_matches_original_inspect_field_names(self):
        import hosted_owner_contract as perm
        tree=ast.parse((D/"hosted_owner_guest.py").read_text(encoding="utf-8"))
        inspect=next(x for x in tree.body if isinstance(x,ast.FunctionDef) and x.name=="inspect")
        doc=next(x.value for x in inspect.body if isinstance(x,ast.Return))
        self.assertIsInstance(doc,ast.Dict)
        self.assertEqual({k.value for k in doc.keys if isinstance(k,ast.Constant)}|set(perm.DENIAL),boundary.BASIS_FIELDS)

    def test_notice_only_after_clean_exit_or_explicit_negative_cut(self):
        import hosted_owner_driver as driver
        target="a"*64;raw=b"LAB_PTY_SCOPE_"+target.encode()+b"_END"
        calls=[]
        pt=driver.Pty.__new__(driver.Pty)
        pt.closed_notice=lambda sid:calls.append(sid);pt.scope_notified=False
        pt.raw=raw;pt.master=77
        pt.proc=SimpleNamespace(poll=lambda:0,wait=lambda **_:None,returncode=0,kill=lambda:None)
        pt.ok()
        self.assertEqual(calls,[target])
        pt.proc.returncode=3
        with self.assertRaises(ValueError):pt.ok()
        self.assertEqual(calls,[target])
        with self.assertRaisesRegex(ValueError,"closure-duplicate"):pt.notice_closure()
        self.assertEqual(calls,[target])
        # Fresh separate PTY instance, genuine explicit negative cut path.
        second=driver.Pty.__new__(driver.Pty)
        second.closed_notice=pt.closed_notice;second.scope_notified=False;second.raw=raw
        second.proc=pt.proc;second.master=77
        second.cut()
        self.assertEqual(calls,[target,target])
        pt.proc.poll=lambda:None
        with patch.object(driver.os,"close"):
            pt.__exit__(None,None,None)
        self.assertEqual(calls,[target,target])  # uncertain cleanup not registered as a normal close

if __name__=='__main__':unittest.main()
