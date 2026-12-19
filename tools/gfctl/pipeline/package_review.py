"""Assemble a local checked review ZIP from Git text blobs and a synthetic gallery."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tempfile
import zipfile

SHA = re.compile(r"[a-f0-9]{40}\Z")
RENDER = re.compile(r"(120x36|80x24)-[a-z][a-z0-9-]{0,80}\.svg\Z")
EXTRA = {
    "DataAccessLayer/Models/DataBaseContext/Extensions.cs",
    "GF3.Tests/DatabaseMigrationStartupTests.cs", "GF3.Tests/EmployeeHeroThemeTests.cs",
    "GF3.Tests/GfctlV2MigrationTests.cs", "GF3.WebApi/Infrastructure/DatabaseMigrationStartup.cs",
    "GF3.WebApi/Infrastructure/GfctlEfCatalog.cs", "GF3.WebApi/Infrastructure/GfctlV2Startup.cs",
    "GF3.WebApi/Program.cs", "deploy/security/tests/rehearse_release.py",
    "scripts/agent/check.py", "scripts/agent/profiles.py", "scripts/agent/test_profiles.py",
    ".github/workflows/ci.yml",
}
PREFIXES = ("tools/gfctl/", "deploy/bootstrap/", "docs/operations/gfctl-v2/")
DENIED = {".git", ".ssh", "node_modules", "__pycache__", "obj", "bin", "secrets", "credentials"}
EXT = {".py", ".cs", ".json", ".md", ".toml", ".lock", ".yaml", ".yml", ".template",
       ".example", ".service", ".socket", ".j2"}
SECRET = re.compile(rb"-----BEGIN [A-Z ]{0,32}PRIVATE KEY-----|"
                    rb"(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|AKIA[A-Z0-9]{16})")
LIVE_LINK = re.compile(rb"""(?:href|src)\s*=\s*['"](?:https?:)?//""", re.I)


def need(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args],
                                   stdin=subprocess.DEVNULL, timeout=30)


def names(data):
    return [v.decode("utf-8") for v in data.split(b"\0") if v]


def safe_text(name, data, cap=3_000_000):
    need(len(data) <= cap and b"\0" not in data, f"non-text or oversized entry: {name}")
    need(not SECRET.search(data), f"credential marker in reviewed entry: {name}")
    data.decode("utf-8-sig")
    return data


def checked_patch(patch):
    need(not re.search(rb"(?m)^(?:GIT binary patch|Binary files .* differ)$", patch),
         "binary content in diff")
    return safe_text("changes.patch", patch)


def source_allowed(name):
    p = PurePosixPath(name)
    return (not p.is_absolute() and p.as_posix() == name and not set(p.parts).intersection({".",".."})
            and not any(x.lower() in DENIED or x.lower().startswith(".env") for x in p.parts)
            and (name in EXTRA or (name.startswith(PREFIXES) and p.suffix.lower() in EXT)))


def unique_json(data):
    def pairs(items):
        d = dict(items)
        need(len(items) == len(d), "duplicate key")
        return d
    return json.loads(data, object_pairs_hook=pairs)


def regular_gallery_file(folder, name):
    need(PurePosixPath(name).name == name, "found nonlocal gallery path")
    f = folder / name
    need(f.is_file() and not f.is_symlink() and f.resolve().parent == folder, "non-regular gallery entry")
    need(f.stat().st_size <= 650_000, "oversized gallery entry")
    data = safe_text(name, f.read_bytes(), 650_000)
    if f.suffix.lower() in {".svg", ".html"}:
        need(not LIVE_LINK.search(data), "gallery includes an external resource link")
    return data


def gallery_entries(folder, tested):
    folder = folder.resolve(strict=True)
    raw = regular_gallery_file(folder, "index.json")
    envelope = unique_json(raw)
    meta = unique_json(regular_gallery_file(folder, "revision.json"))
    need(meta.get("revision") == tested, "gallery revision does not match the tested source")
    need(meta.get("state") == "verified clean checkout" and meta.get("worktree_dirty") is False,
         "refusing to archive a draft or dirty gallery")
    items = (envelope.get("renders") or envelope.get("entries")) if isinstance(envelope, dict) else envelope
    need(isinstance(items, list) and 27 <= len(items) <= 64,
         "require the 16+3 base renders plus eight or more review scenarios")
    output = {"gallery/index.json": raw, "gallery/index.html": regular_gallery_file(folder, "index.html")}
    if (folder / "revision.json").is_file():
        output["gallery/revision.json"] = regular_gallery_file(folder, "revision.json")
    for optional in ("overview.svg", "README.txt"):
        if (folder / optional).is_file():
            output["gallery/" + optional] = regular_gallery_file(folder, optional)
    seen = set()
    sizes = {120: 0, 80: 0}
    for record in items:
        need(isinstance(record, dict), "bad gallery entry")
        name, expected = record.get("file"), record.get("sha256")
        need(isinstance(name, str) and RENDER.fullmatch(name) and name not in seen,
             "invalid or duplicate render")
        data = regular_gallery_file(folder, name)
        need(sha(data) == expected, "render checksum mismatch")
        tname = name.removesuffix(".svg") + ".txt"
        txt = regular_gallery_file(folder, tname)
        need(sha(txt) == record.get("text_sha256"), "text render checksum mismatch")
        need((record.get("source_revision") or record.get("revision")) == tested, "mixed gallery revision")
        output["gallery/" + name] = data
        output["gallery/" + tname] = txt
        seen.add(name)
        sizes[int(name.split("x")[0])] += 1
    need(sizes[120] >= 16 and sizes[80] >= 3, "missing wide or narrow renders")
    return output


