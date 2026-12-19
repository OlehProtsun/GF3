"""Executable go/no-go and crash rehearsal on a *new synthetic target only*.

SQLite/backup/OCI proofs/loopback HTTP are real. Ingress, service lifecycle, restart
fences and outstanding connections are a measured model, not claims about systemd,
Docker, the production VM, its clock, its volume, or production performance.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import secrets
import sqlite3
import tempfile
import threading
import time

from gfctl.core import backup, migrations
from gfctl.core.backup_fs import mkdir, new_file, no_links, private, sync_dir
from gfctl.core.release import (Blocked, COST_STAGES, HostBinding, JOBS, LAB_ISSUER, POLICY,
                                REF, REPO, ReleasePlan, WORKFLOW, WORKFLOW_ID, canonical,
                                capacity, fingerprint, make_manifest, need, sign_synthetic, verify_release)
from gfctl.core.release_sequence import RELEASE_PHASES, WRITE_BOUNDARY
from .oci_lab import Registry

OLD_SHA, NEW_SHA = "1" * 40, "2" * 40
M0, M1 = "20200101000000_Baseline", "20200201000000_LabNote"
DDL = ('CREATE TABLE "lab_notes" (\n    "id" INTEGER NOT NULL CONSTRAINT "PK_lab_notes" PRIMARY KEY,'
       '\n    "message" TEXT NULL\n)')
# Standard synthetic compiled-catalog shape; never add fixture migrations to the GF3 history.
BASE_CATALOG = {"format": migrations.FORMAT, "provider": migrations.PROVIDER, "providerVersion": "10.0.0",
                "efVersion": "10.0.0", "nativeSqlite": sqlite3.sqlite_version, "hasRuntimeSeed": False,
                "migrations": [{"id": M0, "operations": [], "commands": []}]}
NOTE_TABLE = {"kind": "CreateTableOperation", "Name":"lab_notes", "ForeignKeys":[],
              "Columns":[{"kind":"AddColumnOperation", "Name":"id", "Table":"lab_notes", "ColumnType":"INTEGER",
                          "IsNullable":False}, {"kind":"AddColumnOperation", "Name":"message",
                          "Table":"lab_notes", "ColumnType":"TEXT", "IsNullable":True}],
              "PrimaryKey":{"kind":"AddPrimaryKeyOperation","Name":"PK_lab_notes","Columns":["id"]}}
TARGET_CATALOG = {**BASE_CATALOG, "migrations":[*BASE_CATALOG["migrations"], {"id":M1,"operations":[NOTE_TABLE],
                  "commands":[{"text":DDL+";","suppressTransaction":False}]}]}
MIGRATION = {"source": "installed synthetic fixture policy", "risk": "A", "prefix": [M0], "expected": [M0, M1],
             "catalog": fingerprint(TARGET_CATALOG), "ddl": DDL, "invariants": ["old records unchanged", "integrity_check", "foreign_key_check", "empty lab_notes"]}
STEPS = RELEASE_PHASES
SPECIAL = {"closed-registry", "stale-db", "foreign-writer", "changed-volume", "no-inodes", "checkpoint-uncertain",
           "journal-lost-after-activation", "public-health-after-write", "duplicate-apply", "legacy-owner", "unexpected-write-pre-checkpoint", "offline-ci", "offline-daemon",
           "missing-previous-image", "changed-image-after-consent", "new-ci-attempt", "migration-error",
           "private-health-unavailable", "ingress-open-error"}


def connect(db, *, ro=False):
    mode = "ro" if ro else "rw"
    c = sqlite3.connect(Path(db).as_uri() + "?mode=" + mode, uri=True, timeout=1)
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA trusted_schema=OFF")
    if ro:
        c.execute("PRAGMA query_only=ON")
    else:
        c.execute("PRAGMA synchronous=FULL")
    return c


def start_database(path, sql):
    with new_file(path):
        pass
    with closing(connect(path)) as c, c:
        c.executescript(sql)


def existing_rows(path):
    with closing(connect(path, ro=True)) as c:
        return [list(r) for r in c.execute("SELECT id,marker FROM employee ORDER BY id")]


def db_state(path, *, include_schema_stamp=False):
    with closing(connect(path, ro=True)) as c:
        # This small synthetic fixture has bounded payloads; installed EF runner has its own streaming invariants.
        c.execute("BEGIN")
        data = {"schema": c.execute("SELECT name,sql FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%' ORDER BY name").fetchall(),
                "history": c.execute("SELECT MigrationId,ProductVersion FROM __EFMigrationsHistory ORDER BY MigrationId").fetchall(),
                "old": c.execute("SELECT id,marker FROM employee ORDER BY id").fetchall(),
                "notes": c.execute("SELECT * FROM lab_notes ORDER BY id").fetchall()
                if c.execute("SELECT 1 FROM sqlite_schema WHERE name='lab_notes'").fetchone() else None}
        if include_schema_stamp:
            data["schema_stamp"] = migrations.schema_stamp(c)
        return data


def migrate(path, *, abort_after_ddl=False):
    with closing(connect(path)) as c, c:
        c.execute("BEGIN IMMEDIATE")
        need([r[0] for r in c.execute("SELECT MigrationId FROM __EFMigrationsHistory ORDER BY MigrationId")] == [M0],
             "unexpected EF prefix")
        c.execute(DDL)
        if abort_after_ddl:
            raise sqlite3.OperationalError("synthetic migration interrupted; transaction rolled back")
        c.execute("INSERT INTO __EFMigrationsHistory VALUES (?,?)", (M1, "10.0.0"))


def private_health(path, before):
    with closing(connect(path, ro=True)) as c:
        need(c.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
             and c.execute("PRAGMA foreign_key_check").fetchone() is None
             and [row[0] for row in c.execute("SELECT MigrationId FROM __EFMigrationsHistory ORDER BY MigrationId")]
             == [M0, M1] and [list(row) for row in c.execute("SELECT id,marker FROM employee ORDER BY id")] == before
             and c.execute("SELECT count(*) FROM lab_notes").fetchone()[0] == 0
             and c.execute("SELECT sql FROM sqlite_schema WHERE name='lab_notes'").fetchone() == (DDL,),
             "private health, schema or old-data invariant failed")


def observation(manifest):
    common = {k: manifest[k] for k in ("sha", "run", "attempt")}
    rows = [{**common, "name": j, "status": "completed", "conclusion": "success"} for j in sorted(JOBS)]
    return {**common, "repository": REPO, "head_repository": REPO, "workflow_id": WORKFLOW_ID, "workflow": WORKFLOW,
            "ref": REF, "event": "push", "protected": True, "source": LAB_ISSUER, "complete": True, "latest": True,
            "jobs": rows, "job_count": len(rows), "qualified_digest": manifest["platform_digest"],
            "status": "completed", "conclusion": "success"}


class LabRelease:
    def __init__(self, parent, *, same_schema=False):
        self.same_schema = same_schema
        parent = no_links(Path(parent).absolute())
        need(parent.is_dir() and not str(parent).startswith(("\\\\", "//")), "owned local parent required")
        self.root = private(Path(tempfile.mkdtemp(prefix="gfctl-release-", dir=parent)), True)
        self.target = self.root.name
        self.vault, self.volumes, self.artifacts = (mkdir(self.root, s) for s in ("vault", "volumes", "artifacts"))
        first = mkdir(self.volumes, "initial")
        self.sql = self.root / "operation.db"
        start_database(self.sql, """
            CREATE TABLE state(id INTEGER PRIMARY KEY CHECK(id=1),owner TEXT,volume TEXT,active TEXT,
                ingress INT,admit INT,signalr INT,tx INT,workers INT,writers INT,restart INT,boot_fenced INT,
                deliveries INT,foreign_writer INT,approval TEXT);
            INSERT INTO state VALUES(1,'v2','initial','',1,1,1,1,1,1,1,0,0,0,NULL);
            CREATE TABLE events(seq INTEGER PRIMARY KEY, operation TEXT NOT NULL, phase TEXT NOT NULL,
                utc REAL NOT NULL, elapsed REAL NOT NULL);
        """)
        self.anchor = self.root / "journal-anchor.db"
        start_database(self.anchor, "CREATE TABLE anchor(n INTEGER,digest TEXT,pending INTEGER);")
        with closing(connect(self.anchor)) as c, c:
            c.execute("INSERT INTO anchor VALUES(0,?,0)", (fingerprint([]),))
        self.lockfile = self.root / "mechanism.db"
        start_database(self.lockfile, "CREATE TABLE owner(id INTEGER PRIMARY KEY); INSERT INTO owner VALUES(1);")
        start_database(first / backup.DB, f"""
            CREATE TABLE employee(id INTEGER PRIMARY KEY, marker TEXT NOT NULL);
            INSERT INTO employee VALUES(1,'synthetic-old');
            CREATE TABLE __EFMigrationsHistory(MigrationId TEXT PRIMARY KEY,ProductVersion TEXT NOT NULL);
            INSERT INTO __EFMigrationsHistory VALUES('{M0}','10.0.0');
        """)
        # Only a NEW owned fixture can select this independent baseline. Never edit
        # an existing installation, live DB, image or enrollment to claim compatibility.
        if self.same_schema:
            migrate(first / backup.DB)
        with closing(connect(first / backup.DB, ro=True)) as c:
            self.enrolled_schema = migrations.schema_stamp(c)
        self.migration_proof = None
        self.registry_bytes, self.registry_reads = 0, 0
        self.cpu_start = time.process_time()
        self.key = secrets.token_bytes(32)
        self.registry = Registry(mkdir(self.root, "registry"))
        self.target_builds = 0
        self.old = self.registry.build(OLD_SHA,fixture_contract={
            "format":"gfctl-synthetic-app/1","history":[M0,M1] if same_schema else [M0],
            "schema":self.enrolled_schema,"program":"employee-notes/1" if same_schema else "employee/1"})
        self.new = self.registry.build(NEW_SHA)
        self.target_builds = self.registry.build_count-1
        self.set(active=self.old)
        self.started = time.monotonic()
        self.timings = {k: None for k in ("ci", "rehearsal", "wait_for_approval", "write_freeze", "ingress_unavailable", "total")}
        self.freeze_time = self.ingress_time = self.approval_start = None
        self.ref = self.final = self.final_hash = self.original = self.plan = self.manifest = self.trusted_ci = None
        self.operation = secrets.token_hex(8)
        self.fault = None
        self.mechanical_writer_rights = {"v1": False, "v2": True}
        self.recorded_phases = []
        self.prepared_rehearsal = None
        self.media_hash = self.rehearsal_copy = None
        self.failed_phase = None

    def state(self):
        with closing(connect(self.sql, ro=True)) as c:
            c.row_factory = sqlite3.Row
            return dict(c.execute("SELECT * FROM state WHERE id=1").fetchone())

    def set(self, **fields):
        names = {"owner", "volume", "active", "ingress", "admit", "signalr", "tx", "workers", "writers", "restart",
                 "boot_fenced", "deliveries", "foreign_writer", "approval"}
        need(bool(fields) and set(fields) <= names, "unknown lab actuator field")
        with closing(connect(self.sql)) as c, c:
            c.execute("UPDATE state SET " + ",".join(k + "=?" for k in fields) + " WHERE id=1", tuple(fields.values()))

    @property
    def path(self):
        name = self.state()["volume"]
        need(name in {"initial", "recovered"}, "unknown target volume")
        return self.volumes / name / backup.DB

    def binding(self):
        p = self.path
        stat = p.parent.stat()
        s = self.state()
        media = p.parent / backup.MEDIA
        media_files = sorted((x.name, hashlib.sha256(x.read_bytes()).hexdigest()) for x in media.iterdir()) if media.exists() else []
        return HostBinding(self.target, f"{s['volume']}:{stat.st_dev}:{stat.st_ino}", s["active"],
                           fingerprint(db_state(p)), fingerprint(media_files), POLICY, "lab", s["owner"],
                           fingerprint({"adapters": "synthetic-only/v2", "deliveries": s["deliveries"]}))

    def _journal(self):
        with closing(connect(self.sql, ro=True)) as c:
            return [list(row) for row in c.execute("SELECT seq,operation,phase,utc,elapsed FROM events ORDER BY seq")]

    def journal_ok(self, *, phases=None):
        with closing(connect(self.anchor, ro=True)) as c:
            n, digest, pending = c.execute("SELECT n,digest,pending FROM anchor").fetchone()
        rows = self._journal()
        return (not pending and [r[0] for r in rows] == list(range(1, n+1))
                and all(r[1] == self.operation for r in rows) and fingerprint(rows) == digest
                and (phases is None or [r[2] for r in rows] == list(phases)))

    def mark_pending(self):
        with closing(connect(self.anchor)) as c, c:
            c.execute("UPDATE anchor SET pending=1")

    def event(self, phase):
        need(self.journal_ok(), "journal damaged, missing or checkpoint uncertain")
        self.mark_pending()  # independent synchronous witness; disagreement requires human recovery
        with closing(connect(self.sql)) as c, c:
            c.execute("INSERT INTO events(operation,phase,utc,elapsed) VALUES (?,?,?,?)",
                      (self.operation, phase, time.time(), time.monotonic()-self.started))
        rows = self._journal()
        with closing(connect(self.anchor)) as c, c:
            c.execute("UPDATE anchor SET n=?,digest=?,pending=0", (len(rows), fingerprint(rows)))
        self.recorded_phases.append(phase)

    def has(self, phase):
        with closing(connect(self.sql, ro=True)) as c:
            return c.execute("SELECT 1 FROM events WHERE operation=? AND phase=?", (self.operation, phase)).fetchone() is not None

    @contextmanager
    def lock(self):
        with closing(connect(self.lockfile)) as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                need(self.state()["owner"] == "v2" and not self.mechanical_writer_rights["v1"], "legacy writer owns target")
                yield
            finally:
                c.rollback()

    def fault_at(self, where):
        if self.fault == where:
            raise Blocked(where)

    def step(self, phase, act=lambda: None):
        try:
            self.fault_at("before:" + phase)
            self.event("intent:" + phase)
            act()
            self.event(phase)
            self.fault_at("after:" + phase)
        except Exception:
            self.failed_phase = phase
            raise

    def recovery_evidence(self):
        from .release_receipts import inspect_release
        return inspect_release(self,failed_phase=self.failed_phase)

    def fenced(self):
        s = self.state()
        return (s["owner"] == "v2" and s["boot_fenced"] == 1
                and all(s[k] == 0 for k in ("ingress", "admit", "signalr", "tx", "workers", "writers", "restart",
                                              "deliveries", "foreign_writer")))

    def resources(self):
        # Independent, bounded fixture budgets; real free space/inodes are never filled on this host.
        costs = {k: {"synthetic-fs": (32 << 10, 4)} for k in COST_STAGES}
        return capacity({"synthetic-fs": (16 << 20, 0 if self.fault == "no-inodes" else 256)}, costs)

    def prepare(self):
        need(self.fault != "offline-daemon", "disposable execution daemon unavailable (fixture observation)")
        need(self.fault != "offline-ci", "trusted CI observation unavailable")
        self.resources()
        self.original = existing_rows(self.path)
        self.media_hash = self.binding().media
        with self.registry.serve() as get:
            for image, sha, run_num in ((self.old, OLD_SHA, 1), (self.new, NEW_SHA, 2)):
                m = make_manifest(sha, run_num, 1, image, fingerprint(MIGRATION))
                ci = observation(m)
                envelope = sign_synthetic(m, self.key)
                out = mkdir(self.artifacts, image[7:])
                blobs = mkdir(out, "blobs")
                def retain(d):
                    if self.fault == "closed-registry" and sha == NEW_SHA:
                        raise Blocked("isolated registry unavailable")
                    raw = get(d)
                    self.registry_reads += 1
                    self.registry_bytes += len(raw)
                    file = blobs / d[7:]
                    if not file.exists():
                        with new_file(file) as f:
                            f.write(raw)
                            f.flush()
                            os.fsync(f.fileno())
                    return raw
                verify_release(envelope, ci, expected_sha=sha, trusted_key=self.key,
                               get_blob=retain, migration_digest=fingerprint(MIGRATION))
                for filename, obj in (("release.json", envelope), ("observed-ci.json", ci)):
                    backup.write_json(out / filename, obj)
                sync_dir(blobs)
                sync_dir(out)
                if sha == NEW_SHA:
                    self.manifest, self.trusted_ci = m, ci
        self.verify_pins()
        base = self.binding()
        t = time.monotonic()
        snap = backup.capture(self.vault, self.path, release=OLD_SHA, image_digest=self.old)
        from .release_receipts import copy_summary
        snap_digest = backup.manifest_digest(snap)
        self.rehearsal_copy = copy_summary(backup.verify(snap,snap_digest),snap_digest)
        working = backup.materialize(snap, self.volumes, "rehearsal", expected_digest=snap_digest) / backup.DB
        need(fingerprint(db_state(working)) == base.database, "rehearsal input changed")
        if not self.same_schema: migrate(working)
        private_health(working, self.original)
        self.migration_proof = self.qualify_migration(snap, working)
        result = fingerprint({"input": base.database, "media": base.media, "output": db_state(working),
                              "host_migration_proof": fingerprint(self.migration_proof),
                              "migration": fingerprint(MIGRATION), "image": self.new, "policy": POLICY})
        self.prepared_rehearsal = result
        need(base == self.binding(), "live evidence changed across rehearsal")
        self.plan = ReleasePlan(fingerprint(self.manifest), fingerprint(MIGRATION), result, base, time.time())
        self.timings["rehearsal"] = time.monotonic() - t
        self.approval_start = time.monotonic()

    def matches_rehearsal_output(self, data, bound):
        return self.prepared_rehearsal == fingerprint({"input": self.plan.binding.database,
                "media": bound.media, "output": data, "migration": fingerprint(MIGRATION),
                "host_migration_proof": fingerprint(self.migration_proof), "image": self.new, "policy": POLICY})

    def qualify_migration(self, source_bundle, after):
        # Exhaustive host projection/row invariants on isolated data (the fixture carries no external media).
        info = backup.verify(source_bundle)
        media = {e["name"]: e["sha256"] for e in info["files"] if e["name"] != backup.DB}
        live_media = after.parent / backup.MEDIA
        observed = {backup.MEDIA + "/" + f.name: hashlib.sha256(f.read_bytes()).hexdigest()
                    for f in live_media.iterdir()} if live_media.exists() else {}
        evidence = migrations.verify_rehearsal(TARGET_CATALOG if self.same_schema else BASE_CATALOG, TARGET_CATALOG, source_bundle / backup.DB, after,
                    baseline_schema=self.enrolled_schema, before_media=media, after_media=observed,
                    scratch_root=self.root, quota_bytes=4 << 20)
        need(evidence["allowed"] and evidence["risk"] == ("N" if self.same_schema else "A") and evidence["productionAuthorized"] is False,
             "installed migration proof was not eligible")
        return evidence

    def verify_schema_and_data(self):
        need(self.fenced() and self.has("migrated"), "schema/data verification requires a fenced migrated database")
        need(self.qualify_migration(self.final, self.path) == self.migration_proof,
             "final data or migration policy does not match the rehearsal")

    def final_private_health(self):
        need(self.fenced() and self.has("schema_data_verified") and self.fault != "private-health-unavailable",
             "private read-only health unavailable or schema/data phase not verified")
        private_health(self.path, self.original)

    def verify_pins(self):
        for img, sha in ((self.old, OLD_SHA), (self.new, NEW_SHA)):
            p = private(self.artifacts / img[7:], True)
            envelope = backup.read_json(private(p / "release.json"))
            ci = backup.read_json(private(p / "observed-ci.json"))
            # Inclusion of the independent source matters: candidate never issues its own current observation.
            if sha == NEW_SHA:
                need(ci == self.trusted_ci, "CI observation changed")
            verify_release(envelope, ci, expected_sha=sha, trusted_key=self.key,
                           get_blob=lambda d: private(p / "blobs" / d[7:]).read_bytes(), migration_digest=fingerprint(MIGRATION))
            need(envelope["manifest"]["platform_digest"] == img, "retained image differs from approved subject")

    def approval(self):
        self.ref = {"plan": self.plan.seal(), "accepted": True, "time": time.time()}
        self.timings["wait_for_approval"] = time.monotonic() - self.approval_start

    def check(self):
        self.plan.verify(self.manifest, self.binding(), self.ref, time.time())
        need(self.plan.rehearsal_id == self.prepared_rehearsal and self.prepared_rehearsal, "missing rehearsal")
        need(not self.state()["foreign_writer"], "foreign writer")
        self.verify_pins()
        self.resources()

    def seal(self):
        self.check()
        need(self.fenced(), "writers not proven stopped")
        self.final = backup.capture(self.vault, self.path, release=OLD_SHA, image_digest=self.old,
                                    kind="pre-release", fence=self.fenced)
        self.final_hash = backup.manifest_digest(self.final)
        doc = backup.verify(self.final, self.final_hash)
        need(doc["backup_type"] == "pre-release" and fingerprint(db_state(self.final / backup.DB)) == self.plan.binding.database,
             "final copy differs from rehearsal input")
        backup.write_json(self.root / "sealed-final-copy.json", {"operation":self.operation,
                          "bundle":self.final.name, "manifest_digest":self.final_hash, "source":self.old})
        sync_dir(self.root)

    def migrate_one(self):
        need(self.fenced() and self.has("final_backup") and not self.has("migrated"), "migration needs a sealed final backup")
        need(self.binding() == self.plan.binding, "sealed target changed before migration")
        backup.verify(self.final, self.final_hash)
        if self.same_schema:
            private_health(self.path,self.original)
            self.event("no-migrations")
            return
        self.event("single-runner")
        migrate(self.path, abort_after_ddl=self.fault == "migration-error")

    def clock_boundary(self):
        need(self.fenced() and self.has("schema_data_verified") and self.has("private_healthy")
             and self.binding().media == self.media_hash,
             "activation prerequisites not proven")
        # phase event itself is synchronously COMMITTED by step(); no writable process in this method.

    def activate(self):
        need(self.fenced() and self.has(WRITE_BOUNDARY), "durable write checkpoint missing")
        self.verify_pins()
        need(self.journal_ok() and self.has(WRITE_BOUNDARY), "write checkpoint no longer independently verified")
        self.set(writers=1, active=self.new)  # may write before ingress opens
        with closing(connect(self.path)) as c, c:
            c.execute("INSERT INTO lab_notes(message) VALUES('startup-behind-closed-ingress')")
        self.timings["write_freeze"] = time.monotonic() - self.freeze_time

    def public_health(self):
        lab = self
        class LocalProxy(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass
            def do_GET(self):
                s = lab.state()
                good = self.path == "/health" and s["ingress"] and s["writers"] == 1 and s["active"] == lab.new
                self.send_response(200 if good and lab.fault != "public-health-after-write" else 503)
                self.end_headers()
        with closing(connect(self.path)) as c, c:
            c.execute("INSERT INTO lab_notes(message) VALUES('synthetic-user-write')")
        proxy = ThreadingHTTPServer(("127.0.0.1", 0), LocalProxy)
        th = threading.Thread(target=lambda: proxy.serve_forever(poll_interval=.025), daemon=True)
        th.start()
        connection = http.client.HTTPConnection("127.0.0.1", proxy.server_port, timeout=3)
        try:
            connection.request("GET", "/health")
            response = connection.getresponse()
            need(response.status == 200 and response.read(64) == b"", "local proxy public health failed")
        finally:
            connection.close()
            proxy.shutdown()
            proxy.server_close()
            th.join(timeout=3)
        self.set(boot_fenced=0, restart=1, workers=1)

    def recover(self):
        # Remote operation or uncertain clock/volume/writer identity cannot authorize a data overwrite.
        # An absent/corrupt journal is not evidence that the first write never happened.
        if not self.journal_ok():
            self.set(ingress=0, admit=0, writers=0, restart=0, boot_fenced=1, workers=0)
            return "RECOVERY_REQUIRED"
        if self.has("completed") and self.state()["active"] == self.new and self.has("healthy"):
            return "COMPLETE"  # lost response after a completed operation is not replayed
        if not self.has("intent:maintenance"):
            return "OLD_ACTIVE"
        if self.has(WRITE_BOUNDARY):
            self.set(ingress=0, admit=0, writers=0, restart=0, boot_fenced=1, workers=0)
            return "RECOVERY_REQUIRED"
        if self.state()["foreign_writer"] or self.state()["active"] != self.old or self.state()["volume"] != "initial":
            return "RECOVERY_REQUIRED"
        if self.has("intent:migrated"):
            if not self.fenced() or not self.final or not self.final_hash:
                return "RECOVERY_REQUIRED"
            try:
                bound = self.binding()
                need(bound.target_id == self.plan.binding.target_id and bound.volume_id == self.plan.binding.volume_id
                     and bound.media == self.plan.binding.media, "target or media changed during quiescence")
                observed_db = db_state(self.path)
                before = db_state(self.final / backup.DB)
                need(observed_db == before or (observed_db["old"] == before["old"] and observed_db["notes"] == []
                     and [x[0] for x in observed_db["history"]] == [M0, M1]
                     and self.matches_rehearsal_output(observed_db,bound)), "cannot prove absence of unplanned writes")
                restored = backup.materialize(self.final, self.volumes, "recovered", expected_digest=self.final_hash)
                need(fingerprint(db_state(restored / backup.DB)) == self.plan.binding.database, "recovery target mismatch")
            except (OSError, sqlite3.Error, ValueError):
                return "RECOVERY_REQUIRED"
            self.set(volume="recovered")  # never overwrite original bytes, even on proven pre-checkpoint recovery
        self.set(ingress=1, admit=1, writers=1, workers=1, restart=1, boot_fenced=0)
        return "OLD_ACTIVE"

    def run(self, failure=None, *, staged_consent=None):
        need(failure is None or failure in SPECIAL or failure in {x+":"+s for s in STEPS for x in ("before","after")},
             "unknown failure injection")
        self.fault = failure
        result, error, failure_evidence = None, None, None
        try:
            if staged_consent is None:
                self.step("prepared", self.prepare)
                self.step("approved", self.approval)
            else:
                need(self.journal_ok() and self.has("prepared") and not self.has("intent:approved"),
                     "stage is partial, already used, or no longer independently attested")
                self.ref = staged_consent
                self.step("approved", lambda: self.plan.verify(self.manifest,self.binding(),self.ref,time.time()))
                self.timings["wait_for_approval"] = time.time() - self.plan.prepared_at
            if failure == "missing-previous-image":
                image_file = private(self.artifacts / self.old[7:] / "blobs" / self.old[7:])
                os.rename(image_file, image_file.with_suffix(".offline"))  # own ephemeral immutability-loss case
            if failure == "changed-image-after-consent":
                with private(self.artifacts / self.new[7:] / "blobs" / self.new[7:]).open("r+b") as f:
                    f.write(b"altered")
            if failure == "new-ci-attempt":
                self.trusted_ci = {**self.trusted_ci, "attempt": self.trusted_ci["attempt"]+1}
            if failure == "legacy-owner":
                self.set(owner="v1")
                self.mechanical_writer_rights = {"v1": True, "v2": False}
            if failure == "stale-db":
                with closing(connect(self.path)) as c, c:
                    c.execute("INSERT INTO employee VALUES(2,'after-rehearsal')")
            if failure == "foreign-writer":
                self.set(foreign_writer=1)
            with self.lock():
                self.check()
                # Consent is single use and bound to the exact sealed plan, not to an arbitrary action.
                with closing(connect(self.sql)) as c, c:
                    changed = c.execute("UPDATE state SET approval=? WHERE id=1 AND approval IS NULL", (self.ref["plan"],))
                    need(changed.rowcount == 1, "consent already consumed")
                if failure == "duplicate-apply":
                    need(self.state()["approval"] is None, "consent already consumed")
                self.step("maintenance", lambda: self.set(admit=0, ingress=0, restart=0, boot_fenced=1))
                self.ingress_time = time.monotonic()
                self.step("drained", lambda: self.set(signalr=0, tx=0, workers=0))
                self.step("fenced", lambda: self.set(writers=0))
                self.freeze_time = time.monotonic()
                if failure == "changed-volume":
                    self.set(foreign_writer=1)
                    raise Blocked("volume identity became uncertain")
                self.step("final_backup", self.seal)
                self.step("migrated", self.migrate_one)
                if failure == "unexpected-write-pre-checkpoint":
                    with closing(connect(self.path)) as c, c:
                        c.execute("INSERT INTO lab_notes(message) VALUES('synthetic-user-write')")
                    raise Blocked("unexpected synthetic writer before checkpoint")
                self.step("schema_data_verified", self.verify_schema_and_data)
                self.step("private_healthy", self.final_private_health)
                if failure == "checkpoint-uncertain":
                    self.failed_phase=WRITE_BOUNDARY
                    self.event("intent:"+WRITE_BOUNDARY)
                    self.mark_pending()
                    raise Blocked("checkpoint acknowledgement lost")
                self.step(WRITE_BOUNDARY, self.clock_boundary)
                self.step("activated", self.activate)
                if failure == "journal-lost-after-activation":
                    with closing(connect(self.sql)) as c, c:
                        c.execute("DELETE FROM events WHERE operation=?", (self.operation,))
                    self.set(ingress=0, admit=0, writers=0, restart=0, boot_fenced=1, workers=0)
                    raise Blocked("fixture journal unavailable")
                def open_ingress():
                    need(failure != "ingress-open-error", "local ingress failed to open")
                    self.set(ingress=1,admit=1)
                self.step("ingress_open", open_ingress)
                self.step("healthy", self.public_health)
                self.timings["ingress_unavailable"] = time.monotonic() - self.ingress_time
                self.step("completed")
                result = "COMPLETE"
        except (Blocked, ValueError, OSError, sqlite3.Error) as exc:
            error = str(exc)
            failure_evidence = self.recovery_evidence()
            # Reacquire exclusive reconciler before recovery; if ownership changed, do not assume authority.
            if self.state()["owner"] != "v2":
                result = "OLD_ACTIVE" if not self.has("intent:maintenance") else "RECOVERY_REQUIRED"
            else:
                try:
                    with self.lock():
                        result = self.recover()
                except (Blocked, ValueError, OSError, sqlite3.Error):
                    result = "RECOVERY_REQUIRED"
        self.timings["total"] = time.monotonic() - self.started
        state = self.state()
        data = db_state(self.path)
        return {"outcome": result, "error": error, "profile": "synthetic-lab", "operation": self.operation,
                "phases": self.recorded_phases, "timings_seconds": self.timings,
                "failure_evidence":failure_evidence, "release_evidence":self.recovery_evidence(),
                "writer_owner": state["owner"], "writer_count": state["writers"], "active_digest": state["active"],
                "cpu_process_seconds":time.process_time()-self.cpu_start,
                "registry_loopback":{"requests":self.registry_reads,"response_body_bytes":self.registry_bytes},
                "source_digest": self.old, "target_digest": self.new, "target_builds": self.target_builds,
                "copy_manifest": self.final_hash, "rehearsal": self.prepared_rehearsal, "migration_proof": self.migration_proof, "history": data["history"],
                "user_write_preserved": bool(data["notes"] and any(n[1] == "synthetic-user-write" for n in data["notes"])),
                "startup_write_preserved": bool(data["notes"] and any(n[1].startswith("startup-") for n in data["notes"])),
                "old_rows": data["old"], "journal_verified": self.journal_ok(), "model": "services, connections, restart and capacity are simulated; no deployment",
                "shadow": {"v1": {"mode": "observe-only", "write": False,
                                   "plan": None, "comparison":"see isolated source-only pipeline/compare_plans.py"},
                           "v2": {"write": state["owner"] == "v2", "plan": self.plan.seal() if self.plan else None}}}


def run_scenario(root: Path, *, failure=None):
    """Never select a server or existing volume. Resources remain in a new child for inspection."""
    return LabRelease(root).run(failure)
