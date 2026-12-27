"""Build three exact SQLite/GF3 subjects in a disposable hosted VM. Nothing is published."""
import argparse, hashlib, io, json, os, re, shutil, subprocess as sp, tempfile, zipfile
from pathlib import Path

BASE = "1a8d5da3f2a1e874bba2a8e59232fee01cec880f"
FROZEN = "65ce1ad6c5b8ead42ca1fd8e53b3329f2e110d5f"
MIGRATIONS = "a9e55199cd6af8a3f0c021a7aa9deb6865433b1c"
FIXTURE_RUN, FIXTURE_ID, FIXTURE_SIZE = 51613364173,17778803467,879682
FIXTURE_DIGEST = "4dab7c683effca46844b5a90b4dae25210fd32c2a017c3bc3a2ceff954703c5c"
ASSET = "FrontEnd/public/gfctl-next-lab.txt"; ASSET_BYTES=b"Disposable next release: installed gfctl v2 daily deploy.\n"
REF="refs/heads/codex/gf3-ssh-only-native-lab-1227"
def need(ok,msg):
    if not ok: raise ValueError(msg)
def cmd(*args, capture=True, timeout=90, env=None, data=None):
    k=dict(input=data,timeout=timeout,check=True)
    if env is not None:k["env"]=env
    if capture:k["stdout"]=sp.PIPE
    return sp.run([str(x) for x in args],**k).stdout if capture else sp.run([str(x) for x in args],**k)
def git(tree,*args):return cmd("git","-c","safe.directory="+str(tree),"-c","core.hooksPath=/dev/null","-C",tree,*args).decode().rstrip("\n")
def digest(b):return hashlib.sha256(b).hexdigest()
def h(raw): return re.fullmatch(r"[a-f0-9]{40}",raw)
def guard_workdir_ok():
    # A stock unit sets WorkingDirectory before it evaluates ExecCondition. Only an empty-disposable
    # run may create this inert CWD; a checkout, unknown inode/marker, or production state is refused.
    import stat
    p=Path("/opt/gf")
    if not os.path.lexists(p):return True
    rid=os.environ.get("GITHUB_RUN_ID","")
    if not re.fullmatch(r"[1-9][0-9]{0,15}",rid):return False
    marker=p/".gfctl-first-lab-cwd"
    owner=Path("/var/lib/gfctl-first-lab-"+rid)/"LAB-ONLY.json"
    try:
        s=p.lstat();o=owner.lstat();a=marker.lstat()
        if not (stat.S_ISDIR(s.st_mode) and s.st_uid==0 and stat.S_IMODE(s.st_mode)==0o700 and
                list(p.iterdir())==[marker] and all(stat.S_ISREG(x.st_mode) and x.st_nlink==1 and x.st_uid==0 and
                stat.S_IMODE(x.st_mode)==0o600 and 0<x.st_size<1024 for x in (a,o))):return False
        raw=owner.read_bytes();doc=json.loads(raw)
        return (doc.get("kind")=="DISPOSABLE_UNAUTHORIZED_PRODUCTION/1" and doc.get("run")==rid and
                marker.read_bytes()==("inert-guard-cwd:"+rid+":"+digest(raw)+"\n").encode())
    except (OSError,ValueError,TypeError):return False

def check_host():
    need(os.environ.get("GITHUB_REPOSITORY")=="OlehProtsun/GF3" and os.environ.get("GITHUB_REF")==REF and
         os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and os.environ.get("GITHUB_EVENT_NAME")=="push" and
         os.uname().nodename not in ("gf-prod-01","gf-prod-01.local") and guard_workdir_ok() and
         not Path("/var/lib/gf3-deploy").exists() and not Path("/etc/gfctl").exists() and
         os.environ.get("DOCKER_HOST","unix:///var/run/docker.sock")=="unix:///var/run/docker.sock","not an uncommissioned hosted LAB runner")
    endpoint=json.loads(cmd("docker","context","inspect"))[0]["Endpoints"]["docker"]["Host"]
    need(endpoint=="unix:///var/run/docker.sock" and
         cmd("docker","info","--format","{{.DockerRootDir}}").strip()==b"/var/lib/docker","unexpected Docker daemon")
