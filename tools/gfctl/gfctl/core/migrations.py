"""Host-side EF evidence. Never import or execute a candidate module/SQL here.

DDL from an isolated candidate is *compared* to a narrow grammar constructed
from compiled EF operations. Unrecognized grammar cannot enter the normal path.
All digests describe evidence, not identity, consent, or production authority.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import struct
import tempfile
import time
from contextlib import closing, contextmanager
from pathlib import Path

FORMAT = "gfctl-ef/v1"
CATALOG = "gfctl-sqlite-catalog-v1"
HISTORY = "__EFMigrationsHistory"
LOCK = "__EFMigrationsLock"
PROVIDER = "Microsoft.EntityFrameworkCore.Sqlite"
ORDER = ("N", "A", "A*", "B", "C")
ID = re.compile(r"[0-9]{14}_[A-Za-z0-9_]{1,160}\Z")
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,126}\Z")
HEXDIGEST = re.compile(r"[0-9a-f]{64}\Z")
# Rebuild and historical unknowns never qualify as additive fast-path operations.
REVIEW = {"AlterColumnOperation", "RenameColumnOperation", "RenameTableOperation",
          "RenameIndexOperation", "AddForeignKeyOperation", "AddUniqueConstraintOperation",
          "AddCheckConstraintOperation", "InsertDataOperation", "UpdateDataOperation",
          "AddPrimaryKeyOperation"}
CATALOG_SQL = """SELECT type,name,tbl_name,sql FROM main.sqlite_schema
 WHERE substr(lower(name),1,7) <> 'sqlite_' AND name <> '__EFMigrationsLock'
 ORDER BY type COLLATE BINARY,name COLLATE BINARY"""
MAX_VALUE = 8 * 1024 * 1024


class Blocked(ValueError):
    """Missing, inconsistent, unrecognized, or resource-limited evidence."""


def _check(ok, message):
    if not ok:
        raise Blocked(message)


def _ident(name):
    _check(isinstance(name, str) and NAME.fullmatch(name) and not name.lower().startswith(("sqlite_", "__ef")),
           "Unrecognized/reserved DDL identifier")
    return '"' + name + '"'


def _q(name):
    return '"' + name.replace('"', '""') + '"'


def _hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def _frame(hash_, data):
    if data is None:
        hash_.update(struct.pack(">i", -1))
    else:
        if isinstance(data, str):
            data = data.encode("utf8")
        hash_.update(struct.pack(">I", len(data)))
        hash_.update(data)


def history_stamp(ids):
    h = hashlib.sha256(b"gfctl-sqlite-history-v1\0")
    for key in ids:
        _frame(h, key)
    return h.hexdigest()


def _ddl_newlines(sql):
    if sql is None:
        return None
    chunks, closer, i = [], "", 0
    while i < len(sql):
        c = sql[i]
        if closer:
            if c == closer:
                if i + 1 < len(sql) and sql[i + 1] == closer and closer != "]":
                    chunks.append(c); i += 1
                else:
                    closer = ""
        elif c in ("'", '"', chr(96), "["):
            closer = "]" if c == "[" else c
        elif c == "\r" and i + 1 < len(sql) and sql[i + 1] == "\n":
            i += 1; c = "\n"
        chunks.append(c); i += 1
    return "".join(chunks)


def schema_stamp(db):
    h = hashlib.sha256((CATALOG + "\0").encode())
    for row in db.execute(CATALOG_SQL):
        for i, value in enumerate(row):
            _frame(h, _ddl_newlines(value) if i == 3 else value)
    return h.hexdigest()


def read_history(db):
    return [r[0] for r in db.execute('SELECT MigrationId FROM "__EFMigrationsHistory" ORDER BY MigrationId COLLATE BINARY')]


def doctor_lock(db, runner_state="unknown"):
    """Read only. Absence of a live PID is not an approval to remove an EF lock."""
    obj = db.execute("SELECT type FROM sqlite_schema WHERE name=?", (LOCK,)).fetchone()
    if obj is None:
        state, present = "clear", False
    else:
        layout = list(db.execute("SELECT name,type,\"notnull\",pk,hidden FROM pragma_table_xinfo(?) ORDER BY cid",
                                 (LOCK,))) if obj[0] == "table" else []
        expected = [("Id","INTEGER",1,1,0),("Timestamp","TEXT",1,0,0)]
        if layout != expected:
            state, present = "unknown", True
        else:
            present = bool(db.execute('SELECT 1 FROM "__EFMigrationsLock" LIMIT 1').fetchone())
            state = ("clear" if not present else {"active":"active-runner","confirmed-absent":"possibly-abandoned"}
                     .get(runner_state, "unknown"))
    return {"state": state, "blocking": present, "automaticRemoval": False,
            "recovery": None if not present else "Fence writers; preserve a copy; establish runner ownership and history/schema; request a separately approved recovery."}


def _tokenize_ddl(s):
    # Only for the host-constructed safe grammar and comparison; never a SQL executor.
    scanner = re.compile(r'\s+|"(?:""|[^"])*"|[A-Za-z_][A-Za-z0-9_]*|[(),;]')
    pos, out = 0, []
    for m in scanner.finditer(s):
        _check(m.start() == pos, "Provider SQL contains non-additive syntax")
        pos = m.end()
        if not m[0].isspace():
            out.append(m[0])
    _check(pos == len(s), "Cannot recognize provider SQL")
    return out


def _column(c, table):
    name = _ident(c["Name"])
    _check(c.get("kind") == "AddColumnOperation" and c.get("Table") == table and c.get("Schema") is None,
           "Unsupported column target")
    typ = c["ColumnType"]
    _check(typ in {"TEXT", "INTEGER", "REAL", "BLOB", "NUMERIC"} and type(c.get("IsNullable")) is bool,
           "Unrecognized SQLite type/nullability")
    if any(c.get(k) is not None for k in ("ComputedColumnSql", "DefaultValue", "DefaultValueSql", "Collation", "Comment")):
        return None
    if c.get("IsRowVersion") or c.get("IsDestructiveChange"):
        return None
    if c.get("annotations", {}) not in ({}, {"Sqlite:Autoincrement": True}):
        return None
    return f"{name} {typ} " + ("NULL" if c["IsNullable"] else "NOT NULL")


def _list(items):
    return "(" + ", ".join(_ident(i) for i in items) + ")"


def _effect(op):
    kind = op.get("kind")
    if kind in REVIEW:
        return "B", None
    if kind not in {"CreateTableOperation", "AddColumnOperation", "CreateIndexOperation"}:
        return "C", None
    table = op["Name"] if kind == "CreateTableOperation" else op["Table"]
    t = _ident(table)
    if op.get("Schema") or op.get("annotations") or op.get("IsDestructiveChange"):
        return "C", None
    if kind == "AddColumnOperation":
        column = _column(op, table)
        if not column or not op["IsNullable"]:
            return "B", None
        return "A", f"ALTER TABLE {t} ADD {column};"
    if kind == "CreateIndexOperation":
        if op.get("IsUnique") or op.get("Filter") or op.get("IsDescending"):
            return "B", None
        return "A", f"CREATE INDEX {_ident(op['Name'])} ON {t} {_list(op['Columns'])};"
    if op.get("UniqueConstraints") or op.get("CheckConstraints") or op.get("Comment"):
        return "B", None
    pk = op.get("PrimaryKey")
    columns = op["Columns"]
    _check(columns and len({c["Name"] for c in columns}) == len(columns), "Missing or duplicate columns")
    parts = []
    for c in columns:
        ddl = _column(c, table)
        if ddl is None:
            return "B", None
        if pk and pk["Columns"] == [c["Name"]]:
            ddl += f" CONSTRAINT {_ident(pk['Name'])} PRIMARY KEY"
            if c.get("annotations", {}).get("Sqlite:Autoincrement"):
                ddl += " AUTOINCREMENT"
        parts.append(ddl)
    if pk and len(pk["Columns"]) != 1:
        parts.append(f"CONSTRAINT {_ident(pk['Name'])} PRIMARY KEY {_list(pk['Columns'])}")
    for fk in op.get("ForeignKeys", []):
        if (fk.get("kind") != "AddForeignKeyOperation" or fk.get("PrincipalSchema") or
                fk.get("OnUpdate", "NoAction") != "NoAction" or fk.get("OnDelete") not in {"NoAction", "Restrict", "Cascade"}):
            return "B", None
        if len(fk["Columns"]) != 1 or len(fk["PrincipalColumns"]) != 1:
            return "B", None
        ddl = (f"CONSTRAINT {_ident(fk['Name'])} FOREIGN KEY {_list(fk['Columns'])} "
               f"REFERENCES {_ident(fk['PrincipalTable'])} {_list(fk['PrincipalColumns'])}")
        if fk["OnDelete"] != "NoAction":
            ddl += " ON DELETE " + fk["OnDelete"].upper()
        parts.append(ddl)
    # Match the syntax actually emitted by the selected EF SQLite provider.
    return ("A*" if op.get("ForeignKeys") else "A"), f"CREATE TABLE {t} (\n    " + ",\n    ".join(parts) + "\n);"


def _catalog(x):
    _check(isinstance(x, dict) and x.get("format") == FORMAT and x.get("provider") == PROVIDER, "Wrong catalog/provider")
    for key in ("efVersion", "providerVersion", "nativeSqlite"):
        _check(isinstance(x.get(key), str) and bool(x[key]), f"Missing {key}")
    _check(type(x.get("hasRuntimeSeed")) is bool and isinstance(x.get("migrations"), list) and
           len(x["migrations"]) <= 4096, "Invalid catalog shape/limit")
    ids = []
    for m in x["migrations"]:
        _check(isinstance(m, dict) and set(m) == {"id", "operations", "commands"} and
               isinstance(m["operations"], list) and isinstance(m["commands"], list) and
               isinstance(m["id"], str) and ID.fullmatch(m["id"]), "Invalid migration descriptor")
        ids.append(m["id"])
    _check(ids and ids == sorted(set(ids)), "Duplicate, empty or unordered history")
    return ids


def _classify(m):
    if not m["operations"]:
        # Transparent no-op migrations are consciously not in the normal add-only allowlist.
        return "C", [], "Empty or unaccounted migration"
    effects = [_effect(op) for op in m["operations"]]
    risk = max((x[0] for x in effects), key=ORDER.index)
    cmds = m["commands"]
    if not cmds or any(not isinstance(c, dict) or set(c) != {"text", "suppressTransaction"} or
                       not isinstance(c["text"], str) or type(c["suppressTransaction"]) is not bool for c in cmds):
        return "C", [], "Invalid/missing provider SQL"
    if any(c["suppressTransaction"] for c in cmds):
        return max(("B", risk), key=ORDER.index), [], "Nontransactional command"
    if risk in {"B", "C"}:
        return risk, [], "Separate review required" if risk == "B" else "Destructive, raw SQL or unknown"
    expected = [ddl for _, ddl in effects]
    if len(expected) != len(cmds) or any(_tokenize_ddl(a) != _tokenize_ddl(c["text"]) for a, c in zip(expected, cmds)):
        return "C", [], "Actual provider SQL differs from the trusted additive grammar"
    return risk, expected, ""


def plan(baseline, candidate, observed_ids, *, baseline_schema, observed_schema):
    """Classification only. A complete isolated comparison and host authorization are still required."""
    pending, reasons, ddl, risk, observations = [], [], [], "N", []
    try:
        old, target = _catalog(baseline), _catalog(candidate)
        _check(all(baseline[k] == candidate[k] for k in ("provider", "providerVersion", "efVersion", "nativeSqlite")),
               "Provider version changed; requalification required")
        _check(baseline["hasRuntimeSeed"] is False and candidate["hasRuntimeSeed"] is False, "Unreviewed runtime seed")
        _check(list(observed_ids) == old and target[:len(old)] == old, "Baseline/history prefix mismatch or newer database")
        _check(isinstance(baseline_schema, str) and HEXDIGEST.fullmatch(baseline_schema) and baseline_schema == observed_schema,
               "Unregistered baseline or schema drift")
        for a, b in zip(baseline["migrations"], candidate["migrations"]):
            _check(_hash(a) == _hash(b), f"Previous migration changed: {a['id']}")
        for m in candidate["migrations"][len(old):]:
            pending.append(m["id"])
            kinds = [o.get("kind") for o in m["operations"]]
            observations.append({"id":m["id"], "kinds":kinds,
                                 "seedOperations":[k for k in kinds if k in {"InsertDataOperation","UpdateDataOperation","DeleteDataOperation"}],
                                 "mayRebuild":("AlterColumnOperation" in kinds or any("ef_temp_" in str(c.get("text","")) for c in m["commands"])),
                                 "nontransactional":any(c.get("suppressTransaction") is True for c in m["commands"])})
            grade, statements, reason = _classify(m)
            risk = max((risk, grade), key=ORDER.index)
            ddl.extend(statements)
            if reason:
                reasons.append(f"{m['id']}: {reason}")
    except (AttributeError, KeyError, ValueError, TypeError, RecursionError, OverflowError) as e:
        risk, reasons = "C", [str(e)]
    return {"policy": "gfctl-migrations/1", "risk": risk, "allowed": False, "eligible": risk in {"N", "A", "A*"},
            "decision": "needs-independent-rehearsal" if risk in {"N", "A", "A*"} else "blocked",
            "pending": pending, "reasons": reasons, "ddl": ddl, "observations":observations, "artifact": _hash(candidate)}


def enroll_baseline(catalog, independent_catalog, local_schema, independent_schema):
    """Two artifacts from separate reviewed sources. Authority/source provenance is a caller responsibility."""
    ids = _catalog(catalog)
    _check(_hash(catalog) == _hash(independent_catalog) and isinstance(local_schema, str)
           and HEXDIGEST.fullmatch(local_schema) and local_schema == independent_schema, "Baseline evidence disagrees")
    return {"format": "gfctl-enrollment/v1", "catalog": _hash(catalog), "history": history_stamp(ids),
            "schema": local_schema, "normalization": CATALOG}


def _open(path):
    path = Path(path).resolve(strict=True)
    _check(path.is_file() and path.stat().st_size > 0, "Missing database snapshot")
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=3)
    db.execute("PRAGMA query_only=ON")
    db.execute("PRAGMA trusted_schema=OFF")
    db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_VALUE)
    db.execute("BEGIN")
    return db


def _size_guard(db, budget):
    count = db.execute("PRAGMA page_count").fetchone()[0]
    size = db.execute("PRAGMA page_size").fetchone()[0]
    _check(count * size <= budget, "Scratch/database quota exceeded")


def _schema_rows(db):
    # Compare every object; preserve expression text inside literals/quoted names,
    # trigger/view bodies and all operators. Only normalize line separators outside quotes.
    count, size = db.execute("SELECT count(*),coalesce(sum(length(CAST(sql AS BLOB))),0) FROM main.sqlite_schema").fetchone()
    _check(count <= 8192 and size <= 8*1024*1024, "Schema inventory quota exceeded")
    out = {}
    for typ, name, tbl, sql in db.execute(CATALOG_SQL):
        out[typ, name] = (tbl, _ddl_newlines(sql))
    return out


def _rows_hash(db, table, columns, work, quota, until):
    """External counted multiset: no ORDER BY user collation, no in-memory table/PK requirement."""
    with tempfile.TemporaryDirectory(dir=work) as subdir, closing(sqlite3.connect(Path(subdir) / "rows.sqlite")) as spool:
        spool.execute("PRAGMA journal_mode=OFF")  # disposable, contains digests only
        spool.execute("PRAGMA cache_size=-512")
        spool.execute(f"PRAGMA max_page_count={quota // 4096}")
        spool.execute("CREATE TABLE hashes(h BLOB PRIMARY KEY,n INTEGER NOT NULL) WITHOUT ROWID")
        count = 0
        for row in db.execute("SELECT " + ",".join(_q(c) for c in columns) + " FROM " + _q(table)):
            if count % 128 == 0:
                _check(time.monotonic() <= until, "Rehearsal time quota exceeded")
            digest = hashlib.sha256(b"gfctl-typed-row/v1\0")
            for v in row:
                if v is None:
                    tag, data = b"n", None
                elif type(v) is int:
                    tag, data = b"i", struct.pack(">q", v)
                elif type(v) is float:
                    tag, data = b"f", struct.pack(">d", v)
                elif isinstance(v, str):
                    tag, data = b"t", v.encode("utf8")
                elif isinstance(v, bytes):
                    tag, data = b"b", v
                else:
                    raise Blocked("Unsupported SQLite storage class")
                digest.update(tag)
                _frame(digest, data)
            spool.execute("INSERT INTO hashes VALUES (?,1) ON CONFLICT(h) DO UPDATE SET n=n+1", (digest.digest(),))
            count += 1
        result = hashlib.sha256(b"gfctl-counted-multiset/v1\0")
        for value, n in spool.execute("SELECT h,n FROM hashes ORDER BY h"):
            result.update(value)
            result.update(struct.pack(">Q", n))
        return count, result.hexdigest()


def _probe_child(op, reference, ddl):
    """Use a separate disposable in-memory schema. Never delete or insert into a user table."""
    fks = op["ForeignKeys"]
    with closing(sqlite3.connect(":memory:")) as probe:
        probe.execute("PRAGMA foreign_keys=ON")
        seen = {}
        for f in fks:
            t, p = f["PrincipalTable"], f["PrincipalColumns"][0]
            key = list(reference.execute("SELECT name,type,pk FROM pragma_table_xinfo(?) WHERE pk<>0 ORDER BY pk", (t,)))
            _check(len(key) == 1 and key[0][0] == p and key[0][1] in {"INTEGER", "TEXT"}, "FK target is not a supported stable PK")
            if t not in seen:
                probe.execute(f"CREATE TABLE {_ident(t)} ({_ident(p)} {key[0][1]} PRIMARY KEY)")
                probe.execute(f"INSERT INTO {_ident(t)} VALUES (?)", (1,))
                seen[t] = p
            _check(seen[t] == p, "Inconsistent FK target")
        probe.execute(ddl)
        names = [c["Name"] for c in op["Columns"]]
        values = [1 if c["ColumnType"] != "BLOB" else b"fixture" for c in op["Columns"]]
        insert = f"INSERT INTO {_ident(op['Name'])} (" + ",".join(map(_ident, names)) + ") VALUES (" + ",".join("?" * len(names)) + ")"
        for f in fks:
            idx = names.index(f["Columns"][0])
            invalid = list(values)
            invalid[idx] = 900001
            try:
                probe.execute(insert, invalid)
            except sqlite3.IntegrityError as e:
                _check(getattr(e, "sqlite_errorcode", None) == sqlite3.SQLITE_CONSTRAINT_FOREIGNKEY,
                       "Orphan probe failed for a different constraint")
            else:
                raise Blocked("Orphan accepted")
        probe.execute(insert, values)
        for f in fks:
            probe.execute("SAVEPOINT fk_probe")
            try:
                probe.execute(f"DELETE FROM {_ident(f['PrincipalTable'])}")
                _check(f["OnDelete"] == "Cascade" and probe.execute(f"SELECT count(*) FROM {_ident(op['Name'])}").fetchone() == (0,),
                       "Cascade behavior is inconsistent")
            except sqlite3.IntegrityError as e:
                _check(f["OnDelete"] != "Cascade" and e.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_FOREIGNKEY,
                       "Expected cascade failed")
            finally:
                probe.execute("ROLLBACK TO fk_probe")
                probe.execute("RELEASE fk_probe")


def verify_rehearsal(baseline, candidate, before_file, after_file, *, baseline_schema,
                     before_media, after_media, scratch_root=None, quota_bytes=256*1024*1024, timeout=120):
    """Compare two consistent copies to an independent host projection and a complete media inventory.

    quota_bytes bounds each of two temporary DBs (schema projection + counted multiset).
    Media inventories must be complete hashes obtained independently on the two snapshots
    (DR layer resolves the referenced files). Unknown B/C invariant packages never pass here.
    Caller must authenticate/enroll the baseline and bind this evidence to the exact artifact.
    """
    _check(isinstance(quota_bytes, int) and 65536 <= quota_bytes <= 2**40 and 0 < timeout <= 3600, "Invalid quota")
    until = time.monotonic() + timeout
    with _closing_copies(before_file, after_file) as (old, new), tempfile.TemporaryDirectory(dir=scratch_root) as work:
        for db in (old, new):
            db.set_progress_handler(lambda: int(time.monotonic() > until), 2000)
            _size_guard(db, quota_bytes)
            _check(not doctor_lock(db)["blocking"], "EF runner lock is present")
            _check(list(db.execute("PRAGMA integrity_check(1)")) == [("ok",)], "Integrity check failed")
            _check(not db.execute("PRAGMA foreign_key_check").fetchone(), "Foreign key check failed")
        result = plan(baseline, candidate, read_history(old), baseline_schema=baseline_schema, observed_schema=schema_stamp(old))
        _check(result["eligible"], "; ".join(result["reasons"]) or "Not eligible")
        target = _catalog(candidate)
        _check(read_history(new) == target, "Post-rehearsal history is partial, newer, or reordered")
        hq = 'SELECT MigrationId,ProductVersion FROM "__EFMigrationsHistory" ORDER BY MigrationId COLLATE BINARY'
        old_history = list(old.execute(hq))
        new_history = list(new.execute(hq))
        _check(new_history[:len(old_history)] == old_history, "Historical EF version metadata changed")
        _check(all(isinstance(v, str) and v != "" for _, v in new_history), "Missing EF product version")
        ef_parts = candidate["efVersion"].split(".")
        version = ".".join(ef_parts[:3]) if len(ef_parts) == 4 and ef_parts[3] == "0" else candidate["efVersion"]
        _check(all(v == version for _,v in new_history[len(old_history):]), "New EF history product version differs from candidate")
        _check(isinstance(before_media, dict) and isinstance(after_media, dict) and before_media == after_media and
               all(isinstance(k, str) and isinstance(v, str) and HEXDIGEST.fullmatch(v) for k, v in before_media.items()),
               "Media inventory missing or changed")
        for pragma in ("encoding", "page_size", "user_version", "application_id", "auto_vacuum"):
            _check(old.execute("PRAGMA "+pragma).fetchone() == new.execute("PRAGMA "+pragma).fetchone(),
                   f"Database property changed: {pragma}")
        def sequences(db):
            exists=db.execute("SELECT 1 FROM sqlite_schema WHERE name='sqlite_sequence' AND type='table'").fetchone()
            if not exists:
                return []
            rows=list(db.execute("SELECT name,seq FROM sqlite_sequence ORDER BY name COLLATE BINARY,seq LIMIT 8193"))
            _check(len(rows)<=8192,"SQLite sequence inventory quota exceeded")
            return rows
        _check(sequences(old) == sequences(new), "Autoincrement sequence changed")
        tables = {r[1] for r in old.execute(CATALOG_SQL) if r[0] == "table" and r[1] != HISTORY}
        tested_fk = 0
        with closing(sqlite3.connect(Path(work) / "reference.sqlite")) as reference:
            def progress(status, left, total):
                _check(time.monotonic() <= until, "Rehearsal time quota exceeded")
            old.backup(reference, pages=128, progress=progress)
            reference.execute("PRAGMA journal_mode=OFF")
            reference.execute("PRAGMA trusted_schema=OFF")
            reference.execute("PRAGMA foreign_keys=ON")
            pg = reference.execute("PRAGMA page_size").fetchone()[0]
            reference.execute(f"PRAGMA max_page_count={quota_bytes // pg}")
            reference.set_progress_handler(lambda: int(time.monotonic() > until), 2000)
            for m in candidate["migrations"][len(old_history):]:
                for op in m["operations"]:
                    grade, ddl = _effect(op)
                    if grade == "A*":
                        _check(all(f["PrincipalTable"] in tables for f in op["ForeignKeys"]),
                               "Child FK target was not an established baseline parent")
                        _probe_child(op, reference, ddl)
                        tested_fk += len(op["ForeignKeys"])
                    reference.execute(ddl)  # Only the trusted host builder's SQL, not the assembly's text.
            _check(_schema_rows(reference) == _schema_rows(new), "Physical schema differs from independently projected DDL")
            for m in candidate["migrations"][len(old_history):]:
                for op in m["operations"]:
                    if op["kind"] == "CreateTableOperation":
                        _check(new.execute(f"SELECT 1 FROM {_ident(op['Name'])} LIMIT 1").fetchone() is None, "Unexpected seed in new table")
                    if op["kind"] == "AddColumnOperation":
                        _check(new.execute(f"SELECT 1 FROM {_ident(op['Table'])} WHERE {_ident(op['Name'])} IS NOT NULL LIMIT 1").fetchone() is None,
                               "Unexpected values in additive column")
        checked_rows = 0
        for t in sorted(tables):
            cols = [r[0] for r in old.execute("SELECT name FROM pragma_table_xinfo(?) ORDER BY cid", (t,))]
            a = _rows_hash(old, t, cols, work, quota_bytes, until)
            b = _rows_hash(new, t, cols, work, quota_bytes, until)
            _check(a == b, f"Existing rows changed: {t}")
            checked_rows += a[0]
        return {**result, "allowed": True, "decision": "qualified-for-review", "productionAuthorized": False,
                "beforeSchema": schema_stamp(old), "targetSchema": schema_stamp(new),
                "beforeHistory": history_stamp(read_history(old)), "targetHistory": history_stamp(target),
                "checkedTables": len(tables), "checkedRows": checked_rows, "fkProbes": tested_fk,
                "media": _hash(before_media), "normalization": CATALOG}


@contextmanager
def _closing_copies(before, after):
    try:
        with closing(_open(before)) as a, closing(_open(after)) as b:
            yield a, b
    except (sqlite3.Error, OSError, UnicodeError) as e:
        raise Blocked(f"SQLite/resource verification incomplete: {e}") from e

def pinned_prefix(candidate, receipt):
    """For the lab historical receipt only. Never self-enroll a host from a candidate."""
    _catalog(candidate)
    _check(isinstance(receipt,dict) and receipt.get("format") == "gfctl-historical-lab/v1" and
           receipt.get("normalization") == CATALOG, "Unsupported independent baseline receipt")
    _check(receipt.get("metadata") == {k:v for k,v in candidate.items() if k != "migrations"},
           "Baseline provider/format/seed mismatch")
    ids = receipt.get("identities")
    _check(isinstance(ids,list) and ids and len(ids) <= len(candidate["migrations"]), "Missing or newer baseline")
    prefix = candidate["migrations"][:len(ids)]
    _check([[row["id"],_hash(row)] for row in prefix] == ids, "Historical compiled migration identity mismatch")
    return {**candidate, "migrations":prefix}


def as_contract(baseline, candidate, evidence):
    """Wire form; candidate-produced reports must NOT be passed as host-verifier evidence."""
    from gfctl.contracts import record
    _check(evidence.get("artifact") == _hash(candidate), "Artifact/result mismatch")
    ids = _catalog(baseline)
    return record("MigrationPlan", baseline_history=ids, prior_identities=[_hash(x) for x in baseline["migrations"]],
                  target_schema=evidence.get("targetSchema"),
                  operations=[{"id":x["id"], "kinds":[op.get("kind") for op in x["operations"]]}
                              for x in candidate["migrations"][len(ids):]],
                  invariants=["prior-compiled-identities","exact-history","physical-ddl","full-typed-row-multisets",
                              "empty-new-tables","null-additive-columns","stable-parent-pk","fk-probes","all-media"],
                  risk=evidence["risk"], decision=evidence["decision"], evidence=dict(evidence,productionAuthorized=False))
