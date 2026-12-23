"""The private owner's real application startup and shutdown can fail independently. Neither voids the other."""
import importlib,sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3];D=ROOT/'tools/gfctl/lab/single_host';sys.path.insert(0,str(D))
import hosted_managed_restore as trial

class Refusal(unittest.TestCase):
    def test_full_private_command_matches_original_plus_only_compression_setting(self):
        import ast,subprocess
        source=ast.parse((D/'hosted_managed_restore.py').read_bytes())
        spec=next(n.value for n in ast.walk(source) if isinstance(n,ast.Assign) and [getattr(t,'id',None) for t in n.targets]==['cmd'])
        # Digest of the concrete original argv from published ef59e533, not a Python-version-specific AST rendering.
        # With fixed representative operands, every namespace, limit, mount and image byte must be identical.
        self.assertTrue(all(isinstance(n,(ast.Tuple,ast.Starred,ast.Name,ast.Constant,ast.Load,ast.BinOp,ast.Add,
                ast.Call,ast.Subscript)) for n in ast.walk(spec)))
        env={'__builtins__':{},'str':str,'DOCKER':trial.DOCKER,'clone':'clone','rid':'r','volume':'volume','efd':7,'observed':{'app_image':'fixture'}}
        argv=eval(compile(ast.Expression(spec),'<fixed-test-argv>','eval'),env)
        self.assertEqual(argv[-3:-1],('--log-opt','compress=false'))
        import hashlib,json
        previous=argv[:-3]+argv[-1:]
        self.assertEqual(hashlib.sha256(json.dumps(previous,separators=(',',':')).encode()).hexdigest(),'dec42910a2086a7f66ab1734495bdf3cf5ce74dd61240015fa67f4b60aa28fa5')

    def test_inspected_single_file_local_profile_never_accepts_default_compression_or_larger_retention(self):
        opts={'max-size':'2m','max-file':'1','compress':'false'}
        self.assertTrue(trial.bounded_local_log({'Type':'local','Config':opts}))
        for invalid in ({k:v for k,v in opts.items() if k!='compress'},{**opts,'compress':'true'},
                        {**opts,'compress':False},{**opts,'max-file':'2'},{**opts,'max-size':'20m'},{**opts,'tag':'external'}):
            self.assertFalse(trial.bounded_local_log({'Type':'local','Config':invalid}))
        self.assertFalse(trial.bounded_local_log({'Type':'json-file','Config':opts}))
        self.assertFalse(trial.bounded_local_log(None))

    def test_same_vm_demonstrated_defaults_require_private_tmp_and_no_added_capability_or_ports(self):
        opts={'CapAdd':None,'PublishAllPorts':False,'Tmpfs':{'/tmp':'rw,noexec,nosuid,nodev,size=64m'}}
        self.assertTrue(trial.extra_isolation(opts));self.assertTrue(trial.extra_isolation({**opts,'Tmpfs':{'/tmp':'nodev,nosuid,size=67108864,rw,noexec'}}))
        for bad in ({'CapAdd':['CHOWN']},{'PublishAllPorts':True},{'Tmpfs':{}},{'Tmpfs':{'/tmp':'rw,nosuid,nodev,size=64m'}},
                    {'Tmpfs':{'/tmp':'rw,noexec,nosuid,nodev,size=65m'}},{'Tmpfs':{**opts['Tmpfs'],'/run':'rw'}}):
            self.assertFalse(trial.extra_isolation({**opts,**bad}))

    def test_created_attestation_and_diagnostics_use_one_log_profile_with_no_stale_fallback(self):
        import ast
        tree=ast.parse((D/'hosted_managed_restore.py').read_bytes())
        expected={'serve':"hc.get('LogConfig')",'diagnose':"c['HostConfig'].get('LogConfig')"}
        for name,argument in expected.items():
            f=next(n for n in ast.walk(tree) if isinstance(n,ast.FunctionDef) and n.name==name)
            checks=[n for n in ast.walk(f) if isinstance(n,ast.Call) and isinstance(n.func,ast.Name)
                    and n.func.id=='bounded_local_log']
            self.assertEqual(len(checks),1);self.assertEqual(len(checks[0].args),1)
            self.assertEqual(ast.unparse(checks[0].args[0]),argument)
            self.assertFalse(any(isinstance(n,ast.Dict) and any(isinstance(k,ast.Constant) and k.value=='max-file'
                                 for k in n.keys) for n in ast.walk(f)))
            if name=='diagnose':
                logs=[n for n in ast.walk(f) if isinstance(n,ast.Call) and any(isinstance(a,ast.Constant) and
                      a.value=='logs' for arg in n.args for a in ast.walk(arg))]
                self.assertEqual(len(logs),1);self.assertLess(checks[0].lineno,logs[0].lineno)

    def test_actual_moby_29_single_file_refusal_is_distinguished_from_runc(self):
        # Inputs are the fixed official Moby constructor error; output contains finite, safe labels only.
        message=b'failed to create task for container: failed to initialize logging driver: compression cannot be enabled when max file count is 1'
        self.assertEqual(trial.classified(message),['log-driver-init','log-single-file-compression','task-create'])
        self.assertEqual(trial.classified(b'failed to create task: OCI runtime create failed: runc create failed'),['oci-create','task-create'])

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
