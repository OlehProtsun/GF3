"""Qualify an immutable TOOL CI artifact against GitHub and exact pinned source."""
import argparse
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from publisher import read
from build_tool_release import checkout
from live_wire import HEX40, HEX64, doc, match, need, sha
from tool_ci import classify
from tool_release import MAX_ARCHIVE, unpack_release

OWNER = "OlehProtsun"
REPO = OWNER + "/GF3"
REPO_ID = 1086715477
BRANCH = "gfctl-tool/release"
WORKFLOW = ".github/workflows/gfctl-tool.yml"
PUBLISHER_WORKFLOW = ".github/workflows/gfctl-tool-publisher.yml"
API = "https://api.github.com/repos/" + REPO


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


OPEN = build_opener(NoRedirect()).open


def api(path, *, endpoint=API):
    req = Request(endpoint + path, headers={"Authorization": "Bearer " + os.environ["GH_TOKEN"],
                  "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
    return OPEN(req, timeout=30)


def get(path, *, endpoint=API):
    with api(path, endpoint=endpoint) as response:
        raw = response.read((2 << 20) + 1)
    need(len(raw) <= 2 << 20, "tool-github-response-too-large")
    return json.loads(raw)


def natural(value, maximum=2**53):
    need(type(value) is int and 0 < value < maximum, "invalid-tool-run-identity")
    return value


def event():
    envelope = json.loads(read(Path(os.environ["GITHUB_EVENT_PATH"]), 2 << 20))
    need(os.environ["GITHUB_EVENT_NAME"] == "workflow_run" and os.environ["GITHUB_REPOSITORY"] == REPO,
         "unexpected-tool-publisher-context")
    run = envelope["workflow_run"]
    rid, attempt = natural(run["id"]), natural(run["run_attempt"], 1_000_000)
    head = run["head_sha"]
    need(match(HEX40, head), "invalid-tool-source-sha")
    return rid, attempt, head


def inspect(rid, attempt, head):
    expected = {"id": rid, "run_attempt": attempt, "head_sha": head, "head_branch": BRANCH,
                "event": "push", "status": "completed", "conclusion": "success"}
    paths = {WORKFLOW, f"{WORKFLOW}@{BRANCH}", f"{WORKFLOW}@refs/heads/{BRANCH}"}
    parent = "/actions/runs/" + str(rid)
    for endpoint in (parent, f"{parent}/attempts/{attempt}"):
        row = get(endpoint)
        need(all(row.get(k) == v for k, v in expected.items()) and row.get("path") in paths and
             all(row[k]["full_name"] == REPO and row[k]["id"] == REPO_ID
                 for k in ("head_repository", "repository")),
             "tool-ci-is-not-the-latest-successful-canonical-push-attempt")
        # GitHub attributes both the original push and this rerun to the owner.
        # An owner rerun cannot authorize someone else's push, or vice versa.
        owner = row["repository"]["owner"]
        owner_id = natural(owner["id"])
        need(owner["login"] == OWNER and
             all(row[role]["login"] == OWNER and row[role]["id"] == owner_id
                 for role in ("actor", "triggering_actor")),
             "tool-release-push-and-attempt-require-repository-owner")
    branch = get("/branches/gfctl-tool%2Frelease")
    protection = branch.get("protection", {})
    checks = protection.get("required_status_checks", {})
    need(branch["name"] == BRANCH and branch["protected"] is True and protection.get("enabled") is True
         and branch["commit"]["sha"] == head and checks.get("enforcement_level") == "everyone"
         and any(item["context"] == "tool-checks" and item["app_id"] == 15368 for item in checks.get("checks", [])),
         "tool-release-branch-is-not-current-protected-head")
    workflow = get("/actions/workflows/gfctl-tool.yml")
    wid = natural(workflow["id"])
    need(row["workflow_id"] == wid and workflow["path"] == WORKFLOW and workflow["state"] == "active",
         "unexpected-tool-ci-workflow")
    canonical = get(f"/actions/workflows/{wid}/runs?branch=gfctl-tool%2Frelease&event=push&head_sha={head}&per_page=2")
    need(canonical["total_count"] == 1 and [run["id"] for run in canonical["workflow_runs"]] == [rid],
         "ambiguous-tool-ci-run")
    jobs = get(f"{parent}/attempts/{attempt}/jobs?per_page=100")
    need(jobs["total_count"] == 1 and len(jobs["jobs"]) == 1, "unexpected-tool-ci-jobs")
    job, = jobs["jobs"]
    required = {"Classify exact Git range", "Check TOOL", "Build unsigned TOOL package",
                "Smoke-test exact TOOL package", "Record exact TOOL release build", "Seal exact TOOL CI artifact"}
    passed = {step["name"] for step in job["steps"] if step["conclusion"] == "success"}
    need(job["name"] == "tool-checks" and job["conclusion"] == "success" and required <= passed
         and job["head_sha"] == head and job["run_id"] == rid and job["labels"] == ["ubuntu-24.04"],
         "required-tool-ci-checks-did-not-pass")
    version = f"2.{natural(row['run_number'], 999_999) + 1}.{attempt}"
    return "2.1.3" if head == os.environ.get("GFCTL_TOOL_FIRST_SHA") else version


def artifact(rid, attempt, head):
    response = get(f"/actions/runs/{rid}/artifacts?name=gfctl-tool-{rid}-{attempt}&per_page=10")
    need(response["total_count"] == 1 and len(response["artifacts"]) == 1,
         "missing-unique-tool-run-artifact")
    listed, = response["artifacts"]
    aid = natural(listed["id"])
    row = get(f"/actions/artifacts/{aid}")
    workflow = row["workflow_run"]
    digest = row["digest"].removeprefix("sha256:")
    size = natural(row["size_in_bytes"], MAX_ARCHIVE + (1 << 20))
    need(row["id"] == aid and row["name"] == f"gfctl-tool-{rid}-{attempt}" and row["expired"] is False and
         row["digest"] == "sha256:" + digest and match(HEX64, digest) and
         workflow["id"] == rid and workflow["head_sha"] == head and workflow["head_branch"] == BRANCH and
         workflow["repository_id"] == workflow["head_repository_id"] == REPO_ID,
         "tool-artifact-provenance-differs")
    return aid, size, digest


def download(aid, size, digest):
    try:
        with api(f"/actions/artifacts/{aid}/zip") as response:
            raw = response.read(size + 1)
    except HTTPError as error:
        if error.code != 302:
            raise
        # The API redirects to a short lifetime signed URL. Send no GitHub token.
        target = urlsplit(error.headers["Location"])
        need(target.scheme == "https" and target.hostname and not target.username and not target.password,
             "invalid-tool-artifact-download")
        with OPEN(target.geturl(), timeout=60) as response:
            raw = response.read(size + 1)
    need(len(raw) == size and sha(raw) == digest, "tool-artifact-digest-differs")
    with ZipFile(io.BytesIO(raw)) as archive:
        members = {member.filename: member for member in archive.infolist()}
        need(set(members) == {"gfctl-tool.zip", "receipt.json"} and len(archive.infolist()) == 2 and
             members["gfctl-tool.zip"].file_size <= MAX_ARCHIVE and members["receipt.json"].file_size <= 2048,
             "unexpected-tool-run-artifact-members")
        return archive.read("gfctl-tool.zip"), doc(archive.read("receipt.json"))


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], timeout=30,
                                   env={**os.environ, "GIT_NO_REPLACE_OBJECTS": "1",
                                        "GIT_NO_LAZY_FETCH": "1"}).strip().decode("ascii")


