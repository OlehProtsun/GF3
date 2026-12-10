import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import ci


SHA = "a" * 40
RUN_ID = 101


def run(status="completed", conclusion="success", **fields):
    return {
        "databaseId": RUN_ID,
        "headSha": SHA,
        "status": status,
        "conclusion": conclusion,
        "url": "https://github.com/example/GF3/actions/runs/101",
        "attempt": 2,
        "event": "push",
        "workflowDatabaseId": 15,
        "workflowName": "CI",
        **fields,
    }


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.seconds = 0

    def sleep(self, seconds):
        self.seconds += seconds

    def run_monitor(self, args, responses):
        stdout = io.StringIO()
        with (
            patch.object(ci.time, "monotonic", lambda: self.seconds),
            patch.object(ci.time, "sleep", side_effect=self.sleep) as sleep,
            patch.object(ci.subprocess, "run", side_effect=responses) as process,
            contextlib.redirect_stdout(stdout),
        ):
            code = ci.main(args)
        return code, json.loads(stdout.getvalue()), process.call_args_list, sleep.call_count

    @staticmethod
    def ok(payload):
        return subprocess.CompletedProcess([], 0, json.dumps(payload), "")

    @staticmethod
    def output(stdout="", stderr="", code=0):
        return subprocess.CompletedProcess([], code, stdout, stderr)

    def test_exact_commit_lookup_polls_existing_run_and_lists_pinned_jobs(self):
        code, result, calls, sleeps = self.run_monitor(
            ["--sha", SHA, "--workflow", "ci.yml", "--event", "push", "--repo", "example/GF3"],
            [
                self.ok([run()]),
                self.ok(run("queued", "")),
                self.ok(run("in_progress", "")),
                self.ok(run()),
                self.ok(run(jobs=[{"name": "Build and test", "status": "completed", "conclusion": "success"}])),
            ],
        )
        self.assertEqual((code, result["state"], result["run_id"], result["sha"]), (0, "completed", RUN_ID, SHA))
        self.assertEqual(result["jobs"][0]["conclusion"], "success")
        self.assertEqual(sleeps, 2)
        self.assertEqual(self.seconds, 30)
        commands = [call.args[0] for call in calls]
        self.assertEqual(
            commands[0],
            ["gh", "run", "list", "--commit", SHA, "--limit", "2", "--json", ci.IDENTITY_FIELDS,
             "--workflow", "ci.yml", "--event", "push", "--repo", "example/GF3"],
        )
        self.assertEqual(commands[-1][0:6], ["gh", "run", "view", str(RUN_ID), "--attempt", "2"])
        self.assertTrue(all(call.kwargs["timeout"] <= 30 for call in calls))
        self.assertTrue(all(command[:3] in (["gh", "run", "list"], ["gh", "run", "view"]) for command in commands))

    def test_ambiguous_lookup_requires_explicit_selection(self):
        code, result, calls, _ = self.run_monitor(
            ["--sha", SHA],
            [self.ok([{"databaseId": RUN_ID, "headSha": SHA}, {"databaseId": 102, "headSha": SHA}])],
        )
        self.assertEqual((code, result["state"]), (2, "error"))
        self.assertIn("Multiple runs", result["error"])
        self.assertEqual(len(calls), 1)

    def test_run_id_checks_local_head_before_reporting_success(self):
        code, result, calls, _ = self.run_monitor(
            ["--run-id", str(RUN_ID)],
            [self.output(SHA + "\n"), self.ok(run(headSha="b" * 40))],
        )
        self.assertEqual(calls[0].args[0], ["git", "rev-parse", "--verify", "HEAD"])
        self.assertEqual((code, result["state"]), (2, "error"))
        self.assertIn("identity mismatch", result["error"])
        self.assertNotIn("conclusion", result)

    def test_failed_attempt_preserves_local_failed_log_and_reports_safe_errors(self):
        jobs = [
            {"databaseId": 201, "name": "Build", "status": "completed", "conclusion": "failure"},
            {"databaseId": 202, "name": "Smoke", "status": "completed", "conclusion": "timed_out"},
            {"databaseId": 203, "name": "Publish", "status": "completed", "conclusion": "skipped"},
        ]
        log = "Build\tTests\t##[error]Assertion failed\nBuild\tTests\tCleaning up\n"
        with tempfile.TemporaryDirectory() as temp_dir:
            log_root = Path(temp_dir) / ".gf3-agent" / "ci-logs"
            with patch.object(ci, "LOG_ROOT", log_root):
                code, result, calls, _ = self.run_monitor(
                    ["--run-id", str(RUN_ID), "--sha", SHA],
                    [
                        self.ok(run(conclusion="failure")),
                        self.ok(run(conclusion="failure", jobs=jobs)),
                        self.output(log),
                        self.output(stderr="HTTP 404: log deleted", code=1),
                    ],
                )
            path = Path(result["jobs"][0]["log_path"])
            self.assertEqual(path.parent, log_root)
            self.assertEqual(path.read_bytes(), log.encode("utf-8"))
        self.assertEqual((code, result["state"], result["conclusion"]), (1, "completed", "failure"))
        self.assertNotIn("Assertion failed", json.dumps(result))
        self.assertIn("HTTP 404", result["jobs"][1]["logs_error"])
        self.assertNotIn("log_path", result["jobs"][1])
        self.assertNotIn("errors", result["jobs"][2])
        self.assertEqual(
            [call.args[0][-3:] for call in calls[-2:]], [["--job", "201", "--log-failed"], ["--job", "202", "--log-failed"]],
        )

    def test_log_write_error_preserves_failure_without_copying_log_text(self):
        job = {"databaseId": 201, "name": "Build", "status": "completed", "conclusion": "failure"}
        with tempfile.TemporaryDirectory() as temp_dir:
            log_root = Path(temp_dir) / "existing-file"
            log_root.touch()
            with patch.object(ci, "LOG_ROOT", log_root):
                code, result, _, _ = self.run_monitor(
                    ["--run-id", str(RUN_ID), "--sha", SHA],
                    [
                        self.ok(run(conclusion="failure")),
                        self.ok(run(conclusion="failure", jobs=[job])),
                        self.output("##[error]Failed\n"),
                    ],
                )
        self.assertEqual((code, result["conclusion"]), (1, "failure"))
        item = result["jobs"][0]
        self.assertNotIn("##[error]Failed", json.dumps(result))
        self.assertEqual("Could not save the local CI job log", item["log_write_error"])
        self.assertNotIn("log_path", item)

    def test_pending_timeout_retains_run_id_and_caps_last_sleep(self):
        code, result, calls, sleeps = self.run_monitor(
            ["--run-id", str(RUN_ID), "--sha", SHA, "--interval", "15", "--timeout", "19"],
            [self.ok(run("queued", "")), self.ok(run("in_progress", ""))],
        )
        self.assertEqual((code, result["state"], result["run_id"], result["status"]), (124, "pending", RUN_ID, "in_progress"))
        self.assertEqual((self.seconds, sleeps), (19, 2))
        self.assertEqual([call.kwargs["timeout"] for call in calls], [19, 4])
        self.assertNotIn("conclusion", result)

    def test_network_and_subprocess_errors_retry_then_recover(self):
        code, result, _, sleeps = self.run_monitor(
            ["--run-id", str(RUN_ID), "--sha", SHA],
            [
                self.output(stderr="HTTP 503: Service Unavailable", code=1),
                subprocess.TimeoutExpired(["gh"], 30),
                self.ok(run()),
                self.ok(run(jobs=[{"name": "Build", "status": "completed", "conclusion": "success"}])),
            ],
        )
        self.assertEqual((code, result["state"], sleeps), (0, "completed", 2))

    def test_persistent_network_error_is_bounded_and_never_green(self):
        code, result, calls, sleeps = self.run_monitor(
            ["--run-id", str(RUN_ID), "--sha", SHA],
            [self.output(stderr="dial tcp: connection reset", code=1)] * 3,
        )
        self.assertEqual((code, result["state"], len(calls), sleeps), (2, "error", 3, 2))
        self.assertIn("GitHub connection failed", result["error"])

    def test_auth_failure_and_bad_json_are_immediate_errors(self):
        for response, message in (
            (self.output(stderr="HTTP 401: Bad credentials", code=1), "HTTP 401"),
            (self.output("unrecognized output"), "invalid JSON"),
        ):
            with self.subTest(message=message):
                code, result, calls, sleeps = self.run_monitor(["--run-id", str(RUN_ID), "--sha", SHA], [response])
                self.assertEqual((code, result["state"], len(calls), sleeps), (2, "error", 1, 0))
                self.assertIn(message, result["error"])

    def run_release(self, responses, local=None, branches=None, gaps=None, args=None, hosted=None, browser=None):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(ci, "workflow_text", return_value=""),
            patch.object(ci, "release_push_branches", return_value=branches or {"PROD2"}),
            patch.object(ci, "release_jobs", return_value=["Build and test", "Browser regression (chromium-1)"]),
            patch.object(ci, "behavior_gaps", return_value=gaps or []),
            patch.object(ci.Monitor, "local_identity", side_effect=local or [(SHA, "PROD2", False)] * 2),
            patch.object(ci.Monitor, "browser_gaps", return_value=browser or []),
            patch.dict(sys.modules, {"release_proof": SimpleNamespace(hosted_gaps=lambda *args: hosted or [])}),
        ):
            return self.run_monitor(["--release", "--evidence-dir", directory, *(args or [])], responses)

    @staticmethod
    def release_run(**overrides):
        return {
            "id": RUN_ID, "head_sha": SHA, "head_branch": "PROD2", "path": ci.RELEASE_PATH,
            "event": "push", "run_attempt": 3, "status": "completed", "conclusion": "success",
            **overrides,
        }

    @staticmethod
    def release_jobs(*names, **overrides):
        return {"total_count": len(names), "jobs": [
            {"name": name, "status": "completed", "conclusion": "success",
             "head_sha": SHA, "run_id": RUN_ID, **overrides} for name in names
        ]}

    def test_release_checks_exact_latest_attempt_and_complete_jobs(self):
        selected = self.release_run()
        code, result, calls, sleeps = self.run_release([
            self.ok({"total_count": 1, "workflow_runs": [selected]}),
            self.ok(self.release_run(status="in_progress", conclusion=None)),
            self.ok(selected),
            self.ok(self.release_jobs("Build and test", "Browser regression (chromium-1)")),
            self.ok(selected),
        ])
        self.assertEqual((code, result["state"], result["attempt"], sleeps), (0, "completed", 3, 1))
        self.assertEqual((result["event"], result["workflow"]), ("push", "ci.yml"))
        self.assertIn("head_sha=" + SHA, calls[0].args[0])
        self.assertIn(f"repos/{ci.RELEASE_REPO}/actions/runs/{RUN_ID}/attempts/3/jobs", calls[-2].args[0])

    def test_release_declines_absent_runs_without_polling(self):
        code, result, calls, sleeps = self.run_release([self.ok({"total_count": 0, "workflow_runs": []})])
        self.assertEqual((code, result["state"], len(calls), sleeps), (2, "no_run", 1, 0))
        self.assertIn("full", result["local_fallback"])

    def test_release_declines_unsupported_branch_dirty_checkout_or_uncovered_behavior(self):
        for options, state in (
            ({"local": [(SHA, "dev08.12.2026", False)]}, "not_eligible"),
            ({"local": [(SHA, "PROD2", True)]}, "dirty_checkout"),
            ({"gaps": [{"behavior": "Fast Approve"}]}, "incomplete"),
        ):
            with self.subTest(state=state):
                code, report, calls, _ = self.run_release([], **options)
                self.assertEqual((code, report["state"], len(calls)), (2, state, 0))

    def test_release_declines_good_diagnostic_wrong_sha_or_stale_attempt(self):
        for overrides in (
            {"event": "workflow_dispatch"}, {"path": ".github/workflows/browser-diagnostics.yml"},
            {"head_sha": "b" * 40}, {"id": 99}, {"run_attempt": 2},
        ):
            with self.subTest(overrides=overrides):
                code, report, calls, _ = self.run_release([self.ok(self.release_run(**overrides))],
                                                          args=["--run-id", str(RUN_ID), "--attempt", "3"])
                self.assertEqual((code, report["state"], len(calls)), (2, "error", 1))

    def test_release_rejects_missing_shard_duplicate_skip_and_checkout_drift(self):
        selected = self.release_run()
        names = ("Build and test", "Browser regression (chromium-1)")
        for payload, local, state in (
            (self.release_jobs(names[0]), None, "incomplete"),
            (self.release_jobs(*names, names[1]), None, "incomplete"),
            (self.release_jobs(*names, conclusion="skipped"), None, "incomplete"),
            (self.release_jobs(*names, run_attempt=2), None, "error"),
            (self.release_jobs(*names), [(SHA, "PROD2", False), (SHA, "PROD2", True)], "stale_checkout"),
        ):
            with self.subTest(payload=payload, state=state):
                code, report, _, _ = self.run_release([self.ok(selected), self.ok(payload), self.ok(selected)],
                                                       args=["--run-id", str(RUN_ID)], local=local)
                self.assertEqual((code, report["state"]), (2, state))

    def test_release_declines_attempt_changed_during_collection(self):
        code, report, _, _ = self.run_release([
            self.ok(self.release_run()), self.ok(self.release_jobs("Build and test", "Browser regression (chromium-1)")),
            self.ok(self.release_run(run_attempt=4)),
        ], args=["--run-id", str(RUN_ID)])
        self.assertEqual((code, report["state"]), (2, "error"))

    def test_green_jobs_do_not_substitute_for_current_attempt_behavior_evidence(self):
        selected = self.release_run()
        code, report, _, _ = self.run_release([
            self.ok(selected),
            self.ok(self.release_jobs("Build and test", "Browser regression (chromium-1)")),
            self.ok(selected),
        ], args=["--run-id", str(RUN_ID)], hosted=["Backend: receipt is missing"],
            browser=["Fast Approve: case is missing"])
        self.assertEqual((code, report["state"], report["conclusion"]), (2, "incomplete", "success"))
        self.assertEqual(report["behavioral_gaps"], ["Fast Approve: case is missing", "Backend: receipt is missing"])

    def test_lookup_no_run_and_attempt_without_jobs_are_not_green(self):
        code, report, _, sleeps = self.run_monitor(["--sha", SHA], [self.ok([])])
        self.assertEqual((code, report["state"], sleeps), (2, "no_run", 0))
        code, report, _, _ = self.run_monitor(
            ["--run-id", str(RUN_ID), "--sha", SHA], [self.ok(run()), self.ok(run(jobs=[]))])
        self.assertEqual((code, report["state"]), (2, "incomplete"))

    def test_lookup_rejects_workflow_or_event_change(self):
        for overrides in ({"event": "workflow_dispatch"}, {"workflowDatabaseId": 88}):
            with self.subTest(overrides=overrides):
                code, report, _, _ = self.run_monitor(
                    ["--sha", SHA, "--workflow", "ci.yml", "--event", "push"],
                    [self.ok([run()]), self.ok(run(**overrides))])
                self.assertEqual((code, report["state"]), (2, "error"))

    def test_browser_behavior_proof_uses_current_attempt_plan_and_excludes_skips(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scripts = root / "FrontEnd/scripts/ci-browser"
            scripts.mkdir(parents=True)
            (scripts / "shards.py").write_text('SHARDS = {"chromium": 1}', encoding="utf-8")
            browser_cases = [json.dumps(["chromium", path.removeprefix("FrontEnd/"), title])
                             for path, title in ci.RELEASE_CASES.values() if path.endswith(".ts")]
            (scripts / "intentional-skips.json").write_text(json.dumps({browser_cases[0]: ["Manual skip"]}),
                                                            encoding="utf-8")
            monitor = ci.Monitor(SimpleNamespace(timeout=10, run_id=RUN_ID, sha=SHA))
            evidence = root / "evidence"

            def download(*args, **kwargs):
                artifact = Path(args[args.index("--dir") + 1])
                self.assertIn("browser-plan-3", args)
                (artifact / "plan.json").write_text(json.dumps({
                    "identity": [SHA, str(RUN_ID), "3"], "shards": {"chromium-1": browser_cases},
                }), encoding="utf-8")

            with patch.object(monitor, "gh", side_effect=download):
                self.assertEqual(monitor.browser_gaps(root, SHA, RUN_ID, 3, evidence),
                                 ["Fast Approve: no non-skipped case in the qualified browser plan"])
                with self.assertRaisesRegex(ci.MonitorError, "another SHA"):
                    monitor.browser_gaps(root, "b" * 40, RUN_ID, 3, evidence)


if __name__ == "__main__":
    unittest.main()