def fixture(archive,out):
    need(len(archive)==FIXTURE_SIZE and digest(archive)==FIXTURE_DIGEST,"wrong official synthetic fixture ZIP")
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        want={"employee-hero/prefixes/prefix-1.db":"SQLite.db",
              "employee-hero/communication-gifs/aabbccddeeff00112233445566778899.gif":"aabbccddeeff00112233445566778899.gif"}
        for k,v in want.items():
            items=[i for i in z.infolist() if i.filename==k];need(len(items)==1 and 0<items[0].file_size<12<<20,"missing or oversized synthetic member")
            raw=z.read(items[0]);(out/v).write_bytes(raw)
def make_child(repo,child):
    cmd("git","-c","safe.directory="+str(repo),"-C",repo,"worktree","add","--detach",child,"HEAD")
    a=child/ASSET;need(not a.exists(),"child asset already exists");a.write_bytes(ASSET_BYTES)
    cmd("git","-c","safe.directory="+str(child),"-c","core.hooksPath=/dev/null","-C",child,"add","--",ASSET)
    env={**os.environ,"GIT_AUTHOR_DATE":"2026-12-24T21:59:00Z","GIT_COMMITTER_DATE":"2026-12-24T21:59:00Z"}
    cmd("git","-c","safe.directory="+str(child),"-c","core.hooksPath=/dev/null","-C",child,"-c","user.name=GF3 Isolated LAB","-c","user.email=lab@example.invalid",
        "commit","--no-gpg-sign","-m","Exercise an ordinary asset-only successor in the isolated lab",env=env)
    revision=git(child,"rev-parse","HEAD")
    need(git(child,"diff","--name-status","HEAD^","HEAD")=="A\t"+ASSET and git(child,"rev-parse","HEAD^")==git(repo,"rev-parse","HEAD"),"wrong test-only next release")
    return revision
def image(name,repo,rev,out):
    # OCI archive provenance: both config and platform digest, executable image id and layers must agree.
    # No registry publication. docker buildx exporter + docker load keep default containerd OCI identities.
    archive=out/(name+".oci")
    tag="gf3-first-lab:"+name
    cmd("docker","buildx","build","--platform=linux/amd64","--provenance=false","--label","org.opencontainers.image.revision="+rev,
        "--build-arg","GF3_BUILD_ID="+rev,"-t",tag,"--output",f"type=oci,oci-mediatypes=true,dest={archive}",repo,capture=False,timeout=1500)
    import tarfile
    with tarfile.open(archive,mode="r") as t:
        def read(n,limit=1<<20):
            member=t.getmember(n);need(member.isfile() and 0<member.size<limit,"invalid OCI metadata");return t.extractfile(member).read()
        def blob(d):
            need(re.fullmatch("sha256:[a-f0-9]{64}",d),"bad OCI digest")
            b=read("blobs/sha256/"+d[7:],4<<20);need(digest(b)==d[7:],"wrong OCI blob");return json.loads(b)
        index=json.loads(read("index.json"))
        while True:
            ds=index["manifests"];need(len(ds)==1,"non-unique OCI subject")
            descriptor=ds[0];man=blob(descriptor["digest"])
            if "config" in man:break
            index=man
        platform=descriptor["digest"];conf=man["config"]["digest"];c=blob(conf)
        need(c["architecture"]=="amd64" and c["os"]=="linux" and c["config"]["Labels"]["org.opencontainers.image.revision"]==rev,"wrong actual OCI label")
    cmd("docker","load","--input",archive,timeout=180);inspect=None
    for target in (tag,platform,conf):
        r=sp.run(["docker","image","inspect",target],capture_output=True,timeout=20)
        if r.returncode==0:
            row=json.loads(r.stdout)[0]
            if row["Id"] in (platform,conf) and (row["Config"].get("Labels") or {}).get("org.opencontainers.image.revision")==rev:inspect=row;break
    need(inspect and inspect["RootFS"]["Layers"]==c["rootfs"]["diff_ids"] and inspect["Config"]["User"]=="app","imported OCI differs from source")
    return dict(revision=rev,tree=git(repo,"rev-parse","HEAD^{tree}"),image=inspect["Id"],config=conf,platform=platform,
                semantics="descriptor-platform-id" if inspect["Id"]==platform else "config-id-match",
                layers=digest(json.dumps(inspect["RootFS"]["Layers"],separators=(",",":")).encode()),archive_sha256=file_digest(archive))
