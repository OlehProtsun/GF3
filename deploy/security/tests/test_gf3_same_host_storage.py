"""Private tmpfs test: real state, locks, controlled signed OCI inputs, SQLite/GIF and one actual unlink."""
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

if sys.platform=="linux":
    import test_gf3_same_host_control as base
    PATH=Path(__file__).resolve().parents[3]/"tools/gfctl"
    sys.path[0:0]=[str(PATH),str(PATH/"tests")]
    from gfctl.adapters import single_host_storage as ctl, single_host_storage_images as si, same_host_cache_cleanup as c
    from gfctl.adapters.existing_backup import ExistingBackup
    from gfctl.contracts import canonical
    from gfctl.core.locks import ORDER
    from gfctl.core.storage_objects import Catalog
    import test_existing_backup as existing
    import test_single_host_storage_images as image_fixture


def _wait_child(pid, deadline):
    # The PTY's last slave descriptor may already be closed while the
    # child is still in do_exit. EIO/EOF is not the process exit status.
    while True:
        done, status = os.waitpid(pid, os.WNOHANG)
        if done:
            return status
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            os.kill(pid, 9); os.waitpid(pid, 0)
            raise AssertionError("PTY did not complete before its deadline")
        time.sleep(min(.005, remaining))


@unittest.skipUnless(sys.platform=="linux" and os.geteuid()>0 and Path("/dev/shm").is_dir(),"unprivileged isolated native tmpfs")
class One(unittest.TestCase):
    def setUp(self):
        ctrl=base.ControlTest("test_owner_switch_is_atomic_idempotent_and_does_not_touch_workload_or_v1")
        ctrl.setUp(); self.addCleanup(ctrl.doCleanups)
        ctrl.control.ingress=lambda:"b"*64
        ctrl.now=int(time.time())
        ctrl.enter_v2(); self.control=ctrl.control; self.ctx=ctrl
        # The real cache worker uses the live wall clock; avoid a frozen outer clock
        # disagreeing with a fresh inner issue second after slow fixture setup.
        self.control.now=time.time
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory(dir="/dev/shm",prefix="gfctl-cache-fixture-")))
        locks=self.root/"locks"; locks.mkdir(0o700)
        for k in ORDER:(locks/(k+".lock")).touch(mode=0o600)
        self.catalog=Catalog(self.root)
        objbytes=(b"candidate cache payload only\n"*4096)
        self.stale=self.catalog.publish("a"*32,[objbytes]*96,ttl=0)
        self.scan="b"*32
        self.current=self.catalog.publish(self.scan,[b"current protected scan"])
        self.case=existing.Existing("test_exact_v1_review_and_persistent_no_writer_copy")
        self.case.setUp();self.addCleanup(self.case.doCleanups)
        manifest=self.case.snap/"backup-manifest.json"
        m=json.loads(manifest.read_bytes())
        m["createdAtUtc"]=datetime.now(timezone.utc).isoformat().replace("+00:00","Z")
        manifest.write_bytes(canonical(m))
        self.img=image_fixture.SignedImages("test_two_different_store_contracts_real_signatures_and_platforms")
        self.img.setUp(); self.addCleanup(self.img.doCleanups)
        self.bind=c.RegisteredCache(self.root,c.anchor(self.root),"a"*64,base.BOOT,"b"*32,os.geteuid(),1,"c"*64,"synthetic-only")
        self.img.doc.update(machine=self.bind.machine,instance=self.bind.instance,admission_sha256=self.bind.admission_sha256,
                            control_review=self.control.load()["review"],issued=ctrl.now-10,expires=ctrl.now+180)
        self.img.seal()
        self.backup=ExistingBackup(lambda:replace(self.case.binding,machine_sha256=self.bind.machine))
        self.outputs={}
        self.side=self.catalog.objects/"outside-provenance"
        self.side.write_bytes(b"untouchable"); self.side.chmod(0o600)
        self.sentinels=[self.side,self.catalog.objects/self.current,self.case.snap/"SQLite.db",
                        self.case.snap/"backup-manifest.json",*list((self.case.snap/"communication-gifs").iterdir()),
                        *self.ctx.paths.values()]
        self.before=self.fingerprint()

    def fingerprint(self):
        return [(p.stat().st_ino,hashlib.sha256(p.read_bytes()).hexdigest()) for p in self.sentinels]

    def parts(self,ctrl,fds,lease):
        def read(b,work):
            return si._read(ctrl,b,work,blob=lambda name,limit:self.img.files[name],
               verify=lambda raw:si._signed_bytes(raw,self.img.keys,self.img.signature,si.NS,si.PRINCIPAL),
               release=lambda _c:tuple(self.img.resolved),projection=lambda ref:self.img.local[ref],lease=lease)
        protected=c.StockProtection(ctrl,self.backup,c.VerifiedImageReader(read),lease)
        return c.CacheCleanup(registered=lambda:self.bind,host_locks=lambda:ctl._held(ctrl,fds),observe=protected,synthetic=True)

    def plan(self):
        return ctl.plan(self.control,self.scan,self.stale,parts=self.parts)

    def apply(self,r):
        return ctl.apply(self.control,r,"CLEAN "+self.stale,parts=self.parts)

    def test_end_to_end_tmpfs_single_inode_unlinked_and_protected_bytes_unchanged(self):
        initial=self.control.load()
        review=self.plan()
        self.assertEqual(self.control.load(),initial)
        r=self.apply(review)
        self.assertEqual(r["state"],"complete")
        self.assertFalse(r["replay_allowed"])
        self.assertGreater(r["estimated_bytes"],8<<20)
        self.assertGreater(r["free_bytes_delta"],8<<20)
        self.assertFalse((self.catalog.objects/self.stale).exists())
        self.assertEqual(self.fingerprint(),self.before)
        self.assertEqual(self.control.load()["active"],None)
        self.assertEqual(self.control.load()["requests"][r["request"]]["status"],"cache-completed")
        self.assertEqual(self.apply(review),r)
        check=ctl.inspect_request(self.control,r["request"],parts=self.parts)
        self.assertEqual(check["state"],"complete");self.assertFalse(check["control_pending"])
        self.outputs={k:r[k] for k in ("estimated_bytes","free_bytes_delta","free_inodes_delta")}
        # Opt-in test runner captures numbers in the process result, never writes production paths.

    def test_unqualified_image_old_generation_and_wrong_confirmation_do_not_claim(self):
        r=self.plan(); req=r["control"]["request"]
        with self.assertRaises((ValueError,RuntimeError)):
            ctl.apply(self.control,r,"CLEAN all",parts=self.parts)
        self.img.local[self.img.resolved[0][1]][6]=[]
        with self.assertRaises((ValueError,RuntimeError)):
            self.apply(r)
        self.assertNotIn(req,self.control.load()["requests"])
        self.assertTrue((self.catalog.objects/self.stale).is_file());self.assertEqual(self.fingerprint(),self.before)

    def test_ssh_loss_after_terminal_inner_receipt_is_reconciled_without_another_unlink(self):
        r=self.plan(); req=r["control"]["request"]
        with patch.object(self.control,"storage_finish",side_effect=OSError("lost SSH")):
            with self.assertRaises(OSError): self.apply(r)
        self.assertEqual(self.control.load()["active"],req)
        with self.assertRaises((ValueError,RuntimeError)): self.apply(r)
        self.assertTrue(ctl.inspect_request(self.control,req,parts=self.parts)["control_pending"])
        with patch.object(Catalog,"remove_one",side_effect=AssertionError("not a second delete")):
            end=ctl.inspect_request(self.control,req,reconcile=True,parts=self.parts)
        self.assertFalse(end["control_pending"])
        self.assertEqual(end["state"],"complete")
        self.assertEqual(self.fingerprint(),self.before)

    def test_missing_latest_v1_members_and_retained_images_have_distinct_refusal(self):
        with patch.object(self.backup,"candidates",return_value={"state":"empty","snapshots":[]}):
            with self.assertRaises(c.EvidenceUnavailable) as missing:self.plan()
            self.assertEqual(missing.exception.reason_code,"sealed-backup-members")
        self.img.local[self.img.resolved[0][1]][6]=[]
        with self.assertRaises(c.EvidenceUnavailable) as missing:self.plan()
        self.assertEqual(missing.exception.reason_code,"signed-local-images")
        self.assertEqual(self.fingerprint(),self.before)
        self.assertTrue((self.catalog.objects/self.stale).is_file())
        self.assertIsNone(self.control.load()["active"])

    def test_ingress_drift_stops_unlink_and_prevents_reuse(self):
        r=self.plan(); req=r["control"]["request"]
        self.control.ingress=lambda:"c"*64
        with self.assertRaises((ValueError,RuntimeError)):
            self.apply(r)
        self.assertNotIn(req,self.control.load()["requests"]); self.assertTrue((self.catalog.objects/self.stale).is_file())
        self.control.ingress=lambda:"b"*64
        self.apply(r)
        def revoked(): raise RuntimeError("cold ingress is revoked")
        self.control.ingress=revoked
        self.assertEqual(ctl.inspect_request(self.control,req,parts=self.parts)["state"],"complete")

    def test_storage_tty_menu_requires_exact_selected_object_and_confirmation(self):
        import errno,pty,select
        from gfctl.tui import single_host_ops as ui
        from gfctl.adapters import single_host_backup as backup
        sys.stdout.flush();sys.stderr.flush()
        pid,master=pty.fork()
        if pid==0:
            try:
                native_plan,native_apply=ctl.plan,ctl.apply
                with patch.object(backup,"open_controller",return_value=self.control), \
                     patch.object(ctl,"view",side_effect=lambda _c:{"items":self.catalog.inspect(),"scan":self.scan}), \
                     patch.object(ctl,"plan",side_effect=lambda c,s,k:native_plan(c,s,k,parts=self.parts)), \
                     patch.object(ctl,"apply",side_effect=lambda c,r,t:native_apply(c,r,t,parts=self.parts)):
                    rc=ui.run_storage()
                sys.stdout.flush();sys.stderr.flush();os._exit(rc)
            except BaseException:os._exit(5)
        steps=[("Дія або Enter для виходу: ",b"C\n"),("одного кандидата (Enter скасовує): ",(self.stale+"\n").encode()),
               ("цей кеш; Enter скасовує: ",b"CLEAN\n")]
        buf=b"";status=None
        try:
            end=time.monotonic()+15
            while time.monotonic()<end:
                if select.select([master],[],[],0.1)[0]:
                    try:chunk=os.read(master,65536)
                    except OSError as exc:
                        if exc.errno==errno.EIO:break
                        raise
                    if not chunk:break
                    buf+=chunk
                if steps and steps[0][0].encode() in buf:
                    _,response=steps.pop(0);os.write(master,response)
            status=_wait_child(pid,end)
        finally:os.close(master)
        self.assertFalse(steps)
        self.assertEqual(os.waitstatus_to_exitcode(status),0,buf.decode(errors="replace")[-450:])
        self.assertIn("Видалено один кеш".encode(),buf)
        self.assertFalse((self.catalog.objects/self.stale).exists())
        self.assertEqual(self.fingerprint(),self.before)

