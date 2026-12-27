"""Frozen portable SQLite catalog framing from gfctl SUPPORT 2f4b1ba / ef-evidence.py."""

import hashlib
import struct

CATALOG = "gfctl-sqlite-catalog-v1"
CATALOG_SQL = """SELECT type,name,tbl_name,sql FROM main.sqlite_schema
 WHERE substr(lower(name),1,7) <> 'sqlite_' AND name <> '__EFMigrationsLock'
 ORDER BY type COLLATE BINARY,name COLLATE BINARY"""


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
                    chunks.append(c)
                    i += 1
                else:
                    closer = ""
        elif c in ("'", '"', chr(96), "["):
            closer = "]" if c == "[" else c
        elif c == "\r" and i + 1 < len(sql) and sql[i + 1] == "\n":
            i += 1
            c = "\n"
        chunks.append(c)
        i += 1
    return "".join(chunks)


def schema_stamp(db):
    h = hashlib.sha256((CATALOG + "\0").encode())
    for row in db.execute(CATALOG_SQL):
        for i, value in enumerate(row):
            _frame(h, _ddl_newlines(value) if i == 3 else value)
    return h.hexdigest()


def read_history(db):
    return [
        r[0]
        for r in db.execute(
            'SELECT MigrationId FROM "__EFMigrationsHistory" ORDER BY MigrationId COLLATE BINARY'
        )
    ]
