import contextlib
import os
from pathlib import Path
import signal
import select
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from live_wire import Refused, canonical, sha


@unittest.skipUnless(sys.platform == "linux" and os.geteuid() == 0, "needs Linux LAB root")
class ToolSwitchTests(unittest.TestCase):
    def setUp(self):
        import tool_switch
        self.module = tool_switch
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/root")))
        self.live = self.root / "live"
        self.history = self.root / "history"
        self.live.mkdir(mode=0o755)
        self.history.mkdir(mode=0o700)
        self.before, self.target = "gen-" + "a" * 64, "gen-" + "b" * 64
        for generation in (self.before, self.target):
            slot = self.live / generation
            slot.mkdir()
            (slot / "menu").write_text(generation)
        self.current = self.live / "current"
        self.current.symlink_to(self.before)
        self.plan = {"kind": "gfctl-tool-switch/1", "request": "2" * 32, "action": "update",
                     "before": self.before, "target": self.target, "release_sha256": "3" * 64,
                     "policy_sha256": "4" * 64, "expires": 120}
        self.enterContext(patch.object(tool_switch, "HISTORY", self.history))
        self.enterContext(patch.object(tool_switch.slots, "HOME", self.live))
        self.verify_calls = []
        self.probe_calls = []
        self.switch = tool_switch.ToolSwitch(stock_locks=contextlib.nullcontext,
                                             verify_generation=self.verify, probe=self.ready, clock=lambda: 100)

    def verify(self, generation, *, release_sha256):
        self.verify_calls.append((generation, release_sha256))
        if (self.live / generation / "menu").read_text() != generation:
            raise Refused("bad-generation")

    def ready(self, generation):
        self.probe_calls.append(generation)
        return "ready" if (self.live / generation / "menu").read_text() == generation else "failed"

    def apply(self, *, checkpoint=lambda _label: None):
        return self.switch.apply(self.plan, sha(canonical(self.plan)), lambda: self.plan, checkpoint=checkpoint)

    def kill_at(self, label):
        pid = os.fork()
        if pid == 0:
            try:
                def checkpoint(value):
                    if value == label:
                        os.kill(os.getpid(), signal.SIGKILL)
                self.apply(checkpoint=checkpoint)
            finally:
                os._exit(2)
        _, code = os.waitpid(pid, 0)
        self.assertEqual(os.waitstatus_to_exitcode(code), -signal.SIGKILL)

    def test_interruption_before_publishing_keeps_original(self):
        self.kill_at("before-switch")
        self.assertEqual(self.switch.recover()["outcome"], "interrupted-before-switch")
        self.assertEqual(os.readlink(self.current), self.before)
        self.assertEqual(self.probe_calls, [])
        self.assertEqual(self.apply()["outcome"], "interrupted-before-switch")

    def test_recovery_removes_only_the_interrupted_request_link(self):
        self.kill_at("before-switch")
        link = self.live / (".switch-" + self.plan["request"])
        link.symlink_to(self.target)
        other = self.live / (".switch-" + "7"*32)
        other.symlink_to(self.before)
        self.assertEqual(self.switch.recover()["outcome"], "interrupted-before-switch")
        self.assertFalse(link.is_symlink())
        self.assertTrue(other.is_symlink())

    def test_interruption_after_publishing_recovers_without_reapply(self):
        self.kill_at("after-switch")
        self.assertEqual(os.readlink(self.current), self.target)
        recovered = self.switch.recover()
        self.assertEqual(recovered["outcome"], "accepted")
        self.assertEqual(self.apply(), recovered)
        self.assertEqual(self.probe_calls, [self.target])
        self.assertIsNone(self.switch.recover())

    def test_recovery_syncs_pointer_before_terminal_receipt(self):
        real_sync = self.module.slots.sync
        def fail_pointer_sync(path):
            if path == self.live:
                raise OSError("simulated failure before pointer sync")
            real_sync(path)
        with patch.object(self.module.slots, "sync", side_effect=fail_pointer_sync):
            with self.assertRaisesRegex(OSError, "before pointer sync"):
                self.apply()
            self.assertEqual(os.readlink(self.current), self.target)
            with self.assertRaisesRegex(OSError, "before pointer sync"):
                self.switch.recover()
            self.assertIsNone(self.switch.receipt(self.plan["request"]))
        self.assertEqual(self.switch.recover()["outcome"], "accepted")

    def test_recovery_rechecks_selected_bytes_before_readiness(self):
        self.kill_at("after-switch")
        (self.live / self.target / "menu").write_text("bad")
        fences = []
        def fence(check):
            check()
            fences.append(os.readlink(self.current))
        self.switch.fence = fence
        recovered = self.switch.recover()
        self.assertEqual(fences, [self.target])
        self.assertEqual(recovered["outcome"], "restored")
        self.assertEqual(os.readlink(self.current), self.before)
        self.assertEqual(self.probe_calls, [self.before])

    def test_update_requires_healthy_fallback_and_rechecks_after_intent(self):
        old = self.live / self.before / "menu"
        old.write_text("bad")
        with self.assertRaisesRegex(Refused, "bad-generation"):
            self.apply()
        self.assertEqual(list(self.history.iterdir()), [])
        old.write_text(self.before)
        def after_intent(label):
            if label == "before-switch":
                self.switch.clock = lambda: self.plan["expires"]
        with self.assertRaisesRegex(Refused, "tool-preview-stale"):
            self.apply(checkpoint=after_intent)
        self.assertEqual(os.readlink(self.current), self.before)
        self.assertEqual(self.switch.recover()["outcome"], "interrupted-before-switch")

    def test_lost_ack_recovers_from_receipt_without_candidate_execution(self):
        self.kill_at("after-receipt")
        result = self.switch.recover()
        self.assertEqual(result["outcome"], "accepted")
        self.assertEqual(self.apply(), result)
        self.assertEqual(self.probe_calls, [])

    def test_one_restore_after_failed_readiness(self):
        def damage(label):
            if label == "after-switch":
                (self.live / self.target / "menu").write_text("bad")
        result = self.apply(checkpoint=damage)
        self.assertEqual(result["outcome"], "restored")
        self.assertEqual(os.readlink(self.current), self.before)
        self.assertEqual(self.apply(), result)
        self.assertEqual(self.probe_calls, [self.before])

    def test_local_rollback_checks_prior_even_with_broken_active_menu(self):
        self.apply()
        (self.live / self.target / "menu").write_text("bad")
        self.plan = {**self.plan, "request": "5" * 32, "before": self.target,
                     "target": self.before, "action": "rollback"}
        self.assertEqual(self.apply()["outcome"], "accepted")
        self.assertEqual(os.readlink(self.current), self.before)
        self.assertEqual(self.verify_calls, [(self.before, None),
                         (self.target, self.plan["release_sha256"]), (self.target, self.plan["release_sha256"]),
                         (self.before, self.plan["release_sha256"]), (self.before, self.plan["release_sha256"])])

    def test_unknown_readiness_blocks_new_writes_without_automatic_restore(self):
        with patch.object(self.switch, "probe", return_value="unknown"):
            with self.assertRaisesRegex(Refused, "tool-readiness-uncertain"):
                self.apply()
        self.assertEqual(os.readlink(self.current), self.target)
        with self.assertRaisesRegex(Refused, "tool-recovery-required"):
            self.apply()
        self.assertEqual(self.switch.recover()["outcome"], "accepted")

    def test_trusted_pty_cancels_or_applies_after_view_lease_is_released(self):
        import pty

        prompt = "Підтвердьте встановлення TOOL [Y/N] "
        master, terminal = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, terminal)

        def reply(key):
            self.assertEqual(actual_select([master], [], [], 5)[0], [master])
            display = os.read(master, 2048).decode()
            self.assertEqual(display, prompt)
            # Synchronize with the terminal helper at the start of fresh input.
            os.write(master, key)

        actual_select = select.select
        for key in (b"N", b"Y"):
            with self.subTest(key=key):
                def deliver(read, write, exceptional, timeout):
                    if read == [terminal]:
                        reply(key)
                    return actual_select(read, write, exceptional, timeout)

                with self.module.slots.opened(self.live, directory=True) as (own_view, _):
                    import fcntl
                    fcntl.flock(own_view, fcntl.LOCK_SH | fcntl.LOCK_NB)
                with patch.object(select, "select", side_effect=deliver):
                    result = self.switch.confirm_and_apply(terminal, self.plan, lambda _plan: prompt,
                                                           lambda: self.plan)
                if key == b"N":
                    self.assertIsNone(result)
                    self.assertEqual(list(self.history.iterdir()), [])
                else:
                    self.assertEqual(result["outcome"], "accepted")
        self.assertEqual(os.readlink(self.current), self.target)

    def test_preview_stale_or_existing_view_blocks_without_intent(self):
        with self.module.slots.exclusive_view(), self.assertRaisesRegex(Refused, "concurrent-live"):
            self.apply()
        with self.assertRaisesRegex(Refused, "tool-preview-stale"):
            self.switch.apply(self.plan, sha(canonical(self.plan)),
                              lambda: {**self.plan, "policy_sha256": "f" * 64})
        self.assertEqual(list(self.history.iterdir()), [])
        self.assertEqual(os.readlink(self.current), self.before)


if __name__ == "__main__":
    unittest.main()
