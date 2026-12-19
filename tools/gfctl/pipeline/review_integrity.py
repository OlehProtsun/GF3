"""Independent, local-only integrity and custody checks for a GFCTL final-review ZIP."""
from __future__ import annotations

import argparse
import ast
import hashlib
from html.parser import HTMLParser
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import re
import stat
import subprocess
import tempfile
from urllib.parse import unquote, urlsplit
import zipfile

BASE = "610ba19eab2b342cd24775ee5290d70e1a39be00"
PREVIOUS = "697d3e552b08aa14248ac4fd2ffd0d03af10191e"
OLD_ZIP_SHA = "234b6955d813fadb4e40d6d257fc200bd2caf3bf92c791387dc3f25a7e2f3430"
DOC = "docs/operations/gfctl-v2/"
FINAL_DOC = DOC + "final-integration/"
REPLAY_SCRIPT = "tools/gfctl/pipeline/replay_python.py"
SHA = re.compile(r"[a-f0-9]{40}\Z")
MODES = {"100644","100755"}
TOP = {"README.md", "MANIFEST.json", "changes.patch", "since-previous-review.patch", "tested-to-final.patch",
       "VERIFY.py", "custody/revisions.json","custody/git-log.txt","custody/replay-inventory.json",
       "custody/python-replay.json"}
PATCHES = {"changes.patch":"full", "since-previous-review.patch":"previous", "tested-to-final.patch":"tested"}
EXACT = {"DataAccessLayer/Models/DataBaseContext/Extensions.cs","GF3.Tests/DatabaseMigrationStartupTests.cs",
         "GF3.Tests/EmployeeHeroThemeTests.cs","GF3.Tests/GfctlV2MigrationTests.cs",
         "GF3.WebApi/Infrastructure/DatabaseMigrationStartup.cs","GF3.WebApi/Infrastructure/GfctlEfCatalog.cs",
         "GF3.WebApi/Infrastructure/GfctlV2Startup.cs","GF3.WebApi/Program.cs",
         "deploy/security/tests/rehearse_release.py",
         "deploy/security/tests/gfctl_v2_mode_probe.py","deploy/security/tests/real_image_rollback.py",
         "deploy/bootstrap/roles/gfctl_installed/files/gfctl-installed",
         "deploy/bootstrap/roles/gfctl_installed/files/gfctl-lab-tmpfiles.conf",
         "deploy/bootstrap/roles/gfctl_installed/files/gfctl-lab.rules",
         "deploy/bootstrap/roles/gfctl_installed/files/private-nginx.conf",
         "scripts/agent/check.py","scripts/agent/profiles.py",
         "scripts/agent/test_profiles.py",".github/workflows/ci.yml"}
EXTERNAL_DEPS = {".github/workflows/ci.yml","deploy/security/gf3_maintenance.py"}
EXT = {".py",".cs",".json",".md",".toml",".lock",".yaml",".yml",".template",".example",
       ".service",".socket",".j2",".timer",".target",".sh",".ps1"}
DIR = ("tools/gfctl/","deploy/bootstrap/", DOC)
RESERVED = {"aux","con","nul","prn",*(f"com{i}" for i in range(1,10)),*(f"lpt{i}" for i in range(1,10))}
INVALID_DIRS = {".git",".ssh","node_modules","__pycache__","credentials","secrets","bin","obj","venv",".venv"}
SECRET = re.compile(rb"-----BEGIN [A-Z ]{0,32}PRIVATE KEY(?: BLOCK)?-----|"
                    rb"(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|AKIA[A-Z0-9]{16})")
SIZE_LIMIT, TOTAL_LIMIT, ENTRY_LIMIT = 12 << 20, 64 << 20, 1600
MARKER = re.compile(rb"(?m)^(?:GIT binary patch|Binary files .* differ)\r?$")
CSS_URL = re.compile(r"url\(\s*['" + '"' + r"]?([^)'\" \n]+)", re.I)
MD_LINK = re.compile(r"\[[^]\n]*\]\(\s*<?([^ \n)>]+)>?(?:\s+[^)\n]+)?\)")
RENDER = re.compile(r"gallery/(?:120x36|80x24)-[a-z][a-z0-9-]{0,80}\.(?:svg|txt)\Z")


