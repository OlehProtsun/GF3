#!/usr/bin/env python3
"""Discover and approve an ordinary PROD2 release for the installed release engine."""

import argparse
from contextlib import contextmanager
import importlib.util
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import signal
import sqlite3
import stat
import subprocess
import sys
import tempfile
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


ENGINE = Path(__file__).with_name("gf3_release.py")
ENGINE_SPEC = importlib.util.spec_from_file_location("gf3_release", ENGINE)
release = importlib.util.module_from_spec(ENGINE_SPEC)
ENGINE_SPEC.loader.exec_module(release)

REPOSITORY = "OlehProtsun/GF3"
BRANCH = "PROD2"
REF = f"refs/heads/{BRANCH}"
TRACKING_REF = f"refs/remotes/origin/{BRANCH}"
WORKFLOW_ID = 306281689
WORKFLOW_PATH = ".github/workflows/ci.yml"
JOBS = {"Build and test", "Playwright smoke", "Docker image"}
APPROVAL = Path("/etc/gfctl/approved-release.conf")
MAINTENANCE_REVIEW = Path("/etc/gfctl/maintenance-review.json")
MAINTENANCE_TOOLING_REVIEW = Path("/etc/gfctl/maintenance-tooling-review.json")
DEPLOY_LOCK = Path("/run/lock/gf3-prod-deploy.lock")
_CONTROL_SESSION = None  # Populated only by main while it owns the existing stock prepare lock.
SYSTEM_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
ALLOWED_ORIGINS = {
    f"{scheme}{REPOSITORY.lower()}{suffix}"
    for scheme in ("https://github.com/", "git@github.com:", "ssh://git@github.com/")
    for suffix in ("", ".git")
}
MAINTENANCE_DIRS = (
    ".github/workflows/", ".github/actions/", "deploy/", "ops/", "infra/", "infrastructure/", "systemd/",
    "scripts/", "nginx/", "certbot/",
    "dataaccesslayer/migrations/", "dataaccesslayer/models/databasecontext/", "dataaccesslayer/administration/",
    "gf3.webapi/infrastructure/",
)
MAINTENANCE_FILES = {
    ".dockerignore", ".gitattributes", ".gitignore", ".gitmodules", "dockerfile", "gf3.webapi/program.cs",
}
HELPER_PATH = "deploy/security/gf3_prepare_release.py"
ENGINE_PATH = "deploy/security/gf3_release.py"
# One reviewed transition for the PROD2 preflight dispatcher hotfix.
PREFLIGHT_HOTFIX_BLOBS = ("5d24a4a03ae6ed3ed354bfed5c27e812954483b9", "45aecfd170368512a92371f1916157147fd208c3")
GIT_OPERATIONS = (
    "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "REBASE_HEAD", "rebase-apply", "rebase-merge", "sequencer",
    "BISECT_START", "info/grafts",
)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def github(path, **query):
    url = f"https://api.github.com/repos/{REPOSITORY}/actions/{path}"
    if query:
        url += "?" + urlencode(query)
    request = Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "gf3-prod2",
                                    "X-GitHub-Api-Version": "2022-11-28", "Cache-Control": "no-cache"})
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=15) as response:
            return json.load(response)
    except (URLError, OSError, ValueError, UnicodeError):
        raise release.ReleaseError("GitHub CI verification unavailable") from None


def public_tip():
    # The TUI discovers one canonical branch through an ordinary public read.
    # No git fetch, credentials, proxy, redirects, owner-supplied URL or ref.
    request = Request(f"https://api.github.com/repos/{REPOSITORY}/git/ref/heads/{BRANCH}",
                      headers={"Accept": "application/vnd.github+json", "User-Agent": "gf3-prod2",
                               "X-GitHub-Api-Version": "2022-11-28", "Cache-Control": "no-cache"})
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=15) as response:
            raw = response.read(16385)
        release.require(0 < len(raw) <= 16384, "Canonical PROD2 branch response is not bounded")
        doc = json.loads(raw)
        target = doc.get("object") if type(doc) is dict and doc.get("ref") == REF else None
        release.require(type(target) is dict and target.get("type") == "commit"
                        and type(target.get("sha")) is str and release.SHA.fullmatch(target["sha"]),
                        "Canonical PROD2 branch identity is invalid")
        return target["sha"]
    except (URLError, OSError, ValueError, UnicodeError):
        raise release.ReleaseError("Canonical PROD2 branch read is unavailable") from None


def github_rows(document, key):
    rows = document.get(key) if isinstance(document, dict) else None
    release.require(isinstance(rows, list) and document.get("total_count") == len(rows)
                    and all(isinstance(row, dict) for row in rows),
                    "GitHub CI returned incomplete or invalid results")
    return rows


def positive_number(value):
    return type(value) is int and value > 0


