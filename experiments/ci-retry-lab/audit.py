"""Read-only, non-release laboratory audit of one explicitly interrupted aggregator.

The three native release gates and every heavy producer must have passed in
attempt one. We never accept a result from another run or a failed producer.
"""
import concurrent.futures
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "FrontEnd/scripts/ci-browser"), str(ROOT / "scripts/agent")]
import shards
import release_proof

REPO = "OlehProtsun/GF3"
REPO_ID = 1086715477
BASE = "codex/gf3-ci-retry-lab-base"
HEAD = "codex/gf3-ci-matrix-lab-case"
AUDIT = "Audit unchanged full-matrix evidence (non-release)"
INCIDENT = "Controlled post-verification interruption (lab only)"
PLAN = "Browser frontend build and inventory"
GATES = ("Build and test", "Playwright smoke", "Docker image")
SHARDS = {f"{p}-{n}" for p, count in shards.SHARDS.items() for n in range(1, count + 1)}
ASSETS = {
    PLAN: ("browser-plan-1", "browser-frontend-1"),
    "Backend tests": ("gf3-proof-backend-1",),
    "Frontend lint and unit tests": ("gf3-proof-frontend-1",),
    "Host Guard tests": (),
    "Browser API publish": ("browser-api-1",),
    "Critical browser smoke": ("browser-smoke-1",),
    "Synthetic release fixtures": ("gf3-reviewed-prod2-baseline-1",),
    "Playwright smoke": ("browser-html-1",),
    "Build and test": (),
    "Docker image": (),
    **{f"Browser regression ({shard})": (f"browser-report-1-{shard}",) for shard in SHARDS},
}

def need(ok, reason):
    if not ok:
        raise ValueError(reason)

def index(rows, key):
    rows = list(rows)
    out = {r[key]: r for r in rows}
    need(len(out) == len(rows), f"Duplicate {key}")
    return out

class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        dest = urllib.parse.urlsplit(newurl)
        need(dest.scheme == "https" and dest.hostname is not None and
             any(dest.hostname.endswith(s) for s in (".github.com", ".githubusercontent.com", ".blob.core.windows.net", ".blob.storage.azure.net")),
             "Unrecognized archive redirect")
        target = super().redirect_request(req, fp, code, msg, headers, newurl)
        if target is not None and target.host != req.host:
            target.remove_header("Authorization")
        return target

def stream(path):
    need(path.startswith(("/actions/", "/git/commits/")) and "://" not in path, "Invalid API path")
    url = f"https://api.github.com/repos/{REPO}{path}"
    request = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
        "Authorization": "Bearer " + os.environ["GH_TOKEN"], "User-Agent": "GF3-CI-lab-readonly", "X-GitHub-Api-Version": "2022-11-28"})
    return urllib.request.build_opener(SafeRedirect()).open(request, timeout=55)

def meta(path):
    with stream(path) as src:
        body = src.read(5_000_001)
    need(len(body) <= 5_000_000, "Oversize metadata")
    return json.loads(body)

def limited_list(path, key):
    obj = meta(path + "?per_page=100")
    need(obj["total_count"] == len(obj[key]) <= 100, f"Incomplete {key}")
    return obj[key]

def runmeta(row, run, sha, number):
    need(row["id"] == run and row["event"] == "pull_request" and row["repository"]["full_name"] == REPO
         and row["head_repository"]["full_name"] == REPO and row["path"] == ".github/workflows/gf3-ci-matrix-lab.yml"
         and row["head_branch"] == HEAD and row["head_sha"] == sha, "Wrong run, repository, workflow or head")
    prs = row["pull_requests"]
    need(len(prs) == 1 and prs[0]["number"] == number, "Wrong PR")
    p = prs[0]
    need(p["head"]["repo"]["id"] == p["base"]["repo"]["id"] == REPO_ID
         and p["base"]["ref"] == BASE and p["head"]["ref"] == HEAD and p["head"]["sha"] == sha, "Wrong trust or ref")
    return p["base"]["sha"]

def checkjobs(first, current, expected=ASSETS):
    names = set(expected) | {AUDIT}
    need(set(first) == set(current) == names, "Missing, duplicate or unreviewed job")
    for name in expected:
        a, b = first[name], current[name]
        need(a["conclusion"] == b["conclusion"] == "success" and a["started_at"] and a["completed_at"]
             and (a["started_at"], a["completed_at"]) == (b["started_at"], b["completed_at"]),
             f"Failed, incomplete or re-executed producer: {name}")
    a = first[AUDIT]
    need(a["conclusion"] == "failure" and [s["name"] for s in a["steps"] if s["conclusion"] == "failure"] == [INCIDENT]
         and any(s["name"] == "Require all three real upstream gates" and s["conclusion"] == "success" for s in a["steps"]),
         "The original failure is not the isolated aggregator interruption")

