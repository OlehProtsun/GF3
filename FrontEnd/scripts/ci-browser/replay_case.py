"""Replay one browser failure at its original checkout. Diagnostics are never release proof."""
import argparse
from dataclasses import dataclass
from hashlib import sha256
from html import escape
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from zipfile import BadZipFile, ZipFile

from balance import DELIMITER
from shards import FRONTEND, SHARDS, LAB_SHARDS, identity, inventory, passed, read, selected_shards, write

ROOT = FRONTEND.parent
REPO = "OlehProtsun/GF3"
CANONICAL = {"smoke", *(f"{p}-{n}" for p, count in SHARDS.items() for n in range(1, count + 1))}
LAB_ONLY = {f"{p}-{n}" for p, count in LAB_SHARDS.items() for n in range(1, count + 1)} - CANONICAL
SCOPES = CANONICAL | LAB_ONLY
BAD = {"failed", "timedOut", "interrupted"}
BASE = f"https://github.com/{REPO}/actions/runs"
COMMAND = "python -B FrontEnd/scripts/ci-browser/replay_case.py run"


@dataclass(frozen=True)
class Case:
    sha: str
    run: str
    attempt: str
    event: str
    scope: str
    profile: str
    full: str
    case: str

    def token(self):
        parts = (self.sha, self.run, self.attempt, self.event, self.scope, self.profile, self.full, self.case)
        if not (re.fullmatch(r"[a-f0-9]{40}", self.sha)
                and all(re.fullmatch(r"[1-9][0-9]{0,19}", x) for x in (self.run, self.attempt))
                and self.event in {"push", "pull_request", "workflow_dispatch"} and self.scope in SCOPES
                and (self.scope not in LAB_ONLY or (self.event == "workflow_dispatch" and self.full == "true"))
                and self.profile in SHARDS and self.full in {"true", "false"}
                and (self.profile in {"chromium", "mobile-chrome", "webkit-iphone-x"} if self.scope == "smoke"
                     else self.scope.rsplit("-", 1)[0] == self.profile)
                and re.fullmatch(r"[a-f0-9]{64}", self.case)):
            raise ValueError("Invalid source checkout, job, profile or case reference")
        return ".".join(("gf3d1", *parts))

    @classmethod
    def parse(cls, token):
        parts = token.split(".")
        if len(parts) != 9 or parts[0] != "gf3d1":
            raise ValueError("Invalid diagnostic reference version or length")
        result = cls(*parts[1:])
        result.token()
        return result

    @property
    def config(self):
        return "playwright.smoke.config.ts" if self.scope == "smoke" else "playwright.config.ts"


def fingerprint(key):
    return sha256(key.encode("utf-8")).hexdigest()


def selector(key):
    _, path, *titles = json.loads(key)
    if (not re.fullmatch(r"e2e/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+\.spec\.ts", path)
            or not titles or not all(isinstance(t, str) and t and t == t.strip()
                                     and DELIMITER.strip() not in t and not any(ord(c) < 32 for c in t)
                                     for t in titles)):
        raise ValueError("Case cannot be expressed as a literal Playwright test-list entry")
    return DELIMITER.join([path.removeprefix("e2e/"), *titles])


def exact(discovery, target):
    matches = [k for k in inventory(discovery) if fingerprint(k) == target.case and json.loads(k)[0] == target.profile]
    if len(matches) != 1:
        raise ValueError("Expected exactly one case in this checkout, configuration and project")
    return matches[0]


def verify_one(report, key):
    rows = inventory(report)
    if list(rows) != [key]:
        raise ValueError("Playwright selected zero, extra or different cases; not an exact replay")
    return rows[key]


