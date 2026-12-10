import contextlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import release_proof


class ReleaseProofTests(unittest.TestCase):
    sha = "a" * 40

    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.frontend = self.root / "FrontEnd"
        self.frontend.mkdir()
        self.env = {"GITHUB_SHA": self.sha, "GITHUB_RUN_ID": "42", "GITHUB_RUN_ATTEMPT": "3",
                    "GITHUB_WORKSPACE": str(self.root)}

    def backend(self, skip=(), alter_class=False):
        report = self.root / "backend.trx"
        root = ET.Element("TestRun", xmlns="http://microsoft.com/schemas/VisualStudio/TeamTest/2010")
        results, definitions = ET.SubElement(root, "Results"), ET.SubElement(root, "TestDefinitions")
        cases = release_proof.backend_cases()
        for index, (behavior, (class_name, method)) in enumerate(cases.items()):
            key = str(index)
            name = f"{class_name}.{method}"
            ET.SubElement(results, "UnitTestResult", testId=key, testName=name,
                          outcome="NotExecuted" if behavior in skip else "Passed")
            unit = ET.SubElement(definitions, "UnitTest", id=key)
            ET.SubElement(unit, "TestMethod", name=method,
                          className=f"GF3.Tests.Other.{class_name.rsplit('.', 1)[-1]}" if alter_class else class_name)
        summary = ET.SubElement(root, "ResultSummary")
        ET.SubElement(summary, "Counters", total=str(len(cases)), passed=str(len(cases) - len(skip)),
                      failed="0", notExecuted=str(len(skip)))
        ET.ElementTree(root).write(report)
        return report

    def frontend_reports(self, expected, observed):
        tests = [{"name": str(self.frontend / path),
                  "assertionResults": [{"fullName": "Private test name", "status": status}]}
                 for path, status in observed]
        data = {"success": True, "numTotalTests": len(tests),
                "numPassedTests": sum(status == "passed" for _, status in observed),
                "numFailedTests": 0, "numPendingTests": sum(status == "pending" for _, status in observed),
                "testResults": tests}
        report, inventory = self.root / "frontend.json", self.root / "inventory.json"
        report.write_text(json.dumps(data), encoding="utf-8")
        inventory.write_text(json.dumps([{"file": str(self.frontend / path)} for path in expected]),
                             encoding="utf-8")
        return report, inventory

    def write(self, layer, report, inventory=None):
        proof = self.root / layer / "proof.json"
        with patch.dict(release_proof.os.environ, self.env, clear=True):
            release_proof.write_receipt(layer, report, proof, inventory, self.root)
        return proof

    def valid_receipts(self):
        backend = self.write("backend", self.backend())
        report, inventory = self.frontend_reports(["src/feature.test.ts"], [("src/feature.test.ts", "passed")])
        frontend = self.write("frontend", report, inventory)
        return {"backend": backend, "frontend": frontend}

    def test_backend_receipt_real_case_names_and_exact_identity(self):
        proof = json.loads(self.write("backend", self.backend()).read_text())
        self.assertEqual(proof["passed_cases"], sorted(release_proof.backend_cases()))
        self.assertEqual(proof["counts"]["passed"], len(proof["passed_cases"]))
        self.assertEqual(release_proof.receipt_gaps(proof, "backend", self.sha, 42, 3), [])
        self.assertIn("identity", release_proof.receipt_gaps(proof, "backend", self.sha, 42, 2)[0])

    def test_backend_matching_display_name_without_passed_required_definition_is_insufficient(self):
        case = next(iter(release_proof.backend_cases()))
        for report in (lambda: self.backend(skip=(case,)), lambda: self.backend(alter_class=True)):
            with self.assertRaisesRegex(release_proof.ProofError, "Backend behavior evidence missing"):
                self.write("backend", report())

    def test_frontend_proof_qualifies_exact_inventory_and_excludes_raw_data(self):
        one, two = "src/unit one.test.ts", "src/two.test.ts"
        report, inventory = self.frontend_reports([one, two], [(two, "passed"), (one, "passed")])
        path = self.write("frontend", report, inventory)
        proof = json.loads(path.read_text())
        self.assertEqual(proof["files"]["expected"], 2)
        self.assertEqual(proof["files"]["executed"], 2)
        self.assertEqual(release_proof.receipt_gaps(proof, "frontend", self.sha, 42, 3), [])
        self.assertNotIn(one, path.read_text())
        self.assertNotIn("Private test name", path.read_text())

    def test_frontend_rejects_missing_duplicate_extra_empty_or_all_skipped_files(self):
        for expected, observed in (
            (["a", "b"], [("a", "passed")]),
            (["a"], [("a", "passed"), ("b", "passed")]),
            (["a", "a"], [("a", "passed")]),
            (["a"], [("a", "passed"), ("a", "passed")]),
            ([], []),
            (["a", "b"], [("a", "passed"), ("b", "pending")]),
        ):
            with self.subTest(expected=expected, observed=observed):
                report, inventory = self.frontend_reports(expected, observed)
                with self.assertRaises(release_proof.ProofError):
                    self.write("frontend", report, inventory)

    def test_cli_malformed_report_does_not_expose_details_or_write_a_receipt(self):
        report = self.root / "report.json"
        report.write_text("{Private test data", encoding="utf-8")
        proof = self.root / "proof.json"
        errors = io.StringIO()
        with patch.dict(release_proof.os.environ, self.env, clear=True), contextlib.redirect_stderr(errors):
            result = release_proof.main(["write", "frontend", str(report), str(proof)])
        self.assertEqual(result, 2)
        self.assertFalse(proof.exists())
        self.assertNotIn("Private", errors.getvalue())

    def test_download_reads_only_exact_attempt_artifacts_and_fails_closed(self):
        receipts = self.valid_receipts()

        def download(command, **kwargs):
            self.assertEqual(command[:6], ["gh", "run", "download", "42", "--repo", "OlehProtsun/GF3"])
            name = command[7]
            layer = name.split("-")[2]
            self.assertEqual(name, f"gf3-proof-{layer}-3")
            self.assertLessEqual(kwargs["timeout"], 10)
            folder = Path(command[9])
            folder.mkdir()
            (folder / "proof.json").write_bytes(receipts[layer].read_bytes())
            return subprocess.CompletedProcess(command, 0)

        def gaps():
            return release_proof.hosted_gaps(self.root, self.sha, 42, 3, self.root / "downloads",
                                             "OlehProtsun/GF3", 10)

        with patch.object(release_proof.subprocess, "run", side_effect=download) as mock:
            self.assertEqual(gaps(), [])
            self.assertEqual(mock.call_count, 2)
            proof = json.loads(receipts["frontend"].read_text())
            proof["attempt"] = 2
            receipts["frontend"].write_text(json.dumps(proof), encoding="utf-8")
            self.assertIn("frontend receipt identity", gaps()[0])

        with patch.object(release_proof.subprocess, "run", return_value=subprocess.CompletedProcess([], 1)):
            self.assertEqual(len(gaps()), 2)
            self.assertIn("gf3-proof-backend-3 unavailable", gaps()[0])

        with patch.object(release_proof.subprocess, "run", side_effect=subprocess.TimeoutExpired("gh", 10)):
            self.assertEqual(len(gaps()), 2)
            self.assertIn("CI time budget", gaps()[0])


if __name__ == "__main__":
    unittest.main()
