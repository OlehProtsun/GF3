"""Offline native owner transport contracts. No SSH, systemd, VM or product writes."""
import ast
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

D=pathlib.Path(__file__).resolve().parents[1]/'lab/single_host'
sys.path.insert(0,str(D))
import hosted_owner_transport as owner
import hosted_ssh_session_probe_transport as ssh
import hosted_reboot as reboot

OLD='12345678-1111-2222-3333-444444444444'
NEW='12345678-2222-3333-4444-555555555555'
VM='12345678-3333-4444-5555-666666666666'
KEY='ssh-ed25519 '+'a'*68
ARGV=['/usr/bin/ssh','-F','/dev/null','-p','54911']
def result(code=0,out=b'',err=b''):return subprocess.CompletedProcess([],code,out,err)

class Epoch(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        root=pathlib.Path(self.temp.name).resolve();self.d=root/'gf3-r4-v1-qualification-kvm';self.d.mkdir()
        (self.d/'known_hosts').write_bytes(('[127.0.0.1]:54911 '+KEY+'\n').encode())
        self.before={'kind':'gf3-ephemeral-qemu/1','accel':'KVM','shared_mounts':0,'egress_denied':True,
            'guest_address':'192.0.2.15','port':54911,'qmp_path':str(self.d/'qmp'),'vm_uuid':VM,
            'machine_id':'1'*32,'boot_id':OLD,'host_key':KEY}
        self.after={**self.before,'boot_id':NEW}
        self.masters=[];self.events=[];self.boots=[OLD,NEW]
        self.direct=Mock(side_effect=self.direct_call);self.readback=Mock(return_value=(NEW,self.after))
        for mock in (patch.object(owner,'require_owner_hosted',return_value=root),
                     patch.object(ssh,'pinned',return_value=ARGV),
                     patch.object(ssh,'Master',side_effect=self.factory)):
            mock.start();self.addCleanup(mock.stop)
    def direct_call(self,command,**kw):
        self.events.append(('direct',command))
        return result(255 if command==reboot.GET_BOOT else 0)
    def factory(self,base):
        self.assertEqual(base,ARGV);i=len(self.masters);boot=self.boots[i]
        m=Mock();m.__enter__=Mock(return_value=m);m.__exit__=Mock(side_effect=lambda *a:self.events.append(('closed',i)))
        def call(command,**kw):
            self.events.append(('mux',i,command))
            return result(out=(boot+'\n').encode()) if command==reboot.GET_BOOT else result()
        m.command.side_effect=call
        self.masters.append(m);self.events.append(('opened',i));return m
    def epoch(self):return owner.OwnerEpoch(self.d,self.before,self.direct,self.readback)
    def test_one_bound_master_for_ordinary_calls_and_structured_refusals(self):
        with self.epoch() as e:
            self.assertEqual(self.events,[('opened',0),('mux',0,reboot.GET_BOOT)])
            for call in ('ordinary','proof-fields','refresh','facts','operation'):
                self.assertEqual(e.command(call,check=False).returncode,0)
            m=self.masters[0];m.command.side_effect=None;m.command.return_value=result(3,b'fixed refusal')
            self.assertEqual(e.command('expected-stock-negative',check=False).stdout,b'fixed refusal')
            self.assertEqual(e.phase,'active')
            self.direct.assert_not_called();self.readback.assert_not_called()
            self.assertEqual(len(self.masters),1)
        self.assertEqual(self.events[-1],('closed',0))
    def test_explicit_reboot_stops_master_before_one_direct_reboot_then_uid_bound_readback(self):
        with self.epoch() as e:
            self.assertEqual(e.reboot_once(self.before).returncode,0)
            self.assertEqual(self.events[-2:],[('closed',0),('direct',reboot.REBOOT)])
            self.assertIsNone(e.master);self.assertEqual(len(self.masters),1)
            for call in (lambda:e.command('unplanned'),lambda:e.reboot_once(self.before),e.rescue_probe):
                with self.assertRaises(ValueError):call()
            self.assertEqual(e.waitssh(OLD),NEW);self.readback.assert_called_once_with(OLD)
            self.assertEqual(self.events[-2:],[('opened',1),('mux',1,reboot.GET_BOOT)])
            e.command('read-ready')
            self.assertEqual(self.events[-1],('mux',1,'read-ready'))
            with self.assertRaises(ValueError):e.waitssh(OLD)
            self.direct.assert_called_once_with(reboot.REBOOT,limit=20,check=False)
            self.assertEqual(len(self.masters),2)
    def test_stale_boot_and_topology_drift_never_start_second_master(self):
        for boot,pf in ((OLD,self.before),(NEW,{**self.after,'vm_uuid':OLD}),
                        (NEW,{**self.after,'host_key':'different'}),
                        (NEW,{**self.after,'qmp_path':'alien'})):
            with self.subTest(boot=boot,pf=pf):
                self.masters.clear();self.readback.return_value=(boot,pf)
                with self.epoch() as e:
                    e.reboot_once(self.before)
                    with self.assertRaises(ValueError):e.waitssh(OLD)
                    self.assertEqual(len(self.masters),1);self.assertEqual(e.phase,'failed')
                    with self.assertRaises(ValueError):e.waitssh(OLD)
    def test_actual_kernel_mismatch_on_new_master_refuses_before_next_ordinary_call(self):
        self.boots=[OLD,OLD]
        with self.epoch() as e:
            e.reboot_once(self.before)
            with self.assertRaisesRegex(ValueError,'bound-boot-unverified'):e.waitssh(OLD)
            self.assertEqual(len(self.masters),2)
            self.assertEqual(self.events[-1],('mux',1,reboot.GET_BOOT))
            with self.assertRaises(ValueError):e.command('never sent')
    def test_lost_socket_or_uncertain_effect_no_reconnect_no_direct(self):
        for fault in (ValueError('ssh-master-unavailable'),subprocess.TimeoutExpired('hidden',3),OSError('broken'),result(255)):
            with self.subTest(fault=type(fault)):
                self.masters.clear()
                with self.epoch() as e:
                    m=self.masters[0];m.command.side_effect=Mock(return_value=fault) if isinstance(fault,subprocess.CompletedProcess) else fault
                    with self.assertRaises(Exception):e.command('effect',check=False)
                    self.assertEqual(e.phase,'failed')
                    for call in (lambda:e.command('effect'),lambda:e.waitssh(OLD),lambda:e.reboot_once(self.before)):
                        with self.assertRaises(ValueError):call()
                    self.assertEqual(m.command.call_count,2);self.assertEqual(len(self.masters),1)
                    self.direct.assert_not_called();self.readback.assert_not_called()
    def test_reboot_timeout_only_permits_explicit_boot_readback_and_no_reboot_retry(self):
        self.direct.side_effect=subprocess.TimeoutExpired('reboot',20)
        with self.epoch() as e:
            with self.assertRaises(subprocess.TimeoutExpired):e.reboot_once(self.before)
            with self.assertRaises(ValueError):e.reboot_once(self.before)
            self.assertEqual(e.waitssh(OLD),NEW);self.direct.assert_called_once()
    def test_reboot_is_not_an_ordinary_call_and_busy_or_foreign_epoch_is_not_rebooted(self):
        with self.epoch() as e:
            with self.assertRaises(ValueError):e.command(reboot.REBOOT)
            # Refused before entering a transport command, no ordinary operation occurred.
            self.assertEqual(self.masters[0].command.call_count,1)
            e.busy=True
            with self.assertRaises(ValueError):e.reboot_once(self.before)
            e.busy=False
            with self.assertRaises(ValueError):e.reboot_once(self.after)
            self.direct.assert_not_called()
    def test_rescue_negative_is_real_direct_and_no_master_until_normal_return(self):
        with self.epoch() as e:
            e.reboot_once(self.before,rescue=True,limit=15)
            self.assertIsNone(e.master)
            with self.assertRaises(ValueError):e.waitssh(OLD)
            for _ in range(2):
                self.assertEqual(e.rescue_probe().returncode,255)
                self.assertEqual(len(self.masters),1)
            with self.assertRaises(ValueError):e.rescue_probe()
            self.assertEqual(e.waitssh(OLD),NEW);self.assertEqual(len(self.masters),2)
            self.assertEqual([x.args[0] for x in self.direct.call_args_list],[reboot.REBOOT,reboot.GET_BOOT,reboot.GET_BOOT])
    def test_rescue_cannot_count_failed_local_mux_and_positive_ssh_blocks_return(self):
        with self.epoch() as e:
            e.reboot_once(self.before,rescue=True,limit=15)
            self.direct.side_effect=None;self.direct.return_value=result(0,b'live')
            with self.assertRaisesRegex(ValueError,'SSH-must-be-unavailable'):e.rescue_probe()
            self.assertEqual(e.phase,'failed')
            with self.assertRaises(ValueError):e.waitssh(OLD)
            self.assertEqual(len(self.masters),1)
    def test_wrong_boot_at_first_connection_and_foreign_host_rejected(self):
        self.boots=[NEW]
        with self.assertRaisesRegex(ValueError,'bound-boot-unverified'):
            with self.epoch():self.fail('ordinary work admitted')
        self.assertEqual(self.events[-1],('closed',0))
        with self.assertRaises(ValueError):owner.OwnerEpoch(self.d,{**self.before,'port':22},self.direct,self.readback)
        (self.d/'known_hosts').write_bytes(b'changed')
        with self.assertRaises(ValueError):self.epoch()
        self.direct.assert_not_called()

class ExactWiring(unittest.TestCase):
    def test_mux_client_has_no_direct_fallback(self):
        a=ssh.client(ARGV,pathlib.Path('/tmp/private.sock'),'fixed')
        self.assertIn('-oProxyCommand=/usr/bin/false',a)
        self.assertIn('-oControlMaster=no',a)
        self.assertEqual(a[-2:],[ssh.TARGET,'fixed'])
        fake=Mock();fake.alive.side_effect=ValueError('lost')
        with patch.object(ssh.subprocess,'run') as invoke:
            with self.assertRaises(ValueError):ssh.Master.command(fake,'fixed',check=False)
            invoke.assert_not_called()
    def test_dashboard_closure_is_exact_one_observation_before_first_owner_action(self):
        src=(D/'hosted.py').read_text(encoding='utf-8')
        module=ast.parse(src)
        fn=next(f for f in module.body if isinstance(f,ast.FunctionDef) and f.name=='exercise')
        closure=next(f for f in ast.walk(fn) if isinstance(f,ast.FunctionDef) and f.name=='observe_dashboard_closure')
        source=ast.get_source_segment(src,closure)
        self.assertIn('write_facts("facts")',source)
        self.assertIn('dashboard-closed',source);self.assertIn('limit=35',source)
        self.assertNotIn('systemctl',source);self.assertNotIn('while ',source);self.assertNotIn('for ',source)
        calls=[node for node in ast.walk(fn) if isinstance(node,ast.Call)]
        one=[node for node in calls if isinstance(node.func,ast.Name) and node.func.id=='observe_dashboard_closure']
        self.assertEqual(len(one),1)
        self.assertLess(src.index('hosted_dashboard.exercise('),src.index('reader_sessions.verify(observe_dashboard_closure('))
        self.assertLess(src.index('reader_sessions.verify(observe_dashboard_closure('),src.index('hosted_owner_driver.run('))
        guest=(D/'hosted_owner_guest.py').read_text(encoding='utf-8')
        self.assertLess(guest.index('if verb==\'dashboard-closed\':'),guest.index('ct=control(stock,where,w)',guest.index('def run():')))
        self.assertIn('return dashboard_boundary.await_reader_closure(q.query,boot,r[\'sessions\'])',guest)
        self.assertIn("'hosted_dashboard_boundary.py'",guest)
        dashboard=(D/'hosted_dashboard_guest.py').read_text(encoding='utf-8')
        reader=dashboard[dashboard.index('def reader():'):dashboard.index('def lab_console():')]
        self.assertLess(reader.index('signed_self(load=True)'),reader.index('reader_boundary.reader_marker('))
        self.assertLess(reader.index('lab-dashboard-reader-not-least-privilege'),reader.index('reader_boundary.reader_marker('))
        self.assertLess(reader.index('reader_boundary.reader_marker('),reader.index('observer.observe()'))
    def test_host_reader_registry_refuses_missing_duplicate_or_excess_marker(self):
        import hosted_dashboard as dashboard
        registry=dashboard.ReaderSessions(OLD)
        with self.assertRaises(ValueError):registry.request()
        hashes=['%064x' % i for i in range(1,13)]
        with patch.object(dashboard.reader_boundary,'parse_marker',side_effect=hashes):
            for _ in hashes:registry.record(b'unit test parser only')
        shape=dashboard.q.record(registry.request())
        self.assertEqual(shape['sessions'],hashes)
        self.assertEqual(shape['boot_sha256'],dashboard.q.local_binding('boot',OLD))
        with patch.object(dashboard.reader_boundary,'parse_marker',return_value='f'*64),self.assertRaises(ValueError):registry.record(b'excess')
        reg=dashboard.ReaderSessions(OLD)
        with patch.object(dashboard.reader_boundary,'parse_marker',return_value=hashes[0]):
            reg.record(b'unit test marker')
            with self.assertRaises(ValueError):reg.record(b'unit test duplicate marker')
        with patch.object(dashboard.reader_boundary,'verify_closure') as verify:
            data={'unit_test_receipt_only':True}
            self.assertIs(registry.verify(data),data)
            verify.assert_called_once_with(data,OLD,hashes)
    def test_original_closure_and_independent_pty_reboot_rescue_paths(self):
        src=(D/'hosted.py').read_text(encoding='utf-8')
        module=ast.parse(src)
        fn=next(f for f in module.body if isinstance(f,ast.FunctionDef) and f.name=='boot_adapter')
        literals=[n.value for n in ast.walk(fn) if isinstance(n,ast.Constant) and isinstance(n.value,str)]
        block=next(x for x in literals if 'with OwnerEpoch(' in x)
        self.assertIn('raw_ssh,raw_wait=ssh,waitssh',block)
        self.assertIn('nonlocal ssh',block)
        self.assertIn('previous=ssh;ssh=raw_ssh',block)
        self.assertIn('finally:ssh=previous',block)
        self.assertIn('ssh=epoch.command',block)
        self.assertIn('callback(ssh, proof, b1, nonce, name, q, d, epoch.waitssh, epoch)',block)
        driver=(D/'hosted_owner_driver.py').read_text(encoding='utf-8')
        self.assertIn("'-oControlMaster=no','-oControlPath=none'",driver)
        self.assertIn("'-oProxyCommand=none'",driver)
        self.assertIn('reboot_once=planned_reboot',driver)
        self.assertIn('return reboot_once(expected,limit=limit)',driver)
        self.assertIn('deadline-time.monotonic()>=limit+5',driver)
        rescue=(D/'hosted_rescue.py').read_text(encoding='utf-8')
        self.assertIn('reboot_once(pf,limit=15,rescue=True)',rescue)
        self.assertIn('remote=rescue_probe()',rescue)
        self.assertIn("remote.returncode==255 and not remote.stdout",rescue)
        # Final normal return must execute one fixed serial reboot, observed
        # on a fresh same-VM query-only QMP connection before pinned readback.
        tree=ast.parse(rescue)
        reboot=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='normal_reboot')
        command=next(n.value.value for n in tree.body if isinstance(n,ast.Assign) and
                     any(isinstance(t,ast.Name) and t.id=='NORMAL_REBOOT' for t in n.targets))
        self.assertTrue(command.startswith(b'/usr/bin/systemctl reboot; '))
        self.assertEqual(command.count(b'/usr/bin/systemctl reboot'),1)
        self.assertNotIn(b'--force',command)
        calls=[n for n in ast.walk(reboot) if isinstance(n,ast.Call)]
        dispatch=[n for n in calls if isinstance(n.func,ast.Attribute) and n.func.attr=='send']
        self.assertEqual(len(dispatch),1);self.assertEqual(ast.unparse(dispatch[0]),'wire.send(NORMAL_REBOOT)')
        self.assertEqual([n.args[0].value for n in calls if isinstance(n.func,ast.Name) and n.func.id=='query'],
                         ['qmp_capabilities','query-uuid','query-kvm','query-status'])
        observer=next(n for n in calls if isinstance(n.func,ast.Name) and n.func.id=='await_guest_reset')
        self.assertGreater(observer.lineno,dispatch[0].lineno)
        self.assertIn('normal_reboot(wire,d,pf,attest,pid,progress)',rescue)
        self.assertIn('end=waitssh(',rescue)
        self.assertLess(rescue.index('normal_reboot(wire,d,pf,attest,pid,progress)'),rescue.index('end=waitssh('))
        self.assertIn('reboot_once(first,limit=20)',(D/'hosted_reboot.py').read_text(encoding='utf-8'))

if __name__=='__main__':unittest.main()