def verify_ci(sha):
    runs = github_rows(github(f"workflows/{WORKFLOW_ID}/runs", branch=BRANCH, event="push",
                              head_sha=sha, per_page=100), "workflow_runs")
    release.require(runs, "No PROD2 push CI run exists for the target SHA")
    for run in runs:
        release.require(
            run.get("workflow_id") == WORKFLOW_ID and run.get("name") == "CI"
            and run.get("path") in (WORKFLOW_PATH, f"{WORKFLOW_PATH}@{REF}")
            and run.get("head_branch") == BRANCH and run.get("event") == "push" and run.get("head_sha") == sha
            and all(isinstance(run.get(key), dict) and run[key].get("full_name") == REPOSITORY
                    for key in ("repository", "head_repository"))
            and all(positive_number(run.get(key)) for key in ("id", "run_number", "run_attempt")),
            "GitHub returned a CI run with an unexpected identity, event, branch or SHA",
        )
    release.require(len({run["run_number"] for run in runs}) == len(runs), "GitHub returned ambiguous CI runs")
    latest = max(runs, key=lambda run: run["run_number"])
    run_id, attempt = latest["id"], latest["run_attempt"]
    release.require(latest.get("status") == "completed" and latest.get("conclusion") == "success",
                    f"Latest PROD2 CI run {run_id} attempt {attempt} is pending or unsuccessful")
    jobs = github_rows(github(f"runs/{run_id}/attempts/{attempt}/jobs", per_page=100), "jobs")
    for name in sorted(JOBS):
        matching = [job for job in jobs if job.get("name") == name]
        release.require(len(matching) == 1 and all(
            matching[0].get(key) == value for key, value in {
                "run_id": run_id, "run_attempt": attempt, "head_sha": sha, "head_branch": BRANCH,
                "workflow_name": "CI", "status": "completed", "conclusion": "success",
            }.items()), f"CI job {name} lacks a successful result for the latest exact attempt")
    return run_id, attempt


def protected_file(path):
    release.safe_path(path, private=True)
    info = path.lstat()
    release.require(stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600,
                    f"Expected a protected mode-0600 file: {path}")
    return path.read_bytes()


def approval_value(contents, key, pattern):
    # The existing menu uses unquoted assignments. Preserve unrelated bytes, including CRLF and comments.
    assignments = re.findall(rb"(?m)^[ \t]*(?:export[ \t]+)?" + key + rb"[ \t]*=([^\r\n]*)", contents)
    exact = list(re.finditer(rb"(?m)^" + key + rb"=(" + pattern + rb")(?=\r?$)", contents))
    release.require(len(assignments) == len(exact) == 1, f"Invalid or duplicate {key.decode()} in release approval")
    return exact[0]


def read_approval():
    contents = protected_file(APPROVAL)
    sha = approval_value(contents, b"APPROVED_SHA", rb"[0-9a-f]{40}")
    pin = approval_value(contents, b"NGINX_IMAGE", rb"nginx@sha256:[0-9a-f]{64}")
    return contents, sha.span(1), pin[1].decode()


def sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def approve(approval, target):
    contents, (start, end), _ = approval
    backup = Path(tempfile.mkdtemp(prefix="approval-", dir=release.STATE)) / APPROVAL.name
    release.write(backup, contents)
    sync_directory(backup.parent)
    sync_directory(release.STATE)
    print(f"Previous approval saved to {backup}", flush=True)
    release.write(APPROVAL, contents[:start] + target.encode("ascii") + contents[end:])
    sync_directory(APPROVAL.parent)


def check_origin():
    urls = release.git("remote", "get-url", "--all", "origin").splitlines()
    release.require(len(urls) == 1 and urls[0].lower() in ALLOWED_ORIGINS,
                    "origin must fetch directly from the approved GitHub repository")


def check_checkout():
    git = release.git
    git_dir = release.ROOT / ".git"
    release.safe_path(git_dir)
    release.require(git_dir.is_dir() and Path(git("rev-parse", "--show-toplevel").rstrip("\n")) == release.ROOT
                    and Path(git("rev-parse", "--absolute-git-dir").rstrip("\n")) == git_dir
                    and git("rev-parse", "--is-shallow-repository").strip() == "false",
                    "Expected the main, complete production Git checkout")
    release.require(git("symbolic-ref", "HEAD").strip() == REF, "Expected PROD2 checkout")
    check_origin()
    release.check_git_write_ready()
    release.require(not any(os.path.lexists(git_dir / name) for name in GIT_OPERATIONS)
                    and not git("for-each-ref", "--format=%(refname)", "refs/replace"),
                    "Production checkout has a Git operation in progress or replacement objects")
    release.require(not any(git_dir.glob("*.lock")) and not any((git_dir / "refs").rglob("*.lock")),
                    "Git metadata lock exists; identify its owner before retrying")
    flags = git("ls-files", "-v", "-z").split("\0")
    release.require(all(row.startswith("H ") for row in flags if row),
                    "Unexpected Git index flags (including assume-unchanged or skip-worktree)")
    release.require(not git("-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false", "--no-optional-locks",
                            "status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none"),
                    "Production checkout is dirty")
    head = git("rev-parse", "--verify", "HEAD").strip()
    release.require(release.SHA.fullmatch(head), "Expected a full Git SHA at HEAD")
    return head


def fetch_tip():
    check_origin()
    release.git("fetch", "--no-tags", "origin", f"{REF}:{TRACKING_REF}")
    sha = release.git("rev-parse", "--verify", f"{TRACKING_REF}^{{commit}}").strip()
    release.require(release.SHA.fullmatch(sha), "Expected the full PROD2 tip SHA")
    return sha


def active_release():
    bundle = release.active_bundle()
    release.safe_path(bundle / "compose.json", private=True)
    release.require((bundle / "compose.json").is_file(), "Active release is missing its Compose manifest")
    manifest = json.loads(protected_file(bundle / "release.json"))
    sha = manifest.get("sha") if isinstance(manifest, dict) else None
    release.require(isinstance(sha, str) and release.SHA.fullmatch(sha), "Invalid active release manifest SHA")
    return bundle, manifest


