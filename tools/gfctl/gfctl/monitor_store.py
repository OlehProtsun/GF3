"""A bounded SQLite cache and local-only alert/event sink shared by all viewers.

No background thread, networking, subprocess or daemon is started by any entrypoint.
"""
from __future__ import annotations

import itertools
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .core.lab import Blocked, open_lab, private_path
from .monitor_doctor import RULE_BY_CODE
from .monitor_drift import small_json
from .monitor_signals import INSTALLED_ONLY, SPECS, epoch, sample, snapshot, utc

STORE = "monitor-store.sqlite3"
HISTORY_LIMIT = 256
EVENT_LIMIT = 512
SEVERITY = {"info": 0, "warning": 1, "critical": 2}
SCHEMA = (
    "CREATE TABLE IF NOT EXISTS samples(name TEXT PRIMARY KEY, checked REAL, body TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY, at REAL, body TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS alerts(code TEXT PRIMARY KEY, level TEXT NOT NULL, emitted REAL NOT NULL)",
    "CREATE TABLE IF NOT EXISTS sink(id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL, code TEXT, level TEXT, transition TEXT)",
    "CREATE TABLE IF NOT EXISTS logs(id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL, code TEXT)",
)


def regular(db: Path):
    private_path(db)
    if db.lstat().st_nlink != 1:
        raise Blocked("linked monitor store not permitted")


def safe_db(path: Path):
    for suffix in ("", "-journal", "-wal", "-shm"):
        candidate = Path(str(path) + suffix)
        try:
            regular(candidate)
        except FileNotFoundError:
            pass


@contextmanager
def _store(lab_root, write):
    root = Path(lab_root)
    open_lab(root)
    path = root / STORE
    safe_db(path)
    if write:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
    elif not path.exists():
        yield None
        return
    regular(path)
    uri = path.as_uri() + ("?mode=rw" if write else "?mode=ro")
    db = sqlite3.connect(uri, uri=True, timeout=5.0, isolation_level=None)
    try:
        db.execute("PRAGMA trusted_schema=OFF")
        if write:
            # At 4 KiB/block: <=8 MiB DB. Even during rollback journalling, below 32 MiB.
            if db.execute("PRAGMA page_size").fetchone()[0] != 4096:
                raise Blocked("unexpected store page size")
            if db.execute("PRAGMA journal_mode").fetchone()[0] != "delete":
                raise Blocked("unexpected monitor journal mode")
            db.execute("PRAGMA max_page_count=2048")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            for statement in SCHEMA:
                db.execute(statement)
        else:
            db.execute("PRAGMA query_only=ON")
        yield db
        if write:
            db.commit()
    except sqlite3.Error as err:
        # Never repair or echo file paths; partial evidence must not become healthy.
        raise Blocked("local monitor store unavailable; preserve it for inspection") from err
    finally:
        db.close()


def _prune(db, table, count):
    if table not in ("logs", "sink", "history"):
        raise ValueError("unrecognized table")
    db.execute(f"DELETE FROM {table} WHERE id <= (SELECT id FROM {table} ORDER BY id DESC LIMIT 1 OFFSET ?)", (count,))


def _cached(db):
    if db is None:
        return {}, {}
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='samples'").fetchone():
        return {}, {}
    records, checks = {}, {}
    for key, when, body in db.execute("SELECT name,checked,body FROM samples LIMIT 100"):
        if key in SPECS and len(body) <= 1024:
            records[key], checks[key] = json.loads(body), when
    return records, checks


