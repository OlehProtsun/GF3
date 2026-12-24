"""Contract, real signatures and common stock owner-lock components; no KVM/native qualification."""
import contextlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

TOP=Path(__file__).resolve().parents[3]
LAB=Path(__file__).resolve().parents[1]/'lab/single_host'
sys.path.insert(0,str(LAB))
import qualification as q
import hosted
import hosted_owner_guest as owner
import hosted_owner_contract as perm
import hosted_owner_driver as driver
from hosted_scope import HOSTED_REF,OWNER_REF

NOW=20000000
VM='a9e3b901-521f-4000-8423-783f401bb26a'
BOOT='a380bc53-cf81-4000-8c76-b1797ca1c307'
STALE='d93fe58a-d0c0-4210-8add-eeaecfd6a97c'
MID='a5d'*10+'01'
HOSTKEY='ssh-ed25519 '+'A'*68
RID='1'*32
DIR=os.getenv('GFCTL_TEST_BACKUP_PRODUCT')


@unittest.skipUnless(Path('/usr/bin/openssl').is_file() and hasattr(os,'memfd_create'),'actual OpenSSL and Linux sealed memfd')
class RealApprovals(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup);self.p=Path(td.name)
        self.names=('hyp','passive','owner','foreign')
        self.keys={}
        for n in self.names:
            hosted.checked('/usr/bin/openssl','genpkey','-algorithm','ED25519','-out',self.p/n)
            self.keys[n]=hosted.checked('/usr/bin/openssl','pkey','-in',self.p/n,'-pubout')
        self.where={'vm_uuid':VM,'hostname':'gf3ev-adoption-de11beef','machine_sha256':q.local_binding('machine',MID),
             'firmware_sha256':q.local_binding('firmware',VM),'boot_sha256':q.local_binding('boot',BOOT),'inventory_sha256':'5'*64,
             'runner_sha256':'6'*64}
        self.w={**self.where,'kind':'gfctl-v1-qualification-hypervisor/1','scope':q.SCOPE,'source_sha':q.SOURCE,
             'bundle_sha256':q.BUNDLE,'test_issuer_only':True,'production_authorized':False,'kvm':True,
             'restricted_network':True,'default_routes':0,'shared_mounts':0,'issued':NOW-2,'expires':NOW+85,
             'serial_host_key_sha256':q.sha(HOSTKEY.encode('ascii'))}
        self.pas={'kind':'gfctl-v1-qualification-approval/1','scope':q.SCOPE,'test_issuer_only':True,'verb':'facts',
             'issued':NOW-1,'expires':NOW+80,'production_authorized':False,'writer_authorized':False,'activation_authorized':False,
             'witness_sha256':q.sha(q.canon(self.w))}
        self.b={'console':perm.console(self.w['serial_host_key_sha256'],BOOT),'programs_sha256':'4'*64,'ledger_sha256':'8'*64,
             'workload':{'release':'8'*40}}
        self.g={'kind':perm.KIND,'scope':perm.SCOPE,'product':q.SOURCE,'test_issuer_only':True,**perm.DENIAL,'issued':NOW,'expires':NOW+60,
             'verb':'apply','action':'activate-v2','request':RID,'approval':'7'*64,'reviewed_issued':NOW-10,'stale_boot':None,
             'stale_generation':None,**{k:self.where[k] for k in ('vm_uuid','machine_sha256','boot_sha256')},
             'witness_sha256':self.pas['witness_sha256'],'console_sha256':q.sha(q.canon(self.b['console'])),
             'programs_sha256':self.b['programs_sha256'],'basis_sha256':q.sha(q.canon(self.b))}
    def approve(self,g=None,*,owner_role='owner',console_role='hyp',authority='owner',where=None,w=None,pas=None,b=None,now=None):
        raw=q.canon(self.g if g is None else g)
        return perm.bound(raw,hosted.lab_sign(self.p,owner_role,raw),hosted.lab_sign(self.p,console_role,raw),self.keys[authority],
            where=self.where if where is None else where,witness=self.w if w is None else w,passive=self.pas if pas is None else pas,
            passive_keys=[self.keys['hyp'],self.keys['passive']],facts=self.b if b is None else b,now=NOW if now is None else now)
    def test_precommission_two_named_scopes_pass_only_without_a_writer_and_with_real_owner_and_console(self):
        for verb in ('enroll-existing-data','prepare-readonly-view'):
            g={**self.g,'verb':verb,'action':None,'approval':None,'reviewed_issued':None}
            self.assertEqual(self.approve(g),g)
            for changes in ({'action':'activate-v2'},{'verb':'other-enrollment'},{'production_authorized':True}):
                with self.assertRaises(ValueError):self.approve({**g,**changes})
            for bad in ({'console_role':'owner'},{'owner_role':'foreign'}):
                with self.assertRaises(ValueError):self.approve(g,**bad)
    def test_exact_independent_role_and_console_signatures(self):
        self.assertEqual(self.approve(),self.g)
        for kw in ({'owner_role':'foreign'},{'console_role':'owner'},{'console_role':'passive'},
                   {'owner_role':'passive','authority':'passive'}):
            with self.subTest(kw=kw),self.assertRaises(ValueError):self.approve(**kw)
    def test_even_both_signatures_cannot_expand_production_or_release_scope(self):
        for k,v in (('production_authorized',True),('canonical_ci_authorized',True),('release_effect_authorized',True),
                    ('test_issuer_only',1),('same_host_lab_only',False),('verb','deploy'),('action','rollback'),
                    ('product','0'*40),('ci',{'run':22,'attempt':1}),('return_to_v1_force',True),('request','0'*32),
                    ('reviewed_issued',NOW+1),('approval',None),('stale_generation',0)):
            with self.subTest(k=k),self.assertRaises(ValueError):self.approve({**self.g,k:v})
    def test_verified_actual_identity_boot_ssh_ip_code_ledger_and_clock(self):
        for k,v in (('console',{**self.b['console'],'kernel_boot':STALE}),
                    ('console',{**self.b['console'],'ipv4_cidr':'127.0.0.1/8'}),
                    ('console',{**self.b['console'],'host_key_sha256':'0'*64}),
                    ('ledger_sha256','2'*64),('programs_sha256','3'*64)):
            with self.subTest(k=k),self.assertRaisesRegex(ValueError,'basis-boot-ip-code-or-ledger'):self.approve(b={**self.b,k:v})
        with self.assertRaisesRegex(ValueError,'stale-isolated-owner-approval'):self.approve(now=NOW+60)
        with self.assertRaisesRegex(ValueError,'current-isolated-qmp-guest'):
            self.approve(where={**self.where,'boot_sha256':q.local_binding('boot',STALE)})
        for k in ('default_routes','shared_mounts'):
            with self.subTest(k=k),self.assertRaises(ValueError):self.approve(w={**self.w,k:1})
        with self.assertRaisesRegex(ValueError,'current-isolated-qmp-guest'):self.approve(pas={**self.pas,'writer_authorized':True})
    def test_old_plan_receipt_binding_does_not_authorize_another_terminal_or_lease(self):
        for v in ('arm-terminal','test-stale-lease','reconcile-no-command','publish'):
            with self.subTest(v=v),self.assertRaises(ValueError):self.approve({**self.g,'verb':v})
        terminal={**self.g,'verb':'arm-terminal','action':'v1-backup','approval':None,'reviewed_issued':None}
        self.assertEqual(self.approve(terminal),terminal)
        with self.assertRaises(ValueError):self.approve({**terminal,'action':'arbitrary-root-shell'})
    def test_host_transport_remains_exact_loopback_and_does_not_accept_old_authority(self):
        pf={'host_key':HOSTKEY,'boot_id':BOOT,'accel':'KVM','egress_denied':True,'shared_mounts':0,
            'guest_address':'192.0.2.15','port':54911,'vm_uuid':VM,'machine_id':MID}
        b={**self.b,'source':q.SOURCE,'stock_production_entry_denied':True,**perm.DENIAL}
        self.assertEqual(driver.validate_context(pf,self.w,self.pas,b,b['workload'],b['programs_sha256']),b['console'])
        self.assertIn('gfctl-lab@127.0.0.1',driver.terminal_argv(pf,Path('/no-authenticated-host')))
        with self.assertRaises(ValueError):driver.terminal_argv({**pf,'port':22},Path('/no-authenticated-host'))
        with self.assertRaises(ValueError):driver.validate_context({**pf,'shared_mounts':1},self.w,self.pas,b,b['workload'],b['programs_sha256'])


