"""Model browser capacity from one complete authenticated attempt. Does not change CI."""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
from statistics import median
import subprocess
from zipfile import ZipFile

from balance import allocate, INDEPENDENT, PROFILES
from shards import inventory, passed


def require(q, msg):
    if not q: raise ValueError(msg)


def dt(s):
    return datetime.fromisoformat(s.replace("Z","+00:00")).timestamp()


def layouts(slots):
    for a in range(1,slots-2):
        for b in range(1, slots-a-1):
            for c in range(1, slots-a-b):
                yield (a,b,c,slots-a-b-c)


def model(measured, prior, legacy, independent, capacities, profile_overhead, matrix_start, fanin, unchanged):
    limits=range(1,max(capacities)-2)
    bins={}
    for n in limits:
        partition,_=allocate(measured,dict.fromkeys(PROFILES,n),prior,legacy,independent)
        for p in PROFILES:
            p_b=[partition[f"{p}-{k}"] for k in range(1,n+1)]
            ids=[key for cell in p_b for key in cell["keys"]]
            expected={k for k in measured if json.loads(k)[0]==p}
            require(len(ids)==len(expected) and set(ids)==expected,"Invalid simulated partition")
            bins[p,n]=(max(b["predictedMs"]/1000 for b in p_b),max(sum(measured[k] for k in b["keys"])/1000 for b in p_b))
    out=[]
    for n in capacities:
        # Select by PRE-RUN repository weights only; the held-out attempt measures each selected layout.
        counts=min(layouts(n),key=lambda cs:(max(bins[p,c][0]+profile_overhead[p] for p,c in zip(PROFILES,cs)),cs))
        observed=max(bins[p,c][1]+profile_overhead[p] for p,c in zip(PROFILES,counts))
        browser=matrix_start+observed+fanin
        out.append({"browserSlots":n,"allocation":dict(zip(PROFILES,counts)),"preRunWeightSelected":True,
            "estimatedBrowserWallSeconds":round(browser,2),"estimatedFullWallSeconds":round(max(unchanged,browser),2),
            "heldOutSlowestTestsOnlySeconds":round(max(bins[p,c][1] for p,c in zip(PROFILES,counts)),2)})
    return out