def file_digest(p):
    d=hashlib.sha256()
    with open(p,"rb") as f:
        for chunk in iter(lambda:f.read(4<<20),b""):d.update(chunk)
    return d.hexdigest()
def old_catalog(old,source,w):
    # The OLD binary has no evidence CLI. Execute an out-of-process lab-only reader against
    # the exact /app DLLs from the actual old OCI, not against a rebuilt baseline project.
    work=w/"reader";work.mkdir(); binaries=work/"original";binaries.mkdir()
    ident=cmd("docker","create","--network","none","--entrypoint","/bin/true",old["image"]).decode().strip()
    try:cmd("docker","cp",ident+":/app/.",binaries,timeout=80)
    finally:cmd("docker","rm",ident)
    original=source.read_text();needle='DataAccessLayer.Models.DataBaseContext.Extensions.ConfigureSqlite(options, "Data Source=:memory:");'
    need(original.count(needle)==1,"unreviewed EF reader source");(work/"GfctlEfCatalog.cs").write_text(original.replace(needle,'options.UseSqlite("Data Source=:memory:");'))
    (work/"Program.cs").write_text("WebApi.Infrastructure.GfctlEfCatalog.WriteIsolatedCatalog();\n")
    refs=["DataAccessLayer","Microsoft.Data.Sqlite","Microsoft.EntityFrameworkCore","Microsoft.EntityFrameworkCore.Relational",
          "Microsoft.EntityFrameworkCore.Abstractions","Microsoft.EntityFrameworkCore.Sqlite"]
    xml=''.join(f'<Reference Include="{n}"><HintPath>original/{n}.dll</HintPath><Private>false</Private></Reference>' for n in refs)
    project='<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net10.0</TargetFramework><ImplicitUsings>enable</ImplicitUsings><Nullable>enable</Nullable><OutputType>Exe</OutputType><RestoreIgnoreFailedSources>true</RestoreIgnoreFailedSources></PropertyGroup><ItemGroup><Compile Remove="original/**/*.cs"/><FrameworkReference Include="Microsoft.AspNetCore.App"/>'+xml+'</ItemGroup></Project>'
    (work/"Reader.csproj").write_text(project);(work/"NuGet.Config").write_text('<configuration><packageSources><clear/></packageSources></configuration>')
    cmd("dotnet","build",work/"Reader.csproj","-p:NuGetAudit=false","-c","Release","-o",work/"result",capture=False,timeout=180)
    reader=work/"result/Reader.dll";reader.chmod(0o444)
    reading=cmd("docker","run","--rm","--pull","never","--network","none","--read-only","--cap-drop","ALL","--security-opt","no-new-privileges",
                "--tmpfs","/tmp:rw,noexec,nosuid,nodev,size=32m","--entrypoint","dotnet","--mount",f"type=bind,src={reader},dst=/app/Reader.dll,readonly",
                old["image"],"exec","--runtimeconfig","/app/WebApi.runtimeconfig.json","--depsfile","/app/WebApi.deps.json","/app/Reader.dll",timeout=120)
    return json.loads(reading),file_digest(binaries/"DataAccessLayer.dll")
