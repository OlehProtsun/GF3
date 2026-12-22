"""The durable upload ledger is not current offsite availability."""
from contextlib import redirect_stdout
from copy import deepcopy
from datetime import datetime, timedelta
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from gfctl import PROTOCOL, cli
from gfctl.adapters import channel, hourly_offsite as h, offsite_observations as o
from gfctl.core import journal
from gfctl.core.lab import atomic_json
from gfctl.core.service_jobs import DurableService
from gfctl.tui.storage_offsite import offsite_view
from test_hourly_offsite import NOW, t

RUN = "1" * 32
INSTANCE = "2" * 32
REPO = "e" * 64
VM = "61b9500a-e1a6-4766-a34a-b8128b3cfa3d"
DISK = "27921418-410b-4b99-91ec-ae5779399dfc"
BOOT = "734a1e64-a716-4a2d-bd14-c8923468a197"
SCOPE = {"run_id": RUN, "repository_id": REPO, "storage_vm_uuid": VM, "storage_disk_uuid": DISK}
NEW = "b" * 64
OLD = "d" * 64
MISSING = "verified-snapshot-missing"
MARK = "signed-inventory-reconciled"


def evidence(sid=NEW, capture=-600, finish=-550, full=True):
    char = sid[0]
    rid = "op-" + char * 16
    identity = {"operation_id": char * 32, "request_id": rid, "boot_id": BOOT, "actor": "uid-82"}
    bid, manifest = "gf-" + char * 32, "a" * 64
    target = {"component": "append-only-lab-storage", "state": "sealed-transfer", "host_id": "lab-a",
              "instance": INSTANCE, "backup_id": bid, "manifest": manifest, "repository": REPO,
              "restic": "9" * 64, "run_id": RUN, "storage_vm_uuid": VM, "storage_disk_uuid": DISK}
    done = {**identity, "phase": "succeeded", "checkpoint": "observed-effect", "timestamp": t(finish),
            "result": {"action": "offsite-upload", "verification": "VERIFIED", "backup": bid, "snapshot": sid,
                       "manifest": manifest, "full_media": full, "captured_at": t(capture)}}
    intent = {**identity, "phase": "intent", "checkpoint": "accepted-before-effect", "timestamp": t(finish-1),
              "result": {"action": "offsite-upload", "target": target, "plan_digest": "7" * 64, "plan_id": "6" * 32}}
    return done, intent


def inventory(items=(), when=-1, **change):
    return {"kind": "gfctl-storage-observer/1", **SCOPE, "observed_utc": t(when), "reachable": True,
            "used_bytes": 42, "capacity_bytes": 1024, "free_bytes": 950, "snapshot_count": len(items),
            "complete_inventory": True, "snapshots": list(items), **change}


def row(sid, capture, *, verified=True):
    return {"snapshot": sid, "captured_at": t(capture), "verified": verified, "restore_tested": False, "held": False}


