"""Real Restic adapter restricted to an explicitly created, empty local synthetic repository.

These capability objects separate workflow responsibilities, not OS identities. Append-only cloud storage
and independent operator credentials must be qualified separately before installing a remote adapter.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess
import uuid

from gfctl.core.backup import manifest_digest, verify
from gfctl.core.backup_fs import (BackupError, digest_file, leaf, mkdir, mutation_lock, need, new_file, no_links, private, read_json,
                                  regular, write_json)

SID = re.compile(r"[0-9a-f]{64}")
STAGES = ("CREATED", "UPLOADED", "VERIFIED", "RESTORE_TESTED")
DEFAULT_TIERS = {"hour": 24, "day": 7, "week": 8, "month": 12}


def capacity(payload_bytes, *, retained, restore_count=1, overlap_count=1, free_margin=.2, measured_unique_ratio=1.):
    need(type(payload_bytes) is int and payload_bytes >= 0 and type(retained) is int and retained > 0
         and type(restore_count) is int and restore_count >= 1 and type(overlap_count) is int and overlap_count >= 1
         and 0 <= free_margin < 1 and 0 < measured_unique_ratio <= 1, "invalid capacity model")
    import math
    return {f"{g}x": math.ceil(payload_bytes * g * (retained * measured_unique_ratio + restore_count + overlap_count)
                                / (1 - free_margin)) for g in (1, 5, 10)}


def _utc(text):
    t = datetime.fromisoformat(text.replace("Z", "+00:00"))
    need(t.tzinfo is not None, "UTC timestamp required")
    return t.astimezone(timezone.utc)


def rpo_seconds(receipts, now):
    available = [_utc(r["captured_at"]) for r in receipts if r.get("stage") in ("VERIFIED", "RESTORE_TESTED")
                 and r.get("available") is True and r.get("complete") is True]
    if not available:
        return None
    age = (now - max(available)).total_seconds()
    need(age >= 0, "capture time in future")
    return age


def retention(items, *, protected, tiers=None):
    """Choose newest capture in each retained UTC bucket; duplicate/missing inventory fails closed."""
    tiers = DEFAULT_TIERS if tiers is None else tiers
    need(set(tiers) <= set(DEFAULT_TIERS) and all(type(n) is int and n >= 1 for n in tiers.values()),
         "invalid retention settings")
    ordered = sorted(items, key=lambda x: (_utc(x["captured_at"]), x["snapshot"]), reverse=True)
    ids = {x["snapshot"] for x in ordered}
    need(ids and len(ids) == len(ordered) and protected <= ids, "incomplete retention inventory")
    keep = {ordered[0]["snapshot"], *protected}
    seen = {key: set() for key in tiers}
    for item in ordered:
        date = _utc(item["captured_at"])
        keys = {"hour": date.strftime("%Y%m%d%H"), "day": date.date(), "week": date.isocalendar()[:2],
                "month": (date.year, date.month)}
        for tier, quota in tiers.items():
            bucket = keys[tier]
            if len(seen[tier]) < quota and bucket not in seen[tier]:
                seen[tier].add(bucket)
                keep.add(item["snapshot"])
    return sorted(ids - keep)


class PendingQueue:
    """Bounded disk queue. Repeated delivery of a known ID is idempotent and a full queue is a visible STOP."""
    def __init__(self, root, limit=24):
        private(root, True)
        self.path = root / "pending.sqlite"
        if not self.path.exists():
            try:
                with new_file(self.path):
                    pass
            except FileExistsError:
                pass
        private(self.path)
        need(type(limit) is int and 1 <= limit <= 10000, "invalid queue bound")
        self.limit = limit
        with closing(sqlite3.connect(self.path)) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS pending(id TEXT PRIMARY KEY, digest TEXT NOT NULL)")
            conn.commit()

    def add(self, bundle_id, pin):
        leaf(bundle_id)
        need(SID.fullmatch(pin), "invalid manifest digest")
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT digest FROM pending WHERE id=?", (bundle_id,)).fetchone()
            if row is not None:
                need(row == (pin,), "queue ID collision")
                return False
            need(conn.execute("SELECT COUNT(*) FROM pending").fetchone()[0] < self.limit, "offsite queue full")
            conn.execute("INSERT INTO pending VALUES(?, ?)", (bundle_id, pin))
            return True

    def acknowledge(self, receipt):
        need(receipt["stage"] == "UPLOADED" and SID.fullmatch(receipt["snapshot"]), "upload ACK missing")
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("DELETE FROM pending WHERE id=? AND digest=?", (receipt["backup_id"], receipt["manifest"]))


class LocalRepository:
    """No remote repository strings, provider configuration, arbitrary argv or inherited process environment."""
    def __init__(self, lab, binary, expected_binary_digest):
        self.lab, self.binary = private(lab, True), no_links(binary)
        regular(binary)
        need(digest_file(binary)[1] == expected_binary_digest, "unqualified Restic executable")
        self.repo, self.evidence = self.lab / "repository", self.lab / "receipts"
        self.key = self.lab / "passphrase.fixture"

    @classmethod
    def initialize(cls, lab, binary, expected_binary_digest):
        self = cls(lab, binary, expected_binary_digest)
        need(not any(lab.iterdir()), "offsite test storage must start empty")
        for d in ("repository", "receipts", "cache", "temp", "fake-home", "restores"):
            mkdir(lab, d)
        with new_file(self.key) as f:
            f.write((secrets.token_urlsafe(32) + "\n").encode())
            f.flush()
            os.fsync(f.fileno())
        self._exec(["init", "--repository-version", "2"])
        config = json.loads(self._exec(["cat", "config"]))
        need(config.get("version") == 2 and SID.fullmatch(config.get("id", "")), "unrecognized Restic repository")
        write_json(self.lab / "identity.json", {"repository_id": config["id"]})
        return self

    def _identity(self):
        enrolled = read_json(private(self.lab / "identity.json"))
        actual = json.loads(self._exec(["cat", "config"]))
        need(actual.get("version") == 2 and actual.get("id") == enrolled["repository_id"], "foreign repository")
        return enrolled["repository_id"]

    def _exec(self, args, *, cwd=None):
        private(self.repo, True)
        private(self.key)
        env = {"HOME": str(self.lab / "fake-home"), "USERPROFILE": str(self.lab / "fake-home"),
               "TEMP": str(self.lab / "temp"), "TMP": str(self.lab / "temp"), "TMPDIR": str(self.lab / "temp"),
               "LANG": "C", "TZ": "UTC", "GOMAXPROCS": "2"}
        if os.name == "nt":
            env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
        args = [str(self.binary), "--repo", str(self.repo), "--password-file", str(self.key),
                "--cache-dir", str(self.lab / "cache"), *args]
        r = subprocess.run(args, cwd=cwd or self.lab, env=env, capture_output=True, timeout=300, check=False,
                           stdin=subprocess.DEVNULL, shell=False)
        if r.returncode:
            # No remote URLs/keys or raw stderr enter receipts.
            raise BackupError("Restic did not complete (exit %d)" % r.returncode)
        return r.stdout.decode("utf-8")

    def snapshot_ids(self):
        rows = json.loads(self._exec(["snapshots", "--json"]))
        need(isinstance(rows, list) and all(SID.fullmatch(x["id"]) for x in rows), "invalid repository inventory")
        ids = {x["id"] for x in rows}
        need(len(ids) == len(rows), "ambiguous duplicate snapshot inventory")
        return ids

    def _receipt(self, sid, stage):
        need(isinstance(sid, str) and SID.fullmatch(sid) and stage in STAGES, "invalid receipt key")
        path = self.evidence / (sid + "-" + stage.lower() + ".json")
        return read_json(private(path))

    def _store(self, receipt):
        p = self.evidence / (receipt["snapshot"] + "-" + receipt["stage"].lower() + ".json")
        try:
            write_json(p, receipt)
        except FileExistsError:
            old = read_json(private(p))
            need(old == receipt, "receipt conflict")
        return receipt

    def uploader(self):
        return Uploader(self)

    def verifier(self):
        return Verifier(self)

    def driller(self):
        return Driller(self)

    def pruner(self):
        return Pruner(self)


class Uploader:
    def __init__(self, repo):
        self._r = repo

    def upload(self, bundle):
        with mutation_lock(self._r.lab):
            self._r._identity()
            return self._upload(bundle)

    def _upload(self, bundle):
        doc, pin = verify(bundle), manifest_digest(bundle)
        output = self._r._exec(["backup", "--json", "--host", "gfctl-disposable-lab", "--tag", doc["backup_id"], "."],
                               cwd=bundle)
        states = [json.loads(x) for x in output.splitlines() if x.strip()]
        final = [x for x in states if x.get("message_type") == "summary"]
        need(len(final) == 1, "no unique upload acknowledgment")
        sid = final[0].get("snapshot_id", "")
        need(SID.fullmatch(sid) and sid in self._r.snapshot_ids(), "snapshot not acknowledged by repository")
        return self._r._store({"stage": "UPLOADED", "snapshot": sid, "backup_id": doc["backup_id"], "manifest": pin,
                               "backup_type": doc["backup_type"], "captured_at": doc["captured_at"], "complete": True})


class Verifier:
    def __init__(self, repo):
        self._r = repo

    def check(self, sid):
        self._r._identity()
        prior = self._r._receipt(sid, "UPLOADED")
        need(sid in self._r.snapshot_ids(), "remote snapshot missing")
        self._r._exec(["check", "--read-data"])
        data = self._r._exec(["dump", sid, "/manifest.json"])
        need(hashlib.sha256(data.encode("utf-8")).hexdigest() == prior["manifest"], "offsite manifest mismatch")
        return self._r._store(dict(prior, stage="VERIFIED"))


class Driller:
    def __init__(self, repo):
        self._r = repo

    def restore(self, sid):
        self._r._identity()
        prior = self._r._receipt(sid, "VERIFIED")
        need(sid in self._r.snapshot_ids(), "verified snapshot missing")
        parent = mkdir(self._r.lab / "restores", "drill-" + uuid.uuid4().hex)
        self._r._exec(["restore", sid, "--target", str(parent), "--verify"])
        verify(parent, prior["manifest"])
        write_json(self._r.evidence / (parent.name + ".json"),
                   {"snapshot": sid, "manifest": prior["manifest"], "directory": parent.name})
        return parent

    def attest(self, sid, restored_bundle, volume, smoke):
        from gfctl.core.backup import DB, _capture_meta
        prior = self._r._receipt(sid, "VERIFIED")
        need(restored_bundle.parent == self._r.lab / "restores" and restored_bundle != volume
             and not volume.is_relative_to(restored_bundle) and not restored_bundle.is_relative_to(volume),
             "independent recovery paths required")
        observed = read_json(private(self._r.evidence / (leaf(restored_bundle.name) + ".json")))
        need(observed == {"snapshot": sid, "manifest": prior["manifest"], "directory": restored_bundle.name},
             "missing independent restore operation evidence")
        d = verify(restored_bundle, prior["manifest"])
        hist, refs = _capture_meta(volume)
        need(hist == d["compatibility"]["ef_prefix"] and all(digest_file(volume / f["name"]) == (f["size"], f["sha256"])
             for f in d["files"]), "independent materialization differs")
        need(callable(smoke) and smoke(volume) is True, "positive isolated local smoke is required")
        # Record when THIS exact snapshot passed THIS physical restore and smoke.
        # Never backdate a preexisting receipt lacking this information.
        completed = datetime.now(timezone.utc).isoformat()
        wanted = dict(prior, stage="RESTORE_TESTED")
        run_path = self._r.evidence / ("passed-" + leaf(restored_bundle.name) + ".json")
        if run_path.exists():
            result = read_json(private(run_path))
            need({k:v for k,v in result.items() if k != "restored_at"} == wanted,
                 "restore smoke receipt bound to another recovery point")
            _utc(result["restored_at"])
        else:
            result = dict(wanted, restored_at=completed)
            write_json(run_path, result)
        # One immutable per-snapshot stage receipt preserves retention and old catalogs.
        # Distinct later physical drills keep distinct timestamps, not the date of the first drill.
        existing = self._r.evidence / (sid + "-restore_tested.json")
        if existing.exists():
            old = self._r._receipt(sid, "RESTORE_TESTED")
            fields = {k:v for k,v in old.items() if k != "restored_at"}
            need(fields == wanted, "restore receipt bound to another recovery point")
            if "restored_at" in old:
                _utc(old["restored_at"])
        else:
            self._r._store(result)
        return result

    def last_result(self, sid):
        prior = self._r._receipt(sid, "VERIFIED")
        want = dict(prior, stage="RESTORE_TESTED")
        found = []
        for p in self._r.evidence.glob("passed-drill-*.json"):
            d = read_json(private(p))
            if d.get("snapshot") != sid:
                continue
            need({k:v for k,v in d.items() if k != "restored_at"} == want, "misbound physical drill receipt")
            found.append((_utc(d["restored_at"]), d))
        return max(found, key=lambda x:x[0])[1] if found else None  # No invented date for legacy receipts.



class Pruner:
    def __init__(self, repo):
        self._r = repo

    def plan(self, *, active_rollback, incidents):
        identity = self._r._identity()
        ids = self._r.snapshot_ids()
        # Missing upload receipts, unknown snapshots/holds, or missing independent drill evidence block all deletion.
        docs = [self._r._receipt(sid, "UPLOADED") for sid in ids]
        known_good, checked = [], []
        for d in docs:
            sid = d["snapshot"]
            if (self._r.evidence / (sid + "-verified.json")).exists():
                need(self._r._receipt(sid, "VERIFIED") == dict(d, stage="VERIFIED"), "invalid verified receipt binding")
                checked.append(d)
            if (self._r.evidence / (sid + "-restore_tested.json")).exists():
                old = self._r._receipt(sid, "RESTORE_TESTED")
                need(d in checked and {k:v for k,v in old.items() if k != "restored_at"} == dict(d, stage="RESTORE_TESTED"),
                     "invalid restored receipt binding")
                if "restored_at" in old:
                    _utc(old["restored_at"])
                known_good.append(d)  # Legacy restore receipts are protected but have no known restore date.
        need(known_good and checked, "no independently restored recovery point")
        keep = {*active_rollback, *incidents, max(known_good, key=lambda x: _utc(x["captured_at"]))["snapshot"],
                max(checked, key=lambda x: _utc(x["captured_at"]))["snapshot"],
                *(d["snapshot"] for d in docs if d["backup_type"] == "pre-release")}
        candidates = retention(docs, protected=keep)
        return {"repository": identity, "inventory": sorted(ids), "protected": sorted(keep),
                "candidates": candidates, "rollback": sorted(active_rollback), "incidents": sorted(incidents)}

    def apply(self, plan, *, approved_digest, active_rollback, incidents):
        with mutation_lock(self._r.lab):
            return self._apply_locked(plan, approved_digest, active_rollback, incidents)

    def _apply_locked(self, plan, approved_digest, active_rollback, incidents):
        # This adapter only models a single private, locally owned repository; production retention has no binding.
        expected = hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        need(expected == approved_digest and plan == self.plan(active_rollback=active_rollback, incidents=incidents),
             "approval or current protections differ from retention plan")
        if plan["candidates"]:
            self._r._exec(["forget", *plan["candidates"]])  # exact reviewed snapshot IDs only
            self._r._exec(["prune"])
        need(self._r.snapshot_ids() == set(plan["inventory"]) - set(plan["candidates"]),
             "post-prune inventory differs from exactly approved changes")
        return len(plan["candidates"])