def rollback_status(manifest):
    previous = manifest.get("previous")
    if isinstance(previous, str):
        bundle = Path(previous)
        if bundle.parent == release.STATE and bundle.name.startswith("rollback-") and bundle.exists():
            release.safe_path(bundle, private=True)
            database = bundle / "SQLite.db"
            if (bundle / "compose.json").is_file() and database.is_file() and database.stat().st_size:
                return f"Retained rollback bundle and SQLite snapshot present at {bundle}."
    return "Active manifest has no retained rollback bundle with a SQLite snapshot."


def critical_path(name, build_inputs=False):
    path = name.lower()
    return ((path.startswith(MAINTENANCE_DIRS) and not path.startswith("deploy/security/tests/"))
            or path in MAINTENANCE_FILES
            or path.startswith(("gf3.webapi/appsettings", "dockerfile.", "docker-compose", "compose."))
            or path.rsplit("/", 1)[-1].startswith(("gf3_release", "gf3_guard", "databasemigration"))
            or path.endswith((".service", ".timer", ".socket"))
            or (build_inputs and (path.endswith((".csproj", ".props", ".targets", ".sln", ".sh"))
                                  or path in {"nuget.config", "global.json"})))


# Only the accepted, no-schema-change v1 handover. The reviewed tool kit and the
# deployable application are distinct Git objects. The final target SHA is bound
# by detached operator approval, not embedded in its own commit.
FIRST_SOURCE = "1a8d5da3f2a1e874bba2a8e59232fee01cec880f"
FIRST_MIGRATIONS = "a9e55199cd6af8a3f0c021a7aa9deb6865433b1c"
FIRST_KIND = "gf3-single-host-first-transition/1"
FIRST_USED = "first-transition-consumed.json"
FIRST_PINNED = {
    "DataAccessLayer/DataAccessLayer.csproj": "1714c115cb6d6b448ed5ff050a5bc9362e18e913",
    "DataAccessLayer/Gf3LegacyMigrationSources.targets": "a3d5aa57407c92f91d94c9c149333e1c382eeb2e",
    "DataAccessLayer/Models/DataBaseContext/Extensions.cs": "b5523dfa1fcedc031bd79c04b8cd17aa7e21ac1d",
    "GF3.Tests/GfctlV2MigrationTests.cs": "a013280063fcd8e40dc0f0d0a6054dd3656192f2",
    "GF3.WebApi/Infrastructure/DatabaseMigrationStartup.cs": "9a3e42cb36674effc3d1a533ff4e4e4918d1f46b",
    "GF3.WebApi/Infrastructure/GfctlEfCatalog.cs": "cbb97171d42b63a6aefa8a372beeca18735759bf",
    "GF3.WebApi/Infrastructure/GfctlV2Startup.cs": "07ff389ae727c67c87af3dd6b7c99453592ff8d2",
    "GF3.WebApi/Program.cs": "a214cf3923c01163e4b60e333b7112194363ee6d",
    "deploy/security/tests/rehearse_release.py": "3a66ed9308ba6f3be9b0be586045feea6664da33",
}
FIRST_HOOKS = {"prepare": HELPER_PATH, "engine": ENGINE_PATH, "control": "deploy/security/gf3_same_host_control.py"}
FIRST_TEST = "deploy/security/tests/test_first_transition.py"


def first_transition_delta(git, before, target):
    """Also used offline; never accepts a path filter, input manifest, or candidate-supplied code."""
    release.require(before == FIRST_SOURCE and release.SHA.fullmatch(target) and before != target,
                    "first transition must begin at the exact reviewed v1 release")
    git("merge-base", "--is-ancestor", before, target)
    tree = git("rev-parse", "--verify", target + "^{tree}").strip()
    release.require(release.SHA.fullmatch(tree) and all(
        git("rev-parse", "--verify", rev + ":DataAccessLayer/Migrations").strip() == FIRST_MIGRATIONS
        for rev in (before, target)), "first transition changes the EF migration tree")
    parts = git("diff", "--raw", "--no-abbrev", "--no-renames", "--no-ext-diff", "-z", before, target, "--").split("\0")
    release.require(parts[-1] == "" and len(parts) % 2 == 1, "invalid first-transition Git delta")
    allowed = set(FIRST_PINNED) | set(FIRST_HOOKS.values()) | {FIRST_TEST}
    changes = []
    for header, path in zip(parts[:-1:2], parts[1::2], strict=True):
        m = re.fullmatch(r":(000000|100644) (100644) ([0-9a-f]{40}) ([0-9a-f]{40}) ([AM])", header)
        release.require(m is not None and path in allowed, "unreviewed first-transition path, status or mode")
        old, new, ob, nb, status = m.groups()
        release.require((status == "A") == (old == "000000") == (ob == "0" * 40) and nb != "0" * 40
                        and FIRST_PINNED.get(path, nb) == nb, "unexpected first-transition Git blob")
        changes.append(dict(path=path, status=status, old_mode=old, new_mode=new, old_blob=ob, new_blob=nb))
    release.require(len(changes) == len(allowed) and {r["path"] for r in changes} == allowed,
                    "incomplete first-transition Git delta")
    return dict(kind=FIRST_KIND, before=before, target=target, target_tree=tree, migrations_tree=FIRST_MIGRATIONS,
                changes=sorted(changes, key=lambda x: x["path"]))