@unittest.skipUnless(sys.platform=="linux", "Linux PTY")
class ProcessExit(unittest.TestCase):
    def test_terminal_eof_precedes_child_exit_and_does_not_hide_nonzero_status(self):
        import errno,pty,select
        # Simulate the real kernel ordering deterministically. Keep the child
        # alive until the parent has observed EOF and a non-waitable PID.
        read_release,write_release=os.pipe()
        pid,master=pty.fork()
        if pid==0:
            os.close(write_release)
            for fd in (0,1,2): os.close(fd)
            if os.read(read_release,1)==b"!":os._exit(7)
            os._exit(8)
        os.close(read_release)
        deadline=time.monotonic()+3
        try:
            self.assertTrue(select.select([master],[],[],max(0,deadline-time.monotonic()))[0])
            try:self.assertEqual(os.read(master,128),b"")
            except OSError as exc:self.assertEqual(exc.errno,errno.EIO)
            self.assertEqual(os.waitpid(pid,os.WNOHANG)[0],0)
            os.write(write_release,b"!")
            self.assertEqual(os.waitstatus_to_exitcode(_wait_child(pid,deadline)),7)
            pid=None
        finally:
            os.close(write_release);os.close(master)
            if pid is not None:
                try:os.kill(pid,9);os.waitpid(pid,0)
                except (ChildProcessError,ProcessLookupError):pass