def current_catalog_raw(image_id, socket=None):
    docker=("docker",) if socket is None else ("docker","--host","unix://"+str(socket))
    return cmd(*docker,"run","--rm","--pull","never","--network","none","--read-only","--cap-drop","ALL","--security-opt","no-new-privileges",
        "--tmpfs","/tmp:rw,noexec,nosuid,nodev,size=32m","-e","ASPNETCORE_ENVIRONMENT=GfctlEvidenceLab","-e","DOTNET_ENVIRONMENT=GfctlEvidenceLab",image_id,"--gfctl-v2-inspect-ef",timeout=120)
def current_catalog(image_id,socket=None):return json.loads(current_catalog_raw(image_id,socket))
# Immutable raw Git diff of final app-only projection. Test fixture bytes are not permissions.
ROSTER_SHA256="4e75712084ef2e613d0df3f4c5bf0f905e20268dd2bac709d039a9b5aaf56f64"
HERO_TEST="deploy/security/tests/rehearse_release.py"
HERO_ROW=":100644 100644 4a7a75eb30a05e681337ee8d4e56e98b78938f03 3a66ed9308ba6f3be9b0be586045feea6664da33 M"
def roster_args(target):return ("diff","--raw","--no-abbrev","--no-renames","--no-ext-diff","-z",BASE,target,"--")
def checked_roster(raw,*,reviewed=None,new_control=None):
    if reviewed is not None:
        # Recognize the original exact 13-path bridge and ONLY the newly installed TOOL's control blob.
        checked_roster(reviewed)
        key="deploy/security/gf3_same_host_control.py"
        a,b=reviewed.split("\0"),raw.split("\0")
        need(len(a)==len(b) and a.count(key)==b.count(key)==1 and b.index(key)==a.index(key),"invalid control delta")
        i=a.index(key)-1
        need(h(new_control) and re.fullmatch(r":000000 100644 0{40} [a-f0-9]{40} A",a[i]) and
             b[i]==":000000 100644 "+"0"*40+" "+new_control+" A" and a[:i]+a[i+1:]==b[:i]+b[i+1:],"unreviewed paths beside installed exact control")
        return {"paths":13,"raw_diff_sha256":digest(raw.encode("ascii")),"historical_ci_fixture":HERO_TEST,
                "reference_13_path_roster_sha256":ROSTER_SHA256,"installed_control_blob":new_control}

    parts=raw.split("\0")
    need(len(parts)==27 and parts[-1]=="","not exactly thirteen product paths")
    entries=list(zip(parts[:-1:2],parts[1::2],strict=True))
    need(len(set(p for _,p in entries))==13 and (HERO_ROW,HERO_TEST) in entries,"wrong historical CI-only fixture blob, mode or path")
    value=digest(raw.encode("ascii"));need(value==ROSTER_SHA256,"unexpected first-release product path, mode or Git blob")
    return {"paths":13,"raw_diff_sha256":value,"historical_ci_fixture":HERO_TEST,"historical_ci_blob":"3a66ed9308ba6f3be9b0be586045feea6664da33"}
