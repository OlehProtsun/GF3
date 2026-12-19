#!/usr/bin/env python3
"""Wait for a specific GitHub Actions run and print a compact JSON report."""

import argparse
import ast
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time


LOG_ROOT = Path(__file__).resolve().parents[2] / ".gf3-agent" / "ci-logs"
IDENTITY_FIELDS = "databaseId,headSha,event,workflowDatabaseId,workflowName"
RUN_FIELDS = f"{IDENTITY_FIELDS},status,conclusion,url,attempt"
RELEASE_REPO = "OlehProtsun/GF3"
RELEASE_WORKFLOW = "ci.yml"
RELEASE_PATH = ".github/workflows/ci.yml"
RELEASE_BRANCH = "PROD2"
RELEASE_EVENT = "push"
LOCAL_FALLBACK = r"python .\scripts\agent\check.py full --background"
RELEASE_JOB_IDS = (
    "backend", "frontend-test", "guard", "browser-frontend", "verify", "browser-api",
    "browser-smoke", "browser-shards", "playwright-smoke", "release-fixtures", "docker",
)
RELEASE_CASES = {
    "Fast Approve": ("FrontEnd/e2e/shift-corrections.spec.ts",
                     "an unenrolled employee joins a public schedule only when Home approves the addition"),
    "Schedule locks": ("FrontEnd/e2e/schedule-review-locks.spec.ts",
                       "three managers contest a schedule and release only their own connections"),
    "Concurrent manager decisions": ("GF3.Tests/ScheduleReviewConcurrencyTests.cs",
                                    "SimultaneousDecisionsFromTheSameManagerCommitOnce"),
    "Concurrent employee decisions": ("GF3.Tests/ShiftSwapDisjointReservationsTests.cs",
                                     "ConcurrentAcceptsTransferAnOfferOnlyOnce"),
    "Concurrent manager and employee writes": ("GF3.Tests/ScheduleReviewConcurrencyTests.cs",
                                              "ConcurrentHttpRequestsRespectReviewOwnershipAndCommitExactlyOneOutcome"),
    "SignalR manager lock lifecycle": ("GF3.Tests/Auth/ManagerWorkspaceSignalRTests.cs",
                                      "PcAndLegacyManagerLocksPreserveLifecycle"),
}
ACTIVE_STATUSES = {"queued", "in_progress", "requested", "waiting", "pending"}
JOB_WITH_FAILURE = {"action_required", "failure", "startup_failure", "timed_out"}
TRANSIENT_ERROR = re.compile(
    r"HTTP (?:408|429|5\d\d)\b|rate limit|dial tcp|connection (?:refused|reset)|"
    r"(?:i/o|TLS handshake) timeout|timed out|context deadline exceeded|"
    r"no such host|temporary failure|unexpected EOF|network is unreachable|"
    r"error connecting|could not resolve",
    re.IGNORECASE,
)


class MonitorError(Exception):
    pass


class MonitorTimeout(MonitorError):
    pass


class TransientError(MonitorError):
    pass


def shard_counts(root):
    source = root / "FrontEnd" / "scripts" / "ci-browser" / "shards.py"
    for node in ast.parse(source.read_text(encoding="utf-8-sig")).body:
        if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "SHARDS"
                                                for target in node.targets):
            counts = ast.literal_eval(node.value)
            if (isinstance(counts, dict) and len(counts) >= 1
                    and all(isinstance(name, str) and re.fullmatch(r"[a-z0-9-]+", name)
                            and type(count) is int and count > 0 for name, count in counts.items())):
                return counts
    raise ValueError("Current Playwright release shard inventory is unsupported")


def workflow_text(root):
    return (root / RELEASE_PATH).read_text(encoding="utf-8-sig")


