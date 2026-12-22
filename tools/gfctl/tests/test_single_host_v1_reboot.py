"""LAB reboot component checks; no hypervisor, systemd mutation or real reboot is called."""
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

R=Path(__file__).resolve().parents[1]/'lab/single_host';sys.path.insert(0,str(R))
import hosted
import hosted_reboot as h
import hosted_reboot_guest as g
import qualification as q

OLD='00000011-1dee-4222-8888-000000000001'
NEW='00000022-2dee-4222-8888-000000000002'
VM='00000033-3dee-4222-8888-000000000003'
PATHID='/fixture/os.qcow2'
PROBE='a'*64
AT=1797946000


def result(stdout=b'',rc=0):return subprocess.CompletedProcess('fixture-only',rc,stdout,b'private omitted')
def proof(boot):return {'boot_id':boot,'vm_uuid':VM,'machine_id':'1'*32,'accel':'KVM','shared_mounts':0,'egress_denied':True,
    'host_key':'ssh-ed25519 test-fixture-not-key','disks':{PATHID:False},'port':54911}


def by_ssh(cmd,**opts):
    if cmd==h.GET_BOOT:return result((OLD+'\n').encode())
    if cmd==h.REBOOT:return result(rc=255)
    if cmd==h.FIND_FIRST:return result(b'/run/gf3-evening-media iso9660 ro,nosuid,nodev,noexec,relatime\n')
    if cmd==h.MOUNT_SECOND:return result()
    if cmd==h.FIND_SECOND:return result(b'/run/gfctl-v1-fixture iso9660 ro,nosuid,nodev,noexec\n')
    raise AssertionError('unexpected fixture command '+cmd)


def passive():return {'result':'PLACEMENT_READBACK','generation':'gen-'+'b'*64,'state':{'slot':q.BUNDLE,'source_sha':q.SOURCE,
    'activation_authorized':False,'writer_authorized':False,'boot_sha256':q.local_binding('boot',OLD)}}


def observed(boot,guard,pending=205):
    p={k:('pinned-'+k) for k in h.STABLE}
    p.update(app='1'*64,app_image='sha256:'+'2'*64,nginx='3'*64,nginx_image='sha256:'+'4'*64,
       boot_id=boot,vm_uuid=VM,machine_sha256=q.sha(proof(boot)['machine_id'].encode()),https=True,sole_live_consumer=True,
       guard_timer_enabled_active=True,guard_current_boot={'completed':None if guard is None else {'id':guard,'reloaded':False},'pending_next_s':pending if guard is None else None})
    return p


def startup(boot=NEW):
    before=observed(OLD,'6'*32);p=passive()
    return {'result':'LAB_V1_REBOOT_STARTUP_READBACK','production_authorized':False,'writer_authorized':False,
        'boot_sha256':q.local_binding('boot',boot),'probe_source_sha256':PROBE,'ssh_autostart':'socket','signed_boot_witness_sha256':'c'*64,'signed_status_approval_sha256':'d'*64,
        'docker_autostart':True,'containerd_autostart':True,'guard_timer_autostart':True,'runtime_lock_tmpfs':True,
        'systemd_launches_sha256':'5'*64,'installed_slot':{'generation':p['generation'],'state_sha256':q.sha(q.canon(p['state'])),
            'verified_slot':q.BUNDLE},**{k:{'id':before[k],'image':before[k+'_image'],'restart':'unless-stopped'} for k in ('app','nginx')}}


def locks(inode,new=False):return {'prepare':{'device':123,'inode':100},'deploy':{'device':321 if new else 333,'inode':inode},
     'order':['prepare','deploy'],'external_contention_test':True}