def simulate(receipt, cache, repo):
    doc=json.loads(receipt.read_text(encoding="utf-8-sig"))
    sha=doc["source_sha"]
    require(re.fullmatch(r"[a-f0-9]{40}",sha) and doc["repository_id"]==1086715477,"Unexpected source receipt")
    def blob(path):
        return subprocess.check_output(["git","show",sha+":"+path],cwd=repo)
    def settings(name):
        return json.loads(blob("FrontEnd/scripts/ci-browser/"+name))
    current=doc["all_attempts"][0]
    require(current["status"]=="success" and current["attempt"]==1,"Must have a fully successful original attempt")
    jobs={j["name"]:j for j in current["jobs"] if j["executed"]}
    require(all(j["outcome"]=="success" for j in jobs.values()),"Unsuccessful job in selected attempt")
    stamp=[sha,str(doc["run"]),str(current["attempt"])]
    def read_art(name,keys):
        item=doc["artifacts"][name]
        require(item["origin_attempt"]==1 and item["origin_job_id"] in [j["id"] for j in jobs.values()],"Unknown artifact origin")
        path=cache/(str(item["id"])+".zip")
        require(path.stat().st_size==item["size_in_bytes"] and "sha256:"+hashlib.sha256(path.read_bytes()).hexdigest()==item["digest"],"Saved ZIP mismatch")
        with ZipFile(path) as z:
            require(all(z.namelist().count(k)==1 for k in keys),"Original member missing or duplicated")
            return [json.loads(z.read(k).decode("utf-8-sig")) for k in keys]
    plan,discover=read_art("browser-plan-1",["plan.json","discovery.json"])
    require(plan["identity"]==stamp,"Plan identity differs")
    expect=inventory(discover); intentional=settings("intentional-skips.json")
    measured={}; skips=set(); overhead={p:[] for p in PROFILES}
    shard_jobs=[]
    for scope, planned in plan["shards"].items():
        source,report=read_art("browser-report-1-"+scope,["identity.json","results.json"])
        require(source=={"identity":stamp,"shard":scope},"Different run or attempt")
        rows=inventory(report);require(len(set(planned))==len(planned) and set(rows)==set(planned),"Different or missing cases")
        require(not(set(measured)&rows.keys()),"Duplicate cross-shard case")
        for key,row in rows.items():
            runs=row["results"]
            require(len(runs)==1 and type(runs[0]["duration"]) is int and runs[0]["duration"]>=0,"Incomplete case time")
            if row["status"]=="skipped":
                why=sorted({x.get("description","") for x in row["annotations"] if x["type"]=="skip"})
                require(why==intentional.get(key) and why and runs[0]["status"]==row["expectedStatus"]=="skipped","Changed skip contract")
                skips.add(key)
            else:require(passed(row),"Not a clean executed test")
            measured[key]=runs[0]["duration"]
        job=jobs[f"Browser regression ({scope})"];shard_jobs.append(job)
        elapsed=dt(job["completed"])-dt(job["started"])
        p=scope.rsplit("-",1)[0]; raw=sum(measured[k] for k in rows)/1000
        require(elapsed>=raw-2,"Test total exceeds single-worker job wall")
        overhead[p].append(elapsed-raw)
    require(set(measured)==set(expect) and skips==intentional.keys(),"Incomplete source inventory")
    hist=settings("timing-history.json");require(tuple(hist["profiles"])==PROFILES,"Timing schema differs")
    prior=hist["milliseconds"];legacy=settings("duration-seconds.json")
    ind={path for path,h in INDEPENDENT.items() if hashlib.sha256(blob("FrontEnd/"+path).decode().replace("\r\n","\n").encode()).hexdigest()==h}
    request=dt(current["requested"])
    matrix_start=median(dt(j["started"])-request for j in shard_jobs)
    aggregate=jobs["Playwright smoke"]
    fanin=dt(aggregate["completed"])-max(dt(j["completed"]) for j in shard_jobs)
    other={j["name"]:dt(j["completed"])-request for j in jobs.values() if j not in shard_jobs and j!=aggregate}
    med={p:median(times) for p,times in overhead.items()}
    row=model(measured,prior,legacy,ind,[12,16,20,25],med,matrix_start,fanin,max(other.values()))
    hashed=hashlib.sha256("\n".join(sorted(measured)).encode()).hexdigest()
    return {"scope":"Offline held-out schedule model, not a hosted run or release evidence","source":stamp,"inventory":len(measured),
      "intentionalSkips":len(skips),"fingerprintOfAllSortedCaseKeys":hashed,"profiles":PROFILES,
      "observedTestMinutes":{p:round(sum(t for k,t in measured.items() if json.loads(k)[0]==p)/60000,3) for p in PROFILES},
      "observedRequestToMatrixStartSeconds":matrix_start,"observedCollectorAfterLastShardSeconds":fanin,
      "medianUnchangedShardOverheadSeconds":{p:round(n,3) for p,n in med.items()},
      "observedNonbrowserCriticalCompletionsSeconds":dict(sorted(other.items(),key=lambda i:-i[1])[:3]),
      "actualFullSeconds":current["request_to_finish_seconds"],"layouts":row,
      "limitations":["One worker per job, original atomic units and documented skips retained.",
       "Counts selected from pre-run repository weights; held-out native per-case times for #281, not a guaranteed duration.",
       "Assumes selected browser jobs start together; account quota and parallel nonbrowser jobs can cause queues.",
       "Overhead uses observed median per profile on original 12-shard layout; fan-in and cache contention can change."]}


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("receipt",type=Path);cli.add_argument("original_zips",type=Path);cli.add_argument("--out",type=Path)
    args=cli.parse_args()
    result=simulate(args.receipt,args.original_zips,Path(__file__).resolve().parents[3])
    output=json.dumps(result,indent=2,ensure_ascii=False)+"\n"
    if args.out:
        with args.out.open("x",encoding="utf-8") as f:f.write(output)
    print(output,end="")