class LaneTests(unittest.TestCase):
    def test_guest_refusals_report_fixed_codes_without_exception_details(self):
        class Refused(RuntimeError):
            pass

        cases = (
            (Refused('expired or future same-host plan'), 'expired-or-future-plan'),
            (ValueError('queued-or-changed-LAB-scheduler'), 'queued-or-changed-lab-scheduler'),
            (ValueError('post-install-cold-boot-required'), 'post-install-cold-boot-required'),
            (OSError('/private/guest/identity.pem'), 'guest-io-failed'),
            (KeyError('private-record-field'), 'guest-data-contract-failed'),
            (subprocess.TimeoutExpired(['/private/guest/command'], 10), 'guest-command-timeout'),
            (ValueError('private-token-shaped-field'), 'native-LAB-owner-gate-unavailable'),
            (ValueError('/private/guest/input'), 'native-LAB-owner-gate-unavailable'),
        )
        for fault, reason in cases:
            with self.subTest(reason=reason):
                self.assertEqual(owner.refusal_reason(fault), reason)

    def test_activation_accepts_only_the_same_guest_dashboard_marker(self):
        from types import SimpleNamespace
        foreign = Path('/etc/gfctl-v2/disposable-lab.json')
        stock = SimpleNamespace(LABS=(owner.viewer.MARKER, foreign, q.MARKER))
        guest_marker = {'kind': owner.viewer.KIND, 'scope': owner.viewer.SCOPE, 'vm_uuid': VM}
        markers = {q.MARKER, owner.viewer.MARKER}
        with patch.object(owner.os.path, 'lexists', side_effect=markers.__contains__), patch.object(q, 'read') as read:
            read.return_value = q.canon(guest_marker)
            self.assertEqual(owner.dashboard_marker(stock, {'vm_uuid': VM}), q.sha(read.return_value))
            read.assert_called_once_with(owner.viewer.MARKER, 2048)
            read.return_value = q.canon({**guest_marker, 'vm_uuid': STALE})
            with self.assertRaisesRegex(ValueError, 'foreign-LAB-dashboard-marker'):
                owner.dashboard_marker(stock, {'vm_uuid': VM})
            markers.add(foreign)
            with self.assertRaisesRegex(ValueError, 'foreign-LAB-marker-or-production-authority'):
                owner.dashboard_marker(stock, {'vm_uuid': VM})

    @unittest.skipUnless(hasattr(os, 'openpty'), 'requires an actual PTY')
    def test_terminal_close_drains_output_before_reaping_child(self):
        terminal = driver.Pty.__new__(driver.Pty)
        # This real local pipe-drain child has no SSH scope. Explicitly initialize
        # the optional observer fields that the normal constructor would set.
        terminal.closed_notice = None
        terminal.scope_notified = False
        terminal.master, slave = os.openpty()
        try:
            terminal.proc = subprocess.Popen(
                [sys.executable, '-c', "import sys; sys.stdout.write('x' * 262144)"],
                stdin=slave, stdout=slave, stderr=slave,
            )
        except BaseException:
            os.close(terminal.master)
            raise
        finally:
            os.close(slave)
        with terminal:
            terminal.ok(timeout=5)
        self.assertEqual(terminal.proc.returncode, 0)

    def test_owner_lane_is_narrow_and_separate_from_previous_positive_data_job(self):
        cfg=(LAB/'hosted-managed.workflow.example').read_text()
        self.assertIn(OWNER_REF,cfg);self.assertNotIn(HOSTED_REF,cfg)
        before_vm,vm=cfg.split('  native-owner-rehearsal:\n',1)
        workflow,prepare=before_vm.split('  prepare-fixtures:\n',1)
        self.assertIn('permissions:\n  contents: read\n  actions: read\njobs:\n',workflow)
        self.assertEqual(prepare,'    permissions:\n      contents: write\n'
                         '    uses: ./.github/workflows/r4-single-host-fixtures.yml\n')
        self.assertIn('    needs: prepare-fixtures\n    permissions:\n      contents: read\n      actions: read\n',vm)
        self.assertNotIn('write',workflow+vm)
        self.assertIn('runs-on: ubuntu-26.04',cfg);self.assertIn('--same-guest-owner',cfg)
        self.assertNotIn('--same-guest-data',cfg);self.assertNotIn('--same-vm-reboot',cfg)
        self.assertEqual((TOP/'.github/workflows/r4-single-host-v1-owner-rehearsal.yml').read_text(),cfg)
        self.assertIn('branches: [codex/gf3-v20-lab-managed-qualification-1223]',cfg)
        self.assertNotIn('deploy:',cfg);self.assertNotIn('environment:',cfg)
        self.assertIn('test ! -e /opt/gf && test -c /dev/kvm',cfg)
    def test_both_owner_entrypoint_and_controller_refuse_outside_hosted_disposable_scope(self):
        g=subprocess.run([sys.executable,'-I','-S','-B',str(LAB/'hosted_owner_guest.py'),'basis'],capture_output=True,env=q.ENV,timeout=10)
        self.assertEqual(g.returncode,3)
        self.assertEqual(q.record(g.stdout.strip())['reason'],'fixed-guest-owner-command-only')
        r=subprocess.run([sys.executable,'-B',str(LAB/'hosted.py'),'--same-guest-owner','--dashboard',
               '--history','/nonexistent','--prepared','/nonexistent','--bundle','/nonexistent','--out','/nonexistent'],
               capture_output=True,env={**q.ENV,'GITHUB_REF':HOSTED_REF},timeout=10)
        self.assertEqual(r.returncode,3)
        self.assertIn(b'requires-separate-managed-lab-branch',r.stdout)
    def test_stock_denial_and_release_fences_are_not_a_hidden_route(self):
        self.assertIn(b'LAB_LEGACY_RELEASE_ENTRY_CLOSED',owner.FENCE)
        self.assertIn(b'sys.exit(3)',owner.FENCE)
        self.assertIn(b'hosted_owner_guest.py terminal',owner.WRAPPER)
        self.assertNotIn(b'--same-host-deploy',owner.WRAPPER)
        self.assertEqual(owner.STORE.as_posix(),'/var/lib/gfctl-existing-v1-owner-rehearsal-lab')
        b=(LAB/'hosted_owner_guest.py').read_text()
        self.assertIn("raise stock.Refused('LAB owns no canonical CI or release effect')",b)
        self.assertNotIn('labs=()',b)
        self.assertNotIn('remove_marker',b)

    @unittest.skipUnless(DIR,'pinned independent 9fcc stock Control source required')
    def test_same_exact_stock_lock_and_owner_transaction_on_filesystem_not_VM(self):
        import runpy
        path=Path(DIR)/'deploy/security/gf3_same_host_control.py'
        self.assertEqual(q.sha(path.read_bytes()),perm.CONTROL_SHA)
        ns=runpy.run_path(str(path))
        class Fixture(ns['Control']):
            def reviewed_tools(self):return 'd'*64,{}
        with tempfile.TemporaryDirectory(dir=TOP) as td:
            p=Path(td);state=p/'control.json';boot=p/'boot';boot.write_text(BOOT,encoding='ascii')
            ctl=Fixture(uid=os.getuid(),state=state,prepare=p/'prepare',deploy=p/'deploy',boot=boot,
                        ingress=lambda:'c'*64,workload=lambda:'b'*64,now=lambda:NOW)
            for x in (ctl.entry,ctl.prepare,ctl.deploy):x.touch(mode=0o600)
            ns['write_state'](state,{'kind':ns['SCHEMA'],'review':'d'*64,'owner':'v1','generation':0,'active':None,'requests':{}})
            plan=ctl.plan(ctl.load(),'activate-v2',RID)
            with ns['locked'](ctl.entry,os.getuid()):
                with self.assertRaisesRegex(ns['Refused'],'busy'):ctl.apply('activate-v2',RID,NOW,ns['digest'](plan))
                self.assertEqual(ctl.load()['owner'],'v1')
            self.assertTrue(ctl.apply('activate-v2',RID,NOW,ns['digest'](plan))[0])
            self.assertFalse(ctl.apply('activate-v2',RID,NOW,ns['digest'](plan))[0])
            self.assertEqual((ctl.load()['owner'],ctl.load()['generation']),('v2',1))
            old=ctl.plan(ctl.load(),'return-v1','2'*32)
            boot.write_text(STALE,encoding='ascii')
            with self.assertRaisesRegex(ns['Refused'],'exact same-host plan'):ctl.apply('return-v1','2'*32,NOW,ns['digest'](old))
            self.assertEqual(ctl.load()['owner'],'v2')
            fresh=ctl.plan(ctl.load(),'return-v1','3'*32)
            self.assertTrue(ctl.apply('return-v1','3'*32,NOW,ns['digest'](fresh))[0])
            self.assertEqual((ctl.load()['owner'],ctl.load()['generation']),('v1',2))
            with ns['locked'](ctl.entry,os.getuid()) as fd:
                with self.assertRaisesRegex(ns['Refused'],'different owner, generation or boot'):ctl.verify_v1_fd(fd,BOOT+':0')