class AvailabilityAudit(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home.chmod(0o700)
        (self.home / "work").mkdir(mode=0o700)
        self.witness = {"offsite": {k:v for k,v in SCOPE.items() if k != "run_id"},
                        "offsite_observer_fingerprint": "C" * 40, "offsite_observer_key_sha256": "8" * 64}
        self.conf = {"run_id": RUN, "host_id": "lab-a", "instance": INSTANCE}
        self.old = evidence(OLD, -7500, -7400)
        self.new = evidence()

    def report(self, entries, provider, *, live_journal=False):
        values = [(json.dumps(event), None if intent is None else json.dumps(intent)) for event, intent in entries]
        with patch.object(h, "POLICY", self.home / "unused"), \
             patch.object(h, "installed_policy", return_value={"retention": h.DEFAULT}), \
             patch.object(o, "trusted_file", return_value=json.dumps(self.witness).encode()), \
             patch.object(o, "provider_observation", return_value=provider):
            if live_journal:
                return o.refresh(self.conf, self.home, NOW)
            with patch("gfctl.core.journal.connect") as conn:
                conn.return_value.__enter__.return_value.execute.return_value = values
                return o.refresh(self.conf, self.home, NOW)

    def test_confirmed_empty_inventory_refutes_historical_success_and_explains_it(self):
        report = self.report([self.new], inventory())
        self.assertIsNone(report["rpo"]["verified_capture_age_seconds"])
        self.assertEqual(report["history"]["verified_upload_count"], 1)
        self.assertEqual(report["history"]["last_verified_upload_utc"], t(-550))
        self.assertEqual(report["history"]["missed_hours"], 0)
        self.assertEqual(report["history"]["snapshot_count"], 0)
        self.assertEqual(report["availability"]["state"], "reachable")
        self.assertNotEqual(report["verification"]["stage"], "repository-verified")
        self.assertIn(MISSING, report["alerts"])
        self.assertEqual(report["state"], "stale")
        for snap in (NEW, REPO, DISK, VM):
            self.assertNotIn(snap, json.dumps(report))

    def test_older_retained_point_sets_rpo_then_recovery_clears_the_alert(self):
        report = self.report([self.old, self.new], inventory([row(OLD, -7500)]))
        self.assertEqual(report["rpo"]["verified_capture_age_seconds"], 7500)
        self.assertIn(MISSING, report["alerts"])
        self.assertEqual(report["history"]["last_verified_upload_utc"], t(-550))
        self.assertEqual(report["history"]["missed_hours"], 0)
        again = self.report([self.old, self.new], inventory([row(OLD, -7500), row(NEW, -600)]))
        self.assertEqual(again["rpo"]["verified_capture_age_seconds"], 600)
        self.assertEqual(again["source"]["observation"], MARK)
        self.assertEqual(again["verification"]["stage"], "repository-verified")
        self.assertNotIn(MISSING, again["alerts"])
        self.assertEqual(again["state"], "observed")

    def test_old_incomplete_unbound_or_malformed_cannot_infer_loss_or_present_copy(self):
        datasets = (
            None, inventory(when=-4201), inventory(when=-551), inventory(when=-550),
            inventory(complete_inventory=False), inventory(snapshot_count=2),
            inventory(repository_id="f"*64), inventory(storage_vm_uuid=DISK), inventory(run_id="1"),
            inventory([row(NEW, -600)], complete_inventory="true"),
            inventory([row(NEW,-600),row(NEW,-600)]), inventory([row(NEW,-600,verified="true")]),
            inventory([row(NEW, -600)], reachable=False), inventory([row(NEW, -600)], when=1),
        )
        for observed in datasets:
            with self.subTest(observed=observed):
                report = self.report([self.new], observed)
                self.assertIsNone(report["rpo"]["verified_capture_age_seconds"])
                self.assertNotIn(MISSING, report["alerts"])
        self.witness.clear()
        report = self.report([self.new], inventory([row(NEW, -600)]))
        self.assertIsNone(report["rpo"]["verified_capture_age_seconds"])
        self.assertNotIn(MISSING, report["alerts"])

    def test_intent_provenance_exactly_matches_the_committed_upload(self):
        done, intent = self.new
        bad = [
            None, {**intent,"request_id":"other"},
            {**intent,"actor":"uid-83"},
            {**intent,"operation_id":OLD[:32]}, {**intent,"boot_id":VM}, {**intent,"timestamp":t(-549)},
            {**intent,"checkpoint":"unconfirmed"},
        ]
        for key, value in (("manifest","0"*64),("repository","0"*64),("storage_disk_uuid",VM),
                           ("run_id","8"*32),("instance","8"*32),("component","local")):
            miss=deepcopy(intent)
            miss["result"]["target"][key]=value
            bad.append(miss)
        for start in bad:
            with self.subTest(start=start):
                for provider in (inventory(),inventory([row(NEW,-600)])):
                    report=self.report([(done,start)],provider)
                    self.assertIsNone(report["rpo"]["verified_capture_age_seconds"])
                    self.assertNotIn(MISSING,report["alerts"])
        report=self.report([self.new],inventory([row(NEW,-601)]))
        self.assertIsNone(report["rpo"]["verified_capture_age_seconds"])
        self.assertNotIn(MISSING,report["alerts"])
        report=self.report([self.new],inventory([row(NEW,-600,verified=False)]))
        self.assertIsNone(report["rpo"]["verified_capture_age_seconds"])
        self.assertNotIn(MISSING,report["alerts"])
        report=self.report([evidence(full=False)],inventory([row(NEW,-600)]))
        self.assertIsNone(report["rpo"]["verified_capture_age_seconds"])

    def test_an_older_inventory_may_confirm_older_copy_but_cannot_refute_a_later_upload(self):
        report=self.report([self.old,self.new],inventory([row(OLD,-7500)],when=-551))
        self.assertEqual(report["rpo"]["verified_capture_age_seconds"],7500)
        self.assertNotIn(MISSING,report["alerts"])

    def test_cache_ages_current_evidence_and_does_not_promote_legacy(self):
        witness=self.report([self.old], inventory([row(OLD,-7500)],when=-4199))
        self.assertEqual(witness["rpo"]["verified_capture_age_seconds"],7500)
        newer=o.cached(self.home,NOW+timedelta(seconds=1))
        self.assertEqual(newer["rpo"]["verified_capture_age_seconds"],7501)
        overdue=o.cached(self.home,NOW+timedelta(seconds=2))
        self.assertEqual(overdue["availability"]["state"],"stale")
        self.assertIsNone(overdue["rpo"]["verified_capture_age_seconds"])
        self.assertEqual(overdue["history"]["verified_upload_count"],1)
        legacy=deepcopy(witness)
        legacy["source"]["observation"]="installed-lab-ledger"
        atomic_json(self.home/"work"/o.CACHE, legacy)
        migrated=o.cached(self.home,NOW)
        self.assertIsNone(migrated["rpo"]["verified_capture_age_seconds"])
        self.assertNotEqual(migrated["verification"]["stage"],"repository-verified")
        self.assertEqual(migrated["history"]["last_verified_upload_utc"],t(-7400))

    def test_real_checksum_journal_provides_exact_intent_to_read_only_report(self):
        from gfctl.contracts import digest
        (self.home/"locks").mkdir(mode=0o700)
        journal.initialize(self.home)
        done, intent = self.new
        plan = intent["result"]
        op = done["operation_id"]
        with journal.connect(self.home,write=True) as db:
            db.execute("INSERT INTO requests VALUES(?,?,?,?)",(done["request_id"],
                      digest({"plan_digest":plan["plan_digest"], "actor":done["actor"]}), op, plan["plan_id"]))
            for event in (intent, done):
                fields={k:v for k,v in event.items() if k not in ("operation_id","timestamp")}
                fields.update(writes="unchanged",next_action=None)
                with patch("gfctl.contracts.utcnow",return_value=event["timestamp"]):
                    journal.append(db,op,fields)
        raw_before=(self.home/journal.DB).read_bytes()
        result=self.report([],inventory([row(NEW,-600)]),live_journal=True)
        self.assertEqual(result["rpo"]["verified_capture_age_seconds"],600)
        self.assertEqual(result["source"]["observation"], MARK)
        self.assertEqual(raw_before,(self.home/journal.DB).read_bytes())

    def test_cli_and_tui_show_missing_even_when_historical_upload_exists(self):
        self.report([self.new], inventory())
        svc=object.__new__(DurableService);svc.root=self.home;svc.permit=lambda x:None
        def ask(verb, payload=None):
            return channel.dispatch(svc,{"protocol":PROTOCOL,"verb":verb,"payload":payload or {}},5,{5})
        with patch.object(o,"provider_observation",side_effect=AssertionError("viewer must not probe")), \
             patch("gfctl.core.journal.connect",side_effect=AssertionError("viewer must not scan")), \
             patch("gfctl.adapters.offsite_observations.datetime",wraps=datetime) as clock, \
             patch.object(cli, "service_call", side_effect=ask), redirect_stdout(StringIO()) as output:
            clock.now.return_value=NOW
            self.assertEqual(cli.main(["--service","--json","offsite","observations"]),7)
        data=json.loads(output.getvalue())
        self.assertIn(MISSING,data["alerts"])
        self.assertIsNone(data["rpo"]["verified_capture_age_seconds"])
        for section in ("Offsite Storage","Backup History","Restore Verification"):
            rows={v.key:v for v in offsite_view(data,section,"lab-a").rows}
            self.assertEqual(rows["offsite-missing-copy"].value,"Verified upload absent")
            if section=="Restore Verification":
                self.assertEqual(rows["rpo-observed"].value,"Unknown")


if __name__=="__main__":
    unittest.main()
