"""Compare verified original full CI receipts; never claim an install/deploy qualification."""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path


def check(q, why):
    if not q: raise ValueError(why)


def standards(doc):
    return {k:doc[k] for k in ("sha","branch","cases","skips","caseFingerprint","skipFingerprint","smoke","smokeFingerprint","layers","fixtureFiles")}


def base_digests(image):
    # Compare only names and immutable SHA-256 digests of real Docker package materials.
    # A Dockerfile tag or the candidate's Git revision alone is not a base-image identity.
    selected=[]
    for row in image.get("materials",[]):
        uri=row.get("uri","")
        if uri.startswith("pkg:docker/"):
            d=row.get("digest",{}).get("sha256","")
            if len(d)!=64 or any(c not in "0123456789abcdef" for c in d):
                return None
            selected.append((uri,d))
    return sorted(selected) if selected else None


def build_comparison(a,b):
    def mapping(doc):
        rows=doc["docker"]["images"]
        check(len(rows)==9 and len({r["tag"] for r in rows})==9,"Missing candidate/historical image")
        return {r["tag"]:r for r in rows}
    left,right=mapping(a),mapping(b)
    check(left.keys()==right.keys(),"Different image tags")
    output=[]
    for tag in sorted(left):
        x,y=left[tag],right[tag]
        check(all(x[k]==y[k] for k in ("source","tree","platform")),"Source/platform differs: "+tag)
        l,r=base_digests(x),base_digests(y)
        output.append({"tag":tag,"sameGitTree":True,"platform":x["platform"],"countA":None if l is None else len(l),
          "countB":None if r is None else len(r),
          "baseIdentity":"unknown" if not l or not r else ("match" if l==r else "different"),
          "sameRuntimeImageId":x["id"]==y["id"]})
    return output


def time(s):
    return datetime.fromisoformat(s.replace("Z","+00:00")).timestamp()


def delta(before,after):
    return {"controlSec":before,"optimizedSec":after,"savedSec":round(before-after,3),
            "savedPercent":round((before-after)/before*100,2) if before else None}


def split(d):
    jobs=d["jobs"]
    start=time(d["createdUTC"])
    def path(job):return time(jobs[job]["completed"])-start
    return {"full":d["requestToLastJobSec"],"browserEnd":path("Playwright smoke"),"dockerEnd":path("Docker image"),
      "backendEnd":path("Backend tests"),"dockerJob":jobs["Docker image"]["elapsedSec"],
      "dockerQueue":jobs["Docker image"]["queueSec"],"historicalWorker":d["dockerHistoricalWorkerSec"],
      "browserMaxQueue":max(j["queueSec"] for n,j in jobs.items() if n.startswith("Browser regression (")),
      "summedExecutedJobSeconds":sum(j["elapsedSec"] for j in jobs.values())}


def compare(control,optimized):
    check(control["mode"]=="control" and optimized["mode"]=="optimized" and control["run"]!=optimized["run"]
          and control["actualJobs"]==22 and optimized["actualJobs"]==26,"Not the planned independent A/B shapes")
    check(standards(control)==standards(optimized),"Different source or functional coverage")
    before,after=split(control),split(optimized)
    materials=build_comparison(control,optimized)
    x,y=control["verifiedDockerfileInputs"],optimized["verifiedDockerfileInputs"]
    check(set(x)==set(y) and len(x)==9, "Dockerfile input scope mismatch")
    covered=all(x[tag]["exactMatch"] and y[tag]["exactMatch"] and x[tag]["observed"] == y[tag]["observed"] for tag in x)
    stock=control["stockPulls"] == optimized["stockPulls"] and len(control["stockPulls"])==2
    return {"scope":"non-release CI observation; affected Docker and browser scheduling together",
       "controlURL":control["runURL"],"optimizedURL":optimized["runURL"],"source":standards(control),
       "times":{k:delta(v,after[k]) for k,v in before.items()},"dockerInputs":materials,
       "everyDockerBaseProvedEqual":covered and all(row["baseIdentity"]=="match" for row in materials),
       "sameStockRehearsalImages":stock,"identicalSyntheticFixtureBytes":control["fixturePayloadDigest"]==optimized["fixturePayloadDigest"],
       "limitations":["One serial, nonrandomized A/B pair on different hosted runners. CPU, caches, registry and networking vary.",
             "Build IDs intentionally differ per run. Immutable base materials do not prove all transitive package downloads identical.",
             "Observed elapsed time is not a service-level guarantee or proof for a PROD2 push.",
             "Summed executed-job minutes are not rounded billed minutes."]}


def main():
    cli=argparse.ArgumentParser(description=__doc__); cli.add_argument("control",type=Path);cli.add_argument("optimized",type=Path)
    cli.add_argument("out",type=Path);a=cli.parse_args()
    measured=compare(json.loads(a.control.read_text("utf-8")),json.loads(a.optimized.read_text("utf-8")))
    with a.out.open("x",encoding="utf-8") as f:json.dump(measured,f,ensure_ascii=True,indent=2)
    print(json.dumps(measured["times"]))
if __name__=="__main__":main()
