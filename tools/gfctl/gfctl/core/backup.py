"""v2 private SQLite/WAL + communication-media recovery sets; not a production route."""
from __future__ import annotations

from contextlib import closing, ExitStack, contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import time
import uuid

from .backup_fs import (BackupError, copy_private, digest_file, leaf, mkdir, mutation_lock, need, new_file, no_links, pairs,
                        private, publish, read_json, reader, regular, staging, sync_dir, write_json)
from gfctl.contracts import record, validate

DB = "SQLite.db"
MEDIA = "communication-gifs"
MANIFEST = "manifest.json"
LEGACY = "backup-manifest.json"
RELEASE = re.compile(r"[0-9a-f]{40}")
IMAGE = re.compile(r"sha256:[0-9a-f]{64}")
HASH = re.compile(r"[0-9a-f]{64}")
MID = re.compile(r"[0-9]{14}_[A-Za-z][A-Za-z0-9_]*")
GIF = re.compile(r"[0-9a-f]{32}\.gif")
MAX_MEDIA = 3 * 1024 * 1024
KINDS = {"regular-dr", "full-dr", "pre-release"}
RESOURCES = {"database": DB, "communication": MEDIA, "image": "release.oci-digest",
             "templates": "included-in-pinned-image", "secrets": "external-not-included"}


def _db(path, *, writable=False, sealed=False):
    regular(path)
    conn = sqlite3.connect(path.as_uri() + ("?mode=rw" if writable else "?mode=ro") +
                           ("&immutable=1" if sealed else ""), uri=True, timeout=1)
    conn.execute("PRAGMA trusted_schema=OFF")
    if not writable:
        conn.execute("PRAGMA query_only=ON")
    return conn


def _attachment(obj, refs):
    need(isinstance(obj, dict), "malformed attachment")
    obj = {k.casefold(): v for k, v in obj.items()}
    key, size = obj.get("key"), obj.get("size")
    need(isinstance(key, str) and type(size) is int and 0 < size <= MAX_MEDIA, "invalid media key or size")
    guid = uuid.UUID(key)
    need(guid.int != 0, "empty media key")
    name = guid.hex + ".gif"
    need(name not in refs or refs[name] == size, "conflicting attachment sizes")
    refs[name] = size


def _inspect(db, *, deadline=None):
    cap = time.monotonic() + 120
    deadline = cap if deadline is None else min(deadline,cap)
    db.set_progress_handler(lambda: int(time.monotonic() > deadline), 10000)
    try:
        need(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "SQLite integrity failure")
        need(db.execute("PRAGMA foreign_key_check").fetchone() is None, "foreign key mismatch")
        if db.execute("SELECT 1 FROM sqlite_schema WHERE name='__EFMigrationsLock' AND type='table'").fetchone():
            need(not db.execute('SELECT 1 FROM "__EFMigrationsLock" LIMIT 1').fetchone(), "active EF migration")
        hist = [list(row) for row in db.execute('SELECT MigrationId,ProductVersion FROM "__EFMigrationsHistory" ORDER BY MigrationId')]
        need(hist and all(isinstance(k, str) and MID.fullmatch(k) and isinstance(v, str) and 0 < len(v) <= 64
                          for k, v in hist) and len({k for k, _ in hist}) == len(hist), "invalid EF history")
        columns = {row[1].casefold() for row in db.execute('PRAGMA table_info("communication_message")')}
        selected = [k for k in ("gif_attachment_json", "photo_attachment_json", "content_blocks_json") if k in columns]
        refs = {}
        if selected:
            for row in db.execute('SELECT ' + ','.join(selected) + ' FROM "communication_message"'):
                for name, raw in zip(selected, row):
                    if raw is None:
                        continue
                    value = json.loads(raw, object_pairs_hook=pairs)
                    if name != "content_blocks_json":
                        _attachment(value, refs)
                        continue
                    need(isinstance(value, list), "malformed content blocks")
                    for block in value:
                        need(isinstance(block, dict), "malformed content block")
                        block = {k.casefold(): v for k, v in block.items()}
                        if block.get("type") in ("photo", "gif"):
                            _attachment(block.get("media"), refs)
        return hist, refs
    finally:
        db.set_progress_handler(None, 0)


def _media_names(folder):
    if not folder.exists() and not folder.is_symlink():
        return set()
    need(no_links(folder).is_dir(), "unexpected media directory type")
    result = set()
    for path in folder.iterdir():
        info = regular(path)
        need(GIF.fullmatch(path.name) and 0 < info.st_size <= MAX_MEDIA, "unrecognized mutable media dependency")
        result.add(path.name)
    return result


def _entry(root, name):
    size, sha = digest_file(root / name)
    return {"name": name, "size": size, "sha256": sha, "mode": "0600"}


def _capture_meta(bundle):
    with closing(_db(bundle / DB, sealed=True)) as db:
        return _inspect(db)


