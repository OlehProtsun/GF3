"""No diagnostic observation can grant admission or publish command/file contents."""
import ast,copy,hashlib,json,sys,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[3];D=ROOT/'tools/gfctl/lab/single_host';sys.path.insert(0,str(D))
import qualification as q,hosted_managed_ingress_trace as tr,hosted_owner_guest as owner
from gfctl.core import backup_fs as fs

class Trace(unittest.TestCase):
    def test_canary_stages_a_normalized_two_frame_upload_and_cleans_only_its_temp_file(self):
        import hosted_managed_canary as canary
        container='c'*64
        path='/tmp/gfctl-canary.Ab123456'
        frame=bytes.fromhex('2c0000000001000100000202440100')
        self.assertTrue(canary.GIF.endswith(frame*2+b'\x3b'))
        self.assertEqual(canary.GIF.count(b'NETSCAPE2.0'),1)
        with patch.object(canary,'docker',side_effect=[(path+'\n').encode(),canary.GIF,b'']) as docker:
            with self.assertRaisesRegex(ValueError,'api refused'):
                with canary.temporary_gif(container) as fixture:
                    self.assertEqual(fixture,path)
                    raise ValueError('api refused')
            self.assertEqual(docker.call_args_list[1].kwargs['stdin'],canary.GIF)
            self.assertEqual(docker.call_args.args,('exec',container,'/usr/bin/rm','--',path))

    def test_terminal_preserves_canary_http_refusal_in_non_textual_guest_json(self):
        from hosted_owner_driver import Pty
        for tag in ('canary-upload-22-http-400','sc-q-i-1-0-0-0-0','sc-q-h-failed','sc-dir-stamp'):
            for wire in ('{"effect_site":"'+tag+'","kind":"LAB_OWNER_REFUSED"}\n','LAB_NATIVE_REFUSED '+tag+' END\r\n'):
                terminal=SimpleNamespace(screen=SimpleNamespace(display=[]),raw=wire.encode())
                with self.subTest(tag=tag),self.assertRaisesRegex(ValueError,'^lab-owner-terminal-'+tag+'$'):
                    Pty.wait(terminal,'LAB_MESSAGE_READ_BACK')
        marker=b'LAB_PTY_BOUNDARY_READY_2_1_END\r\n'
        self.assertEqual(Pty.boundary_counts(SimpleNamespace(raw=marker)),{'observed_sessions':2,'observed_closing_then_absent':1})
        for raw in (b'',marker+marker,marker.replace(b'2_1',b'1_2')):
            with self.assertRaisesRegex(ValueError,'unverified-pty-precheck-receipt'):Pty.boundary_counts(SimpleNamespace(raw=raw))

    def test_canary_http_refusal_uses_attested_container_and_exports_only_status(self):
        import hosted_managed_canary as canary
        container='c'*64
        reply=SimpleNamespace(returncode=22,stdout=b'private response\nLAB_HTTP_CODE:403')
        with patch.object(canary.subprocess,'run',return_value=reply) as docker:
            with self.assertRaisesRegex(ValueError,'^canary-upload-22-http-403$') as refused:
                canary.wire(container,'upload','POST','/api/communications/with-gif',token='fixture-token')
            self.assertEqual(owner.fault_site(refused.exception),'canary-upload-22-http-403')
            args=docker.call_args.args[0]
            self.assertIn(container,args)
            self.assertNotIn('fixture-token',str(args))
            self.assertIn(b'fixture-token',docker.call_args.kwargs['input'])

    def test_existing_volume_mount_preserves_readonly_when_requested_and_never_copies_files(self):
        from hosted_managed_release import offline_mounts
        vol='gf3-analogue-01234567'
        root=owner.VOL/vol/'_data'
        marker=Path('/fixed/enrolled-volume')
        bind=offline_mounts(root,marker,True)
        read=offline_mounts(root,marker,True,vol)
        write=offline_mounts(root,marker,False,vol)
        self.assertIn('type=bind,',bind[1])
        self.assertEqual(read[1],f'type=volume,source={vol},target=/data,volume-nocopy,readonly')
        self.assertEqual(write[1],read[1].removesuffix(',readonly'))
        self.assertEqual(read[2:],bind[2:])
        self.assertEqual(write[2:],bind[2:])
        with self.assertRaises(ValueError):
            offline_mounts(root.parent,marker,False,vol)

    def test_runner_separates_process_failure_and_invalid_results_without_raw_output(self):
        from hosted_managed_release import runner_failure
        receipt=b'{"gfctl":"v2","mode":"migrate","schemaVerified":true,"workersStarted":false}'
        def result(status,stdout):
            return SimpleNamespace(returncode=status,stdout=stdout,stderr=b'permission denied: private value')
        self.assertIsNone(runner_failure(result(0,receipt),'migrate'))
        for status,stdout,reason in (
            (125,b'','docker-run-reserved-exit'),(78,b'','gf3-refused'),(134,receipt,'process-failed'),
            (0,b'','stdout-empty'),(0,b'x'*(1<<20),'stdout-too-large'),
            (0,receipt+b'\n'+receipt,'invalid-receipt'),(0,b'private value','invalid-receipt'),
        ):
            with self.subTest(reason=reason):
                self.assertEqual(runner_failure(result(status,stdout),'migrate'),
                                 (reason,status,len(stdout),['filesystem-permission']))

    def setUp(self):
        self.src='e'*64;self.rid='a'*32;self.raw=[['/etc/cron.d/secret-project-name','file',420,'8'*64],
            ['/run/systemd/transient/docker-'+self.src+'.scope','file',420,'9'*64]]
        self.structural=[['/etc/cron.d/secret-project-name','file',420,'8'*64]]
        hd=lambda x:hashlib.sha256(json.dumps(x).encode()).hexdigest()
        self.stock=SimpleNamespace(COLD_KIND=tr.COLD,SCHEDULER_PROFILE=tr.DOMAIN,scheduler_raw_observation_rows=lambda:self.raw,
            _scheduler_inventory_rows=lambda:self.structural,digest=hd,scheduler_profile_digest=lambda x:hd([tr.DOMAIN,x]),EMPTY_JOBS=['/usr/bin/systemctl'])
        self.stock.scheduler_inventory=lambda:self.stock.scheduler_profile_digest(self.stock._scheduler_inventory_rows())
    def test_read_only_result_passes_the_real_host_protocol_and_rejects_a_missing_or_granted_boundary(self):
        import hosted_owner_driver as driver,hosted_owner_contract as perm
        d={'kind':'LAB_OBSERVATION_WITHOUT_TRUSTED_PUBLICATION/1','request':'0'*32,'admission_authorized':False,'deployed':False}
        final=tr.result_wire(d)
        self.assertEqual(driver.bounded_guest_doc('release-diagnostic',q.canon(final)),{**d,**perm.DENIAL})
        for name,val in perm.DENIAL.items():
            with self.assertRaises(ValueError):driver.bounded_guest_doc('release-diagnostic',q.canon({k:v for k,v in final.items() if k!=name}))
            with self.assertRaises(ValueError):tr.result_wire({**d,name:not val})
        bigger=q.canon({**final,'test_only':'a'*35000})
        self.assertEqual(driver.bounded_guest_doc('release-diagnostic',bigger)['kind'],d['kind'])
        with self.assertRaises(ValueError):driver.bounded_guest_doc('operation',bigger)
        with self.assertRaises(ValueError):driver.bounded_guest_doc('release-diagnostic',b'x'*196608)
    def test_hash_of_all_rows_and_per_category_correlates_only_allowed_runtime_evidence(self):
        before=tr.rows(self.stock,self.src);self.assertEqual(self.stock.digest(self.raw),before['raw_sha256'])
        self.assertTrue(before['source_writer_scope'])
        self.raw.pop();self.raw.append(['/run/systemd/transient/docker-'+'f'*64+'.scope','file',420,'9'*64])
        now=tr.rows(self.stock,self.src);self.assertFalse(now['source_writer_scope'])
        self.assertEqual([k for k in tr.GROUPS if now['groups'][k]!=before['groups'][k]],['docker-scope'])
        for value in (self.src,'secret-project-name','/run','/etc','9'*64):
            self.assertNotIn(value,q.canon(now).decode())
    def test_real_queue_is_observed_separately_and_never_used_as_an_inventory_override(self):
        secret='user-secrets-nightly-do-not-export.service'
        jobs=b'11 '+secret.encode()+b' start waiting\n12 gf3-guard.service start running\n'
        problem=ValueError('system scheduler transaction active or unknown; no ownership change')
        self.stock.scheduler_raw_observation_rows=self.stock._scheduler_inventory_rows=lambda:(_ for _ in ()).throw(problem)
        with patch.object(tr.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout=jobs)) as real:
            s=tr.exact_snapshot(tr.snapshot(self.stock,self.src));self.assertEqual(s['inventory'],{'state':'scheduler-queue-not-provably-empty'})
            self.assertEqual((s['observed_job_classes']['other'],s['observed_job_classes']['guard']),(1,1))
            self.assertNotIn(secret,str(s));self.assertEqual(real.call_args.args[0],self.stock.EMPTY_JOBS)
        self.assertEqual(tr.code(ValueError('do-not-export argv and sensitive state')),'other-refusal')
    def test_publication_bound_baseline_and_stock_format_survive_real_file_roundtrip(self):
        with tempfile.TemporaryDirectory() as td,patch.object(tr,'queue',return_value=None),patch.object(tr,'engine_profile',return_value='systemd|2'):
            root=Path(td)
            def write(path,data):
                with path.open('xb') as f:f.write(data)
            expected=tr.authority(self.stock);pub={'scheduler_domain':tr.DOMAIN,'scheduler_sha256':expected}
            review={'effect':'deploy','request':self.rid,'source_container':self.src,'ingress':q.sha(q.canon(pub)),'production_authorized':False}
            fs.write_json(root/'review.json',review)
            write(root/'observer-baseline-binding.json',q.canon({'request':self.rid,'ingress':review['ingress'],'scheduler_sha256':expected,'scheduler_domain':tr.DOMAIN}))
            tr.mark(root,'accepted',self.stock,self.src,write,expected=expected)
            tr.mark(root,'before-original-catalog',self.stock,self.src,write)
            self.raw.append(['/etc/cron.d/not-for-display','file',420,'f'*64])
            tr.fail(root,'before-original-catalog',ValueError('queued-or-changed-LAB-scheduler'),self.stock,self.src,write)
            runner={'phase':'before-live-migrate','reason':'gf3-refused','exit':78,'stdout_bytes':0,
                    'classes':['native-volume-enrollment'],'database':'before'}
            write(tr.phase_path(root,'runner-failure'),q.canon(runner))
            mounts={'bind':{'exit':125,'classes':['mount-config-invalid']},'volume':{'exit':0,'classes':[]}}
            write(tr.phase_path(root,'mount-probes'),q.canon(mounts))
            with patch.object(q,'read',side_effect=lambda p,_:p.read_bytes()):
                r=tr.readback(root,self.rid,self.stock,pub)
                self.assertEqual(r['runner_failure'],runner)
                self.assertEqual(r['mount_probes'],mounts)
                with self.assertRaises(ValueError):tr.exact_runner_failure({**runner,'classes':['private value']})
                self.assertEqual(r['refusal']['reason'],'stable-scheduler-hash-differs')
                self.assertEqual(r['signed_scheduler_sha256'],expected);self.assertFalse(r['deployed']);self.assertFalse(r['admission_authorized'])
                self.assertNotIn('not-for-display',str(r))
                with self.assertRaises(ValueError):tr.readback(root,self.rid,self.stock,{'scheduler_domain':tr.DOMAIN,'scheduler_sha256':'5'*64})
                with self.assertRaises(ValueError):tr.readback(root,'b'*32,self.stock,pub)
                for bad in (b'\n',b'\n\n'):
                    b=(root/'review.json').read_bytes();(root/'review.json').write_bytes(b+bad)
                    with self.assertRaises(ValueError):tr.readback(root,self.rid,self.stock,pub)
                    (root/'review.json').write_bytes(b)
    def test_unrelated_signed_baseline_refused_and_unknown_shapes_cannot_leak_into_diagnostic(self):
        with tempfile.TemporaryDirectory() as td,patch.object(tr,'queue',return_value=None):
            p=Path(td);write=lambda path,raw:path.write_bytes(raw)
            with self.assertRaisesRegex(ValueError,'not-the-signed-scheduler'):tr.mark(p,'accepted',self.stock,self.src,write,expected='0'*64)
            with self.assertRaisesRegex(ValueError,'unknown-fixed-phase'):tr.mark(p,'sensitive-args',self.stock,self.src,write)
            raw=tr.snapshot(self.stock,self.src)
            for key in ('inventory','authority','observed_job_classes'):
                val=copy.deepcopy(raw);val[key]={'unknown':'do not send'}
                with self.assertRaises(ValueError):tr.exact_snapshot(val)
    def test_raw_scope_and_sidecars_remain_observable_but_are_never_an_authority_fallback(self):
        with tempfile.TemporaryDirectory() as td,patch.object(tr,'queue',return_value=None):
            p=Path(td);write=lambda path,raw:path.write_bytes(raw)
            original=tr.snapshot(self.stock,self.src);auth=original['authority']['sha256']
            self.raw.append(['/run/systemd/transient/docker-'+self.src+'.scope.d/50-probe.conf','file',420,'0'*64])
            changed=tr.snapshot(self.stock,self.src)
            self.assertEqual(changed['authority'],original['authority'])
            self.assertNotEqual(changed['inventory']['raw_sha256'],original['inventory']['raw_sha256'])
            self.assertEqual(changed['inventory']['groups']['docker-scope-sidecar'][0],1)
            raw=changed['inventory']['raw_sha256']
            with self.assertRaisesRegex(ValueError,'not-the-signed-scheduler'):tr.mark(p,'accepted',self.stock,self.src,write,expected=raw)
            self.stock.scheduler_inventory=lambda:(_ for _ in ()).throw(ValueError('unknown Docker descriptor'))
            denied=tr.snapshot(self.stock,self.src)
            self.assertEqual(denied['inventory']['state'],'ok');self.assertNotEqual(denied['authority']['state'],'ok')
            with self.assertRaisesRegex(ValueError,'not-the-signed-scheduler'):tr.mark(p,'accepted',self.stock,self.src,write,expected=auth)
            self.stock.COLD_KIND='gf3-same-host-cold-commission/2'
            with self.assertRaisesRegex(ValueError,'domain-three'):tr.authority(self.stock)
            self.stock.COLD_KIND=tr.COLD;self.stock.SCHEDULER_PROFILE='gf3-same-host-scheduler/2'
            with self.assertRaisesRegex(ValueError,'domain-three'):tr.authority(self.stock)
    def test_nested_cause_keeps_only_literal_fixed_site_and_never_values(self):
        for fn,scope,desired in (('control.py','_scheduler_inventory_rows','stock-scheduler-2'),('hosted_owner_guest.py','verified_ingress','owner-ingress-2')):
            try:exec(compile("def "+scope+"():\n raise ValueError('sensitive input will never be logged')\n"+scope+"()",fn,'exec'),{})
            except ValueError as fault:self.assertEqual(owner.fault_site(fault),desired)
        modes=ast.parse((D/'hosted_managed_release.py').read_text())
        effect=next(n for n in modes.body if isinstance(n,ast.FunctionDef) and n.name=='deploy')
        self.assertEqual(set(tr.PHASES),{n.args[0].value for n in ast.walk(effect) if isinstance(n,ast.Call) and
             isinstance(n.func,ast.Name) and n.func.id=='mark' and isinstance(n.args[0],ast.Constant)})
        self.assertIn('hosted_managed_ingress_trace.py',owner.MODULES)
