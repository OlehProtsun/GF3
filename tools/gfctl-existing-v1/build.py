"""Build the unsigned existing-v1 kit directory from one exact Git commit and locked wheels; no ZIP/sign/install."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

import preflight as kit

ENV={"PATH":"/usr/bin:/bin","LC_ALL":"C","HOME":"/nonexistent","GIT_OPTIONAL_LOCKS":"0","GIT_ALLOW_PROTOCOL":"",
     "GIT_NO_LAZY_FETCH":"1","GIT_NO_REPLACE_OBJECTS":"1","GIT_TERMINAL_PROMPT":"0","GIT_CONFIG_GLOBAL":os.devnull,
     "GIT_CONFIG_NOSYSTEM":"1"}
REQUIRED_BUILDER={"tools/gfctl-existing-v1/preflight.py","tools/gfctl-live-placement/build.py",
                  "tools/gfctl-live-placement/live_bundle.py","tools/gfctl-live-placement/live_wire.py",
                  "tools/gfctl-managed-hooks/manifest.py"}


def git(repo,*args):
    return subprocess.check_output(("/usr/bin/git","-C",os.fspath(repo),*args),env=ENV,
                                   stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=60)


def blob(repo,rev,name,cap):
    mode,kind,digest=git(repo,"ls-tree",rev,"--",name).split(b"\t",1)[0].split()
    kit.need(mode in {b"100644",b"100755"} and kind==b"blob" and len(digest)==40,"nonregular-git-kit-input")
    size=int(git(repo,"cat-file","-s",digest.decode("ascii")))
    kit.need(0<size<=cap,"unbounded-git-kit-input")
    raw=git(repo,"cat-file","blob",digest.decode("ascii"))
    kit.need(len(raw)==size,"short-git-kit-input")
    return raw


def material(repo,rev,wheels):
    kit.need(kit.hexval(rev,40) and git(repo,"rev-parse","--verify",rev+"^{commit}").decode().strip()==rev,
             "exact-source-commit-only")
    tree=git(repo,"rev-parse","--verify",rev+"^{tree}").decode().strip()
    kit.need(kit.hexval(tree,40),"exact-tree-required")
    parts={r:blob(repo,rev,name,cap) for r,(_,name,cap) in kit.PARTS.items() if name is not None}
    # Read the selected builder bits from that same Git tree, not working files or an installed module.
    builders={p:blob(repo,rev,p,65536) for p in REQUIRED_BUILDER}
    kit.need(Path(kit.__file__).read_bytes()==builders["tools/gfctl-existing-v1/preflight.py"],"setup-builder-source-drift")
    begin="tools/gfctl-live-placement/"
    with kit.captured_modules(tuple((n,builders[begin+n+".py"]) for n in ("live_wire","live_bundle"))+
                              (("gfctl_live_kit_build",builders[begin+"build.py"]),)+
                              (("manifest",builders["tools/gfctl-managed-hooks/manifest.py"]),)) as (_,bundle,lb,hooks):
        pkg=lb.build(repo,rev,wheels)
        passive,_=bundle.unpack(pkg)
        built=hooks.source_material(repo,rev)
        kit.need(passive["source_sha"]==built["source_commit"]==rev and built["source_tree"]==tree and
                 all(kit.sha(parts["hooks-"+r])==built["payload"][r]["sha256"] for r in hooks.PAYLOAD),
                 "built-components-disagree")
        parts.update({"passive-package":pkg,"hooks-material":hooks.canonical(built)})
    return kit.make_index(rev,tree,parts),parts


def build(repo,rev,wheels,destination):
    index,parts=material(repo,rev,wheels)
    destination.mkdir(mode=0o700)  # intentionally no overwrite or existing-directory reuse
    for role,raw in parts.items():
        name=kit.PARTS[role][0]
        with (destination/name).open("xb") as f:f.write(raw)
    body=kit.canonical(index)
    with (destination/"kit.json").open("xb") as f:f.write(body)
    return {"result":"UNSIGNED_EXISTING_V1_KIT_MATERIAL","source":rev,"bytes":sum(map(len,parts.values()))+len(body),
            "kit_sha256":kit.sha(body),"attachment_format":"directory-not-zip","signatures_created":False,"host_writes":False,
            "material_files_created":True,"installation_authorized":False,"activation_authorized":False}


def main():
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False);p.add_argument("--repo",type=Path,required=True)
    p.add_argument("--revision",required=True);p.add_argument("--wheels",type=Path,required=True);p.add_argument("--out",type=Path,required=True)
    args=p.parse_args()
    try:
        print(kit.canonical(build(args.repo,args.revision,args.wheels,args.out)).decode("ascii"),end="")
        return 0
    except (OSError,ValueError,KeyError,TypeError,AttributeError,subprocess.SubprocessError) as fault:
        print(kit.canonical({"result":"UNSIGNED_KIT_BUILD_REFUSED","reason":kit.reason_of(fault)}).decode("ascii"),end="")
        return 3


if __name__=="__main__":
    raise SystemExit(main())
