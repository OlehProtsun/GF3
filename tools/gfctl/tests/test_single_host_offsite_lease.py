"""Exercise the actual fixed worker and P4's real flock. No TLS/SSH, pytest fixture credentials or site admission are manufactured here."""
from contextlib import contextmanager, ExitStack, redirect_stdout, redirect_stderr
import fcntl
import hashlib
import json
import io
import os
from pathlib import Path
import sys
import tempfile
from types import ModuleType,SimpleNamespace
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[3];OP=ROOT/'tools/gfctl-operator'

def load(p):
    m=ModuleType('_qualified_'+p.name);m.__file__=str(p);exec(compile(p.read_bytes(),m.__file__,'exec',dont_inherit=True),m.__dict__);return m

class LeasedTick(unittest.TestCase):
    def setUp(self):
        self.worker=load(OP/'offsite-run');self.stock=load(OP/'gfctl')
        self.stack=ExitStack();self.addCleanup(self.stack.close)
        self.base=Path(self.stack.enter_context(tempfile.TemporaryDirectory()));self.stock.LIVE=self.base
        # Non-root fixture exercises the exact flock function; permissions/signatures are checked by the separate native fixture.
        self.stock.protected_dir=lambda p: None
        self.stock.checked_command=lambda:True;self.stock.read=lambda *a:b'checked'
        self.slot=self.base/'slot';self.slot.mkdir();self.lib=self.slot/'lib';self.lib.mkdir()
        self.keys=('lib/gfctl/adapters/offsite_enrolled.py','lib/gfctl/adapters/operator_mail.py')
        self.stock.active_binding=lambda raw:(b'signed-generation',{},(self.slot,{'library_hashes':dict.fromkeys(self.keys,'a'*64)}))
        self.stock.verified_runtime=lambda slot,meta:self.lib
    def exclusive(self,deny):
        fd=os.open(self.base,os.O_RDONLY|os.O_DIRECTORY)
        try:
            if deny:
                with self.assertRaises(BlockingIOError):fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            else:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        finally:os.close(fd)
    def test_supply_chain_uses_exact_tracked_pins(self):
        unit=(ROOT/'tools/gfctl/controller-systemd/gfctl-v2-offsite.service').read_text()
        self.assertIn(hashlib.sha256((OP/'offsite-run').read_bytes()).hexdigest(),unit)
        self.assertEqual(self.worker.PIN,hashlib.sha256((OP/'gfctl').read_bytes()).hexdigest())
    def test_real_exclusive_lease_blocks_worker_before_any_dispatch(self):
        fd=os.open(self.base,os.O_DIRECTORY|os.O_RDONLY)
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            self.stock.active_binding=lambda raw:self.fail('evaluated generation during update')
            with self.assertRaises(BlockingIOError):self.worker.run_verified(self.stock,b'checked')
        finally:os.close(fd)
    def test_actual_backup_and_mail_sequence_hold_same_shared_directory_lease(self):
        import gfctl.adapters as package
        cfg=self.base/'config';cfg.mkdir();(cfg/'enrollment.json').touch()
        actions=[]
        def backup(current):current();self.exclusive(True);actions.append('backup');return 3
        def mail():self.exclusive(True);actions.append('mail');raise ValueError('synthetic unavailable')
        with patch.object(package,'offsite_enrolled',SimpleNamespace(__file__=self.slot/self.keys[0],CFG=cfg,main=backup),create=True),\
             patch.object(package,'operator_mail',SimpleNamespace(__file__=self.slot/self.keys[1],scheduled_tick=mail),create=True),\
             redirect_stderr(io.StringIO()):
            self.assertEqual(self.worker.run_verified(self.stock,b'checked'),3)
        self.assertEqual(actions,['backup','mail']);self.exclusive(False);self.assertNotIn(str(self.lib),sys.path)
    def test_changed_admission_or_removed_runtime_fails_before_action(self):
        binding=self.stock.active_binding(b'checked');self.worker.dispatch=lambda *a:self.fail('ran unverified view')
        for responses in ([binding,(b'another',*binding[1:])], [(binding[0],{},(self.slot,{'library_hashes':{}}))]):
            it=iter(responses);self.stock.active_binding=lambda _raw:next(it)
            with self.assertRaises(ValueError):self.worker.run_verified(self.stock,b'checked')
            self.exclusive(False)
    def test_changed_view_after_backup_prevents_mail_no_write_fallback(self):
        import gfctl.adapters as package
        cfg=self.base/'config';cfg.mkdir();(cfg/'enrollment.json').touch();active=self.stock.active_binding
        def backup(current):current();self.stock.active_binding=lambda raw:(b'changed',*active(raw)[1:]);return 0
        with patch.object(package,'offsite_enrolled',SimpleNamespace(__file__=self.slot/self.keys[0],CFG=cfg,main=backup),create=True),\
             patch.object(package,'operator_mail',SimpleNamespace(__file__=self.slot/self.keys[1],scheduled_tick=lambda:self.fail('stale mail')),create=True):
            with self.assertRaises(ValueError):self.worker.run_verified(self.stock,b'checked')
        self.exclusive(False);self.assertNotIn(str(self.lib),sys.path)

    def test_exact_p4_pending_validator_is_not_bypassed_by_offsite_worker(self):
        # Use the actual P4 active_binding and receipts_complete, but fixture admission,
        # slot verification and filesystem permission checks. Exercise real names/hashes.
        self.stock=load(OP/'gfctl');self.stock.LIVE=self.base;self.stock.protected_dir=lambda p:None
        request='1'*32;body=json.dumps({'request_id':request,'before':None},sort_keys=True).encode()
        gid=hashlib.sha256(body).hexdigest();gen=self.base/('gen-'+gid);gen.mkdir()
        (gen/'plan.json').write_bytes(body);(self.base/'current').symlink_to(gen.name)
        (self.base/('claim-'+request+'.json')).write_text(json.dumps({'request_id':request,'generation':gen.name,'plan_sha256':gid}))
        self.slot.rename(self.base/('slot-'+'a'*64));self.slot=self.base/('slot-'+'a'*64);self.lib=self.slot/'lib'
        self.stock.checked_command=lambda:True
        self.stock.read=lambda p,*args:p.read_bytes() if p.is_relative_to(self.base) else b'checked'
        self.stock.admission=lambda raw,sig,entry:{'generation_sha256':gid}
        self.stock.selection=lambda d:(self.slot,{'library_hashes':dict.fromkeys(self.keys,'a'*64)})
        self.stock.verified_runtime=lambda slot,meta:self.lib
        checks=[];self.worker.dispatch=lambda slot,keys,current:checks.append('verified') or 0
        self.assertEqual(self.worker.run_verified(self.stock,b'checked'),0)
        self.assertEqual(checks,['verified'])
        (self.base/('claim-'+'2'*32+'.json')).write_bytes(b'{}')
        with self.assertRaises(ValueError):self.worker.run_verified(self.stock,b'checked')
        self.assertEqual(checks,['verified']);self.exclusive(False)
        # A read-only diagnostic may still report that view; the timer never chooses this option.
        self.assertEqual(self.stock.active_binding(b'checked',read_only=True)[1],{'generation_sha256':gid})