def _ids(release, image):
    need(isinstance(release, str) and RELEASE.fullmatch(release) and isinstance(image, str) and IMAGE.fullmatch(image),
         "exact release and compatible immutable image digest required")


def _capture_data(stage, source, *, all_media, reserve_check=lambda: None):
    """One verified SQLite/WAL and immutable-media point. Caller owns private staging and publication."""
    reserve_check()
    with new_file(stage / DB):
        pass
    # GF media keys reference immutable files but the DB does not hold a content hash.
    # Remember their filesystem identities before the WAL snapshot to detect same-length
    # replacement, cleanup or rewriting between the DB read and first media copy.
    source_media = source.parent / MEDIA
    def stamp(name):
        st = regular(source_media / name)
        return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    pre_media = {name: stamp(name) for name in _media_names(source_media)}
    captured_at = datetime.now(timezone.utc).isoformat()
    started = time.monotonic()
    def progress(*_):
        reserve_check()
        need(time.monotonic() - started < 120, "SQLite online backup timed out")
    with closing(_db(source)) as live, closing(_db(stage / DB, writable=True)) as snapshot:
        live.backup(snapshot, pages=256, progress=progress)
        need(snapshot.execute("PRAGMA journal_mode=DELETE").fetchone()[0] == "delete", "non-standalone snapshot")
        history, refs = _inspect(snapshot)
    with (stage / DB).open("r+b") as output:
        os.fsync(output.fileno())
    available = _media_names(source_media)
    need(set(refs) <= available, "referenced attachment absent")
    target_media = mkdir(stage, MEDIA)
    chosen = sorted(available if all_media else refs)
    files = [_entry(stage, DB)]
    for name in chosen:
        reserve_check()
        need(pre_media.get(name) == stamp(name), "referenced attachment changed during database snapshot; retry")
        size, sha = copy_private(source_media / name, target_media / name)
        need(name not in refs or size == refs[name], "attachment size differs from captured DB")
        files.append({"name": MEDIA + "/" + name, "size": size, "sha256": sha, "mode": "0600"})
    # Cleanup/replacement during the copy invalidates the point; no partial pack is published.
    if all_media:
        need(set(pre_media) == available == _media_names(source_media), "media inventory changed during complete capture")
    for entry in files[1:]:
        name = entry["name"].split("/")[1]
        need(stamp(name) == pre_media[name] and digest_file(source_media / name) == (entry["size"], entry["sha256"]), "media changed after copy")
    def still_current():
        reserve_check()
        if all_media:
            need(set(pre_media) == _media_names(source_media) and all(stamp(n) == previous for n,previous in pre_media.items()), "full media inventory changed before publishing")
    return files, history, captured_at, still_current


def capture(root: Path, source: Path, *, release: str, image_digest: str, kind="regular-dr", fence=None, source_guard=None):
    """Capture in a pre-existing, owned private vault. fence() must re-prove external writer/delivery isolation."""
    _ids(release, image_digest)
    def source_ok():
        if source_guard is not None:
            need(callable(source_guard) and source_guard() is True, "installed workload or volume identity changed")
    source_ok()
    private(root, True)
    source = no_links(source)
    need(source.name == DB and source.parent != root and not source.parent.is_relative_to(root)
         and not root.is_relative_to(source.parent), "vault must be independent of source volume")
    regular(source)
    for suffix in ("-shm", "-wal", "-journal"):
        sidecar = source.with_name(source.name + suffix)
        if os.path.lexists(sidecar):
            regular(sidecar)
    need(kind in KINDS, "unknown backup type")
    final = kind == "pre-release"
    all_media = kind in {"full-dr", "pre-release"}  # full hourly coverage is NOT an external writer/delivery fence
    def fenced():
        if final:
            need(callable(fence) and fence() is True, "positive external writer and delivery fence required")
    with ExitStack() as stack:
        stack.enter_context(mutation_lock(root))
        fenced()
        if final:
            writer = stack.enter_context(closing(_db(source, writable=True)))
            writer.execute("BEGIN IMMEDIATE")  # Exclude another SQLite writer for the entire same-point capture.
            fenced()
        stage = stack.enter_context(staging(root))
        files, history, captured_at, still_current = _capture_data(stage, source, all_media=all_media)
        fenced()
        artifact_id = "gf-" + uuid.uuid4().hex
        doc = record("BackupManifest", backup_type=kind, backup_id=artifact_id, captured_at=captured_at, files=files,
                     integrity={"algorithm": "SHA-256", "sqlite": "integrity_check", "foreign_keys": "foreign_key_check"},
                     compatibility={"release": release, "image_digest": image_digest, "ef_prefix": history,
                                    "templates": image_digest, "tool": "2.0.0", "schema": 2, "resources": RESOURCES},
                     directory_mode="0700", restore_evidence=[])
        write_json(stage / MANIFEST, doc)
        verify(stage)
        sync_dir(stage / MEDIA)
        sync_dir(stage)
        fenced()
        still_current()
        source_ok()  # Last chance before any visible name is published.
        publish(stage, root / artifact_id)
        return root / artifact_id


