"""Exercise the privileged APP intent boundary using synthetic release/receipt evidence."""
from contextlib import redirect_stdout, redirect_stderr
import hashlib
import importlib.util
import io
from pathlib import Path
import time
import unittest
from unittest.mock import Mock, patch

from gfctl.adapters import operator_mail
from gfctl.core.lab import Blocked


spec = importlib.util.spec_from_file_location(
    "tool_console", Path(__file__).resolve().parents[1] / "tool-core" / "console.py"
)
console = importlib.util.module_from_spec(spec)
spec.loader.exec_module(console)
stock = console.stock
daily = console.daily

REQUEST = "b" * 32
TARGET = "a" * 40
BOOT = "11111111-2222-3333-4444-555555555555"
OWNER = {
    "kind": stock.KIND, "owner": "v2", "generation": 1,
    "active": None, "operation_state": "idle",
}


def review():
    issued = int(time.time())
    plan = {
        "kind": stock.KIND + "-plan", "request": REQUEST, "action": "deploy",
        "owner": "v2", "target": TARGET, "generation": 1, "boot": BOOT,
        "review": "a" * 64, "ledger_sha256": "b" * 64, "workload_sha256": "c" * 64,
        "issued": issued, "expires": issued + 300, "ci": {"run": 71, "attempt": 2},
    }
    body = stock.canonical(plan)
    native = stock.Review(body, hashlib.sha256(body).hexdigest())
    details = {
        "release": {"ci_run_id": 71, "ci_attempt": 2, "platform_digest": "sha256:" + "d" * 64},
        "before": "e" * 40, "pending": ["20260101000000_SyntheticMigration"],
    }
    return daily.DailyReview(native, stock.canonical(details))


class TrustedDispatch(unittest.TestCase):
    def test_tool_summary_counts_only_accepted_pairs(self):
        rows = [dict(action="update", outcome="accepted"),
                dict(action="update", outcome="restored"),
                dict(action="rollback", outcome="accepted"),
                dict(action="update", outcome="interrupted-before-switch")]
        self.assertEqual(console.tool_summary(rows), "Успішні переходи TOOL · 2 · з них повернень 1")
        self.assertIn("· 0 ·", console.tool_summary([]))

    def setUp(self):
        self.admit = Mock()
        self.output = self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(self.output))
        self.enterContext(patch.object(stock, "root_terminal"))
        self.status = self.enterContext(patch.object(stock, "status", return_value=OWNER))
        self.notice = self.enterContext(patch.object(operator_mail, "deploy"))
        self.enterContext(patch.object(console.secrets, "token_hex", return_value=REQUEST))
        self.enterContext(patch.object(daily, "enabled", return_value=True))
        self.review = review()
        self.plan = self.enterContext(patch.object(daily, "plan", return_value=self.review))
        self.apply = self.enterContext(patch.object(daily, "apply", return_value="release-completed"))
        self.native_apply = self.enterContext(patch.object(stock, "apply"))
        self.readback = self.enterContext(patch.object(stock, "readback"))
        self.confirm = self.enterContext(patch.object(console, "_confirm", return_value="y"))

    def dispatch(self, intent="deploy"):
        return console.dispatch(intent, self.admit, 1)

    def test_one_confirmation_for_exact_daily_review(self):
        self.assertEqual(self.dispatch(), 0)
        self.plan.assert_called_once_with(REQUEST)
        self.confirm.assert_called_once()
        self.apply.assert_called_once_with(self.review)
        self.native_apply.assert_not_called()
        self.assertIn(TARGET, self.output.getvalue())
        self.assertIn("20260101000000_SyntheticMigration", self.output.getvalue())
        self.assertIn("release-completed", self.output.getvalue())

    def test_legacy_route_leaves_consent_with_the_native_preparer(self):
        self.native_apply.return_value = "release-completed"
        with patch.object(daily, "enabled", return_value=False), \
                patch.object(stock, "plan", return_value=self.review.native), \
                patch.object(console, "_flush_input") as flush:
            self.assertEqual(self.dispatch(), 0)
        self.confirm.assert_not_called()
        self.apply.assert_not_called()
        flush.assert_called_once()
        self.native_apply.assert_called_once_with(self.review.native, TARGET)

    def test_cancel_does_not_apply(self):
        for token in ("", "n", "\x1b", "y yes"):
            with self.subTest(token=token):
                self.confirm.return_value = token
                self.assertEqual(self.dispatch(), 1)
        self.apply.assert_not_called()
        self.notice.assert_not_called()

    def test_owner_generation_rechecked_after_fresh_confirmation(self):
        self.status.side_effect = [OWNER, OWNER, {**OWNER, "generation": 2}]
        self.assertEqual(self.dispatch(), 3)
        self.confirm.assert_called_once()
        self.apply.assert_not_called()

    def test_hold_safe_and_no_fallback_to_legacy(self):
        self.plan.side_effect = daily.DailyHold("release")
        self.assertEqual(self.dispatch(), 3)
        self.confirm.assert_not_called()
        self.apply.assert_not_called()
        self.native_apply.assert_not_called()

    def test_exception_after_apply_uses_receipt_without_retry(self):
        self.apply.side_effect = OSError("private runtime command")
        self.readback.return_value = "live-intent"
        self.assertEqual(self.dispatch(), 3)
        self.apply.assert_called_once_with(self.review)
        self.readback.assert_called_once_with(self.review.native)
        self.assertIn(REQUEST, self.output.getvalue())
        self.assertNotIn("private runtime command", self.output.getvalue())

    def test_receipt_intent_only_reads_named_request(self):
        self.confirm.return_value = REQUEST
        receipt = stock.DeployReceipt(REQUEST, TARGET, 1, BOOT, 1, "e" * 64, "release-completed")
        with patch.object(stock, "inspect_receipt", return_value=receipt) as inspect:
            self.assertEqual(self.dispatch("deploy-receipt"), 0)
            inspect.assert_called_once_with(REQUEST)
        self.plan.assert_not_called()
        self.apply.assert_not_called()
        self.assertIn(REQUEST, self.output.getvalue())

    def test_backup_cannot_write_after_operator_withdrawal(self):
        backend = console.ops.backup
        self.confirm.return_value = "BACKUP"
        self.admit.side_effect = [None, Blocked("owner withdrawn")]
        proposal = {"plan": {"request": REQUEST}, "identity": {"release": TARGET}}
        with patch.object(backend, "open_controller"), patch.object(backend, "plan", return_value=proposal), \
                patch.object(backend, "apply") as write:
            self.assertEqual(self.dispatch("backup"), 3)
            write.assert_not_called()

    def test_stale_writes_hidden_while_receipts_available(self):
        self.status.return_value = {**OWNER, "active": REQUEST, "operation_state": "running-or-unresolved"}
        with patch.object(console, "_observe", return_value=None):
            card = console.snapshot()
        self.assertNotIn("deploy", card["allowed"])
        self.assertIn("deploy-receipt", card["allowed"])
        self.assertIn("storage", card["allowed"])
        self.assertEqual(card["active"], REQUEST)
        with self.assertRaises(Blocked):
            self.dispatch()
        self.plan.assert_not_called()


if __name__ == "__main__":
    unittest.main()
