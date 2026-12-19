"""Append-only typed events with a persistent SHA-256 chain and unique request/consent keys."""
import os
import sqlite3
import json
from contextlib import contextmanager, closing, nullcontext

from gfctl import SCHEMA
from gfctl.contracts import canonical, digest, validate
from gfctl.core.lab import Recovery, private_path, atomic_json, read_private
from gfctl.core.locks import file_lock

DB = "operations.sqlite"
DDL = """
PRAGMA user_version=2;
CREATE TABLE requests (
  request TEXT PRIMARY KEY, payload TEXT NOT NULL, op TEXT UNIQUE NOT NULL, plan TEXT UNIQUE NOT NULL
);
CREATE TABLE events (
  seq INTEGER PRIMARY KEY, op TEXT NOT NULL REFERENCES requests(op), body BLOB NOT NULL,
  previous TEXT NOT NULL, checksum TEXT NOT NULL
);
CREATE INDEX events_by_operation ON events(op,seq);
"""


def initialize(root):
    path = root / DB
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA synchronous=FULL")
        db.executescript(DDL)
        db.commit()
    atomic_json(root/"journal-head.json",{"state":"stable","head":[0,"0"*64]})


def head(db):
    row=db.execute("SELECT seq,checksum FROM events ORDER BY seq DESC LIMIT 1").fetchone()
    return list(row) if row else [0,"0"*64]


@contextmanager
def connect(root, *, write=False):
    path = root / DB
    try:
        private_path(path)
        # mode=rw MUST NOT silently create a replacement for a lost journal.
        db = sqlite3.connect(path.as_uri() + ("?mode=rw" if write else "?mode=ro"), uri=True,
                             timeout=1.0, isolation_level=None)
    except (OSError, sqlite3.Error) as exc:
        raise Recovery("journal missing or unreadable") from exc
    with closing(db), (file_lock(root/"locks"/"journal.lock") if write else nullcontext()):
        try:
            db.execute("PRAGMA foreign_keys=ON")
            if write:
                db.execute("PRAGMA synchronous=FULL")
            ver = db.execute("PRAGMA user_version").fetchone()[0]
            if ver not in ((SCHEMA,) if write else (1, SCHEMA)):
                raise Recovery("unsupported journal version")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise Recovery("journal integrity check failed")
            check_chain(db)
            before=head(db)
            witness_path=root/"journal-head.json"
            try:
                witness=read_private(witness_path)
            except (OSError,ValueError) as exc:
                raise Recovery("independent journal witness missing") from exc
            if witness=={"state":"stable","head":before}:
                pass
            elif (write and isinstance(witness,dict) and witness.get("state")=="pending"
                  and before in (witness.get("prior"),witness.get("candidate"))):
                # Commit either happened or did not. No external effect is replayed here.
                atomic_json(witness_path,{"state":"stable","head":before})
            else:
                raise Recovery("journal shortened, changed or commit acknowledgement interrupted")
            yield db
            if write:
                after=head(db)
                if after!=before:
                    atomic_json(witness_path,{"state":"pending","prior":before,"candidate":after})
                db.commit()
                if after!=before:
                    atomic_json(witness_path,{"state":"stable","head":after})
        except (sqlite3.Error, ValueError, UnicodeError, OSError, KeyError, TypeError, IndexError) as exc:
            raise Recovery("journal damaged, busy or out of space; inspect before retry") from exc


def check_chain(db):
    previous = "0"*64
    last = 0
    requests={r[2]:(r[0],r[1],r[3]) for r in db.execute("SELECT request,payload,op,plan FROM requests")}
    intents=set()
    for seq, op, body, prev, checksum in db.execute("SELECT seq,op,body,previous,checksum FROM events ORDER BY seq"):
        doc = validate(json.loads(body))
        if doc.get("kind")!="OperationEvent" or op not in requests or requests[op][0]!=doc["request_id"]:
            raise Recovery("journal/request cross-reference mismatch")
        if doc["phase"]=="intent":
            r=doc["result"]
            if (op in intents or not isinstance(r,dict) or requests[op][2]!=r.get("plan_id")
                or requests[op][1]!=digest({"plan_digest":r.get("plan_digest"),"actor":doc["actor"]})):
                raise Recovery("operation or consent index mismatch")
            intents.add(op)
        if (seq != last+1 or doc["seq"] != seq or doc["operation_id"] != op or prev != previous
            or checksum != digest({"previous":prev,"event":doc})):
            raise Recovery("journal sequence or checksum mismatch")
        previous, last = checksum, seq
    if intents!=set(requests):
        raise Recovery("request lacks a durable intent")


def append(db, op, fields):
    last = db.execute("SELECT seq,checksum FROM events ORDER BY seq DESC LIMIT 1").fetchone()
    seq, prev = (last[0]+1,last[1]) if last else (1,"0"*64)
    from gfctl.contracts import record
    doc = record("OperationEvent", operation_id=op, seq=seq, **fields)
    db.execute("INSERT INTO events VALUES(?,?,?,?,?)",
               (seq, op, canonical(doc), prev, digest({"previous":prev,"event":doc})))
    return doc


def events(db, op=None):
    if op is None:
        rows = db.execute("SELECT body FROM events ORDER BY seq")
    else:
        rows = db.execute("SELECT body FROM events WHERE op=? ORDER BY seq",(op,))
    return [json.loads(row[0]) for row in rows]
