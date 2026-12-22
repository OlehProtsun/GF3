"""Same-host ownership, using only private files and real disposable Linux flock contenders."""
import argparse
from contextlib import redirect_stdout
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parents[1]


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, HERE / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


c = load("same_host", "gf3_same_host_control.py") if sys.platform == "linux" else None
TARGET = "a" * 40
BOOT = "11111111-2222-3333-4444-555555555555"
NOW = 1_798_000_000


@unittest.skipUnless(c is not None, "Linux same-host lock/ownership proof")
class ControlTest(unittest.TestCase):
    def setUp(self):
        # /tmp is not a trusted journal parent. Use this isolated checkout for temporary files.
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=HERE)))
        self.paths = {key: self.root / key for key in c.FILES}
        for key, path in self.paths.items():
            path.write_text(f"stock fixture: {key}\n")
        self.machine = self.root / "machine"
        self.machine.write_text("b" * 32 + "\n")
        self.boot = self.root / "boot"
        self.boot.write_text(BOOT + "\n")
        self.uid = os.geteuid()
        self.now = NOW
        self.workload = "d" * 64
        self.ci = (41, 2)
        self.policy = self.root / "policy.json"
        self.ledger = self.root / "state.json"
        self.legacy_prepare = self.root / "gfctl-prepare.lock"
        self.legacy_deploy = self.root / "gf3-prod-deploy.lock"
        self.legacy_prepare.touch(mode=0o600)
        self.legacy_deploy.touch(mode=0o600)
        self.marker = self.root / "disposable-lab.json"
        self.control = c.Control(uid=self.uid, policy=self.policy, state=self.ledger, prepare=self.legacy_prepare,
                                 deploy=self.legacy_deploy, files=self.paths, labs=(self.marker,),
                                 machine=self.machine, boot=self.boot, now=lambda: self.now, workload=lambda: self.workload,
                                 candidate=lambda target: (TARGET, *self.ci), ingress=lambda: "3" * 64)
        self.control.entry.touch(mode=0o600)
        review = {"schema": 1, "engine": c.ENGINE,
                  "machine_sha256": hashlib.sha256(("gf3-same-host-release-v1:" + "b" * 32).encode()).hexdigest(),
                  "source": "8" * 40, "sha256": {name: hashlib.sha256(path.read_bytes()).hexdigest()
                                                    for name, path in self.paths.items()}}
        self.write_private(self.policy, review)
        self.write_private(self.ledger, {"kind": c.SCHEMA, "review": c.digest(review), "generation": 0,
                                         "owner": "v1", "active": None, "requests": {}})

    @staticmethod
    def write_private(path, doc):
        path.write_bytes(c.canonical(doc) + b"\n")
        path.chmod(0o600)

    def plan(self, action, n, target=None):
        with self.control.both_locks():
            return self.control.plan(self.control.load(), action, f"{n:032x}", target)

    def switch(self, plan):
        return self.control.apply(plan["action"], plan["request"], plan["issued"], c.digest(plan))

    def enter_v2(self, n=1):
        plan = self.plan("activate-v2", n)
        self.assertTrue(self.switch(plan)[0])
        return plan

    def begin(self, plan, pfd, dfd):
        return self.control.apply("deploy", plan["request"], plan["issued"], c.digest(plan),
                                  target=plan["target"], prepare_fd=pfd, deploy_fd=dfd)

    def receipt(self, plan):
        return self.control.load()["requests"][plan["request"]]

    def test_owner_switch_is_atomic_idempotent_and_does_not_touch_workload_or_v1(self):
        db = self.root / "SQLite.db"
        with sqlite3.connect(db) as cn:
            cn.execute("CREATE TABLE schedule (value TEXT)")
            cn.execute("INSERT INTO schedule VALUES ('synthetic')")
        gif = self.root / "gif"
        gif.write_bytes(b"synthetic motion data")
        guard = self.root / "guard.timer"
        guard.write_text("synthetic Guard timer")
        files = [db, gif, guard, *self.paths.values(), self.legacy_prepare, self.legacy_deploy]
        before = {p: (p.read_bytes(), p.stat().st_ino, p.stat().st_mtime_ns, p.stat().st_mode) for p in files}
        activate = self.enter_v2()
        state = self.control.load()
        self.assertEqual((state["owner"], state["generation"], state["active"]), ("v2", 1, None))
        self.now += 400
        self.assertEqual(self.switch(activate), (False, self.receipt(activate)))
        with self.assertRaisesRegex(c.Refused, "different plan"):
            self.control.apply("return-v1", activate["request"], activate["issued"], c.digest(activate))
        returned = self.plan("return-v1", 2)
        self.assertTrue(self.switch(returned)[0])
        state = self.control.load()
        self.assertEqual((state["owner"], state["generation"], state["active"]), ("v1", 2, None))
        self.assertEqual(self.switch(returned), (False, self.receipt(returned)))
        self.assertEqual(before, {p: (p.read_bytes(), p.stat().st_ino, p.stat().st_mtime_ns, p.stat().st_mode)
                                  for p in files})

    def test_enrollment_and_unknown_existing_maintenance_fail_closed(self):
        plan = self.plan("activate-v2", 1)
        maintenance = self.root / "maintenance-active.json"
        maintenance.touch()
        with self.assertRaisesRegex(c.Refused, "unresolved"):
            self.switch(plan)
        maintenance.unlink()
        self.marker.symlink_to(self.root / "not-installed")
        with self.assertRaisesRegex(c.Refused, "disposable LAB"):
            self.switch(plan)
        self.marker.unlink()
        self.paths["engine"].write_text("different bytes")
        with self.assertRaisesRegex(c.Refused, "differs from review"):
            self.switch(plan)

    def test_original_workload_must_still_match_at_application(self):
        plan = self.plan("activate-v2", 1)
        self.workload = None
        with self.assertRaisesRegex(c.Refused, "no verified"):
            self.switch(plan)
        self.workload = "c" * 64
        with self.assertRaisesRegex(c.Refused, "exact"):
            self.switch(plan)
        self.assertEqual(self.control.load()["owner"], "v1")
        self.workload = "d" * 64
        self.assertTrue(self.switch(plan)[0])

    def test_freshness_is_rechecked_after_slow_final_workload_readback(self):
        plan = self.plan("activate-v2", 1)
        def delayed():
            self.now += c.MAX_AGE
            return self.workload
        self.control.workload = delayed
        with self.assertRaisesRegex(c.Refused, "expired during"):
            self.switch(plan)
        self.assertEqual(self.control.load()["owner"], "v1")

    def test_public_branch_lookup_is_fixed_and_refuses_wrong_or_oversized_evidence(self):
        prepare = load("prepare_for_tip", "gf3_prepare_release.py")
        key = {"ref": "refs/heads/PROD2", "object": {"type": "commit", "sha": TARGET}}
        from unittest.mock import Mock, MagicMock
        for raw, ok in ((json.dumps(key).encode(), True),
                        (json.dumps({**key, "ref": "refs/heads/dev"}).encode(), False),
                        (json.dumps({**key, "object": {"type": "tag", "sha": TARGET}}).encode(), False),
                        (b" " * 16385, False)):
            response = MagicMock()
            response.__enter__.return_value.read.return_value = raw
            opener = Mock()
            opener.open.return_value = response
            with patch.object(prepare, "build_opener", return_value=opener):
                if ok:
                    self.assertEqual(prepare.public_tip(), TARGET)
                else:
                    with self.assertRaises(prepare.release.ReleaseError):
                        prepare.public_tip()
            asked = opener.open.call_args.args[0]
            self.assertEqual(asked.full_url, "https://api.github.com/repos/OlehProtsun/GF3/git/ref/heads/PROD2")
            self.assertIsNone(asked.get_header("Authorization"))
            response.__enter__.return_value.read.assert_called_once_with(16385)

    def test_discovered_exact_canonical_ci_is_bound_and_changes_refuse_before_intent(self):
        self.enter_v2()
        plan = self.plan("deploy", 2)  # fixed remote-tip discovery is only used for deploy.
        self.assertEqual((plan["target"], plan["ci"]), (TARGET, {"run": 41, "attempt": 2}))
        self.ci = (42, 1)
        with c.locked(self.legacy_prepare, self.uid) as pfd, c.locked(self.legacy_deploy, self.uid) as dfd:
            with self.assertRaisesRegex(c.Refused, "exact"):
                self.begin(plan, pfd, dfd)
            self.assertIsNone(self.control.load()["active"])
        with self.assertRaisesRegex(c.Refused, "canonical"):
            self.plan("deploy", 3, "e" * 40)

    def test_bad_owner_expiry_boot_change_and_changed_head_rejected(self):
        plan = self.plan("activate-v2", 1)
        self.now += 300
        with self.assertRaisesRegex(c.Refused, "expired"):
            self.switch(plan)
        self.now = NOW
        self.boot.write_text("66666666-7777-8888-9999-000000000000\n")
        with self.assertRaisesRegex(c.Refused, "exact"):
            self.switch(plan)
        self.boot.write_text(BOOT + "\n")
        with c.locked(self.legacy_prepare, self.uid) as pfd, c.locked(self.legacy_deploy, self.uid) as dfd:
            req = self.control.legacy("legacy-prepare", dfd, pfd)
            self.control.finish(req, dfd, success=True)
        with self.assertRaisesRegex(c.Refused, "exact"):
            self.switch(plan)
        self.assertEqual(self.control.load()["owner"], "v1")
        with self.assertRaisesRegex(c.Refused, "unexpected owner"):
            self.plan("deploy", 2, TARGET)

    def test_stock_mode_and_exact_deploy_authorization_are_distinct(self):
        self.enter_v2()
        plan = self.plan("deploy", 2, TARGET)
        with c.locked(self.legacy_prepare, self.uid) as pfd, c.locked(self.legacy_deploy, self.uid) as dfd:
            with self.assertRaisesRegex(c.Refused, "legacy"):
                self.control.legacy("legacy-prepare", dfd, pfd)
            with self.assertRaisesRegex(c.Refused, "legacy"):
                with self.control.engine("rollback", None, dfd, {}):
                    self.fail("v1 rollback was dispatched")
            self.assertTrue(self.begin(plan, pfd, dfd)[0])
            self.assertFalse(self.begin(plan, pfd, dfd)[0])
            env = {c.REQ_ENV: plan["request"], c.FD_ENV: str(pfd)}
            with self.assertRaisesRegex(c.Refused, "wrong stock child"):
                with self.control.engine("deploy", "e" * 40, dfd, env):
                    self.fail("wrong reviewed target dispatched")
            with self.assertRaisesRegex(c.Refused, "wrong stock child"):
                with self.control.engine("rollback", None, dfd, env):
                    self.fail("unsupported v2 rollback was dispatched")
            with self.control.engine("preflight", TARGET, dfd, env):
                self.assertEqual(self.receipt(plan)["status"], "running")
            with self.control.engine("deploy", TARGET, dfd, env):
                self.assertEqual(self.receipt(plan)["status"], "live-intent")
            self.control.finish(plan["request"], dfd, success=True)
        self.assertEqual(self.receipt(plan)["status"], "release-completed")
        self.assertTrue(self.switch(self.plan("return-v1", 3))[0])
        with c.locked(self.legacy_deploy, self.uid) as dfd:
            with self.control.engine("rollback", None, dfd, {}):
                self.assertIsNotNone(self.control.load()["active"])
        self.assertIsNone(self.control.load()["active"])

    def test_failure_after_intent_or_lost_result_blocks_return_and_replay(self):
        self.enter_v2()
        before = self.plan("return-v1", 3)
        plan = self.plan("deploy", 2, TARGET)
        with c.locked(self.legacy_prepare, self.uid) as pfd, c.locked(self.legacy_deploy, self.uid) as dfd:
            self.begin(plan, pfd, dfd)
            self.control.effect(plan["request"], dfd, TARGET, prepare_fd=pfd)
            self.control.finish(plan["request"], dfd, success=False)
        self.assertEqual(self.receipt(plan)["status"], "live-intent")
        with self.assertRaisesRegex(c.Refused, "running/unresolved"):
            self.switch(before)
        with c.locked(self.legacy_prepare, self.uid) as pfd, c.locked(self.legacy_deploy, self.uid) as dfd:
            self.assertFalse(self.begin(plan, pfd, dfd)[0])
        self.assertEqual(self.control.load()["active"], plan["request"])

    def test_refused_preflight_can_return_to_same_original_v1(self):
        self.enter_v2()
        plan = self.plan("deploy", 2, TARGET)
        with c.locked(self.legacy_prepare, self.uid) as pfd, c.locked(self.legacy_deploy, self.uid) as dfd:
            self.begin(plan, pfd, dfd)
            self.control.finish(plan["request"], dfd, success=False)
        self.assertEqual(self.receipt(plan)["status"], "refused-before-live-intent")
        self.assertTrue(self.switch(self.plan("return-v1", 3))[0])
        self.assertEqual(self.control.load()["owner"], "v1")

    def test_missing_corrupt_or_untrusted_journal_no_inferred_owner(self):
        self.ledger.unlink()
        with self.assertRaises(FileNotFoundError):
            self.control.load()
        self.ledger.symlink_to(self.policy)
        with self.assertRaises(OSError):
            self.control.load()
        self.ledger.unlink()
        self.ledger.write_bytes(b'{"kind":"a","kind":"b"}')
        self.ledger.chmod(0o600)
        with self.assertRaisesRegex(c.Refused, "duplicate"):
            self.control.load()

    def test_independent_legacy_prepare_and_guard_processes_each_block_handoff(self):
        holder = "import fcntl,sys; f=open(sys.argv[1],'r+b'); fcntl.flock(f,2); print('ready',flush=True); sys.stdin.read()"
        for lock in (self.legacy_prepare, self.legacy_deploy):
            with self.subTest(lock=lock.name):
                plan = self.plan("activate-v2", 1)
                with subprocess.Popen([sys.executable, "-IBc", holder, str(lock)],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as child:
                    self.assertEqual(child.stdout.readline().strip(), "ready")
                    with self.assertRaisesRegex(c.Refused, "busy"):
                        self.switch(plan)
                    child.communicate("", timeout=5)
                self.assertEqual(child.returncode, 0)
                self.assertEqual(self.control.load()["owner"], "v1")
        self.assertTrue(self.switch(plan)[0])

    def test_legacy_reopened_fd_not_valid_for_controller_and_parent_loss_keeps_child_lock(self):
        with c.locked(self.legacy_prepare, self.uid) as pfd:
            reopened = c.protected_lock(self.legacy_prepare, self.uid)
            try:
                c.verify_held(self.legacy_prepare, pfd, self.uid)
                with self.assertRaisesRegex(c.Refused, "busy"):
                    c.verify_held(self.legacy_prepare, reopened, self.uid)
            finally:
                os.close(reopened)
        plan = self.plan("activate-v2", 1)
        stop = self.root / "child-stop"
        owner = ("import fcntl,subprocess,sys; f=open(sys.argv[1],'r+b'); fcntl.flock(f,2); "
                 "subprocess.Popen([sys.executable,'-IBc',sys.argv[3],sys.argv[2]],pass_fds=(f.fileno(),),"
                 "stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)")
        child = ("import pathlib,sys,time; p=pathlib.Path(sys.argv[1]); "
                 "exec('for _ in range(500):\\n if p.exists(): break\\n time.sleep(.01)')")
        subprocess.run([sys.executable, "-IBc", owner, str(self.legacy_prepare), str(stop), child],
                       check=True, timeout=5)
        try:
            with self.assertRaisesRegex(c.Refused, "busy"):
                self.switch(plan)
        finally:
            stop.touch()
        for _ in range(200):
            try:
                self.assertTrue(self.switch(plan)[0])
                break
            except c.Refused as exc:
                self.assertIn("busy", str(exc))
                time.sleep(0.01)
        else:
            self.fail("independent retained lease did not eventually drain")

    def test_stock_preparer_entrypoint_uses_typed_plan_and_never_redispatches(self):
        prepare = load("prepare_for_control", "gf3_prepare_release.py")
        module = SimpleNamespace(Control=lambda: self.control, REQ_ENV=c.REQ_ENV, FD_ENV=c.FD_ENV, RUNTIME=c.RUNTIME)
        self.enter_v2()
        plan = self.plan("deploy", 2, TARGET)
        args = argparse.Namespace(same_host_deploy=TARGET, request=plan["request"], issued=plan["issued"],
                                  confirm=c.digest(plan), maintenance_rehearse=None, check_only=False)
        with patch.object(prepare, "DEPLOY_LOCK", self.legacy_deploy), \
                patch.object(prepare.sys.stdin, "isatty", return_value=True), \
                patch.object(prepare, "prepare", return_value=0) as dispatched, \
                redirect_stdout(io.StringIO()) as output, \
                prepare.release.lock(self.legacy_prepare) as held:
            self.assertEqual(prepare.controlled_preparer(args, module, held), 0)
            self.assertEqual(prepare.controlled_preparer(args, module, held), 0)
            dispatched.assert_called_once_with(False, TARGET, (41, 2))
        rows = [json.loads(row) for row in output.getvalue().splitlines()]
        self.assertEqual([row["replayed_readback"] for row in rows], [False, True])
        self.assertEqual(self.receipt(plan)["status"], "no-live-intent")


if __name__ == "__main__":
    unittest.main()
