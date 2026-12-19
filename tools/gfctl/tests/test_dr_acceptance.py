from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta, timezone
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from gfctl.adapters.restic_local import LocalRepository, Pruner, SID
from gfctl.core import backup
from gfctl.core.backup_fs import BackupError, mkdir, mutation_lock, private, write_json
from gfctl.core.backup_retention import apply_local, fingerprint, plan_local
from gfctl.core.dr_lab import DB, HISTORY, IMAGE, RELEASE, fixture


class Scoped(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(prefix="gfctl-synthetic-extra-")
        self.addCleanup(t.cleanup)
        self.root = Path(t.name).absolute()
        if os.name == "posix":
            self.root.chmod(0o700)


class ExtraBackup(Scoped):
    def setUp(self):
        super().setUp()
        self.source, self.vault, self.target = (mkdir(self.root, s) for s in ("source", "vault", "restore"))
        self.live = self.enterContext(fixture(self.source))

    def capture(self):
        return backup.capture(self.vault, self.source / DB, release=RELEASE, image_digest=IMAGE)

    def test_refuse_restore_without_external_pin(self):
        b = self.capture()
        with self.assertRaises(BackupError):
            backup.materialize(b, self.target, "data", expected_digest=None)

    def test_closed_vault_blocks_capture_nonblocking(self):
        with mutation_lock(self.vault), self.assertRaisesRegex(BackupError, "busy"):
            self.capture()
        self.assertEqual(list(self.vault.iterdir()), [])

    def test_bad_ef_prefix_rejected_even_with_matching_rehashed_manifest(self):
        b = self.capture()
        f = b / "manifest.json"
        d = json.loads(f.read_text())
        d["compatibility"]["ef_prefix"] = d["compatibility"]["ef_prefix"][:-1]
        f.write_text(json.dumps(d))
        with self.assertRaisesRegex(BackupError, "EF history"):
            backup.verify(b, backup.manifest_digest(b))

    def test_retention_revalidates_current_artifacts_and_holds(self):
        sealed = [self.capture() for _ in range(3)]
        now = datetime.now(timezone.utc)
        evidence = {}
        for i, b in enumerate(sealed):
            f = b / "manifest.json"
            d = json.loads(f.read_text())
            d["captured_at"] = (now - timedelta(hours=i)).isoformat()
            f.write_text(json.dumps(d))
            evidence[b.name] = {"backup_id": b.name, "manifest": backup.manifest_digest(b), "available": True,
                                "complete": True, "stage": "RESTORE_TESTED" if i == 0 else "VERIFIED"}
        p = plan_local(self.vault, evidence, rollback={sealed[1].name}, incidents=set(), hours=1)
        self.assertEqual(p["remove"], [sealed[2].name])
        with self.assertRaisesRegex(BackupError, "stale"):
            apply_local(self.vault, p, approved_digest=fingerprint(p),
                        current_offsite_and_holds=lambda:(evidence, {sealed[1].name}, {sealed[2].name}))
        freed = apply_local(self.vault, p, approved_digest=fingerprint(p),
                            current_offsite_and_holds=lambda:(evidence, {sealed[1].name}, set()))
        self.assertEqual(freed["removed"], 1)
        self.assertTrue(all(b.exists() for b in sealed[:2]))
        self.assertFalse(sealed[2].exists())

    def test_unknown_vault_entry_blocks_prune(self):
        self.capture()
        (self.vault / "operator-note").write_text("not ours")
        with self.assertRaisesRegex(BackupError, "unknown"):
            plan_local(self.vault, {}, rollback=set(), incidents=set())

    def test_unavailable_store_cannot_produce_receipt(self):
        r = object.__new__(LocalRepository)
        r.lab = mkdir(self.root, "offline")
        r.repo = r.lab / "repository"
        r.evidence = mkdir(r.lab, "receipts")
        with self.assertRaises((BackupError, FileNotFoundError)):
            r.uploader().upload(self.capture())
        self.assertFalse(any(r.evidence.iterdir()))

    def test_prune_does_not_run_on_missing_inventory_receipt(self):
        r = object.__new__(LocalRepository)
        r.lab = mkdir(self.root, "offsite")
        r.evidence = mkdir(r.lab, "receipts")
        with patch.object(r, "_identity", return_value="1"*64), patch.object(r, "snapshot_ids", return_value={"2"*64}), \
             patch.object(r, "_exec", side_effect=AssertionError("must not mutate")), self.assertRaises(FileNotFoundError):
            r.pruner().plan(active_rollback=set(), incidents=set())

    def test_prune_rejects_stale_latest_good_digest_before_running_an_external_command(self):
        r = object.__new__(LocalRepository)
        r.lab = mkdir(self.root, "offsite")
        p = Pruner(r)
        with patch.object(p, "plan", return_value={"repository":"changed"}), \
             patch.object(r, "_exec", side_effect=AssertionError("must not mutate")), self.assertRaises(BackupError):
            p.apply({"repository":"old"}, approved_digest="0"*64, active_rollback=set(), incidents=set())


class BootstrapPlan(Scoped):
    def setUp(self):
        super().setUp()
        path = Path(__file__).resolve().parents[3] / "deploy/bootstrap/controller.py"
        spec = importlib.util.spec_from_file_location("gfctl_synthetic_controller", path)
        self.c = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.c)
        self.proof = dict(kind="gfctl-disposable-vm", host="lab-a", uuid="0"*8+"-"+ "1"*4+"-"+ "2"*4+"-"+ "3"*4+"-"+"4"*12,
                          run="c"*32, independent_console=True, block_external_egress=True, delivery_sinks="loopback-only",
                          port=55111, ssh_user="gfctl-lab", host_key="ssh-ed25519 "+"A"*64, image_digest=IMAGE,
                          controller_sha256="b"*64, policy_rc_sha256="a"*64,
                          expires_at=(datetime.now(timezone.utc)+timedelta(minutes=5)).isoformat(),
                          artifacts=[{"name":n,"sha256":"d"*64} for n in
                                     ("gfctl-wheelhouse.tar","gfctl-guard.py","lab-tls.crt","lab-tls.key")])

    def test_plan_is_repeatable_and_partial_approval_cannot_cross_hosts(self):
        a = self.c.plan("lab-a", "new", self.proof)
        self.assertEqual(a["digest"], self.c.plan("lab-a","new",self.proof)["digest"])
        self.assertNotEqual(a["digest"], self.c.plan("lab-a","disk-loss",self.proof)["digest"])
        self.assertNotEqual(a["digest"], self.c.plan("lab-b","new",dict(self.proof,host="lab-b"))["digest"])
        self.assertTrue(a["plan_only_default"])
        for host in ("production", "staging", "lab-b"):
            with self.assertRaises(ValueError):
                self.c.plan(host, "new", self.proof)

    def test_stale_nonlocal_default_and_controller_unpinned_are_stops(self):
        for override in ({"expires_at": "2020-01-01T00:00:00Z"}, {"port":22}, {"block_external_egress":False},
                         {"independent_console":False}, {"image_digest":"latest"}, {"run":"../legacy"},
                         {"controller_sha256":""}, {"artifacts":[]}):
            with self.subTest(override=override), self.assertRaises(ValueError):
                self.c.plan("lab-a","new",dict(self.proof, **override))
