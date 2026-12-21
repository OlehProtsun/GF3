"""Audit one completed manual wall-clock experiment. This never approves a release."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT / "FrontEnd/scripts/ci-browser"))
from archived_case import api, check_upload, check_file, fetch, read_member, artifact_contract
from replay_case import Case
from shards import inventory, passed
from release_proof import receipt_gaps
from wall_inputs import git_inputs, job_stock

REPO_ID=1086715477
BRANCH="codex/gf3-r4-ci-wall-lab"
BASIC={"Backend tests","Frontend lint and unit tests","Host Guard tests","Browser frontend build and inventory",
       "Build and test","Browser API publish","Critical browser smoke","Playwright smoke","Synthetic release fixtures","Docker image"}
LAYOUT={"optimized":[5,5,3,3],"control":[4,4,2,2]}
PROFILES=("webkit-iphone-x","webkit-laptop","chromium","mobile-chrome")

def need(value,msg):
    if not value: raise ValueError(msg)

def t(s):
    return datetime.fromisoformat(s.replace("Z","+00:00")).timestamp()

def digest_keys(items):
    return hashlib.sha256("\n".join(sorted(items)).encode()).hexdigest()

def members(root, producer, item, names):
    check_upload((producer,item))
    file=root/(str(item["id"])+".zip")
    if file.exists(): check_file(file,item)
    else: fetch(root,item)
    with ZipFile(file) as z: return [read_member(z,n) for n in names]

def verify_browser(planned, report, rules, scope):
    actual=inventory(report)
    need(len(planned)==len(set(planned)) and set(actual)==set(planned), "Incomplete scope "+scope)
    skips={}
    for k,row in actual.items():
        need(json.loads(k)[0]==scope.rsplit("-",1)[0],"Wrong browser profile")
        if row["status"]=="skipped":
            why=sorted({x.get("description","") for x in row["annotations"] if x.get("type")=="skip"})
            need(len(row["results"])==1 and row["results"][0]["status"]==row["expectedStatus"]=="skipped"
                 and why and why==rules.get(k), "Unapproved or changed skip")
            skips[k]=why
        else: need(passed(row),"Failed/flaky/repeated case in "+scope)
    return set(actual),skips

def detailed_time(j):
    return {"jobId":j["id"],"result":j["conclusion"],"created":j["created_at"],"started":j["started_at"],
      "completed":j["completed_at"], "elapsedSec":t(j["completed_at"])-t(j["started_at"]),
      "queueSec":t(j["started_at"])-t(j["created_at"]),
      "steps":[{"name":s["name"],"result":s["conclusion"],"seconds":t(s["completed_at"])-t(s["started_at"])}
               for s in j["steps"] if s.get("started_at") and s.get("completed_at") and s["conclusion"]!="skipped"]}

def record(n,mode,sha,cache):
    rp=f"/actions/runs/{n}";run=api(rp+"/attempts/1")
    need(run["repository"]["id"]==run["head_repository"]["id"]==REPO_ID
         and run["id"]==n and run["head_branch"]==BRANCH and run["path"]==".github/workflows/ci.yml"
         and run["event"]=="workflow_dispatch" and run["head_sha"]==sha and run["run_attempt"]==1
         and run["status"]=="completed" and run["conclusion"]=="success","Not a successful exact original full CI attempt")
    jobs=api(rp+"/attempts/1/jobs?per_page=100"); art=api(rp+"/artifacts?per_page=100")
    need(jobs["total_count"]==len(jobs["jobs"]) and art["total_count"]==len(art["artifacts"]),"Incomplete catalogs")
    js={j["name"]:j for j in jobs["jobs"] if j["conclusion"]!="skipped"}
    need(len(js)==sum(j["conclusion"]!="skipped" for j in jobs["jobs"]), "Duplicate jobs")
    scopes=[f"{p}-{i+1}" for p,m in zip(PROFILES,LAYOUT[mode]) for i in range(m)]
    need(set(js)==BASIC|{f"Browser regression ({scope})" for scope in scopes}
         and all(j["conclusion"]=="success" and j["run_id"]==n and j["run_attempt"]==1 for j in js.values()),
         "Missing or unexpected exact-attempt job")
    itemlist=art["artifacts"]
    stamp=[sha,str(n),"1"]
    ref=Case(*stamp,"workflow_dispatch","smoke","chromium","true","0"*64)
    cache.mkdir(parents=True,exist_ok=True)
    records={}
    def read_art(job,name,fields):
        a=artifact_contract(itemlist,ref,name);records[name]=dict(a,jobId=js[job]["id"])
        return members(cache,js[job]["id"],a,fields)
    plan,discover=read_art("Browser frontend build and inventory","browser-plan-1",["plan.json","discovery.json"])
    need(plan["identity"]==stamp and set(plan["shards"])==set(scopes),"Wrong plan identity/layout")
    rules=json.loads(subprocess.check_output(["git","show",sha+":FrontEnd/scripts/ci-browser/intentional-skips.json"],cwd=ROOT))
    def one(scope):
        id_, report=read_art("Browser regression ("+scope+")","browser-report-1-"+scope,["identity.json","results.json"])
        need(id_=={"identity":stamp,"shard":scope},"Different browser report identity")
        return verify_browser(plan["shards"][scope],report,rules,scope)
    seen=set();seen_skips={}
    with ThreadPoolExecutor(max_workers=3) as pool:
        for keys,skips in pool.map(one,scopes):
            need(not seen.intersection(keys),"Duplicate test across jobs")
            seen.update(keys);seen_skips.update(skips)
    need(seen==set(inventory(discover)) and seen_skips==rules,"Live discovery/skip rules differ")
    smoke_prefix="browser-smoke/"
    smokeid,sd,sr=read_art("Critical browser smoke","browser-smoke-1",
          [smoke_prefix+p for p in ("identity.json","discovery.json","results.json")])
    sm=inventory(sr)
    need(smokeid=={"identity":stamp,"shard":"smoke"} and set(inventory(sd))==set(sm) and all(passed(x) for x in sm.values()),
         "Incomplete smoke")
    counts={}
    for layer,job in [("backend","Backend tests"),("frontend","Frontend lint and unit tests")]:
        proof,=read_art(job,f"gf3-proof-{layer}-1",["proof.json"])
        need(not receipt_gaps(proof,layer,sha,n,1),"Incomplete "+layer+" proof")
        counts[layer]=proof["counts"]
        if layer=="frontend": counts["frontendFileCoverage"]=proof["files"]
    inputs,done=read_art("Docker image","r4-ci-build-inputs-1",["inputs.json","done.json"])
    need(inputs["identity"]==done["identity"]==[*stamp,"docker",mode] and done["returncode"]==0 and len(inputs["images"])==9,
         "Wrong Docker identity or incomplete historical inputs")
    d=js["Docker image"]; steps={s["name"]:s for s in d["steps"]}
    for step in ("Require this attempt's successful fixture producer","Build image","Verify the exact fixture identity and inventory",
        "Require this job's completed historical builds and record inputs","Stop the CI BuildKit container before rehearsals",
        "Rehearse production cutover and rollback","Test isolated HTTP and HTTPS ingress"):
        need(steps[step]["conclusion"]=="success","Missing exact Docker step: "+step)
    mode_step=("Start all historical builds after the same-attempt fixture gate" if mode=="optimized" else "Start control group historical builds (no overlap)")
    need(steps[mode_step]["conclusion"]=="success","Requested lab mode did not actually execute")
    fixtures,=read_art("Synthetic release fixtures","gf3-reviewed-prod2-baseline-1",["ci-fixtures.json"])
    need(fixtures["identity"]==[sha,n,1] and len(fixtures["files"])>0,"Wrong fixture manifest")
    timeline={name:detailed_time(j) for name,j in js.items()}
    # GitHub run updated_at can be touched by a subsequent action, so preserve both endings.
    end=max(t(j["completed_at"]) for j in js.values())
    return {"scope":"non-release R4 full CI experiment","run":n,"mode":mode,"sha":sha,"branch":BRANCH,
         "runURL":run["html_url"],"createdUTC":run["created_at"],"providerUpdatedUTC":run["updated_at"],
         "requestToLastJobSec":end-t(run["created_at"]),"toProviderUpdateSec":t(run["updated_at"])-t(run["created_at"]),
         "actualJobs":len(js),"runnerMinutes":sum(j["elapsedSec"] for j in timeline.values())/60,
         "cases":len(seen),"skips":len(seen_skips),"caseFingerprint":digest_keys(seen),
         "skipFingerprint":digest_keys([json.dumps([k,v],ensure_ascii=False) for k,v in seen_skips.items()]),
         "smoke":len(sm),"smokeFingerprint":digest_keys(sm),"layers":counts,"fixtureFiles":len(fixtures["files"]),
         "docker":inputs,"verifiedDockerfileInputs":git_inputs(ROOT,inputs["images"]),"stockPulls":job_stock(js["Docker image"]["id"]),
         "fixturePayloadDigest":hashlib.sha256(json.dumps(fixtures["files"],sort_keys=True,separators=(",",":")).encode()).hexdigest(),
         "dockerHistoricalWorkerSec":round(done["duration_ns"]/1e9,3),"jobs":timeline,"artifactProofs":records}

def main():
    cli=ArgumentParser(description=__doc__);cli.add_argument("run",type=int);cli.add_argument("mode",choices=LAYOUT)
    cli.add_argument("sha");cli.add_argument("cache",type=Path);cli.add_argument("out",type=Path);args=cli.parse_args()
    need(re.fullmatch(r"[a-f0-9]{40}",args.sha) and args.run>0,"Invalid identifiers")
    report=record(args.run,args.mode,args.sha,args.cache)
    with args.out.open("x",encoding="utf-8") as f:json.dump(report,f,indent=2,ensure_ascii=True)
    print(json.dumps({k:report[k] for k in ("run","mode","cases","skips","smoke","runnerMinutes","requestToLastJobSec","actualJobs")}))
if __name__=="__main__":main()
