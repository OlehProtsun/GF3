import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

import ci
import profiles
import unittest_junit


class ProfileTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="GF3 profile ")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.evidence = self.root / "some evidence"
        self.write("FrontEnd/scripts/ci-browser/shards.py", 'SHARDS = {"chromium": 2, "webkit": 1}\n')
        self.write(ci.RELEASE_PATH, "on:\n  push:\n    branches: [main, master, DEV2, PROD2]\n"
                   "  pull_request:\n\njobs:\n" + "".join(
                       f'  {name}:\n    name: {label}\n'
                       "    if: github.event_name == 'push' && github.ref == 'refs/heads/PROD2'\n"
                       "    steps:\n      - run: python3 shards.py verify\n"
                       for name, label in ((job, "Browser regression (${{ matrix.shard }})"
                                            if job == "browser-shards" else job)
                                           for job in ci.RELEASE_JOB_IDS)
                   ))

    def write(self, name, content=""):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def test_gfctl_profile_is_local_only_and_auto_selected(self):
        self.write("tools/gfctl/tests/test_core.py")
        for profile in ("targeted", "gfctl"):
            [step] = profiles.plan(self.root, profile, ["tools/gfctl/gfctl/core/state.py"], self.evidence)
            self.assertEqual(step["name"], "gfctl-local")
            self.assertEqual(step["argv"][-1], "tools/gfctl/tests")
            self.assertEqual(step["reports"], [["junit", str(self.evidence / "gfctl-local.xml")]])
            self.assertEqual(step["env"]["PYTHONPATH"], str(self.root / "tools/gfctl"))
        self.assertIn("gfctl-local", [row["name"] for row in
                                   profiles.plan(self.root, "full", [], self.evidence)])

    def test_gfctl_and_app_change_cannot_hide_backend_regression(self):
        test = "GF3.Tests/EmployeeHeroThemeTests.cs"
        self.write(test)
        steps = profiles.plan(self.root, "targeted", [test, "tools/gfctl/gfctl/core/state.py"], self.evidence)
        self.assertEqual([step["name"] for step in steps], ["gfctl-local", "backend-EmployeeHeroThemeTests"])

    def test_targeted_css_uses_adjacent_test_and_preserves_space_arguments(self):
        test = "FrontEnd/src/features/workspace/Panel.test.tsx"
        self.write(test)
        steps = profiles.plan(self.root, "targeted", ["FrontEnd/src/features/workspace/Panel.module.css"], self.evidence)
        self.assertEqual([step["name"] for step in steps], ["frontend-unit"])
        self.assertEqual(steps[0]["argv"][-1], test.removeprefix("FrontEnd/"))
        self.assertEqual(steps[0]["reports"], [["vitest", str(self.evidence / "frontend-unit.json")]])
        self.assertIn(str(self.evidence / "frontend-unit.json"), steps[0]["argv"])

    def test_frontend_shared_and_tool_metadata_do_not_require_backend_or_docker(self):
        steps = profiles.plan(self.root, "targeted",
                              ["FrontEnd/src/shared/i18n/uk.json", "scripts/agent/check.py", "docs/agent-workflow.md"],
                              self.evidence)
        self.assertEqual([step["name"] for step in steps],
                         ["agent-tools", "frontend-lint", "frontend-unit", "frontend-types"])

    def test_backend_change_selects_controller_and_integration_suites(self):
        source = "GF3.WebApi/Controllers/ManagerNotepadController.cs"
        for path in profiles.TEST_MAP[source]:
            self.write(path)
        steps = profiles.plan(self.root, "targeted", [source], self.evidence)
        self.assertEqual([step["name"] for step in steps], [
            "backend-ManagerNotepadControllerTests", "backend-ManagerNotepadEditSessionTests",
        ])
        self.assertTrue(all(step["reports"][0][0] == "trx" for step in steps))

    def test_explicit_focus_runs_only_existing_supported_test(self):
        focus = "GF3.Tests/Auth/ManagerWorkspaceSignalRTests.cs"
        self.write(focus)
        steps = profiles.plan(self.root, "targeted", ["unknown"], self.evidence, focus.replace("/", "\\"))
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0]["name"], "backend-ManagerWorkspaceSignalRTests")
        self.assertIn("Category!=LocalOnly&FullyQualifiedName~.ManagerWorkspaceSignalRTests.", steps[0]["argv"])
        with self.assertRaises(ValueError):
            profiles.plan(self.root, "targeted", [], self.evidence, "../outside.test.ts")

    def test_unknown_root_path_expands_and_every_browser_shard_has_distinct_evidence(self):
        targeted = profiles.plan(self.root, "targeted", ["unknown"], self.evidence)
        full = profiles.plan(self.root, "full", [], self.evidence)
        self.assertEqual(targeted, full)
        names = {step["name"] for step in full}
        self.assertTrue({"backend", "frontend-unit", "host-guard", "browser-smoke", "browser-chromium-1",
                         "browser-chromium-2", "browser-webkit-1", "docker-local-image"} <= names)
        reports = [report[1] for step in full for report in step["reports"]]
        self.assertEqual(len(set(reports)), len(reports))
        replanned = profiles.plan(self.root, "full", [], self.root / "other evidence")
        self.assertEqual([step["name"] for step in full], [step["name"] for step in replanned])

    def test_release_expected_jobs_match_workflow_and_matrix(self):
        [step] = profiles.plan(self.root, "release", [], self.evidence)
        self.assertEqual(step["ci_identity"], {"event": "push", "workflow": "ci.yml"})
        self.assertEqual(step["required_jobs"][-3:], ["Browser regression (chromium-1)",
                                                    "Browser regression (chromium-2)", "Browser regression (webkit-1)"])
        self.assertEqual(ci.release_push_branches(ci.workflow_text(self.root)), {"main", "master", "DEV2", "PROD2"})

    def test_browser_wrapper_loads_sibling_modules_without_external_pythonpath(self):
        import sys

        self.write("FrontEnd/scripts/ci-browser/gf3_fixture_sibling.py", "VALUE = 42\n")
        self.write("FrontEnd/scripts/ci-browser/shards.py", "from gf3_fixture_sibling import VALUE\n")
        original_path = list(sys.path)
        self.addCleanup(sys.modules.pop, "gf3_fixture_sibling", None)
        _, planner = profiles.load_browser_shards(self.root / "FrontEnd")
        self.assertEqual(planner.VALUE, 42)
        self.assertEqual(sys.path, original_path)

    def test_vitest_exit_zero_with_missing_discovered_suite_is_rejected(self):
        path1, path2 = (self.write(name) for name in ("Panel.test.tsx", "Other.test.tsx"))
        report = self.root / "test.json"
        report.with_suffix(".discovery.json").write_text(json.dumps([{"file": str(path)} for path in (path1, path2)]))
        report.write_text(json.dumps({"numTotalTests": 1, "testResults": [
            {"name": str(path1), "assertionResults": [{"status": "passed"}]},
        ]}))
        with patch.object(profiles.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)):
            with self.assertRaisesRegex(ValueError, "omit discovered"):
                profiles.complete_vitest(report, [])

    def test_unittest_reports_successful_case_identity(self):
        self.write("sample/test_sample.py", "import unittest\nclass Case(unittest.TestCase):\n"
                   "    def test_success(self): self.assertTrue(True)\n")
        report = self.root / "result.xml"
        self.assertEqual(unittest_junit.run(report, str(self.root / "sample")), 0)
        self.assertEqual(ElementTree.parse(report).find("./testcase").get("name"), "test_success")


if __name__ == "__main__":
    unittest.main()