def content(root, base, tested, final, gallery):
    for revision in (base, tested, final):
        need(SHA.fullmatch(revision), "full Git commit SHA required")
        need(git(root, "cat-file", "-t", revision).strip() == b"commit", "not a commit")
    need(git(root,"branch","--show-current").strip() == b"gfctl-v2", "select local gfctl-v2")
    need(git(root,"rev-parse","HEAD").decode().strip() == final, "HEAD changed")
    need(not git(root,"status","--porcelain=v1","-z","--untracked-files=normal"), "worktree must be clean")
    for ancestor, descendant in ((base,tested),(tested,final)):
        git(root,"merge-base","--is-ancestor",ancestor,descendant)
    later = names(git(root,"diff","--name-only","--no-renames","-z",tested,final))
    need(all(name.startswith("docs/operations/gfctl-v2/") for name in later), "code changed after tested SHA")
    changed = names(git(root,"diff","--name-only","--no-renames","-z",base,final))
    need(changed and len(set(changed))==len(changed) and all(source_allowed(n) for n in changed),
         "unreviewed or disallowed changed path")
    deleted = set(names(git(root,"diff","--name-only","--diff-filter=D","--no-renames","-z",base,final)))
    patch = git(root,"diff","--no-ext-diff","--no-textconv","--no-renames","--full-index",base,final)
    out = {"changes.patch": checked_patch(patch)}
    for name in changed:
        if name in deleted:
            continue
        tree = git(root,"ls-tree",final,"--",name)
        need(tree.startswith((b"100644 blob ",b"100755 blob ")), "refused non-regular Git source")
        limit = int(git(root,"cat-file","-s",f"{final}:{name}"))
        need(0 <= limit <= 700_000, f"oversized source: {name}")
        out["source/"+name] = safe_text(name,git(root,"show",f"{final}:{name}"))
    out.update(gallery_entries(gallery,tested))
    out["README.md"] = (
        "# GFCTL v2 implementation review\n\n"
        f"- Local branch: gfctl-v2 (clean at packaging time; not published)\n"
        f"- Base: {base}\n- Tested head: {tested}\n- Final head: {final}\n"
        "- Open gallery/index.html offline. All values in this gallery are synthetic.\n"
        "- Activate the local Textual venv, set PYTHONPATH to tools/gfctl, then run: python -B -m gfctl demo\n"
        "- Run: python -B scripts/agent/check.py gfctl --base origin/PROD2\n"
        "- See source/docs/operations/gfctl-v2 for the results and limits.\n"
        "- Excluded: Git metadata, runtime databases/backups, keys, credentials, raw logs, environment files, "
        "VM images, binaries and unchanged baseline source. Diff includes all reviewed changes and deletions.\n"
    ).encode()
    return out


def write_checked(output, entries):
    need(output.name == "GFCTL-v2-Implementation-Review.zip" and output.parent.is_dir(),
         "choose the required local ZIP filename in an existing folder")
    need(not output.exists() and not output.is_symlink(), "refusing to overwrite an existing ZIP")
    hashed = {n:sha(data) for n,data in entries.items()}
    manifest = json.dumps(hashed,sort_keys=True,indent=2).encode()+b"\n"
    fd, pending = tempfile.mkstemp(prefix=".gfctl-review-", suffix=".zip", dir=output.parent)
    try:
        with os.fdopen(fd,"wb") as wire:
            with zipfile.ZipFile(wire,"w",compression=zipfile.ZIP_DEFLATED,compresslevel=8) as z:
                for n,data in sorted({**entries,"MANIFEST.json":manifest}.items()):
                    info=zipfile.ZipInfo(n,date_time=(1980,1,1,0,0,0))
                    info.compress_type=zipfile.ZIP_DEFLATED
                    z.writestr(info,data)
            wire.flush()
            os.fsync(wire.fileno())
        with zipfile.ZipFile(pending) as z:
            need(z.testzip() is None and set(z.namelist()) == set(hashed)|{"MANIFEST.json"}
                 and len(z.namelist()) == len(hashed)+1, "archive integrity or inventory mismatch")
            need(unique_json(z.read("MANIFEST.json")) == hashed
                 and all(sha(z.read(n)) == d for n,d in hashed.items()), "archive manifest verification failed")
        os.link(pending, output)  # Atomic, exclusive, same filesystem. Never overwrite.
        return {"files":len(hashed)+1,"bytes":output.stat().st_size,"sha256":sha(output.read_bytes())}
    finally:
        Path(pending).unlink(missing_ok=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,default=Path.cwd())
    for name in ("base","tested","final"):
        p.add_argument("--"+name,required=True)
    p.add_argument("--gallery",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    root=a.root.resolve(strict=True)
    output=a.out.parent.resolve(strict=True)/a.out.name
    need(not output.is_relative_to(root), "output must be outside the Git worktree")
    result=write_checked(output,content(root,a.base,a.tested,a.final,a.gallery))
    print(json.dumps({"archive":str(output),**result},sort_keys=True))


if __name__=="__main__":
    try:
        main()
    except (ValueError,OSError,subprocess.SubprocessError) as e:
        raise SystemExit("Local archive refused: "+str(e))
