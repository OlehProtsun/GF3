"""Non-native bounds checks for the optional serial cold-boot witness (not VM evidence)."""
import importlib
import json
import os
from pathlib import Path
import socket
import sys
import threading
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

spot=Path(__file__).resolve().parents[1]/'lab/single_host'
sys.path.insert(0,str(spot))
drv=importlib.import_module('hosted_rescue')
guest=importlib.import_module('hosted_rescue_guest')

class LabShape(unittest.TestCase):
    def test_return_requires_the_complete_pre_rescue_normal_scheduler(self):
        before='a'*64
        self.assertEqual(guest.verify_normal_scheduler(before,before),before)
        for initial,current in ((before,'b'*64),('bad','bad'),(None,None)):
            with self.subTest(initial=initial,current=current),self.assertRaisesRegex(guest.Refused,'normal-scheduler-inventory-differs'):
                guest.verify_normal_scheduler(initial,current)

    def test_only_known_grub_entries_changed_with_normal_bytes_kept_independently(self):
        old=b"# sample\nmenuentry 'old' {\n linux /boot/vmlinuz-1 root=LABEL=test console=tty0 console=ttyS0,9600 ro\n initrd /boot/initrd-a\n}\nmenuentry 'other' {\n  linuxefi /vmlinuz root=UUID=a-b quiet\n}\n"
        new=guest.rescue_config(old)
        self.assertEqual(new.count(b' systemd.unit=rescue.target'),2)
        self.assertEqual(new.replace(b' systemd.unit=rescue.target',b''),old)
        self.assertEqual(new.count(b'console='),2)
        self.assertIn(b'initrd /boot/initrd-a\n',new)
        self.assertNotEqual(drv.h(old),drv.h(new))
        self.assertNotIn(b'rescue.target',old)
    def test_raw_rescue_comparison_needs_same_real_workload_and_separate_version_two_authority(self):
        o={'scheduler_domain':'gf3-same-host-scheduler/2','normal_scheduler_sha256':'2'*64,
           'normal_raw_scheduler_sha256':'1'*64,'normal_workload_sha256':'3'*64}
        self.assertEqual(guest.compare_scheduler_observations(o,dict(o)),o)
        for modify in ({'scheduler_domain':'v1'},{'normal_scheduler_sha256':o['normal_raw_scheduler_sha256']},
                       {'normal_raw_scheduler_sha256':'f'*64},{'normal_workload_sha256':'b'*64}):
            with self.assertRaises(guest.Refused):guest.compare_scheduler_observations(o,{**o,**modify})
        self.assertEqual(guest.LabCold.COLD_KIND,'gf3-cold-private-probe/2')
        self.assertNotEqual(guest.LabCold.COLD_KIND,'gf3-same-host-cold-commission/2')
    def test_real_kernel_arguments_and_console_order_need_to_survive_all_three_boots(self):
        normal=b'BOOT_IMAGE=/vmlinuz root=UUID=fixture ro console=tty0 console=ttyS0,115200n8 quiet'
        with patch.object(guest.Path,'read_bytes',return_value=normal):original=guest.kernel_lineage()
        for value,same in ((normal+b' systemd.unit=rescue.target',True),(normal.replace(b'quiet',b'debug')+b' systemd.unit=rescue.target',False)):
            with patch.object(guest.Path,'read_bytes',return_value=value):
                self.assertEqual(guest.kernel_lineage(rescue=True)==original,same)
        with patch.object(guest.Path,'read_bytes',return_value=normal.replace(b'ttyS0',b'ttyS1')+b' systemd.unit=rescue.target'),self.assertRaises(guest.Refused):
            guest.kernel_lineage(rescue=True)
        with patch.object(guest.Path,'read_bytes',return_value=normal+b' systemd.unit=rescue.target'),self.assertRaises(guest.Refused):guest.kernel_lineage()
    def test_actual_signed_rescue_must_equal_normal_not_merely_two_matching_normal_boots(self):
        class Stock:
            def __init__(s,r):s.r=r
            def _scheduler_inventory_rows(s,*,rescue):return s.r
            scheduler_profile_digest=staticmethod(lambda rows: guest.h(guest.canon(['gf3-same-host-scheduler/2',rows])))
        base=[['/run/systemd/generator/serial-getty@ttyS0.service','file',420,'1'*64]]
        alt=[['/run/systemd/generator/serial-getty@ttyS1.service','file',420,'2'*64]]
        a=guest.profile_notes(Stock(base),rescue=True);b=guest.profile_notes(Stock(alt))
        self.assertIsNone(guest.differing_profile(a['digest'],a,dict(a)))
        with self.assertRaises(guest.Refused):guest.differing_profile('f'*64,a,b)
        diff=guest.differing_profile(a['digest'],a,b)
        self.assertEqual((diff['removed']['count'],diff['added']['count']),(1,1))
        self.assertNotIn('ttyS',str(diff));self.assertNotIn('/run',str(diff))
        doc={'result':'LAB_ONLY_SIGNED_RESCUE_NORMAL_DIFFER','reason':'signed-rescue-profile-differs-on-normal','production_authorized':False,'difference':diff}
        f=lambda obj:SimpleNamespace(returncode=3,stdout=drv.TAG+drv.sigbytes(obj))
        self.assertEqual(drv.safe_profile_refusal(f(doc),a['digest']),doc)
        self.assertIsNone(drv.safe_profile_refusal(f({**doc,'arbitrary':'must-not-emit'}),a['digest']))
        self.assertIsNone(drv.safe_profile_refusal(f(doc),'e'*64))
        diff['added']['samples'][0]['category']='/private-name';self.assertIsNone(drv.safe_profile_refusal(f(doc),a['digest']))
    def test_unknown_bootloader_not_touched(self):
        for bad in (b'',b'GRUB_DEFAULT=0\n',b'linux /vmlinuz console=ttyS0\n',
                    b'linux /v root=a systemd.unit=multi-user.target\n',
                    b'linux /v root=a \\\n',b'linux /v root=a\x00\n',b'linux /v root=a\n'*17):
            with self.subTest(bad=bad[:50]),self.assertRaises(guest.Refused):guest.rescue_config(bad)
    def test_original_com_one_keeps_file_capture_private_duplex_and_qmp(self):
        orig="    x=['-serial','file:'+str(d/'guest.serial'),'-qmp','unix:'+str(q)]\n    cmd+=['-netdev',netdev,'-device','virtio-net-pci']"
        result=drv.serial_args(orig)
        self.assertEqual(result.count("'-qmp'"),1);self.assertEqual(result.count("'-serial'"),1)
        self.assertIn("socket,id=gfrescue,path=",result);self.assertIn("',server=on,wait=off,logfile='+str(d/'guest.serial')+',logappend=off'",result);self.assertNotIn("tcp:",result)
        for bad in (orig.replace('guest.serial','remote'),orig.replace("'-netdev'","'-nic'"),orig+orig):
            with self.assertRaises(ValueError):drv.serial_args(bad)
    def test_typed_serial_only_sends_ephemeral_password_to_real_shaped_sulogin_prompt(self):
        a,b=socket.socketpair();pw='c'*48;read=[]
        def local():
            with b:
                b.sendall(b'Linux test terminal\r\nGive root password for maintenance\r\n(or press Control-D to continue): ')
                read.append(b.recv(256))
                b.sendall(b'\r\nroot@gf3ev-adoption-deadbeef:~# ')
                read.append(b.recv(256));b.sendall(b'\r\nGF3_RESCUE_RESULT {"result":"private"}\r\n')
        t=threading.Thread(target=local);t.start()
        with a:
            w=drv.Wire(a);w.enter(pw);w.send(b'fixed-test-phase');self.assertEqual(w.row(),{'result':'private'})
        t.join(3);self.assertEqual(read,[pw.encode()+b'\r',b'fixed-test-phase\r'])
    def test_console_refusal_reports_only_whitelisted_status_not_shell_output(self):
        a,b=socket.socketpair()
        with a,b:
            w=drv.Wire(a)
            for reason,expected in [('actual-gate-blocked','actual-gate-blocked'),('not for export\nunauthorized text','refused')]:
                b.sendall(b'\r\n'+drv.TAG+drv.sigbytes({'result':'LAB_ONLY_COLD_REFUSED','reason':reason})+b'\r\n')
                with self.assertRaisesRegex(ValueError,'^lab-physical-rescue-'+expected+'$'):w.row()
    def test_nonhosted_and_foreign_host_rejected_without_writes(self):
        with patch.dict(os.environ,{},clear=True),self.assertRaises(ValueError):drv.require_owner_hosted()
        with self.assertRaises(guest.Refused):guest.attested('not-a-vm','not-a-machine')
    def test_stock_denial_matrix_covers_every_signed_product_action_and_detects_one_false_admission(self):
        expected={'inspect','passive-plan','passive-place','stage','cold-challenge','cold-publish','cold-status',
                  'operator-plan','operator-place','startup-enroll-plan','startup-enroll','mirror-plan','mirror-place',
                  'mirror-withdraw-plan','mirror-withdraw'}
        with tempfile.TemporaryDirectory() as d:
            setup=Path(d)/'setup';setup.write_bytes(b'kit identity');setup.chmod(0o700)
            with patch.object(guest,'SETUP',setup),patch.object(guest,'STOCK_KIT',Path(d)/'absent'),patch.object(guest,'read',return_value=b'kit identity'):
                for allowed in (None,'startup-enroll','mirror-withdraw'):
                    seen=[]
                    def fixed(argv,**kw):
                        self.assertEqual(argv[0],str(setup));name=argv[1];seen.append(name)
                        self.assertTrue(set(argv[2:])<={'--request','3'*32,'--expires','90','--confirm','1'*64})
                        if name==allowed:return SimpleNamespace(returncode=0,stdout=b'{}',stderr=b'')
                        d={'reason':'disposable-identity-refused','activation_authorized':False}
                        if name=='inspect':d['writes']=False
                        else:d['phase']=name
                        return SimpleNamespace(returncode=3,stdout=json.dumps(d).encode(),stderr=b'')
                    with patch.object(guest.subprocess,'run',side_effect=fixed):
                        if allowed is None:
                            self.assertEqual(guest.native_setup_denials(guest.h(b'kit identity'),'3'*32),15)
                            self.assertEqual(set(seen),expected);self.assertEqual(len(seen),len(set(seen)))
                        else:
                            with self.assertRaisesRegex(guest.Refused,'unexpected-standard-setup-admission'):
                                guest.native_setup_denials(guest.h(b'kit identity'),'3'*32)
                            self.assertEqual(seen[-1],allowed)
    def test_signing_bytes_and_scope_cannot_be_a_production_cold_grant(self):
        obj={'scope':guest.SCOPE,'request':'3'*32,'machine':'5'*32}
        self.assertEqual(drv.sigbytes(obj),guest.canon(obj));self.assertEqual(guest.NS,drv.NS)
        self.assertNotEqual(guest.NS,'gf3-same-host-operator-commission-v1')
        self.assertIn('NOT_A_PRODUCTION_GRANT',guest.SCOPE)

if __name__=='__main__':unittest.main()