def first_transition_required(current, target):
    return current == FIRST_SOURCE and current != target and bool(release.git(
        "diff", "--name-only", "--no-ext-diff", "--no-renames", "-z", current, target, "--", FIRST_HOOKS["control"]))


def first_transition_grant(current, target, ci, control, module, request):
    delta = first_transition_delta(release.git, current, target)
    state, row = control._owned(request)
    release.require(state["owner"] == "v2" and row["action"] == "deploy" and row["target"] == target
                    and row["generation"] == state["generation"] and row["status"] in {"running","live-intent"}
                    and row.get("ingress_sha256") == control.current_v2_ingress(), "first transition requires active v2 [11]")
    # Source code must also match the independently enrolled, sealed installer.
    _, hooks = control.reviewed_tools()
    for role, name in FIRST_HOOKS.items():
        raw = hooks[role]
        target_bytes = release.git("cat-file", "blob", f"{target}:{name}").encode("utf-8", "surrogateescape")
        release.require(target_bytes == raw,
                        "first-transition hook differs from installed reviewed bytes")
    machine = module.sealed_read(control.machine, control.uid, 64).decode("ascii").strip()
    release.require(re.fullmatch(r"[a-f0-9]{32}", machine) and len(ci) == 2 and all(positive_number(x) for x in ci),
                    "no current host or canonical CI for first transition")
    raw = module.sealed_read(release.STARTUP_ROOT / "first-transition.json", control.uid, 16384, private=True)
    sig = module.sealed_read(release.STARTUP_ROOT / "first-transition.json.sig", control.uid, 8192)
    module.verify_first_approval(raw, sig, uid=control.uid)
    d = module.decode(raw)
    now = int(control.now())
    release.require(type(d) is dict and type(d.get("issued")) is int and type(d.get("expires")) is int
                    and 0 < d["issued"] <= now < d["expires"] <= d["issued"] + 86400,
                    "first-transition approval expired or invalid")
    expected = {**delta, "machine_sha256": hashlib.sha256(("gf3-same-host-release-v1:" + machine).encode()).hexdigest(),
                "ci": {"run": ci[0], "attempt": ci[1]}, "issued": d["issued"], "expires": d["expires"]}
    release.require(module.canonical(expected) + b"\n" == raw, "first-transition approval does not match exact release")
    release.require(not os.path.lexists(release.STATE / FIRST_USED), "first-transition approval already consumed")
    return hashlib.sha256(raw).hexdigest(), d["expires"]


def first_transition_prepare(current, target, expected_ci):
    release.require(_CONTROL_SESSION is not None and expected_ci is not None,
                    "first transition requires the installed v2 [11] with current canonical CI")
    control, module, request, _ = _CONTROL_SESSION
    def state():
        snapshot = maintenance_state(target, live=True)
        release.require(snapshot[0] == current and snapshot[-1] == expected_ci, "first-transition release or CI changed")
        return snapshot, first_transition_grant(current, target, expected_ci, control, module, request)
    with release.lock(DEPLOY_LOCK):
        reviewed, (grant, signed_until) = state()
        release.maintenance_tool(target, Path(__file__).absolute())
    with candidate(target, reviewed[4]) as source:
        release.require(engine("preflight", source, target) == 0, "first-transition managed preflight failed")
    print(f"One-time, same-schema handover: {current} -> {target}. CI {expected_ci[0]}/{expected_ci[1]}. "
          "Traffic will be fenced for a verified full backup and read-only health. No live EF migration.", flush=True)
    if not confirm(target):
        return 0
    with release.lock(DEPLOY_LOCK) as held:
        release.require(state() == (reviewed, (grant, signed_until)), "first-transition inputs changed after review")
        bundle = Path(tempfile.mkdtemp(prefix=f"maintenance-{target[:12]}-", dir=release.STATE))
        nonce = secrets.token_hex(32)
        now = int(control.now())
        expires = min(now + 180, signed_until)
        release.require(now < expires, "first-transition approval expired before preparing the handover")
        control_write_intent(held, target)
        release.store(bundle / "capability.json", dict(kind=FIRST_KIND, nonce=nonce, target=target, before=current,
                      request=request, grant=grant, review=review_digest(reviewed), expires=expires))
        sync_directory(bundle)
        sync_directory(release.STATE)
    return engine("maintenance-deploy", bundle, target, nonce)


def changed_paths(before, target):
    try:
        release.git("merge-base", "--is-ancestor", before, target)
    except release.ReleaseError:
        raise release.ReleaseError("Cannot establish a fast-forward from the current release to PROD2") from None
    changes = release.git("diff", "--raw", "--no-abbrev", "--no-ext-diff", "--no-renames", "-z",
                          before, target, "--").split("\0")
    paths = []
    maintenance = []
    for header, name in zip(changes[:-1:2], changes[1::2], strict=True):
        old_mode, new_mode, old_blob, new_blob, status = header[1:].split()
        paths.append((status, name))
        if name == HELPER_PATH and new_mode == "100644" and (
                release.git("hash-object", "--no-filters", str(Path(__file__).absolute())).strip()
                == release.git("rev-parse", f"{target}:{HELPER_PATH}").strip()):
            # The reviewed helper can enter the live tree once it has been installed explicitly.
            continue
        if (name == ENGINE_PATH and (status, old_mode, new_mode) == ("M", "100644", "100644")
                and (old_blob, new_blob) == PREFLIGHT_HOTFIX_BLOBS
                and release.git("hash-object", "--no-filters", str(ENGINE)).strip() == new_blob):
            continue
        if critical_path(name) or {old_mode, new_mode}.intersection(("120000", "160000")):
            maintenance.append(name)
    if maintenance:
        print("Changed paths requiring maintenance:", flush=True)
        for name in maintenance:
            print(f"  {ascii(name)}", flush=True)
        raise release.ReleaseError("Separate manual maintenance approval required")
    return paths


