"""Data-plane regression: no server, user DB, cloud account, deliveries or external network."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import tempfile
import unittest
from unittest.mock import patch

from gfctl.adapters.restic_local import (Driller, PendingQueue, Pruner, Uploader, Verifier, capacity, retention,
                                         rpo_seconds)
from gfctl.core import backup
from gfctl.core.backup_fs import BackupError, digest_file, leaf, mkdir, private, publish
from gfctl.core.dr_lab import DB, GIF, HISTORY, IMAGE, KEY, MEDIA, RELEASE, fixture, run_drill, synthetic_smoke
from gfctl.core.hosts import CutoverLab, plan_bootstrap, plan_move, volume_decision


class Temp(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="gfctl-synthetic-test-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).absolute()
        if os.name == "posix":
            self.root.chmod(0o700)


class Backups(Temp):
    def setUp(self):
        super().setUp()
        self.source, self.vault, self.target = (mkdir(self.root, s) for s in ("source", "vault", "restore"))
        self.live = self.enterContext(fixture(self.source))

    def capture(self, **kw):
        return backup.capture(self.vault, self.source / DB, release=RELEASE, image_digest=IMAGE, **kw)

    def test_committed_wal_and_exact_media(self):
        b = self.capture()
        doc = backup.verify(b)
        self.assertEqual(doc["compatibility"]["ef_prefix"], HISTORY)
        self.assertEqual(len(doc["files"]), 2)
        r = backup.materialize(b, self.target, "new", expected_digest=backup.manifest_digest(b))
        self.assertTrue(synthetic_smoke(r))
        self.assertEqual(list((r / MEDIA).iterdir()), [r / MEDIA / (KEY + ".gif")])

    def test_fenced_point_includes_unreferenced_media(self):
        calls = []
        def fence():
            calls.append(1)
            return True
        b = self.capture(kind="pre-release", fence=fence)
        self.assertGreaterEqual(len(calls), 3)
        self.assertEqual(len(backup.verify(b)["files"]), 3)

    def test_no_fence_no_final_point(self):
        with self.assertRaises(BackupError):
            self.capture(kind="pre-release")
        self.assertEqual(list(self.vault.iterdir()), [])

    def test_lost_fence_keeps_old_good(self):
        good = self.capture()
        pin = backup.manifest_digest(good)
        calls = iter((True, True, False))
        with self.assertRaises(BackupError):
            self.capture(kind="pre-release", fence=lambda: next(calls))
        self.assertEqual([x for x in self.vault.iterdir() if x.name.startswith("gf-")], [good])
        backup.verify(good, pin)

    def test_concurrent_writer_prevents_capture(self):
        self.live.execute("BEGIN IMMEDIATE")
        with self.assertRaises(sqlite3.OperationalError):
            self.capture(kind="pre-release", fence=lambda: True)
        self.assertFalse(any(self.vault.iterdir()))

    def test_missing_media_aborts(self):
        (self.source / MEDIA / (KEY + ".gif")).unlink()
        with self.assertRaises(BackupError):
            self.capture()
        self.assertFalse(any(x.name.startswith("gf-") for x in self.vault.iterdir()))

    def test_media_cleanup_between_inventory_and_copy(self):
        orig = backup.copy_private
        def vanish(src, dest):
            src.unlink()
            return orig(src, dest)
        with patch.object(backup, "copy_private", side_effect=vanish), self.assertRaises(FileNotFoundError):
            self.capture()
        self.assertFalse(any(x.name.startswith("gf-") for x in self.vault.iterdir()))

    def test_enospc_before_manifest_does_not_replace_old_good(self):
        good = self.capture()
        pin = backup.manifest_digest(good)
        with patch.object(backup, "write_json", side_effect=OSError(28, "synthetic ENOSPC")), self.assertRaises(OSError):
            self.capture()
        self.assertEqual([x for x in self.vault.iterdir() if x.name.startswith("gf-")], [good])
        backup.verify(good, pin)

    def test_foreign_key_failure(self):
        self.live.execute("INSERT INTO extra VALUES(99,999)")
        self.live.commit()
        with self.assertRaisesRegex(BackupError, "foreign key"):
            self.capture()

    def test_corrupt_media_rejects_restore(self):
        b = self.capture()
        pin = backup.manifest_digest(b)
        (b / MEDIA / (KEY + ".gif")).write_bytes(b"corrupt")
        with self.assertRaises(BackupError):
            backup.materialize(b, self.target, "empty", expected_digest=pin)
        self.assertFalse((self.target / "empty").exists())

    def test_wrong_version_and_unknown_entry_block(self):
        b = self.capture()
        f = b / "manifest.json"
        doc = json.loads(f.read_text())
        doc["schema_version"] = 998
        f.write_text(json.dumps(doc))
        with self.assertRaises(ValueError):
            backup.verify(b)

    def test_legacy_modes_and_db_only_are_distinct(self):
        self.assertEqual(backup.classify(self.source / DB), "legacy-db-only-incomplete")
        for mode, kw in (("referenced", {}), ("fenced-full", {"kind": "pre-release", "fence": lambda: True})):
            b = self.capture(**kw)
            d = backup.verify(b)
            (b / "manifest.json").unlink()
            database, *others = d["files"]
            m = [{"name": x["name"].split("/")[1], "size": x["size"], "sha256": x["sha256"]} for x in others]
            (b / "backup-manifest.json").write_text(json.dumps({"version": 1, "mode": mode, "database": database, "media": m}))
            self.assertEqual(backup.classify(b), "legacy-v1-" + mode)

    def test_unknown_content_is_never_silently_discarded(self):
        (self.source / MEDIA / "unexpected.bin").write_bytes(b"a")
        with self.assertRaises(BackupError):
            self.capture()

    def test_existing_volume_is_untouched(self):
        b = self.capture()
        target = mkdir(self.target, "unknown")
        evidence = target / "marker"
        evidence.write_bytes(b"preserve")
        with self.assertRaises(BackupError):
            backup.materialize(b, self.target, "unknown", expected_digest=backup.manifest_digest(b))
        self.assertEqual(evidence.read_bytes(), b"preserve")

    def test_atomic_no_replace_even_for_existing_empty_directory(self):
        stage, previous = (mkdir(self.vault, n) for n in ("candidate", "existing"))
        with self.assertRaises(OSError):
            publish(stage, previous)
        self.assertTrue(stage.is_dir())
        self.assertTrue(previous.is_dir())

    def test_hardlinked_attachment_refused(self):
        file = self.source / MEDIA / (KEY + ".gif")
        try:
            os.link(file, self.root / "hardlink")
        except OSError as exc:
            self.skipTest("filesystem does not permit hard links: " + type(exc).__name__)
        with self.assertRaises(BackupError):
            self.capture()

    def test_leaves_reject_escape_special_windows_names(self):
        for bad in ("..", "../outside", "a/b", "con", "com1.txt", "a.", "X:", ""):
            with self.subTest(bad=bad), self.assertRaises(BackupError):
                leaf(bad)

    def test_real_private_mode_from_creation_on_posix(self):
        if os.name != "posix":
            self.skipTest("POSIX ownership/mode assertions require native POSIX")
        b = self.capture()
        self.assertEqual(stat.S_IMODE(b.stat().st_mode), 0o700)
        for f in [b / DB, b / "manifest.json", b / MEDIA / (KEY + ".gif")]:
            self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        self.vault.chmod(0o755)
        with self.assertRaises(BackupError):
            self.capture()


class Policies(Temp):
    def test_queue_dedup_bound_and_ack(self):
        q = PendingQueue(self.root, limit=1)
        self.assertTrue(q.add("fake-a", "a" * 64))
        self.assertFalse(q.add("fake-a", "a" * 64))
        with self.assertRaisesRegex(BackupError, "full"):
            q.add("fake-b", "b" * 64)
        with self.assertRaisesRegex(BackupError, "collision"):
            q.add("fake-a", "b" * 64)
        q.acknowledge({"backup_id": "fake-a", "manifest": "a" * 64, "snapshot": "c" * 64, "stage": "UPLOADED"})
        self.assertTrue(q.add("fake-b", "b" * 64))

    def test_retention_and_incomplete_inventory(self):
        now = datetime.now(timezone.utc)
        rows = [dict(snapshot=str(i), captured_at=(now - timedelta(hours=i)).isoformat()) for i in range(96)]
        self.assertEqual(retention(rows[:12], protected={"10"}, tiers={"hour": 10}), ["11"])
        pruned = set(retention(rows, protected={"70", "71"}))
        self.assertFalse(pruned.intersection({"0","70","71"}))
        with self.assertRaises(BackupError):
            retention(rows, protected={"missing"})

    def test_rpo_is_capture_not_upload(self):
        now = datetime.now(timezone.utc)
        old = (now - timedelta(hours=5)).isoformat()
        r = dict(stage="VERIFIED", complete=True, captured_at=old, uploaded_at=now.isoformat(), available=True)
        self.assertIsNone(rpo_seconds([dict(r, stage="UPLOADED"), dict(r, stage="CREATED")], now))
        self.assertEqual(rpo_seconds([r], now), 18000)
        self.assertIsNone(rpo_seconds([dict(r, available=False), dict(r, complete=False)], now))

    def test_capacity_includes_restore_overlap_and_headroom(self):
        self.assertEqual(capacity(1000, retained=10, measured_unique_ratio=.5),
                         {"1x": 8750, "5x": 43750, "10x": 87500})

    def test_distinct_capabilities(self):
        for kind in (Uploader, Verifier, Driller):
            self.assertFalse(hasattr(kind, "apply"))
        self.assertFalse(hasattr(Pruner, "upload"))


class Hosts(Temp):
    def test_profile_and_scenario_binding(self):
        self.assertEqual(plan_bootstrap("lab-a", "disk-loss")["host_id"], "lab-a")
        self.assertTrue(plan_bootstrap("production-example")["policy"]["example_profile"])
        for src, dst in (("lab-a","lab-a"), ("unknown","lab-b")):
            with self.assertRaises(BackupError):
                plan_move(src, dst)

    def test_volume_refusal_and_restore_only(self):
        self.assertEqual(volume_decision(scenario="planned-move", empty=False, owned_identity="x",
                                         expected_identity="y"), "STOP_FOREIGN_VOLUME")
        self.assertEqual(volume_decision(scenario="disk-loss", empty=True), "RESTORE_ONLY_NO_EMPTY_DB")

    def test_old_dns_cannot_write_after_boundary_and_event_is_not_sent_twice(self):
        lab = CutoverLab(self.root / "fences.sqlite")
        self.assertTrue(lab.deliver("lab-a", "synthetic-event"))
        with self.assertRaises(BackupError):
            lab.fence_source(write_blocked=True, senders_stopped=False)
        lab.fence_source(write_blocked=True, senders_stopped=True)
        self.assertFalse(any(lab.writable(h) for h in ("lab-a", "lab-b")))
        lab.verify_target(final_point_restored=True, private_smoke_passed=True)
        lab.switch_traffic(both_routes_accounted=True)
        lab.resume_target(durable_boundary=True)
        recovered = CutoverLab(self.root / "fences.sqlite")
        with self.assertRaises(BackupError):
            recovered.abort_before_writes()
        self.assertFalse(recovered.writable("lab-a"))
        with self.assertRaises(BackupError):
            recovered.deliver("lab-a", "old-dns")
        self.assertFalse(recovered.deliver("lab-b", "synthetic-event"))
        self.assertTrue(recovered.deliver("lab-b", "new-event"))

    def test_prewrite_abort_restores_only_old_authority(self):
        lab = CutoverLab(self.root / "fences.sqlite")
        lab.fence_source(write_blocked=True, senders_stopped=True)
        lab.abort_before_writes()
        self.assertTrue(lab.writable("lab-a"))
        self.assertFalse(lab.writable("lab-b"))

    def test_foreign_profile_ledger_refused(self):
        CutoverLab(self.root / "fences.sqlite")
        with self.assertRaises(BackupError):
            CutoverLab(self.root / "fences.sqlite", "lab-b", "lab-a")


if __name__ == "__main__":
    unittest.main()
