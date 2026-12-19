"""Optional exact-pinned local Restic CLI qualification. A fresh synthetic lab only."""
import argparse
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
from unittest.mock import patch
from gfctl.cli import main
from gfctl.core.lab import atomic_json, create_lab

PIN="034b7bf67a23049d30d58ddf4fb318239726cc74728b80bff876de824f2fc786"


def qualify(parent, source):
    if os.name!="nt" or not source.is_file() or source.is_symlink() or hashlib.sha256(source.read_bytes()).hexdigest()!=PIN:
        raise RuntimeError("only the prequalified local Windows AMD64 binary is accepted")
    with tempfile.TemporaryDirectory(prefix="gfctl-synthetic-offsite-check-",dir=parent) as tmp:
        lab=create_lab(Path(tmp)); package=lab/"packages"
        copied=package/"restic-test.exe";shutil.copyfile(source,copied)
        atomic_json(package/"reviewed-restic.json",{"origin":"reviewed-restic-lab","sha256":PIN,"review_id":"synthetic-offline-validation"})
        def cli(*args,body=None):
            buf=io.StringIO()
            with contextlib.redirect_stdout(buf),contextlib.redirect_stderr(io.StringIO()),patch("sys.stdin",io.StringIO(json.dumps(body))):
                code=main(["--lab",str(lab),"--json",*args])
            val=json.loads(buf.getvalue())
            if code: raise RuntimeError(val)
            return val
        p=cli("backup","create")
        backup=cli("backup","create","--confirm",p["digest"],"--request-id","backup",body=p)["result"]["backup"]
        p=cli("offsite","upload","--backup-id",backup)
        uploaded=cli("offsite","upload","--confirm",p["digest"],"--request-id","upload",body=p)
        again=cli("offsite","upload","--confirm",p["digest"],"--request-id","upload",body=p)
        status=cli("offsite","status")
        if (uploaded!=again or status["stage"]!="VERIFIED" or status["last_transfer"]["restore_tested"] is not False):
            raise RuntimeError("receipt changed or integrity confused with restore readiness")
        print(json.dumps({"synthetic":True,"external_network":False,"actual_local_restic":True,
                          "same_request_reused":True,"stage":"VERIFIED","restore_tested":False}))


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--parent",type=Path,required=True)
    p.add_argument("--binary",type=Path,required=True)
    a=p.parse_args()
    qualify(a.parent.absolute(),a.binary.absolute())
