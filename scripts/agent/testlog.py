"""Capture GF3 check output and print a compact, machine-readable summary."""

import argparse
from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[2]
LOG_ROOT = ROOT / ".gf3-agent" / "test-logs"
DEFAULT_REPORT_BYTES = 8192
MIN_REPORT_BYTES = 1024
FORMATS = {"trx", "junit", "playwright", "vitest"}
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
COUNTS = re.compile(r"\b(Failed|Passed|Skipped|Total):\s*(\d+)", re.I)
DIFF = re.compile(r"(?im)^[ \t]*[+-]?[ \t]*(Expected|Actual|Received)\s*:[ \t]*(.*)$")
STACK = re.compile(r"^\s*(?:at\s+|❯\s+|#\d+\s|File \".*\", line \d+)")
ERROR = re.compile(
    r"##\[error\]|::error(?:\s.*?)?::|\berror (?:TS|CS|NETSDK|MSB|NU)\d{4}\b|\[ERROR\]|Build failed|"
    r"error during build|^\s*(?:Error|AssertionError|TypeError|SyntaxError)(?: \[[^]]+\])?:", re.I
)
DIAGNOSTIC_CODE = re.compile(r"\b(?:TS|CS|NETSDK|MSB|NU)\d{4}\b")
ENVIRONMENT_ERROR = re.compile(
    r"Could not start command|spawn\s+(?:EPERM|ENOENT|EACCES)|\b(?:ECONNREFUSED|ENOSPC)\b|"
    r"Executable doesn't exist|daemon is not running|Cannot connect to the Docker daemon|"
    r"permission denied|access (?:is )?denied|\bNU1301\b", re.I
)
OFFENSIVE_MARKER = re.compile(
    r"exploit development|credential theft|privilege escalation|authentication bypass|"
    r"bypass (?:authentication|authorization|access controls?)|autonomous intrusion", re.I
)
ACTIONS_LINE = re.compile(r"^(?:(?P<scope>[^\t]+\t[^\t]+)\t)?\d{4}-\d{2}-\d{2}T\S+ ")


@dataclass
class Results:
    counts: dict | None = None
    duration_seconds: float | None = None
    failures: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)
    flaky: int = 0
    source: dict | None = None

    def add_failure(self, name, message="", details="", expected=None, actual=None):
        body = ANSI.sub("", str(details or "")).strip()
        message = ANSI.sub("", str(message or "")).strip()
        assertion = f"{message}\n{body}".strip()
        diff = list(DIFF.finditer(assertion))
        stack = [line.strip() for line in body.splitlines() if STACK.match(line)]
        for index, match in enumerate(diff):
            end = diff[index + 1].start() if index + 1 < len(diff) else len(assertion)
            continuation = []
            for line in assertion[match.end():end].splitlines():
                if STACK.match(line) or line.startswith("Error:"):
                    break
                continuation.append(line)
            value = "\n".join([match[2], *continuation]).strip()
            if match[1].lower() == "expected" and expected is None:
                expected = value
            elif match[1].lower() in {"actual", "received"} and actual is None:
                actual = value
        if not message:
            message = next((line for line in body.splitlines() if line.strip()), "Failure without a message")
        # A text report can include assertion diffs and context that lack standard labels.
        extra = "\n".join(line for line in body.splitlines() if not STACK.match(line)).strip()
        if extra == message:
            extra = ""
        fields = {"message": message, "expected": expected, "actual": actual,
                  "stack_trace": stack, "details": extra}
        key = json.dumps(fields, ensure_ascii=True, sort_keys=True)
        group = self.failures.setdefault(key, {**fields, "tests": [], "count": 0})
        group["count"] += 1
        if name and name not in group["tests"]:
            group["tests"].append(name)

    def merge(self, other):
        self.flaky += other.flaky
        if other.counts is not None:
            if self.counts is None:
                self.counts = counts(0, 0, 0)
            for name, count in other.counts.items():
                self.counts[name] += count
        if other.duration_seconds is not None:
            self.duration_seconds = (self.duration_seconds or 0) + other.duration_seconds
        for key, group in other.failures.items():
            saved = self.failures.setdefault(key, {**group, "tests": [], "count": 0})
            saved["count"] += group["count"]
            saved["tests"].extend(name for name in group["tests"] if name not in saved["tests"])


def counts(passed, failed, skipped, total=None, executed=None):
    required = (passed, failed, skipped)
    optional = (value for value in (total, executed) if value is not None)
    if any(type(value) is not int or value < 0 for value in (*required, *optional)):
        raise ValueError("Test counts must be non-negative integers")
    return {"total": passed + failed + skipped if total is None else total,
            "executed": passed + failed if executed is None else executed,
            "passed": passed, "failed": failed, "skipped": skipped}


