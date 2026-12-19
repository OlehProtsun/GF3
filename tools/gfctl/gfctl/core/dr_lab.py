"""Deterministic, data-only readiness drill owned by an isolated tmpdir. Never boot GF or send notifications."""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import time

from gfctl.adapters.restic_local import LocalRepository, PendingQueue, capacity, rpo_seconds
from .backup import DB, MEDIA, capture, manifest_digest, materialize, verify
from .backup_fs import mkdir, need, new_file, private

HISTORY = [["20260101000000_LabSeed", "10.0.0"], ["20260201000000_LabMedia", "10.0.1"]]
KEY = "00112233445566778899aabbccddeeff"
GIF = b"GIF89a-synthetic-gfctl-content-not-personal"
RELEASE = "0" * 40
IMAGE = "sha256:" + "1" * 64


@contextmanager
def fixture(source):
    """The committed WAL remains open until capture completes; an orphan tests referenced/full policy."""
    private(source, True)
    media = mkdir(source, MEDIA)
    for name in (KEY, "f" * 32):
        with new_file(media / (name + ".gif")) as f:
            f.write(GIF)
    with new_file(source / DB):
        pass
    with closing(sqlite3.connect(source / DB)) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA wal_autocheckpoint=0")
        conn.executescript('''CREATE TABLE "__EFMigrationsHistory" (MigrationId TEXT PRIMARY KEY, ProductVersion TEXT);
            CREATE TABLE marker(id INTEGER PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE extra(id INTEGER PRIMARY KEY, parent INTEGER REFERENCES marker(id));
            CREATE TABLE communication_message (gif_attachment_json TEXT, photo_attachment_json TEXT, content_blocks_json TEXT);''')
        conn.executemany('INSERT INTO "__EFMigrationsHistory" VALUES(?, ?)', HISTORY)
        conn.execute("INSERT INTO marker VALUES(1, 'synthetic-committed-in-WAL')")
        conn.execute("INSERT INTO extra VALUES(1,1)")
        attachment = {"Key": KEY, "Size": len(GIF)}
        conn.execute("INSERT INTO communication_message VALUES(?,?,?)",
                     (json.dumps(attachment), json.dumps(attachment), json.dumps([{"Type": "photo", "Media": attachment}])))
        conn.commit()
        need((source / (DB + "-wal")).stat().st_size > 0, "test requires a committed WAL")
        yield conn


def synthetic_smoke(volume):
    uri = (volume / DB).as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        return (db.execute("SELECT value FROM marker WHERE id=1").fetchone() == ("synthetic-committed-in-WAL",)
                and db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
                and db.execute("PRAGMA foreign_key_check").fetchone() is None
                and [list(row) for row in db.execute('SELECT * FROM "__EFMigrationsHistory" ORDER BY MigrationId')] == HISTORY
                and (volume / MEDIA / (KEY + ".gif")).read_bytes() == GIF)


def run_drill(root, *, restic_binary=None, restic_sha=None, scenario="monthly"):
    root = Path(root)
    private(root, True)
    need(not any(root.iterdir()) and scenario in ("monthly", "quarterly-loss"), "fresh isolated drill root required")
    start = time.monotonic()
    source, vault, target = (mkdir(root, name) for name in ("source", "vault", "new-volume-parent"))
    with fixture(source):
        bundle = capture(vault, source / DB, release=RELEASE, image_digest=IMAGE)
    pin = manifest_digest(bundle)
    d = verify(bundle, pin)
    result = {"scenario": scenario, "scope": "synthetic SQLite + media; no GF app boot / VM / external destination",
              "stage": "CREATED", "native_app_smoke": "NOT RUN", "vm_rto_seconds": None,
              "bytes": sum(x["size"] for x in d["files"]), "ef_rows": len(HISTORY)}
    if restic_binary is None:
        restored = materialize(bundle, target, "data", expected_digest=pin)
        need(synthetic_smoke(restored), "local synthetic smoke failure")
        result.update(offsite="NOT RUN: no explicitly pinned local binary", local_data_smoke="PASS")
    else:
        repo = LocalRepository.initialize(mkdir(root, "independent-repository"), Path(restic_binary), restic_sha)
        queue = PendingQueue(mkdir(root, "queue"), limit=4)
        queue.add(d["backup_id"], pin)
        uploaded = repo.uploader().upload(bundle)
        queue.acknowledge(uploaded)
        verified = repo.verifier().check(uploaded["snapshot"])
        # Both drills restore solely from the independent store. For loss rehearsal, original storage
        # becomes unavailable under its previous identity; it is not deleted or opened for recovery.
        if scenario == "quarterly-loss":
            source.rename(root / "detached-source")
            vault.rename(root / "detached-vault")
        restore_start = time.monotonic()
        recovered = repo.driller().restore(verified["snapshot"])
        restored = materialize(recovered, target, "data", expected_digest=pin)
        evidence = repo.driller().attest(verified["snapshot"], recovered, restored, synthetic_smoke)
        elapsed = time.monotonic() - restore_start
        result.update(stage=evidence["stage"], evidence_scope="synthetic-data-only", local_data_smoke="PASS",
                      offsite="real Restic, local filesystem", recovery_seconds=round(elapsed, 3),
                      rpo_seconds=round(rpo_seconds([dict(evidence, available=True)], datetime.now(timezone.utc)), 3),
                      protected_count=len(repo.pruner().plan(active_rollback=set(), incidents=set())["protected"]),
                      estimated_bytes=capacity(result["bytes"], retained=51, measured_unique_ratio=1.))
    result["elapsed_seconds"] = round(time.monotonic() - start, 3)
    return result