def job_uploads(job_id):
    # Keep only official upload-action finalization tuples, not logs or environment.
    hashes = {}
    pending = None
    with stream(f"/actions/jobs/{job_id}/logs") as src:
        for i, raw in enumerate(src):
            need(i < 750000 and len(raw) < 4000000, "Oversize job log")
            line = raw.decode("utf-8-sig", "replace")
            match = re.search(r"Z SHA256 digest of uploaded artifact zip is ([0-9a-f]{64})\s*$", line)
            if match:
                pending = "sha256:" + match[1]
            match = re.search(r"Z Artifact ([a-z0-9-]+)\.zip successfully finalized\. Artifact ID ([0-9]+)\s*$", line)
            if match:
                need(pending and match[1] not in hashes, "Missing or duplicate upload log receipt")
                hashes[match[1]] = (int(match[2]), pending)
                pending = None
    return hashes

def artifact(row, receipt, run, head):
    w = row["workflow_run"]
    need((row["id"], row["digest"]) == receipt and re.fullmatch(r"sha256:[0-9a-f]{64}", row["digest"])
         and row["expired"] is False and 0 < row["size_in_bytes"] <= 450_000_000,
         f"Wrong, unavailable or oversized artifact: {row['name']}")
    need(w["id"] == run and w["repository_id"] == w["head_repository_id"] == REPO_ID
         and w["head_sha"] == head and w["head_branch"] == HEAD, "Foreign artifact origin")

def archive(row, directory):
    p = directory / (str(row["id"]) + ".zip")
    h = hashlib.sha256()
    size = 0
    with stream(f"/actions/artifacts/{row['id']}/zip") as src, p.open("xb") as out:
        while chunk := src.read(1024 * 1024):
            size += len(chunk)
            need(size <= row["size_in_bytes"], "Downloaded artifact too large")
            out.write(chunk)
            h.update(chunk)
    need(size == row["size_in_bytes"] and "sha256:" + h.hexdigest() == row["digest"], "Archive bytes do not match API/upload digest")
    return p

def member(z, name, cap=32_000_000):
    entries = [f for f in z.infolist() if f.filename == name]
    need(len(entries) == 1 and entries[0].file_size <= cap, f"Missing, duplicate or oversized member: {name}")
    return z.read(entries[0])