def validate_inventory(payload, checkout_root, wheels, head, version, base, reviewed_base):
    need(git(checkout_root, "rev-parse", "HEAD") == head, "foreign-tool-source-checkout")
    need(match(HEX40, reviewed_base) and match(HEX40, base), "invalid-tool-reviewed-base")
    for start in (base, reviewed_base):
        scope = classify(checkout_root, start, head)
        areas = set(scope["areas"])
        need(not scope["app_ci_required"] and areas <= {"ui", "core"} and areas,
             "tool-auto-release-requires-only-compatible-tool-paths")
    manifest, values = unpack_release(payload)
    need(manifest["source"] == head and manifest["version"] == version and
         manifest["compatibility"] == {"platform": "linux", "launcher": 1, "api": 1, "config": 1} and
         manifest["build"] == {"repository": REPO, "publisher": "gfctl-tool-publisher",
                               "workflow": "gfctl-tool.yml", "event": "push", "checks": ["tool"]},
         "tool-release-metadata-differs-from-qualification")
    need(values == checkout(checkout_root, wheels), "tool-release-inventory-differs-from-source")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="action", required=True)
    check = sub.add_parser("check")
    check.add_argument("--source", required=True, type=Path)
    check.add_argument("--wheelhouse", required=True, type=Path)
    check.add_argument("--trust", required=True, type=Path)
    check.add_argument("--reviewed-base", required=True)
    check.add_argument("--output", required=True, type=Path)
    take = sub.add_parser("take")
    take.add_argument("--artifact", required=True, type=int)
    take.add_argument("--expected-sha256", required=True)
    take.add_argument("--output", required=True, type=Path)
    sub.add_parser("current")
    args = parser.parse_args()
    rid, attempt, head = event()
    version = inspect(rid, attempt, head)
    if args.action == "current":
        return
    aid, size, digest = artifact(rid, attempt, head)
    payload, receipt = download(aid, size, digest)
    checksum = sha(payload)
    base = receipt.get("base")
    need(match(HEX40, base) and receipt == {"base": base, "source": head, "run_id": rid,
                                          "attempt": attempt, "sha256": checksum},
         "tool-build-receipt-differs-from-workflow")
    if args.action == "check":
        workflow_sha = os.environ["GITHUB_WORKFLOW_SHA"]
        need(match(HEX40, workflow_sha), "missing-running-tool-publisher-identity")
        running = get(f"/contents/{PUBLISHER_WORKFLOW}?ref={workflow_sha}")
        need(running["type"] == "file" and running["path"] == PUBLISHER_WORKFLOW and
             running["sha"] == git(args.trust, "rev-parse", f"HEAD:{PUBLISHER_WORKFLOW}"),
             "tool-publisher-workflow-not-reviewed")
        need(git(args.source, "rev-parse", f"HEAD:{WORKFLOW}") ==
             git(args.trust, "rev-parse", f"HEAD:{WORKFLOW}"),
             "tool-source-ci-workflow-not-reviewed")
        need((args.source / "tools/gfctl/requirements-tui.lock").read_bytes() ==
             (args.trust / "tools/gfctl/requirements-tui.lock").read_bytes(), "tool-wheel-lock-not-reviewed")
        validate_inventory(payload, args.source, args.wheelhouse, head, version, base, args.reviewed_base)
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="ascii") as output:
            output.write(f"artifact={aid}\nsha256={checksum}\ntrust_sha={git(args.trust, 'rev-parse', 'HEAD')}\n")
    else:
        need(aid == args.artifact and checksum == args.expected_sha256, "qualified-tool-artifact-changed")
    with args.output.open("xb") as target:
        target.write(payload)


if __name__ == "__main__":
    main()
