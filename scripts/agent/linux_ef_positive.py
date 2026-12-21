"""Non-release: qualify the exact compiled fix on original Git blobs and both checkouts."""
import argparse
import copy
from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path,PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from zipfile import ZipFile

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"FrontEnd/scripts/ci-browser"),str(ROOT/"tools/gfctl"),str(ROOT/"scripts/agent")]
from archived_case import upload_match
from gfctl.core import migrations
from lab import export_historical_ef as historical
from lab import rehearse_ef_chains as chain
from lab.bounded_evidence import read_process_json
import release_fixtures
PRODUCT="cbf9bd53f9665fda028cbc1660e2314b34e2766c"
PARENT="bc8917b7909778cd112080f7c4a07aad3cf9a32a"
API="repos/OlehProtsun/GF3";RID=1086715477
BRANCH="codex/gf3-r4-ci-ef-build-proof"
RUN=50832733075;JOB=156883936213;ART=17452271414;SIZE=876173
ZIP="sha256:a564a0cbbeff6ab36734d4e4048d14d9c55d25d309406a21ce69c24c7c172ccd"
RUNTIME="mcr.microsoft.com/dotnet/aspnet@sha256:48d998547a4ababd526e52f9d11420393ca8671648025978813ec7f46feae8b4"
PARTS=("BusinessLogicLayer","DataAccessLayer","GF3.WebApi")
def need(v,msg):
    if not v:raise ValueError(msg)
def boot():
    e=os.environ
    need(e.get("GITHUB_REPOSITORY")=="OlehProtsun/GF3" and e.get("GITHUB_REPOSITORY_ID")==str(RID) and e.get("GITHUB_EVENT_NAME")=="push"
        and e.get("GITHUB_REF")=="refs/heads/"+BRANCH and e.get("RUNNER_OS")=="Linux" and e.get("RUNNER_ENVIRONMENT")=="github-hosted","Not the authorized proof route")
    need(git("rev-parse","HEAD").decode().strip()==e["GITHUB_SHA"] and git("merge-base","HEAD",PRODUCT).decode().strip()==PRODUCT,"Wrong proof source")
    for path in (*PARTS,"tools/gfctl/lab/rehearse_ef_chains.py","tools/gfctl/lab/export_historical_ef.py","tools/gfctl/lab/fixtures/hero-history-v1.json","tools/gfctl/gfctl/core/migrations.py"):
        need(git("rev-parse","HEAD:"+path)==git("rev-parse",PRODUCT+":"+path),"Proof branch changed qualified product bytes")
    for path in ("DataAccessLayer/Migrations","tools/gfctl/lab/fixtures/hero-history-v1.json","tools/gfctl/gfctl/core/migrations.py","deploy/security/tests/rehearse_release.py"):
        need(git("rev-parse",PARENT+":"+path)==git("rev-parse",PRODUCT+":"+path),"Original proof/gate inputs changed")
    return Path(e["RUNNER_TEMP"])/"gf3-ef-qualified"
def git(*args):
    return subprocess.check_output(["git",*args],cwd=ROOT)
def api(path):
    return json.loads(subprocess.check_output(["gh","api",API+path],timeout=45))
def h(b):
    return hashlib.sha256(b).hexdigest()
def save(p,v):
    with p.open("x",encoding="utf-8") as f:json.dump(v,f,sort_keys=True,indent=2);f.write("\n")
def parts(name):
    p=PurePosixPath(name)
    need(not p.is_absolute() and ".." not in p.parts and "\\" not in name and not any(":" in c for c in p.parts),"Unsafe name")
    return p