def verified_source(ref, archive, expected_digest):
    """Check original bytes before/after a re-run, without extracting or executing anything."""
    if not re.fullmatch(r"[a-f0-9]{64}", expected_digest):
        raise ValueError("Use the SHA-256 printed by GitHub for the original uploaded ZIP")
    if not archive.is_file() or archive.stat().st_size > 2 * 1024 ** 3:
        raise ValueError("Original archive missing or larger than the diagnostic reader limit")
    with archive.open("rb") as raw:
        digest = sha256()
        for chunk in iter(lambda: raw.read(1024 * 1024), b""):
            digest.update(chunk)
        if digest.hexdigest() != expected_digest:
            raise ValueError("Original ZIP digest mismatch")
        with ZipFile(raw) as z:
            prefix = "browser-smoke/" if ref.scope == "smoke" else ""

            def document(name):
                entries = [e for e in z.infolist() if e.filename == prefix + name]
                if len(entries) != 1 or entries[0].file_size > 96 * 1024 ** 2:
                    raise ValueError(f"Missing, duplicate or oversized original {name}")
                return json.loads(z.read(entries[0]).decode("utf-8-sig"))

            if document("identity.json") != {"identity": [ref.sha, ref.run, ref.attempt], "shard": ref.scope}:
                raise ValueError("Original report belongs to a different checkout, run, attempt or job")
            report = document("results.json")
            key = exact(report, ref)
            observations = [r for r in inventory(report)[key]["results"] if r.get("status") in BAD]
            if not observations:
                raise ValueError("Case had no recorded failure in the original artifact")
            first = observations[0]
            return {"purpose": "diagnostic-only", "originalReference": ref.token(), "archiveSha256": expected_digest,
                    "firstFailure": first["status"], "traceReferencedByFirstFailure": any(
                        a.get("name") == "trace" for a in first.get("attachments", []))}


def html_text(value):
    return escape(" ".join(value.split())[:300]).replace("&#x27;", "&#39;")


def summary(report, scope, env, source):
    if env.get("GITHUB_REPOSITORY") != REPO or scope not in SCOPES:
        raise ValueError("Unsupported repository or browser scope")
    if scope in LAB_ONLY and (env.get("GF3_WALL_LAB") != "optimized" or selected_shards(env) != LAB_SHARDS):
        raise ValueError("A laboratory-only shard needs its actual optimized dispatch")
    sha, run, attempt = source
    if not re.fullmatch(r"[1-9][0-9]{0,19}", run) or not re.fullmatch(r"[1-9][0-9]{0,19}", attempt):
        raise ValueError("Invalid original run or attempt")
    url = f"{BASE}/{run}"
    lines = ["### Diagnose a browser failure (not release evidence)",
             f"[Original run {run}, attempt {attempt}]({url}/attempts/{attempt})."]
    check = env.get("GF3_CHECK_ID", "")
    if re.fullmatch(r"[1-9][0-9]{0,19}", check):
        lines.append(f"[Original job log]({url}/job/{check}).")
    artifact = env.get("GF3_ARTIFACT_ID", "")
    digest = ""
    if re.fullmatch(r"[1-9][0-9]{0,19}", artifact):
        lines.append(f"[Original report and available traces, artifact {artifact}]({url}/artifacts/{artifact}).")
        digest = env.get("GF3_ARTIFACT_DIGEST", "").removeprefix("sha256:")
        if re.fullmatch(r"[a-f0-9]{64}", digest):
            lines.append(f"Archive SHA-256: <code>{digest}</code>.")
        lines.append("Save that archive privately **before** any Actions re-run. A link alone is not a backup.")
    else:
        lines.append("No confirmed artifact ID; original traces may not be available.")
    lines.append("Use only a reviewed, clean checkout of this SHA in an isolated test environment.")
    rows = inventory(report)
    count = 0
    for key, test in rows.items():
        failures = [r for r in test.get("results", []) if r.get("status") in BAD]
        if not failures:
            continue
        profile, path, *titles = json.loads(key)
        ref = Case(sha, run, attempt, env.get("GITHUB_EVENT_NAME", ""), scope, profile,
                   env.get("GF3_FULL", "").lower(), fingerprint(key))
        token = ref.token()
        first = failures[0]
        status = first["status"]
        # Never paste raw exception messages, HTML, request bodies or fixture data into summaries.
        duration = first.get("duration")
        observation = f"{status} after {duration} ms" if type(duration) is int and duration >= 0 else status
        lines.append(f"\n<code>{html_text(path)} / {html_text(' / '.join(titles))}</code> "
                     f"({profile}, earliest recorded failed result: {observation}).")
        try:
            selector(key)
        except ValueError:
            lines.append("This title cannot be selected exactly. Inspect the original job; no command generated.")
        else:
            lines.extend(["", "~~~text", f"{COMMAND} {token}", "~~~"])
            if re.fullmatch(r"[a-f0-9]{64}", digest):
                lines.extend(["Fast hosted diagnostic when original reports and builds remain available.",
                              "Replace REVIEWED_TOOLS_REF with a reviewed branch that includes the archived runner.",
                              "~~~text", f"gh workflow run ci.yml --repo {REPO} --ref REVIEWED_TOOLS_REF "
                              f"-f profile={profile} -f spec={token} -f full=false", "~~~"])
                lines.extend(["Verify the downloaded original ZIP (use its path instead of ORIGINAL.zip):", "~~~text",
                              f"python -B FrontEnd/scripts/ci-browser/replay_case.py verify-saved {token} ORIGINAL.zip {digest}",
                              "~~~"])
        count += 1
        if count == 20:
            lines.append("Summary limited to twenty cases; consult the original report for the full list.")
            break
    if not count:
        lines.append("No individual failure identified in this report; inspect the original job.")
    lines.append("\nA diagnostic pass never repairs a red release. Do not retry an unexplained assertion or POST to approve a release.")
    return "\n".join(lines) + "\n"