def engine(*arguments):
    # Keep the engine's own stage, Git audit and rollback diagnostics on the operator's terminal.
    params = {}
    if _CONTROL_SESSION is not None:
        _, module, request, fd = _CONTROL_SESSION
        # The child retains this same open file description if SSH or the parent process disappears.
        params = {"env": {**release.ENV, module.REQ_ENV: request, module.FD_ENV: str(fd)}, "pass_fds": (fd,)}
    with subprocess.Popen(("/usr/bin/python3", "-I", str(ENGINE), *map(str, arguments)),
                          start_new_session=True, stdin=subprocess.DEVNULL, **({"env": release.ENV} | params)) as process:
        interrupted = False
        while True:
            try:
                return process.wait()
            except KeyboardInterrupt:
                if not interrupted:
                    # Let the engine handle recovery, and keep waiting until it reports the result.
                    process.send_signal(signal.SIGTERM)
                    interrupted = True


def source_env():
    path = release.ROOT / "deploy/.env"
    release.safe_path(path, private=True)
    release.require(path.is_file(), "Production deploy/.env must be a regular file")
    return path.read_bytes()


@contextmanager
def candidate(sha, environment):
    with tempfile.TemporaryDirectory(prefix="preflight-", dir=release.STATE) as directory:
        worktree = Path(directory) / "source"
        env_file = worktree / "deploy/.env"
        release.git("worktree", "add", "--detach", str(worktree), sha)
        copied = False
        try:
            release.safe_path(env_file.parent)
            release.require(not os.path.lexists(env_file), "Target already contains deploy/.env")
            release.write(env_file, environment)
            copied = True
            yield worktree
        finally:
            try:
                if copied:
                    env_file.unlink(missing_ok=True)
            finally:
                release.git("worktree", "remove", "--force", str(worktree))


def verify_health(expected_sha, baseline, nginx_image):
    release.require(release.git("rev-parse", "HEAD").strip() == expected_sha, "Git HEAD does not match the expected SHA")
    bundle, manifest = active_release()
    release.require(manifest["sha"] == expected_sha, "Active manifest does not match the expected SHA")
    release.require(release.topology() == baseline
                    and tuple(manifest.get("baseline", baseline)) == baseline,
                    "Production network or database volume differs from baseline")
    app = release.container("gf3-app")["State"]
    nginx = release.container("nginx")
    release.require(app["Running"] and app.get("Health", {}).get("Status") == "healthy", "App container is unhealthy")
    release.require(nginx["State"]["Running"], "Nginx is not running")
    pinned, = release.docker_json("image", "inspect", nginx_image)
    release.require(nginx["Image"] == pinned["Id"], "Running Nginx does not match the approved image digest")
    health = json.loads(release.curl("https", "/api/health", "--fail"))
    release.require(health.get("status") == "ok" and health.get("canConnect") is True, "HTTPS health check failed")
    release.require(release.timer_state() == (True, True), "Guard timer is not enabled and active")
    release.require((bundle / "guard-enabled").is_file(), "Active release is missing the Guard marker")