def need(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def obj(data):
    def pairs(xs):
        val = dict(xs)
        need(len(val) == len(xs), "duplicate JSON key")
        return val
    return json.loads(data, object_pairs_hook=pairs)


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()


def clean_path(name):
    need(isinstance(name,str) and 0 < len(name) <= 235 and not name.startswith("/") and
         re.fullmatch(r"[a-zA-Z0-9._@/+ -]+",name) is not None, "unsafe path")
    for p in name.split("/"):
        lower = p.lower()
        need(p not in ("",".","..") and not p.endswith(("."," ")) and
             lower.split(".")[0] not in RESERVED and lower not in INVALID_DIRS and
             not lower.startswith(".env"), "unsafe path component")
    return name


def allowed_source(name):
    clean_path(name)
    return name in EXACT or (name.startswith(DIR) and PurePosixPath(name).suffix in EXT)


def allowed_replay(name):
    return (name in EXTERNAL_DEPS or
            (allowed_source(name) and not name.startswith((DOC, "tools/gfctl/docs/", "scripts/agent/"))))


def content_ok(name, data):
    need(len(data) <= SIZE_LIMIT and b"\0" not in data and not SECRET.search(data),
         f"binary/oversized/sensitive entry: {name}")
    data.decode("utf-8-sig")
    if name in PATCHES:
        need(not MARKER.search(data), "binary patch is outside review scope")


def classify(name):
    clean_path(name)
    if name in TOP or name in {"gallery/index.html","gallery/demo.html","gallery/index.json","gallery/revision.json",
                               "gallery/overview.svg","gallery/README.txt"} or RENDER.fullmatch(name):
        return
    for prefix, allow in (("source/",allowed_source),("custody/final-only/",allowed_source),("replay/",allowed_replay)):
        if name.startswith(prefix) and allow(name[len(prefix):]):
            return
    raise ValueError(f"unapproved archive member: {name}")


def git_env():
    e = {k:v for k,v in os.environ.items() if not k.upper().startswith("GIT_")}
    e.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
             GIT_OPTIONAL_LOCKS="0", GIT_ALLOW_PROTOCOL="file", GIT_LFS_SKIP_SMUDGE="1")
    return e


def git(root, args, data=None, env=None):
    cmd = ["git", "-c", "core.autocrlf=false", "-c", "core.quotepath=false", "-c","color.ui=false",
           "-c","core.hooksPath=" + os.devnull, "-C", str(root), *args]
    p = subprocess.run(cmd, input=data, capture_output=True, env=git_env() if env is None else env, timeout=100)
    if p.returncode:
        # Never reproduce user data, machine paths or raw logs in packaged evidence.
        raise ValueError(f"local git {args[0]} failed ({p.returncode}): {p.stderr.decode(errors='replace')[:250]}")
    return p.stdout


def blob_id(data):
    header = f"blob {len(data)}\0".encode()
    return hashlib.sha1(header + data).hexdigest()  # Git object identity, not authentication.