def current_checkout(ref):
    current = identity()[0]
    if current != ref.sha:
        raise ValueError(f"Wrong checkout: expected {ref.sha}; found {current}. No checkout or fetch performed.")
    dirty = subprocess.check_output(["git", "status", "--porcelain=v1", "--untracked-files=all"],
                                    cwd=ROOT, text=True)
    if dirty.strip():
        raise ValueError("Use a clean disposable checkout; no local changes were removed")
    if os.environ.get("PLAYWRIGHT_BASE_URL"):
        raise ValueError("External Playwright base URLs are disabled")


def play(args, env, report, *, check=True):
    return subprocess.run(
        ["node", "node_modules/@playwright/test/cli.js", "test", "--workers=1", "--retries=0", "--forbid-only", *args],
        cwd=FRONTEND, env={**env, "PLAYWRIGHT_JSON_OUTPUT_FILE": str(report)},
        check=check, shell=False, stdout=subprocess.DEVNULL if "--list" in args else None).returncode


def replay(ref, list_only=False, hosted=False):
    current_checkout(ref)
    if hosted and not (os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
                       and os.environ.get("GITHUB_REPOSITORY") == REPO and os.environ.get("GF3_E2E_PREBUILT") == "1"):
        raise ValueError("Hosted inputs require the fresh, manually dispatched diagnostic job")
    if not (FRONTEND / "node_modules/@playwright/test/cli.js").is_file():
        raise ValueError("Install the locked frontend dependencies (npm ci) in this disposable checkout first")
    parent = ROOT / "GF3.Tests/TestResults/diagnostic"
    parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="case-", dir=parent))
    print(f"Diagnostic evidence (not release proof): {work}", flush=True)
    receipt = {"schema": 1, "purpose": "diagnostic-only", "sourceReference": ref.token(), "checkout": ref.sha,
               "config": ref.config, "sourceRun": ref.run, "sourceAttempt": ref.attempt,
               "sourceScope": ref.scope, "diagnosticRun": os.environ.get("GITHUB_RUN_ID") if hosted else None,
               "diagnosticAttempt": os.environ.get("GITHUB_RUN_ATTEMPT") if hosted else None, "state": "starting"}
    env = {**os.environ, "GF3_FULL": ref.full, "CI": "true", "GF3_E2E_NO_PROXY": "1", "PLAYWRIGHT_HTML_OPEN": "never"}
    if not hosted:
        env.pop("GF3_E2E_PREBUILT", None)
        env.pop("GF3_BUILD_ID", None)
    base_args = [f"--config={ref.config}", f"--project={ref.profile}"]
    try:
        # Discover under the source smoke/full config, then check the *installed CLI* resolves exactly one ID.
        play([*base_args, "--list", "--reporter=json"], env, work / "discovery.json")
        key = exact(read(work / "discovery.json"), ref)
        receipt["selected"] = json.loads(key)
        print("Selected in", ref.config, ":", ascii(receipt["selected"]), flush=True)
        test_list = work / "case.txt"
        test_list.write_text(selector(key) + "\n", encoding="utf-8")
        args = [*base_args, f"--test-list={test_list}"]
        play([*args, "--list", "--reporter=json"], env, work / "selection.json")
        verify_one(read(work / "selection.json"), key)
        if list_only:
            current_checkout(ref)
            receipt["state"] = "listed-not-executed"
            return 0
        # A local shard may use an actual backend fixture; never run one against a prior revision's publish.
        if not hosted and ref.scope != "smoke":
            subprocess.run(["dotnet", "publish", "../GF3.WebApi/WebApi.csproj", "-c", "Release",
                            "-o", "../GF3.Tests/TestResults/e2e-web"], cwd=FRONTEND, env=env, check=True)
        code = play([*args, "--trace=on", f"--output={work / 'artifacts'}", "--reporter=line,json"],
                    env, work / "results.json", check=False)
        row = verify_one(read(work / "results.json"), key)
        if len(row["results"]) != 1 or row["results"][0]["status"] == "skipped":
            raise ValueError("Case did not execute exactly once; no diagnostic result")
        current_checkout(ref)
        receipt["status"] = row["results"][0]["status"]
        receipt["state"] = "passed-diagnostic-only" if code == 0 and passed(row) else "failed-diagnostic"
        return 0 if receipt["state"] == "passed-diagnostic-only" else 1
    finally:
        if receipt["state"] == "starting":
            receipt["state"] = "incomplete"
        write(work / "receipt.json", receipt)


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    subs = cli.add_subparsers(dest="action", required=True)
    summarize = subs.add_parser("summarize", help="append an attempt-specific diagnostic card to the failed job")
    summarize.add_argument("scope", choices=sorted(SCOPES))
    summarize.add_argument("report", type=Path)
    saved = subs.add_parser("verify-saved", help="check the downloaded original attempt artifact, without extraction")
    saved.add_argument("reference")
    saved.add_argument("archive", type=Path)
    saved.add_argument("digest", help="SHA-256 recorded by the original GitHub upload")
    check = subs.add_parser("check", help="check the original SHA and project before preparing a runner")
    check.add_argument("reference")
    check.add_argument("profile", choices=sorted(SHARDS))
    run = subs.add_parser("run", help="diagnose one case; does not contact GitHub or qualify a release")
    run.add_argument("reference")
    run.add_argument("--list-only", action="store_true")
    run.add_argument("--hosted", action="store_true", help=argparse.SUPPRESS)
    args = cli.parse_args(argv)
    try:
        if args.action == "verify-saved":
            print(json.dumps(verified_source(Case.parse(args.reference), args.archive, args.digest), indent=2))
            return 0
        if args.action == "check":
            ref = Case.parse(args.reference)
            if args.profile != ref.profile:
                raise ValueError("Selected project differs from the original failure")
            current_checkout(ref)
            return 0
        if args.action == "run":
            return replay(Case.parse(args.reference), args.list_only, args.hosted)
        stamp = identity()
        if read(args.report.with_name("identity.json")) != {"identity": stamp, "shard": args.scope}:
            raise ValueError("Original job report stamp does not match the generating attempt")
        data = summary(read(args.report), args.scope, os.environ, stamp)
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as file:
            file.write(data)
        return 0
    except (ValueError, KeyError, TypeError, OSError, BadZipFile, subprocess.SubprocessError) as error:
        print(f"Exact diagnostic unavailable: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
