import json
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import balance
import calibrate

P = "chromium"
F = "e2e/example.spec.ts"


def key(file, *title):
    return balance.token([P, file, *title])


class SchedulingTests(unittest.TestCase):
    def allocate(self, keys, history=None, independent=None):
        return balance.allocate(keys, {P: 2}, history or {}, {}, independent or set())

    def test_orders_by_measured_cost_then_balances_and_is_deterministic(self):
        keys = [key(F, t) for t in ("a", "b", "c", "d")]
        costs = {F: {balance.token([t]): [None, None, n, None]
                     for t, n in zip(("a", "b", "c", "d"), (30, 20, 20, 10))}}
        bins, diag = self.allocate(keys, costs, {F})
        self.assertEqual(self.allocate(reversed(keys), costs, {F}), (bins, diag))
        self.assertEqual([40, 40], [b["predictedMs"] for b in bins.values()])
        self.assertEqual(sorted(keys), sorted(k for b in bins.values() for k in b["keys"]))
        self.assertEqual([], diag[P]["unknownKeys"])

    def test_new_file_and_renamed_case_enter_with_nonzero_weights(self):
        new = key("e2e/new.spec.ts", "new")
        renamed = key(F, "renamed")
        costs = {F: {balance.token(["old"]): [None, None, 3000, None]}}
        bins, diag = self.allocate([new, renamed], costs)
        self.assertEqual({3000, 10000}, {b["predictedMs"] for b in bins.values()})
        self.assertEqual({new, renamed}, set(diag[P]["unknownKeys"]))

    def test_nested_or_ambiguous_titles_keep_full_file_atomic(self):
        for title in (["dependent group", "A"], ["A \u203a B"], ["new\nline"], [" padded "]):
            keys = [key(F, *title), key(F, "ordinary"), key("e2e/other.spec.ts", "other")]
            bins, _ = self.allocate(keys, independent={F})
            bucket = next(b for b in bins.values() if keys[0] in b["keys"])
            self.assertEqual([F[4:]], bucket["selectors"])
            self.assertEqual(sorted(keys[:2]), bucket["keys"])

    def test_unknown_serial_file_never_splits_and_no_empty_shards(self):
        with self.assertRaisesRegex(ValueError, "Empty shard"):
            self.allocate([key(F, "serial", "1"), key(F, "serial", "2")])

    def test_source_change_invalidates_review_even_when_titles_stay_flat(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "e2e").mkdir()
            (root / F).write_bytes(b"fixture\r\n")
            with patch.dict(balance.INDEPENDENT, {F: sha256(b"fixture\n").hexdigest()}, clear=True):
                self.assertEqual({F}, balance.audited_files(root))
                (root / F).write_bytes(b"fixture\nbeforeAll();\n")
                self.assertEqual(set(), balance.audited_files(root))

    def test_no_cache_fallback_does_not_change_membership(self):
        with tempfile.TemporaryDirectory() as tmp:
            empty = balance.load_history(Path(tmp) / "missing.json")
            keys = [key(F, "a"), key("e2e/other.spec.ts", "b")]
            bins, _ = self.allocate(keys, empty)
            self.assertEqual(sorted(keys), sorted(k for b in bins.values() for k in b["keys"]))

    def test_archived_failed_cancelled_or_partial_runs_not_used(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for status, conclusion in (("completed", "cancelled"), ("completed", "failure"), ("in_progress", None)):
                (root / "run.json").write_text(json.dumps(dict(status=status, conclusion=conclusion, event="push", headBranch="PROD2")))
                with self.assertRaisesRegex(ValueError, "not a successful"):
                    calibrate.collect(root)
            (root / "run.json").write_text(json.dumps(dict(status="completed", conclusion="success",
                 event="push", headBranch="PROD2", databaseId=1, attempt=1, headSha="a"*40)))
            (root / "browser-plan-1").mkdir()
            (root / "browser-plan-1/plan.json").write_text(json.dumps(dict(identity=["a"*40,"1","1"], shards={})))
            with self.assertRaisesRegex(ValueError, "shard set"):
                calibrate.collect(root)


if __name__ == "__main__":
    unittest.main()
