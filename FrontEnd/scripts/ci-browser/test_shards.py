import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import shards


class ShardEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.plan = root / "plan"
        self.report = root / "reports"
        self.shard = self.report / "browser-report-1-test-1"
        self.plan.mkdir()
        self.shard.mkdir(parents=True)
        self.record = {"status": "expected", "expectedStatus": "passed", "projectName": "test",
                       "annotations": [], "results": [{"status": "passed"}]}
        self.spec = {"file": "case.spec.ts", "title": "case", "tests": [self.record]}
        self.evidence = {"errors": [], "suites": [{"specs": [self.spec]}]}
        self.identity = ["a" * 40, "123", "1"]
        self.key = json.dumps(["test", "e2e/case.spec.ts", "case"], separators=(",", ":"))
        self.plan_document = {"identity": self.identity, "shards": {"test-1": [self.key]}}
        self.stamp = {"identity": self.identity, "shard": "test-1"}
        shards.write(self.plan / "discovery.json", self.evidence)
        self.blob = self.shard / "blob/test-1.zip"
        self.blob.parent.mkdir()
        self.blob.touch()

    def verify(self):
        shards.write(self.plan / "plan.json", self.plan_document)
        shards.write(self.shard / "identity.json", self.stamp)
        shards.write(self.shard / "results.json", self.evidence)
        with patch.object(shards, "identity", return_value=self.identity), patch.object(shards, "selected_shards", return_value={"test": 1}):
            shards.verify(self.plan, self.report)

    def test_wall_lab_counts_do_not_change_release_contract(self):
        env = dict(GF3_WALL_LAB="optimized", GITHUB_REPOSITORY_ID="1086715477", GF3_FULL="true",
                   GITHUB_REF="refs/heads/codex/gf3-r4-ci-wall-lab", GITHUB_EVENT_NAME="workflow_dispatch")
        self.assertEqual(list(shards.selected_shards(env).values()), [5, 5, 3, 3])
        self.assertEqual(list(shards.selected_shards(dict(env, GF3_WALL_LAB="control")).values()), [4, 4, 2, 2])
        self.assertEqual(shards.selected_shards({}), shards.SHARDS)
        for key, value in (("GITHUB_EVENT_NAME", "push"), ("GITHUB_REF", "refs/heads/PROD2"),
                           ("GITHUB_REPOSITORY_ID", "99"), ("GF3_FULL", "false"), ("GF3_WALL_LAB", "unreviewed")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                shards.selected_shards(dict(env, **{key: value}))

    def test_passes_exact_evidence(self):
        self.verify()

    def test_rejects_other_commit_run_or_attempt(self):
        for index, replacement in enumerate(("b" * 40, "124", "2")):
            with self.subTest(position=index):
                other = self.identity.copy()
                other[index] = replacement
                self.stamp["identity"] = other
                with self.assertRaisesRegex(ValueError, "Wrong commit, run or attempt"):
                    self.verify()

    def test_rejects_partial_plan(self):
        self.plan_document["shards"]["test-1"] = []
        with self.assertRaisesRegex(ValueError, "do not partition"):
            self.verify()

    def test_rejects_duplicate_test(self):
        self.evidence["suites"][0]["specs"].append(self.spec)
        with self.assertRaisesRegex(ValueError, "Duplicate test"):
            self.verify()

    def test_rejects_missing_test(self):
        self.spec["title"] = "different case"
        with self.assertRaisesRegex(ValueError, "Unexpected, omitted or duplicated tests"):
            self.verify()

    def test_rejects_wrong_shard_name_even_when_number_matches(self):
        self.plan_document["shards"] = {"other-1": [self.key]}
        with self.assertRaisesRegex(ValueError, "absent or replaced"):
            self.verify()

    def test_rejects_foreign_profile_before_evaluating_proof(self):
        self.record["projectName"] = "wrong-profile"
        shards.write(self.plan / "discovery.json", self.evidence)
        self.plan_document["shards"]["test-1"] = [next(iter(shards.inventory(self.evidence)))]
        with self.assertRaisesRegex(ValueError, "wrong execution profile"):
            self.verify()

    def test_rejects_missing_artifact_directory(self):
        self.shard = self.shard.rename(self.shard.with_name("browser-report-2-test-1"))
        with self.assertRaisesRegex(ValueError, "differ from the planned"):
            self.verify()

    def test_rejects_missing_merge_report(self):
        self.blob.unlink()
        with self.assertRaisesRegex(ValueError, "no unique merged-report input"):
            self.verify()

    def test_rejects_rerun_and_unapproved_skip(self):
        self.record["results"].append({"status": "failed"})
        with self.assertRaisesRegex(ValueError, "only attempt"):
            self.verify()
        self.record.update(status="skipped", expectedStatus="skipped", annotations=[{"type": "skip", "description": "missing"}])
        with self.assertRaisesRegex(ValueError, "Unexpected skip"):
            self.verify()