def release_push_branches(workflow):
    """Read the explicit branch allowlist used by the current CI workflow."""
    events = re.search(r"(?m)^on: *\n((?: +[^\n]*\n|\n)+)", workflow)
    if not events:
        raise ValueError("Current CI push event declaration is unsupported")
    push = re.search(r"(?m)^  push: *\n((?: {4}[^\n]*\n|\n)+)", events.group(1))
    branches = re.fullmatch(r"    branches: \[([^\[\]\n]+)\]\s*", push.group(1) if push else "")
    if not branches:
        raise ValueError("Current CI push filters are unsupported")
    result = {name.strip().strip("'\"") for name in branches.group(1).split(",")}
    if not all(re.fullmatch(r"[A-Za-z0-9_./-]+", name) for name in result):
        raise ValueError("Current CI push filters contain nonliteral branches")
    return result


def release_jobs(root):
    workflow = workflow_text(root)
    jobs = {}
    full_branch_condition = "github.event_name == 'push' && github.ref == 'refs/heads/PROD2'"
    for job_id in RELEASE_JOB_IDS:
        match = re.search(rf"(?m)^  {job_id}: *\n((?: {{4}}[^\n]*\n|\n)+)", workflow)
        name = re.search(r"(?m)^    name: (.+)$", match.group(1)) if match else None
        if not name:
            raise ValueError(f"Current CI is missing the required job {job_id}")
        if job_id in {"browser-api", "browser-shards", "playwright-smoke", "release-fixtures", "docker"}:
            if full_branch_condition not in match.group(1):
                raise ValueError(f"Current CI changed the required push eligibility of {job_id}")
        jobs[job_id] = name.group(1)
    matrix = "${{ matrix.shard }}"
    if jobs["browser-shards"].count(matrix) != 1 or "shards.py verify" not in workflow:
        raise ValueError("Current CI changed the browser shard qualification contract")
    return [
        *(name for key, name in jobs.items() if key != "browser-shards"),
        *(jobs["browser-shards"].replace(matrix, f"{profile}-{index}")
          for profile, count in shard_counts(root).items() for index in range(1, count + 1)),
    ]


def behavior_gaps(root):
    gaps = []
    skips = json.loads((root / "FrontEnd/scripts/ci-browser/intentional-skips.json").read_text(encoding="utf-8-sig"))
    skip_cases = [json.loads(key) for key in skips]
    for behavior, (path, case) in RELEASE_CASES.items():
        file = root / path
        source = file.read_text(encoding="utf-8-sig") if file.is_file() else ""
        if path.endswith(".cs"):
            pattern = (r"(?m)^\s*(?P<attributes>(?:\[[^\n]*\]\s*)+)"
                       r"public\s+[^\n]+\b" + re.escape(case) + r"\(")
            matching = re.search(pattern, source)
            attributes = matching["attributes"] if matching else ""
            available = (re.search(r"\[(?:Fact|Theory)\b", attributes) is not None
                         and not re.search(r"LocalOnly|\bSkip\s*=", attributes))
        else:
            matching_projects = {row[0] for row in skip_cases
                                 if row[1] == path.removeprefix("FrontEnd/") and row[-1] == case}
            available = (re.search(rf'(?m)^\s*(?:test|isolatedTest)\("{re.escape(case)}"', source) is not None
                         and not {"chromium", "webkit-laptop"} <= matching_projects)
        if not available:
            gaps.append({"behavior": behavior, "source": path, "case": case})
    return gaps