@unittest.skipUnless(DIR and os.getenv('GFCTL_TEST_SYNTHETIC_GOLDEN'),'exact stock Backup and reviewed synthetic input needed')
class BackupUnderExactControl(unittest.TestCase):
    def setUp(self):
        import json
        import sqlite3
        import zipfile
        import hashlib
        from datetime import datetime,timezone,timedelta
        product=Path(DIR).resolve(strict=True)
        sys.path[:0]=[str(product/'tools/gfctl'),str(product/'deploy/security/tests')]
        import test_gf3_same_host_backup as bak
        from gfctl.adapters import single_host_backup as impl
        self.impl=impl
        self.case=case=bak.Backup();case.setUp();self.addCleanup(case.doCleanups);case.now=int(__import__('time').time());case.init()
        live=case.root/'exact-reviewed-synthetic-GF3';live.mkdir(mode=0o700)
        case.src=live/'SQLite.db'
        seed=Path(os.environ['GFCTL_TEST_SYNTHETIC_GOLDEN'])
        self.assertEqual(hashlib.sha256(seed.read_bytes()).hexdigest(),'62169273c9d0400c0f8a64f67ac5781c9b8facadcab3b3b28a0ee0e62d1fefae')
        key='aabbccddeeff00112233445566778899'
        with zipfile.ZipFile(seed) as z:
            case.src.write_bytes(z.read('employee-hero/prefixes/prefix-1.db'))
            media=z.read('employee-hero/communication-gifs/'+key+'.gif')
        gifs=live/'communication-gifs';gifs.mkdir();(gifs/(key+'.gif')).write_bytes(media);(gifs/('d'*32+'.gif')).write_bytes(media)
        db=sqlite3.connect(case.src);self.addCleanup(db.close)
        self.assertEqual(db.execute('PRAGMA journal_mode=WAL').fetchone()[0],'wal');db.execute('PRAGMA wal_autocheckpoint=0')
        at=datetime.now(timezone.utc);now=at.isoformat();due=(at+timedelta(days=1)).isoformat()
        mg=db.execute('INSERT INTO manager_account(language,username,display_name,password_hash,is_system,password_updated_at_utc,created_at_utc,updated_at_utc) VALUES (?,?,?,?,?,?,?,?)',
            ('en','only-in-LAB','Synthetic reviewed manager','!',0,now,now,now)).lastrowid
        db.execute('INSERT INTO communication_message(title,body,deadline_at_utc,created_at_utc,created_by_manager_id,created_by_manager_name,visible_from_utc,gif_attachment_json) VALUES (?,?,?,?,?,?,?,?)',
            ('Synthetic-only marker','Committed WAL row',due,now,mg,'Synthetic reviewed manager',now,json.dumps({'Key':key,'Size':len(media)})))
        db.commit()
        self.assertGreater(case.src.with_name('SQLite.db-wal').stat().st_size,0)
        self.before=owner.independent.basis(live)
        case.identity.update(volume=self.before['volume'],db_inode=self.before['db_inode'],
            ef_ids_sha256=q.sha(q.canon([r[0] for r in self.before['content']['ef']])))
        self.view={'data_sha256':q.sha(q.canon(self.before)),'media_count':2,'release':case.identity['release']}
        self.g={'request':RID,'expires':case.now+75}
        self.signals=({}, {}, {}, [])
    def simulate(self,keyboard):
        # The transport/admission and identity projections are controlled component
        # inputs. The stock Control, irreversible file publication, crypto hashes,
        # exact historical SQLite and independent manifest readbacks are genuine.
        case=self.case
        with patch.object(owner,'STORE',case.control.state.parent), patch.object(owner.q,'admission',return_value=self.signals), \
             patch.object(owner,'backup_identity',return_value=(case.identity,case.src)),patch.object(owner,'side',return_value=self.view), \
             patch('builtins.input',return_value=keyboard),patch('builtins.print'):
            return owner.backup_at_terminal(case.control,self.g,*self.signals,self.view)
    def test_confirmed_90_ef_backup_captures_wal_and_both_gifs_reopened_independently_twice(self):
        case=self.case
        extra=self.simulate('BACKUP')
        self.assertEqual((extra['ef_count'],extra['media_count'],extra['referenced_gifs'],extra['foreign_key_errors']),(90,2,1,0))
        state=case.control.load();self.assertIsNone(state['active'])
        r=state['requests'][RID];self.assertEqual(r['result_sha256'],extra['manifest_sha256'])
        def fixture_root_read(path,cap):
            # The disposable component namespace runs as the current UID, not
            # the real guest's root. Still verify the actual fixture inode and mode.
            self.assertEqual(path.parent,case.control.state.parent)
            return owner.independent.fileinfo(path,cap,private=True,body=True)[1]
        with patch.object(owner,'STORE',case.control.state.parent),patch.object(owner,'installed_runtime',return_value=contextlib.nullcontext()), \
             patch.object(owner.q,'read',side_effect=fixture_root_read),patch.object(owner,'backup_identity',return_value=(case.identity,case.src)), \
             patch.object(owner,'side',return_value=self.view):
            first=owner.v2_backup_readback(case.control,{},self.g['request'])
            self.assertTrue(first['data_reopened'] and first['ledger_reopened'])
            case.control.boot.write_text(STALE,encoding='ascii')
            self.assertEqual(owner.v2_backup_readback(case.control,{},self.g['request']),first)
            self.assertEqual(case.control.load(),state)
    def test_cancel_does_not_create_backup_or_consume_the_control_ledger(self):
        state=self.case.control.load()
        self.assertIsNone(self.simulate('no'))
        self.assertEqual(self.case.control.load(),state)
        shelf=self.case.control.state.parent/'managed-local-backups'
        self.assertFalse(shelf.exists())
    def test_expired_same_guest_arm_never_reaches_stock_capture(self):
        self.g['expires']=0;state=self.case.control.load()
        with self.assertRaisesRegex(ValueError,'approval-expired-or-replaced'):self.simulate('BACKUP')
        self.assertEqual(self.case.control.load(),state)

if __name__=='__main__':unittest.main()