class LinkReader(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []

    def handle_starttag(self, name, attrs):
        need(name not in {"script","iframe","frame","object","embed","base","foreignobject","form"},
             "active offline gallery content")
        for key, value in attrs:
            need(not key.startswith("on") and key not in {"srcdoc","srcset","action","http-equiv"}, "active gallery attribute")
            if key in {"href","src","xlink:href"} and value:
                self.links.append(value)


def check_links(files):
    for name, data in files.items():
        gallery = name.startswith("gallery/") and name.endswith((".html",".svg"))
        markdown = name == "README.md" or (name.startswith(("source/", "replay/")) and name.endswith(".md"))
        if not (gallery or markdown):
            continue
        doc = data.decode("utf-8-sig")
        if gallery:
            p = LinkReader()
            p.feed(doc)
            need(not re.search(r"@import\b|<!ENTITY\b|<\?xml-stylesheet",doc,re.I), "active gallery stylesheet/entity")
            links = p.links + CSS_URL.findall(doc)
        else:
            # A documentation code example is not a link in the rendered document.
            text = re.sub(r"(?ms)^(\x60{3,}|~{3,})[^\n]*\n.*?^\1[ \t]*$", "", doc)
            links = MD_LINK.findall(text)
        for link in links:
            parsed = urlsplit(link)
            if not gallery and parsed.scheme.lower() in {"http","https","mailto"}:
                continue
            need(not parsed.scheme and not parsed.netloc and not parsed.query, f"nonlocal asset: {name}")
            rel = unquote(parsed.path)
            need(not rel.startswith(("/","\\")) and "\\" not in rel and ":" not in rel, f"invalid local link: {name}")
            if rel:
                dest = posixpath.normpath(posixpath.join(posixpath.dirname(name),rel))
                need(dest in files, f"unresolved local link: {name} -> {rel}")


def operator_commands(source):
    """Read the actual public command vocabulary as data, never import packaged code."""
    assignments = {}
    for node in ast.parse(source.decode("utf-8-sig")).body:
        if isinstance(node,ast.Assign) and len(node.targets)==1 and isinstance(node.targets[0],ast.Name):
            key = node.targets[0].id
            if key in {"GROUPS","SINGLES"}:
                need(key not in assignments, "duplicate CLI command declaration")
                assignments[key] = ast.literal_eval(node.value)
    groups,singles = assignments.get("GROUPS"),assignments.get("SINGLES")
    need(isinstance(groups,dict) and isinstance(singles,(set,list,tuple)) and bool(groups) and bool(singles),
         "cannot certify operator coverage; review changed CLI declaration")
    keys = set(singles)
    for group,commands in groups.items():
        need(isinstance(commands,str) and bool(commands.split()),"invalid CLI command group")
        keys.update(f"{group} {sub}" for sub in commands.split())
    need(all(isinstance(x,str) and re.fullmatch(r"[a-z][a-z0-9-]*(?: [a-z][a-z0-9-]*)?",x) for x in keys),
         "invalid CLI command")
    return keys


def matrix_skeleton(source):
    row = {"status":"NOT_RUN","detail":"Not verified on the candidate. Replace with exact scope and outcome.","evidence":[]}
    groups = {"packages":("",10),"findings":("F",10),"requirements":("R",9),"tests":("T",15),"demos":("D",5)}
    table = {k:{f"{prefix}{i:02}":dict(row) for i in range(1,n+1)} for k,(prefix,n) in groups.items()}
    table["commands"] = {key:{**row,"mode":"NOT_RUN","source":"No candidate observation",
                            "executor":"Not executed","observation":"Not measured"} for key in sorted(operator_commands(source))}
    return table


def validate_matrix(files):
    matrix = obj(files["source/" + FINAL_DOC + "matrix.json"])
    defs = {"packages":("",10),"findings":("F",10),"requirements":("R",9),"tests":("T",15),"demos":("D",5)}
    allowed = {"PASS","PARTIAL","BLOCKED","NOT_RUN","FAIL","SKIP"}
    for group in (*defs, "commands"):
        mp = matrix.get(group)
        need(isinstance(mp,dict) and bool(mp), f"missing matrix group: {group}")
        if group in defs:
            prefix,n = defs[group]
            need(set(mp) == {f"{prefix}{i:02}" for i in range(1,n+1)}, f"incomplete matrix: {group}")
        for key,row in mp.items():
            need(isinstance(key,str) and isinstance(row,dict) and row.get("status") in allowed and
                 isinstance(row.get("detail"),str) and bool(row["detail"].strip()), f"invalid matrix row: {key}")
            refs = row.get("evidence")
            need(isinstance(refs,list) and all(isinstance(s,str) and s.startswith(DOC) and
                 "source/"+s in files for s in refs), f"missing local evidence: {key}")
            need(row["status"] != "PASS" or bool(refs), f"PASS without evidence: {key}")
            if group == "commands":
                for field in ("mode","source","executor","observation"):
                    need(isinstance(row.get(field),str) and bool(row[field].strip()), f"missing {field}: {key}")
                mode = row["mode"].casefold().replace("-","_").replace(" ","_")
                if row["status"]=="PASS" and mode in {"installed","installed_mutation","installed_change","installed_read","installed_service"}:
                    need(any(s.endswith(".json") and s != FINAL_DOC+"matrix.json" for s in refs) and
                         row["observation"].strip().casefold() not in {"none","unknown","not run","not measured"},
                         f"installed PASS requires machine evidence and an independent observation: {key}")
    claimed={row.get("command",name) for name,row in matrix["commands"].items()}
    expected=operator_commands(files["replay/tools/gfctl/gfctl/cli/__init__.py"])
    need(expected == claimed, "operator command mismatch: missing=" + repr(sorted(expected-claimed)) +
         "; unexpected=" + repr(sorted(claimed-expected)))


def read_zip(path):
    need(path.is_file() and path.stat().st_size <= TOTAL_LIMIT, "ZIP missing/oversized")
    with zipfile.ZipFile(path) as z:
        members = z.infolist()
        need(0 < len(members) <= ENTRY_LIMIT and sum(m.file_size for m in members) <= TOTAL_LIMIT, "ZIP limits exceeded")
        out = {}
        spelling = {}
        for m in members:
            n = m.filename
            classify(n)
            need(n == m.orig_filename and n not in out and not m.is_dir() and m.file_size <= SIZE_LIMIT and
                 not (m.flag_bits & 1) and m.compress_type in (zipfile.ZIP_DEFLATED,zipfile.ZIP_STORED) and
                 stat.S_IFMT(m.external_attr >> 16) in (0,stat.S_IFREG) and not (m.external_attr & 0x410),
                 "alias, link, encrypted, directory or oversized ZIP entry")
            parts = n.split("/")
            for i in range(1,len(parts)+1):
                component = "/".join(parts[:i])
                key = component.casefold()
                typ = "file" if i == len(parts) else "directory"
                need(spelling.setdefault(key,(component,typ)) == (component,typ), "case or file/directory collision")
            data = z.read(m)  # zipfile verifies CRC when reading to EOF
            need(len(data) == m.file_size, "size mismatch")
            content_ok(n,data)
            out[n] = data
    need("MANIFEST.json" in out,"missing manifest")
    manifest = obj(out["MANIFEST.json"])
    need(manifest == {n:{"bytes":len(b),"sha256":sha(b)} for n,b in out.items() if n!="MANIFEST.json"},
         "inventory or size/SHA-256 mismatch")
    return out


def render_specs(files, tested):
    meta = obj(files["gallery/revision.json"])
    need(meta.get("revision") == tested and meta.get("state") == "verified clean checkout" and
         meta.get("worktree_dirty") is False,"mixed or draft gallery")
    items = obj(files["gallery/index.json"])
    if isinstance(items,dict):
        items = items.get("renders") or items.get("entries")
    need(isinstance(items,list) and 35 <= len(items) <= 100, "missing expected demo captures")
    expected = set()
    sizes = {120:0,80:0}
    for item in items:
        n = item["file"]
        path = "gallery/"+n
        need(RENDER.fullmatch(path) and n.endswith(".svg") and path not in expected, "invalid render")
        size = [int(x) for x in n.split("-")[0].split("x")]
        need(item.get("size") == size and (item.get("source_revision") or item.get("revision")) == tested,
             "wrong render size or revision")
        t = path[:-4]+".txt"
        need(sha(files[path]) == item["sha256"] and sha(files[t]) == item["text_sha256"] and b"DEMO" in files[t],
             "wrong capture payload or mode")
        sizes[size[0]] += 1
        expected.update((path,t))
    need(sizes[120] >= 32 and sizes[80] >= 3, "missing expected screen sizes")
    return expected


def check_patches(files, scratch):
    """Reverse-apply each real full-index patch to staged Git blobs, then compare the old index exactly."""
    revisions = obj(files["custody/revisions.json"])
    index = revisions["changes"]
    need(revisions.get("base")==BASE and revisions.get("previous")==PREVIOUS and revisions.get("branch")=="gfctl-v2"
         and revisions.get("clean") is True and revisions.get("previous_zip_sha256")==OLD_ZIP_SHA, "unexpected origin/branch")
    for k in ("base","initial","tested","final","previous","final_tree","tested_tree"):
        need(isinstance(revisions.get(k),str) and SHA.fullmatch(revisions[k]), f"invalid custody field: {k}")
    available = {}
    for desc in index.values():
        for row in desc:
            n = row["path"]
            need(allowed_source(n), "unapproved diff path")
            if row["after"]:
                source = files.get("source/"+n, files.get("custody/final-only/"+n))
                mode, identity = row["after"]
                need(mode in MODES and source is not None and blob_id(source)==identity,"mismatched final Git snapshot")
                available[n] = source
            if row["before"]:
                mode,identity = row["before"]
                need(mode in MODES and SHA.fullmatch(identity),"invalid preimage")
    need(set(index)==set(PATCHES.values()) and all(r["path"].startswith(DOC) for r in index["tested"]),
         "tested to final must be docs-only")
    full = {"source/"+r["path"] for r in index["full"] if r["after"]}
    need({k for k in files if k.startswith("source/")} == full,"source snapshot inventory mismatch")
    need({k for k in files if k.startswith("custody/final-only/")} ==
         {"custody/final-only/"+k for k in available if "source/"+k not in full},"supplemental snapshot inventory mismatch")
    db = scratch/"objects"
    db.mkdir()
    git(db,["init","--quiet","--template="])
    if available:
        for n,b in available.items():
            f = db/n
            f.parent.mkdir(parents=True,exist_ok=True)
            f.write_bytes(b)
        paths = list(available)
        got = git(db,["hash-object","--no-filters","-w","--stdin-paths"],("\n".join(paths)+"\n").encode()).decode().splitlines()
        need(got == [blob_id(available[n]) for n in paths],"Git object inventory mismatch")
    for patch, label in PATCHES.items():
        rows = index[label]
        env = git_env()
        env["GIT_INDEX_FILE"] = str(db/(".gfctl-"+label+"-index"))
        seed,old = [], {}
        need(len({r["path"] for r in rows})==len(rows),"duplicate changed path")
        for r in rows:
            n = r["path"]
            if r["after"]:
                mode,ident = r["after"]
                seed.append(f"{mode} {ident}\t{n}\0".encode())
            if r["before"]:
                old[n] = r["before"]
        need(bool(rows) == bool(files[patch]), "diff inventory does not match patch")
        if seed:
            git(db,["update-index","-z","--index-info"],b"".join(seed),env)
        if rows:
            git(db,["apply","--reverse","--cached","--whitespace=nowarn","-"],files[patch],env)
        actual = {}
        for b in git(db,["ls-files","--stage","-z"],env=env).split(b"\0"):
            if b:
                left,n = b.decode().split("\t",1)
                mode,ident,stage = left.split()
                need(stage=="0","conflict in reconstructed preimage")
                actual[n]=[mode,ident]
        need(actual==old, "patch/preimage mismatch: "+label)
    return revisions


def verify(path):
    files = read_zip(path)
    need(TOP <= files.keys(), "missing required artifact")
    with tempfile.TemporaryDirectory(prefix="gfctl-review-verify-") as tmp:
        rev = check_patches(files,Path(tmp))
    validate_matrix(files)
    check_links(files)
    renders = render_specs(files,rev["tested"])
    need(renders=={n for n in files if RENDER.fullmatch(n)}, "unindexed gallery content")
    deps = obj(files["custody/replay-inventory.json"])
    need(set(deps) == {n[7:] for n in files if n.startswith("replay/")} and EXTERNAL_DEPS <= deps.keys(),"incomplete replay tree")
    changed = {r["path"] for r in rev["changes"]["full"]}
    for n,item in deps.items():
        need(item=={"revision":rev["final"], "git_blob":blob_id(files["replay/"+n]),
                    "kind":"changed" if n in changed else "unchanged-dependency"},"replay custody mismatch")
        if "source/"+n in files:
            need(files["source/"+n]==files["replay/"+n],"mismatched replay source")
    replay = obj(files["custody/python-replay.json"])
    need(replay.get("replay_inventory_sha256")==sha(files["custody/replay-inventory.json"]) and
         replay.get("status") in {"PASS","PASS_WITH_SKIPS","FAIL","BLOCKED"},"replay receipt missing or wrong staged inventory")
    if replay.get("status", "").startswith("PASS"):
        need(isinstance(replay.get("tests"),int) and replay["tests"]>0 and replay.get("gfctl_imports_within_staged_package") is True
             and not replay.get("errors") and not replay.get("failures") and not replay.get("unexpected_successes"), "false positive replay receipt")
    need(files["VERIFY.py"]==files["replay/tools/gfctl/pipeline/review_integrity.py"],"verifier mismatch")
    return files


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("archive",type=Path)
    try:
        byname = p.parse_args()
        result = verify(byname.archive)
        print(json.dumps({"files":len(result),"sha256":sha(byname.archive.read_bytes()),"verified":True}))
    except (ValueError,OSError,KeyError,TypeError,zipfile.BadZipFile,subprocess.SubprocessError) as e:
        raise SystemExit("Local verification refused: "+str(e))
