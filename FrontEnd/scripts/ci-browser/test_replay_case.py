from dataclasses import replace
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import replay_case as replay


def result(*, title="ordered media", profile="webkit-iphone-x", status="failed", groups=("notifications",)):
    case = {"status": "unexpected" if status != "passed" else "expected", "expectedStatus": "passed",
            "results": [{"status": status, "duration": 4321}], "projectName": profile}
    suite = {"specs": [{"title": title, "file": "media.spec.ts", "tests": [case]}]}
    for group in reversed(groups):
        suite = {"suites": [{"title": group, **suite}]}
    return {"suites": [suite], "errors": []}


class ExactDiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.report = result()
        self.key = next(iter(replay.inventory(self.report)))
        self.ref = replay.Case("a" * 40, "1234", "1", "push", "smoke", "webkit-iphone-x", "true",
                               replay.fingerprint(self.key))
        self.env = {"GITHUB_REPOSITORY": replay.REPO, "GITHUB_EVENT_NAME": "push", "GF3_FULL": "true",
                    "GF3_CHECK_ID": "99", "GF3_ARTIFACT_ID": "88", "GF3_ARTIFACT_DIGEST": "a" * 64}

    def test_round_trip_binds_source_run_attempt_sha_event_profile_and_flavor(self):
        self.assertEqual(self.ref, replay.Case.parse(self.ref.token()))
        for name, value in (("attempt", "2"), ("run", "1235"), ("sha", "b" * 40),
                            ("event", "pull_request"), ("scope", "webkit-iphone-x-1"), ("full", "false")):
            self.assertNotEqual(self.ref.token(), replace(self.ref, **{name: value}).token())
        self.assertNotEqual(self.ref.config, replace(self.ref, scope="webkit-iphone-x-1").config)

    def test_rejects_bad_source_fields_and_wrong_shard_profile_pair(self):
        for name, value in (("attempt", "0"), ("run", "-1"), ("sha", "short"), ("event", "release"),
                            ("scope", "chromium-2"), ("profile", "webkit-laptop"), ("full", "maybe"),
                            ("case", self.ref.case.upper())):
            with self.subTest(field=name), self.assertRaises(ValueError):
                replace(self.ref, **{name: value}).token()
        with self.assertRaises(ValueError):
            replay.Case.parse(self.ref.token() + ".extra")

    def test_exact_discovery_rejects_duplicates_absence_and_different_project(self):
        self.assertEqual(self.key, replay.exact(self.report, self.ref))
        self.assertEqual(replay.selector(self.key), replay.DELIMITER.join(["media.spec.ts", "notifications", "ordered media"]))
        for invalid in [result(title="other"), result(profile="chromium"),
                        {"suites": self.report["suites"] * 2, "errors": []}]:
            with self.assertRaises(ValueError):
                replay.exact(invalid, self.ref)

    def test_literal_names_and_extra_real_cli_selections(self):
        for title in ("a [new] plan (A+B)?", "lock > unlock", "don't disturb"):
            key = next(iter(replay.inventory(result(title=title))))
            self.assertTrue(replay.selector(key).endswith(replay.DELIMITER + title))
        for title in ["first\nsecond", " leading", "a" + replay.DELIMITER + "b"]:
            with self.assertRaises(ValueError):
                replay.selector(next(iter(replay.inventory(result(title=title)))))
        others = {"suites": self.report["suites"] + result(title="other")["suites"], "errors": []}
        with self.assertRaisesRegex(ValueError, "extra"):
            replay.verify_one(others, self.key)

    def test_card_links_original_attempt_job_artifact_digest_and_exact_command_only(self):
        env = self.env
        rendered = replay.summary(self.report, "smoke", env, [self.ref.sha, self.ref.run, self.ref.attempt])
        for item in ["/runs/1234/attempts/1", "/runs/1234/job/99", "/runs/1234/artifacts/88",
                     self.ref.token(), "4321 ms", self.ref.sha[:4], env["GF3_ARTIFACT_DIGEST"],
                     "before", "never repairs a red release"]:
            self.assertIn(item, rendered)
        self.assertNotIn(" --grep ", rendered)
        self.assertIn("&lt;preview&gt;", replay.html_text("<preview>"))
        with self.assertRaises(ValueError):
            replay.summary(self.report, "smoke", {**env, "GITHUB_REPOSITORY": "other/repo"},
                           [self.ref.sha, self.ref.run, self.ref.attempt])

    def test_extra_shard_card_only_for_actual_optimized_dispatch(self):
        env = dict(self.env,GITHUB_REPOSITORY_ID="1086715477", GITHUB_REF="refs/heads/codex/gf3-r4-ci-wall-lab",
                   GITHUB_EVENT_NAME="workflow_dispatch",GF3_WALL_LAB="optimized")
        source=[self.ref.sha,self.ref.run,self.ref.attempt]
        target=replace(self.ref,scope="webkit-iphone-x-5",event="workflow_dispatch")
        self.assertIn(target.token(), replay.summary(self.report,target.scope,env,source))
        for bad in (dict(env,GF3_WALL_LAB="control"),dict(env,GITHUB_REF="refs/heads/PROD2")):
            with self.assertRaises(ValueError):replay.summary(self.report,target.scope,bad,source)

    def test_no_fake_case_for_successful_data_or_incomplete_run(self):
        source = [self.ref.sha, self.ref.run, self.ref.attempt]
        msg = replay.summary(result(status="passed"), "smoke", self.env, source)
        self.assertIn("No individual failure", msg)
        self.assertNotIn(replay.COMMAND, msg)
        with self.assertRaises(ValueError):
            replay.summary({"suites": [], "errors": ["interrupted"]}, "smoke", self.env, source)

    def test_checkout_guard_fails_before_tests_for_foreign_sha_dirty_tree_or_external_url(self):
        with patch.object(replay, "identity", return_value=["b" * 40, "local", "local"]):
            with self.assertRaisesRegex(ValueError, "Wrong checkout"):
                replay.current_checkout(self.ref)
        with patch.object(replay, "identity", return_value=[self.ref.sha, "", ""]):
            with patch.object(replay.subprocess, "check_output", return_value=" M local"), self.assertRaisesRegex(ValueError, "clean"):
                replay.current_checkout(self.ref)
            with patch.object(replay.subprocess, "check_output", return_value=""), \
                    patch.dict(replay.os.environ, {"PLAYWRIGHT_BASE_URL": "not-a-fixture"}), \
                    self.assertRaisesRegex(ValueError, "External"):
                replay.current_checkout(self.ref)

    def run_mock(self, final_status, *, list_only=False, duplicate=False):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            front = root / "FrontEnd"
            cli = front / "node_modules/@playwright/test/cli.js"
            cli.parent.mkdir(parents=True)
            cli.touch()
            invocations = []

            def runner(args, env, file, **kw):
                invocations.append((args, env["GF3_FULL"]))
                doc = result(status=final_status if file.name == "results.json" else "passed")
                if duplicate and file.name == "selection.json":
                    doc["suites"] += result(title="other")["suites"]
                replay.write(file, doc)
                return int(file.name == "results.json" and final_status == "failed")

            with patch.object(replay, "ROOT", root), patch.object(replay, "FRONTEND", front), \
                    patch.object(replay, "current_checkout"), patch.object(replay, "play", side_effect=runner), \
                    patch("sys.stdout", new_callable=io.StringIO):
                if duplicate or (final_status == "skipped" and not list_only):
                    with self.assertRaises(ValueError):
                        replay.replay(self.ref, list_only=list_only)
                    code = None
                else:
                    code = replay.replay(self.ref, list_only=list_only)
            receipt = replay.read(next(root.glob("GF3.Tests/TestResults/diagnostic/case-*/receipt.json")))
            return code, receipt, invocations

    def test_offline_saved_zip_binds_original_failure_without_extracting(self):
        import hashlib
        from zipfile import ZipFile

        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp, "original.zip")
            for title, attempt, status, expected in [
                    ("ordered media", "1", "failed", "ok"), ("ordered media", "2", "failed", "different checkout"),
                    ("other case", "1", "failed", "exactly one"), ("ordered media", "1", "passed", "no recorded failure")]:
                with self.subTest(title=title, attempt=attempt, status=status):
                    with ZipFile(path, "w") as archive:
                        archive.writestr("browser-smoke/identity.json", json.dumps({
                            "identity": [self.ref.sha, self.ref.run, attempt], "shard": "smoke"}))
                        archive.writestr("browser-smoke/results.json", json.dumps(result(title=title, status=status)))
                    digest = hashlib.sha256(path.read_bytes()).hexdigest()
                    if expected == "ok":
                        out = replay.verified_source(self.ref, path, digest)
                        self.assertEqual((out["purpose"], out["firstFailure"], out["traceReferencedByFirstFailure"]),
                                         ("diagnostic-only", "failed", False))
                        # A report copying its own claimed SHA is not a trusted digest of the original archive.
                        with self.assertRaisesRegex(ValueError, "digest mismatch"):
                            replay.verified_source(self.ref, path, "0" * 64)
                        with self.assertRaisesRegex(ValueError, "Missing, duplicate"):
                            replay.verified_source(replace(self.ref, scope="webkit-iphone-x-1"), path, digest)
                    else:
                        with self.assertRaisesRegex(ValueError, expected):
                            replay.verified_source(self.ref, path, digest)
            self.assertEqual(list(Path(temp).iterdir()), [path])


    def test_plan_never_executes_a_test(self):
        code, receipt, calls = self.run_mock("passed", list_only=True)
        self.assertEqual((code, receipt["state"], len(calls)), (0, "listed-not-executed", 2))
        self.assertTrue(all("--list" in args for args, _ in calls))

    def test_failures_do_not_become_success_or_retries_and_results_stay_separate(self):
        for status, expected_code, state in [("passed", 0, "passed-diagnostic-only"), ("failed", 1, "failed-diagnostic"),
                                             ("skipped", None, "incomplete")]:
            with self.subTest(status=status):
                code, receipt, calls = self.run_mock(status)
                self.assertEqual((code, receipt["state"], receipt["sourceReference"]), (expected_code, state, self.ref.token()))
                self.assertEqual(len([1 for args, _ in calls if "--list" not in args]), 1)
                self.assertIn("--trace=on", calls[-1][0])
                self.assertTrue(all("--config=playwright.smoke.config.ts" in args and full == "true" for args, full in calls))
        _, receipt, calls = self.run_mock("passed", duplicate=True)
        self.assertEqual((receipt["state"], len(calls)), ("incomplete", 2))


if __name__ == "__main__":
    unittest.main()