def main():
    parser=argparse.ArgumentParser()
    for a in ("product","tool","old","out","fixture","target","tool-sha"):parser.add_argument("--"+a,required=True)
    a=parser.parse_args(); check_host()
    repo,tool,old,w=map(lambda x:Path(x).resolve(),(a.product,a.tool,a.old,a.out));w.mkdir(mode=0o700)
    for path,sha in ((old,BASE),(repo,a.target),(tool,a.tool_sha)):
        need(h(sha) and git(path,"rev-parse","HEAD")==sha and not git(path,"status","--porcelain"),"wrong/dirty fixed checkout")
    need(git(repo,"merge-base",BASE,a.target)==BASE and git(repo,"rev-parse",BASE+":DataAccessLayer/Migrations")==git(repo,"rev-parse","HEAD:DataAccessLayer/Migrations")==MIGRATIONS,"changed EF migration tree or ancestry")
    roster=checked_roster(git(repo,*roster_args(a.target)),reviewed=git(repo,*roster_args("566390e0ac3be1c75311c712b7a52234b904e24f")),
                         new_control=git(tool,"rev-parse","--verify",a.tool_sha+":deploy/security/gf3_same_host_control.py"))
    path="GF3.WebApi/Infrastructure/GfctlEfCatalog.cs";need(git(repo,"rev-parse",a.target+":"+path)==git(tool,"rev-parse",FROZEN+":"+path),"runtime catalog reader is not checkpoint code")
    fixture(Path(a.fixture).read_bytes(),w);child=w/"child-src";nxt=make_child(repo,child)
    from daily_native import exact_ordinary
    import ssh_migration as migration
    second=w/"child2-src";nxt2=migration.corrected(repo,nxt,second)
    exact_ordinary(child,a.target,nxt,"next")
    subjects={k:image(k,p,s,w) for k,p,s in (("v1",old,BASE),("v2",repo,a.target))}
    raw_v2=current_catalog_raw(subjects["v2"]["image"])
    (w/"catalog-v2.json").write_bytes(raw_v2)
    for slot,checkout,revision in (("next",child,nxt),("next2",second,nxt2)):
        subjects[slot]=image(slot,checkout,revision,w)
        (w/("catalog-"+slot+".json")).write_bytes(current_catalog_raw(subjects[slot]["image"]))
    legacy,dll_hash=old_catalog(subjects["v1"],repo/path,w)
    new=json.loads(raw_v2);after=json.loads((w/"catalog-next.json").read_bytes())
    corrected=json.loads((w/"catalog-next2.json").read_bytes())
    need({k:v for k,v in after.items() if k!="migrations"}=={k:v for k,v in corrected.items() if k!="migrations"} and
         corrected["migrations"][:-1]==after["migrations"] and corrected["migrations"][-1]["id"]==migration.MID,
         "corrected image must append exactly the reviewed nullable migration to unchanged compiled catalog")
    from compiled_contract import compare, h as catalog_digest
    candidates=(legacy,new,after)
    diagnostic={"status":"not-qualified","scope":"raw observations only","canonical_raw_sha256":[catalog_digest(v) for v in candidates],
                "row_counts":[len(v["migrations"]) for v in candidates],"runtime_seed":[v.get("hasRuntimeSeed") for v in candidates],
                "additional_ordinary_successor":{"compiled_sha256":catalog_digest(json.loads((w/"catalog-next2.json").read_bytes())), "prefix_matches_first_successor":True,"pending":[migration.MID]}}
    target_report=w/"ef-catalog-contract.json";target_report.write_text(json.dumps(diagnostic,sort_keys=True)+"\n")
    proof=compare(legacy,new,after,repo,tool,a.target)
    target_report.write_text(json.dumps({**diagnostic,"status":"qualified","proof":proof},sort_keys=True)+"\n")
    doc=dict(kind="GF3_FIRST_LAB_OCI/1",scope="isolated hosted VM; NOT release or production authorization",subjects=subjects,
             compiled_sha256=catalog_digest(new),legacy_compiled_sha256=catalog_digest(legacy),compiled_contract_sha256=file_digest(target_report),ids=[m["id"] for m in legacy["migrations"]],
             old_data_access_assembly_sha256=dll_hash,fixture_zip_sha256=FIXTURE_DIGEST,product_delta=roster)
    (w/"subjects.json").write_text(json.dumps(doc,sort_keys=True,indent=2)+"\n")
    print("Four actual GF3 subjects independently digest-checked at Docker import on one disposable clean site daemon; active/legacy/ordinary retain EF90, corrected candidate has exactly 91 with one tested nullable column. No publisher, remote registry or PROD2 qualification.")
if __name__=="__main__":main()
