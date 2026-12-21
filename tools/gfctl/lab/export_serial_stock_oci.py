#!/usr/bin/env python3
"""Exact-input R4 app fixture image export on a disposable standard GitHub runner. Registry publication is unsupported."""
from pathlib import Path
import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile

SHA_TREE=(
    ("baseline","864b7e52e410a47165103f9fb4256c3a7e7787ee","64c48421537cde2766366c90003cb731b78b6d9e"),
    ("first","e65a767ad7c58d983484375073a958bd944f6a93","894924dfd9877b652edcb4d47a052d1c8d16f721"),
    ("second","4967efe8d66d1e5d27022ff944c54cdd83cb47d1","d82520f07b2d977891ec9c4d3829b27cd952dfb2"),
    ("control","059cd0030a23e64272cb2af1235b8bfd46d2ab89","a9509b4bc8676d97af3702d6a70165866799a541"),
)
PINS={
    "buildkit":"docker.io/moby/buildkit@sha256:8733a13224e377fe2559853a728b8fe73f07aa810a159bfd8120b0e83750c483",
    "frontend":"docker.io/docker/dockerfile@sha256:5ced2b5924f16646d161345ccad27201d92ad077c3037ad9eff7b630528fbf12",
    "node:22-alpine":"docker.io/library/node@sha256:b68355f52e69a1401b0dfa53f8655f4fe906cf92729e6a5a4b25966de109c975",
    "mcr.microsoft.com/dotnet/sdk:10.0":"mcr.microsoft.com/dotnet/sdk@sha256:cfc63bfc6fbaab90db58e073df75f84b89b19fae78dcd685e4f4ab60a2de1e17",
    "mcr.microsoft.com/dotnet/aspnet:10.0":"mcr.microsoft.com/dotnet/aspnet@sha256:4244b023f263ba06f5bc03c57a18c7706b23113bd897ede5110ec30b3049625f",
}

def need(v, msg):
    if not v:raise ValueError(msg)

def git(*args):return subprocess.check_output(["git",*args])

def dag():
    control=os.environ["GITHUB_SHA"]
    need(git("rev-parse","HEAD").decode().strip()==control and git("rev-parse","HEAD^").decode().strip()==SHA_TREE[-1][1],"unreviewed or rerouted source")
    for x,(_,sha,tree) in enumerate(SHA_TREE):
        need(git("rev-parse",sha+"^{tree}").decode().strip()==tree,"fixed source tree mismatch")
        if x:need(git("rev-parse",sha+"^").decode().strip()==SHA_TREE[x-1][1],"foreign branch or release order")

def sha(p):
    with p.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()

def one(root,label,product,tree):
    source=root/(label+"-source");source.mkdir()
    top=["Dockerfile",".dockerignore","FrontEnd","BusinessLogicLayer","DataAccessLayer","GF3.WebApi"]
    with tarfile.open(fileobj=io.BytesIO(git("archive",product,"--",*top))) as t:
        for m in t:
            parts=Path(m.name).parts
            need(parts and parts[0] in top and not {".git","..","bin","obj","node_modules"}.intersection(parts) and
                 (m.isfile() or m.isdir()) and m.size<=96<<20,"unexpected app input")
            if m.isdir():continue
            p=source.joinpath(*parts);p.parent.mkdir(parents=True,exist_ok=True)
            with p.open("xb") as dst,t.extractfile(m) as inp:shutil.copyfileobj(inp,dst)
    need(sha(source/"Dockerfile")=="51613dd59443aa9dfe1f0c376e318380642ccbfd052bf8624e48354a228012bc","stock Dockerfile changed")
    out=root/(label+".checking");out.mkdir();archive=out/"application.oci.tar"
    args=["docker","buildx","build","--builder","gf3-r4-stock-serial","--progress","plain","--platform","linux/amd64"]
    for k in ("node:22-alpine","mcr.microsoft.com/dotnet/sdk:10.0","mcr.microsoft.com/dotnet/aspnet:10.0"):
        args+=["--build-context",k+"=docker-image://"+PINS[k]]
    run=os.environ["GITHUB_RUN_ID"];attempt=os.environ["GITHUB_RUN_ATTEMPT"]
    args+=["--build-arg","BUILDKIT_SYNTAX="+PINS["frontend"],"--build-arg",f"GF3_BUILD_ID=gh-lab-{run}-{attempt}-{product}",
           "--label","org.opencontainers.image.revision="+product,"--provenance=false","--sbom=false",
           "--tag","localhost:5000/gfctl-disposable:"+product,"--metadata-file",str(root/(label+"-build.json")),
           "--output","type=oci,dest="+str(archive)+",oci-mediatypes=true",str(source)]
    subprocess.run(args,check=True,timeout=2100)
    need(10<<20<archive.stat().st_size<650<<20 and shutil.disk_usage(root).free>3<<30,"unqualified artifact or disk limit")
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"pipeline"))
    from inspect_oci import inspect_archive
    q=inspect_archive(archive,product)
    with tarfile.open(archive,mode="r:") as t:
        idx=t.extractfile("index.json").read()
        man=json.load(t.extractfile("blobs/sha256/"+q["platform_digest"][7:]))
        cfg=json.load(t.extractfile("blobs/sha256/"+q["config_digest"][7:]))
        need(man["config"]["digest"]==q["config_digest"]!=q["platform_digest"] and cfg["config"]["Entrypoint"]==["dotnet","WebApi.dll"] and
             cfg["config"]["User"]=="app" and cfg["config"]["Labels"]["org.opencontainers.image.revision"]==product and
             len(man["layers"])==len(cfg["rootfs"]["diff_ids"])==q["layers"],"exact stock runtime identity differs")
    v=dict(qualification="Stock Dockerfile export only; not clean-guest import, canonical CI or release",workflow_sha=os.environ["GITHUB_SHA"],
           product_sha=product,product_tree=tree,run_id=run,attempt=attempt,archive_sha256=sha(archive),archive_bytes=archive.stat().st_size,
           index_json_sha256=hashlib.sha256(idx).hexdigest(),output=q,registry_publication=False,release_eligible=False)
    for n,j in (("oci.json",q),("producer.json",v)):
        with (out/n).open("x") as f:json.dump(j,f,sort_keys=True,indent=2);f.write("\n")
    (out/"SHA256SUMS").write_text("".join(sha(out/n)+"  "+n+"\n" for n in ("application.oci.tar","oci.json","producer.json")))
    out.rename(root/label)  # Only fully verified artifact directories can be picked up by retention steps.
    print("Fixed stock OCI exported and reread:",label,product,q["platform_digest"],flush=True)

if __name__=="__main__":
    need(os.environ.get("GITHUB_REPOSITORY")=="OlehProtsun/GF3" and os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and
         os.environ.get("GITHUB_REF")=="refs/heads/codex/gf3-r4-lab-release-oci-controls" and os.getuid()!=0 and not Path("/opt/gf").exists(),
         "only the isolated owner GitHub-hosted CI test branch")
    temp=Path(os.environ["RUNNER_TEMP"]);need(temp==Path("/home/runner/work/_temp") and shutil.disk_usage(temp).free>12_000_000_000,"insufficient hosted runner")
    dag();os.umask(0o077);root=temp/"gf3-r4-serial-oci";root.mkdir()
    subprocess.run(["docker","buildx","create","--name","gf3-r4-stock-serial","--driver","docker-container","--driver-opt","image="+PINS["buildkit"],"--use"],check=True)
    subprocess.run(["docker","buildx","inspect","--bootstrap"],check=True)
    for row in SHA_TREE:one(root,*row)
