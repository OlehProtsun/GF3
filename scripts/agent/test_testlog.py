import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import testlog


class TestLogTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.directory = Path(workspace.name)

    def write(self, name, content):
        path = self.directory / name
        path.write_text(content, encoding="utf-8")
        return path

    def run_capture(self, *arguments):
        stdout = io.StringIO()
        with patch.object(testlog, "LOG_ROOT", self.directory / "logs"), contextlib.redirect_stdout(stdout):
            exit_code = testlog.main(["run", *arguments])
        return exit_code, json.loads(stdout.getvalue())

    def test_run_preserves_exit_code_and_full_log_when_report_is_invalid(self):
        code = ("from pathlib import Path; import sys; "
                "Path('broken.trx').write_text('<'); print('Error: assertion failed'); "
                "print('Expected: 2'); print('Actual: 3'); print('   at Example.Test()'); sys.exit(7)")
        exit_code, summary = self.run_capture("--cwd", str(self.directory), "--report", "trx=broken.trx",
                                              "--", sys.executable, "-c", code)
        self.assertEqual(exit_code, 7)
        self.assertEqual(summary["exit_code"], 7)
        self.assertIn("Could not parse trx", summary["warnings"][0])
        self.assertEqual(summary["failures"][0]["expected"], "2")
        self.assertEqual(summary["failures"][0]["actual"], "3")
        self.assertNotIn("Example.Test", json.dumps(summary))
        full = json.loads(Path(summary["full_report_path"]).read_text(encoding="utf-8"))
        self.assertEqual(full["failures"][0]["stack_trace"], ["at Example.Test()"])
        log = Path(full["log_path"])
        self.assertIn("Actual: 3", log.read_text(encoding="utf-8"))

    def test_zero_tests_and_stale_report_do_not_verify_selection(self):
        self.write("old.xml", "<testsuites><testcase name='Old'/></testsuites>")
        exit_code, summary = self.run_capture("--cwd", str(self.directory), "--expect-tests",
                                              "--report", "junit=old.xml", "--", sys.executable,
                                              "-c", "print('No tests found')")
        self.assertEqual(exit_code, 2)
        self.assertFalse(summary["tests_selected"])
        self.assertFalse(summary["tests_executed"])
        self.assertFalse(summary["test_check_passed"])
        self.assertEqual(summary["counts"]["total"], 0)
        self.assertTrue(any("did not produce or update" in warning for warning in summary["warnings"]))

    def test_all_skipped_fails_expected_check_while_retaining_runner_exit(self):
        exit_code, summary = self.run_capture(
            "--expect-tests", "--", sys.executable, "-c", "print('Tests 4 skipped (4)')",
        )
        self.assertEqual(exit_code, 2)
        self.assertEqual(summary["exit_code"], 0)
        self.assertEqual(summary["counts"], testlog.counts(0, 0, 4))
        self.assertTrue(summary["tests_selected"])
        self.assertFalse(summary["tests_executed"])
        self.assertFalse(summary["test_check_passed"])
        self.assertIn("no positive execution count", summary["warnings"][0])

    def test_text_counts_alone_do_not_pass_expected_tests(self):
        log = self.write("full.log", "Tests 2 passed | 1 skipped (3)")
        summary = testlog.summarize(log, 0, [], expect_tests=True)
        self.assertEqual(summary["counts"]["executed"], 2)
        self.assertFalse(summary["test_check_passed"])

    def test_trx_inconclusive_execution_does_not_pass_test_check(self):
        trx = self.write("run.trx", """<TestRun><ResultSummary>
          <Counters total="3" executed="2" passed="1" failed="0" notExecuted="1" inconclusive="1"/>
          </ResultSummary></TestRun>""")
        summary = testlog.summarize(self.write("full.log", ""), 0, [("trx", trx)], expect_tests=True)
        self.assertEqual(summary["counts"], testlog.counts(1, 0, 1, total=3, executed=2))
        self.assertTrue(summary["tests_executed"])
        self.assertFalse(summary["test_check_passed"])

    def test_total_budget_bounds_many_groups_and_preserves_existing_artifacts(self):
        cases = "".join(
            f"<testcase name='Case{index}'><failure message='Failure {index} {'x' * 200}'/></testcase>"
            for index in range(80)
        )
        report = self.write("junit.xml", f"<testsuite>{cases}</testsuite>")
        log_text = "Error: runner exited"
        log = self.write("full.log", log_text)
        stdout = io.StringIO()
        with patch.object(testlog, "LOG_ROOT", self.directory / "logs"), contextlib.redirect_stdout(stdout):
            status = testlog.main(["summarize", "--exit-code", "9", "--max-report-bytes", "1200",
                                   "--report", f"junit={report}", str(log)])
        self.assertEqual(status, 9)
        self.assertLessEqual(len(stdout.getvalue().encode("ascii")) + len(testlog.os.linesep) - 1, 1200)
        preview = json.loads(stdout.getvalue())
        self.assertTrue(preview["report_truncated"])
        self.assertGreater(len(preview["failures"]), 0)
        self.assertGreater(preview["omitted_failure_groups"], 0)
        full = json.loads(Path(preview["full_report_path"]).read_text(encoding="utf-8"))
        self.assertEqual(len(full["failures"]), 81)
        self.assertEqual(preview["omitted_failure_groups"] + len(preview["failures"]), len(full["failures"]))
        self.assertEqual(Path(full["log_path"]).read_text(encoding="utf-8"), log_text)
        self.assertEqual(Path(full["report_paths"][0]).read_text(encoding="utf-8"), f"<testsuite>{cases}</testsuite>")

    def test_ci_preview_preserves_diagnostic_groups_and_local_details(self):
        codes = [f"TS{2300 + index}" for index in range(12)]
        marker = "SYNTHETIC_PRIVATE_DETAIL"
        noise = "\n".join(f"   at frame{index}({'x' * 600})" for index in range(15))
        log_text = "\n".join(
            f"src/Example.ts(3,10): error {code}: {marker} {'помилка ' * 60}\n{noise}"
            for code in codes
        )
        log = self.write("compiler.log", log_text)
        stdout = io.StringIO()
        with patch.object(testlog, "LOG_ROOT", self.directory / "logs"), contextlib.redirect_stdout(stdout):
            status = testlog.main(["summarize", "--exit-code", "1", str(log)])

        self.assertEqual(status, 1)
        compact = stdout.getvalue()
        self.assertLessEqual(len(compact.encode("ascii")) + len(testlog.os.linesep) - 1,
                             testlog.DEFAULT_REPORT_BYTES)
        self.assertNotIn(marker, compact)
        preview = json.loads(compact)
        self.assertEqual(preview["omitted_failure_groups"], 0)
        self.assertEqual(len(preview["failures"]), len(codes))
        full = json.loads(Path(preview["full_report_path"]).read_text(encoding="utf-8"))
        for index, (code, group) in enumerate(zip(codes, preview["failures"]), start=1):
            self.assertEqual(group["id"], index)
            self.assertEqual(group["lines"], [f"Diagnostic {code}"])
            self.assertIn(marker, full["failures"][index - 1]["message"])
            self.assertEqual(len(full["failures"][index - 1]["stack_trace"]), 15)
        self.assertEqual(log.read_text(encoding="utf-8"), log_text)

    def evidence_call(self, *args):
        stdout = io.StringIO()
        with patch.object(testlog, "LOG_ROOT", self.directory / "logs"), contextlib.redirect_stdout(stdout):
            exit_code = testlog.main(args)
        serialized = stdout.getvalue()
        return exit_code, json.loads(serialized), serialized

    def test_evidence_selects_group_and_category_without_dumping_other_details(self):
        log = self.write("compiler.log", "src/a.ts: error TS2300: α private-first\n"
                                        "src/b.ts: error TS2301: β private-second\n")
        code, compact, output = self.evidence_call("summarize", "--exit-code", "1", str(log))
        self.assertEqual(code, 1)
        self.assertEqual(compact["next"], "answer_if_sufficient")
        self.assertEqual(compact["coverage"], {"status": "recognized", "recognized_groups": 2,
                                               "unclassified_groups": 0, "parser_warnings": 0})
        self.assertNotIn("private-", output)
        report = compact["full_report_path"]
        status, verified, _ = self.evidence_call("evidence", report)
        self.assertEqual(status, 0)
        self.assertEqual(verified["source_state"], "matches")
        self.assertEqual(verified["exit_code"], 1)
        status, matched, _ = self.evidence_call("evidence", report, "--code", "ts2301")
        self.assertEqual(status, 0)
        self.assertEqual(matched["group_ids"], [2])
        status, group, output = self.evidence_call("evidence", report, "--group", "2")
        self.assertEqual(status, 0)
        self.assertEqual(group["group"]["lines"], ["Diagnostic TS2301"])
        self.assertNotIn("private-", output)
        status, detail, output = self.evidence_call("evidence", report, "--group", "2", "--field", "message")
        self.assertEqual(status, 0)
        self.assertIn("β private-second", detail["value"])
        self.assertNotIn("private-first", output)
        self.assertEqual(self.evidence_call("evidence", report, "--group", "3")[:2],
                         (2, {"error": "unknown_group"}))

    def test_evidence_category_search_includes_secondary_error_types(self):
        log = self.write("compiler.log", "Failed Demo.Test [1 ms]\nAssertionError: a\nTypeError: b\n")
        _, compact, _ = self.evidence_call("summarize", "--exit-code", "1", str(log))
        status, match, _ = self.evidence_call("evidence", compact["full_report_path"], "--code", "TypeError")
        self.assertEqual(status, 0)
        self.assertEqual(match["group_ids"], [1])

    def test_evidence_bounded_lines_preserve_unicode_and_numbering_after_long_line(self):
        log = self.write("compiler.log", "α first\n" + "Ж" * 80000 + "\nβ third\n")
        _, compact, _ = self.evidence_call("summarize", "--exit-code", "1", str(log))
        report = compact["full_report_path"]
        status, selected, output = self.evidence_call("evidence", report, "--lines", "2", "3",
                                                      "--max-report-bytes", "4096")
        self.assertEqual(status, 0)
        self.assertLessEqual(len(output.encode("ascii")) + len(testlog.os.linesep) - 1, 4096)
        self.assertEqual([line["line"] for line in selected["lines"]], [2, 3])
        self.assertTrue(selected["lines"][0]["truncated"])
        self.assertEqual(selected["lines"][1], {"line": 3, "text": "β third", "truncated": False})
        self.assertEqual(self.evidence_call("evidence", report, "--lines", "2", "42")[:2],
                         (2, {"error": "line_range_requires_1_to_40_lines"}))

    def test_evidence_stale_source_fails_after_same_length_edit(self):
        log = self.write("compiler.log", "error TS2300: a\n")
        _, compact, _ = self.evidence_call("summarize", "--exit-code", "1", str(log))
        report = compact["full_report_path"]
        self.write("compiler.log", "error TS2300: b\n")
        status, verified, _ = self.evidence_call("evidence", report)
        self.assertEqual(status, 2)
        self.assertEqual(verified["source_state"], "changed")
        self.assertEqual(self.evidence_call("evidence", report, "--lines", "1", "1")[:2],
                         (2, {"error": "source_changed"}))
        status, detail, _ = self.evidence_call("evidence", report, "--group", "1", "--field", "message")
        self.assertEqual(status, 0)
        self.assertTrue(detail["value"].endswith(": a"))

    def test_unknown_format_and_invalid_encoding_are_marked_for_review(self):
        log = self.directory / "unclassified.log"
        log.write_bytes(b"synthetic unknown failure \xff")
        status, compact, output = self.evidence_call("summarize", "--exit-code", "1", str(log))
        self.assertEqual(status, 1)
        self.assertEqual(compact["next"], "inspect_targeted")
        self.assertEqual(compact["coverage"], {"status": "review_needed", "recognized_groups": 0,
                                               "unclassified_groups": 1, "parser_warnings": 1})
        self.assertNotIn("synthetic unknown", output)
        status, compact, _ = self.evidence_call("summarize", "--exit-code", "0", "--expect-tests", str(log))
        self.assertEqual(status, 2)
        self.assertFalse(compact["test_check_passed"])

    def test_opaque_zero_exit_is_not_marked_as_recognized(self):
        log = self.write("opaque.log", "unclassified output\n")
        status, compact, _ = self.evidence_call("summarize", "--exit-code", "0", str(log))
        self.assertEqual(status, 0)
        self.assertEqual(compact["coverage"]["status"], "review_needed")
        self.assertIsNone(compact["test_check_passed"])

    def test_long_report_paths_do_not_break_budget(self):
        log = self.write("opaque.log", "unclassified output\n")
        summary = testlog.summarize(log, 0, [], track_source=True)
        for size in (668, 1600):
            summary["full_report_path"] = "x" * size
            preview = testlog.compact_summary(summary, 1024)
            self.assertLessEqual(len(testlog.compact_json(preview)) + len(testlog.os.linesep), 1024)

    def test_evidence_bounds_long_fields_and_restricts_report_directory(self):
        log = self.write("compiler.log", "error TS2300: start " + "Ж" * 80000 + " tail\n")
        _, compact, _ = self.evidence_call("summarize", "--exit-code", "1", str(log))
        report = compact["full_report_path"]
        status, detail, output = self.evidence_call("evidence", report, "--group", "1", "--field", "message",
                                                    "--max-report-bytes", "1024")
        self.assertEqual(status, 0)
        self.assertTrue(detail["truncated"])
        self.assertIn("start", detail["value"])
        self.assertTrue(detail["value"].endswith("tail"))
        self.assertLessEqual(len(output.encode("ascii")) + len(testlog.os.linesep) - 1, 1024)
        forged = self.write("outside.json", "{}")
        self.assertEqual(self.evidence_call("evidence", str(forged))[:2],
                         (2, {"error": "report_outside_local_log_directory"}))

    def test_omitted_group_preview_directs_agent_to_targeted_evidence(self):
        log = self.write("compiler.log", "".join(f"error TS{2300 + i}: synthetic\n" for i in range(25)))
        _, compact, output = self.evidence_call("summarize", "--exit-code", "1", str(log),
                                                "--max-report-bytes", "1024")
        self.assertLessEqual(len(output.encode("ascii")) + len(testlog.os.linesep) - 1, 1024)
        self.assertEqual(compact["next"], "inspect_targeted")
        self.assertEqual(compact["coverage"]["recognized_groups"], 25)
        self.assertGreater(compact["omitted_failure_groups"], 0)
        status, newest, _ = self.evidence_call("evidence", compact["full_report_path"], "--group", "25")
        self.assertEqual(status, 0)
        self.assertEqual(newest["group"]["lines"], ["Diagnostic TS2324"])

    def test_long_failures_keep_full_artifacts_and_bound_console_previews(self):
        diff = "Expected: first" + "e" * 8000 + "last\nActual: first" + "a" * 8000 + "last"
        detail = "Failure: " + "x" * 5000 + "\n" + diff
        stack = "\n".join(f"   at frame{i}({'.' * 1000})" for i in range(20))
        log_text = "\n".join(f"Failed Spec.{name} [1 ms]\n{detail}\n{stack}" for name in ("One", "Two"))
        raw = self.write("input.log", log_text)
        code = ("from pathlib import Path; import sys; "
                "sys.stdout.write(Path(sys.argv[1]).read_text()); sys.exit(7)")
        exit_code, preview = self.run_capture("--", sys.executable, "-c", code, str(raw))

        self.assertEqual(exit_code, 7)
        self.assertLess(len(json.dumps(preview)), 5200)
        self.assertEqual(len(preview["failures"]), 1)
        failure = preview["failures"][0]
        self.assertEqual(len(failure["test_ids"]), 2)
        self.assertNotIn("Spec.One", json.dumps(preview))
        self.assertNotIn("expected", failure)
        self.assertNotIn("actual", failure)
        full_summary = json.loads(Path(preview["full_report_path"]).read_text(encoding="utf-8"))
        log = Path(full_summary["log_path"])
        self.assertEqual(log.read_text(encoding="utf-8"), log_text)
        full = full_summary["failures"][0]
        self.assertEqual(len(full["stack_trace"]), 20)
        self.assertGreater(len(full["expected"]), 8000)

    def test_trx_uses_run_counters_and_groups_matching_failures(self):
        xml = self.write("run.trx", """<TestRun xmlns="http://microsoft.com/schemas/VisualStudio/TeamTest/2010">
          <Times start="2026-01-01T10:00:00.1234567+01:00" finish="2026-01-01T10:00:01.1234567+01:00"/>
          <Results>
            <UnitTestResult testName="Test.One" outcome="Failed">
              <Output><ErrorInfo><Message>Assert.Equal() Failure
Expected: 1
Actual:   2</Message><StackTrace>   at Test.Verify()</StackTrace></ErrorInfo></Output>
            </UnitTestResult>
            <UnitTestResult testName="Test.Two" outcome="Failed">
              <Output><ErrorInfo><Message>Assert.Equal() Failure
Expected: 1
Actual:   2</Message><StackTrace>   at Test.Verify()</StackTrace></ErrorInfo></Output>
            </UnitTestResult>
          </Results>
          <ResultSummary><Counters total="4" passed="1" failed="2" notExecuted="1"/></ResultSummary>
        </TestRun>""")
        summary = testlog.summarize(self.write("full.log", ""), 1, [("trx", xml)])
        self.assertEqual(summary["counts"], {"total": 4, "executed": 3, "passed": 1, "failed": 2, "skipped": 1})
        self.assertEqual(summary["duration_seconds"], 1)
        self.assertTrue(summary["tests_selected"])
        self.assertEqual(len(summary["failures"]), 1)
        group = summary["failures"][0]
        self.assertEqual(group["tests"], ["Test.One", "Test.Two"])
        self.assertEqual((group["expected"], group["actual"]), ("1", "2"))

    def test_junit_counts_nested_cases_once_and_reports_suite_time(self):
        xml = self.write("junit.xml", """<testsuites time="0.75">
          <testsuite><testsuite><testcase name="passes"/><testcase name="skipped"><skipped/></testcase>
          <testcase classname="Suite" name="fails"><failure message="runtime error">at File</failure></testcase>
          </testsuite></testsuite></testsuites>""")
        summary = testlog.summarize(self.write("full.log", ""), 1, [("junit", xml)])
        self.assertEqual(summary["counts"], {"total": 3, "executed": 2, "passed": 1, "failed": 1, "skipped": 1})
        self.assertEqual(summary["duration_seconds"], 0.75)
        self.assertEqual(summary["failures"][0]["tests"], ["Suite.fails"])

    def test_playwright_keeps_project_names_and_counts_flaky_tests_as_passed(self):
        data = {
            "stats": {"expected": 1, "flaky": 1, "unexpected": 1, "skipped": 1, "duration": 900},
            "suites": [{"title": "test.spec.ts", "suites": [{"title": "login", "specs": [{
                "title": "redirects", "tests": [
                    {"projectName": "webkit", "status": "unexpected", "results": [{
                        "errors": [{"message": "unexpected redirect", "expected": "/", "actual": "/error"}],
                    }]},
                    {"projectName": "chromium", "status": "flaky", "results": [
                        {"errors": [{"message": "temporary failure"}]}, {"errors": []},
                    ]},
                ],
            }]}]}],
        }
        report = self.write("report.json", json.dumps(data))
        summary = testlog.summarize(self.write("full.log", ""), 1, [("playwright", report)])
        self.assertEqual(summary["counts"], {"total": 4, "executed": 3, "passed": 2, "failed": 1, "skipped": 1})
        self.assertEqual(summary["duration_seconds"], 0.9)
        self.assertEqual(len(summary["failures"]), 1)
        group = summary["failures"][0]
        self.assertEqual(group["tests"], ["[webkit] test.spec.ts › login › redirects"])
        self.assertEqual(group["actual"], "/error")

    def test_vitest_json_reads_failure_payload_and_counts(self):
        data = {
            "numTotalTests": 3, "numPassedTests": 1, "numFailedTests": 1, "numTodoTests": 1,
            "testResults": [{"assertionResults": [{
                "fullName": "component rerenders",
                "status": "failed",
                "failureMessages": ["AssertionError: failure\nExpected: true\nReceived: false\n ❯ component.test:3"],
            }]}],
        }
        report = self.write("vitest.json", json.dumps(data))
        summary = testlog.summarize(self.write("full.log", "Tests 1 failed | 1 passed | 1 todo (3)\n"
                                                            "Duration  536ms (transform 20ms)"), 1,
                                    [("vitest", report)])
        self.assertEqual(summary["counts"], {"total": 3, "executed": 2, "passed": 1, "failed": 1, "skipped": 1})
        self.assertEqual(summary["duration_seconds"], 0.536)
        group = summary["failures"][0]
        self.assertEqual(group["tests"], ["component rerenders"])
        self.assertEqual(group["actual"], "false")
        self.assertEqual(group["stack_trace"], ["❯ component.test:3"])

    def test_github_actions_text_keeps_dotnet_and_build_diagnostics(self):
        content = """
2026-12-09T12:00:00.1234Z   Failed Namespace.Update [12 ms]
2026-12-09T12:00:00.1234Z   Error Message:
2026-12-09T12:00:00.1234Z    Assert.Equal() failure
2026-12-09T12:00:00.1234Z Expected: Updated
2026-12-09T12:00:00.1234Z Actual: NotUpdated
2026-12-09T12:00:00.1234Z   Stack Trace:
2026-12-09T12:00:00.1234Z    at Namespace.Update()
2026-12-09T12:00:00.1234Z Failed!  - Failed: 1, Passed: 5, Skipped: 2, Total: 8, Duration: 2 s
Frontend\tBuild\t2026-12-09T12:00:00.1234Z ##[error]src/app.ts(1,1): error TS2345: Argument of type string.
Frontend\tBuild\t2026-12-09T12:00:00.1234Z   Type 'string' is not assignable to type 'number'.
Frontend\tCleanup\t2026-12-09T12:00:00.1234Z Cleaning up temporary files.
"""
        summary = testlog.summarize(self.write("full.log", content), 1, [])
        self.assertEqual(summary["counts"], {"total": 8, "executed": 6, "passed": 5, "failed": 1, "skipped": 2})
        self.assertEqual(summary["duration_seconds"], 2)
        first, second = summary["failures"]
        self.assertEqual(first["tests"], ["Namespace.Update"])
        self.assertEqual(first["actual"], "NotUpdated")
        self.assertIn("TS2345", second["message"])
        self.assertIn("not assignable", second["details"])
        self.assertNotIn("Cleaning up", second["details"])

    def test_playwright_text_keeps_failure_name_and_total(self):
        log = self.write("full.log", """Running 3 tests using 1 worker
  1) [chromium] › tests.spec.ts:1:1 › fails ───
    Error: expect(received).toBe(expected)
    Expected: 1
    Received: 0
      at app.spec.ts:4
  1 failed
  1 skipped
  1 passed (1.2s)
""")
        summary = testlog.summarize(log, 1, [])
        self.assertEqual(summary["counts"], {"total": 3, "executed": 2, "passed": 1, "failed": 1, "skipped": 1})
        self.assertEqual(summary["duration_seconds"], 1.2)
        self.assertEqual(summary["failures"][0]["tests"], ["[chromium] › tests.spec.ts:1:1 › fails"])

    def execute(self, script, reports=(), kind="test", **options):
        return testlog.execute_step({
            "name": "sample", "kind": kind, "argv": [sys.executable, "-c", script],
            "cwd": str(self.directory), "reports": [
                (fmt, self.directory / path) for fmt, path in reports
            ], **options,
        }, self.directory / "run evidence")

    def test_step_requires_fresh_positive_structured_execution_for_each_report(self):
        passing = "<testsuite tests='2' skipped='1'><testcase name='Pass'/><testcase name='Skip'><skipped/></testcase></testsuite>"
        write = f"from pathlib import Path; Path('first.xml').write_text({passing!r})"
        result = self.execute(write, [("junit", "first.xml")])
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["counts"], {**testlog.counts(1, 0, 1), "flaky": 0})
        stale = self.execute("print('1 passed')", [("junit", "first.xml")])
        self.assertEqual(stale["status"], "stale")
        self.assertNotEqual(stale["evidence_path"], result["evidence_path"])
        partial = self.execute(write, [("junit", "first.xml"), ("junit", "other.xml")])
        self.assertEqual(partial["status"], "incomplete")
        self.assertEqual(partial["unexecuted"][0]["report"], 2)
        no_report = self.execute("print('99 passed')")
        self.assertEqual(no_report["status"], "incomplete")
        self.assertIsNone(no_report["counts"])

    def test_step_rejects_empty_inconsistent_or_invalid_reports(self):
        for content, reason in [
            ("<testsuite tests='0'/>", "no-executed-tests"),
            ("<testsuite tests='1' skipped='1'><testcase name='Skip'><skipped/></testcase></testsuite>", "no-executed-tests"),
            ("<testsuite tests='2'><testcase name='Pass'/></testsuite>", "invalid"),
            ("<testsuite>", "invalid"),
        ]:
            with self.subTest(content=content):
                result = self.execute(f"from pathlib import Path; Path('first.xml').write_text({content!r})",
                                      [("junit", "first.xml")])
                self.assertEqual(result["status"], "incomplete")
                self.assertEqual(result["unexecuted"][0]["reason"], reason)
                self.assertFalse(result["autofix_eligible"])

    def test_copied_old_json_report_is_stale_even_with_a_new_file_timestamp(self):
        data = {"startTime": 1, "numTotalTests": 1, "numPassedTests": 1, "numFailedTests": 0,
                "testResults": [{"assertionResults": [{"fullName": "passes", "status": "passed"}]}]}
        result = self.execute(f"from pathlib import Path; Path('report.json').write_text({json.dumps(data)!r})",
                              [("vitest", "report.json")])
        self.assertEqual(result["status"], "stale")
        self.assertFalse(result["autofix_eligible"])

    def test_step_sanitizes_packet_and_keeps_every_unique_log_error_in_evidence(self):
        report = ("<testsuite tests='1' failures='1'><testcase name='Employee Sample Person'>"
                  "<failure message='AssertionError: employee@example.test secret=magic'>Expected: 2\n"
                  "Actual: 3</failure></testcase></testsuite>")
        script = ("from pathlib import Path; import sys; "
                  f"Path('result.xml').write_text({report!r}); "
                  "print('Error: proprietary data'); print('Error: another unique error'); sys.exit(1)")
        result = self.execute(script, [("junit", "result.xml")], reproduce_argv=["py", "runner.py", "test"])
        self.assertEqual(result["status"], "defect")
        self.assertTrue(result["autofix_eligible"])
        packet = result["failure_packet"]
        self.assertEqual(packet["group_count"], 3)
        self.assertEqual(packet["groups"][0]["expected"], "2")
        self.assertEqual(packet["groups"][0]["actual"], "3")
        self.assertEqual(packet["groups"][0]["lines"], ["AssertionError"])
        self.assertEqual(packet["reproduce_argv"], ["py", "runner.py", "test"])
        compact = testlog.compact_json(result)
        for private_data in ("employee@example.test", "Sample Person", "magic", "proprietary"):
            self.assertNotIn(private_data, compact)
        full = json.loads(Path(result["evidence_path"]).read_text())
        self.assertIn("Sample Person", full["failures"][0]["tests"][0])
        self.assertIn("another unique error", full["failures"][2]["message"])
        measurement = result["measurement"]
        self.assertEqual(measurement["raw_log_bytes"], Path(full["full_log_path"]).stat().st_size)
        self.assertEqual(measurement["compact_summary_bytes"], len(compact.encode("ascii")))
        self.assertEqual(measurement["raw_log_unique_error_groups_saved"], 2)
        partial_failure = self.execute(script, [("junit", "result.xml"), ("junit", "missing.xml")])
        self.assertEqual(partial_failure["status"], "incomplete")
        self.assertFalse(partial_failure["autofix_eligible"])

    def test_step_distinguishes_environment_timeout_cancellation_and_build(self):
        for script, options, status in [
            ("raise OSError('spawn EPERM')", {}, "environment"),
            ("import time; time.sleep(2)", {"timeout": 0.1}, "timeout"),
            ("import sys; sys.exit(130)", {}, "cancelled"),
            ("print('Build succeeded')", {"kind": "build"}, "success"),
            ("import sys; print('src/app.ts: error TS2345: bad argument'); sys.exit(1)",
             {"kind": "build"}, "defect"),
        ]:
            with self.subTest(status=status):
                result = self.execute(script, **options)
                self.assertEqual(result["status"], status)
                self.assertFalse(result["autofix_eligible"])

    def test_public_test_identity_requires_an_explicit_allowlist(self):
        test_name = "Example.RejectInvalidInput"
        report = f"<testsuite><testcase name='{test_name}'><failure>Expected: false</failure></testcase></testsuite>"
        script = ("from pathlib import Path; import sys; "
                  f"Path('result.xml').write_text({report!r}); sys.exit(1)")
        result = self.execute(script, [("junit", "result.xml")], public_test_names=[test_name])
        self.assertEqual(result["failure_packet"]["groups"][0]["tests"], [test_name])

    def test_offensive_failure_is_ineligible_for_autofix(self):
        report = "<testsuite><testcase name='security check'><failure>Exploit development</failure></testcase></testsuite>"
        script = ("from pathlib import Path; import sys; "
                  f"Path('result.xml').write_text({report!r}); sys.exit(1)")
        result = self.execute(script, [("junit", "result.xml")])
        self.assertEqual(result["status"], "defect")
        self.assertFalse(result["autofix_eligible"])

    def test_ci_requires_push_identity_and_a_successful_job(self):
        sha = "a" * 40
        data = {"sha": sha, "event": "push", "workflow": "ci.yml", "run_id": 10, "attempt": 2,
                "status": "completed", "state": "completed", "conclusion": "success",
                "jobs": [{"name": "frontend", "conclusion": "success", "status": "completed"}]}
        options = {"kind": "ci", "sha": sha, "required_jobs": ["frontend"],
                   "ci_identity": {"event": "push", "workflow": "ci.yml", "run_id": 10, "attempt": 2}}
        result = self.execute(f"print({json.dumps(data)!r})", **options)
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["ci_identity"]["attempt"], 2)
        data["jobs"][0]["conclusion"] = "skipped"
        gap = self.execute(f"print({json.dumps(data)!r})", **options)
        self.assertEqual(gap["status"], "incomplete")
        self.assertEqual(gap["unexecuted"], ["frontend"])
        data["attempt"] = 1
        self.assertEqual(self.execute(f"print({json.dumps(data)!r})", **options)["status"], "stale")


if __name__ == "__main__":
    unittest.main()