def fetch(tmp):
    tmp.mkdir(mode=0o700,exist_ok=False)
    r=api(f"/actions/runs/{RUN}/attempts/1");j=api(f"/actions/jobs/{JOB}");a=api(f"/actions/artifacts/{ART}")
    need(r["path"]==".github/workflows/ci.yml" and r["head_sha"]==PARENT and r["head_branch"]=="codex/gf3-r4-ci-wall-lab"
         and r["repository"]["id"]==r["head_repository"]["id"]==RID and r["run_attempt"]==1 and r["event"]=="workflow_dispatch","Wrong original parent")
    need(j["run_id"]==RUN and j["run_attempt"]==1 and j["head_sha"]==PARENT and j["name"]=="Synthetic release fixtures" and j["conclusion"]=="success","Unsuccessful original producer")
    need(a["name"]=="gf3-reviewed-prod2-baseline-1" and a["id"]==ART and not a["expired"] and a["size_in_bytes"]==SIZE and a["digest"]==ZIP
         and a["workflow_run"]["id"]==RUN and a["workflow_run"]["head_sha"]==PARENT and a["workflow_run"]["repository_id"]==a["workflow_run"]["head_repository_id"]==RID,"Wrong original fixture ZIP")
    cmd=["gh","api",API+f"/actions/jobs/{JOB}/logs"]
    if "--allow-escape-sequences" in subprocess.check_output(["gh","api","--help"],text=True):cmd.append("--allow-escape-sequences")
    upload_match(subprocess.check_output(cmd,timeout=60).decode("utf-8-sig","replace"),a)
    b=subprocess.check_output(["gh","api",API+f"/actions/artifacts/{ART}/zip"],timeout=120)
    need(len(b)==SIZE and "sha256:"+h(b)==ZIP,"Original fixture upload bytes differ")
    repo=tmp/"fixture";repo.mkdir()
    with ZipFile(io.BytesIO(b)) as z:
        ns=z.infolist();need(len(ns)==len({i.filename for i in ns})==41,"Unexpected fixture member count")
        for i in ns:
            name=parts(i.filename);need(not i.is_dir() and stat.S_IFMT(i.external_attr>>16) in (0,stat.S_IFREG) and i.file_size<8<<20,"Unexpected fixture member")
            out=repo/name;out.parent.mkdir(parents=True,exist_ok=True)
            with out.open("xb") as f:f.write(z.read(i))
    manifest=json.loads((repo/"ci-fixtures.json").read_bytes())
    # Inspect as the source run, never misrepresent this separate comparison as a same-attempt release.
    origin=(PARENT,str(RUN),"1");keys=("GITHUB_SHA","GITHUB_RUN_ID","GITHUB_RUN_ATTEMPT");saved={k:os.environ[k] for k in keys}
    try:
        os.environ.update(dict(zip(keys,origin)));release_fixtures.check(repo,seal=False)
    finally:os.environ.update(saved)
    need(len(manifest["files"])==40,"Missing original test data");print("Verified exact 40-file independent historical fixture.")
def raw_git(work):
    raw=git("ls-tree","-r","-z",PRODUCT,"--",*PARTS);files=[]
    for rec in raw.split(b"\0"):
        if not rec:continue
        info,n=rec.split(b"\t",1);mode,kind,oid=info.decode().split();p=parts(n.decode())
        need(kind=="blob" and mode in ("100644","100755") and p.parts[0] in PARTS,"Nonregular raw blob")
        files.append((oid,p))
    need(0<len(files)<12000,"Unbounded source")
    ids=sorted({oid for oid,_ in files});stream=io.BytesIO(subprocess.check_output(["git","cat-file","--batch"],cwd=ROOT,input=("".join(sha+"\n" for sha in ids)).encode()))
    blobs={}
    for expected in ids:
        returned,kind,size=stream.readline().decode().strip().split();size=int(size)
        need(returned==expected and kind=="blob" and 0<=size<32<<20,"Wrong object header")
        data=stream.read(size);need(len(data)==size and stream.read(1)==b"\n" and hashlib.sha1(b"blob "+str(size).encode()+b"\0"+data).hexdigest()==expected,"Raw Git object length/identity mismatch")
        blobs[expected]=data
    need(not stream.read(1),"Unexpected raw Git bytes")
    for oid,p in files:
        dest=work/p;dest.parent.mkdir(parents=True,exist_ok=True)
        with dest.open("xb") as f:f.write(blobs[oid])
    return len(files)