class BootAndMedia(unittest.TestCase):
    def test_exact_native_prefix_compiles_without_running_legacy_modes(self):
        path=os.environ.get('GFCTL_V1_REVIEWED_REBOOT_NATIVE_PREFIX')
        if not path:self.skipTest('need independently hash-pinned historical raw controller')
        raw=Path(path).read_bytes();self.assertEqual(q.sha(raw),hosted.NATIVE_SECTION)
        prep,launch=hosted.boot_adapter(raw,Path('/no-tools-in-unit-fixture'))
        # Compile, do not call. The reviewed launcher only delegates its actual pinned SSH-wait function.
        self.assertIn('waitssh',launch.__code__.co_varnames+launch.__code__.co_cellvars)
        self.assertIn('qemu-system-x86_64',launch.__code__.co_consts)
        self.assertNotIn('side_by_side.py',launch.__code__.co_consts)
        self.assertEqual(prep.__name__,'inputs')
        with self.assertRaisesRegex(ValueError,'wrong-tested-hosted-boot-source'):
            hosted.boot_adapter(raw+b'\n',Path('/not-accessed'))

    def test_same_vm_reboot_one_dispatch_ro_first_auto_and_second_opt_in(self):
        ssh=Mock(side_effect=by_ssh);wait=Mock(return_value=NEW);attest=Mock()
        p,ack=h.shift(ssh,wait,proof,proof(OLD),attest)
        self.assertEqual(p,proof(NEW));self.assertEqual(ack,'transport-closed')
        self.assertEqual([x.args[0] for x in ssh.call_args_list],[h.GET_BOOT,h.REBOOT,h.FIND_FIRST,h.MOUNT_SECOND,h.FIND_SECOND]);wait.assert_called_once_with(OLD)
        self.assertEqual([x.args[0] for x in attest.call_args_list],[proof(OLD),proof(NEW)])

    def test_ambiguous_request_timeout_has_no_automatic_replay(self):
        def ssh(cmd,**kw):
            if cmd==h.REBOOT:raise subprocess.TimeoutExpired('fixture reboot',20)
            return by_ssh(cmd,**kw)
        call=Mock(side_effect=ssh)
        self.assertEqual(h.shift(call,Mock(return_value=NEW),proof,proof(OLD),Mock())[1],'transport-timeout')
        self.assertEqual(sum(x.args[0]==h.REBOOT for x in call.call_args_list),1)

    def test_same_boot_foreign_disk_and_unavailable_auto_first_are_refused(self):
        for get,attest_proof in ((OLD,proof),(NEW,lambda b:{**proof(b),'disks':{'other-disk':False}}),
                                  (NEW,lambda b:{**proof(b),'host_key':'changed'})):
            with self.subTest(case=get),self.assertRaisesRegex(ValueError,'same-isolated-guest'):
                c=Mock(side_effect=by_ssh)
                try:h.shift(c,Mock(return_value=get),attest_proof,proof(OLD),Mock())
                finally:self.assertNotIn(h.MOUNT_SECOND,[x.args[0] for x in c.call_args_list])
        c=Mock(side_effect=lambda cmd,**kw:result(rc=1) if cmd==h.FIND_FIRST else by_ssh(cmd,**kw))
        with self.assertRaisesRegex(ValueError,'fixed-reboot-media-mount-unavailable'):h.shift(c,Mock(return_value=NEW),proof,proof(OLD),Mock(),sleep=Mock())
        self.assertNotIn(h.MOUNT_SECOND,[x.args[0] for x in c.call_args_list])
        with self.assertRaisesRegex(ValueError,'not-read-only'):
            h.mount_proof(result(b'/run/gfctl-v1-fixture iso9660 rw,nosuid,nodev,noexec\n'),'/run/gfctl-v1-fixture')

    def test_no_live_provider_cli_refuses_before_staging_or_boot(self):
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)/'not-created'
            args=[sys.executable,'-B',str(R/'hosted.py'),'--same-vm-reboot','--history',str(out),'--prepared',str(out),'--bundle',str(out),'--out',str(out)]
            s=subprocess.run(args,capture_output=True,env=q.ENV,timeout=10)
            self.assertEqual(s.returncode,3);self.assertIn(b'requires-real-owner-hosted-lab-kvm',s.stdout);self.assertFalse(out.exists())


