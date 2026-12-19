import contextlib
import hashlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import venv
import zipfile
from pathlib import Path
from unittest.mock import patch

from gfctl.cli import main
from gfctl.contracts import Invalid, digest, validate
from gfctl.core.engine import Engine
from gfctl.core.lab import Blocked, Recovery, atomic_json, create_lab
from gfctl.core.slots import ORIGIN, SlotAdapter, fingerprint
import wheel_backend

PKG=Path(__file__).resolve().parents[1]


def cli(*args,body=None):
    out,err=io.StringIO(),io.StringIO()
    with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err),patch("sys.stdin",io.StringIO(json.dumps(body))):
        code=main(list(args)+["--json"])
    return code,json.loads(out.getvalue()) if out.getvalue() else None


class Distribution(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder=Path(self.temp.name)
        self.lab=create_lab(self.folder)
        self.pk=self.lab/"packages"

    def test_help_and_history_use_versioned_json_envelopes(self):
        for args in (("help",), ("--lab", str(self.lab), "ops", "list")):
            result, record = cli(*args)
            self.assertEqual(0, result)
            from gfctl import SCHEMA
            from gfctl.contracts import utc
            self.assertEqual(SCHEMA, record["schema_version"])
            self.assertIsNotNone(utc(record["timestamp"]))

    def test_examples_roundtrip_and_negative(self):
        d=json.loads((PKG/"gfctl/contracts/examples.json").read_bytes())
        self.assertEqual(len(d),7)
        for k,r in d.items():
            self.assertEqual(r,validate(json.loads(json.dumps(r))))
            bad={**r,"schema_version":27}
            with self.assertRaises(Invalid):validate(bad)
            bad=r.copy(); del bad["timestamp"]
            with self.assertRaises(Invalid):validate(bad)
        with self.assertRaises(Invalid):validate({**d["ReleaseManifest"],"attempt":0})
        with self.assertRaises(Invalid):validate({**d["OperationEvent"],"seq":0})

    def test_actual_cli_plan_apply_attach_and_frozen_rescue(self):
        args=("--lab",str(self.lab))
        code,x=cli(*args,"app","start"); self.assertEqual(code,0)
        code,done=cli(*args,"app","start","--request-id","accepted","--confirm",x["digest"],body=x)
        self.assertEqual((0,"succeeded"),(code,done["phase"]))
        code,again=cli(*args,"ops","attach","accepted")
        self.assertEqual(again["operation_id"],done["operation_id"])
        with patch("gfctl.cli.Engine",side_effect=AssertionError("demo must not inspect a selected lab")):
            self.assertEqual(cli(*args,"demo")[0],2)
        self.assertEqual(cli("server","reboot")[0],3)
        self.assertEqual(cli("--host","production-example","status")[0],3)
        self.assertEqual(cli("not-a-command")[0],2)
        r=subprocess.run([sys.executable,"-I","-S","-B",str(PKG/"gfctl/rescue.py"),*args,"--json"],capture_output=True,check=True)
        self.assertEqual(json.loads(r.stdout)["operations"][-1]["phase"],"succeeded")
        # Invalid non-identity application config cannot prevent the standalone program from reading the journal.
        (self.lab/"config.json").write_bytes(b"bad")
        self.assertEqual(cli(*args,"rescue")[1]["state"],"observed")

    def test_wheel_reproducibility_and_clean_install_offline(self):
        one=self.folder/"one"; two=self.folder/"two"; one.mkdir(); two.mkdir()
        w1=one/wheel_backend.build_wheel(one); w2=two/wheel_backend.build_wheel(two)
        self.assertEqual(w1.read_bytes(),w2.read_bytes())
        envdir=self.folder/"emptyenv"
        venv.EnvBuilder(with_pip=True).create(envdir)
        bindir=envdir/("Scripts" if os.name=="nt" else "bin")
        python=bindir/("python.exe" if os.name=="nt" else "python")
        # No network, user site, global config, activated environment, or online dependency resolution.
        env={"PIP_CONFIG_FILE":os.devnull,"PIP_NO_INDEX":"1","PIP_DISABLE_PIP_VERSION_CHECK":"1","PYTHONNOUSERSITE":"1",
             "TMP":str(self.folder),"TEMP":str(self.folder)}
        if os.name=="nt":env["SystemRoot"]=os.environ.get("SystemRoot",r"C:\Windows")
        result=subprocess.run([str(python),"-I","-m","pip","install","--no-deps","--no-index",str(w1)],
            stdin=subprocess.DEVNULL,capture_output=True,env=env,cwd=self.folder,timeout=60)
        self.assertEqual(result.returncode,0,result.stderr.decode(errors="replace")[-512:])
        cmd=str(bindir/("gfctl.exe" if os.name=="nt" else "gfctl"))
        def run(*a):return subprocess.run([cmd,*a],stdin=subprocess.DEVNULL,capture_output=True,env=env,cwd=self.folder,timeout=15)
        self.assertEqual(json.loads(run("self","check","--json").stdout)["package_version"],"2.0.0")
        self.assertEqual(run("demo").returncode,4)
        self.assertEqual(run().returncode,7)
        self.assertEqual(run("no-such-command").returncode,2)

    def test_slots_origins_corruption_and_incompatible_downgrade(self):
        p=self.folder/wheel_backend.build_wheel(self.folder)
        incoming=self.pk/"candidate.whl"
        shutil.copyfile(p,incoming)
        if os.name=="posix": incoming.chmod(0o600)
        trust={"origin":ORIGIN,"digests":{}}
        atomic_json(self.pk/"trusted-tools.json",trust)
        e=Engine(self.lab,adapter=SlotAdapter(self.lab))
        with self.assertRaises(Blocked): e.make_plan("self-update")
        def permit():
            fp=fingerprint(incoming)
            trust["digests"][fp]={"origin":ORIGIN,"version":"2.0.0","review_id":"synthetic-review"}
            atomic_json(self.pk/"trusted-tools.json",trust)
            return fp
        first=permit()
        def execute(action,request):
            plan=e.make_plan(action)
            return e.apply(plan,request_id=request,consent_digest=digest(plan))
        execute("self-update","first")
        self.assertEqual("a",e.adapter.state()["active"]["slot"])
        launch=[sys.executable,"-I","-B",str(PKG/"launch_slot.py"),"--lab",str(self.lab),"--","version","--json"]
        self.assertEqual(json.loads(subprocess.check_output(launch,cwd=self.folder))["package_version"],"2.0.0")
        with zipfile.ZipFile(incoming,"a") as z:z.writestr("gfctl/lab_metadata.json",b"{}")
        # Same version, different separately approved lab package -> next slot.
        second=permit(); self.assertNotEqual(first,second)
        execute("self-update","second")
        self.assertEqual("b",e.adapter.state()["active"]["slot"])
        execute("self-rollback","rollback")
        self.assertEqual(first,e.adapter.state()["active"]["sha256"])
        bad=self.folder/"future.whl"
        with zipfile.ZipFile(p) as original,zipfile.ZipFile(bad,"w") as dest:
            for n in original.namelist():
                b=original.read(n)
                if n=="gfctl/package-info.json":
                    meta=json.loads(b);meta["journal_read"]=[1];meta["journal_write"]=1;b=json.dumps(meta).encode()
                dest.writestr(n,b)
        shutil.copyfile(bad,incoming);permit()
        with self.assertRaises(Blocked):e.make_plan("self-update")
        incoming.write_bytes(b"damaged");permit()
        with self.assertRaises(Blocked):e.make_plan("self-update")
        self.assertEqual(first,e.adapter.state()["active"]["sha256"])

    def test_witness_detects_lost_journal_tail_and_atomic_witness_repair(self):
        e=Engine(self.lab);p=e.make_plan("app-start");e.apply(p,request_id="x",consent_digest=digest(p))
        db=self.lab/"operations.sqlite"
        with contextlib.closing(sqlite3.connect(db)) as c,c:c.execute("DELETE FROM events WHERE seq=2")
        with self.assertRaises(Recovery):e.history()
        with self.assertRaises(Recovery):e.apply(p,request_id="x",consent_digest=digest(p))
