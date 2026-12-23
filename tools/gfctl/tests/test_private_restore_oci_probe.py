import ast,copy,hashlib,inspect,json,os,subprocess,sys,textwrap,unittest
from pathlib import Path
from unittest import mock
ROOT=Path(__file__).resolve().parents[3];D=ROOT/'tools/gfctl/lab/single_host';sys.path.insert(0,str(D))
import hosted_restore_oci_guest as g,hosted_restore_oci_probe as h,hosted_restore_oci_report as r,hosted_r3_inputs as inputs
class Probe(unittest.TestCase):
    def test_exact_frozen_create_expression_and_socket_once(self):
        raw=(D/'hosted_managed_restore.py').read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(),'9e861ecfe3ef83e06d9a7f786cdeee540ebcd89ac66a80d2a7a14f1a6b7ff56f')
        cmd=next(n.value for n in ast.walk(ast.parse(raw)) if isinstance(n,ast.Assign) and [getattr(z,'id',None) for z in n.targets]==['cmd'])
        param=ast.parse(textwrap.dedent(inspect.getsource(g.clone_command))).body[0].body[0].value
        self.assertEqual(ast.dump(cmd),ast.dump(param));self.assertEqual(g.DOCKER,('/usr/bin/docker','--host=unix:///run/docker.sock'))
        self.assertEqual(inspect.getsource(g.exercise).count("(*DOCKER,'start',cid)"),1)
        self.assertNotIn("'rm'",inspect.getsource(g.exercise));self.assertNotIn('--privileged',inspect.getsource(g.exercise))
    def test_kernel_equivalent_tmpfs_size_and_order_only_never_weaken(self):
        for size in ('64m','65536k','67108864'):
            self.assertTrue(g.tmp_profile({'/tmp':'nodev,nosuid,size='+size+',rw,noexec'}))
        for opts in ('rw,nosuid,nodev,size=64m','rw,noexec,nosuid,nodev,size=65m','rw,noexec,nosuid,nodev,size=64m,exec',
                     'noexec,noexec,nosuid,nodev,size=64m'):
            self.assertFalse(g.tmp_profile({'/tmp':opts}))
    def test_original_pinned_host_boot_and_artifact_plan_not_replaced(self):
        hist=ROOT/'exact-history' if (ROOT/'exact-history').is_dir() else ROOT
        raw=lambda path:h.read_blob(hist,h.h.LEGACY_NATIVE,h.h.PILOT+path,1<<20)
        a,b=h.h.boot_adapter(raw('controller.py'),Path('/unused'));self.assertEqual((a.__name__,b.__name__),('inputs','boot'))
        for name,sha in h.h.PINNED.items():self.assertEqual(h.q.sha(raw(name)),sha)
        src=h.read_blob(hist,inputs.ORIGIN,inputs.BASE+'prepare.py',65536);self.assertEqual(h.q.sha(src),inputs.SOURCE_SHA)
        inputs.projection(src)
    def test_refusal_proves_never_started_not_a_crashed_app(self):
        st=dict(status='created',running=False,pid_zero=True,started='0001-01-01T00:00:00Z',finished='0001-01-01T00:00:00Z')
        self.assertTrue(g.never_started(st))
        for k,v in [('status','exited'),('running',True),('pid_zero',False),('started','2026-12-23T00:00:00Z'),('finished',None)]:
            self.assertFalse(g.never_started({**st,k:v}))
    def test_docker_profile_preserves_all_caps_net_memory_tmpfs_and_env(self):
        v='gf3-v2-verify-'+'1'*32;c='9'*64;rid='1'*32;src=Path('/var/lib/docker/volumes')/v/'_data';cfg={'Env':['PATH=/usr/bin'],'Entrypoint':['dotnet','WebApi.dll'],'Cmd':None,'User':'app','WorkingDir':'/app'}
        act={**cfg,'Env':cfg['Env']+['X=Y'],'Labels':{'gfctl.test-only':'one-host-restore','gfctl.request':rid}}
        x={'Id':c,'Name':'/'+v,'Image':g.CONFIG,'Config':act,'HostConfig':{'NetworkMode':'none','RestartPolicy':{'Name':'no'},'ReadonlyRootfs':True,'Privileged':False,
        'CapDrop':['ALL'],'PidsLimit':192,'Memory':1<<30,'MemorySwap':1<<30,'SecurityOpt':['no-new-privileges:true'],'Tmpfs':{'/tmp':'rw,noexec,nosuid,nodev,size=64m'},
        'LogConfig':{'Type':'local','Config':{'max-size':'2m','max-file':'1'}}},'Mounts':[{'Type':'volume','Name':v,'Source':str(src),'Destination':'/data','RW':True}]}
        p=lambda:g.profile(x,c,v,v,rid,src,g.CONFIG,cfg,{'X':'Y'})
        self.assertTrue(all(p().values()))
        for k,bad in [('NetworkMode','bridge'),('Privileged',True),('CapDrop',[]),('ReadonlyRootfs',False),('Tmpfs',{'/tmp':'rw'}),('SecurityOpt',[]),('PidsLimit',-1),('MemorySwap',-1),('LogConfig',{})]:
            with mock.patch.dict(x['HostConfig'],{k:bad}):self.assertFalse(all(p().values()),k)
        x['Config']['Env'][-1]='X=changed';self.assertFalse(p()['env'])
    def test_fixed_labels_retain_terminal_errno_and_mount_stage_without_credentials(self):
        s=b'OCI runtime create failed: runc create failed: unable to start container process: error during container init: error mounting /private/project123 to /tmp: invalid argument (EINVAL): password=toptopsecret : permission denied'
        t=g.clean_trace(s,{'Jwt__SigningKey':'project123','GF3_ADMIN_DEVELOPER_PASSWORD':'toptopsecret'});self.assertEqual(r.validate_trace(t),t)
        self.assertTrue({'errno-einval','invalid-argument','mount-failure','tmp-path','container-init','runc-create'}<=set(t['classes']))
        for v in ['toptopsecret','project123','password','/private','permission']:self.assertNotIn(v,json.dumps(t))
        with self.assertRaises(ValueError):r.validate_trace({'tokens':['private-data'],'classes':[]})
        with self.assertRaises(ValueError):r.validate_trace({'classes':['/var/lib/foo'],'tokens':[]})
    def test_nominal_no_prod_origin_and_scope_has_no_old_harness_access(self):
        with mock.patch.dict(os.environ,{'GITHUB_REF':h.scope.OWNER_REF},clear=True),self.assertRaises(ValueError):h.guard()
        with mock.patch.dict(os.environ,{'GITHUB_REF':h.REF},clear=True),self.assertRaises(ValueError):h.scope.require_owner_hosted()
        s=(ROOT/'.github/workflows/r4-private-restore-oci-diagnostic.yml').read_text()
        self.assertEqual(s.count('actions: read'),1);self.assertEqual(s.count('contents: read'),1);self.assertNotIn('write',s.split('permissions:')[1].split('jobs:')[0])
        self.assertNotIn('production:',s);self.assertNotIn('workflow_dispatch',s);self.assertNotIn(h.scope.OWNER_REF,s)
        self.assertIn(h.REF,s);self.assertIn('ubuntu-26.04',s);self.assertNotIn('private.env',s);self.assertNotIn('logs/',s)
    def test_exact_trace_different_errno_are_not_equal_or_free_text(self):
        a=g.clean_trace(b'failed to create task: /sys/fs/cgroup/memory.swap.max: read-only file system (EROFS)',{})
        b=g.clean_trace(b'OCI runtime create failed: unable to start container process: exec: "dotnet": executable file not found in $PATH',{})
        self.assertIn('errno-erofs',a['classes']);self.assertIn('swap-max',a['classes']);self.assertIn('not-on-path',b['classes']);self.assertNotEqual(a,b)
        with self.assertRaises(ValueError):g.clean_trace(b'0'*131073,{})
    def test_explicit_qmp_role_reboot_and_no_legacy_owner_control(self):
        z=inspect.getsource(h.once)
        for word in ('attest_hypervisor','baseline-only.py setup','reboot.shift','hosted_restore_oci_guest.py','legacy','attest(proof'):
            if word!='legacy':self.assertIn(word,z)
        for word in ('hosted_owner_driver','issue(','arm-terminal','deploy','sudo ssh','wait-guard'):self.assertNotIn(word,z)
    def test_original_inner_failure_envelope_cannot_qualify_restore(self):
        a=r.classify(b'OCI runtime create failed:runc create failed: failed to create task: cannot allocate memory')
        st=g.template.safe_state({'Status':'created','Pid':0,'ExitCode':128,'Running':False,'OOMKilled':False,'Restarting':False,'Dead':False,'Paused':False,
         'StartedAt':'0001-01-01T00:00:00Z','FinishedAt':'0001-01-01T00:00:00Z','Error':'runc create failed'})
        d={'scope':g.SCOPE,'kind':'single-host-kvm-oci-probe/1','test_only':True,'production_authorized':False,'installation_or_restore_qualified':False,
         'snapshot':'stock-v1-synthetic-recovery-point','legacy_restore_proven':True,'ef_count':90,'fixture':g.R3,'product':g.q.SOURCE,'kernel':'7.0.0-48-generic',
         'packages':{'docker.io':'29.1.3-0ubuntu4.1','containerd':None,'runc':None},'profile':{k: True for k in 'exact_id no_network one_volume caps rootfs tmpfs restart memory pids local_logs nnp identity env'.split()},
         'cgroup_controllers':['pids','memory'],'swap_controller':False,'elapsed_start_ms':203,'start_status':1,'start':a,'state_error':a,'state':st,'journal':[a],
         'result':'refused-before-process-no-stop-issued','clean_exit':False}
        self.assertEqual(h.validate(d),d)
        for bad in [{'clean_exit':True},{'installation_or_restore_qualified':True},{'start_status':0},{'kernel':'a secret'},{'journal':[{'classes':['/unbounded'],'tokens':[]}]}]:
            with self.assertRaises(ValueError):h.validate({**d,**bad})
    def test_origin_fetch_projection_guard_is_retained_and_separate(self):
        self.assertIn('t=require_hosted(owner_inputs=True)',inspect.getsource(inputs.main));self.assertIn('guard()',inspect.getsource(h.main))
        self.assertIn('if sys.argv[1]',inspect.getsource(h.main));self.assertNotIn('os.environ[',inspect.getsource(h.main))
    def test_reject_raw_secret_assignment_even_if_permitted_word(self):
        t=g.clean_trace(b'runc create failed: password=seccomp mount read only /sys; do not emit',{})
        self.assertEqual(t['classes'],['runc-create']);self.assertNotIn('mount',t['tokens'])
if __name__=='__main__':unittest.main()