def xml_report(path, format_name):
    root = ET.parse(path).getroot()
    for node in root.iter():
        node.tag = node.tag.rsplit("}", 1)[-1]
    result = Results()
    if format_name == "trx":
        counter = root.find("./ResultSummary/Counters")
        if counter is None:
            raise ValueError("TRX result counters are missing")
        total, passed, failed = (int(counter.attrib[key]) for key in ("total", "passed", "failed"))
        failed += sum(int(counter.get(key, 0)) for key in (
            "error", "timeout", "aborted", "passedButRunAborted", "disconnected", "notRunnable"))
        skipped = int(counter.get("notExecuted", 0))
        executed = int(counter.get("executed", passed + failed + int(counter.get("inconclusive", 0))))
        result.counts = counts(passed, failed, skipped, total, executed)
        times = root.find("./Times")
        if times is not None and times.get("start") and times.get("finish"):
            timestamps = [re.sub(r"(\.\d{6})\d+", r"\1", times.attrib[key]).replace("Z", "+00:00")
                          for key in ("start", "finish")]
            start, finish = (datetime.fromisoformat(value) for value in timestamps)
            result.duration_seconds = (finish - start).total_seconds()
        for test in root.iter("UnitTestResult"):
            error = test.find("./Output/ErrorInfo")
            if error is not None:
                result.add_failure(test.get("testName"), error.findtext("Message"), error.findtext("StackTrace"))
            elif test.get("outcome") in {"Failed", "Error", "Timeout", "Aborted", "NotRunnable"}:
                result.add_failure(test.get("testName"), test.get("outcome"))
        return result
    if root.tag not in {"testsuite", "testsuites"}:
        raise ValueError("JUnit root element is missing")
    passed = failed = skipped = 0
    for test in root.iter("testcase"):
        errors = test.findall("failure") + test.findall("error")
        if errors:
            failed += 1
            name = ".".join(part for part in (test.get("classname"), test.get("name")) if part)
            for error in errors:
                result.add_failure(name, error.get("message"), "".join(error.itertext()))
        elif test.find("skipped") is not None:
            skipped += 1
        else:
            passed += 1
    result.counts = counts(passed, failed, skipped)
    if "time" in root.attrib:
        result.duration_seconds = float(root.attrib["time"])
    return result


def json_report(path, format_name):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    result = Results()
    if format_name == "vitest":
        result.counts = counts(data["numPassedTests"], data["numFailedTests"],
                               data.get("numPendingTests", 0) + data.get("numTodoTests", 0),
                               data["numTotalTests"])
        for suite in data.get("testResults", []):
            for test in suite.get("assertionResults", []):
                if test.get("status") == "failed":
                    for message in test.get("failureMessages") or ["Failure without a message"]:
                        result.add_failure(test.get("fullName") or test.get("title"), details=message)
            if suite.get("message"):
                result.add_failure(suite.get("name"), details=suite["message"])
        return result

    stats = data["stats"]
    result.counts = counts(stats["expected"] + stats["flaky"], stats["unexpected"], stats["skipped"])
    result.flaky = stats["flaky"]
    result.duration_seconds = stats["duration"] / 1000

    def read_error(name, error):
        result.add_failure(name, error.get("message"), error.get("stack") or error.get("value"),
                           error.get("expected"), error.get("actual"))

    def read_suite(suite, prefix=()):
        title = (*prefix, suite["title"]) if suite.get("title") else prefix
        for spec in suite.get("specs", []):
            for test in spec.get("tests", []):
                if test.get("status") != "unexpected":
                    continue
                name = " › ".join((*title, spec["title"]))
                if test.get("projectName"):
                    name = f"[{test['projectName']}] {name}"
                for attempt in test.get("results", []):
                    errors = attempt.get("errors") or ([attempt["error"]] if attempt.get("error") else [])
                    for error in errors:
                        read_error(name, error)
                    if not errors and attempt.get("status") in {"failed", "timedOut", "interrupted"}:
                        result.add_failure(name, attempt["status"])
                if not test.get("results"):
                    result.add_failure(name)
        for child in suite.get("suites", []):
            read_suite(child, title)

    for suite in data.get("suites", []):
        read_suite(suite)
    for error in data.get("errors", []):
        read_error(None, error)
    return result