def confirm(sha):
    release.require(sys.stdin.isatty(), "Deployment confirmation requires an interactive terminal")
    try:
        return input(f"Deploy PROD2 {sha}? [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def prepare(check_only, expected_target=None, expected_ci=None):
    stock_options = {"expected_ci": expected_ci} if expected_ci is not None else {}
    with release.lock(DEPLOY_LOCK):
        release.no_active_maintenance()
        current = check_checkout()
        target = fetch_tip()
        release.require(expected_target is None or target == expected_target, "PROD2 tip differs from the reviewed request")
        migrations = release.git("diff", "--no-ext-diff", "--no-renames", "--diff-filter=A", "--name-only", "-z",
                                 current, target, "--", "DataAccessLayer/Migrations").split("\0")
    if first_transition_required(current, target):
        release.require(not check_only, "use the separately signed installed first-transition request")
        return first_transition_prepare(current, target, expected_ci)
    if any(re.fullmatch(r"DataAccessLayer/Migrations/[0-9]{14}_[A-Za-z][A-Za-z0-9_]*(?:\.Designer)?\.cs", name)
           for name in migrations):
        if check_only:
            with release.lock(DEPLOY_LOCK):
                reviewed = maintenance_state(target, live=True)
                tool = release.maintenance_tool(target, Path(__file__).absolute())
                try:
                    _, before_ids, target_ids, _ = maintenance_changes(tool, reviewed[0], target, reviewed[5], True)
                except tool.MaintenanceError as error:
                    raise release.ReleaseError(str(error)) from None
                with candidate(target, reviewed[4]) as worktree:
                    with release.lock(release.RUNTIME / "state/guard.lock"):
                        release.preflight(worktree, target, reviewed[6])
                release.command("nft", "-c", "-f", "-", data=release.fence_rules(reviewed[6]))
            print(f"Pending migrations ({len(target_ids) - len(before_ids)}): {', '.join(target_ids[len(before_ids):])}")
            print(f"PROD2 {target} passed maintenance preflight. Interactive rehearsal and approval are required.")
            return 0
        return maintenance_rehearse(target, deploy=True, **stock_options)
    return prepare_ordinary(check_only, current, target, **stock_options)


def prepare_ordinary(check_only, initial_current, initial_target, *, expected_ci=None):
    with release.lock(DEPLOY_LOCK):
        current = check_checkout()
        bundle, manifest = active_release()
        release.require(manifest["sha"] == current,
                        "Git HEAD differs from the active release. Reconcile the managed rollback before deploying.")
        target = fetch_tip()
        release.require((current, target) == (initial_current, initial_target), "Release changed during classification")
        if current == target and not check_only:
            print(f"PROD2 is already up to date at {current}.", flush=True)
            return 0
        paths = changed_paths(current, target)
        approval = read_approval()
        environment = source_env()
        baseline = release.topology()
        verify_health(current, baseline, approval[2])
        rollback = rollback_status(manifest)
    ci = verify_ci(target)
    release.require(expected_ci is None or ci == expected_ci, "Canonical CI run/attempt differs from the reviewed request")
    with candidate(target, environment) as worktree:
        release.require(engine("preflight", worktree, target) == 0, "Release engine preflight failed")

    subject = release.git("show", "-s", "--format=%s", target).strip()
    print(f"Current SHA: {current}\nTarget SHA:  {target}\nCommit: {ascii(subject)}\nUpdate type: ordinary release")
    print(f"Changed files ({len(paths)}):")
    for status, name in paths:
        print(f"  {status} {ascii(name)}")
    print(f"GitHub CI: success (run {ci[0]}, attempt {ci[1]}; Build and test, Playwright smoke, Docker image)\n"
          f"Preflight: passed\nPinned Nginx image: {approval[2]}\n"
          f"Active release bundle: {bundle}\nBackup and rollback: {rollback}\n"
          "The engine verifies a fresh SQLite backup and rollback bundle before cutover.",
          flush=True)
    if check_only:
        print("Check complete. Approval and running release were left in place.")
        return 0
    if not confirm(target):
        print("Deployment declined.")
        return 0

    with release.lock(DEPLOY_LOCK) as held:
        release.require(check_checkout() == current and active_release() == (bundle, manifest),
                        "Production release changed after review")
        release.require(read_approval() == approval and source_env() == environment,
                        "Approval settings or production environment changed after review")
        verify_health(current, baseline, approval[2])
        release.verify_tooling(target)
        release.require(verify_ci(target) == ci, "CI run or attempt changed after review")
        release.require(fetch_tip() == target, "Remote PROD2 tip changed after review")
        # Fetch is a Git write; check local state again before committing the approval.
        release.require(check_checkout() == current, "Production checkout changed after review")
        control_write_intent(held, target)
        approve(approval, target)

    status = engine("deploy", target, approval[2])
    if status:
        print(f"Managed deployment failed (engine exit {status}). See engine stage and recovery output above.",
              file=sys.stderr, flush=True)
    with release.lock(DEPLOY_LOCK):
        if status:
            try:
                verify_health(current, baseline, approval[2])
                print(f"Production healthy on prior release {current}.", flush=True)
            except (release.ReleaseError, OSError, ValueError, KeyError, AttributeError, TypeError,
                    subprocess.TimeoutExpired) as error:
                detail = str(error) if isinstance(error, release.ReleaseError) else type(error).__name__
                print(f"Prior production health could not be confirmed: {detail}", file=sys.stderr)
            return 1
        print("Verifying deployed production release.", flush=True)
        try:
            verify_health(target, baseline, approval[2])
        except release.ReleaseError as error:
            raise release.ReleaseError(f"Post-deployment verification failed: {error}") from None
    print(f"Deployed PROD2 {target}. Git, manifest, Docker, HTTPS, Guard and topology verified.", flush=True)
    return 0


def maintenance_state(target, live=False, reviewed_baseline=None):
    release.no_active_maintenance()
    current = check_checkout()
    release.require(current != target and fetch_tip() == target, "Expected the exact incoming PROD2 tip")
    bundle, manifest = active_release()
    release.require(manifest["sha"] == current, "Git HEAD differs from the active release")
    approval = read_approval()
    environment = protected_file(release.ROOT / "deploy/.env")
    reviewed_baselines = (reviewed_baseline,) if isinstance(reviewed_baseline, str) else reviewed_baseline or ()
    if current in reviewed_baselines:
        review = protected_file(MAINTENANCE_TOOLING_REVIEW)
    elif live:
        review = protected_file(MAINTENANCE_TOOLING_REVIEW) if os.path.lexists(MAINTENANCE_TOOLING_REVIEW) else b""
    else:
        review = protected_file(MAINTENANCE_REVIEW)
    baseline = release.topology()
    verify_health(current, baseline, approval[2])
    containers = tuple(release.container(name)["Id"] for name in ("gf3-app", "nginx"))
    compose_manifest = protected_file(bundle / "compose.json")
    return (current, bundle, manifest, approval, environment, review, baseline, containers,
            compose_manifest, verify_ci(target))


def review_digest(review):
    return hashlib.sha256(repr(review).encode()).hexdigest()


def maintenance_changes(tool, current, target, review, live):
    bootstrap = tool.bootstrap_paths(release.git, current, target, review) if live else set()
    ordinary = (lambda path: path in bootstrap or not critical_path(path, build_inputs=True)) if live else None
    paths, before_ids, target_ids = tool.classify(release.git, current, target, ordinary)
    columns = (tool.migration_plan(release.git, current, target, target_ids[len(before_ids):])
               if live else tool.review_plan(review, current, target))
    return paths, before_ids, target_ids, columns


def maintenance_rehearse(target, deploy=False, *, expected_ci=None):
    release.require(sys.stdin.isatty() and release.SHA.fullmatch(target),
                    "Maintenance rehearsal requires an interactive terminal and the full target SHA")
    def state():
        return maintenance_state(target, live=deploy, reviewed_baseline=reviewed_baselines)

    with release.lock(DEPLOY_LOCK):
        tool = release.maintenance_tool(target, Path(__file__).absolute())
        reviewed_baselines = (tool.RELEASE_BASELINE, tool.NOTEPAD_RELEASE_BASELINE,
                              tool.WORKFLOW_RELEASE_BASELINE, tool.ACTIVITY_BASELINE, tool.HERO_BASELINE)
        # Keep the older, single-migration b392 -> e50 route unchanged.
        if target != tool.WORKFLOW_RELEASE_BASELINE:
            reviewed_baselines += (tool.WORKFLOW_DIRECT_BASELINE,)
        reviewed = state()
        release.require(expected_ci is None or reviewed[-1] == expected_ci,
                        "Canonical CI run/attempt differs from the reviewed maintenance request")
        current, _, _, _, environment, review, baseline, *_ = reviewed
        reviewed_transition = current in reviewed_baselines
        try:
            paths, before_ids, target_ids, columns = maintenance_changes(
                tool, current, target, review, deploy or reviewed_transition)
        except tool.MaintenanceError as error:
            raise release.ReleaseError(str(error)) from None
        with candidate(target, environment) as source:
            with release.lock(release.RUNTIME / "state/guard.lock"):
                release.preflight(source, target, baseline)

    print(f"Database maintenance: {current} -> {target}. Pending migrations: {len(target_ids) - len(before_ids)}")
    for path in paths:
        print(f"  {ascii(path)}")
    print(f"CI run {reviewed[-1][0]} attempt {reviewed[-1][1]}. The candidate runs against a private database copy.",
          flush=True)
    if not deploy:
        if input("Build and rehearse this release? [y/N] ").strip().lower() not in ("y", "yes"):
            return 0
        release.require(input("Enter the full target SHA: ").strip() == target,
                        "Maintenance SHA confirmation did not match")
    with release.lock(DEPLOY_LOCK):
        release.require(state() == reviewed, "Maintenance review changed after confirmation")
        release.maintenance_tool(target, Path(__file__).absolute())
    bundle = Path(tempfile.mkdtemp(prefix=f"maintenance-{target[:12]}-", dir=release.STATE))
    audit = {"operation": "rehearse", "before": current, "target": target, "ci": reviewed[-1], "stage": "build"}
    report = bundle / "rehearsal.json"

    def stage(name):
        audit["stage"] = name
        release.store(report, audit)

    stage("build")
    try:
        # The build worktree never receives the production environment file.
        source = bundle / "source"
        release.git("worktree", "add", "--detach", str(source), target)
        try:
            release.verified_checkout(source, target)
            audit["image"] = tool.image_id(release.command, source, bundle, target)
        finally:
            release.git("worktree", "remove", "--force", str(source))
        stage("snapshot")
        with tempfile.TemporaryDirectory(prefix="rehearsal-", dir=bundle) as directory:
            rehearsal = Path(directory)
            snapshot = rehearsal / "SQLite.db"
            with release.lock(DEPLOY_LOCK):
                release.require(state() == reviewed, "Maintenance review changed during build")
                release.maintenance_tool(target, Path(__file__).absolute())
                source_database = release.maintenance_database(baseline[2])
                tool.snapshot(source_database, snapshot, before_ids)
                tool.copy_media_snapshot(snapshot, source_database.parent / tool.MEDIA_DIRECTORY,
                                         rehearsal / tool.MEDIA_DIRECTORY, full=False)
            stage("isolated-startup")
            tool.rehearse(release.command, release.docker_json, audit["image"], bundle,
                          snapshot, before_ids, target_ids, columns, verify_modes=deploy or reviewed_transition)
        with release.lock(DEPLOY_LOCK):
            release.require(state() == reviewed, "Maintenance review changed during rehearsal")
            release.maintenance_tool(target, Path(__file__).absolute())
    except (Exception, KeyboardInterrupt) as error:
        audit["failure"] = type(error).__name__
        release.store(report, audit)
        print(f"Maintenance rehearsal audit: {report}", file=sys.stderr)
        if isinstance(error, tool.MaintenanceError):
            raise release.ReleaseError(str(error)) from None
        raise
    stage("passed")
    print(f"Maintenance clone rehearsal passed. Audit: {report}", flush=True)
    if deploy:
        print("Deployment will interrupt HTTP requests and SignalR sessions. "
              "Traffic stays closed through backup, migration and verification.")
        if input("Begin database maintenance deployment? [y/N] ").strip().lower() not in ("y", "yes"):
            return 0
        release.require(input("Enter the full target SHA to authorize live migration: ").strip() == target,
                        "Maintenance deployment SHA confirmation did not match")
        nonce = secrets.token_hex(32)
        with release.lock(DEPLOY_LOCK) as held:
            release.require(state() == reviewed, "Maintenance review changed before deployment")
            control_write_intent(held, target)
            release.store(bundle / "capability.json", {"nonce": nonce, "target": target, "before": current,
                          "review": review_digest(reviewed), "image": audit["image"],
                          "migrations": release.migration_fingerprint(release.ROOT, target),
                          "expires": int(release.time.time()) + 180})
            sync_directory(bundle)
            sync_directory(release.STATE)
        return engine("maintenance-deploy", bundle, target, nonce)
    return 0


def control_write_intent(held, target):
    if _CONTROL_SESSION is not None:
        control, _, request, prepare_fd = _CONTROL_SESSION
        control.effect(request, held.fileno(), target, prepare_fd=prepare_fd)


def run_preparer(options, *, expected_ci=None):
    if options.maintenance_rehearse is not None:
        release.safe_path(release.RUNTIME / "state/guard.lock", private=True)
        return maintenance_rehearse(options.maintenance_rehearse)
    if expected_ci is not None:
        return prepare(options.check_only, options.same_host_deploy, expected_ci)
    return prepare(options.check_only, options.same_host_deploy)


def controlled_preparer(options, module, lock_handle):
    global _CONTROL_SESSION
    control = module.Control()
    managed = options.same_host_deploy is not None
    expected_ci = None
    with release.lock(DEPLOY_LOCK) as held:
        if managed:
            # This admits only an exact request reviewed separately from the native stock TTY prompt.
            release.require(sys.stdin.isatty(), "Same-host deployment requires the native interactive confirmation")
            created, receipt = control.apply("deploy", options.request, options.issued, options.confirm,
                                            target=options.same_host_deploy, prepare_fd=lock_handle.fileno(),
                                            deploy_fd=held.fileno())
            if not created:
                print(json.dumps({"request": options.request, "receipt": receipt, "replayed_readback": True}))
                return 0 if receipt["status"] in {"release-completed", "no-live-intent"} else 3
            request = options.request
            expected_ci = tuple(receipt["approved_ci"])
        else:
            request = control.legacy("legacy-prepare", held.fileno(), lock_handle.fileno())
    _CONTROL_SESSION = (control, module, request, lock_handle.fileno())
    result = 1
    try:
        result = run_preparer(options, expected_ci=expected_ci)
    finally:
        _CONTROL_SESSION = None
        with release.lock(DEPLOY_LOCK) as held:
            receipt = control.finish(request, held.fileno(), success=result == 0)
        if managed:
            print(json.dumps({"request": request, "receipt": receipt, "replayed_readback": False}), flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check-only", action="store_true", help="Verify CI and preflight without approving or deploying")
    mode.add_argument("--maintenance-rehearse", metavar="SHA", help="Rehearse an explicitly reviewed migration on a copy")
    mode.add_argument("--same-host-deploy", metavar="SHA", help="Run the reviewed same-host deploy request")
    parser.add_argument("--request")
    parser.add_argument("--issued", type=int)
    parser.add_argument("--confirm")
    options = parser.parse_args()
    control = None
    review_args = (options.request, options.issued, options.confirm)
    if ((options.same_host_deploy is None and any(x is not None for x in review_args))
            or (options.same_host_deploy is not None and
                (release.SHA.fullmatch(options.same_host_deploy) is None or any(x is None for x in review_args)))):
        parser.error("--same-host-deploy requires an exact SHA and all of --request, --issued and --confirm")
    os.umask(0o077)
    signal.signal(signal.SIGTERM, lambda *_: signal.raise_signal(signal.SIGINT))
    release.ENV.update(PATH=SYSTEM_PATH, HOME="/root")
    try:
        release.require(os.geteuid() == 0, "Run with the approved root deployment account")
        release.safe_path(Path(__file__).absolute())
        release.safe_path(ENGINE)
        release.safe_path(release.ROOT)
        release.safe_path(release.STATE, private=True)
        # Intake precedes any blocking stock lock: an old waiter cannot become a new generation.
        control = release.same_host_module()
        if control is None:
            release.require(options.same_host_deploy is None, "No reviewed same-host control is installed")
            with release.lock(release.STATE / "gfctl-prepare.lock"):
                return run_preparer(options)
        if options.same_host_deploy is not None:
            # This route has an exact boot/generation/expiry/ledger approval. Never issue a v1 ticket.
            with release.lock(release.STATE / "gfctl-prepare.lock") as held:
                return controlled_preparer(options, control, held)
        owner = control.Control()
        with owner.legacy_session(os.environ, terminal=all(os.isatty(fd) for fd in (0,1,2))):
            with release.lock(release.STATE / "gfctl-prepare.lock") as held:
                return controlled_preparer(options, control, held)
    except (release.ReleaseError, OSError, ValueError, KeyError, AttributeError, TypeError,
            subprocess.TimeoutExpired, sqlite3.Error, EOFError, KeyboardInterrupt) as error:
        known = isinstance(error, release.ReleaseError) or (control is not None and isinstance(error, control.Refused))
        detail = str(error) if known else f"{type(error).__name__}; inspect local release state"
        print(f"GF3 deployment preparation: {detail}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
