"""Reproducible, source-bound standalone observer; no pip/network/worktree reads."""
import argparse
import hashlib
import io
import os
import json
from pathlib import Path
import re
import subprocess
import sys
import zipfile


def blob(root, spec):
    return subprocess.check_output(["git", "-C", str(root), "show", spec], env={**os.environ,"GIT_ALLOW_PROTOCOL":"","GIT_NO_LAZY_FETCH":"1","GIT_TERMINAL_PROMPT":"0"})


def verify_legacy_compatibility(root, source):
    """Match the independently reviewed helper and unit allowlist to exact git objects."""
    import ast
    values = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and len(node.targets)==1 and isinstance(node.targets[0],ast.Name):
            key=node.targets[0].id
            if key in {"V1_PROFILE","V1_HELPERS","V1_UNITS","V1_MENUS"}:values[key]=ast.literal_eval(node.value)
    pinned=values["V1_PROFILE"]
    if pinned!="1a8d5da3f2a1e874bba2a8e59232fee01cec880f":raise ValueError("unreviewed v1 revision")
    for path,sha in {**values["V1_HELPERS"],**values["V1_UNITS"]}.items():
        if hashlib.sha256(blob(root,pinned+":deploy/security/"+path)).hexdigest()!=sha:
            raise ValueError("v1 compatibility source blob mismatch: "+path)
    book=blob(root,pinned+":docs/gfctl-prod2-database-maintenance.md")
    if len(set(values["V1_MENUS"]))!=2 or not all(pin.encode() in book for pin in values["V1_MENUS"]):
        raise ValueError("unreviewed menu checksum")



def build(root, revision):
    sha = subprocess.check_output(
        ["git", "-C", str(root), "rev-parse", "--verify", revision + "^{commit}"],
        text=True).strip()
    if not re.fullmatch(r"[a-f0-9]{40}", sha):
        raise ValueError("ambiguous revision")
    # Explicit allowlist: no runner, service, network adapter, LAB identity or app writer.
    members = {dst: blob(root, sha + ":" + src) for dst, src in {
        "__main__.py": "tools/gfctl-observer/main.py",
        "observer.py": "tools/gfctl-observer/observer.py",
        "compatibility.py": "tools/gfctl-observer/compatibility.py",
        "placement.py": "tools/gfctl-observer/placement.py",
        "gfctl/__init__.py": "tools/gfctl/gfctl/__init__.py",
        "gfctl/contracts/__init__.py": "tools/gfctl/gfctl/contracts/__init__.py"
    }.items()}
    verify_legacy_compatibility(root,members["compatibility.py"])
    members["identity.py"] = ('SOURCE_SHA = "' + sha + '"\n').encode()
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for name, data in sorted(members.items()):
            inf = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            inf.create_system = 3
            inf.external_attr = 0o100644 << 16
            archive.writestr(inf, data)
    return sha, output.getvalue()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", type=Path, default=Path.cwd())
    p.add_argument("--revision", required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    sha, body = build(a.repo, a.revision)
    with a.out.open("xb") as file:
        file.write(body)
    print(json.dumps({"profile": "GF3 tool-only observer", "source_sha": sha,
                      "name": a.out.name, "bytes": len(body),
                      "sha256": hashlib.sha256(body).hexdigest()}, sort_keys=True))