def text_report(path, exit_code, fallback_failure=True, track_source=False):
    result = Results()
    raw = path.read_bytes()
    try:
        log = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        log = raw.decode("utf-8-sig", errors="replace")
        if track_source:
            result.warnings.append("Log decoding replaced invalid UTF-8.")
    log = ANSI.sub("", log)
    if track_source:
        result.source = {"sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw), "unclassified_groups": 0}
    blocks = []
    current = None
    scope = None
    for line in log.splitlines():
        if match := ACTIONS_LINE.match(line):
            if match["scope"] != scope:
                scope = match["scope"]
                current = None
            line = line[match.end():]
        found = {name.lower(): int(value) for name, value in COUNTS.findall(line)}
        if found.keys() == {"total", "passed", "failed", "skipped"}:
            result.merge(Results(counts(**found)))
        elif match := re.match(r"^\s*Tests\s+(\d+ .*)", line):
            found = {name: int(number) for number, name in
                     re.findall(r"(\d+) (passed|failed|skipped|todo)", match[1])}
            total = re.search(r"\((\d+)\)\s*$", match[1])
            result.counts = counts(found.get("passed", 0), found.get("failed", 0),
                                   found.get("skipped", 0) + found.get("todo", 0),
                                   int(total[1]) if total else None)
        elif match := re.match(r"^\s*(\d+) (passed|failed|skipped|did not run|flaky)\b", line):
            if result.counts is None:
                result.counts = counts(0, 0, 0)
            status = {"did not run": "skipped", "flaky": "passed"}.get(match[2], match[2])
            result.counts[status] += int(match[1])
            result.counts["total"] += int(match[1])
            if status != "skipped":
                result.counts["executed"] += int(match[1])
            if duration := re.search(r"\(([^()]*)\)\s*$", line):
                result.duration_seconds = parse_duration(duration[1])
        elif re.search(r"^(No test matches|No tests found|No test files found)", line.strip(), re.I):
            result.counts = counts(0, 0, 0)
            result.warnings.append(line.strip())
        if duration := re.search(r"\bDuration:?\s+(\d[^\r\n]*?)(?=\s+\(|$)", line):
            seconds = parse_duration(duration[1])
            if seconds is not None:
                result.duration_seconds = (result.duration_seconds or 0) + seconds

        if exit_code == 0:
            continue
        test = re.match(r"^\s*(?:Failed\s+(.*?)\s+\[.*\]|FAIL\s+(.*)|\d+\)\s+(.*?)(?:\s*─+)?\s*)$", line)
        if test:
            name = next(group for group in test.groups() if group is not None)
            current = (name, "", [])
            blocks.append(current)
        elif re.match(r"^\s*(?:Error Message:|Stack Trace:)\s*$", line):
            continue
        elif re.search(r"##\[endgroup\]|^\s*(?:Test Files|Tests\s+\d|Duration|\d+ (?:failed|passed)\b|Failed!|Passed!|Test Run|⎯{3,})", line):
            current = None
        elif ERROR.search(line) and (
            current is None or current[0] is None or "##[error]" in line or DIAGNOSTIC_CODE.search(line)
        ):
            _, _, message = line.partition("##[error]")
            current = (None, message or line.strip(), [])
            blocks.append(current)
        elif current is not None:
            current[2].append(line)

    for name, message, lines in blocks:
        result.add_failure(name, message, "\n".join(lines))
    if fallback_failure and exit_code != 0 and not result.failures:
        if result.source is not None:
            result.source["unclassified_groups"] = 1
        context = [line.strip() for line in log.splitlines() if line.strip()][-20:]
        result.add_failure(None, "Command exited unsuccessfully", "\n".join(context))
    return result


def parse_duration(value):
    sizes = {"h": 3600, "m": 60, "s": 1, "ms": 0.001}
    components = re.findall(r"(\d+(?:\.\d+)?)\s*(ms|[hms])\b", value)
    if components:
        return sum(float(number) * sizes[unit] for number, unit in components)
    return None


def report_spec(value):
    format_name, separator, path = value.partition("=")
    if not separator or format_name not in FORMATS or not path:
        raise argparse.ArgumentTypeError("Use FORMAT=PATH with trx, junit, playwright or vitest.")
    return format_name, Path(path)


def file_version(path):
    try:
        stat = path.stat()
        return stat.st_mtime_ns, stat.st_size, stat.st_ino, stat.st_ctime_ns
    except OSError:
        return None


class StaleReport(ValueError):
    pass


def validate_report_start(timestamp_ms, process_started):
    if process_started is None or timestamp_ms is None:
        return
    if type(timestamp_ms) is str:
        timestamp_ms = datetime.fromisoformat(timestamp_ms).timestamp() * 1000
    elif type(timestamp_ms) not in (int, float):
        raise ValueError("Invalid report start time")
    if timestamp_ms < process_started / 1_000_000 - 1000:
        raise StaleReport("Structured report started before the command")


def checked_report(path, format_name, process_started=None):
    if format_name not in FORMATS:
        raise ValueError("Unsupported report format")
    loader = xml_report if format_name in {"trx", "junit"} else json_report
    result = loader(path, format_name)
    observed = counts(0, 0, 0)
    confirmed = 0
    abnormal = None

    def observe(status):
        observed[status] += 1
        observed["total"] += 1
        observed["executed"] += status != "skipped"

    if format_name in {"trx", "junit"}:
        root = ET.parse(path).getroot()
        for node in root.iter():
            node.tag = node.tag.rsplit("}", 1)[-1]
        if format_name == "trx":
            if root.tag != "TestRun":
                raise ValueError("TRX TestRun is missing")
            times = root.find("./Times")
            if times is not None:
                validate_report_start(times.get("start"), process_started)
            for test in root.findall("./Results/UnitTestResult"):
                outcome = test.attrib["outcome"]
                if not test.get("testName"):
                    raise ValueError("Unnamed TRX result")
                if outcome == "Failed":
                    confirmed += 1
                elif outcome in {"Timeout", "Aborted", "Error", "NotRunnable", "Disconnected"}:
                    abnormal = {"Timeout": "timeout", "Aborted": "cancelled"}.get(outcome, "environment")
                observe({
                    "Passed": "passed", "Failed": "failed", "NotExecuted": "skipped",
                    "Timeout": "failed", "Aborted": "failed", "Error": "failed",
                    "NotRunnable": "failed", "Disconnected": "failed",
                }[outcome])
        else:
            for test in root.iter("testcase"):
                if not test.get("name"):
                    raise ValueError("Unnamed JUnit result")
                failures, errors = test.findall("failure"), test.findall("error")
                if errors:
                    abnormal = "environment"
                elif failures:
                    confirmed += 1
                observe("failed" if failures or errors else
                        "skipped" if test.find("skipped") is not None else "passed")
                if (failures or errors) and test.find("skipped") is not None:
                    raise ValueError("Conflicting JUnit result")
            for suite in root.iter():
                if suite.tag not in {"testsuite", "testsuites"}:
                    continue
                cases = list(suite.iter("testcase"))
                for attribute, actual in (
                    ("tests", len(cases)),
                    ("failures", sum(case.find("failure") is not None for case in cases)),
                    ("errors", sum(case.find("error") is not None for case in cases)),
                    ("skipped", sum(case.find("skipped") is not None for case in cases)),
                ):
                    if attribute in suite.attrib and int(suite.attrib[attribute]) != actual:
                        raise ValueError("JUnit suite totals do not match test cases")
                if suite.find("error") is not None or suite.find("failure") is not None:
                    abnormal = "environment"
    else:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if format_name == "vitest":
            validate_report_start(data.get("startTime"), process_started)
            if data.get("success") is False and not data["numFailedTests"]:
                abnormal = "environment"
            for suite in data["testResults"]:
                if suite.get("message") and not any(
                    case.get("status") == "failed" for case in suite["assertionResults"]
                ):
                    abnormal = "environment"
                for test in suite["assertionResults"]:
                    if not (test.get("fullName") or test.get("title")):
                        raise ValueError("Unnamed Vitest result")
                    status = test["status"]
                    confirmed += status == "failed"
                    observe({"passed": "passed", "failed": "failed", "pending": "skipped",
                             "skipped": "skipped", "todo": "skipped"}[status])
        else:
            validate_report_start(data["stats"].get("startTime"), process_started)
            reported_flaky = 0
            suites = list(data["suites"])
            while suites:
                suite = suites.pop()
                suites.extend(suite.get("suites", []))
                for spec in suite.get("specs", []):
                    if not spec.get("title"):
                        raise ValueError("Unnamed Playwright result")
                    for test in spec["tests"]:
                        status = test["status"]
                        attempts = test["results"]
                        if status != "skipped" and not attempts:
                            raise ValueError("Missing Playwright attempts")
                        if status == "unexpected":
                            final = attempts[-1]["status"]
                            confirmed += final in {"passed", "failed"}
                            if final in {"timedOut", "interrupted"}:
                                abnormal = "timeout" if final == "timedOut" else "cancelled"
                            elif final not in {"passed", "failed"}:
                                raise ValueError("Invalid Playwright attempt outcome")
                        reported_flaky += status == "flaky"
                        observe({"expected": "passed", "flaky": "passed", "unexpected": "failed",
                                 "skipped": "skipped"}[status])
            if reported_flaky != result.flaky:
                raise ValueError("Playwright flaky count does not match test cases")
            if data.get("errors"):
                abnormal = "environment"
    if observed != result.counts:
        raise ValueError("Report totals do not match test cases")
    return result, confirmed, abnormal


def summarize(log, exit_code, reports, duration=None, expect_tests=False, cwd=None, command=None,
              process_started=None, track_source=False):
    combined = Results()
    logged_duration = None
    usable_reports = []
    source = None
    complete = bool(reports)
    for format_name, path in reports:
        try:
            loader = xml_report if format_name in {"trx", "junit"} else json_report
            combined.merge(loader(path, format_name))
            usable_reports.append(str(path))
            if expect_tests:
                checked, _, abnormal = checked_report(path, format_name, process_started)
                complete = complete and checked.counts["executed"] > 0 and not abnormal
        except (OSError, ET.ParseError, ValueError, TypeError, KeyError, AttributeError) as error:
            complete = False
            combined.warnings.append(f"Could not parse {format_name} report {path}: {error}")
    try:
        plaintext = text_report(log, exit_code, fallback_failure=not combined.failures, track_source=track_source)
        source = plaintext.source
        combined.warnings.extend(plaintext.warnings)
        if combined.counts is None:
            combined.counts = plaintext.counts
        logged_duration = plaintext.duration_seconds
        combined.merge(Results(failures=plaintext.failures))
    except (OSError, ValueError) as error:
        combined.warnings.append(f"Could not read log {log}: {error}")
    tally = combined.counts
    selected = tally["total"] > 0 if tally is not None else None
    executed = tally["executed"] > 0 if tally is not None else None
    check_passed = None
    if expect_tests:
        check_passed = bool(
            complete and exit_code == 0 and executed and not combined.failures and tally["failed"] == 0
            and tally["passed"] == tally["executed"]
            and tally["executed"] + tally["skipped"] == tally["total"]
        )
        if not executed:
            combined.warnings.append("Expected tests to execute, but no positive execution count was found.")
        elif not check_passed and exit_code == 0:
            combined.warnings.append("Test report does not establish a successful test run.")
    return {
        "exit_code": exit_code,
        "counts": combined.counts,
        "duration_seconds": duration if duration is not None else
        (combined.duration_seconds if combined.duration_seconds is not None else logged_duration),
        "tests_selected": selected,
        "tests_executed": executed,
        "test_check_passed": check_passed,
        "failures": list(combined.failures.values()),
        "log_path": str(log),
        "report_paths": usable_reports,
        "warnings": combined.warnings,
        "cwd": str(cwd) if cwd is not None else None,
        "command": command,
        **({"source": source} if track_source else {}),
    }


def capture_command(command, cwd, log, env=None, timeout=None):
    executable = command[0]
    if os.name == "nt" and Path(executable).name == executable:
        executable = shutil.which(executable) or executable
    with log.open("wb") as stream:
        try:
            code = subprocess.run([executable, *command[1:]], cwd=cwd,
                                  env=None if env is None else {**os.environ, **env},
                                  timeout=timeout, stdout=stream, stderr=subprocess.STDOUT).returncode
        except OSError as error:
            stream.write(f"Error: Could not start command: {error}\n".encode("utf-8"))
            return 127, "environment"
        except subprocess.TimeoutExpired:
            return 124, "timeout"
        except KeyboardInterrupt:
            return 130, "cancelled"
    return code, {124: "timeout", 130: "cancelled", -2: "cancelled",
                  0xC000013A: "cancelled", -1073741510: "cancelled"}.get(code)


def saved_reports(specs, previous, directory, started):
    saved, gaps = [], []
    for index, (format_name, path) in enumerate(specs, start=1):
        gap = {"report": index, "format": format_name}
        version = file_version(path)
        if version is None:
            gaps.append({**gap, "reason": "missing"})
            continue
        if version == previous[path] or version[0] < started:
            gaps.append({**gap, "reason": "stale"})
            continue
        destination = directory / f"{index}-{format_name}.{('xml' if format_name in {'trx', 'junit'} else 'json')}"
        try:
            shutil.copyfile(path, destination)
        except OSError:
            gaps.append({**gap, "reason": "unreadable"})
            continue
        if version != file_version(path):
            gaps.append({**gap, "reason": "changed-during-copy"})
            continue
        saved.append((index, format_name, destination))
    return saved, gaps


def ci_outcome(step, log, exit_code, public):
    expected = step.get("ci_identity", {})
    if step.get("sha"):
        expected = {**expected, "sha": step["sha"]}
    required_jobs = step.get("required_jobs", [])
    try:
        report = json.loads(log.read_text(encoding="utf-8-sig"))
        if not isinstance(report, dict):
            raise ValueError("Invalid CI monitor result")
    except (OSError, ValueError):
        return "environment", {}, ["ci-monitor-report"]
    identity = {key: report.get(key) if report.get(key) == value else None
                for key, value in expected.items()}
    for key in ("run_id", "attempt"):
        value = report.get(key)
        identity[key] = value if type(value) is int and value > 0 else None
    if any(report.get(key) != value for key, value in expected.items()):
        return "stale", identity, required_jobs
    conclusion = report.get("conclusion")
    state = report.get("state")
    known_states = {"completed", "dirty_checkout", "stale_checkout", "not_eligible", "no_run",
                    "incomplete", "pending", "error"}
    public["state"] = state if state in known_states else "unknown"
    if state != "completed" or exit_code:
        public["local_command"] = "py -3.11 scripts/agent/check.py full --background"
    if report.get("behavioral_gaps"):
        from ci import RELEASE_CASES
        public["gaps"] = []
        for item in report["behavioral_gaps"]:
            label = item.get("behavior") if isinstance(item, dict) else None
            if label in RELEASE_CASES:
                reason = label
            else:
                layer = next((name for name in ("backend", "frontend", "browser")
                              if name in str(item).lower()), "release")
                reason = f"Missing or invalid {layer} evidence for this attempt"
            if reason not in public["gaps"]:
                public["gaps"].append(reason)
    special = {"cancelled": "cancelled", "timed_out": "timeout", "stale": "stale",
               "pending": "timeout", "error": "environment", "not_found": "incomplete",
                 "stale_checkout": "stale", "dirty_checkout": "incomplete", "no_run": "incomplete",
                 "not_eligible": "incomplete", "missing": "incomplete", "not_created": "incomplete",
                 "incomplete": "incomplete"}
    if state in special or conclusion in special:
        return special.get(conclusion, special.get(state)), identity, required_jobs
    jobs = report.get("jobs")
    jobs = jobs if isinstance(jobs, list) else []
    missing = [required for required in required_jobs if sum(
        job.get("name") == required and job.get("status") == "completed" and job.get("conclusion") == "success"
        for job in jobs if isinstance(job, dict)
    ) != 1]
    if exit_code or state != "completed" or report.get("status") != "completed" or conclusion != "success":
        return "incomplete", identity, missing or ["successful-ci-run"]
    if not all(identity.get(field) for field in ("sha", "event", "workflow", "run_id", "attempt")):
        missing.append("ci-identity")
    if not required_jobs:
        missing.append("required-ci-jobs")
    return ("incomplete" if missing else "success"), identity, missing


def group_diagnostics(group, all_categories=False):
    lines = []
    for line in (group["message"], group["details"], *group["stack_trace"]):
        codes = sorted(set(DIAGNOSTIC_CODE.findall(line)))
        lines.extend(f"Diagnostic {code}" for code in codes)
        categories = re.findall(r"\b(AssertionError|TypeError|SyntaxError|TimeoutError)\b", line)
        lines.extend(categories if all_categories else categories[:1])
    return list(dict.fromkeys(lines))


def public_failure_group(group, index, allowed_test_names=()):
    def safe_value(value):
        if value is None:
            return None
        text = str(value).strip()
        if re.fullmatch(r"(?:true|false|null|None|[+-]?(?:0|[1-9]\d?)(?:\.\d{1,3})?)", text, re.I):
            return text
        return None

    packet_group = {"id": index, "count": len(group["tests"]) or group["count"],
                    "test_ids": [hashlib.sha256(name.encode("utf-8", "surrogatepass")).hexdigest()[:12]
                                 for name in group["tests"][:3]],
                    "lines": group_diagnostics(group)[:3]}
    public_names = [name for name in group["tests"] if name in allowed_test_names][:3]
    if public_names:
        packet_group["tests"] = public_names
    for field in ("expected", "actual"):
        if (value := safe_value(group[field])) is not None:
            packet_group[field] = value
    return packet_group


def failure_packet(status, failures, full_report, reproduce, allowed_test_names):
    groups = [public_failure_group(group, index, allowed_test_names)
              for index, group in enumerate(failures[:5], start=1)]
    return {"category": status, "group_count": len(failures), "groups": groups,
            "omitted_group_count": len(failures) - len(groups), "evidence_path": str(full_report),
            "reproduce_argv": reproduce}


def execute_step(step, directory):
    """Run one planned check and keep originals in a fresh evidence directory."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    run_directory = Path(tempfile.mkdtemp(prefix="step-", dir=directory))
    log = run_directory / "full.log"
    full_report = run_directory / "summary.json"
    command, cwd, kind = step["argv"], Path(step["cwd"]).resolve(), step["kind"]
    specs = [(fmt, (cwd / path).resolve()) for fmt, path in step.get("reports", [])]
    previous = {path: file_version(path) for _, path in specs}
    started = time.time_ns()
    start = time.monotonic()
    capture = step.get("capture", capture_command)
    exit_code, termination = capture(command, cwd, log, step.get("env"), step.get("timeout"))
    duration = round(time.monotonic() - start, 3)
    saved, gaps = saved_reports(specs, previous, run_directory, started)
    raw = text_report(log, exit_code)
    combined, anomalies, confirmed = Results(), set(), 0
    warnings = []
    for index, fmt, path in saved:
        try:
            result, failed_tests, abnormal = checked_report(path, fmt, started)
            combined.merge(result)
            confirmed += failed_tests
            if abnormal:
                anomalies.add(abnormal)
            if not result.counts["executed"]:
                gaps.append({"report": index, "format": fmt, "reason": "no-executed-tests"})
        except StaleReport as error:
            gaps.append({"report": index, "format": fmt, "reason": "stale"})
            warnings.append(str(error))
        except (OSError, ET.ParseError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as error:
            gaps.append({"report": index, "format": fmt, "reason": "invalid"})
            warnings.append(f"Could not validate {fmt} report {path}: {error}")
    combined.merge(Results(failures=raw.failures))
    if kind == "test":
        if not specs:
            gaps.append({"reason": "no-structured-reports-planned"})
        if len(previous) != len(specs):
            gaps.append({"reason": "duplicate-report-paths"})
    identity, ci_details = {}, {}
    diagnostics = [group["message"] for group in raw.failures.values()]
    # Inspect process diagnostics only. A product assertion can intentionally contain OS error strings.
    environment = any(
        (not confirmed or (not group["tests"] and group["message"] != "Command exited unsuccessfully"))
        and ENVIRONMENT_ERROR.search(f"{group['message']}\n{group['details']}")
        for group in raw.failures.values()
    )
    if termination:
        status = termination
    elif kind == "ci":
        status, identity, gaps = ci_outcome(step, log, exit_code, ci_details)
    elif environment or "environment" in anomalies:
        status = "environment"
    elif "cancelled" in anomalies or "timeout" in anomalies:
        status = "cancelled" if "cancelled" in anomalies else "timeout"
    elif kind == "build":
        status = "success" if exit_code == 0 else "defect" if any(
            DIAGNOSTIC_CODE.search(line) for line in diagnostics
        ) else "incomplete"
    elif kind != "test":
        status = "incomplete"
    elif gaps:
        status = "stale" if any(gap["reason"] == "stale" for gap in gaps) else "incomplete"
    elif exit_code != 0 and confirmed:
        status = "defect"
    elif exit_code == 0 and combined.counts["failed"] == 0:
        status = "success"
    else:
        status = "incomplete"
    failures = list(combined.failures.values())
    offensive = any(OFFENSIVE_MARKER.search(part)
                    for group in failures for part in (group["message"], group["details"], *group["tests"]))
    report = {
        "name": step["name"], "status": status, "exit_code": exit_code, "sha": step.get("sha"),
        "duration_seconds": duration, "counts": combined.counts,
        "evidence_path": str(full_report), "unexecuted": gaps,
        "autofix_eligible": kind == "test" and status == "defect" and not offensive,
        "failure_packet": None if status == "success" else
        failure_packet(status, failures, full_report, step.get("reproduce_argv"),
                       step.get("public_test_names", ())),
    }
    if kind == "ci":
        report["ci_identity"] = identity
        report["ci"] = ci_details
    if combined.counts is not None:
        report["counts"] = {**combined.counts, "flaky": combined.flaky}
    report["measurement"] = {
        "raw_log_bytes": log.stat().st_size,
        "raw_log_unique_error_groups": len(raw.failures),
        "raw_log_unique_error_groups_saved": len(raw.failures.keys() & combined.failures.keys()),
        "evidence_unique_error_groups": len(failures),
    }
    measured = 0
    while True:
        report["measurement"]["compact_summary_bytes"] = measured
        size = len(compact_json(report).encode("ascii"))
        if size == measured:
            break
        measured = size
    full = {**report, "full_log_path": str(log), "argv": command, "cwd": str(cwd),
            "failures": failures, "warnings": warnings, "reports": [
                {"format": fmt, "source": str(specs[index - 1][1]), "snapshot": str(path)}
                for index, fmt, path in saved
            ]}
    full_report.write_text(json.dumps(full, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    return report


def run(args, parser):
    command = args.command
    if command[:1] == ["--"]:
        command = command[1:]
    if not command:
        parser.error("run requires a command after --")
    cwd = args.cwd.resolve()
    LOG_ROOT.mkdir(parents=True, exist_ok=True)
    run_directory = Path(tempfile.mkdtemp(prefix="run-", dir=LOG_ROOT))
    log = run_directory / "full.log"
    reports = [(fmt, (cwd / path).resolve()) for fmt, path in args.report]
    previous = {path: file_version(path) for _, path in reports}
    started = time.time_ns()
    start = time.monotonic()
    exit_code, _ = capture_command(command, cwd, log)
    duration = round(time.monotonic() - start, 3)
    saved, gaps = saved_reports(reports, previous, run_directory, started)
    summary = summarize(log, exit_code, [(fmt, path) for _, fmt, path in saved],
                        duration, args.expect_tests, cwd, command, started)
    for gap in gaps:
        fmt, path = reports[gap["report"] - 1]
        summary["warnings"].append(f"Command did not produce or update {fmt} report {path}: {gap['reason']}.")
    if args.expect_tests and (gaps or len(previous) != len(reports)):
        summary["test_check_passed"] = False
    return exit_code, summary


def compact_json(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"))


class EvidenceError(ValueError):
    """A safe, machine-readable error for a local evidence request."""


def coverage(report):
    source = report.get("source") or {}
    unclassified = source.get("unclassified_groups", 0)
    recognized = len(report["failures"]) - unclassified
    warnings = len(report["warnings"])
    status = "recognized"
    if not source or unclassified or warnings or (not recognized and (report["exit_code"] != 0 or not report["counts"])):
        status = "review_needed"
    return {"status": status, "recognized_groups": recognized, "unclassified_groups": unclassified,
            "parser_warnings": warnings}


def fits_budget(value, budget):
    return len(compact_json(value)) + len(os.linesep) <= budget


def bounded_group_field(result, value, budget):
    if not isinstance(value, str):
        value = "\n".join(value) if isinstance(value, list) else compact_json(value)
    if len(value) <= budget and fits_budget({**result, "value": value, "truncated": False}, budget):
        return {**result, "value": value, "truncated": False}
    result["truncated"] = True
    low, high = 0, min(len(value), budget)
    while low < high:
        size = (low + high + 1) // 2
        half = size // 2
        sample = value[:size - half] + "\n[...]\n" + (value[-half:] if half else "")
        if fits_budget({**result, "value": sample}, budget):
            low = size
        else:
            high = size - 1
    half = low // 2
    result["value"] = value[:low - half] + "\n[...]\n" + (value[-half:] if half else "")
    return result


def verified_log(report, bounds, budget):
    source = report.get("source") or {}
    if not source.get("sha256"):
        return "unverified", None
    path = Path(report["log_path"])
    if not path.is_file():
        return "missing", None
    with path.open("rb") as stream:
        before = os.fstat(stream.fileno())
        if before.st_size != source["bytes"]:
            return "changed", None
        digest = hashlib.sha256()
        lines = None
        if bounds:
            start, end = bounds
            lines = {"lines": [], "omitted_lines": end - start + 1}
            available = 0
            limit = 512
            for number in range(1, end + 1):
                prefix = stream.readline(limit + 1)
                if not prefix:
                    break
                digest.update(prefix)
                truncated = len(prefix) > limit
                if truncated:
                    chunk = prefix
                    while chunk and not chunk.endswith(b"\n"):
                        chunk = stream.readline(65536)
                        digest.update(chunk)
                if number < start:
                    continue
                available += 1
                text = prefix[:limit].decode("utf-8-sig" if number == 1 else "utf-8", errors="replace")
                lines["lines"].append({"line": number, "text": text.rstrip("\r\n"), "truncated": truncated})
                if not fits_budget({**lines, "source_state": "matches", "exit_code": report["exit_code"]}, budget):
                    lines["lines"].pop()
            lines["omitted_lines"] = available - len(lines["lines"])
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
        after = os.fstat(stream.fileno())
        if digest.hexdigest() != source["sha256"]:
            return "changed", None
        if (before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, after.st_size):
            return "changed", None
    return "matches", lines


def evidence_report(args):
    report_path = args.report.resolve()
    if not report_path.is_relative_to(LOG_ROOT.resolve()):
        raise EvidenceError("report_outside_local_log_directory")
    report = json.loads(report_path.read_bytes())
    groups = report["failures"]
    if args.group is not None:
        if not 1 <= args.group <= len(groups):
            raise EvidenceError("unknown_group")
        group = groups[args.group - 1]
        result = {"exit_code": report["exit_code"], "group_count": len(groups),
                  "group": public_failure_group(group, args.group)}
        if args.field:
            result = bounded_group_field({**result, "field": args.field},
                                         group[args.field], args.max_report_bytes)
    elif args.code is not None:
        code = args.code.upper()
        if not DIAGNOSTIC_CODE.fullmatch(code) and code not in {"ASSERTIONERROR", "TYPEERROR", "SYNTAXERROR", "TIMEOUTERROR"}:
            raise EvidenceError("unsupported_diagnostic_category")
        matching = [i for i, group in enumerate(groups, 1)
                    if any(line.upper() in {code, f"DIAGNOSTIC {code}"}
                           for line in group_diagnostics(group, all_categories=True))]
        result = {"exit_code": report["exit_code"], "category": code, "matched_groups": len(matching),
                  "group_ids": [], "omitted_group_ids": len(matching)}
        for number in matching:
            result["group_ids"].append(number)
            if not fits_budget(result, args.max_report_bytes):
                result["group_ids"].pop()
                break
        result["omitted_group_ids"] -= len(result["group_ids"])
    else:
        if args.lines:
            start, end = args.lines
            if start < 1 or not start <= end < start + 40:
                raise EvidenceError("line_range_requires_1_to_40_lines")
        state, lines = verified_log(report, args.lines, args.max_report_bytes)
        result = {"exit_code": report["exit_code"], "source_state": state}
        if args.lines:
            if lines is None:
                raise EvidenceError(f"source_{state}")
            result.update(lines)
        else:
            result["coverage"] = coverage(report)
    print(compact_json(result))
    return 2 if result.get("source_state") in {"changed", "missing", "unverified"} else 0

def compact_summary(summary, budget):
    def fits(value):
        return len(compact_json(value)) + len(os.linesep) <= budget

    keys = ("exit_code", "counts", "duration_seconds", "tests_selected",
            "tests_executed", "test_check_passed", "full_report_path")
    preview = {key: summary[key] for key in keys}
    preview.update(omitted_failure_groups=len(summary["failures"]), failures=[], warnings=[], report_truncated=False)
    if "source" in summary:
        state = coverage(summary)
        preview["coverage"] = state
        preview["next"] = "answer_if_sufficient" if state["status"] == "recognized" else "inspect_targeted"
    if not fits(preview) and preview["full_report_path"]:
        try:
            preview["full_report_path"] = os.path.relpath(preview["full_report_path"], ROOT)
            preview["path_relative_to_repo"] = True
        except ValueError:
            pass
    if not fits(preview):
        preview["full_report_path"] = None
        preview.pop("path_relative_to_repo", None)
    for index, group in enumerate(summary["failures"], start=1):
        preview["failures"].append(public_failure_group(group, index))
        preview["omitted_failure_groups"] -= 1
        if not fits(preview):
            preview["failures"].pop()
            preview["omitted_failure_groups"] += 1
    for warning in summary["warnings"]:
        if match := re.match(r"Could not parse (trx|junit|vitest|playwright) report ", warning):
            preview["warnings"].append(f"Could not parse {match[1]} report.")
        elif warning.startswith("Command did not produce or update"):
            preview["warnings"].append("Command did not produce or update an expected report.")
        elif warning.startswith("Expected tests to execute"):
            preview["warnings"].append("Expected tests to execute, but no positive execution count was found.")
        else:
            preview["warnings"].append("See the local evidence for the diagnostic warning.")
        if not fits(preview):
            preview["warnings"].pop()
    preview["report_truncated"] = preview["omitted_failure_groups"] > 0
    if "next" in preview and not preview["full_report_path"]:
        preview["next"] = "inspect_targeted"
    while not fits(preview) and preview["warnings"]:
        preview["warnings"].pop()
    while not fits(preview) and preview["failures"]:
        preview["failures"].pop()
        preview["omitted_failure_groups"] += 1
        preview["report_truncated"] = True
    if "next" in preview and preview["omitted_failure_groups"]:
        preview["next"] = "inspect_targeted"
    return preview


def report_budget(value):
    budget = int(value)
    if budget < MIN_REPORT_BYTES:
        raise argparse.ArgumentTypeError(f"Use at least {MIN_REPORT_BYTES} bytes.")
    return budget


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    runner = commands.add_parser("run", help="run a check, retain its log and return its exit code")
    runner.add_argument("--cwd", type=Path, default=Path.cwd())
    runner.add_argument("command", nargs=argparse.REMAINDER)
    reader = commands.add_parser("summarize", help="read an existing log including GitHub Actions logs")
    reader.add_argument("--exit-code", type=int, required=True, help="exit code reported by the original check")
    reader.add_argument("log", type=Path)
    evidence = commands.add_parser("evidence", help="verify a saved report or retrieve one bounded piece of evidence")
    evidence.add_argument("report", type=Path)
    selector = evidence.add_mutually_exclusive_group()
    selector.add_argument("--group", type=int, help="1-based ID shown in the compact report")
    selector.add_argument("--code", help="summarize the groups containing a diagnostic or error category")
    selector.add_argument("--lines", type=int, nargs=2, metavar=("START", "END"),
                          help="read at most 40 verified source lines, inclusive")
    evidence.add_argument("--field", choices=("message", "expected", "actual", "stack_trace", "details", "tests"),
                          help="explicitly read a bounded excerpt of a local field in --group")
    evidence.add_argument("--max-report-bytes", type=report_budget, default=DEFAULT_REPORT_BYTES)
    for command in (runner, reader):
        command.add_argument("--report", type=report_spec, action="append", default=[],
                             help="FORMAT=PATH for one result per distinct test run")
        command.add_argument("--expect-tests", action="store_true", help="check for a successful test execution")
        command.add_argument("--max-report-bytes", type=report_budget, default=DEFAULT_REPORT_BYTES,
                             help="maximum size of compact stdout JSON, including the newline")

    args = parser.parse_args(argv)
    if args.action == "evidence":
        if args.field and args.group is None:
            evidence.error("--field requires --group")
        try:
            return evidence_report(args)
        except (OSError, ValueError, KeyError, TypeError) as error:
            print(compact_json({"error": str(error) if isinstance(error, EvidenceError)
                                else "could_not_read_evidence"}))
            return 2
    if args.action == "run":
        exit_code, summary = run(args, runner)
        directory = Path(summary["log_path"]).parent
    else:
        exit_code = args.exit_code
        summary = summarize(args.log.resolve(), exit_code, args.report, expect_tests=args.expect_tests,
                            track_source=True)
    summary["full_report_path"] = None
    try:
        if args.action == "summarize":
            LOG_ROOT.mkdir(parents=True, exist_ok=True)
            directory = Path(tempfile.mkdtemp(prefix="summary-", dir=LOG_ROOT))
        full_report = directory / "summary.json"
        summary["full_report_path"] = str(full_report)
        full_report.write_text(json.dumps(summary, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    except OSError:
        summary["full_report_path"] = None
        print("Could not save the local summary.", file=sys.stderr)
    print(compact_json(compact_summary(summary, args.max_report_bytes)))
    if args.expect_tests and exit_code == 0 and not summary["test_check_passed"]:
        return 2
    if os.name != "nt" and exit_code < 0:
        return 128 - exit_code
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