def checkout(work,layout):
    archive=git("-c","core.autocrlf=false","-c","core.eol="+layout,"archive","--format=zip",PRODUCT,*PARTS);count=0
    with ZipFile(io.BytesIO(archive)) as z:
        entries=z.infolist();need(len(entries)==len({i.filename for i in entries})<12000,"Unexpected source ZIP")
        for i in entries:
            p=parts(i.filename);need(p.parts[0] in PARTS,"Unexpected source")
            if i.is_dir():continue
            need(stat.S_IFMT(i.external_attr>>16) in (0,stat.S_IFREG) and i.file_size<32<<20,"Nonregular source")
            dest=work/p;dest.parent.mkdir(parents=True,exist_ok=True)
            with dest.open("xb") as f:f.write(z.read(i));count+=1
    return count
def no_credentials():
    need(not os.environ.get("GH_TOKEN") and not os.environ.get("DOCKER_CONTEXT") and not os.environ.get("DOCKER_HOST"),"Credentials/remote daemon prohibited")
    need(subprocess.check_output(["docker","context","inspect","--format","{{.Endpoints.docker.Host}}"],text=True).strip()=="unix:///var/run/docker.sock","Need disposable local daemon")
def run(work,cmd,timeout):
    subprocess.run(cmd,cwd=work,timeout=timeout,check=True)
def path_control(tmp):
    # Reproduce the original Unix path discrepancy (the exact failing product, no SQL execution).
    from lab.check_legacy_compiler_inputs import PROJECT,TARGET
    bad="0afb5d417070a7352e3fdc4662e777c3cd25c349"
    with tempfile.TemporaryDirectory(dir=tmp,prefix="old-msbuild-check-") as t:
        work=Path(t);mig=work/"Migrations";mig.mkdir();(work/"Probe.csproj").write_text(PROJECT,encoding="utf-8")
        original=git("show",bad+":DataAccessLayer/"+TARGET);(work/TARGET).write_bytes(original)
        for e in ET.fromstring(original).findall("ItemGroup/_Gf3EnrolledSqlSource"):
            name=e.get("Include");(mig/name).write_bytes(git("show",historical.HERO+":DataAccessLayer/Migrations/"+name))
        recorded=work/"items.txt"
        run(work,["dotnet","msbuild","Probe.csproj","-nologo","-nr:false","-m:1","-v:q","-t:Capture","-p:ProbeOut="+str(recorded)],90)
        missing=[Path(x) for x in recorded.read_text(encoding="utf-8-sig").splitlines() if not Path(x).exists()]
        pairs=[]
        for expected in missing:
            physical=[x for x in work.rglob(expected.name) if x.parent!=mig]
            need(len(physical)==1,"No distinct original physical output")
            actual=str(physical[0].relative_to(work));want=str(expected.relative_to(work))
            need(chr(92) in actual and actual.replace(chr(92),"/")==want,"Different cause than the original Unix separator issue")
            pairs.append({"declared":want,"physical":actual})
        need(len(pairs)==12,"Did not reproduce all original stock Unix path mismatches")
        save(tmp/"original-path-negative.json",{"oldProduct":bad,"missing":len(pairs),"example":pairs[0]})
        print("Reproduced original native Linux path mismatch for precisely twelve compiler items.")