class RebootReceipt(unittest.TestCase):
    def fixture_cycle(self,old_guard=False):
        start=proof(OLD)
        placed=passive();before=observed(OLD,'6'*32);clock=Mock(return_value=0)
        rebound=[];requests=[];pending_once=True
        def ssh(cmd,**opts):
            nonlocal pending_once
            if cmd!=h.READBACK:return by_ssh(cmd,**opts)
            bound=q.record(opts['stdin']);self.assertEqual(bound['boot_sha256'],q.local_binding('boot',NEW));self.assertEqual(bound['probe_source_sha256'],PROBE)
            if pending_once:
                pending_once=False;return result(q.canon({'result':'LAB_V1_REBOOT_STARTUP_PENDING','production_authorized':False}),3)
            return result(q.canon(startup())+b'\n')
        read=Mock(side_effect=ssh)
        def status():
            requests.append(rebound[-1]['boot_id']);return placed
        seen=[]
        def baseline(verb,required):
            if verb=='locks':return {'locks':locks(9,new=True)}
            seen.append(verb)
            return observed(NEW,None if len(seen)==1 else '6'*32 if old_guard else '7'*32)
        terminal=h.cycle(ssh=read,waitssh=Mock(return_value=NEW),proof=proof,pf=start,attest=Mock(),rebind=rebound.append,status=status,
            placed=placed,baseline=baseline,row=lambda:{'marker':'stable'},prelock=locks(8),incumbent=before,
            incumbent_row={'marker':'stable'},probe_sha=PROBE,clock=clock,sleep=Mock())
        self.assertEqual(requests,[NEW,NEW]);self.assertEqual(sum(call.args[0]==h.REBOOT for call in read.call_args_list),1)
        return terminal

    def test_only_new_boot_signed_readback_natural_guard_and_unchanged_slot_succeed(self):
        terminal,after=self.fixture_cycle()
        self.assertEqual(after,locks(9,new=True));self.assertNotEqual(terminal['boot_before_sha256'],terminal['boot_after_sha256'])
        self.assertTrue(all(terminal[k] for k in ('same_vm','passive_state_unchanged','first_guard_pending_seen',
                'same_persistent_prepare_lock_inode','volatile_runtime_lock_verified_after_guard','current_boot_guard_completed_naturally')))
        self.assertFalse(any(terminal[k] for k in ('production_authorized','writer_authorized','activation_authorized',
                'preboot_apply_replayed','guard_manually_started','applications_manually_started_after_reboot')))
        with self.assertRaisesRegex(ValueError,'prior-boot-guard-receipt'):self.fixture_cycle(old_guard=True)

    def test_runtime_lock_recreated_not_used_as_persistent_or_accepts_missing_identity(self):
        h.lock_readback(locks(4),locks(5,new=True))
        for change in ({'prepare':{'device':123,'inode':101}},{'deploy':{'device':0,'inode':0}},{'external_contention_test':False}):
            with self.subTest(change=change),self.assertRaisesRegex(ValueError,'legacy-lock-or-fresh-runtime-lock'):
                h.lock_readback(locks(4),{**locks(5,new=True),**change})

    def test_passive_receipt_gf3_baseline_and_startup_drift_are_blocked(self):
        self.assertIsNone(h.status_unchanged(passive(),passive()))
        with self.assertRaisesRegex(ValueError,'changed-passive-slot'):
            h.status_unchanged(passive(),{**passive(),'generation':'gen-'+'9'*64})
        with self.assertRaisesRegex(ValueError,'changed-incumbent'):
            h.compare_workload(observed(OLD,'6'*32),{**observed(NEW,'7'*32),'gif_sha':'foreign'},proof(NEW))
        for bad in ({'boot_sha256':q.local_binding('boot',OLD)},{'runtime_lock_tmpfs':False},{'installed_slot':{}},{'docker_autostart':False}):
            read=Mock(return_value=result(q.canon({**startup(),**bad})))
            with self.subTest(bad=bad),self.assertRaisesRegex(ValueError,'wrong-reboot-autostart'):
                h.startup(read,proof(NEW),PROBE,observed(OLD,'6'*32),passive())