def fixture_evidence(root, keys, now):
    """Fixed local receipts only. Optional read-only synthetic DB; never integrity-on-poll."""
    root = Path(root)
    open_lab(root)
    try:
        payload = small_json(root / "monitor-evidence.json").get("signals", {})
    except (OSError, ValueError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    rows = {k: payload.get(k) for k in keys}
    # Optional fixed capture supplied by a disposable Linux observer. Normalize only
    # published kernel counters: no lsblk, subprocess, CPU polling or /proc access.
    if any(SPECS[k].source.startswith(("proc.", "filesystem.")) for k in keys):
        from .monitor_proc import proc_evidence
        try:
            captured = proc_evidence(small_json(root / "monitor-linux-samples.json"), now)
        except (OSError, ValueError):
            captured = {}
        rows.update((k, v) for k, v in captured.items() if k in keys)
    proof = root / "monitor-operation-receipts.json"
    if proof.exists() and any(k in keys for k in ("backup_age_s","restore_age_s","operation_idle_s")):
        from .monitor_receipts import receipt_samples
        authoritative = receipt_samples(root, now)
        for k in ("backup_age_s","restore_age_s","operation_idle_s"):
            if k in keys:
                rows[k] = authoritative.get(k)
    if "manifest_drift" in keys:
        from .monitor_drift import read_drift
        report = read_drift(root, now=now)
        # A caller's self-declared 'match' is never a substitute for an independent pin.
        when = next((r["observed_at"] for r in report["rows"] if r["observed_at"]), None)
        rows["manifest_drift"] = {"observed_at": when, "value": report["state"]}
    if "external_heartbeat" in keys:
        # The source of a lost-host observation is the other fixture's inbox.
        peer = "lab-b" if open_lab(root)["host_id"] == "lab-a" else "lab-a"
        rows["external_heartbeat"] = check_peer(root, expected_host=peer, now=now)
    database = root / "monitor-fixture.sqlite3"
    if "db_connectivity" in keys and database.exists():
        safe_db(database)
        # This fixed synthetic fixture is a sealed checkpoint, not a real application
        # DB. Do not ignore a WAL/uncommitted rollback journal or create SHM during a read.
        if any(Path(str(database)+suffix).exists() and Path(str(database)+suffix).stat().st_size
               for suffix in ("-wal", "-journal")):
            rows["db_connectivity"] = {"observed_at": utc(now), "quality": "unavailable"}
            return rows
        try:
            db = sqlite3.connect(database.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=0.1)
            try:
                db.execute("PRAGMA query_only=ON")
                # Unlike SELECT 1, this actually reads the database schema B-tree.
                db.execute("SELECT rootpage FROM main.sqlite_schema LIMIT 1").fetchone()
            finally:
                db.close()
            value = "ok"
        except sqlite3.Error:
            value = "fail"
        rows["db_connectivity"] = {"observed_at": utc(now), "value": value}
    return rows


def sample_lab(lab_root, *, now=None, live=False, producer=None):
    """Explicit collector tick; one transaction per due batch across all sessions.

    producer(keys, now) is an in-process trusted provider, not a configurable command.
    It must be bounded and nonblocking. Rendering never calls this function.
    """
    now = time.time() if now is None else now
    root = Path(lab_root)
    host = open_lab(root)["host_id"]
    with _store(root, True) as db:
        records, checks = _cached(db)
        due = [k for k, s in SPECS.items() if k not in INSTALLED_ONLY and (not s.live or live)
               and (k not in checks or checks[k] > now or now - checks[k] >= s.interval)]
        if due:
            readings = producer(tuple(due), now) if producer else fixture_evidence(root, due, now)
            if not isinstance(readings, dict):
                raise ValueError("provider must return a bounded mapping")
            for k in due:
                cleaned = sample(k, readings.get(k), now)
                # Retain a last known observation on a missing read, but never mark it fresh.
                if cleaned["value"] is None and records.get(k, {}).get("value") is not None:
                    cleaned = dict(records[k], quality="stale", error="source_unavailable")
                records[k] = cleaned
                db.execute("INSERT OR REPLACE INTO samples VALUES(?,?,?)",
                           (k, now, json.dumps(cleaned, separators=(",", ":"), allow_nan=False)))
            last = db.execute("SELECT at FROM history ORDER BY id DESC LIMIT 1").fetchone()
            if last is None or now - last[0] >= 60 or last[0] > now:
                db.execute("INSERT INTO history(at,body) VALUES(?,?)",
                           (now, json.dumps(records, separators=(",", ":"), allow_nan=False)))
                _prune(db, "history", HISTORY_LIMIT)
    return snapshot(host, records, now)


def read_snapshot(lab_root, *, now=None, live=False):
    """Read-only: never initializes or refreshes the store. All timestamps are original."""
    now = time.time() if now is None else now
    root = Path(lab_root)
    host = open_lab(root)["host_id"]
    with _store(root, False) as db:
        if db is None:
            try:
                document = small_json(root / "snapshot.json")
                records = document.get("signals", {}) if (document.get("host_id") == host and
                          document.get("kind") == "StatusSnapshot" and document.get("environment") == "lab" and document.get("schema_version") == 2) else {}
            except (OSError, ValueError):
                records = {}
        else:
            records, _ = _cached(db)
    return snapshot(host, records, now)


def history(lab_root, *, limit=60):
    limit = min(HISTORY_LIMIT, max(0, int(limit)))
    with _store(lab_root, False) as db:
        if db is None:
            return []
        rows = db.execute("SELECT at,body FROM history ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [{"timestamp": utc(at), "signals": {k: sample(k, v, at) for k, v in json.loads(body).items() if k in SPECS}}
            for at, body in reversed(rows)]


def send_alerts(lab_root, findings, *, maintenance=False, cooldown=3600, sink="sqlite-local",
                threshold="warning", now=None):
    """Only local SQLite event delivery exists. Incident state and delivery commit together."""
    if sink not in ("off", "sqlite-local") or threshold not in ("warning", "critical"):
        raise ValueError("only a local sink and known severity are allowed")
    if type(cooldown) is not int or not 1 <= cooldown <= 604800:
        raise ValueError("invalid cooldown")
    if sink == "off":
        return []
    now = time.time() if now is None else now
    emitted = []
    with _store(lab_root, True) as db:
        seen = set()
        for f in itertools.islice(findings, len(RULE_BY_CODE) + 1):
            code, level = f.get("code"), f.get("severity")
            rule = RULE_BY_CODE.get(code) if isinstance(code, str) else None
            if (not rule or code in seen or f.get("quality") != "fresh" or epoch(f.get("observed_at")) is None
                    or level not in (*SEVERITY, "ok")):
                continue
            seen.add(code)
            # Even a previously fresh report cannot be replayed as current evidence.
            measured = epoch(f["observed_at"])
            if measured > now + 2 or now - measured > 2 * min(SPECS[k].interval for k in rule.keys):
                continue
            old = db.execute("SELECT level,emitted FROM alerts WHERE code=?", (code,)).fetchone()
            if level in ("ok", "info"):
                if not old:
                    continue
                transition = "recovered"
                db.execute("DELETE FROM alerts WHERE code=?", (code,))
            elif maintenance and rule.maintenance_expected:
                continue
            elif SEVERITY[level] < SEVERITY[threshold]:
                continue
            else:
                if not old:
                    transition = "opened"
                elif SEVERITY[level] > SEVERITY[old[0]]:
                    transition = "escalated"
                elif now < old[1] or now - old[1] < cooldown:
                    continue
                else:
                    transition = "reminder"
                db.execute("INSERT OR REPLACE INTO alerts VALUES(?,?,?)", (code, level, now))
            db.execute("INSERT INTO sink(at,code,level,transition) VALUES(?,?,?,?)", (now, code, level, transition))
            emitted.append({"at": utc(now), "code": code, "severity": level, "transition": transition})
        _prune(db, "sink", EVENT_LIMIT)
    return emitted


def alert_history(lab_root, *, limit=50):
    with _store(lab_root, False) as db:
        if db is None:
            return []
        rows = db.execute("SELECT at,code,level,transition FROM sink ORDER BY id DESC LIMIT ?",
                          (min(EVENT_LIMIT, max(0, int(limit))),)).fetchall()
    return [{"at": utc(at), "code": code, "severity": level, "transition": transition}
            for at, code, level, transition in reversed(rows)]


LOG_CODES = frozenset(("sample_delayed", "reader_attach", "reader_detach", "health_change", "collector_tick"))


def record_log_batch(lab_root, codes, *, now=None):
    """Bound producer backpressure and storage; never accept raw text/identifiers."""
    now = time.time() if now is None else now
    batch = list(itertools.islice(codes, 129))
    safe = [x for x in batch[:128] if type(x) is str and x in LOG_CODES]
    with _store(lab_root, True) as db:
        db.executemany("INSERT INTO logs(at,code) VALUES(?,?)", ((now, k) for k in safe))
        _prune(db, "logs", EVENT_LIMIT)
    return {"accepted": len(safe), "clipped": len(batch) > 128}


def check_peer(lab_root, *, expected_host="lab-a", now=None, timeout_s=90):
    """Run on a separate fixture observer. Consumes an explicit local inbox, no network."""
    root = Path(lab_root)
    observer = open_lab(root)
    if expected_host not in ("lab-a", "lab-b") or expected_host == observer["host_id"] or not 1 <= timeout_s <= 3600:
        raise ValueError("distinct isolated lab hosts and a positive timeout required")
    now = time.time() if now is None else now
    try:
        receipt = small_json(root / "monitor-peer-inbox.json")
    except (OSError, ValueError):
        receipt = {}
    at = epoch(receipt.get("last_observed_at"))
    if receipt.get("host_id") != expected_host or at is None or at > now:
        return sample("external_heartbeat", None, now)
    return sample("external_heartbeat", {"observed_at": utc(now),
                  "value": "on_time" if now - at <= timeout_s else "missing"}, now)