def snapshots(tmp):
    no_credentials();run(ROOT,["docker","pull","--platform=linux/amd64",RUNTIME],180)
    pin=json.loads((ROOT/"tools/gfctl/lab/fixtures/hero-history-v1.json").read_bytes())
    cache=str(Path(os.environ.get("NUGET_PACKAGES",str(Path.home()/".nuget/packages"))).resolve(strict=True))
    entries=ET.parse(ROOT/"DataAccessLayer/Gf3LegacyMigrationSources.targets").findall("ItemGroup/_Gf3EnrolledSqlSource")
    need(len(entries)==12,"Not twelve enrolled source objects")
    rows={}
    for layout in ("raw-git","lf","crlf"):
        with tempfile.TemporaryDirectory(dir=tmp,prefix="compiled-"+layout+"-") as directory:
            work=Path(directory);count=raw_git(work) if layout=="raw-git" else checkout(work,layout)
            sources={e.get("Include"):(work/"DataAccessLayer/Migrations"/e.get("Include")).read_bytes() for e in entries}
            for e in entries:
                b=sources[e.get("Include")];lf=b.replace(b"\r\n",b"\n");need(h(lf)==e.get("GitBytesSha256") and (b==lf if layout!="crlf" else b==lf.replace(b"\n",b"\r\n")),"Input representation differs")
            csproj="GF3.WebApi/WebApi.csproj";publish=work/"compiled-application"
            run(work,["dotnet","restore",csproj,"--source",cache,"-p:NuGetAudit=false","-v:q"],300)
            run(work,["dotnet","publish",csproj,"--no-restore","-c","Release","-p:SkipFrontendBuild=true","-p:UseAppHost=false","-o",str(publish),"-v:q"],480)
            root=work/"DataAccessLayer/obj/Release/net10.0/gf3-enrolled-migrations"
            need({x.name for x in root.iterdir()}==set(sources),"Qualified compiler file roster differs")
            for n,b in sources.items():
                need((root/n).read_bytes()==b.replace(b"\r\n",b"\n").replace(b"\n",b"\r\n") and (work/"DataAccessLayer/Migrations"/n).read_bytes()==b,"Compiler copy/original changed")
            name="gf3-ef-qualification-"+os.environ["GITHUB_RUN_ID"]+"-"+layout
            try:
                c=read_process_json(["docker","run","--name",name,"--rm","--pull","never","--platform=linux/amd64","--network","none","--read-only","--cap-drop","ALL",
                        "--security-opt","no-new-privileges","--pids-limit","128","--memory","1g","--user","65534:65534","--tmpfs","/tmp:rw,noexec,nosuid,nodev,size=32m",
                        "--mount","type=bind,src="+str(publish)+",dst=/app,readonly","-e","ASPNETCORE_ENVIRONMENT=GfctlEvidenceLab","-e","DOTNET_ENVIRONMENT=GfctlEvidenceLab",
                        RUNTIME,"dotnet","/app/WebApi.dll","--gfctl-v2-inspect-ef"])
            finally:subprocess.run(["docker","rm","-f",name],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            need(migrations.pinned_prefix(c,pin)==c and len(c["migrations"])==90,"Original exact 90-row gate failed")
            wrong=copy.deepcopy(c);changed=False
            for r in wrong["migrations"]:
                for op in r["operations"]:
                    if op.get("kind")=="SqlOperation":
                        op["Sql"]+=" ";changed=True;break
                if changed:break
            need(changed,"Need a real SQL operation")
            try:migrations.pinned_prefix(wrong,pin)
            except migrations.Blocked:pass
            else:raise ValueError("Changed compiled operation incorrectly accepted")
            rows[layout]={"sourceFiles":count,"historicForm":layout,"compiledRows":90,"catalogSHA":migrations._hash(c),
                 "unknownSQLDifferenceRejected":True,"dalAssemblySHA":h((publish/"DataAccessLayer.dll").read_bytes())}
            print(layout,rows[layout],flush=True)
    need(len(set(v["catalogSHA"] for v in rows.values()))==1 and len(set(v["sourceFiles"] for v in rows.values()))==1,"Compiled catalogs/file count across layouts differ")
    save(tmp/"three.json",rows)
def warm_chain(tmp):
    # Restore the *generated executable graph*, not just its referenced Web API.
    # The real rehearsal below still restores from the local offline cache only.
    from xml.sax.saxutils import escape
    no_credentials()
    with tempfile.TemporaryDirectory(dir=tmp,prefix="warm-actual-ef-graph-") as t:
        w=Path(t);ref=escape(str(ROOT/"GF3.WebApi/WebApi.csproj"))
        (w/"GfctlGeneratedLab.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
             '<TargetFramework>net10.0</TargetFramework><ImplicitUsings>enable</ImplicitUsings>'
             '<Nullable>enable</Nullable><OutputType>Exe</OutputType></PropertyGroup><ItemGroup>'
             '<ProjectReference Include="'+ref+'" /></ItemGroup></Project>',encoding="utf-8")
        run(w,["dotnet","restore","--artifacts-path",str(w/"isolated-artifacts"),"--source","https://api.nuget.org/v3/index.json","-p:NuGetAudit=false","-v:q"],300)
        graphs=[json.loads(path.read_bytes()) for path in (w/"isolated-artifacts").rglob("project.assets.json")]
        owned=[d for d in graphs if d.get("project",{}).get("restore",{}).get("projectName")=="GfctlGeneratedLab"]
        need(len(owned)==1,"Exact generated executable restore graph not found")
        d=owned[0];sources=d["project"]["restore"]["sources"]
        need(set(sources)=={"https://api.nuget.org/v3/index.json"},"Qualification package source differs")
        found=[(name,dep) for name,dep in d["libraries"].items() if name.split("/")[0].lower()=="microsoft.extensions.fileproviders.physical"]
        need(len(found)==1 and found[0][1].get("type")=="package" and found[0][1].get("sha512"),"Missing exact official synthetic dependency")
        save(tmp/"generated-graph-source.json",{"source":next(iter(sources)),"package":found[0][0],"sha512":found[0][1]["sha512"],"localOnlyDuringRealRehearsal":True})
        print("Warmed exact synthetic runtime graph:",found[0][0])
def dynamic(tmp):
    no_credentials()
    e={"GIT_CONFIG_COUNT":"2","GIT_CONFIG_KEY_0":"core.autocrlf","GIT_CONFIG_VALUE_0":"false","GIT_CONFIG_KEY_1":"core.eol","GIT_CONFIG_VALUE_1":"crlf"}
    saved={k:os.environ.get(k) for k in e};os.environ.update(e)
    try:
        historical.export(historical.BASE,tmp/"old89.json",temp_root=tmp);historical.export(historical.HERO,tmp/"old90.json",temp_root=tmp)
    finally:
        for k,v in saved.items():
            if v is None:os.environ.pop(k,None)
            else:os.environ[k]=v
    buf=io.StringIO()
    with redirect_stdout(buf):chain.run(tmp/"fixture/employee-hero",tmp/"old89.json",tmp/"old90.json",tmp)
    out=[json.loads(line) for line in buf.getvalue().splitlines() if line.startswith("{")]
    need([(r["from"],r["to"]) for r in out]==[(89,90),(90,91),(91,92),(89,92),(92,102),(102,152),(90,190),(190,190)] and
         all(r["pending"]==r["to"]-r["from"] and r["checkedTables"]>0 and r["productionAuthorized"]==False for r in out),"Incomplete actual SQLite rehearsals")
    final={"scope":"Isolated compiler and real synthetic EF comparisons only; not release authorization","product":PRODUCT,"parent":PARENT,
      "threeActualCatalogs":json.loads((tmp/"three.json").read_bytes()),"originalUnixPathCounterexample":json.loads((tmp/"original-path-negative.json").read_bytes()),"authenticSourceArtifact":ART,"syntheticFixtureArchive":ZIP,
      "originalHistoricalBase":historical.BASE,"originalHistoricalHero":historical.HERO,"realSyntheticEF":out,"historyPinsUnchanged":True,
      "originalValidatorUnchanged":True,"generatedGraphSource":json.loads((tmp/"generated-graph-source.json").read_bytes()),"normalizationOfOtherMigrations":False,"productionAuthorized":False}
    save(tmp/"qualification.json",final);print("Actual 89Ã¢â€ â€™90, 90Ã¢â€ â€™91, 91Ã¢â€ â€™92, 89Ã¢â€ â€™92, 92Ã¢â€ â€™102, 102Ã¢â€ â€™152, 90Ã¢â€ â€™190 and no-op 190Ã¢â€ â€™190 databases and media verified. Non-release.")
if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__);cli.add_argument("verb",choices=("fetch","path-control","snapshots","warm-chain","dynamic"));a=cli.parse_args();{"fetch":fetch,"path-control":path_control,"snapshots":snapshots,"warm-chain":warm_chain,"dynamic":dynamic}[a.verb](boot())