def main(out):
    env = os.environ
    ev = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text())
    run, attempt = int(env["GITHUB_RUN_ID"]), int(env["GITHUB_RUN_ATTEMPT"])
    head, sha, number = ev["pull_request"]["head"]["sha"], env["GITHUB_SHA"], ev["number"]
    need(attempt == 2 and env["GITHUB_REPOSITORY"] == REPO and env["GITHUB_EVENT_NAME"] == "pull_request"
         and env["GITHUB_REF"] == f"refs/pull/{number}/merge", "Only the isolated native second attempt is eligible")
    api = f"/actions/runs/{run}"
    base = runmeta(meta(api), run, head, number)
    need(base == ev["pull_request"]["base"]["sha"], "Base moved")
    merge = meta("/git/commits/" + sha)
    git = lambda *args: subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()
    need([p["sha"] for p in merge["parents"]] == [base, head] and git("rev-parse","HEAD") == sha
         and git("rev-parse","HEAD^{tree}") == merge["tree"]["sha"], "Incorrect tested merge tree")
    first = index(limited_list(api+"/attempts/1/jobs", "jobs"), "name")
    current = index(limited_list(api+"/attempts/2/jobs", "jobs"), "name")
    checkjobs(first, current)
    rows = index(limited_list(api+"/artifacts", "artifacts"), "name")
    expected = {name for assets in ASSETS.values() for name in assets}
    need(all(name in expected or name.endswith(".dockerbuild") for name in rows) and expected <= set(rows), "Unexpected or absent native artifact")
    need(len({r["id"] for r in rows.values()}) == len(rows), "Duplicate artifact ID")
    # Use original job IDs: GitHub can assign mirror job IDs to unchanged rows on a selected rerun.
    def bind(pair):
        name, names = pair
        if not names:
            return []
        logs = job_uploads(first[name]["id"])
        need(set(logs) == set(names), "Artifact names not explicitly owned by producer: " + name)
        for key in names:
            artifact(rows[key], logs[key], run, head)
        return [{"name": key, "producer_job": first[name]["id"], **{k: rows[key][k] for k in ("id","digest","expires_at","size_in_bytes")}} for key in names]
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        bindings = [e for batch in pool.map(bind, ASSETS.items()) for e in batch]
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            list(pool.map(lambda name: archive(rows[name], tmp), expected))
        asset = lambda name: zipfile.ZipFile(tmp / (str(rows[name]["id"]) + ".zip"))
        plan, reports = tmp / "plan", tmp / "reports"
        plan.mkdir(); reports.mkdir()
        with asset("browser-plan-1") as z:
            for k in ("plan.json","discovery.json","diagnostics.json"):
                (plan/k).write_bytes(member(z,k))
        for sh in SHARDS:
            key = "browser-report-1-" + sh
            d = reports/key
            (d/"blob").mkdir(parents=True)
            with asset(key) as z:
                for k in ("identity.json","results.json"):
                    (d/k).write_bytes(member(z,k))
                blobs = [n for n in z.namelist() if re.fullmatch(r"blob/[^/]+\.zip", n)]
                need(len(blobs) == 1, "Missing/duplicate browser blob")
                (d/"blob"/"report.zip").write_bytes(member(z,blobs[0],110_000_000))
        shards.verify_expected(plan, reports, [sha, str(run), "1"])
        with asset("browser-smoke-1") as z:
            smoke = {}
            for k in ("results.json","discovery.json","identity.json"):
                found = [n for n in z.namelist() if n == k or n == "browser-smoke/"+k]
                need(len(found) == 1, "Critical smoke input missing")
                smoke[k] = json.loads(member(z, found[0]))
            need(smoke["identity.json"] == {"identity":[sha,str(run),"1"], "shard":"smoke"}, "Wrong smoke producer")
            a, b = (shards.inventory(smoke[k]) for k in ("discovery.json","results.json"))
            need(a.keys() == b.keys() and all(shards.passed(x) for x in b.values()), "Critical smoke incomplete")
            smoke_count = len(b)
        proof_counts = {}
        for layer in ("backend","frontend"):
            with asset("gf3-proof-"+layer+"-1") as z:
                proof = json.loads(member(z,"proof.json",8192))
            need(not release_proof.receipt_gaps(proof,layer,sha,run,1), "Incomplete "+layer+" native receipt")
            proof_counts[layer] = proof["counts"]
        with asset("browser-api-1") as z:
            need(member(z, "ci-build-id",180).decode().strip() == f"{sha}-{run}-1", "Wrong API build")
        plan_data = json.loads((plan/"plan.json").read_bytes())
        case_count = sum(map(len,plan_data["shards"].values()))
    # Late read: an overtaking attempt or upstream change invalidates this decision.
    now = meta(api)
    need(now["run_attempt"] == attempt and runmeta(now,run,head,number) == base, "Run advanced while auditing")
    summary = {"non_release":True, "repo":REPO, "run":run, "consumer_attempt":attempt, "origin_attempt":1,
        "pr":number, "head":head, "base":base, "tested_merge":sha, "tree":merge["tree"]["sha"],
        "workflow_blob":git("rev-parse","HEAD:.github/workflows/gf3-ci-matrix-lab.yml"), "package_lock_blob":git("rev-parse","HEAD:FrontEnd/package-lock.json"),
        "plan_artifact":rows["browser-plan-1"]["id"], "proof":proof_counts, "critical_smoke":smoke_count,
        "browser_cases":case_count,"allowlisted_skips":len(shards.read(shards.DATA/"intentional-skips.json")),
        "artifacts":sorted(bindings,key=lambda r:r["name"]), "jobs":[{"name":n,"source_id":first[n]["id"],
            "visible_id":current[n]["id"],"started":first[n]["started_at"],"completed":first[n]["completed_at"]} for n in sorted(ASSETS)]}
    out.write_text(json.dumps(summary,indent=2)+"\n")
    print(f"Verified {case_count} browser identities, {smoke_count} native smoke cases, {len(bindings)} ZIP digests, {len(ASSETS)} unchanged jobs. NOT A RELEASE APPROVAL.")

if __name__ == "__main__":
    try:
        main(Path(sys.argv[1]))
    except Exception as error:
        # Do not expose signed redirects or temporary paths from transport errors.
        print(("Evidence blocked: " + str(error)) if isinstance(error, ValueError) else
              ("Evidence blocked: " + type(error).__name__), file=sys.stderr)
        raise SystemExit(1)
