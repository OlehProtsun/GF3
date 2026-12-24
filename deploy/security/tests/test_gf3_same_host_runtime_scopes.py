"""A positive accounting projection is not a GF3 writer grant. No fixture interacts with Docker on the host."""
from contextlib import ExitStack
import hashlib, json, os, shutil, stat, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
try:
    import test_gf3_same_host_control as prior
    c=prior.c
except (ImportError,AttributeError):c=None

@unittest.skipUnless(c is not None,'Linux stock scheduler only')
class RuntimeScopes(unittest.TestCase):
    def setUp(self):
        self.stack=ExitStack();self.addCleanup(self.stack.close)
        self.root=Path(self.stack.enter_context(tempfile.TemporaryDirectory(dir=("/run" if os.stat(tempfile.gettempdir()).st_mode&0o022 else tempfile.gettempdir()) if os.geteuid()==0 else Path.home())));self.tr=self.root/'units';self.slice=self.root/'kernel';self.at=self.root/'at';self.static=self.root/'static';self.sock=self.root/'docker.sock'
        for p in (self.tr,self.slice,self.at,self.static):p.mkdir(mode=0o755);p.chmod(0o755)
        self.stack.enter_context(patch.object(c,'TRANSIENT',self.tr));self.stack.enter_context(patch.object(c,'SYSTEM_SLICE',self.slice))
        if os.geteuid()!=0:
            # Exercise the actual custody checks on an independently owned private
            # test tree, never changing the fixed production root defaults.
            custody=c._transient_root_custody;kernel=c._empty_docker_kernel_scopes
            self.stack.enter_context(patch.object(c,'_transient_root_custody',lambda:custody(uid=os.geteuid(),gid=os.getegid())))
            self.stack.enter_context(patch.object(c,'_empty_docker_kernel_scopes',lambda:kernel(uid=os.geteuid())))
        # The private directory is not a real cgroup mount. Bind just the
        # exact mount witness for the filesystem unit tests; stock mount
        # validation itself is separately exercised by literal kernel rows.
        self.cgroup_guard=c._cgroup_mount_guard
        st,mid=c._runtime_dir_identity(self.slice.parent)
        self.cgroup_pin=(mid,(os.major(st.st_dev),os.minor(st.st_dev)))
        self.stack.enter_context(patch.object(c,'_cgroup_mount_guard',return_value=self.cgroup_pin))
        self.stack.enter_context(patch.object(c,'DOCKER_SOCKET',self.sock));os.mknod(self.sock,stat.S_IFSOCK|0o660);self.sock.chmod(0o660)
        self.apps={};self.managers={};self.pids={};self.calls=[];self.info=self.root/'daemon';self.gate=self.static/'gfctl-stock.timer';self.gate.write_text('[Timer]\nOnBootSec=5min\n')
        self.real_proc=c._scope_process;self.stack.enter_context(patch.object(c,'_scope_query',self.query));self.stack.enter_context(patch.object(c,'_scope_process',self.proc));self.token=b'0'*64
        templ=b'[Unit]\nDescription=libcontainer container '+self.token+b'\nDefaultDependencies=no\n[Scope]\nSlice=system.slice\nDelegate=yes\n'
        self.templ=templ;self.rfile=b'[Scope]\nTasksMax=192\n';self.sha=lambda b:hashlib.sha256(b).hexdigest();self.stack.enter_context(patch.object(c,'OCI_FRAGMENT_SHA256',self.sha(templ)))
        self.stack.enter_context(patch.object(c,'OCI_RESOURCE_FILES',{'stock':{},'bounded':{'50-TasksMax.conf':self.sha(self.rfile)}}));self.flags=dict(uid=os.geteuid(),roots=(self.static,self.tr),at_spools=(self.at,),jobs=('/usr/bin/true',))
    def proc(self,pid,name):
        self.assertIn(name,self.pids);return self.pids[name]
    def query(self,argv):
        self.calls.append(argv)
        if argv[0]=='/usr/bin/docker':
            self.assertEqual(argv[1],'--host=unix:///run/docker.sock');self.assertIn('inspect',argv);self.assertNotIn('.Config.Env',str(argv))
            return '\n'.join(json.dumps(self.apps[x]) for x in argv[argv.index('--')+1:])+'\n'
        self.assertEqual(argv[0],'/usr/bin/systemctl');return '\n\n'.join('\n'.join(k+'='+v for k,v in self.managers[x].items()) for x in argv[argv.index('--')+1:])+'\n'
    def add(self,service,char,limited=False):
        cid=char*64;n='docker-'+cid+'.scope';fp=self.tr/n;fp.write_bytes(self.templ.replace(self.token,cid.encode()));fp.chmod(0o644);(self.slice/n).mkdir()
        d=self.tr/(n+'.d');paths=[]
        if limited:
            d.mkdir(mode=0o755);p=d/'50-TasksMax.conf';p.write_bytes(self.rfile);p.chmod(0o644);paths=[str(p)]
        man={k:'' for k in c.OCI_EFFECTIVE};man.update(Id=n,Names=n,LoadState='loaded',ActiveState='active',SubState='running',Transient='yes',NeedDaemonReload='no',ControlGroup='/system.slice/'+n,Slice='system.slice',FragmentPath=str(fp),Requires='system.slice',After='system.slice',DropInPaths=' '.join(paths),FailureAction='none',SuccessAction='none',StartLimitAction='none',JobTimeoutAction='none',DefaultDependencies='no',Delegate='yes',IOAccounting='yes',MemoryAccounting='yes',TasksAccounting='yes',StopWhenUnneeded='no',RefuseManualStart='no',RefuseManualStop='no',OOMPolicy='continue',UnitFileState='transient')
        self.managers[n]=man;self.pids[n]='123456';self.apps[cid]=[cid,'/gf3-'+service+'-1','running',True,len(self.apps)+210,'gf3',service,(1<<30 if limited else 0),(1<<30 if limited else 0),192 if limited else None];return cid
    def drop(self,cid):
        n='docker-'+cid+'.scope';(self.tr/n).unlink();p=self.tr/(n+'.d')
        if p.exists():shutil.rmtree(p)
        (self.slice/n).rmdir();del self.apps[cid],self.managers[n],self.pids[n]
    def auth(self,**flags):return c.scheduler_inventory(**(self.flags|flags))
    def raw(self):return c.scheduler_raw_observation_rows(**self.flags)
    def test_domain_and_raw_separate_no_docker_in_rescue_and_all_foreign_jobs_denied(self):
        rows=self.raw();projected=[[str(self.tr),'transient-root-slot/1',0o755] if row[0]==str(self.tr) else row for row in rows]
        self.assertEqual(self.auth(rescue=True),c.scheduler_profile_digest(projected))
        self.assertNotEqual(c.digest(rows),self.auth());self.assertNotEqual(c.digest(['gf3-same-host-scheduler/2',projected]),self.auth());self.assertEqual(self.calls,[])
        for jobs in (('/usr/bin/printf','11 docker-x.scope start running\n'),('/usr/bin/printf','7 old-v1.service start waiting\n')):
            with self.assertRaisesRegex(c.Refused,'scheduler transaction'):self.auth(jobs=jobs)
        (self.at/'a100').write_text('never executed');self.assertRaisesRegex(c.Refused,'at/batch',self.auth);self.assertEqual(self.calls,[])
    def test_only_absent_closed_rescue_root_equals_exact_real_normal_slot(self):
        normal=self.auth();raw_normal=self.raw();self.tr.rmdir()
        self.assertIn([str(self.tr),'absent'],self.raw())
        self.assertIn([str(self.tr),'directory',0o755],raw_normal);self.assertNotEqual(self.raw(),raw_normal)
        self.assertEqual(self.auth(rescue=True),normal)
        self.assertRaisesRegex(c.Refused,'outside closed rescue',self.auth)
        # A seemingly absent tree cannot hide a live runtime group or a queued job.
        child=self.slice/('docker-'+'a'*64+'.scope');child.mkdir()
        self.assertRaisesRegex(c.Refused,'unpaired',self.auth,rescue=True);child.rmdir()
        with self.assertRaisesRegex(c.Refused,'scheduler transaction'):
            self.auth(rescue=True,jobs=('/usr/bin/printf','80 old.service start waiting\n'))
        self.slice.rmdir()
        with self.assertRaises((c.Refused,OSError)):self.auth(rescue=True)
        self.slice.mkdir();self.tr.mkdir(mode=0o755);self.tr.chmod(0o755)
        self.assertEqual(self.auth(rescue=True),normal)
        self.tr.rmdir()
        with patch.object(c,'_cgroup_mount_guard',return_value=(self.cgroup_pin[0]+1,self.cgroup_pin[1])):
            self.assertRaisesRegex(c.Refused,'unknown or live kernel groups',self.auth,rescue=True)
    def test_wrong_root_type_mode_or_owner_never_gets_the_slot(self):
        for mode in (0o700,0o775,0o1755,0o2755):
            self.tr.chmod(mode);self.assertRaises((c.Refused,OSError),self.auth,rescue=True)
        self.tr.chmod(0o755)
        if os.geteuid()==0:
            for uid,gid in ((0,1234),(1234,0)):
                try:os.chown(self.tr,uid,gid)
                except OSError:continue  # a one-ID user namespace cannot map foreign IDs
                try:self.assertRaises(c.Refused,self.auth,rescue=True)
                finally:os.chown(self.tr,0,0)
        self.tr.rmdir();self.tr.symlink_to(self.static,target_is_directory=True)
        self.assertRaises((c.Refused,OSError),self.auth,rescue=True)
        self.tr.unlink();self.tr.write_text('not a directory')
        self.assertRaises((c.Refused,OSError),self.auth,rescue=True)
        self.tr.unlink();self.tr.mkdir(mode=0o755)
    def test_absence_aba_parent_change_and_final_queue_refuse_without_replay(self):
        self.tr.rmdir();scan=c.scheduler_raw_observation_rows
        def aba(**kw):
            rows=scan(**kw);self.tr.mkdir();self.tr.rmdir();return rows
        with patch.object(c,'scheduler_raw_observation_rows',side_effect=aba):
            self.assertRaisesRegex(c.Refused,'directory changed during admission',self.auth,rescue=True)
        quiet=c._quiet_scheduler;hits=[]
        def changed(at,jobs,*,rescue):
            hits.append(1)
            if len(hits)==2:jobs=('/usr/bin/printf','80 old.service start waiting\n')
            return quiet(at,jobs,rescue=rescue)
        with patch.object(c,'_quiet_scheduler',side_effect=changed):
            self.assertRaisesRegex(c.Refused,'scheduler transaction',self.auth,rescue=True)
        self.assertEqual(len(hits),2)
    def test_same_filesystem_bind_mount_and_descendant_substitution_refused(self):
        def row(n,path):return (str(n)+' 1 0:42 / '+str(path)+' rw - tmpfs tmpfs rw\n').encode()
        valid=row(1,self.root.parent)+row(2,self.root.parent/'unrelated')
        c._transient_mount_guard(valid)
        for target in (self.tr,self.tr/'unexpected.service',self.tr/'unexpected.d'/'child',self.tr.parent):
            with self.assertRaisesRegex(c.Refused,'substituted transient runtime mount'):
                c._transient_mount_guard(valid+row(3,target))
        with self.assertRaises(c.Refused):c._transient_mount_guard(b'malformed\n')
    def test_cgroup_mount_requires_one_real_cgroup2_root_and_no_slice_bind(self):
        def row(n,root,path,typ):
            return (f"{n} 1 0:42 {root} {path} rw - {typ} {typ} rw\n").encode()
        parent=self.slice.parent
        valid=row(41,'/',parent,'cgroup2')
        self.assertEqual(self.cgroup_guard(valid),(41,(0,42)))
        for bad in (row(42,'/',parent,'tmpfs'),row(42,'/foreign',parent,'cgroup2'),
                    row(42,'/',parent.parent,'cgroup2'),valid+row(43,'/',parent,'cgroup2'),
                    valid+row(44,'/',self.slice,'cgroup2'),valid+row(44,'/',self.slice/'docker-a.scope','cgroup2')):
            with self.assertRaises(c.Refused):self.cgroup_guard(bad)
    def test_unknown_static_timer_or_policy_drifts_even_without_docker(self):
        a=self.auth();self.gate.write_text('[Timer]\nOnBootSec=2min\n');self.assertNotEqual(self.auth(),a)
        (self.tr/'unscheduled-unknown.service').write_text('[Unit]\n');self.assertNotEqual(self.auth(),a)
    def test_actual_scope_identities_cannot_exist_during_cold_or_outside_kernel_pair(self):
        cid=self.add('gf3-app','a');self.assertRaisesRegex(c.Refused,'commissioning',self.auth,rescue=True);self.assertEqual(self.calls,[])
        (self.slice/('docker-'+cid+'.scope')).rmdir();self.assertRaisesRegex(c.Refused,'unpaired',self.auth)
    @unittest.skipUnless(os.geteuid()==0,'run the stock positive filesystem tests inside a private root-mapped namespace')
    def test_active_stop_start_replacement_preserves_only_stable_evidence(self):
        base=self.auth();zero=c.digest(self.raw());a=self.add('gf3-app','a');n=self.add('nginx','b',True);self.assertEqual(base,self.auth());running=c.digest(self.raw());self.assertNotEqual(zero,running)
        self.drop(a);self.assertNotEqual(running,c.digest(self.raw()));self.assertEqual(base,self.auth());self.add('gf3-app','c');self.assertEqual(base,self.auth());self.assertNotEqual(running,c.digest(self.raw()));self.drop(n);self.assertEqual(base,self.auth())
    @unittest.skipUnless(os.geteuid()==0,'requires private root-mapped files')
    def test_real_files_are_never_filtered_if_substituted_writable_hardlinked_or_extra(self):
        cid=self.add('gf3-app','a',True);n='docker-'+cid+'.scope';f=self.tr/(n+'.d')/'50-TasksMax.conf';saved=f.read_bytes();self.auth()
        for change in (lambda:f.write_bytes(saved+b'\n'),lambda:f.chmod(0o666),lambda:os.link(f,self.root/'extra-link'),lambda:(f.parent/'99-unknown.conf').write_text('[Unit]\n'),lambda:(self.tr/n).write_bytes(self.templ.replace(self.token,cid.encode())+b'\n[Unit]\nWants=changed.service\n')):
            with self.subTest(change=change):
                change();self.assertRaises((c.Refused,OSError),self.auth);(self.root/'extra-link').unlink(missing_ok=True);(f.parent/'99-unknown.conf').unlink(missing_ok=True);f.write_bytes(saved);f.chmod(0o644);(self.tr/n).write_bytes(self.templ.replace(self.token,cid.encode()));self.auth()
        f.unlink();f.symlink_to(self.gate);self.assertRaises((c.Refused,OSError),self.auth)
    @unittest.skipUnless(os.geteuid()==0,'requires private root-mapped files')
    def test_owner_identity_control_group_manager_actions_and_resources_are_not_guessed(self):
        cid=self.add('gf3-app','a');n='docker-'+cid+'.scope';self.auth()
        for k,v in {'Transient':'no','Id':'not-the-unit.scope','Names':n+' alternate.scope','ControlGroup':'/user.slice/'+n,'After':'system.slice old-v1.service','OnSuccess':'old-v1.service','OnFailure':'old-v1.service','Wants':'old-v1.service','TriggeredBy':'old-v1.timer','Upholds':'other.service','DropInPaths':'/run/other','NeedDaemonReload':'yes','FailureAction':'reboot'}.items():
            with patch.dict(self.managers[n],{k:v}),self.assertRaises(c.Refused):self.auth()
        row=self.apps[cid]
        for index,val in ((0,'f'*64),(1,'/other'),(2,'created'),(3,False),(4,0),(5,'other'),(6,'unknown'),(7,1024),(9,192)):
            with patch.dict(self.apps,{cid:row[:index]+[val]+row[index+1:]}),self.assertRaises(c.Refused):self.auth()
        with patch.object(c,'_scope_process',side_effect=['1','2']),self.assertRaisesRegex(c.Refused,'identities changed'):self.auth()
        with patch.object(c,'_scope_process',side_effect=c.Refused('kernel group differs')),self.assertRaisesRegex(c.Refused,'kernel group'):self.auth()
        self.add('nginx','b');self.add('nginx','d');self.assertRaisesRegex(c.Refused,'extra process',self.auth)
    @unittest.skipUnless(os.geteuid()==0,'requires private root-mapped files')
    def test_new_jobs_arriving_during_the_local_identity_checks_still_block(self):
        self.add('gf3-app','a');self.auth();base=c._quiet_scheduler;hits=[]
        def changed(at,jobs,*,rescue):
            hits.append(1)
            if len(hits)==2:jobs=('/usr/bin/printf','80 old.service start waiting\n')
            return base(at,jobs,rescue=rescue)
        with patch.object(c,'_quiet_scheduler',changed),self.assertRaisesRegex(c.Refused,'scheduler transaction'):self.auth()
        self.assertEqual(len(hits),2)
    def test_native_accessor_uses_exact_kernel_pid_not_docker_labels(self):
        data={'stat':b'124 (test name) S '+b'0 '*18+b'909 0\n','cgroup':b'0::/system.slice/docker-active.scope\n'}
        with patch.object(c.Path,'read_bytes',lambda p:data[p.name]):
            self.assertEqual(self.real_proc(124,'docker-active.scope'),b'909');data['cgroup']=b'0::/system.slice/another.scope\n';self.assertRaises(c.Refused,self.real_proc,124,'docker-active.scope')
        # The hosted KVM is a separate qualification; this unit test does not claim a running container.
