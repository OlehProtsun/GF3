import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from gfctl.cli import main
from gfctl.contracts import digest
from gfctl.core.engine import Engine
from gfctl.core.lab import Blocked, Recovery, atomic_json, create_lab
from gfctl.adapters.control_lab import ControlLab
from gfctl.rescue import rescue

PKG=Path(__file__).resolve().parents[1]


class Workflows(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=create_lab(Path(self.temp.name))

    def cli(self,*args,body=None):
        out=io.StringIO()
        with contextlib.redirect_stdout(out),contextlib.redirect_stderr(io.StringIO()),patch("sys.stdin",io.StringIO(json.dumps(body))):
            code=main(["--lab",str(self.root),"--json",*args])
        return code,json.loads(out.getvalue())

    def apply(self,args,plan,req):
        return self.cli(*args,"--request-id",req,"--confirm",plan["digest"],body=plan)

    def test_backup_copies_and_new_volume_restore(self):
        code,p=self.cli("backup","create");self.assertEqual(code,0)
        code,done=self.apply(["backup","create"],p,"capture");self.assertEqual(code,0,done)
        backup_id=done["result"]["backup"]
        code,listing=self.cli("backup","list");self.assertIn(backup_id,listing["copies"])
        code,v=self.cli("backup","verify",backup_id);self.assertEqual(code,0,v)
        self.assertFalse(v["restore_tested"])
        code,p=self.cli("backup","restore-plan",backup_id);self.assertEqual(code,0,p)
        code,restored=self.apply(["backup","restore"],p,"restore");self.assertEqual(code,0,restored)
        self.assertEqual(restored["result"]["health"],"synthetic smoke passed")
        self.assertIn(backup_id,[x["id"] for x in rescue(self.root)["backup_candidates"]])
        self.assertEqual(self.cli("backup","verify","unknown")[0],3)

    def test_model_only_control_and_separate_power_provider(self):
        e=Engine(self.root,adapter=ControlLab(self.root))
        with self.assertRaises(Blocked):e.make_plan("shutdown")
        atomic_json(self.root/"work"/"controller-fixture.json",
                    {"kind":"detached-fixture-controller","network":"none","capabilities":["power-on"]})
        for i,k in enumerate(("maintenance-on","maintenance-off","container-restart","nginx-restart","reboot","shutdown","power-on","cleanup")):
            p=e.make_plan(k)
            event=e.apply(p,request_id="req-"+str(i),consent_digest=digest(p))
            self.assertIn("no host command",event["result"]["source"])
        self.assertEqual(e.adapter.observe()["boot"],3)
        self.assertEqual(self.cli("container","show","missing")[0],3)
        self.assertEqual(self.cli("server","status")[1]["value"]["power"],"on")

    def test_parallel_processes_and_replay(self):
        # Two independent unprivileged clients. Busy is allowed; durable completion must exist exactly once.
        e=Engine(self.root)
        p=e.make_plan("app-restart")
        cmd=[sys.executable,"-B","-m","gfctl","--lab",str(self.root),"app","restart","--json","--request-id","same","--confirm",digest(p)]
        def run():
            return subprocess.run(cmd,cwd=PKG,input=json.dumps(p).encode(),capture_output=True,timeout=25)
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes=list(pool.map(lambda _:run(),range(2)))
        self.assertIn(0,[r.returncode for r in outcomes])
        self.assertTrue(all(r.returncode in (0,3) for r in outcomes))
        after=run();self.assertEqual(after.returncode,0,after.stderr)
        self.assertEqual(e.adapter.observe()["generation"],1)
        self.assertEqual([x["phase"] for x in e.events("same")],["intent","succeeded"])

    def test_actual_process_loss_reconciles_matching_effect(self):
        # Exit the disposable child between side effect and result; this is NOT a Linux host reboot.
        e=Engine(self.root);p=e.make_plan("app-restart")
        code="""import os,sys,json
from gfctl.core.engine import Engine,FixtureAdapter
from gfctl.contracts import digest
from pathlib import Path
root=Path(sys.argv[1]);plan=json.load(sys.stdin)
original=FixtureAdapter.execute
def cut(self,action,op,target):
    original(self,action,op,target)
    os._exit(79)
FixtureAdapter.execute=cut
Engine(root).apply(plan,request_id='cut',consent_digest=digest(plan))"""
        r=subprocess.run([sys.executable,"-B","-c",code,str(self.root)],cwd=PKG,input=json.dumps(p).encode(),capture_output=True,timeout=20)
        self.assertEqual(r.returncode,79,r.stderr)
        self.assertEqual(e.events("cut")[-1]["phase"],"intent")
        outcome=e.apply(p,request_id="cut",consent_digest=digest(p))
        self.assertEqual((outcome["phase"],e.adapter.observe()["generation"]),("reconciled",1))
