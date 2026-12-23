import ast,copy,hashlib,inspect,os,subprocess,sys,tempfile,unittest
from pathlib import Path
from unittest import mock
ROOT=Path(__file__).resolve().parents[3];D=ROOT/'tools/gfctl/lab/single_host';sys.path.insert(0,str(D))
import hosted_scheduler_probe_guest as g,hosted_scheduler_probe as h

def raw(path):
    get=lambda *a:subprocess.check_output(('/usr/bin/git','-C',str(ROOT/'product'),*a))
    assert get('rev-parse','HEAD').decode().strip()==g.SUBJECT
    return get('show',g.SUBJECT+':'+path)
STOCK=raw('deploy/security/gf3_same_host_control.py');RT=raw('tools/gfctl/gfctl/adapters/release_runtime.py')
class Probe(unittest.TestCase):
    def test_exact_unmodified_control_digest_and_reviewed_docker_arguments(self):
        self.assertEqual(hashlib.sha256(STOCK).hexdigest(),g.CTRL)
        with self.assertRaises(ValueError):g.load_stock(STOCK+b' ')
        with self.assertRaises(ValueError):g.options(RT+b' ')
        expected=['--pull','never','--network','none','--read-only','--cap-drop','ALL','--security-opt','no-new-privileges:true','--user','1654:1654','--pids-limit','192','--memory','1g','--memory-swap','1g','--tmpfs','/tmp:rw,noexec,nosuid,nodev,size=48m','--workdir','/app','--log-driver','local','--log-opt','max-size=2m','--log-opt','max-file=1','--log-opt','compress=false']
        self.assertEqual(g.options(RT),expected)
    def test_real_stock_scanner_separates_scope_churn_from_all_queue_and_at_checks(self):
        s=g.load_stock(STOCK);self.assertIn(g.TR,s.SCHED_DIRS)
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);at=root/'at';units=root/'transient';at.mkdir();units.mkdir()
            opts=dict(uid=os.getuid(),roots=(units,),at_spools=(at,),jobs=('/usr/bin/true',))
            a=s.scheduler_inventory(**opts);p=units/('docker-'+'3'*64+'.scope');p.write_text('[Scope]\n');b=s.scheduler_inventory(**opts)
            self.assertNotEqual(a,b);p.unlink();self.assertEqual(a,s.scheduler_inventory(**opts))
            with self.assertRaisesRegex(s.Refused,'system scheduler transaction active'):
                s.scheduler_inventory(**{**opts,'jobs':('/usr/bin/printf','100 delayed.service start waiting\n')})
            (at/'never-execute').touch()
            with self.assertRaisesRegex(s.Refused,'unknown at/batch job'):s.scheduler_inventory(**opts)
    def test_categorisation_retains_full_raw_stock_delta_and_opaque_files_as_other(self):
        rng='d'*64
        p=str(g.TR/f'docker-{rng}.scope')
        self.assertEqual(g.scope_class(p),'docker_scope');self.assertEqual(g.scope_class(p+'.d/50-X.conf'),'docker_scope_dropin')
        self.assertEqual(g.scope_class(p+'.service'),'other_transient');self.assertEqual(g.scope_class('/elsewhere/'+Path(p).name),'other_scheduler')
        f=['/etc/systemd/system/x.timer','file',420,'0'*64];a=[f];b=[[*f[:-1],'9'*64],[p,'file',420,'0'*64]]
        self.assertEqual(g.delta(a,b),{'docker_scope':[1,0,0],'docker_scope_dropin':[0,0,0],'other_scheduler':[0,0,1],'other_transient':[0,0,0]})
    def test_positive_always_calls_real_stock_with_all_defaults_and_never_uses_negative_rows(self):
        s=g.load_stock(STOCK)
        with mock.patch.object(s,'_scheduler_inventory_rows',return_value=[['x','absent']]) as run:
            self.assertEqual(g.scan(s),([['x','absent']],None));run.assert_called_once_with()
        with mock.patch.object(s,'_scheduler_inventory_rows',side_effect=s.Refused('system scheduler transaction active or unknown; no ownership change')):
            self.assertEqual(g.scan(s),(None,'jobs'))
        self.assertNotIn('systemd-run',inspect.getsource(g.exercise));self.assertNotIn("'/usr/bin/true'",inspect.getsource(g.exercise))
    def test_no_production_controller_and_branch_only(self):
        with mock.patch.dict(os.environ,{},clear=True),self.assertRaises(ValueError):h.guard()
        wf=(ROOT/'.github/workflows/r4-ubuntu-scheduler-probe.yml').read_text()
        self.assertIn(h.REF,wf);self.assertIn(h.BASE_COMMIT,wf);self.assertIn(g.SUBJECT,wf);self.assertIn('ubuntu-26.04',wf)
        self.assertNotIn('workflow_dispatch',wf);self.assertNotIn('write',wf.split('permissions:')[1].split('jobs:')[0]);self.assertEqual(wf.count('persist-credentials: false'),3)
        for word in ('LATCH','app_locks','/usr/bin/systemd-run','--device','--mount','--volume','gf3-prod-01','prune'):self.assertNotIn(word,inspect.getsource(g.exercise))
    def test_positive_report_never_demands_cold_hash_success_or_hides_fake_queues(self):
        st=g.load_stock(STOCK);sha='f'*64;rows=[['/etc/t','file',420,sha]]
        e={'scope':g.SCOPE,'subject':g.SUBJECT,'stock_sha':g.CTRL,'kernel':'7.0.0-48-generic','cgroup_driver_version':'systemd/2','native_packages':{'docker.io':'29.1.3-0ubuntu4.1','containerd':'2.2.2-0ubuntu1.2','runc':'1.4.0-0ubuntu1','systemd':'259.1-1'},
          'catalogs':[{'count':k[5],'canonical':k[4],'new_named_scope_count_observed':1} for k in g.SLOTS],
          'two_distinct_containers':True,'job_negative_is_simulated':True,'simulated_foreign_job_refused':True,'production_authorized':False,'deployment_or_handoff_qualified':False,
          'states':{},'kernel_scope_witness':{}}
        new=rows+[[str(g.TR/('docker-'+'b'*64+'.scope')),'file',420,sha]]
        for k in g.PHASES:
            cur=new if k in ('started','replacement_started','same_id_started') else rows
            e['states'][k]={'wait_ms':100,'unavailable':[],'adjacent_jobs_before':g.job_classes(b''),'adjacent_jobs_after':g.job_classes(b'No jobs running.'),'actual':g.statrow(st,cur),'groups':g.groups(st,cur),'delta':g.delta(rows,cur)}
        for k in ('started','replacement_started','same_id_started'):
            e['kernel_scope_witness'][k]=dict(kernel_scope=True,fragment_owned=True,manager_fragment=True,transient=True,keys=['Slice'],sections=['[Scope]'],typed_values={'Slice':['system.slice']},dependencies={k:g.dep_shape('') for k in g.DEPS},unknown_keys=0,dropin_count=0,outside_dropin_count=0)
        self.assertEqual(h.complete(e),e)
        for edit in (lambda d:d.update(production_authorized=True),lambda d:d.update(cgroup_driver_version='/private'),lambda d:d['kernel_scope_witness']['started'].update(keys=['SecretPath']),lambda d:d['states']['started'].update(unavailable=['private text']),lambda d:d['states']['created'].update(extra=True),lambda d:d['native_packages'].update({'docker.io':'0.0'}),lambda d:d['catalogs'][0].update(canonical='1'*64)):
            b=copy.deepcopy(e);edit(b)
            with self.assertRaises(ValueError):h.complete(b)
    def test_actual_adjacent_job_summary_never_passes_arbitrary_names_or_text(self):
        cid='1'*64;v=g.job_classes(f'10 gf3-guard.service start running\n11 docker-{cid}.scope stop waiting\n12 private.service start waiting\ngarbage secret field'.encode())
        self.assertEqual((v['guard'],v['docker_scope'],v['another_service'],v['other']),(1,1,1,1))
        self.assertNotIn('private',str(v));self.assertNotIn('secret',str(v));self.assertEqual(sum(g.job_classes(b'No jobs running.').values()),0)
    def test_fixed_term_contract_and_manager_graph_without_dynamic_unit_names(self):
        self.assertIn("trap 'exit 0' TERM",g.IDLE_SCRIPT);self.assertIn('/bin/sleep 0.25',g.IDLE_SCRIPT);self.assertNotIn('kill',g.IDLE_SCRIPT)
        self.assertIn("st['SigCgt']",inspect.getsource(g.verify_instance));self.assertIn("s['ExitCode']==0",inspect.getsource(g.verify_instance))
        self.assertEqual(g.dep_shape('private.service system.slice'),{'reported':True,'known':['system.slice'],'unknown':1})
        self.assertFalse(g.dep_shape(None)['reported']);self.assertEqual(g.classify_value('Description','libcontainer container '+'a'*64,'a'*64,2),'self-description')
        self.assertEqual(g.classify_value('PIDs','241','a'*64,241),'self-pid');self.assertEqual(g.classify_value('Description','server-secret','a'*64,8),'unclassified')
    def test_partial_evidence_fixed_value_sets_no_error_payloads(self):
        doc={'probe_stage':'inventory','progress':{'phase':'inventory','driver':'systemd/2','first_running':None,'successful_stock_digests':{'before':'b'*64},'last_stock_refusals':['jobs','race']},'production_authorized':False}
        self.assertEqual(h.partial(doc),doc)
        for bad in ({'probe_stage':'/etc/private'},{'production_authorized':True},{'progress':dict(doc['progress'],raw='/private')},{'progress':dict(doc['progress'],phase='sudo bad')}):
            with self.assertRaises(ValueError):h.partial({**doc,**bad})
    def test_no_unclean_stop_or_authority_fallback(self):
        t=inspect.getsource(g.exercise);self.assertIn("'--signal=SIGTERM','--timeout=-1'",t)
        self.assertIn("not docker('volume','ls','--quiet').strip()",t);self.assertNotIn("docker('system'",t);self.assertNotIn("stock.Control(",t)
        b=inspect.getsource(h.once);self.assertIn('reboot.shift',b);self.assertIn('attest_hypervisor',b);self.assertNotIn('baseline-only.py',b)