def command(args, timeout):
    try:
        result = subprocess.run(
            args, capture_output=True, encoding="utf-8", errors="replace",
            stdin=subprocess.DEVNULL, env={**os.environ, "GH_PROMPT_DISABLED": "1"},
            timeout=timeout, check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise TransientError(f"{args[0]} request timed out") from error
    except OSError as error:
        raise MonitorError(f"Could not run {args[0]}: {error}") from error

    if result.returncode:
        raw = result.stderr.strip()
        transient = TRANSIENT_ERROR.search(raw)
        http_status = re.search(r"HTTP [1-5]\d\d\b", raw)
        details = http_status.group(0) if http_status else (
            "GitHub connection failed" if transient else f"exit status {result.returncode}")
        error_type = TransientError if transient else MonitorError
        raise error_type(f"{args[0]}: {details}")
    return result.stdout


def save_failed_log(log, run_id, attempt, job_id):
    LOG_ROOT.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="", dir=LOG_ROOT, delete=False,
        prefix=f"run-{run_id}-attempt-{attempt}-job-{job_id}-", suffix=".log",
    ) as file:
        file.write(log)
    return file.name


class Monitor:
    def __init__(self, args):
        self.args = args
        self.deadline = time.monotonic() + args.timeout
        self.report = {"run_id": args.run_id, "sha": args.sha}
        self.lookup_identity = None

    def remaining(self):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise MonitorTimeout("Monitor timeout elapsed")
        return remaining

    def pause(self):
        time.sleep(min(self.args.interval, self.remaining()))

    def gh(self, *args, api=False):
        argv = ["gh", "api" if api else "run", *args]
        if self.args.repo and not api and "--repo" not in args:
            argv.extend(["--repo", self.args.repo])

        for retry in range(3):
            try:
                return command(argv, min(30, self.remaining()))
            except TransientError as error:
                self.remaining()
                if retry == 2:
                    raise MonitorError(f"GitHub request failed after 3 attempts: {error}") from error
                self.pause()

    def gh_json(self, *args, api=False):
        try:
            return json.loads(self.gh(*args, api=api))
        except ValueError as error:
            raise MonitorError("GitHub CLI returned invalid JSON") from error

    def find_run(self):
        query = ["list", "--commit", self.report["sha"], "--limit", "2", "--json", IDENTITY_FIELDS]
        if self.args.workflow:
            query.extend(["--workflow", self.args.workflow])
        if self.args.event:
            query.extend(["--event", self.args.event])

        matches = self.gh_json(*query)
        if not isinstance(matches, list):
            raise MonitorError("GitHub CLI returned an invalid run list")
        if len(matches) > 1:
            raise MonitorError("Multiple runs match the commit. Specify --run-id or narrow --workflow and --event")
        if not matches:
            return None
        run = matches[0]
        if (
            not isinstance(run, dict)
            or run.get("headSha") != self.report["sha"]
            or type(run.get("databaseId")) is not int
            or run["databaseId"] <= 0
        ):
            raise MonitorError("GitHub CLI returned an invalid run match for the requested commit")
        self.lookup_identity = self.workflow_identity(run)
        return run["databaseId"]

    def workflow_identity(self, run):
        event, workflow_id, workflow = (run.get(name) for name in ("event", "workflowDatabaseId", "workflowName"))
        if (not isinstance(event, str) or not event or (self.args.event and event != self.args.event)
                or type(workflow_id) is not int or workflow_id <= 0 or not isinstance(workflow, str) or not workflow):
            raise MonitorError("GitHub CLI returned an invalid event or workflow identity")
        return event, workflow_id, workflow

    def view_run(self, *args, fields=RUN_FIELDS):
        run = self.gh_json("view", str(self.report["run_id"]), *args, "--json", fields)
        if (
            not isinstance(run, dict)
            or run.get("databaseId") != self.report["run_id"]
            or run.get("headSha") != self.report["sha"]
        ):
            raise MonitorError(f"Run identity mismatch for run {self.report['run_id']} and commit {self.report['sha']}")
        identity = self.workflow_identity(run)
        if self.lookup_identity is not None and identity != self.lookup_identity:
            raise MonitorError("Run event or workflow identity changed")
        self.lookup_identity = identity
        self.report.update(event=identity[0], workflow_id=identity[1], workflow=identity[2])
        return run

    def job_report(self, attempt):
        run = self.view_run("--attempt", str(attempt), fields=f"{RUN_FIELDS},jobs")
        if (run.get("attempt") != attempt or run.get("status") != "completed"
                or run.get("conclusion") != self.report["conclusion"]
                or not isinstance(run.get("jobs"), list) or not run["jobs"]):
            raise MonitorError("GitHub CLI returned invalid jobs for the completed run attempt")

        jobs = []
        for job in run["jobs"]:
            if (
                not isinstance(job, dict)
                or not isinstance(job.get("name"), str)
                or not isinstance(job.get("status"), str)
                or not isinstance(job.get("conclusion"), str)
            ):
                raise MonitorError("GitHub CLI returned invalid job details")
            item = {"name": job["name"], "status": job["status"], "conclusion": job["conclusion"]}
            self.collect_failure_log(item, attempt, job.get("databaseId"))
            jobs.append(item)
        return jobs

    def collect_failure_log(self, item, attempt, job_id):
        if item["conclusion"] not in JOB_WITH_FAILURE:
            return
        try:
            if type(job_id) is not int or job_id <= 0:
                raise MonitorError("Failing job has no valid ID")
            run = str(self.report["run_id"])
            options = ["--repo", RELEASE_REPO] if self.args.release and not self.args.repo else []
            log = self.gh("view", run, "--job", str(job_id), "--log-failed", *options)
        except MonitorError as error:
            item["logs_error"] = str(error)
        else:
            if log.strip():
                try:
                    item["log_path"] = save_failed_log(log, self.report["run_id"], attempt, job_id)
                except OSError:
                    item["log_write_error"] = "Could not save the local CI job log"
            else:
                item["logs_error"] = "GitHub CLI returned no failed-step log lines"

    def wait(self):
        if self.args.release:
            return self.wait_release()
        if not self.report["sha"]:
            sha = command(["git", "rev-parse", "--verify", "HEAD"], min(30, self.remaining())).strip()
            if not re.fullmatch(r"[0-9a-f]{40}", sha):
                raise MonitorError("Could not resolve local HEAD to a full commit SHA")
            self.report["sha"] = sha
        if self.report["run_id"] is None:
            self.report["run_id"] = self.find_run()
            if self.report["run_id"] is None:
                self.report.update(state="no_run", error="No matching GitHub Actions run exists",
                                   local_fallback=LOCAL_FALLBACK)
                return 2

        while True:
            run = self.view_run()
            status, conclusion = run.get("status"), run.get("conclusion")
            if status == "completed" and isinstance(conclusion, str) and conclusion:
                attempt = run.get("attempt")
                if type(attempt) is not int or attempt <= 0:
                    raise MonitorError("GitHub CLI returned an invalid run attempt")
                self.report.update(status=status, conclusion=conclusion, url=run.get("url"), attempt=attempt)
                try:
                    self.report["jobs"] = self.job_report(attempt)
                except MonitorError as error:
                    self.report.update(state="incomplete", jobs_error=str(error))
                    return 2 if conclusion == "success" else 1
                self.report["state"] = "completed"
                return 0 if conclusion == "success" else 1
            if not isinstance(status, str) or status not in ACTIVE_STATUSES:
                raise MonitorError("GitHub CLI returned an invalid run status or conclusion")
            self.report.update(status=status, url=run.get("url"))
            self.pause()

    def local_identity(self):
        sha = command(["git", "rev-parse", "--verify", "HEAD"], min(30, self.remaining())).strip()
        if not re.fullmatch(r"[a-f0-9]{40}", sha):
            raise MonitorError("Could not resolve local HEAD to a full commit SHA")
        branch = command(["git", "branch", "--show-current"], min(30, self.remaining())).strip()
        status = command(["git", "status", "--porcelain=v1", "--untracked-files=all", "-z"],
                         min(30, self.remaining()))
        return sha, branch, bool(status)

    def api(self, path, *parameters):
        return self.gh_json("--method", "GET", f"repos/{RELEASE_REPO}/actions/{path}", *parameters, api=True)

    def require_run_identity(self, run, run_id):
        if (not isinstance(run, dict) or type(run.get("id")) is not int or run["id"] != run_id
                or run.get("head_sha") != self.report["sha"] or run.get("head_branch") != RELEASE_BRANCH
                or run.get("path") not in {RELEASE_PATH, f"{RELEASE_PATH}@refs/heads/{RELEASE_BRANCH}"}
                or run.get("event") != RELEASE_EVENT):
            raise MonitorError("Run identity mismatch for the exact PROD2 push workflow")
        attempt = run.get("run_attempt")
        if type(attempt) is not int or attempt <= 0:
            raise MonitorError("GitHub API returned an invalid run attempt")
        return attempt

    def release_job_report(self, endpoint, attempt, expected):
        payload = self.api(f"{endpoint}/attempts/{attempt}/jobs", "-F", "per_page=100")
        jobs = payload.get("jobs") if isinstance(payload, dict) else None
        if not isinstance(jobs, list) or type(payload.get("total_count")) is not int or payload["total_count"] != len(jobs):
            raise MonitorError("GitHub API returned incomplete jobs for the exact run attempt")
        by_name = {}
        self.report["jobs"] = []
        unexpected = 0
        for job in jobs:
            if (not isinstance(job, dict) or not isinstance(job.get("name"), str)
                    or not isinstance(job.get("status"), str) or not isinstance(job.get("conclusion"), str)
                    or job.get("run_id") != self.report["run_id"] or job.get("head_sha") != self.report["sha"]
                    or job.get("run_attempt", attempt) != attempt):
                raise MonitorError("Job identity mismatch for the exact run attempt")
            if job["name"] not in expected:
                # The reusable diagnostic job is explicitly ineligible on a push.
                if job["name"] not in {"diagnostic", "Diagnostic browser run", "diagnostic / Diagnostic browser run"} or (
                    job["status"], job["conclusion"]
                ) != ("completed", "skipped"):
                    unexpected += 1
                continue
            item = {key: job[key] for key in ("name", "status", "conclusion")}
            by_name.setdefault(item["name"], []).append(item)
            self.report["jobs"].append(item)
            self.collect_failure_log(item, attempt, job.get("id"))
        succeeded = {"status": "completed", "conclusion": "success"}
        unqualified = [name for name in expected
                       if len(by_name.get(name, [])) != 1
                       or any(by_name[name][0].get(key) != value for key, value in succeeded.items())]
        if unexpected:
            self.report["unexpected_jobs"] = unexpected
            unqualified.append("Unrecognized jobs in the release attempt")
        return unqualified

    def browser_gaps(self, root, sha, run_id, attempt, evidence):
        counts = shard_counts(root)
        expected = {f"{project}-{index}": project for project, count in counts.items()
                    for index in range(1, count + 1)}
        browser_dir = evidence / "browser-plan"
        browser_dir.mkdir(parents=True, exist_ok=True)
        self.gh("download", str(run_id), "--name", f"browser-plan-{attempt}", "--dir", str(browser_dir),
                "--repo", RELEASE_REPO)
        plan = json.loads((browser_dir / "plan.json").read_text(encoding="utf-8-sig"))
        if plan.get("identity") != [sha, str(run_id), str(attempt)]:
            raise MonitorError("Browser evidence belongs to another SHA, run or attempt")
        planned = plan.get("shards")
        if not isinstance(planned, dict) or set(planned) != set(expected):
            raise MonitorError("Browser evidence omits required shards")
        cases = {}
        for shard, keys in planned.items():
            if not isinstance(keys, list) or not keys:
                raise MonitorError("Browser evidence contains an empty shard")
            for key in keys:
                row = json.loads(key)
                if not isinstance(row, list) or len(row) < 3 or row[0] != expected[shard] or key in cases:
                    raise MonitorError("Browser evidence contains inconsistent case or shard identity")
                cases[key] = row
        skips = json.loads((root / "FrontEnd/scripts/ci-browser/intentional-skips.json").read_text(encoding="utf-8-sig"))
        return [
            f"{behavior}: no non-skipped case in the qualified browser plan"
            for behavior, (path, title) in RELEASE_CASES.items()
            if path.endswith(".ts") and not any(
                row[1] == path.removeprefix("FrontEnd/") and row[-1] == title and key not in skips
                for key, row in cases.items()
            )
        ]

    def wait_release(self):
        self.report.update(workflow=RELEASE_WORKFLOW, event=RELEASE_EVENT, local_fallback=LOCAL_FALLBACK)
        sha, branch, dirty = self.local_identity()
        self.report["sha"] = self.report["sha"] or sha
        self.report["branch"] = branch
        if sha != self.report["sha"] or dirty:
            self.report.update(state="dirty_checkout" if dirty else "stale_checkout",
                               error="Release requires a clean checkout at the expected exact SHA")
            return 2
        root = Path.cwd()
        branches = release_push_branches(workflow_text(root))
        self.report["push_branches"] = sorted(branches)
        if branch != RELEASE_BRANCH or RELEASE_BRANCH not in branches:
            self.report.update(state="not_eligible",
                               error="The release jobs require a PROD2 push; use the local full profile")
            return 2

        expected = release_jobs(root)
        self.report["required_jobs"] = expected
        self.report["behavioral_gaps"] = behavior_gaps(root)
        if self.report["behavioral_gaps"]:
            self.report.update(state="incomplete", error="Required behavior has no qualifying test mapped in the checkout")
            return 2
        run_id = self.args.run_id
        if run_id is None:
            payload = self.api(f"workflows/{RELEASE_WORKFLOW}/runs", "-f", f"head_sha={sha}",
                               "-f", f"event={RELEASE_EVENT}", "-f", f"branch={RELEASE_BRANCH}",
                               "-F", "per_page=2")
            matches = payload.get("workflow_runs") if isinstance(payload, dict) else None
            total = payload.get("total_count") if isinstance(payload, dict) else None
            if not isinstance(matches, list) or type(total) is not int or total < 0:
                raise MonitorError("GitHub API returned an invalid exact push run list")
            if total == 0 and not matches:
                self.report.update(state="no_run", error="No matching exact-SHA PROD2 push run exists")
                return 2
            if total > 1:
                raise MonitorError("Multiple exact push runs match; specify --run-id")
            if total != 1 or len(matches) != 1 or not isinstance(matches[0], dict):
                raise MonitorError("GitHub API returned an incomplete exact push run list")
            run_id = matches[0].get("id")
            if type(run_id) is not int or run_id <= 0:
                raise MonitorError("GitHub API returned an invalid exact push run ID")
            self.require_run_identity(matches[0], run_id)
        self.report["run_id"] = run_id
        endpoint = f"runs/{run_id}"
        while True:
            run = self.api(endpoint)
            attempt = self.require_run_identity(run, run_id)
            if self.args.attempt and attempt != self.args.attempt:
                raise MonitorError("Expected run attempt is no longer the latest attempt")
            status, conclusion = run.get("status"), run.get("conclusion")
            self.report.update(status=status, url=f"https://github.com/{RELEASE_REPO}/actions/runs/{run_id}/attempts/{attempt}",
                               attempt=attempt)
            if status == "completed" and isinstance(conclusion, str) and conclusion:
                self.report["conclusion"] = conclusion
                break
            if not isinstance(status, str) or status not in ACTIVE_STATUSES:
                raise MonitorError("GitHub API returned an invalid run status or conclusion")
            self.pause()
        missing = self.release_job_report(endpoint, attempt, expected)
        gaps = []
        if conclusion == "success" and not missing:
            evidence_base = self.args.evidence_dir or LOG_ROOT
            evidence_base.mkdir(parents=True, exist_ok=True)
            evidence = Path(tempfile.mkdtemp(prefix=f"run-{run_id}-attempt-{attempt}-", dir=evidence_base))
            self.report["evidence_path"] = str(evidence)
            try:
                gaps.extend(self.browser_gaps(root, sha, run_id, attempt, evidence))
            except (MonitorError, OSError, TypeError, ValueError, AttributeError):
                gaps.append("Browser: current-attempt behavioral plan is unavailable or invalid")
            from release_proof import hosted_gaps
            gaps.extend(hosted_gaps(root, sha, run_id, attempt, evidence, RELEASE_REPO, self.remaining()))
        current = self.api(endpoint)
        if (self.require_run_identity(current, run_id) != attempt or current.get("status") != "completed"
                or current.get("conclusion") != conclusion):
            raise MonitorError("Completed run or attempt changed while collecting job evidence")
        if self.local_identity() != (sha, branch, False):
            self.report.update(state="stale_checkout", error="Checkout changed while collecting CI evidence")
            return 2
        self.report["unqualified_jobs"] = missing
        if conclusion == "success" and missing:
            self.report.update(state="incomplete", error="Required exact-attempt jobs are missing or unsuccessful")
            return 2
        self.report["behavioral_gaps"] = gaps
        if gaps:
            self.report.update(state="incomplete", error="Required exact-attempt behavior evidence is incomplete")
            return 2
        self.report["state"] = "completed"
        return 0 if conclusion == "success" else 1