class GuestReadOnlyProbe(unittest.TestCase):
    def test_systemd_timer_or_socket_fields_do_not_require_service_mainpid(self):
        def query(*args):
            fields=set(x[2:] for x in args if x.startswith('-p') and len(x)>2)
            expected=g.FIELDS|g.DAEMON_FIELDS if args[-1].endswith('.service') else g.FIELDS
            self.assertEqual(fields,expected)
            rows={k:'1' for k in fields};rows['Id']=args[-1]
            return '\n'.join(f'{k}={v}' for k,v in sorted(rows.items()))
        with patch.object(q,'query',side_effect=query):
            for k in ('ssh.socket','gf3-guard.timer','docker.service'):
                self.assertEqual(g.unit(k)['Id'],k)

    def test_no_docker_socket_probe_when_daemon_has_not_autostarted(self):
        live=b'fixed immutable reboot probe';boot=q.local_binding('boot',NEW)
        req=q.canon({'boot_sha256':boot,'probe_source_sha256':q.sha(live)})
        stdin=SimpleNamespace(buffer=io.BytesIO(req))
        with patch.object(g,'SELF',Path(g.__file__)),patch.object(sys,'stdin',stdin),patch.object(q,'read',return_value=live),\
             patch.object(q,'admission',return_value=({'boot_sha256':boot},{},{'verb':'status'},[])),\
             patch.object(g,'ssh_mode',return_value='socket'),\
             patch.object(g,'unit',return_value={'LoadState':'loaded','UnitFileState':'enabled','ActiveState':'inactive'}),\
             patch.object(g,'container',side_effect=AssertionError('no implicit socket activation')) as inspect:
            with self.assertRaisesRegex(ValueError,'docker-boot-pending'):g.run()
            inspect.assert_not_called()

    def test_direct_container_probe_pins_policy_and_requires_started_at_later_than_boot(self):
        payload=f'/gf3-gf3-app-1|{"3"*64}|sha256:{"4"*64}|unless-stopped|running|healthy|2026-01-01T00:00:10.000000001Z'
        e=1767225600
        with patch.object(q,'query',return_value=payload) as query:
            g.container(g.NAMES[0],e,e+20)
            self.assertIn('container',query.call_args.args);self.assertIn('inspect',query.call_args.args)
            self.assertNotIn('start',query.call_args.args)
            with self.assertRaisesRegex(ValueError,'not-in-current-boot'):g.container(g.NAMES[0],e+11,e+20)
        proxy=payload.replace('/gf3-gf3-app-1','/gf3-nginx-1').replace('|healthy|','|none|')
        with patch.object(q,'query',return_value=proxy) as call:
            self.assertEqual(g.container(g.NAMES[1],e,e+20)["restart"],"unless-stopped")
            argv=call.call_args.args
            fmt=argv[argv.index('--format')+1]
            self.assertIn('if eq $health nil',fmt)
            self.assertNotIn('.State.Health',fmt)
        with patch.object(q,'query',return_value=payload.replace('|healthy|','|none|')):
            with self.assertRaisesRegex(ValueError,'containers-boot-pending'):
                g.container(g.NAMES[0],e,e+20)
        with patch.object(q,'query',side_effect=subprocess.CalledProcessError(1,['docker'])):
            with self.assertRaisesRegex(ValueError,'reboot-container-inspection-failed'):
                g.container(g.NAMES[1],e,e+20)
        with patch.object(q,'query',return_value=payload.replace('unless-stopped','no')):
            with self.assertRaisesRegex(ValueError,'startup-policy'):g.container(g.NAMES[0],e,e+20)

    def test_stale_signed_readback_is_refused_new_boot_gets_fresh_nonwriter_scope(self):
        def observed(boot):return {'vm_uuid':VM,'hostname':'gf3ev-adoption-deadbeef','machine_sha256':'4'*64,
           'firmware_sha256':'5'*64,'boot_sha256':q.local_binding('boot',boot),'inventory_sha256':'6'*64,'runner_sha256':'7'*64}
        def objects(boot):
            w={**observed(boot),'kind':'gfctl-v1-qualification-hypervisor/1','scope':q.SCOPE,'test_issuer_only':True,
               'production_authorized':False,'source_sha':q.SOURCE,'bundle_sha256':q.BUNDLE,'slot':str(q.SLOT),'issued':AT,'expires':AT+100,
               'qmp_proof_sha256':'8'*64,'serial_host_key_sha256':'9'*64,'kvm':True,'restricted_network':True,'shared_mounts':0,'default_routes':0}
            w=q.canon(w)
            a=q.canon({'kind':'gfctl-v1-qualification-approval/1','scope':q.SCOPE,'test_issuer_only':True,'production_authorized':False,
                      'writer_authorized':False,'activation_authorized':False,'witness_sha256':q.sha(w),'verb':'status',
                      'issued':AT,'expires':AT+90,'action':None,'request_id':None,'placement_expires':None,'plan_sha256':None})
            return w,a
        with tempfile.TemporaryDirectory() as d:
            keys=Path(d)
            for role in ('hypervisor','operator'):hosted.checked('/usr/bin/openssl','genpkey','-algorithm','ED25519','-out',keys/role)
            hk,ok=(hosted.checked('/usr/bin/openssl','pkey','-in',keys/r,'-pubout') for r in ('hypervisor','operator'))
            def check(boot):
                raw,approval=objects(boot)
                return q.bound(raw,hosted.lab_sign(keys,'hypervisor',raw),hk,approval,hosted.lab_sign(keys,'operator',approval),ok,observed(NEW),AT+1)
            with self.assertRaisesRegex(ValueError,'foreign-or-unattested-lab-host'):check(OLD)
            w,a=check(NEW);self.assertEqual(w['boot_sha256'],observed(NEW)['boot_sha256']);self.assertEqual(a['verb'],'status');self.assertFalse(a['writer_authorized'])


if __name__=='__main__':unittest.main(verbosity=2)
