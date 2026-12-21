"""Materialize only the contents of the exact reviewed, signed tool package."""
import hashlib
import io
import json
from pathlib import PurePosixPath
import re
import stat
import zipfile


class Refused(ValueError):
    pass


def need(ok,message):
    if not ok: raise Refused(message)


def sha(body):
    return hashlib.sha256(body).hexdigest()


def compact(doc):
    return json.dumps(doc,ensure_ascii=True,sort_keys=True,separators=(",",":"),allow_nan=False).encode()


def decode(data):
    def unique(pairs):
        d=dict(pairs)
        need(len(pairs)==len(d),"duplicate field")
        return d
    return json.loads(data,object_pairs_hook=unique)


def member(name):
    parts=PurePosixPath(name).parts
    need(name and len(name)<=245 and parts and "/".join(parts)==name and not name.startswith("/")
         and all(p not in {".",".."} and re.fullmatch(r"[a-zA-Z0-9._+@-]+",p) for p in parts),
         "unsafe package path")
    return name


def files(body,limit,count):
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        entries=z.infolist()
        need(len(entries)<=count and sum(i.file_size for i in entries)<=limit and not z.comment,
             "archive exceeds reviewed limits")
        out={};fold=set()
        for i in entries:
            if i.is_dir():
                member(i.filename.removesuffix("/"))
                continue
            n=member(i.filename)
            need(n.lower() not in fold and not i.flag_bits & 1 and
                 stat.S_IFMT(i.external_attr>>16) in (0,stat.S_IFREG) and i.file_size<=16*1024**2,
                 "unreviewed or duplicate archive member")
            out[n]=z.read(i);fold.add(n.lower())
        return out


def unpack(body):
    need(0<len(body)<=24*1024**2,"unsupported package size")
    outer=files(body,32*1024**2,300)
    manifest=decode(outer.pop("bundle.json"))
    need(set(manifest)=={"format","kind","source","core_wheel","hashes","bootstrap","production"}
         and manifest["format"]==1 and manifest["kind"]=="GF3-R4-OPERATOR-LAB"
         and manifest["production"] is False and re.fullmatch(r"[a-f0-9]{40}",manifest["source"])
         and manifest["hashes"]=={k:sha(b) for k,b in outer.items()},"package receipt or source differs")
    core=manifest["core_wheel"]
    need(re.fullmatch(r"gfctl-[0-9.]+-py3-none-any\.whl",core),"incorrect core wheel name")
    expected={core:sha(outer["wheels/"+core])}
    for l in outer["assets/requirements-tui.lock"].decode().splitlines():
        if not l.strip() or l.lstrip().startswith("#"):continue
        m=re.fullmatch(r"([a-zA-Z0-9._-]+)==([0-9.]+) --hash=sha256:([a-f0-9]{64})",l)
        need(m,"invalid locked dependency")
        n=re.sub(r"[-_.]+","_",m[1]).lower()+"-"+m[2]+"-py3-none-any.whl"
        need(n not in expected,"duplicate pinned dependency")
        expected[n]=m[3]
    actual={p[7:]:sha(b) for p,b in outer.items() if p.startswith("wheels/")}
    need(len(expected)==10 and actual==expected,"missing, extra or changed offline wheel")
    # Keep the complete signed wheel set and bootstrap tree for separately approved
    # installation on disposable nodes. None is interpreted by plan or tool placement.
    result={"gfctl":outer["assets/gfctl"],"client.py":outer["assets/client.py"],
            "share/run-verified":outer["assets/run-verified"],"share/README.uk.md":outer["assets/README.uk.md"]}
    for p,b in outer.items():
        if p.startswith(("deploy/bootstrap/","wheels/")):result[p]=b
    seen=set(result)
    for n in sorted(expected):
        for p,b in files(outer["wheels/"+n],24*1024**2,800).items():
            f="lib/"+p
            need(f.lower() not in seen and not (p.lower().endswith((".pth",".pyd",".so",".dll",".exe"))
                 or re.search(r"\.data/|(^|/)(__pycache__|sitecustomize\.py|usercustomize\.py)(/|$)",p,re.I)),
                 "unexpected startup code or file collision in pure wheels")
            result[f]=b;seen.add(f.lower())
    need("lib/gfctl/cli/__init__.py" in result and "lib/gfctl/tui/installed.py" in result
         and "lib/textual/__init__.py" in result and "deploy/bootstrap/controller.py" in result
         and len(result)<2200 and sum(map(len,result.values()))<=56*1024**2,
         "incomplete installed console, UI or controller")
    result["package.json"]=compact({"source":manifest["source"],"sha256":sha(body),"format":1,
                                    "profile":"disposable-v1-coexist","production":False})+b"\n"
    return manifest,result