def positive_int(value):
    try:
        number = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be a positive integer") from error
    if number <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", type=positive_int, help="GitHub Actions run ID")
    parser.add_argument("--sha", help="full expected commit SHA (defaults to local HEAD with --run-id)")
    parser.add_argument("--workflow", help="workflow name or file for commit lookup")
    parser.add_argument("--event", help="trigger event for commit lookup, such as push")
    parser.add_argument("--repo", help="[HOST/]OWNER/REPO (defaults to the gh repository)")
    parser.add_argument("--release", action="store_true", help="require complete PROD2 push qualification")
    parser.add_argument("--attempt", type=positive_int, help="require this exact latest attempt in release mode")
    parser.add_argument("--evidence-dir", type=Path, help="local directory for release evidence")
    parser.add_argument("--interval", type=positive_int, default=15, help="poll interval in seconds (default: 15)")
    parser.add_argument("--timeout", type=positive_int, default=1800, help="total timeout in seconds (default: 1800)")
    args = parser.parse_args(argv)
    if not (args.run_id or args.sha or args.release):
        parser.error("provide --run-id or --sha")
    if args.sha is not None:
        if not re.fullmatch(r"[0-9a-fA-F]{40}", args.sha):
            parser.error("--sha must be a full 40-character commit SHA")
        args.sha = args.sha.lower()
    if args.attempt is not None and not args.release:
        parser.error("--attempt requires --release")
    if args.evidence_dir is not None and not args.release:
        parser.error("--evidence-dir requires --release")
    if args.release and (args.workflow not in (None, RELEASE_WORKFLOW) or args.event not in (None, RELEASE_EVENT)
                         or args.repo not in (None, RELEASE_REPO)):
        parser.error("--release uses the exact CI push workflow in OlehProtsun/GF3")
    if not args.release and args.run_id is not None and (args.workflow or args.event):
        parser.error("--workflow and --event are for commit lookup")

    monitor = Monitor(args)
    try:
        code = monitor.wait()
    except MonitorTimeout as error:
        monitor.report.update(state="pending", error=str(error))
        code = 124
    except (MonitorError, ValueError, OSError, SyntaxError) as error:
        monitor.report.update(state="error", error=str(error))
        code = 2
    print(json.dumps(monitor.report, separators=(",", ":")))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
