"""Persistent release bridge: separate Engine instances, one build, exact consent."""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from contextlib import closing

from gfctl.adapters.oci_lab import Registry
from gfctl.adapters.release_cli import ReleaseAdapter, _open, stage
from gfctl.adapters.release_lab import connect
from gfctl.contracts import digest
from gfctl.core.engine import Engine
from gfctl.core.lab import Blocked, create_lab


class PersistentReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix="gfctl-persistent-release-")
        self.addCleanup(self.temp.cleanup)
        self.root=create_lab(Path(self.temp.name))

    def test_explicit_rehearsal_then_separate_plan_apply_instances_and_idempotent_noop(self):
        with self.assertRaises((ValueError,Blocked)):
            Engine(self.root,adapter=ReleaseAdapter(self.root)).make_plan("deploy")
        stages=stage(self.root)
        self.assertEqual(stages["phase"],"prepared")
        first=_open(self.root)
        self.assertNotEqual(first.state()["active"],stages["image_digest"])
        self.assertFalse(first.has("intent:maintenance"))
        with patch.object(Registry,"build",side_effect=AssertionError("must never rebuild the qualified image")):
            plan=Engine(self.root,adapter=ReleaseAdapter(self.root)).make_plan("deploy")
            self.assertEqual(plan["target"]["stage"],stages["stage"])
            a=ReleaseAdapter(self.root)
            with self.assertRaises(Blocked):
                Engine(self.root,adapter=a).apply(plan,request_id="deploy1",consent_digest="wrong")
            result=Engine(self.root,adapter=a).apply(plan,request_id="deploy1",consent_digest=digest(plan))
            self.assertEqual(result["phase"],"succeeded")
            self.assertEqual(result["result"]["image_digest"],stages["image_digest"])
            self.assertIsNotNone(result["result"]["backup"])
            self.assertEqual(result["result"]["target_builds"],1)
            another=Engine(self.root,adapter=ReleaseAdapter(self.root))
            self.assertEqual(another.apply(plan,request_id="deploy1",consent_digest=digest(plan))["operation_id"],
                             result["operation_id"])
            self.assertTrue(a.reconcile(result["operation_id"],plan["target"]))
            self.assertFalse(a.reconcile("other-op",plan["target"]))
            noop=another.make_plan("deploy")
            self.assertEqual(noop["target"]["state"],"no-op")
            self.assertEqual(another.apply(noop,request_id="deploy2",consent_digest=digest(noop))["result"]["effect"],
                             "already-active")
            final=_open(self.root)
            self.assertEqual(sum(r[2]=="single-runner" for r in final._journal()),1)
            self.assertEqual(stage(self.root)["phase"],"completed")
            with self.assertRaises(Blocked):
                another.make_plan("rollback")

    def test_public_cli_rehearse_plan_apply_and_attach_in_separate_processes(self):
        def call(*args,body=None):
            temp=str(Path(self.temp.name).resolve())
            env={"TMP":temp,"TEMP":temp,"TMPDIR":temp,"HOME":temp,"PYTHONIOENCODING":"utf-8"}
            if "SystemRoot" in os.environ:
                env["SystemRoot"]=os.environ["SystemRoot"]
            result=subprocess.run([sys.executable,"-B","-m","gfctl",*map(str,args),"--json"],
                     cwd=Path(__file__).resolve().parents[1],env=env,input=json.dumps(body) if body else "",
                     capture_output=True,text=True,timeout=60)
            self.assertEqual(result.returncode,0,result.stdout+"\n"+result.stderr)
            return json.loads(result.stdout)
        root=call("lab","init","--parent",self.temp.name)["lab"]
        prepared=call("deploy","rehearse","--lab",root,"--request-id","public-rehearsal")
        self.assertEqual(prepared["result"]["phase"],"prepared")
        first=call("deploy","plan","--lab",root)
        self.assertEqual(first["plan"]["target"]["platform_digest"],prepared["result"]["image_digest"])
        args=("deploy","apply","--lab",root,"--request-id","public-deploy","--confirm",first["digest"])
        done=call(*args,body=first)
        self.assertEqual(done["phase"],"succeeded")
        self.assertEqual(done["result"]["image_digest"],prepared["result"]["image_digest"])
        self.assertEqual(done["result"]["target_builds"],1)
        self.assertEqual(call(*args,body=first)["operation_id"],done["operation_id"])
        attached=call("ops","attach","public-deploy","--lab",root)
        self.assertEqual(attached["events"][-1]["phase"],"succeeded")
        noop=call("deploy","plan","--lab",root)
        self.assertEqual(noop["plan"]["target"]["state"],"no-op")
        again=call("deploy","apply","--lab",root,"--request-id","public-noop","--confirm",noop["digest"],body=noop)
        self.assertEqual(again["result"]["effect"],"already-active")

    def test_changed_database_after_plan_blocks_pre_activation(self):
        stage(self.root)
        a=ReleaseAdapter(self.root)
        plan=Engine(self.root,adapter=a).make_plan("deploy")
        l=_open(self.root)
        with closing(connect(l.path)) as c,c:
            c.execute("INSERT INTO employee VALUES(2,'after-consent')")
        with self.assertRaises((Blocked,ValueError)):
            Engine(self.root,adapter=a).apply(plan,request_id="changed",consent_digest=digest(plan))
        self.assertFalse(l.has("WRITES_MAY_RESUME"))
        self.assertEqual(l.state()["active"],l.old)

    def test_signed_stage_or_previous_image_damage_is_not_ignored(self):
        stage(self.root)
        a=ReleaseAdapter(self.root)
        l=_open(self.root)
        path=l.artifacts/l.old[7:]/"blobs"/l.old[7:]
        with path.open("r+b") as f:
            f.write(b"damaged")
        with self.assertRaises((Blocked,ValueError)):
            a.observe()
        self.assertFalse(l.has("intent:maintenance"))
