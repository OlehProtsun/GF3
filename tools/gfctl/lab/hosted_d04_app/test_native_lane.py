from copy import deepcopy
import os
from pathlib import Path
import subprocess
import re
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

import run_native as lane
import guest_checks as guest
from guest_checks import prove_rows
from test_source_app_witness import Fixture

RUN = "1" * 32
BOOT = "a432bbbb-dccc-4e51-83e4-8aa5c51e9aae"
VM = "abcdef01-4567-489a-bcde-123456789012"
OP = "2" * 32
BACKUP = "gf-" + "3" * 32
PIN = "a" * 64
RID = "native-d04-full-" + RUN


class Contracts(unittest.TestCase):
    def test_only_bounded_stage_and_status_escape_the_ssh_readback(self):
        prefix = "gfctl-lab fixed lab request failed (rc=3): "
        tag = "GFCTL_ENROLL_DATA_HEALTH_VERIFICATION:503"
        ssh_allowlist = rb"^GFCTL_ENROLL_[A-Z_]{1,48}(?::[0-9]{1,3})?$"
        self.assertIsNotNone(re.fullmatch(ssh_allowlist, tag.encode("ascii")))
        self.assertIsNone(re.fullmatch(ssh_allowlist, tag.replace("DATA", "D04").encode("ascii")))
        self.assertEqual(lane.guest_refusal(ValueError(prefix + tag)), tag)
        for noisy in (tag + " unexpected text", tag + "\nextra", tag.replace("HEALTH", "UNREVIEWED"),
                      tag.replace("503", "600"), "another host failure"):
            self.assertIsNone(lane.guest_refusal(ValueError(prefix + noisy)))
        self.addCleanup(guest.phase, "GRANT")
        guest.phase("READY")
        self.assertEqual(guest.refusal(ValueError("unapproved private material")), "GFCTL_ENROLL_DATA_READY_VERIFICATION")
        for stage in ("FIXTURE_ROOT", "FIXTURE_NAME", "FIXTURE_PASSWORD", "FIXTURE_SEED", "TLS_PIN"):
            guest.phase(stage)
            typed = guest.refusal(ValueError("never emit a credential or path"))
            self.assertIsNotNone(re.fullmatch(ssh_allowlist, typed.encode("ascii")))
            self.assertEqual(lane.guest_refusal(ValueError(prefix + typed)), typed)

    def test_portable_export_is_opt_in_and_requires_signed_recipient(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(lane.prepare_portable(Path("unused")))
        with patch.dict(os.environ, {"GFCTL_D04_PORTABLE":"unsafe"}, clear=True):
            with self.assertRaises(ValueError):
                lane.prepare_portable(Path("unused"))
        fixed = {"run_id":RUN, "boot_id":BOOT, "vm_uuid":VM,"release":lane.APP}
        fixture = {"body":b"", "grant":b"", "admin":b"", "signature":b"", "mode":"export-chunk",
                   "report":{}, "backup_id":BACKUP, "manifest_sha256":PIN, "part":"manifest","offset":0}
        self.addCleanup(guest.phase, "GRANT")
        with patch.object(guest,"check_grant",return_value=({},fixed)), \
             patch.object(guest,"inspect_copy",side_effect=AssertionError("not enrolled by signed opt-in")):
            with self.assertRaises(ValueError):
                guest.main(fixture)

    def small_fixture_paths(self):
        top = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        src, dst = top / "gf3-r3-hosted-input", top / "gf3-r4-kvm" / "cd"
        src.mkdir(mode=0o700)
        dst.parent.mkdir(mode=0o700)
        dst.mkdir(mode=0o700)
        self.enterContext(patch.object(lane, "RUNNER_ROOT", top))
        self.enterContext(patch.dict(os.environ, {"RUNNER_TEMP": str(top)}))
        return src, dst

    @unittest.skipUnless(sys.platform == "linux", "native POSIX link/mode semantics")
    def test_only_three_bounded_fixture_files_stage_as_exact_single_links(self):
        src, dst = self.small_fixture_paths()
        for name in sorted(lane.SMALL_SYNTHETIC):
            original, copy = src / name, dst / name
            original.write_bytes(b"synthetic-only fixture")
            original.chmod(0o600)
            lane.copy_fixture(original, copy)
            self.assertEqual(copy.read_bytes(), original.read_bytes())
            self.assertEqual((copy.stat().st_nlink, copy.stat().st_mode & 0o777), (1, 0o400))
            self.assertNotEqual(copy.stat().st_ino, original.stat().st_ino)
            with self.assertRaises(FileExistsError):
                lane.copy_fixture(original, copy)

    @unittest.skipUnless(sys.platform == "linux", "native POSIX link/mode semantics")
    def test_refuses_alias_oversize_mutable_and_unlisted_fixture_sources(self):
        src, dst = self.small_fixture_paths()
        outside = src / "unlisted"
        outside.write_bytes(b"synthetic")
        with self.assertRaises(ValueError):
            lane.copy_fixture(outside, dst / outside.name)
        name = src / "manager-name"
        name.write_bytes(b"x" * 513)
        with self.assertRaises(ValueError):
            lane.copy_fixture(name, dst / name.name)
        name.write_bytes(b"synthetic")
        name.chmod(0o666)
        with self.assertRaises(ValueError):
            lane.copy_fixture(name, dst / name.name)
        name.chmod(0o600)
        os.link(name, outside.with_name("alternate-link"))
        with self.assertRaises(ValueError):
            lane.copy_fixture(name, dst / name.name)
        linked = src / "manager-password"
        linked.symlink_to(outside)
        with self.assertRaises(OSError):
            lane.copy_fixture(linked, dst / linked.name)
        self.assertEqual(list(dst.iterdir()), [])

    def test_exact_native_harness_has_narrow_hooks_and_no_source_edit(self):
        path = Path("harness") / lane.CONTROLLER
        before = path.read_bytes()
        original = subprocess.check_output(["git", "-C", "harness", "show", "d571ddd27ec9f6216f2840b6970cbb5b92ee861a:" + lane.CONTROLLER])
        body = lane.splice(original)
        self.assertIn("bytes after importing authenticated stock slots", body)
        self.assertIn("terminal qualification absent", body)
        self.assertIn("expected_extra[str(signed)]=True", body)
        self.assertIn("sudo systemctl poweroff", body)
        self.assertIn("__d04_stage(d,state,proof(b1))", body)
        self.assertIn('if n in ("manager-name","manager-password","fixture.json"):__d04_copy_fixture(src,i/n)', body)
        self.assertIn("else:os.link(src,i/n)", body)
        compile(body, str(path), "exec")
        self.assertEqual(path.read_bytes(), before)
        with self.assertRaises(ValueError):
            lane.splice(original + b"\n")

    def test_install_receipt_on_same_enrolled_host_boot_and_image(self):
        c = dict(run=RUN, instance="d"*32, installation_id=VM, volume_id="vol-"+RUN, r4_recovery_data_lane=lane.LANE)
        m = dict(boot_id=BOOT, vm_uuid=VM, tool_sha=lane.PRODUCT, app_sha=lane.APP, oci_platform_digest=lane.OCI,
                 manifest_sha256=PIN, wheel_sha256="b"*64)
        f = {"boot_id":BOOT}
        proof = {"boot_id":BOOT,"vm_uuid":VM}
        term = {"status":"installed","run_id":RUN,"host_id":"lab-a","installation_id":VM,"volume_id":c["volume_id"],
                "image_digest":lane.OCI,"private_healthy":True,"proxy_healthy":True,"approved_plan_sha256":PIN,"container_id":"c"*64}
        self.assertEqual(lane.verify_install(c,m,f,proof,term), (RUN, BOOT, VM, "d"*32))
        for obj,key in [(c,"r4_recovery_data_lane"),(m,"tool_sha"),(proof,"boot_id"),(term,"container_id"),(term,"private_healthy")]:
            prev=obj[key]
            try:
                obj[key]=None
                with self.assertRaises(ValueError):
                    lane.verify_install(c,m,f,proof,term)
            finally:
                obj[key]=prev

    def fake_job(self, fault=None):
        target = {"run_id":RUN,"boot_id":BOOT,"release":lane.APP,"image_digest":lane.OCI}
        plan = dict(action="backup",host_id="lab-a",target={"source_identity":target},summary="Bäckup")
        plan_pin = lane.sha(lane.raw(plan).rstrip(b"\n"))
        events = []
        checkpoints = []
        def client(args, blob=None):
            events.append(args)
            if args == ["backup","create"]:
                p = deepcopy(plan)
                if fault == "wrong-source":
                    p["target"]["source_identity"]["image_digest"] = "sha256:" + "d"*64
                d = lane.sha(lane.raw(p).rstrip(b"\n")) if fault != "bad-digest" else "0"*64
                return 0,{"mode":"plan-only","digest":d,"plan":p}
            if args[:2] == ["backup","create"]:
                self.assertEqual(checkpoints,[{"plan_sha256":plan_pin,"request_id":RID}])
                self.assertEqual(args,["backup","create","--request-id",RID,"--confirm",plan_pin])
                self.assertEqual(blob,lane.raw({"mode":"plan-only","digest":plan_pin,"plan":plan}))
                if fault == "no-ack":
                    raise TimeoutError("lost submit")
                return 0,{"operation_id":OP}
            if args == ["ops","show",OP]:
                if events.count(args)==1:
                    return 7,{"state":"RUNNING","terminal":False,"request_id":RID,"operation_id":OP}
                return 0,{"state":"RECOVERY_REQUIRED" if fault == "ambiguous" else "SUCCEEDED",
                          "terminal":True,"request_id":RID,"operation_id":OP,
                          "event":{"boot_id":BOOT,"result":{"stage":"CREATED","backup":BACKUP,"manifest_digest":PIN,
                                      "full_media":True,"offsite":False,"restore_tested":False}}}
            self.assertEqual(args,["backup","verify",BACKUP])
            return 0,{"backup":BACKUP,"verified_manifest":"f"*64 if fault=="verify" else PIN,"files":3,"restore_tested":False}
        return client,checkpoints,target,events,plan_pin

    def test_stock_backup_plan_one_submit_reconnect_then_independent_verify(self):
        client, marks, target, events, plan_pin = self.fake_job()
        self.assertEqual(lane.get_job(client, marks.append, target, RID, delay=lambda _: None),(BACKUP,PIN,OP,plan_pin,3))
        self.assertEqual(sum(args[:3] == ["backup","create","--request-id"] for args in events),1)
        self.assertEqual(events.count(["ops","show",OP]),2)
        self.assertEqual(events[-1],["backup","verify",BACKUP])

    def test_no_submission_on_invalid_plan_and_no_replay_after_failure(self):
        for fault, submits in [("wrong-source",0),("bad-digest",0),("no-ack",1),("ambiguous",1),("verify",1)]:
            with self.subTest(fault=fault):
                client, marks, target, events, _ = self.fake_job(fault)
                with self.assertRaises((ValueError,TimeoutError)):
                    lane.get_job(client, marks.append, target, RID, delay=lambda _: None)
                self.assertEqual(sum(args[:3] == ["backup","create","--request-id"] for args in events),submits)

    def test_manifest_readback_requires_both_committed_application_coordinates(self):
        m = Fixture()
        result = m.witness()
        import json
        with sqlite3.connect(":memory:") as sql:
            sql.executescript('CREATE TABLE "__EFMigrationsHistory" (id);'
                              "CREATE TABLE communication_message (id INTEGER, title TEXT, gif_attachment_json TEXT);")
            sql.executemany('INSERT INTO "__EFMigrationsHistory" VALUES (?)',[(j,) for j in range(90)])
            sql.executemany("INSERT INTO communication_message VALUES(?,?,?)",
                            [(r["id"],r["title"],json.dumps(r["gif"])) for r in m.rows])
            prove_rows(sql,result)
            sql.execute("UPDATE communication_message SET title='substituted' WHERE id=?",(result["new"]["row_id"],))
            with self.assertRaises(ValueError):
                prove_rows(sql,result)


if __name__ == "__main__":
    unittest.main()
