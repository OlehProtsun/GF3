"""The private owner's real application startup and shutdown can fail independently. Neither voids the other."""
import importlib,sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3];D=ROOT/'tools/gfctl/lab/single_host';sys.path.insert(0,str(D))
import hosted_managed_restore as trial

class Refusal(unittest.TestCase):
    def test_primary_start_and_bad_cleanup_are_preserved_even_if_diagnostics_fail(self):
        for report_breaks in (False,True):
            captured=[];later=[]
            def run(step):step('wait-health');raise ValueError('primary-should-survive')
            def stop():later.append('real cleanup required');raise OSError('cleanup-detail-not-for-output')
            def diagnose(*v):
                captured.append(v)
                if report_breaks:raise RuntimeError('diagnostic unavailable')
            with self.assertRaisesRegex(ValueError,'primary-should-survive'):trial.attempt(run,stop,diagnose)
            self.assertEqual(later,['real cleanup required']);self.assertEqual(captured,[('wait-health','refused','filesystem-or-process')])
    def test_clean_exit_is_still_required_and_interruption_still_closes(self):
        seen=[]
        def ready(step):step('served');return [1]
        def stop():raise RuntimeError('unverified exit')
        with self.assertRaisesRegex(RuntimeError,'unverified exit'):trial.attempt(ready,stop,lambda *v:seen.append(v))
        self.assertEqual(seen,[('served',None,'refused')])
        self.assertEqual(trial.attempt(ready,lambda:None,lambda *v:seen.append(v)),[1])
        def gone(step):raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):trial.attempt(gone,lambda:seen.append('cleanup'),lambda *v:None)
        self.assertIn('cleanup',seen)
    def test_container_attestation_precedes_start_and_is_inside_preserving_attempt(self):
        import ast
        tree=ast.parse((D/'hosted_managed_restore.py').read_text())
        serve=next(f for f in ast.walk(tree) if isinstance(f,ast.FunctionDef) and f.name=='serve')
        names={n.args[0].value:n.lineno for n in ast.walk(serve) if isinstance(n,ast.Call) and isinstance(n.func,ast.Name)
               and n.func.id=='step' and n.args and isinstance(n.args[0],ast.Constant)}
        self.assertLess(names['image-config'],names['created-config']);self.assertLess(names['created-config'],names['start'])
        self.assertLess(names['start'],names['wait-health'])
        self.assertTrue(any(isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id=='attempt' and n.args[0].id=='serve'
                            for n in ast.walk(tree)))
    def test_only_bounded_classes_not_private_docker_or_application_text_leave_guest(self):
        secret=b'do-not-export this password-or-auth-response'
        self.assertEqual(trial.classified(secret+b' read-only file system; OCI runtime create failed'),['filesystem-readonly','oci-create'])
        self.assertEqual(trial.classified(secret),[])
        with self.assertRaises(ValueError):trial.classified(b'X'*(3*1024*1024+1))
        s=trial.safe_state({'Status':'created','Error':secret,'ExitCode':128,'Running':False,'Pid':0,'Health':{'Status':'starting','Log':[secret]},
            'StartedAt':secret,'FinishedAt':'2026-12-23T09:45:45.123456789Z','Env':[secret]})
        self.assertNotIn(secret.decode(),repr(s));self.assertIsNone(s['started']);self.assertEqual(s['finished'],'2026-12-23T09:45:45.123456789Z')
        self.assertEqual((s['status'],s['exit'],s['health'],s['pid_zero'],s['has_error']),('created',128,'starting',True,True))
        self.assertEqual(trial.safe_state({'Error':'secret request at path: OCI runtime create failed on cgroup'})['error_classes'],['cgroup','oci-create'])
