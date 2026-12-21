"""Bounded read-only SQLite online snapshot of a disposable synthetic database; returns no row content."""
import hashlib,sqlite3
from contextlib import closing
from pathlib import Path
def logical_sha(source):
    if not source.is_absolute() or source.is_symlink() or not source.is_file():raise ValueError("unexpected synthetic database")
    with closing(sqlite3.connect(source.as_uri()+"?mode=ro",uri=True,timeout=4)) as src,closing(sqlite3.connect(":memory:")) as copy:
        src.execute("pragma query_only=ON")
        pages=src.execute("pragma page_count").fetchone()[0];size=src.execute("pragma page_size").fetchone()[0]
        if not 0<pages*size<=16*1024**2:raise ValueError("outside enrolled synthetic dataset size")
        src.backup(copy,pages=256,sleep=0.01)
        if copy.execute("pragma integrity_check").fetchall()!=[("ok",)] or copy.execute("pragma foreign_key_check").fetchall():
            raise ValueError("live synthetic snapshot integrity failed")
        digest=hashlib.sha256()
        for row in copy.iterdump():digest.update(row.encode("utf-8")+b"\n")
        return digest.hexdigest()
