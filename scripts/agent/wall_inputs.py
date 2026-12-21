"""Audit only immutable laboratory build and rehearsal dependencies, never deploy."""
from pathlib import Path
import re
import subprocess
from urllib.parse import unquote


def need(v, msg):
    if not v:raise ValueError(msg)


def expected_dockerfile_refs(text):
    """External FROMs and #syntax for the reviewed, literal Dockerfiles in this benchmark."""
    refs=set();stages=set()
    for line in text.splitlines():
        syntax=re.fullmatch(r"\s*#\s*syntax\s*=\s*(\S+)\s*",line,re.I)
        if syntax: refs.add(syntax[1]);continue
        if not re.match(r"^\s*FROM\s",line,re.I):continue
        m=re.fullmatch(r"\s*FROM\s+(\S+)(?:\s+AS\s+(\S+))?\s*",line,re.I)
        need(m and not m[1].startswith("--") and "$" not in m[1] and "@" not in m[1],
             "unsupported FROM; immutable input coverage unproven")
        if m[1].lower() not in stages:refs.add(m[1])
        if m[2]:stages.add(m[2].lower())
    need(refs,"No external Dockerfile dependencies")
    return refs


def docker_references(materials):
    refs={}
    for m in materials:
        uri=m["uri"];d=m["digest"]["sha256"]
        need(re.fullmatch(r"[a-f0-9]{64}",d),"Invalid digest")
        x=re.fullmatch(r"pkg:docker/([^@?]+)@([^?]+)(?:\?.*)?",uri)
        need(x,"Unexpected base material URI")
        name=unquote(x[1])
        for prefix in ("docker.io/library/", "index.docker.io/library/"):
            if name.startswith(prefix):name=name[len(prefix):]
        ref=name+":"+unquote(x[2])
        need(ref not in refs,"Duplicate Dockerfile dependency")
        refs[ref]=d
    return refs


def git_inputs(repo, images):
    out={}
    for image in images:
        git=["git","show",image["source"]+":Dockerfile"]
        df=subprocess.check_output(git,cwd=repo,text=True)
        requested=expected_dockerfile_refs(df)
        observed=docker_references(image["materials"])
        out[image["tag"]]={"requested":sorted(requested),"observed":observed,
                           "exactMatch":requested==set(observed)}
    return out


def stock_inputs(log):
    expected={"nginx:stable-alpine","mirror.gcr.io/library/python:3.12-alpine"}
    active=False;starts=0;pending=None;result={}
    for line in log.splitlines():
        _,_,b=line.partition(" ")
        if "##[group]Run docker pull nginx:stable-alpine" in b:
            starts+=1;active=True;continue
        if active and "##[group]Run " in b:active=False
        if active:
            d=re.fullmatch(r"Digest: (sha256:[a-f0-9]{64})",b)
            if d:
                need(pending is None,"Unmatched stock digest");pending=d[1]
            status=re.fullmatch(r"Status: (?:Downloaded newer image for|Image is up to date for) (\S+)",b)
            if status:
                tag=status[1]
                if tag=="docker.io/library/nginx:stable-alpine":tag="nginx:stable-alpine"
                need(tag in expected and pending and tag not in result,"Missing/ambiguous stock source")
                result[tag]=pending;pending=None
    need(starts==1 and not pending and set(result)==expected,"Missing exact pair of stock image pull receipts")
    return result


def job_stock(jobid):
    cmd=["gh","api","repos/OlehProtsun/GF3/actions/jobs/"+str(jobid)+"/logs"]
    if "--allow-escape-sequences" in subprocess.check_output(["gh","api","--help"],text=True):cmd.append("--allow-escape-sequences")
    return stock_inputs(subprocess.check_output(cmd,timeout=60).decode("utf-8-sig","replace"))
