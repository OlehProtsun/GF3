"""One original Actions browser failure, with original build bytes. Never release evidence."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import time
from zipfile import ZipFile, BadZipFile

from replay_case import BAD, Case, LAB_ONLY, REPO, exact, selector, verified_source, verify_one
from shards import LAB_BRANCH, inventory, passed

REPO_ID = 1086715477
API = "repos/" + REPO
MAX_ZIP = 512 * 1024**2
MAX_EXPANDED = 2 * 1024**3


def need(test, message):
    if not test:
        raise ValueError(message)


def api(suffix):
    return json.loads(subprocess.check_output(["gh", "api", API + suffix], timeout=35))


def source_contract(ref, run, commit, jobs):
    need(run["repository"]["id"] == REPO_ID and run["head_repository"]["id"] == REPO_ID
         and run["repository"]["full_name"] == REPO and run["head_repository"]["full_name"] == REPO,
         "Use a reviewed, same-repository source only; fork sources are not supported")
    need(run["path"] == ".github/workflows/ci.yml" and str(run["id"]) == ref.run
         and str(run["run_attempt"]) == ref.attempt and run["event"] == ref.event,
         "Not the named original canonical CI attempt")
    if ref.scope in LAB_ONLY:
        need(ref.event == "workflow_dispatch" and ref.full == "true" and run.get("head_branch") == LAB_BRANCH,
             "A laboratory-only failure must come from the exact wall-clock experiment branch")
    head = run["head_sha"]
    need(commit["sha"] == ref.sha and (head == ref.sha or (ref.event == "pull_request"
         and len(commit["parents"]) == 2 and commit["parents"][1]["sha"] == head)),
         "Original tested checkout is not this revision or PR merge")
    desired = "Critical browser smoke" if ref.scope == "smoke" else f"Browser regression ({ref.scope})"
    def job(name, conclusion):
        matches = [j for j in jobs if j["name"] == name]
        need(len(matches) == 1 and str(matches[0]["run_id"]) == ref.run
             and str(matches[0]["run_attempt"]) == ref.attempt
             and matches[0]["conclusion"] == conclusion, "Missing exact-attempt job: " + name)
        return matches[0]["id"]
    out = {"failure": job(desired, "failure"), "frontend": job("Browser frontend build and inventory","success")}
    if ref.scope != "smoke":
        need(ref.full == "true", "The canonical browser shard is a full-regression job")
        out["api"] = job("Browser API publish","success")
    return out


def artifact_contract(artifacts, ref, name):
    hits = [a for a in artifacts if a["name"] == name]
    need(len(hits) == 1, "Missing or ambiguous original artifact: " + name)
    a = hits[0]
    run = a["workflow_run"]
    need(str(run["id"]) == ref.run and run["repository_id"] == REPO_ID and run["head_repository_id"] == REPO_ID
         and type(a["id"]) is int and a["id"] > 0 and not a["expired"]
         and type(a["size_in_bytes"]) is int and 0 < a["size_in_bytes"] <= MAX_ZIP
         and re.fullmatch(r"sha256:[a-f0-9]{64}", a["digest"]), "Unusable origin for " + name)
    return {k:a[k] for k in ("name","id","size_in_bytes","digest")}


def file_sha(path):
    digest=sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024**2), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(root, item):
    dest = root / (str(item["id"]) + ".zip")
    with dest.open("xb") as f:
        subprocess.run(["gh","api",API + f"/actions/artifacts/{item['id']}/zip"],stdout=f,check=True,timeout=140)
    check_file(dest,item)
    return dest


def upload_match(lines, item):
    """Match the native upload-action completion, not a similarly named ZIP from another job."""
    pending=None
    matches=[]
    for line in lines.splitlines():
        d=re.search(r"Z SHA256 digest of uploaded artifact zip is ([a-f0-9]{64})$",line)
        if d:
            pending="sha256:"+d[1]
        f=re.search(r"Z Artifact ([a-z0-9-]+)\.zip successfully finalized\. Artifact ID ([0-9]+)$",line)
        if f:
            if f[1]==item["name"]:
                matches.append((int(f[2]),pending))
            pending=None
    need(matches==[(item["id"],item["digest"])],"Original native upload job/ID/digest not confirmed for "+item["name"])


def check_upload(pair):
    job_id,item=pair
    # Inspect only upload metadata; don't persist logs or print their contents.
    # New gh refuses terminal escape sequences even for captured bytes; no log bytes are sent to a terminal.
    cmd=["gh","api",API+f"/actions/jobs/{job_id}/logs"]
    if "--allow-escape-sequences" in subprocess.check_output(["gh","api","--help"],text=True,timeout=10):
        cmd.append("--allow-escape-sequences")
    raw=subprocess.check_output(cmd,timeout=35)
    upload_match(raw.decode("utf-8-sig",errors="replace"),item)


def check_file(path, item):
    need(path.is_file() and path.stat().st_size == item["size_in_bytes"] and
         file_sha(path) == item["digest"][7:], "Original ZIP size or SHA-256 mismatch")


def read_member(z, name):
    entries=[i for i in z.infolist() if i.filename == name]
    need(len(entries)==1 and entries[0].file_size < 96*1024**2,"Original metadata absent, duplicate or too large")
    return json.loads(z.read(entries[0]).decode("utf-8-sig"))


def origin_key(ref, zip_path, digest):
    proof=verified_source(ref,zip_path,digest)
    prefix="browser-smoke/" if ref.scope=="smoke" else ""
    with ZipFile(zip_path) as z:
        report=read_member(z,prefix+"results.json")
        key=exact(report,ref)
        row=inventory(report)[key]
        need(row["expectedStatus"]=="passed" and any(v["status"] in BAD for v in row["results"]),
             "This is not a recorded failure of an expected-pass browser case")
        if ref.scope=="smoke":
            suite = set(json.loads(k)[1] for k in inventory(read_member(z,prefix+"discovery.json")))
            extras={"e2e/"+s+".spec.ts" for s in ("login-keypad","login-phone-pin-dialog","session-errors")}
            need(not suite.intersection(extras) if ref.full=="true" else extras.issubset(suite),
                 "Smoke configuration differs from the original discovery")
    selector(key)
    return key,proof


def unpack(zip_path, target):
    need(not target.exists(), "Use a new unpopulated target")
    with ZipFile(zip_path) as z:
        entries=z.infolist()
        need(len(entries)<=30000 and sum(i.file_size for i in entries)<=MAX_EXPANDED,"Build archive exceeds bounds")
        seen=set()
        for i in entries:
            name=i.filename.rstrip("/")
            parts=PurePosixPath(name).parts
            mode=stat.S_IFMT(i.external_attr>>16)
            need(parts and "/".join(parts)==name and not name.startswith("/") and not any(
                n in (".","..") or n.casefold()==".git" or ":" in n or chr(92) in n or any(ord(c)<32 for c in n) for n in parts)
                 and mode in (0,stat.S_IFDIR,stat.S_IFREG) and name not in seen, "Unexpected build archive entry")
            seen.add(name)
        target.mkdir(parents=True)
        for i in entries:
            dest=target.joinpath(*PurePosixPath(i.filename).parts)
            if i.is_dir():
                dest.mkdir(parents=True,exist_ok=True)
            else:
                dest.parent.mkdir(parents=True,exist_ok=True)
                with z.open(i) as src,dest.open("xb") as dst:
                    shutil.copyfileobj(src,dst)


def bind_inputs(ref, artifacts, stage, source):
    stamp=f"{ref.sha}-{ref.run}-{ref.attempt}"
    results=source/"GF3.Tests/TestResults"
    front=results/"browser-frontend"
    for role, name in (("frontend","browser-frontend"),("api","e2e-web")):
        if role=="api" and ref.scope=="smoke":
            continue
        obj=artifacts[role]
        f=stage/(str(obj["id"])+".zip")
        check_file(f,obj)
        unpack(f,results/name)
    need(json.loads((front/"version.json").read_text(encoding="utf-8-sig"))["buildId"]==stamp,"Frontend build identity mismatch")
    if ref.scope!="smoke":
        backend=results/"e2e-web"
        need((backend/"ci-build-id").read_text(encoding="utf-8-sig").strip()==stamp,"API build identity mismatch")
        shutil.copytree(front,backend/"wwwroot",dirs_exist_ok=True)
    return stamp


def origin(ref, stage):
    # Github credentials are available only in the control step, not to the original checkout or its tests.
    need(os.environ.get("GITHUB_REPOSITORY")==REPO and os.environ.get("GITHUB_EVENT_NAME")=="workflow_dispatch",
         "Archive selection is available only in a dedicated manual GitHub diagnostics workflow")
    stage.mkdir(exist_ok=False)
    rp=f"/actions/runs/{ref.run}"
    with ThreadPoolExecutor(max_workers=4) as pool:
        tasks=[pool.submit(api,url) for url in (rp+f"/attempts/{ref.attempt}",
            "/commits/"+ref.sha,rp+f"/attempts/{ref.attempt}/jobs?per_page=100",rp+"/artifacts?per_page=100")]
        run,commit,jobs,arts=(t.result() for t in tasks)
    need(jobs["total_count"]==len(jobs["jobs"]) and arts["total_count"]==len(arts["artifacts"]),
         "Incomplete API catalog; cannot qualify an archived source")
    producers=source_contract(ref,run,commit,jobs["jobs"])
    names={"failure":(f"browser-smoke-{ref.attempt}" if ref.scope=="smoke" else f"browser-report-{ref.attempt}-{ref.scope}"),
           "frontend":f"browser-frontend-{ref.attempt}"}
    if ref.scope!="smoke":
        names["api"]=f"browser-api-{ref.attempt}"
    inputs={k:artifact_contract(arts["artifacts"],ref,name) for k,name in names.items()}
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(check_upload,[(producers[k],item) for k,item in inputs.items()]))
    path=fetch(stage,inputs["failure"])
    key,proof=origin_key(ref,path,inputs["failure"]["digest"][7:])
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda i:fetch(stage,i),[i for k,i in inputs.items() if k!="failure"]))
    meta={"purpose":"diagnostic-only","source":ref.token(),"sourceJobs":producers,"artifacts":inputs,"originalFailure":proof,
          "selected":key,"diagnosticToolSha":os.environ["GITHUB_SHA"]}
    (stage/"origin.json").write_text(json.dumps(meta,indent=2),encoding="utf-8")
    with Path(os.environ["GITHUB_OUTPUT"]).open("a",encoding="utf-8") as f:
        print("checkout="+ref.sha,file=f)
        print("engine="+("webkit" if ref.profile.startswith("webkit") else "chromium"),file=f)
    print("Authenticated historical failure and exact build, original:", ref.run,ref.attempt,ref.sha)


def original_tree(source, sha):
    got=subprocess.check_output(["git","rev-parse","HEAD"],cwd=source,text=True).strip()
    dirty=subprocess.check_output(["git","status","--porcelain=v1","--untracked-files=all"],cwd=source,text=True)
    need(got==sha and not dirty.strip() and not os.environ.get("PLAYWRIGHT_BASE_URL"),"Wrong or dirty original checkout")


def stage_inputs(ref, base, source):
    original_tree(source,ref.sha)
    meta=json.loads((base/"origin.json").read_text(encoding="utf-8"))
    need(meta["source"]==ref.token() and meta["diagnosticToolSha"]==os.environ.get("GITHUB_SHA"),"Source receipt mismatch")
    bind_inputs(ref,meta["artifacts"],base,source)


def run_case(ref, stage, source):
    original_tree(source,ref.sha)
    meta=json.loads((stage/"origin.json").read_text(encoding="utf-8"))
    need(meta["source"]==ref.token() and meta["diagnosticToolSha"]==os.environ.get("GITHUB_SHA"),"Source receipt mismatch")
    test=meta["artifacts"]["failure"]
    original=stage/(str(test["id"])+".zip")
    key,_=origin_key(ref,original,test["digest"][7:])
    need(meta["selected"]==key,"Selection changed")
    work=stage/"result"
    work.mkdir()
    receipt={**meta,"diagnosticRun":os.environ["GITHUB_RUN_ID"],"diagnosticAttempt":os.environ["GITHUB_RUN_ATTEMPT"],
             "releaseApproved":False,"state":"incomplete","config":ref.config,"actualInvocations":0}
    start=time.monotonic()
    try:
        selected=work/"case.txt"
        selected.write_text(selector(key)+"\n",encoding="utf-8")
        env={**os.environ,"GF3_FULL":ref.full,"GF3_E2E_PREBUILT":"1","GF3_E2E_NO_PROXY":"1","CI":"true",
             "GF3_BUILD_ID":f"{ref.sha}-{ref.run}-{ref.attempt}","PLAYWRIGHT_HTML_OPEN":"never"}
        need("GH_TOKEN" not in env and "GITHUB_TOKEN" not in env,"Token must not reach original code")
        cmd=["node","node_modules/@playwright/test/cli.js","test",f"--config={ref.config}",f"--project={ref.profile}",
             "--workers=1","--retries=0","--forbid-only",f"--test-list={selected}"]
        selection=work/"selection.json"
        subprocess.run(cmd+["--list","--reporter=json"],cwd=source/"FrontEnd",env={**env,"PLAYWRIGHT_JSON_OUTPUT_FILE":str(selection)},
                       check=True,stdout=subprocess.DEVNULL,timeout=90)
        verify_one(json.loads(selection.read_text(encoding="utf-8")),key)
        receipt["actualInvocations"]=1
        report=work/"results.json"
        code=subprocess.run(cmd+["--trace=on",f"--output={work/'artifacts'}","--reporter=line,json"],cwd=source/"FrontEnd",
                            env={**env,"PLAYWRIGHT_JSON_OUTPUT_FILE":str(report)},timeout=210).returncode
        row=verify_one(json.loads(report.read_text(encoding="utf-8")),key)
        need(len(row["results"])==1 and row["results"][0]["status"] in {"passed",*BAD},"No single executed test result")
        original_tree(source,ref.sha)
        receipt.update({"state":"passed-diagnostic-only" if code==0 and passed(row) else "failed-diagnostic",
            "status":row["results"][0]["status"],"caseMs":row["results"][0].get("duration"),"playwrightCode":code})
        return 0 if receipt["state"]=="passed-diagnostic-only" else 1
    finally:
        receipt["executionAndSelectionSeconds"]=round(time.monotonic()-start,3)
        (work/"receipt.json").write_text(json.dumps(receipt,indent=2),encoding="utf-8")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("origin","stage","run"))
    parser.add_argument("reference")
    parser.add_argument("staging",type=Path)
    parser.add_argument("--source",type=Path,default=Path("source"))
    parser.add_argument("--profile",required=True)
    a=parser.parse_args()
    ref=Case.parse(a.reference)
    need(ref.profile==a.profile,"Project differs from original failure")
    if a.action=="origin":
        origin(ref,a.staging.resolve())
    elif a.action=="stage":
        stage_inputs(ref,a.staging.resolve(),a.source.resolve())
    else:
        return run_case(ref,a.staging.resolve(),a.source.resolve())
    return 0


if __name__=="__main__":
    try:
        raise SystemExit(main())
    except (ValueError, KeyError, TypeError, OSError, BadZipFile, subprocess.SubprocessError) as err:
        print("Archived browser diagnostic unavailable:",err,file=sys.stderr)
        raise SystemExit(2)
