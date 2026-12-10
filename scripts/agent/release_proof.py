#!/usr/bin/env python3
"""Write and verify compact, attempt-bound backend and frontend CI receipts."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET

from ci import RELEASE_CASES
from testlog import checked_report


LAYERS = ("backend", "frontend")
RECEIPT_NAME = "proof.json"
SHA = re.compile(r"[0-9a-f]{40}")
COUNT_KEYS = {"total", "executed", "passed", "failed", "skipped", "flaky"}


class ProofError(ValueError):
    """Error whose message contains only public release metadata."""


def backend_cases():
    return {behavior: (f"GF3.Tests.{Path(path).stem}", name)
            for behavior, (path, name) in RELEASE_CASES.items() if path.endswith(".cs")}


def github_identity():
    sha, run, attempt = (os.environ.get(name, "") for name in
                         ("GITHUB_SHA", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT"))
    if not SHA.fullmatch(sha) or not all(re.fullmatch(r"[1-9][0-9]{0,18}", text) for text in (run, attempt)):
        raise ProofError("GitHub SHA, run ID and attempt must identify the current job.")
    return sha, int(run), int(attempt)


def backend_passed_cases(report):
    root = ET.parse(report).getroot()
    for node in root.iter():
        node.tag = node.tag.rsplit("}", 1)[-1]
    definitions = {}
    for definition in root.findall("./TestDefinitions/UnitTest"):
        method = definition.find("TestMethod")
        key = definition.attrib["id"]
        if method is None or key in definitions:
            raise ProofError("Backend TRX has missing or duplicate test definitions.")
        definitions[key] = (method.attrib["className"], method.attrib["name"])
    passed = set()
    for row in root.findall("./Results/UnitTestResult"):
        if row.get("outcome") != "Passed":
            continue
        class_name, method = definitions[row.attrib["testId"]]
        passed.add((class_name, method))
    cases = backend_cases()
    missing = [behavior for behavior, case in cases.items() if case not in passed]
    if missing:
        raise ProofError("Backend behavior evidence missing: " + ", ".join(sorted(missing)))
    return sorted(cases)


def frontend_file(name, frontend):
    if not isinstance(name, str) or not name:
        raise ProofError("Frontend inventory or report contains an unnamed file.")
    file = (frontend / name).resolve()
    if not file.is_relative_to(frontend) or file == frontend:
        raise ProofError("Frontend inventory or report names a file outside FrontEnd.")
    return file.relative_to(frontend).as_posix()


def frontend_files(report, inventory, root):
    if inventory is None:
        raise ProofError("Frontend proof requires the Vitest file inventory.")
    frontend = (root / "FrontEnd").resolve()
    files = json.loads(inventory.read_text(encoding="utf-8-sig"))
    if not isinstance(files, list) or not files:
        raise ProofError("Frontend file inventory is empty or invalid.")
    expected = [frontend_file(item["file"], frontend) for item in files]
    if len(set(expected)) != len(expected):
        raise ProofError("Frontend file inventory has duplicate files.")
    data = json.loads(report.read_text(encoding="utf-8-sig"))
    if data.get("success") is not True:
        raise ProofError("Vitest did not report a successful run.")
    observed = [frontend_file(suite["name"], frontend) for suite in data["testResults"]]
    if len(set(observed)) != len(observed) or set(observed) != set(expected):
        raise ProofError("Vitest report files do not exactly match the frontend inventory.")
    if any(not any(case["status"] == "passed" for case in suite["assertionResults"])
           for suite in data["testResults"]):
        raise ProofError("At least one frontend file has no passing test execution.")
    digest = hashlib.sha256(json.dumps(sorted(expected), ensure_ascii=True).encode("ascii")).hexdigest()
    return {"expected": len(expected), "executed": len(observed), "sha256": digest}


def write_receipt(layer, report, output, inventory, root):
    sha, run_id, attempt = github_identity()
    format_name = {"backend": "trx", "frontend": "vitest"}[layer]
    result, _, abnormal = checked_report(report, format_name)
    if abnormal or not result.counts["executed"] or result.counts["failed"]:
        raise ProofError(f"{layer.capitalize()} report does not prove a successful test execution.")
    proof = {"version": 1, "layer": layer, "status": "success", "sha": sha, "run_id": run_id,
             "attempt": attempt, "counts": {**result.counts, "flaky": result.flaky}, "passed_cases": []}
    if layer == "backend":
        proof["passed_cases"] = backend_passed_cases(report)
    else:
        proof["files"] = frontend_files(report, inventory, root)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as file:
        json.dump(proof, file, sort_keys=True, separators=(",", ":"))
        file.write("\n")


def receipt_gaps(proof, layer, sha, run_id, attempt):
    fields = {"version", "layer", "sha", "run_id", "attempt", "status", "counts", "passed_cases"}
    if layer == "frontend":
        fields.add("files")
    if (not isinstance(proof, dict) or type(proof.get("version")) is not int or proof["version"] != 1
            or proof.get("layer") != layer or proof.get("sha") != sha
            or type(proof.get("run_id")) is not int or proof["run_id"] != run_id
            or type(proof.get("attempt")) is not int or proof["attempt"] != attempt):
        return [f"{layer} receipt identity does not match the exact SHA, run ID and attempt"]
    if proof.keys() != fields:
        return [f"{layer} receipt contains an unsupported field set"]
    tally = proof.get("counts")
    if (proof.get("status") != "success" or not isinstance(tally, dict) or tally.keys() != COUNT_KEYS
            or any(type(n) is not int or n < 0 for n in tally.values())
            or tally["executed"] == 0 or tally["failed"] or tally["passed"] != tally["executed"]
            or tally["executed"] + tally["skipped"] != tally["total"] or tally["flaky"] > tally["passed"]):
        return [f"{layer} receipt has invalid or unsuccessful test counts"]
    passed_cases = proof.get("passed_cases")
    if layer == "backend":
        if passed_cases != sorted(backend_cases()):
            return ["backend receipt is missing required behavior cases"]
        if tally["passed"] < len(passed_cases):
            return ["backend receipt has fewer passing tests than required behavior cases"]
    else:
        files = proof.get("files")
        if (passed_cases != [] or not isinstance(files, dict) or files.keys() != {"expected", "executed", "sha256"}
                or type(files.get("expected")) is not int
                or type(files.get("executed")) is not int
                or not 0 < files["expected"] == files["executed"] <= tally["passed"]
                or not isinstance(files.get("sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", files["sha256"])):
            return ["frontend receipt does not prove complete execution of the intended file inventory"]
    return []


def hosted_gaps(root, sha, run_id, attempt, evidence_dir, repo, timeout):
    """Download only the two immutable receipts from one GitHub Actions attempt."""
    if (not isinstance(sha, str) or not SHA.fullmatch(sha)
            or type(run_id) is not int or run_id <= 0 or type(attempt) is not int or attempt <= 0
            or not isinstance(repo, str) or not re.fullmatch(r"[\w.-]+/[\w.-]+", repo, re.ASCII)):
        return ["backend and frontend receipts require a valid repository, SHA, run ID and attempt"]
    deadline = time.monotonic() + timeout
    try:
        evidence_dir = Path(evidence_dir).resolve()
        evidence_dir.mkdir(parents=True, exist_ok=True)
        download = Path(tempfile.mkdtemp(prefix="hosted-test-proofs-", dir=evidence_dir))
    except OSError:
        return ["could not create backend and frontend receipt evidence directory"]
    gaps = []
    for layer in LAYERS:
        name = f"gf3-proof-{layer}-{attempt}"
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            gaps.append(f"{layer} receipt download exceeded the CI time budget")
            continue
        folder = download / layer
        try:
            result = subprocess.run(
                ["gh", "run", "download", str(run_id), "--repo", repo, "--name", name,
                 "--dir", str(folder)],
                cwd=root, env={**os.environ, "GH_PROMPT_DISABLED": "1"}, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=remaining, check=False,
            )
        except subprocess.TimeoutExpired:
            gaps.append(f"{layer} receipt download exceeded the CI time budget")
            continue
        except OSError:
            gaps.append(f"{layer} receipt download could not start GitHub CLI")
            continue
        if result.returncode:
            gaps.append(f"{layer} receipt {name} unavailable for this run; check artifact retention and gh access")
            continue
        try:
            receipt = folder / RECEIPT_NAME
            if (folder.is_symlink() or receipt.is_symlink() or list(folder.iterdir()) != [receipt]
                    or not receipt.is_file() or receipt.stat().st_size > 8192):
                raise ValueError("Invalid receipt artifact")
            proof = json.loads(receipt.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, RecursionError):
            gaps.append(f"{layer} artifact {name} lacks a valid {RECEIPT_NAME}")
            continue
        gaps.extend(receipt_gaps(proof, layer, sha, run_id, attempt))
    return gaps


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    writer = commands.add_parser("write", help="write a successful job's compact receipt")
    writer.add_argument("layer", choices=LAYERS)
    writer.add_argument("report", type=Path)
    writer.add_argument("output", type=Path)
    writer.add_argument("--inventory", type=Path)
    args = parser.parse_args(argv)
    try:
        root = Path(os.environ.get("GITHUB_WORKSPACE", Path.cwd()))
        write_receipt(args.layer, args.report, args.output, args.inventory, root)
    except ProofError as error:
        print(str(error), file=sys.stderr)
        return 2
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, ET.ParseError):
        print(f"Could not validate or write the {args.layer} test receipt.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
