#!/usr/bin/env python3
"""Dedicated LAB-ref synthetic input projection; use no old CLI guard or spoofed workflow environment."""
import argparse
import ast
import os
from pathlib import Path

from hosted_scope import require_hosted
from prepare import read_blob, sha, need

ORIGIN="e9673714f685f33d0729e2d9a32725a56c428a5a"
BASE="tools/gfctl/lab/hosted_clean_r3/"
SOURCE_SHA="91c79ca6bf8ded926e09ddf1fc1df573519a23ac04ae759fd44a05ab17f7a360"
PINS={BASE+"public-receipts.json":"91e470efd7a84bc7e5e527a3f4e4ddac3e13670b4ca2b22730fedce0160cad98",
      BASE+"distribution.py":"6eb680e74ab933bf0842ab698b143f9aff80c27c2d6d5f830b3cbac66c47b972",
      BASE+"runtime.py":"308db6aa7bb98ca35f5cb7ad3945a1a7955af0bffb91bc3eb6487849c4fcc368",
      BASE+"bridge.py":"6f64e95ae34bb0cbe038d44602c2ff2392e922331f29c18a147ac6893d74c16d",
      "deploy/bootstrap/roles/gfctl_installed/files/installed_host.py":"beaed9ebf4e27bc21bda62ba458b257f70e1f4dce14a6d6ed43d1cced4f75cf2"}


def projection(raw):
    """Compile only the old pinned provider/SQLite fixture body, not its old admission/launch surface."""
    need(sha(raw)==SOURCE_SHA,"wrong-pinned-synthetic-artifact-code")
    nodes=ast.parse(raw).body
    start=next(i for i,n in enumerate(nodes) if isinstance(n,ast.FunctionDef) and n.name=="sha")
    head=[n for n in nodes[:start] if isinstance(n,(ast.Import,ast.ImportFrom)) or
          (isinstance(n,ast.Assign) and [t.id for t in n.targets if isinstance(t,ast.Name)]==["UID"])]
    body=nodes[start:]
    need(not any(isinstance(n,ast.Assert) for n in head) and isinstance(body[0],ast.FunctionDef) and body[0].name=="sha" and
        "GITHUB_REF" not in ast.unparse(ast.Module(body=body,type_ignores=[])),"incompatible-source-projection")
    return compile(ast.Module(body=head+body,type_ignores=[]),"reviewed-synthetic-r3-artifact-projection","exec")


def main():
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False);p.add_argument("--history",type=Path,required=True);a=p.parse_args()
    t=require_hosted(owner_inputs=True);os.umask(0o077)
    prepare(a.history,t)


def prepare(history,t):
    """Read-only original hosted synthetic inputs. Callers must separately enforce their fixed hosted branch."""
    code=projection(read_blob(history,ORIGIN,BASE+"prepare.py",65536))
    source=t/"r4-v1-hashed-projection-inputs";source.mkdir(mode=0o700)
    for name,pin in sorted(PINS.items()):
        data=read_blob(history,ORIGIN,name,2<<20);need(sha(data)==pin,"nonexact-synthetic-artifact-dependency")
        out=source/name;out.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        with out.open("xb") as f:f.write(data)
    exec(code,{"__name__":"_existing_v1_lab_provider_projection","HERE":source/BASE,"REPO":source})


if __name__=="__main__":
    try:main()
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError):
        print("HOSTED_R3_INPUT_PROJECTION_BLOCKED",flush=True)
        raise SystemExit(3)
