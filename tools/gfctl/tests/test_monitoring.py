"""Offline package 07 acceptance: no URLs, credentials, subprocess or live hosts."""
import hashlib
import itertools
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from gfctl.contracts import validate
from gfctl.core.lab import Blocked, atomic_json, create_lab
from gfctl.monitor_drift import COMPONENTS, pin
from gfctl.monitor_signals import SPECS, sample, snapshot, utc
from gfctl.monitor_store import EVENT_LIMIT, HISTORY_LIMIT, STORE, _store
from gfctl.monitoring import (alert_history, check_peer, cli_view, compare_drift, doctor, history,
                             read_drift, read_snapshot, record_log_batch, sample_lab, send_alerts)


T = 1800000000.0


def evidence(now, **fields):
    return {k: {"value": v, "observed_at": utc(now)} for k, v in fields.items()}


def findings(now, **fields):
    return doctor(snapshot("lab-a", evidence(now, **fields), now), now=now)


def matched():
    return {**{k: hashlib.sha256(k.encode()).hexdigest() for k in COMPONENTS},
            "timezone": "UTC", "retention_days": 30}


class MonitorTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = create_lab(Path(self.temp.name))

    def test_reads_have_no_side_effects_and_unknown_is_not_zero(self):
        before = {p.name: p.stat().st_mtime_ns for p in self.root.iterdir()}
        with patch("socket.socket", side_effect=AssertionError), patch("subprocess.Popen", side_effect=AssertionError):
            for _ in range(3):
                view = validate(read_snapshot(self.root, now=T))
                self.assertTrue(all(x["quality"] == "unknown" and x["value"] is None for x in view["signals"].values()))
                self.assertEqual(cli_view("doctor", view, now=T)["state"], "unknown")
                self.assertEqual(cli_view("drift", view, now=T, lab_root=self.root)["state"], "unknown")
                self.assertEqual(history(self.root), [])
            after = {p.name: p.stat().st_mtime_ns for p in self.root.iterdir()}
        self.assertEqual(before, after)
        with self.assertRaises((Blocked, ValueError)):
            read_snapshot(Path(self.temp.name))

    def test_wrong_host_snapshot_is_not_displayed(self):
        atomic_json(self.root / "snapshot.json", snapshot("lab-b", evidence(T, cpu_percent=1), T))
        self.assertIsNone(read_snapshot(self.root, now=T)["signals"]["cpu_percent"]["value"])

    def test_real_readonly_connection_is_not_integrity_or_schema(self):
        path = self.root / "monitor-fixture.sqlite3"
        path.touch(mode=0o600)
        db = sqlite3.connect(path)
        with db:
            db.execute("CREATE TABLE sample(x)")
            db.execute("INSERT INTO sample VALUES (41)")
        db.close()
        before = path.read_bytes()
        v = sample_lab(self.root, now=T)
        self.assertEqual(v["signals"]["db_connectivity"]["value"], "ok")
        self.assertEqual(v["signals"]["db_schema"]["quality"], "unknown")
        self.assertEqual(v["signals"]["db_integrity"]["quality"], "unknown")
        self.assertEqual(path.read_bytes(), before)
        path.write_bytes(b"not-a-database" * 100)
        self.assertEqual(sample_lab(self.root, now=T+46)["signals"]["db_connectivity"]["value"], "fail")

    def test_uncheckpointed_fixture_not_opened_as_complete_database(self):
        path = self.root / "monitor-fixture.sqlite3"
        path.touch(mode=0o600)
        path.write_bytes(b"synthetic-placeholder")
        wal = self.root / "monitor-fixture.sqlite3-wal"
        wal.touch(mode=0o600)
        wal.write_bytes(b"simulated-in-flight-pages")
        view = sample_lab(self.root, now=T)
        self.assertEqual(view["signals"]["db_connectivity"]["quality"], "unavailable")
        self.assertEqual(wal.read_bytes(), b"simulated-in-flight-pages")
        self.assertFalse((self.root / "monitor-fixture.sqlite3-shm").exists())

    def test_corrupt_store_blocks_and_is_not_recreated(self):
        path = self.root / STORE
        path.touch(mode=0o600)
        original = b"corrupt synthetic cache" * 8
        path.write_bytes(original)
        with self.assertRaisesRegex(Blocked, "store unavailable"):
            read_snapshot(self.root, now=T)
        self.assertEqual(path.read_bytes(), original)

    def test_self_declared_good_drift_and_peer_health_are_ignored(self):
        atomic_json(self.root / "monitor-evidence.json", {"signals":evidence(T,
                    manifest_drift="match", external_heartbeat="on_time")})
        view = sample_lab(self.root, now=T)
        for key in ("manifest_drift", "external_heartbeat"):
            self.assertNotEqual(view["signals"][key]["quality"], "fresh")

    def test_three_collectors_share_sampling_due_times(self):
        gate, lock, batches = threading.Barrier(3), threading.Lock(), []
        def source(keys, now):
            with lock:
                batches.append(set(keys))
            return evidence(now, cpu_percent=44, private_health="ok", disk_free_percent=0)
        def run(_):
            gate.wait(timeout=10)
            return sample_lab(self.root, now=T, live=True, producer=source)
        with ThreadPoolExecutor(max_workers=3) as executor:
            views = list(executor.map(run, range(3)))
        self.assertEqual(len(batches), 1)
        self.assertTrue(all(validate(v)["signals"]["disk_free_percent"]["value"] == 0 for v in views))
        sample_lab(self.root, now=T+1, producer=source)
        self.assertEqual(len(batches), 1)
        sample_lab(self.root, now=T+2, live=True, producer=source)
        self.assertEqual(batches[1], {k for k,s in SPECS.items() if s.live})
        sample_lab(self.root, now=T+15, producer=source)
        self.assertEqual(batches[2], {"private_health"})
        self.assertEqual(len(history(self.root)), 1)
        self.assertEqual(read_snapshot(self.root, now=T+20)["signals"]["cpu_percent"]["quality"], "stale")

    def test_bad_evidence_does_not_advertise_freshness_or_echo_secrets(self):
        for record in ({"observed_at": utc(T+3), "value": 20},
                       {"observed_at": utc(T), "value": float("inf")},
                       {"observed_at": utc(T), "value": -1},
                       {"observed_at": utc(T), "value": True},
                       {"observed_at": utc(T), "value": 14, "quality": "error"},
                       {"observed_at": utc(T), "value": 14, "source": "SECRET_INTERNAL_HOSTNAME"}):
            self.assertIsNone(sample("cpu_percent", record, T)["value"])
            self.assertNotIn("SECRET", json.dumps(sample("cpu_percent", record, T)))
        first = sample_lab(self.root, now=T, producer=lambda k,t: evidence(t, private_health="ok"))
        second = sample_lab(self.root, now=T+16, producer=lambda k,t: {})
        self.assertEqual(first["signals"]["private_health"]["quality"], "fresh")
        self.assertEqual(second["signals"]["private_health"]["observed_at"], utc(T))
        self.assertEqual(second["signals"]["private_health"]["quality"], "stale")

    def test_observation_source_and_time_never_merge_distinct_checks(self):
        f = {x["code"]: x for x in findings(T, private_health="ok", public_health="fail",
             upload_age_s=23, guard_scan="ok", guard_skip="maintenance", ef_lock="active")}
        for x in f.values():
            self.assertTrue({"code", "severity", "observed_at", "source", "explanation",
                             "consequence", "next_step", "requires_approval"} <= x.keys())
        self.assertEqual(f["HEALTH_DISAGREES"]["severity"], "warning")
        self.assertEqual(f["RESTORE_VERIFIED"]["severity"], "unknown")
        self.assertEqual(f["GUARD_RELOAD"]["severity"], "unknown")
        self.assertEqual(f["GUARD_SCAN"]["severity"], "ok")
        self.assertEqual(f["GUARD_SKIP"]["severity"], "info")
        self.assertEqual(f["EF_LOCK"]["severity"], "info")
        self.assertTrue(f["EF_LOCK"]["requires_approval"])
        old = snapshot("lab-a", evidence(T, private_health="ok"), T)
        self.assertEqual(next(x for x in doctor(old, now=T+31) if x["code"] == "PRIVATE_HEALTH")["severity"], "unknown")

    def test_drift_pinned_coverage_permitted_unavailable_tamper_no_secrets(self):
        expected = matched()
        actual = dict(expected, timezone="Europe/Warsaw", guard="SECRET", nginx="b"*64, randomSecretApiKey="SECRET")
        del actual["systemd"]
        rep = compare_drift(expected, actual, pinned_sha256=pin(expected), timestamp=utc(T))
        states = {x["component"]: x["status"] for x in rep["rows"]}
        self.assertEqual(rep["state"], "different")
        self.assertEqual([states[k] for k in ("nginx","guard","systemd","timezone","compose")],
                         ["different", "unknown", "unavailable", "allowed_local", "match"])
        self.assertNotIn("SECRET", json.dumps(rep)); self.assertNotIn("randomSecret", json.dumps(rep))
        tampered = dict(expected, scripts="1"*64)
        self.assertFalse(compare_drift(tampered, actual, pinned_sha256=pin(expected))["identity_verified"])
        self.assertEqual(compare_drift(None, actual, pinned_sha256=None)["state"], "unknown")

    def test_readonly_drift_inventories_expire_and_no_update(self):
        expected = matched()
        atomic_json(self.root/"monitor-manifest.json", {"components":expected})
        atomic_json(self.root/"monitor-pin.json", {"sha256":pin(expected)})
        atomic_json(self.root/"monitor-inventory.json", {"observed_at":utc(T), "components":expected})
        self.assertEqual(read_drift(self.root, now=T)["state"], "match")
        self.assertEqual(read_drift(self.root, now=T+121)["state"], "unavailable")
        self.assertFalse((self.root/STORE).exists())

    def test_alert_dedup_escalation_cooldown_recovery_stale_and_maintenance(self):
        def send(t, **vals):
            return send_alerts(self.root, findings(t, **vals), maintenance=True, cooldown=10, now=t)
        self.assertEqual([a["transition"] for a in send(T, disk_free_percent=10, private_health="fail")], ["opened"])
        self.assertEqual(send(T+1, disk_free_percent=10), [])
        self.assertEqual([a["transition"] for a in send(T+2, disk_free_percent=1)], ["escalated"])
        self.assertEqual(send(T+5), [])
        self.assertEqual([a["transition"] for a in send(T+12, disk_free_percent=1)], ["reminder"])
        self.assertEqual(send_alerts(self.root, findings(T, disk_free_percent=99), now=T+121), [])
        self.assertEqual([a["transition"] for a in send(T+122, disk_free_percent=99)], ["recovered"])
        self.assertEqual(send(T+123, disk_free_percent=99), [])
        self.assertEqual(len(alert_history(self.root)), 4)
        self.assertNotIn("PRIVATE_HEALTH", json.dumps(alert_history(self.root)))
        with self.assertRaises(ValueError):
            send_alerts(self.root, [], sink="https://invalid.invalid")
        self.assertEqual(send_alerts(self.root, [], sink="off"), [])

    def test_parallel_alert_ticks_emit_only_one_atomic_open_record(self):
        f = findings(T, db_integrity="fail")
        with ThreadPoolExecutor(max_workers=3) as pool:
            got = list(pool.map(lambda _: send_alerts(self.root, f, now=T), range(3)))
        self.assertEqual(sum(map(len, got)), 1)
        self.assertEqual(alert_history(self.root)[0]["code"], "SQLITE_INTEGRITY")

    def test_log_burst_is_bounded_and_unrecognized_content_never_persists(self):
        for _ in range(6):
            result = record_log_batch(self.root, itertools.chain(["password=SECRET"], itertools.repeat("collector_tick")), now=T)
            self.assertEqual(result, {"accepted":127, "clipped":True})
        with _store(self.root, False) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM logs").fetchone()[0], EVENT_LIMIT)
        self.assertNotIn(b"SECRET", (self.root/STORE).read_bytes())
        self.assertLess((self.root/STORE).stat().st_size, 32*1024**2)

    def test_history_is_sparse_bounded_and_read_in_chronological_order(self):
        for i in range(HISTORY_LIMIT+2):
            sample_lab(self.root, now=T+60*i, producer=lambda keys,t: evidence(t, disk_free_percent=19))
        rows = history(self.root, limit=99999)
        self.assertEqual(len(rows), HISTORY_LIMIT)
        self.assertEqual(rows[0]["timestamp"], utc(T+120))
        self.assertLess((self.root/STORE).stat().st_size, 32*1024**2)

    def test_peer_disappearance_detected_only_by_separate_fixture_observer(self):
        b = create_lab(Path(self.temp.name), host="lab-b")
        self.assertEqual(check_peer(b, now=T)["quality"], "unknown")
        atomic_json(b/"monitor-peer-inbox.json", {"host_id":"lab-a", "last_observed_at":utc(T)})
        self.assertEqual(check_peer(b, now=T+89)["value"], "on_time")
        self.assertEqual(check_peer(b, now=T+91)["value"], "missing")
        with self.assertRaises(ValueError):
            check_peer(self.root, expected_host="lab-a", now=T)

    def test_insecure_hardlink_rejected_and_target_unmodified(self):
        outside = Path(self.temp.name)/"elsewhere"
        outside.write_bytes(b"outside")
        try:
            os.link(outside, self.root/STORE)
        except OSError:
            self.skipTest("hard links unavailable in this filesystem")
        with self.assertRaises((Blocked, ValueError)):
            sample_lab(self.root, now=T)
        self.assertEqual(outside.read_bytes(), b"outside")
