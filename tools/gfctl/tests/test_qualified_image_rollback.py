"""Public CLI and independent fixture DB reads. Never a real Docker or VM claim."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from gfctl.adapters.release_cli import _open, stage
from gfctl.adapters.release_lab import connect
from gfctl.adapters.rollback_lab import RollbackAdapter, qualify
from gfctl.contracts import digest
from gfctl.core.engine import Engine
from gfctl.core.lab import Blocked, create_lab

class ImageRollbackTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix="gfctl-image-only-")
        self.addCleanup(self.temp.cleanup)
        self.root=None

    def cli(self,*args,body=None,code=0):
        tmp=self.temp.name
        env={k:tmp for k in ("TMP","TEMP","TMPDIR","HOME")}
        env["PYTHONIOENCODING"]="utf-8"
        if "SystemRoot" in os.environ: env["SystemRoot"]=os.environ["SystemRoot"]
        reply=subprocess.run([sys.executable,"-B","-m","gfctl",*map(str,args),*(["--lab",str(self.root)] if self.root else []),"--json"],
              cwd=Path(__file__).resolve().parents[1],env=env,input=json.dumps(body) if body else "",
              capture_output=True,text=True,timeout=60)
        self.assertEqual(code,reply.returncode,reply.stdout+" "+reply.stderr)
        return json.loads(reply.stdout)

    def deploy(self,compatible=True):
        self.root=Path(self.cli("lab","init","--parent",self.temp.name,*(["--release-fixture","same-schema"] if compatible else []))["lab"])
        self.cli("deploy","rehearse","--request-id","rh")
        p=self.cli("deploy","plan")
        self.cli("deploy","apply","--confirm",p["digest"],"--request-id","deploy",body=p)
        return _open(self.root)

    def test_same_schema_public_cli_returns_only_the_pinned_image_and_retains_new_committed_data(self):
        l=self.deploy()
        with closing(connect(l.path)) as writer,writer:
            writer.execute("INSERT INTO lab_notes(message) VALUES('unique-after-marker-1234')")
        with closing(connect(l.path,ro=True)) as reader:
            self.assertEqual(reader.execute("SELECT COUNT(*) FROM lab_notes WHERE message='unique-after-marker-1234'").fetchone(),(1,))
        from gfctl.core import backup
        from gfctl.core.backup_fs import mkdir,new_file
        folder=l.path.parent/backup.MEDIA
        if not folder.exists(): folder=mkdir(l.path.parent,backup.MEDIA)
        artifact=folder/("a"*32+".gif")
        with new_file(artifact) as handle: handle.write(bytes.fromhex("47494638396101000100800000000000ffffff21f90401000000002c00000000010001000002024401003b"))
        media_hash=hashlib.sha256(artifact.read_bytes()).digest()
        initial=l.binding()
        original=hashlib.sha256(l.path.read_bytes()).digest()
        self.assertIn("rollback qualify",self.cli("rollback","plan",code=3)["reasons"][0])
        self.assertEqual(self.cli("rollback","qualify")["qualification"],"image-only, synthetic fixture")
        plan=self.cli("rollback","plan")
        self.assertEqual(plan["plan"]["target"]["platform_digest"],l.old)
        self.assertTrue(plan["release_evidence"]["rollback_image_allowed"])
        self.cli("rollback","apply","--confirm","bad","--request-id","denied",body=plan,code=3)
        final=self.cli("rollback","apply","--confirm",plan["digest"],"--request-id","rollback1",body=plan)
        self.assertEqual(final["phase"],"succeeded")
        self.assertFalse(final["result"]["restored_database"] or final["result"]["down_executed"])
        self.assertEqual((l.binding().volume_id,l.binding().database,l.binding().media),(initial.volume_id,initial.database,initial.media))
        self.assertEqual(hashlib.sha256(l.path.read_bytes()).digest(),original)
        self.assertEqual(hashlib.sha256(artifact.read_bytes()).digest(),media_hash)
        self.assertEqual(l.state()["active"],l.old)
        live=self.cli("deploy","status")["release_evidence"]
        self.assertTrue(live["journal_verified"])
        self.assertTrue(live["durable_write_boundary"])
        self.assertEqual(live["image_rollback"],{"operation":final["operation_id"],"phase":"complete"})
        with closing(connect(l.path,ro=True)) as verifier:
            self.assertEqual(verifier.execute("SELECT COUNT(*) FROM lab_notes WHERE message='unique-after-marker-1234'").fetchone(),(1,))
        again=self.cli("rollback","apply","--confirm",plan["digest"],"--request-id","rollback1",body=plan)
        self.assertEqual(again["operation_id"],final["operation_id"])

    def test_incompatible_history_is_precise_and_never_uses_saved_db(self):
        l=self.deploy(compatible=False)
        before=l.binding()
        report=self.cli("rollback","plan",code=3)
        self.assertIn("rejects current schema/history",report["reasons"][0])
        self.cli("rollback","qualify",code=3)
        self.assertEqual(before,l.binding())
        self.assertEqual(l.state()["active"],l.new)

    def test_changed_rows_and_damaged_prior_image_invalidate_fresh_proof(self):
        l=self.deploy();self.cli("rollback","qualify");plan=self.cli("rollback","plan")
        with closing(connect(l.path)) as c,c: c.execute("INSERT INTO lab_notes(message) VALUES('new-after-proof')")
        self.cli("rollback","apply","--confirm",plan["digest"],"--request-id","stale",body=plan,code=3)
        self.assertEqual(l.state()["active"],l.new)
        self.cli("rollback","qualify")
        blob=l.artifacts/l.old[7:]/"blobs"/l.old[7:]
        with blob.open("r+b") as f: f.write(b"x")
        self.cli("rollback","plan",code=3)
        self.assertEqual(l.state()["active"],l.new)

    def test_qualified_but_expired_evidence_requires_a_new_private_probe(self):
        l=self.deploy();self.cli("rollback","qualify");before=l.binding()
        with patch("gfctl.adapters.rollback_lab.time.time",return_value=time.time()+86401):
            with self.assertRaisesRegex(Blocked,"expired"):
                Engine(self.root,adapter=RollbackAdapter(self.root)).make_plan("rollback")
        self.assertEqual(l.binding(),before)

    def test_fenced_failure_after_marker_never_restores_or_downs(self):
        # The independent fixture adapter already simulated a proxy 503 and acknowledged post-marker row.
        from gfctl.core.lab import atomic_json,open_lab
        r=create_lab(Path(self.temp.name))
        atomic_json(r/"release-fixture-profile.json",{"instance":open_lab(r)["instance"],"new_fixture":"same-schema"})
        stage(r);l=_open(r)
        self.assertEqual(l.run("public-health-after-write",staged_consent={"accepted":True,"plan":l.plan.seal(),"time":time.time()})["outcome"],"RECOVERY_REQUIRED")
        self.assertFalse(l.state()["writers"])
        frozen=l.binding();qualify(r)
        runner=Engine(r,adapter=RollbackAdapter(r));plan=runner.make_plan("rollback")
        with patch("gfctl.core.backup.materialize",side_effect=AssertionError("must not restore")):
            out=runner.apply(plan,request_id="recover-image",consent_digest=digest(plan))
        self.assertEqual(out["phase"],"succeeded")
        self.assertEqual(l.binding().database,frozen.database)
        self.assertEqual(l.state()["active"],l.old)