class Material(unittest.TestCase):
    def test_only_exact_id_is_normalized_and_opaque_values_are_redacted(self):
        import hosted_scheduler_scope_material as m
        cid='1'*64;body=('[Unit]\nDescription=libcontainer container '+cid+'\n[Scope]\nMemoryMax=1073741824\nDeviceAllow=/dev/char/1:3 rwm\nXYZ=not-for-export\n').encode();x=m.material(body,cid)
        self.assertEqual(x['normalized_sha256'],g.q.sha(body.replace(cid.encode(),b'0'*64)));self.assertNotIn('not-for-export',str(x));self.assertIn(['[Scope]','DeviceAllow','/dev/char/1:3 rwm'],x['typed_directives']);self.assertIn(['[Unit]','Description','libcontainer container <ID>'],x['typed_directives'])
        self.assertIsNone(m.material(body+b'# '+cid.encode(),cid)['normalized_sha256']);self.assertEqual(m.safe_value('DeviceAllow','/some/private/path rw',cid),'unclassified')
    def test_host_fixed_schema_allows_generated_material_but_not_raw_commands(self):
        import hosted_scheduler_scope_material as m
        cid='1'*64;f={'mode':0o644,**m.material(('[Unit]\nDescription=libcontainer container '+cid+'\n[Scope]\nSlice=system.slice\n').encode(),cid)}
        s=dict(kernel_scope=True,fragment_owned=True,manager_fragment=True,transient=True,keys=[],sections=[],unknown_keys=0,typed_values={},dependencies={k:g.dep_shape('') for k in g.DEPS},dropin_count=0,outside_dropin_count=0)
        z=dict(actual_scope=s,fixed_manager_identity={k:True for k in 'Id Names ControlGroup FragmentPath Slice kernel_exact'.split()},effective_defaults={k:'no' for k in 'LoadState ActiveState SubState NeedDaemonReload Transient FailureAction SuccessAction StartLimitAction JobTimeoutAction StopWhenUnneeded RefuseManualStop RefuseManualStart Delegate IOAccounting MemoryAccounting TasksAccounting DefaultDependencies OOMPolicy UnitFileState'.split()},fragment=f,dropin_dir_mode=0o755,own_dropins=[{'file':'50-TasksMax.conf','mode':0o644,**m.material(b'[Scope]\nTasksMax=192\n',cid)}]);d=dict(kind='isolated-runtime-resource-files/1',subject=g.SUBJECT,driver='systemd/2',packages={'docker.io':'29.1.3-0ubuntu4.1','containerd':'2.2.2-0ubuntu1.2','runc':'1.4.0-0ubuntu1','systemd':'259.9-0ubuntu0.1'},real_GF3_server=False,production_authorized=False,profiles={'test_1GiB_192pids':z,'stock_zero_unspecified_pids':z});self.assertIs(h.resource_report(d),d)
        f['typed_directives'].append(['[Scope]','ExecStart','/some/private/path']);self.assertRaises(ValueError,h.resource_report,d)
    def test_only_dedicated_no_data_two_profile_path_runs_on_hosted_shape_branch(self):
        import hosted_scheduler_scope_material as m
        self.assertIn('scope_material=True',(D/'hosted_scheduler_probe_guest.py').read_text());self.assertNotIn('catalog(',inspect.getsource(m.run));self.assertNotIn('--volume',inspect.getsource(m.run));self.assertNotIn('--mount',inspect.getsource(m.run));self.assertNotIn('kill',inspect.getsource(m.run));self.assertIn('hosted_scheduler_scope_material.py',inspect.getsource(h.media));self.assertIn('resource_report(',inspect.getsource(h.once))
if __name__=='__main__':unittest.main()
