"""Read-only, non-release EF portability comparison on one exact historical source."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from zipfile import ZipFile

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"FrontEnd/scripts/ci-browser"),str(ROOT/"tools/gfctl")]
from archived_case import upload_match
from gfctl.core import migrations as m
from lab import export_historical_ef as exporter
from lab.bounded_evidence import read_process_json

REPO="OlehProtsun/GF3";API="repos/"+REPO;RID=1086715477
BRANCH="codex/gf3-r4-ci-ef-portability-proof"
SOURCE="bc8917b7909778cd112080f7c4a07aad3cf9a32a";RUN=50832733075;JOB=156883935950
ART=17451826106;N=202958018;SHA="sha256:63982c6c6274ee15d59af09a887b76443d205bb0092e67bfe67ec4379ee6088b"
RUNTIME="mcr.microsoft.com/dotnet/aspnet@sha256:48d998547a4ababd526e52f9d11420393ca8671648025978813ec7f46feae8b4"

def need(v,why):
    if not v:raise ValueError(why)
def api(path):
    return json.loads(subprocess.check_output(["gh","api",API+path],timeout=45))
def digest(path):
    with Path(path).open("rb") as f:return "sha256:"+hashlib.file_digest(f,"sha256").hexdigest()
def git(*args):
    return subprocess.check_output(["git",*args],cwd=ROOT,text=True).strip()
def h(v):
    return m._hash(v)
def save(p,v):
    with p.open("x",encoding="utf-8") as f:json.dump(v,f,sort_keys=True,ensure_ascii=True,indent=2);f.write("\n")

def scope():
    e=os.environ
    need(e.get("GITHUB_REPOSITORY")==REPO and e.get("GITHUB_REPOSITORY_ID")==str(RID) and e.get("GITHUB_EVENT_NAME")=="push"
        and e.get("GITHUB_REF")=="refs/heads/"+BRANCH and e.get("RUNNER_OS")=="Linux" and e.get("RUNNER_ENVIRONMENT")=="github-hosted","Not the isolated historical probe")
    need(git("rev-parse","HEAD")==e["GITHUB_SHA"] and re.fullmatch(r"[a-f0-9]{40}",e["GITHUB_SHA"]),"Probe checkout differs")
    for path in ("DataAccessLayer","GF3.WebApi/Infrastructure/GfctlEfCatalog.cs","tools/gfctl/lab/export_historical_ef.py","tools/gfctl/lab/fixtures/hero-history-v1.json"):
        need(git("rev-parse","HEAD:"+path)==git("rev-parse",SOURCE+":"+path),"Probe changed source or trust anchor")
    return Path(e["RUNNER_TEMP"])/"r4-ef-identity"

def fetch(tmp):
    tmp.mkdir(mode=0o700,exist_ok=False)
    r=api(f"/actions/runs/{RUN}/attempts/1");j=api(f"/actions/jobs/{JOB}");a=api(f"/actions/artifacts/{ART}")
    need(r["path"]==".github/workflows/ci.yml" and r["head_sha"]==SOURCE and r["head_branch"]=="codex/gf3-r4-ci-wall-lab"
         and r["repository"]["id"]==r["head_repository"]["id"]==RID and r["run_attempt"]==1 and r["event"]=="workflow_dispatch","Invalid canonical original")
    need(j["run_id"]==RUN and j["run_attempt"]==1 and j["head_sha"]==SOURCE and j["name"]=="Browser API publish" and j["conclusion"]=="success","Original producer not successful")
    need(a["name"]=="browser-api-1" and a["id"]==ART and not a["expired"] and a["size_in_bytes"]==N and a["digest"]==SHA
         and a["workflow_run"]["id"]==RUN and a["workflow_run"]["head_sha"]==SOURCE and a["workflow_run"]["repository_id"]==a["workflow_run"]["head_repository_id"]==RID,"Wrong candidate archive")
    logcmd=["gh","api",API+f"/actions/jobs/{JOB}/logs"]
    if "--allow-escape-sequences" in subprocess.check_output(["gh","api","--help"],text=True):logcmd.append("--allow-escape-sequences")
    log=subprocess.check_output(logcmd,timeout=60).decode("utf-8-sig","replace");upload_match(log,a)
    with (tmp/"publish.zip").open("xb") as f:
        subprocess.run(["gh","api",API+f"/actions/artifacts/{ART}/zip"],stdout=f,timeout=360,check=True)
    need((tmp/"publish.zip").stat().st_size==N and digest(tmp/"publish.zip")==SHA,"Wrong native upload bytes")
    dest=tmp/"compiled";dest.mkdir()
    with ZipFile(tmp/"publish.zip") as z:
        names=z.namelist();need(len(names)==len(set(names))<10000 and z.read("ci-build-id").decode().strip()==f"{SOURCE}-{RUN}-1","Wrong build or duplicate native member")
        amount=0
        for i in z.infolist():
            name=i.filename;p=PurePosixPath(name)
            need(not p.is_absolute() and ".." not in p.parts and "\\" not in name and not any(":" in c for c in p.parts),"Invalid zip member")
            if i.is_dir():continue
            if (len(p.parts)==1 and (name.endswith(".dll") or name in ("WebApi.runtimeconfig.json","WebApi.deps.json"))) or (len(p.parts)==4 and p.parts[:3]==("runtimes","linux-x64","native") and p.name.endswith(".so")):
                need(stat.S_IFMT(i.external_attr>>16) in (0,stat.S_IFREG) and i.file_size<150<<20,"Bad selected runtime file")
                amount+=i.file_size;need(amount<600<<20,"Excessive runtime")
                target=dest / p;target.parent.mkdir(parents=True,exist_ok=True)
                with z.open(i) as src,target.open("xb") as dst:shutil.copyfileobj(src,dst,1<<20)
        need((dest/"WebApi.dll").is_file() and (dest/"runtimes/linux-x64/native/libe_sqlite3.so").is_file(),"Incomplete runtime extraction")
    print("Verified original job, run, attempt, native upload ID and 202958018 authenticated archive bytes.")

def byteprofile(revision):
    blob=subprocess.check_output(["git","archive","--format=zip",revision,"DataAccessLayer/Migrations"],cwd=ROOT)
    with ZipFile(io.BytesIO(blob)) as z:
        files=sorted(i.filename for i in z.infolist() if i.filename.endswith(".cs") and not i.filename.endswith(".Designer.cs"))
        contents=[z.read(k) for k in files]
    return {"files":len(files),"bytes":sum(map(len,contents)),"lf":sum(x.count(b"\n") for x in contents),
            "crlf":sum(x.count(b"\r\n") for x in contents),"bytesDigest":h([hashlib.sha256(x).hexdigest() for x in contents])}

def historic(tmp):
    need(not os.environ.get("GH_TOKEN"),"No API token permitted with historical compilation")
    profiles={}
    for layout in ("lf","crlf"):
        env={"GIT_CONFIG_COUNT":"2","GIT_CONFIG_KEY_0":"core.autocrlf","GIT_CONFIG_VALUE_0":"false",
            "GIT_CONFIG_KEY_1":"core.eol","GIT_CONFIG_VALUE_1":layout}
        original={k:os.environ.get(k) for k in env};os.environ.update(env)
        try:
            p=byteprofile(exporter.HERO);profiles[layout]=p
            need(p["lf"]>0 and (p["crlf"]==0 if layout=="lf" else p["crlf"]==p["lf"]),"Historical source layout not enforced")
            exporter.export(exporter.HERO,tmp/("old-"+layout+".json"),temp_root=tmp)
        finally:
            for k,v in original.items():
                if v is None:os.environ.pop(k,None)
                else:os.environ[k]=v
    save(tmp/"source-forms.json",profiles)
    print("Independently compiled same reviewed historical commit in two observed EF source layouts.")

def compute(tmp):
    need(not os.environ.get("GH_TOKEN") and not os.environ.get("DOCKER_CONTEXT") and not os.environ.get("DOCKER_HOST"),"Credentials or remote daemon not permitted")
    endpoint=subprocess.check_output(["docker","context","inspect","--format","{{.Endpoints.docker.Host}}"],text=True).strip()
    need(endpoint=="unix:///var/run/docker.sock","Need disposable local daemon")
    subprocess.run(["docker","pull","--platform=linux/amd64",RUNTIME],check=True)
    name="gf3-ef-proof-"+os.environ["GITHUB_RUN_ID"]+"-"+os.environ["GITHUB_RUN_ATTEMPT"]
    try:
        compiled=read_process_json(["docker","run","--name",name,"--rm","--pull","never","--platform=linux/amd64","--network","none","--read-only",
            "--cap-drop","ALL","--security-opt","no-new-privileges","--pids-limit","128","--memory","1g","--user","65534:65534",
            "--tmpfs","/tmp:rw,noexec,nosuid,nodev,size=32m","--mount","type=bind,src="+str(tmp/"compiled")+",dst=/app,readonly",
            "-e","ASPNETCORE_ENVIRONMENT=GfctlEvidenceLab","-e","DOTNET_ENVIRONMENT=GfctlEvidenceLab",RUNTIME,"dotnet","/app/WebApi.dll","--gfctl-v2-inspect-ef"])
    finally:subprocess.run(["docker","rm","-f",name],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    save(tmp/"candidate.json",compiled)

def neq(a,b,loc=()):
    if isinstance(a,list) and isinstance(b,list) and len(a)==len(b):
        for i,(x,y) in enumerate(zip(a,b)):yield from neq(x,y,(*loc,str(i)))
    elif isinstance(a,dict) and isinstance(b,dict) and set(a)==set(b):
        for k in sorted(a):yield from neq(a[k],b[k],(*loc,k))
    elif a!=b:yield loc,a,b

def classify_sql(x,y):
    # Diagnostic only. Do not feed transformed strings back into the validator.
    if not isinstance(x,str) or not isinstance(y,str) or x.replace("\r\n","\n")!=y or x==y:return "not-solely-CRLF-to-LF"
    state="";i=0
    while i<len(x):
        c=x[i];n=x[i+1:i+2]
        if c=="\r" and n=="\n":
            if state not in ("","line"):return "CRLF-inside-quoted-or-block-text"
            if state=="line":state=""
            i+=2;continue
        if state=="line":
            if c=="\n":state=""
        elif state=="block":
            if c=="*" and n=="/":state="";i+=1
        elif state:
            if c==state:
                if n==state and state!="]":i+=1
                else:state=""
        elif c in ("'",'"',chr(96),"["):state="]" if c=="[" else c
        elif c=="-" and n=="-":state="line";i+=1
        elif c=="/" and n=="*":state="block";i+=1
        i+=1
    return "only-SQL-separator-CRLF" if state in ("","line") else "unclosed-SQL-token"

def compare(tmp):
    old={k:json.loads((tmp/("old-"+k+".json")).read_bytes()) for k in ("lf","crlf")}
    candidate=json.loads((tmp/"candidate.json").read_bytes());p=json.loads((ROOT/"tools/gfctl/lab/fixtures/hero-history-v1.json").read_bytes())
    for d in [*old.values(),candidate]:m._catalog(d)
    need(all(set(d)-{"migrations"}==set(p["metadata"]) for d in [*old.values(),candidate]),"Incomplete metadata")
    def ids(d):return [[row["id"],h(row)] for row in d["migrations"]]
    cr,lf,ci=[ids(d) for d in [old["crlf"],old["lf"],candidate]]
    need(len(ci)==len(lf)==len(cr)==len(p["identities"])==90 and [r[0] for r in cr]==[r[0] for r in lf]==[r[0] for r in ci],"Changed identity inventory")
    diffs=[]
    for a,b in zip(old["crlf"]["migrations"],old["lf"]["migrations"]):
        changed=[{"field":".".join(k),"class":classify_sql(x,y)} for k,x,y in neq(a,b)]
        if changed:diffs.append({"id":a["id"],"fields":changed})
    result={"format":"gf3-linux-ef-portability-proof-1","nonRelease":True,"scope":"Native browser-publish assembly; not the Docker candidate bytes",
           "source":SOURCE,"sourceRun":RUN,"sourceJob":JOB,"sourceArtifact":ART,"sourceZipSHA":SHA,
           "webAssembly":digest(tmp/"compiled/WebApi.dll"),"dataAssembly":digest(tmp/"compiled/DataAccessLayer.dll"),
           "historicalGit":exporter.HERO,"migrationTree":git("rev-parse",exporter.HERO+":DataAccessLayer/Migrations"),
           "candidateSameMigrationTree":git("rev-parse",SOURCE+":DataAccessLayer/Migrations")==git("rev-parse",exporter.HERO+":DataAccessLayer/Migrations"),
           "historicalFixtureBlob":git("rev-parse",SOURCE+":tools/gfctl/lab/fixtures/hero-history-v1.json"),
           "sourceForms":json.loads((tmp/"source-forms.json").read_bytes()),"identities":90,"historicalCRLFMatchesOriginalGate":cr==p["identities"],
           "historicalLFMatchesCompiledCandidate":lf==ci,"historicalLFMatchesOriginalGate":lf==p["identities"],
           "metadataMatch":all({k:v for k,v in d.items() if k!="migrations"}==p["metadata"] for d in [*old.values(),candidate]),
           "changedRows":diffs,
           "linuxCandidateDifferences":[r[0] for r,t in zip(ci,lf) if r!=t],
           "allDifferencesPlainSqlOperationSeparators":bool(diffs) and all(f["field"].startswith("operations.") and f["field"].endswith(".Sql") and f["class"]=="only-SQL-separator-CRLF" for d in diffs for f in d["fields"])}
    save(tmp/"comparison.json",result)
    print(json.dumps({k:v for k,v in result.items() if k not in ("changedRows","sourceForms","migrationTree","historicalFixtureBlob","webAssembly","dataAssembly","linuxCandidateDifferences")}))
    print("Independently observed changed rows:",len(diffs),"different historical-vs-compiled Linux rows:",len(result["linuxCandidateDifferences"]))
    print("This result cannot qualify any release.")
if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__);cli.add_argument("verb",choices=("fetch","historic","compute","compare"));choice=cli.parse_args().verb
    {"fetch":fetch,"historic":historic,"compute":compute,"compare":compare}[choice](scope())
