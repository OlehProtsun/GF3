"""Verify an exact operator artifact outside the checkout; never installs or enrolls a host."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


def must(condition,message):
    if not condition:raise ValueError(message)


def main():
    parser=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    parser.add_argument("package",type=Path);parser.add_argument("--sha256",required=True)
    parser.add_argument("--source",required=True);parser.add_argument("--openssl",required=True,type=Path)
    opt=parser.parse_args()
    must(sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode,"use python -I -S -B")
    body=opt.package.read_bytes()
    must(re.fullmatch(r"[a-f0-9]{64}",opt.sha256) and hashlib.sha256(body).hexdigest()==opt.sha256,"artifact SHA differs")
    must(re.fullmatch(r"[a-f0-9]{40}",opt.source),"exact source required")
    with tempfile.TemporaryDirectory(prefix="gfctl-r4-clean-") as name:
        base=Path(name);media=base/"media";media.mkdir();empty=base/"empty";empty.mkdir()
        pkg=media/"gfctl-r4.pyz";pkg.write_bytes(body);pub=media/"test-publisher.pem";key=media/"test-key"
        sig=media/"gfctl-r4.pyz.sig";wrong=media/"wrong-input";wrong.write_bytes(body+b"test")
        clean={k:v for k,v in os.environ.items() if k in {"WINDIR","SYSTEMROOT","SystemRoot","PATH","COMSPEC","HOME","TMP","TEMP","USERPROFILE","LOCALAPPDATA"}}
        def run(args,expect=0):
            p=subprocess.run([str(x) for x in args],cwd=empty,env=clean,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60)
            if p.returncode!=expect:raise RuntimeError("unexpected exit %s, expected %s: %s"%(
                       p.returncode,expect,(p.stdout+"\n"+p.stderr)[-1500:]))
            return p.stdout
        op=opt.openssl.resolve(strict=True)
        run([op,"genpkey","-algorithm","ED25519","-out",key])
        run([op,"pkey","-in",key,"-pubout","-out",pub])
        run([op,"pkeyutl","-sign","-rawin","-inkey",key,"-in",pkg,"-out",sig])
        run([op,"pkeyutl","-verify","-rawin","-pubin","-inkey",pub,"-in",pkg,"-sigfile",sig])
        run([op,"pkeyutl","-verify","-rawin","-pubin","-inkey",pub,"-in",wrong,"-sigfile",sig],1)
        py=[sys.executable,"-I","-S","-B"]
        identity=json.loads(run([*py,pkg,"identity"]))
        must(identity["source"]==opt.source and identity["sha256"]==opt.sha256 and
             identity["wheels"]==10 and identity["signature_checked"] is False,"identity differs")
        # No privileged actions here. Package in this unqualified temp tree, without an
        # independent VM enrollment, may never yield a release or install plan.
        denied=json.loads(run([*py,pkg],3))
        must(denied["result"]=="BLOCKED" and not denied["production"],"unenrolled placement not rejected")
        staged=base/"materialized";staged.mkdir()
        # Run from an empty directory in an isolated interpreter. Load the verifier
        # from the signed exact package; install wheel files without site/pip/git.
        materialize=(
            "import json,pathlib,sys; p=pathlib.Path(sys.argv[1]); sys.path.insert(0,str(p)); "
            "from payload import unpack; d=pathlib.Path(sys.argv[2]); m,files=unpack(p.read_bytes()); "
            "[(x.parent.mkdir(exist_ok=True,parents=True),x.write_bytes(b)) for n,b in files.items() for x in [d/n]]; "
            "print(json.dumps({'files':len(files)}))")
        count=json.loads(run([*py,"-c",materialize,pkg,staged]))["files"]
        smoke=(
            "import sys; sys.path.insert(0,sys.argv[1]); import gfctl,textual,rich; "
            "from gfctl.tui.app import GFConsole; from gfctl.tui.installed import InstalledConsoleAdapter; "
            "from gfctl.cli import main; raise SystemExit(main(['--service','--json','self','check']))")
        checked=json.loads(run([*py,"-c",smoke,staged/"lib"]))
        must(checked.get("core")=="stdlib" and checked.get("readable_schemas"),"installed console self-check failed")
        must(not any(empty.iterdir()),"self check wrote to the clean caller working directory")
        print(json.dumps({"result":"PASS","kind":"portable-clean-software-only","source":opt.source,
              "bytes":len(body),"sha256":opt.sha256,"wheels":identity["wheels"],"files":count,
              "isolated_full_cli_and_tui_import":True,"operator_version":checked["package_version"],
              "unenrolled_default":"BLOCKED","detached_signature_positive_and_negative":"throwaway test key; not qualification",
              "native_v1_installation":False,"writer_activation":False,"production":False},sort_keys=True))


if __name__=="__main__":main()
