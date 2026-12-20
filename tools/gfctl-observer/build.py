"""Reproducible, source-bound standalone observer; no pip/network/worktree reads."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import zipfile


def blob(root, spec):
    return subprocess.check_output(["git", "-C", str(root), "show", spec])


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
        "placement.py": "tools/gfctl-observer/placement.py",
        "gfctl/__init__.py": "tools/gfctl/gfctl/__init__.py",
        "gfctl/contracts/__init__.py": "tools/gfctl/gfctl/contracts/__init__.py"
    }.items()}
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
