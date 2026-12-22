"""Real SQLite/WAL, full media, generic-fence negatives and durable readback; never touches a host service."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import unittest
from unittest.mock import patch

import test_gf3_same_host_control as base
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools/gfctl"))
from gfctl.adapters import single_host_backup as b
from gfctl.core import backup_fs as fs


@unittest.skipUnless(sys.platform == "linux", "requires actual native locks and atomic no-replace")
class Backup(unittest.TestCase):
    setUp = base.ControlTest.setUp
    write_private = staticmethod(base.ControlTest.write_private)
    plan_switch = base.ControlTest.plan
    switch = base.ControlTest.switch

    def init(self, *, activate=True):
        self.control.ingress=lambda: "b"*64  # Private fixture, no CLI or installed override
        self.src = self.root / "volume" / "SQLite.db"
        self.src.parent.mkdir(mode=0o700)
        self.live = sqlite3.connect(self.src)
        self.addCleanup(self.live.close)
        self.live.execute("PRAGMA journal_mode=WAL")
        self.live.execute("PRAGMA wal_autocheckpoint=0")
        self.live.executescript('CREATE TABLE "__EFMigrationsHistory" (MigrationId TEXT PRIMARY KEY, ProductVersion TEXT);'
                                'CREATE TABLE records (token TEXT);'
                                'CREATE TABLE communication_message (gif_attachment_json TEXT);')
        self.mid = "20261222000000_Change"
        self.live.execute('INSERT INTO "__EFMigrationsHistory" VALUES (?,?)', (self.mid, "10.0.0"))
        self.live.execute("INSERT INTO records VALUES('committed-wal-row')")
        self.media = self.src.parent / "communication-gifs"
        self.media.mkdir(mode=0o700)
        self.gif = "1" * 32 + ".gif"
        self.spare = "2" * 32 + ".gif"
        self.payload = bytes.fromhex("47494638396101000100800000000000ffffff21f90401000000002c00000000010001000002024401003b")
        for n in (self.gif, self.spare):
            (self.media / n).write_bytes(self.payload)
        self.live.execute("INSERT INTO communication_message VALUES (?)",
                          (json.dumps({"key":self.gif[:-4],"size":len(self.payload)}),))
        self.live.commit()
        self.assertGreater(self.src.with_name("SQLite.db-wal").stat().st_size, 0)
        self.files_before = {n:self.paths[n].read_bytes() for n in self.paths}
        self.protected = self.root / "existing-v1-auto-backup"
        self.protected.write_bytes(b"untouched-v1-hourly-copy")
        self.identity = {"release":"e"*40,"workload_sha256":"a"*64,"app_container":"f"*64,
                         "ef_ids_sha256":b.digest([self.mid]),"volume":{"mount_device":3,"mount_inode":22},
                         "db_inode":b._node(self.src.stat()),"shelf_parent":b._node(self.root.stat())}
        if activate:
            self.switch(self.plan_switch("activate-v2", 1))

    def read(self, _):
        return dict(self.identity), self.src

    def review(self):
        return b.plan(self.control, read=self.read)

    def perform(self, r):
        return b.apply(self.control, r, "BACKUP " + r["plan"]["request"], read=self.read)

    def test_wal_referenced_and_unreferenced_media_verified_unpublished_v1_unchanged(self):
        self.init()
        r = self.review()
        self.assertFalse((self.root / b.DEST).exists(), "review must not create even the shelf")
        out = self.perform(r)
        self.assertFalse(out["replayed_readback"])
        self.assertEqual((out["ef_count"], out["media_count"]), (1, 2))
        where = self.root / b.DEST / out["point"]
        self.assertEqual(set(x.name for x in where.iterdir()), {"SQLite.db","communication-gifs",b.MANIFEST})
        with closing(sqlite3.connect((where/"SQLite.db").as_uri()+"?mode=ro&immutable=1", uri=True)) as restored:
            self.assertEqual(restored.execute("SELECT token FROM records").fetchall(), [("committed-wal-row",)])
            self.assertEqual(restored.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
            self.assertEqual(restored.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual((where/"communication-gifs"/self.spare).read_bytes(), self.payload)
        self.assertTrue(self.perform(r)["replayed_readback"])
        self.assertEqual(len(list((self.root/b.DEST).iterdir())),1)
        self.assertEqual(self.control.load()["active"],None)
        self.assertEqual(self.control.load()["requests"][r["plan"]["request"]]["result_sha256"],out["manifest_sha256"])
        self.assertEqual(self.protected.read_bytes(),b"untouched-v1-hourly-copy")
        self.assertEqual(self.files_before,{n:self.paths[n].read_bytes() for n in self.paths})
        (where/"communication-gifs"/self.spare).write_bytes(b"changed")
        with self.assertRaises((ValueError, OSError)):
            self.perform(r)  # readback must catch corruption, not silently generate a substitute

    def test_v1_busy_old_generation_and_mistyped_confirmation_have_zero_effect(self):
        self.init(activate=False)
        with self.assertRaises(ValueError):
            self.review()
        self.switch(self.plan_switch("activate-v2",1))
        r = self.review()
        with self.assertRaises(ValueError):
            b.apply(self.control, r, "BACKUP", read=self.read)
        with base.c.locked(self.legacy_prepare, self.uid):
            with self.assertRaises(ValueError):
                self.perform(r)
        self.switch(self.plan_switch("return-v1",2))
        self.switch(self.plan_switch("activate-v2",3))
        with self.assertRaises(ValueError):
            self.perform(r)
        self.assertNotIn(r["plan"]["request"],self.control.load()["requests"])
        self.assertFalse((self.root/b.DEST).exists())

    def test_ef_or_missing_media_cannot_be_a_success_or_let_legacy_finish_backup(self):
        self.init()
        (self.media/self.gif).unlink()
        r = self.review()
        with self.assertRaises(ValueError):
            self.perform(r)
        req = r["plan"]["request"]
        self.assertEqual(self.control.load()["active"],req)
        self.assertFalse((self.root/b.DEST/("local-"+req)).exists())
        with self.control.app_locks() as (_, dfd):
            with self.assertRaises(ValueError):
                self.control.finish(req,dfd,success=True)
        with self.assertRaises(ValueError):
            self.plan_switch("return-v1",5)
        with self.assertRaises(ValueError):
            self.perform(r)

    def test_changed_boot_and_low_disk_refused_before_any_effect(self):
        self.init()
        r = self.review()
        with patch.object(b,"_capacity",return_value=1):
            with self.assertRaises(ValueError):
                self.perform(r)
        self.boot.write_text("33333333-3333-3333-3333-333333333333\n")
        with self.assertRaises(ValueError):
            self.perform(r)
        self.assertIsNone(self.control.load()["active"])
        self.assertFalse((self.root/b.DEST).exists())

    def test_ambiguous_after_publication_never_automatically_repeats(self):
        self.init()
        r=self.review()
        with patch.object(self.control,"backup_finish",side_effect=OSError("lost response")):
            with self.assertRaises(OSError):
                self.perform(r)
        with self.assertRaises(ValueError):
            self.perform(r)
        self.assertEqual(len(list((self.root/b.DEST).iterdir())),1)
        self.assertEqual(self.control.load()["active"],r["plan"]["request"])

    def test_published_after_ssh_loss_readback_and_reboot_reconcile_does_not_rerun(self):
        self.init()
        r=self.review()
        req=r["plan"]["request"]
        with patch.object(self.control,"backup_finish",side_effect=OSError("lost response")):
            with self.assertRaises(OSError):
                self.perform(r)
        self.boot.write_text("33333333-3333-3333-3333-333333333333\n")
        with patch.object(b,"_point",side_effect=AssertionError("must never capture again")):
            self.assertEqual(b.inspect_request(self.control,req)["status"], "verified-pending")
            self.assertEqual(self.control.load()["active"], req)
            self.assertEqual(b.inspect_request(self.control,req,reconcile=True)["status"],"verified")
            self.assertEqual(b.inspect_request(self.control,req)["status"],"verified")
        self.assertIsNone(self.control.load()["active"])
        self.assertEqual(len(list((self.root/b.DEST).iterdir())),1)
        self.switch(self.plan_switch("return-v1",3))
        self.assertEqual(self.control.load()["owner"],"v1")

    def test_wal_snapshot_racing_same_length_media_replacement_is_never_published(self):
        self.init()
        r=self.review()
        req=r["plan"]["request"]
        real=b.data._inspect
        def race(connection):
            rows=real(connection)
            change=self.media/"tmp"
            change.write_bytes(bytes(reversed(self.payload)))  # same length, different inode and bytes
            os.replace(change,self.media/self.gif)
            return rows
        with patch.object(b.data,"_inspect",side_effect=race):
            with self.assertRaisesRegex(ValueError,"changed during database snapshot"):
                self.perform(r)
        self.assertEqual(b.inspect_request(self.control,req)["status"],"not-published-pending")
        self.assertEqual(self.control.load()["active"],req)
        with patch.object(b,"_point",side_effect=AssertionError("not a retry")):
            self.assertEqual(b.inspect_request(self.control,req,reconcile=True)["status"],"never-published")
        self.assertIsNone(self.control.load()["active"])
        self.assertFalse((self.root/b.DEST/("local-"+req)).exists())
        self.assertEqual(b.inspect_request(self.control,"1"*32)["status"],"not-admitted")

    def test_late_unreferenced_media_changes_fail_last_guard_without_publishing(self):
        self.init()
        r=self.review()
        calls=0
        def late(ctrl):
            nonlocal calls
            calls+=1
            if calls == 2:  # After copying, just before atomic publish.
                (self.media/self.spare).write_bytes(bytes(reversed(self.payload)))
            return self.read(ctrl)
        with self.assertRaisesRegex(ValueError,"media inventory changed"):
            b.apply(self.control,r,"BACKUP "+r["plan"]["request"],read=late)
        self.assertFalse((self.root/b.DEST/("local-"+r["plan"]["request"])).exists())

    def test_wrong_ef_history_is_unresolved_and_no_final_point(self):
        self.init()
        self.identity["ef_ids_sha256"]=b.digest(["20261222000001_NotApplied"])
        r=self.review()
        with self.assertRaises(ValueError):
            self.perform(r)
        self.assertEqual(b.inspect_request(self.control,r["plan"]["request"])["status"],"not-published-pending")

    def test_visible_corrupt_point_and_replaced_shelf_must_not_release_lease(self):
        self.init()
        r=self.review(); req=r["plan"]["request"]
        with patch.object(self.control,"backup_finish",side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                self.perform(r)
        shelf=self.root/b.DEST
        (shelf/("local-"+req)/"communication-gifs"/self.spare).write_bytes(b"corrupt")
        with self.assertRaises(ValueError):
            b.inspect_request(self.control,req,reconcile=True)
        self.assertEqual(self.control.load()["active"],req)
        shelf.rename(self.root/"saved-shelf")
        shelf.mkdir(mode=0o700)
        with self.assertRaises(ValueError):
            b.inspect_request(self.control,req,reconcile=True)
        self.assertEqual(self.control.load()["active"],req)

    def test_operator_backup_dialog_on_real_posix_pty_uses_same_adaptor(self):
        import errno, pty, select, time
        from gfctl.tui import single_host_ops as ui
        self.init()
        pid, master = pty.fork()
        if pid == 0:
            try:
                native_plan, native_apply = b.plan, b.apply
                with patch.object(b,"open_controller",return_value=self.control), \
                     patch.object(b,"plan",side_effect=lambda c:native_plan(c,read=self.read)), \
                     patch.object(b,"apply",side_effect=lambda c,r,t:native_apply(c,r,t,read=self.read)):
                    rc = ui.run_backup()
                sys.stdout.flush()
                sys.stderr.flush()
                os._exit(rc)
            except BaseException:
                os._exit(5)
        buf=b""; sent=False; status=None
        try:
            end=time.monotonic()+10
            while time.monotonic()<end:
                if select.select([master],[],[],0.1)[0]:
                    try:
                        chunk=os.read(master,65536)
                    except OSError as exc:
                        if exc.errno==errno.EIO: break
                        raise
                    if not chunk: break
                    buf+=chunk
                if not sent and "для скасування: ".encode() in buf:
                    os.write(master,b"BACKUP\n"); sent=True
            done,status = os.waitpid(pid,os.WNOHANG)
            if not done:
                os.kill(pid,9); os.waitpid(pid,0)
                self.fail("SSH-style PTY dialog did not finish")
        finally:
            os.close(master)
        self.assertTrue(sent)
        self.assertEqual(os.waitstatus_to_exitcode(status),0,buf.decode(errors="replace")[-450:])
        self.assertIn("Готову копію повторно відкрито".encode(),buf)
        self.assertEqual(sum(r["status"]=="backup-completed" for r in self.control.load()["requests"].values()),1)


    def test_ingress_drift_denies_new_effect_but_not_completed_receipt(self):
        self.init()
        r=self.review()
        self.control.ingress=lambda:"c"*64
        with self.assertRaises(ValueError):
            self.perform(r)
        self.assertNotIn(r["plan"]["request"],self.control.load()["requests"])
        self.control.ingress=lambda:"b"*64
        self.perform(r)
        def revoked():
            raise ValueError("revoked")
        self.control.ingress=revoked
        self.assertEqual(b.inspect_request(self.control,r["plan"]["request"])["status"],"verified")
