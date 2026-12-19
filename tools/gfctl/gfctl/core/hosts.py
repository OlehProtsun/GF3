"""Host-scoped plans and a *model* of two-node cutover; no SSH, DNS, registry or VM connector."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import uuid

from gfctl.contracts import record
from .backup_fs import need, new_file, private

PROFILES = {"lab-a": "lab", "lab-b": "lab", "staging": "example", "production-example": "example"}
SCENARIOS = {"new", "disk-loss", "planned-move"}
BOOT = ["operator_console", "disposable_vm_uuid", "matching_inventory_pin", "supported_ubuntu", "offline_sources",
        "cpu_ram_disk", "local_signed_artifact", "pinned_image_available", "delivery_fenced", "volume_owned_or_empty"]
MOVE = ["isolated_target", "independent_restore", "private_health", "fence_both_old_writers_and_senders",
        "final_capture", "new_target_attestation", "traffic_and_dns_cache_probe", "durable_writes_may_resume"]


def _plan(action, host, target, required):
    need(host in PROFILES and all(x in PROFILES for x in target.get("hosts", [])), "unknown profile")
    inactive = any(PROFILES[x] != "lab" for x in [host, *target.get("hosts", [])])
    return record("OperationPlan", id="op-" + uuid.uuid4().hex, action=action, host_id=host,
                  environment="demo" if inactive else "lab", current={"host_observations": "unknown"},
                  target=target, preconditions={k: "unverified" for k in required},
                  risks=["new-volume initialization", "split writer", "delivery duplication"],
                  policy={"apply": "blocked" if inactive else "plan-only until separately witnessed VM checks",
                          "bulk": False, "example_profile": inactive},
                  consent={"state": "not_granted", "bind": ["host", "target", "release", "volume", "vm_identity", "expiry"]},
                  expires_at=(datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat())


def plan_bootstrap(host, scenario="new"):
    need(scenario in SCENARIOS, "unknown bootstrap scenario")
    return _plan("bootstrap", host, {"hosts": [host], "scenario": scenario}, BOOT)


def plan_move(source, target):
    need(source != target, "source and destination must differ")
    return _plan("migrate", source, {"hosts": [target], "scenario": "planned-move"}, BOOT + MOVE)


def volume_decision(*, scenario, empty, owned_identity=None, expected_identity=None, restored=False):
    """Pure policy; the executor obtains emptiness, identity and recovery evidence itself."""
    need(scenario in SCENARIOS and type(empty) is bool, "unknown volume")
    if not empty and not (expected_identity and owned_identity == expected_identity):
        return "STOP_FOREIGN_VOLUME"
    if scenario in ("disk-loss", "planned-move") and (empty or not restored):
        return "RESTORE_ONLY_NO_EMPTY_DB"
    return "PLANNED_NEW_INSTALL" if empty else "ALREADY_OWNED"


class CutoverLab:
    """Single disposable controller ledger simulates two fenced hosts, delayed DNS and duplicate delivery.

    This is not a distributed lease or evidence a hypervisor fenced a VM. Without independent fencing
    and a durable external authority, real migration remains blocked.
    """
    def __init__(self, path: Path, source="lab-a", target="lab-b"):
        need(PROFILES.get(source) == PROFILES.get(target) == "lab" and source != target, "two distinct lab hosts required")
        self.path, self.source, self.target = path, source, target
        private(path.parent, True)
        if not path.exists():
            with new_file(path):
                pass
        private(path)
        with closing(sqlite3.connect(path)) as c, c:
            c.execute("CREATE TABLE IF NOT EXISTS cutover(id INTEGER PRIMARY KEY CHECK(id=1), src, dst, stage)")
            c.execute("CREATE TABLE IF NOT EXISTS deliveries(id TEXT PRIMARY KEY, dst TEXT NOT NULL)")
            c.execute("INSERT OR IGNORE INTO cutover VALUES(1,?,?,'source-live')", (source, target))
            need(c.execute("SELECT src,dst FROM cutover").fetchone() == (source, target), "profile mismatch")

    def state(self):
        with closing(sqlite3.connect(self.path)) as c:
            return c.execute("SELECT stage FROM cutover WHERE id=1").fetchone()[0]

    def _transition(self, prior, next_stage, witness):
        need(witness is True, "positive isolated evidence required")
        with closing(sqlite3.connect(self.path)) as c, c:
            changed = c.execute("UPDATE cutover SET stage=? WHERE id=1 AND src=? AND dst=? AND stage=?",
                                (next_stage, self.source, self.target, prior)).rowcount
            need(changed == 1, "stale or out-of-order host transition")

    def fence_source(self, *, write_blocked, senders_stopped):
        self._transition("source-live", "source-fenced", write_blocked is True and senders_stopped is True)

    def verify_target(self, *, final_point_restored, private_smoke_passed):
        self._transition("source-fenced", "target-private", final_point_restored is True and private_smoke_passed is True)

    def switch_traffic(self, *, both_routes_accounted):
        self._transition("target-private", "traffic-readonly", both_routes_accounted)

    def resume_target(self, *, durable_boundary):
        # Durable transaction makes source permanently stale *before* this model accepts new writes.
        self._transition("traffic-readonly", "writes-may-resume", durable_boundary)

    def abort_before_writes(self):
        with closing(sqlite3.connect(self.path)) as c, c:
            r = c.execute("UPDATE cutover SET stage='source-live' WHERE id=1 AND stage IN "
                          "('source-fenced','target-private','traffic-readonly')").rowcount
            need(r == 1, "unsafe rollback: target writes may have resumed")

    def writable(self, host):
        return (host, self.state()) in ((self.source, "source-live"), (self.target, "writes-may-resume"))

    def deliver(self, host, event):
        with closing(sqlite3.connect(self.path)) as c, c:
            c.execute("BEGIN IMMEDIATE")
            stage = c.execute("SELECT stage FROM cutover").fetchone()[0]
            need((host, stage) in ((self.source, "source-live"), (self.target, "writes-may-resume")),
                 "sender fenced")
            return c.execute("INSERT OR IGNORE INTO deliveries VALUES(?,?)", (event, host)).rowcount == 1
