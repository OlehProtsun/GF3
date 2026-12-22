import io, json, os, sys, unittest
from contextlib import redirect_stdout
from copy import deepcopy
from pathlib import Path
H=Path(__file__).resolve().parent
sys.path.insert(0,str(H))
import checks, prepare_verified
from gfctl.adapters.host_restore_peer import Recovery
from gfctl.contracts import canonical

class Checkpoints(unittest.TestCase):
    def setUp(self):
        self.one=dict(backup='gf-'+'a'*32,snapshot='b'*64,manifest='c'*64,repository='d'*64,image='sha256:'+'1'*64,
                      release='2'*40,backup_type='full-dr',captured_at='2026-01-01T10:00:00+00:00')
        self.two=dict(self.one,backup='gf-'+'f'*32,snapshot='0'*64,manifest='1'*64,captured_at='2026-01-01T10:00:10+00:00')
        self.old='3'*64;self.new='4'*64
    def test_require_two_real_ordered_points(self):
        checks.distinct_points(self.one,self.two,self.old,self.new)
        for k in ('backup','snapshot','manifest','captured_at'):
            with self.subTest(k=k), self.assertRaises(ValueError):
                checks.distinct_points(self.one,dict(self.two,**{k:self.one[k]}),self.old,self.new)
        for k,v in [('repository','0'*64),('image','changed'),('backup_type','db-only')]:
            with self.subTest(k=k), self.assertRaises(ValueError):
                checks.distinct_points(self.one,dict(self.two,**{k:v}),self.old,self.new)
        with self.assertRaises(ValueError):checks.distinct_points(self.one,self.two,self.old,self.old)
    def test_only_exact_policy_refusal_is_evidence(self):
        valid={'code':3,'error':'Request blocked by lab policy; inspect identity, state and role.'}
        with self.assertRaises(checks.SelectionDenied):checks.policy_denial(valid,3)
        for rc,doc in [(6,valid),(3,dict(valid,code=True)),(3,dict(valid,operation_id='1')),(255,{}),(3,dict(valid,plan={})),(3,dict(valid,error='transport failure'))]:
            with self.subTest(rc=rc,doc=doc),self.assertRaises(AssertionError):checks.policy_denial(doc,rc)
    def test_no_submit_or_replay(self):
        owner=self
        class Adapter:
            def call(self,verb,**kw):
                owner.assertEqual((verb,kw['copy']),('plan',owner.two['backup']))
                checks.policy_denial({'code':3,'error':'Request blocked by lab policy; inspect identity, state and role.'},3)
        p={'current':{'vms':[{'host':'lab-a'},{'host':'lab-b'}]},'consent':{'review_digest':'3'*64}}
        f={'backup_id':self.two['backup'],'snapshot':self.two['snapshot'],'backup_manifest_sha256':self.two['manifest'],'repository_id':self.two['repository']}
        checks.decline_locked_selection(Adapter(),self.two['backup'],'fixed',p,f)
        class Dead:
            def call(self,*args,**kw):raise TimeoutError()
        with self.assertRaises(TimeoutError):checks.decline_locked_selection(Dead(),self.two['backup'],'fixed',p,f)
        with self.assertRaises(AssertionError):checks.decline_locked_selection(Adapter(),self.one['backup'],'fixed',p,f)
    def test_unreviewed_prelude_is_refused(self):
        with self.assertRaises(ValueError):prepare_verified.prelude(b'echo synthetic\n'+prepare_verified.END)
if __name__=='__main__':unittest.main()