def manifest_digest(bundle):
    private(bundle, True)
    return digest_file(private(bundle / MANIFEST))[1]


def verify(bundle: Path, expected_digest: str | None = None):
    private(bundle, True)
    if expected_digest is not None:
        need(HASH.fullmatch(expected_digest) and manifest_digest(bundle) == expected_digest, "sealed manifest differs")
    doc = read_json(private(bundle / MANIFEST))
    validate(doc)
    need(doc.get("kind") == "BackupManifest" and doc.get("schema_version") == 2 and doc["backup_type"] in KINDS
         and re.fullmatch(r"gf-[a-f0-9]{32}", doc.get("backup_id", "")) and doc["restore_evidence"] == []
         and doc.get("directory_mode") == "0700" and doc["integrity"].get("algorithm") == "SHA-256",
         "unknown or incomplete recovery format")
    compat = doc["compatibility"]
    _ids(compat.get("release"), compat.get("image_digest"))
    need(compat.get("resources") == RESOURCES and compat.get("templates") == compat["image_digest"]
         and compat.get("schema") == 2 and compat.get("tool") == "2.0.0", "unknown compatibility contract")
    need({p.name for p in bundle.iterdir()} == {DB, MEDIA, MANIFEST}, "unexpected bundle content")
    folder = private(bundle / MEDIA, True)
    actual = sorted(_media_names(folder))
    entries = doc["files"]
    need([e["name"] for e in entries] == [DB, *(MEDIA + "/" + n for n in actual)], "file membership mismatch")
    for e in entries:
        need(type(e.get("size")) is int and e["size"] > 0 and e.get("mode") == "0600" and
             digest_file(private(bundle / e["name"])) == (e["size"], e.get("sha256")), "backup checksum mismatch")
    history, refs = _capture_meta(bundle)
    need(compat.get("ef_prefix") == history and set(refs) <= set(actual), "EF history or attachment missing")
    need(all((folder / name).stat().st_size == size for name, size in refs.items()), "bad attachment size")
    if doc["backup_type"] == "regular-dr":
        need(set(refs) == set(actual), "unexpected media in referenced set")
    return doc


def classify(path: Path):
    no_links(path)
    if path.is_file():
        with reader(path) as stream:
            need(stream.read(16) == b"SQLite format 3\0", "unknown backup file")
        return "legacy-db-only-incomplete"
    if (path / MANIFEST).is_file():
        return "v2-" + verify(path)["backup_type"]
    doc = read_json(path / LEGACY)
    need(doc.get("version") == 1 and doc.get("mode") in ("referenced", "fenced-full"), "unrecognized legacy format")
    dbname = doc["database"]["name"]
    need(dbname in (DB, "final.db"), "unrecognized legacy database")
    media = doc["media"]
    need(isinstance(media, list) and all(GIF.fullmatch(e["name"]) for e in media), "invalid legacy attachment")
    names = [e["name"] for e in media]
    need(names == sorted(set(names)) and set(names) == _media_names(path / MEDIA), "legacy file membership mismatch")
    for f, e in [(path / dbname, doc["database"]), *((path / MEDIA / v["name"], v) for v in media)]:
        need(digest_file(f) == (e["size"], e["sha256"]), "invalid legacy checksum")
    with closing(_db(path / dbname, sealed=True)) as db:
        _, refs = _inspect(db)
    need(all((path / MEDIA / n).stat().st_size == size for n, size in refs.items())
         and (set(refs) == set(names) if doc["mode"] == "referenced" else set(refs) <= set(names)),
         "invalid legacy references")
    return "legacy-v1-" + doc["mode"]  # Compatible input, NOT independent restore evidence.


def materialize(bundle: Path, parent: Path, leaf_name: str, *, expected_digest: str) -> Path:
    """Materialize fresh private volume; no overwrite, contacts, deliveries or service startup."""
    need(isinstance(expected_digest, str) and HASH.fullmatch(expected_digest), "trusted manifest digest is mandatory")
    target = parent / leaf(leaf_name)
    private(parent, True)
    need(not os.path.lexists(target) and not parent.is_relative_to(bundle) and not bundle.is_relative_to(parent),
         "restore requires a fresh destination outside backup storage")
    doc = verify(bundle, expected_digest)
    with staging(parent) as stage:
        folder = mkdir(stage, MEDIA)
        for e in doc["files"]:
            need(copy_private(bundle / e["name"], stage / e["name"]) == (e["size"], e["sha256"]), "restore copy mismatch")
        hist, refs = _capture_meta(stage)
        need(hist == doc["compatibility"]["ef_prefix"] and all((folder / n).stat().st_size == z for n, z in refs.items()),
             "restored EF/media mismatch")
        sync_dir(folder)
        sync_dir(stage)
        publish(stage, target)
    return target
