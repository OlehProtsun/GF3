"""Consume an already committed APP ring point. No second hourly producer, no live SQLite file copy.

The raw APP manifest is preserved verbatim (the stock .NET SHA strings may be uppercase).
The sealed descriptor covers every payload and approved recovery input. Only the small public,
commissioned Git template allowlist may be exported. No .env, private keys or live Compose secrets.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import stat

from gfctl.adapters import app_backup_metadata as app
from gfctl.core import backup as db
from gfctl.core import backup_fs as fs
from gfctl.core.single_host_retention import CLASSES, HEX, canonical, digest, labels, when

CONFIG = ("deploy/docker-compose.yml", "deploy/docker-compose.https.yml",
          "deploy/security/gf3-guard.service", "deploy/security/gf3-guard.timer")
RECIPE = ("Recover into a NEW private directory. Verify recovery-manifest.json and every checksum; "
          "run SQLite integrity_check and foreign_key_check. Fetch the exact source release and the approved "
          "OCI digests, never a mutable tag. Review the saved versioned templates. Supply TLS, .env, registry "
          "and role secrets only from owner custody. Do not start services or replace live files in this drill.\n").encode()
DESC = "recovery-manifest.json"
META = "backup-manifest.json"
REC = "recovery"
EXTRA = "unreferenced-gifs"


def hashpoint(folder):
    return fs.digest_file(fs.private(folder / DESC))[1]


def write(folder, name, data):
    with fs.new_file(folder / name) as f:
        f.write(data); f.flush(); os.fsync(f.fileno())


def release_context(value):
    keys = {"release", "app_oci_digest", "nginx_oci_digest", "ef_ids_sha256", "approved_templates"}
    fs.need(type(value) is dict and set(value) == keys and db.RELEASE.fullmatch(str(value["release"]))
            and all(db.IMAGE.fullmatch(str(value[k])) for k in ("app_oci_digest", "nginx_oci_digest"))
            and HEX.fullmatch(str(value["ef_ids_sha256"])) and type(value["approved_templates"]) is dict
            and set(value["approved_templates"]) == set(CONFIG)
            and all(HEX.fullmatch(str(h)) for h in value["approved_templates"].values()), "invalid release enrollment")
    return value


def _sealed_data(folder):
    """The APP records media file basenames in its own list; the DB is authoritative for references."""
    stock = fs.read_json(fs.private(folder / META), app.MAX_MANIFEST)
    fs.need(type(stock) is dict and set(stock) == {"version","mode","createdAtUtc","database","media"}
            and type(stock["version"]) is int and stock["version"] == 1 and stock["mode"] == "referenced"
            and app.STOCK_UTC.fullmatch(str(stock["createdAtUtc"])) and type(stock["media"]) is list
            and len(stock["media"]) <= app.MAX_MEDIA, "not a committed APP backup manifest")
    media = fs.private(folder / db.MEDIA, True)
    names = sorted(db._media_names(media))
    fs.need(stock["database"].get("name") == db.DB and [r.get("name") for r in stock["media"]] == names,
            "incomplete APP point")
    for row, path in [(stock["database"], folder/db.DB), *((row, media/row["name"]) for row in stock["media"])]:
        fs.need(type(row) is dict and set(row) == {"name","size","sha256"} and type(row["size"]) is int and
                row["size"] > 0 and app.HASH.fullmatch(str(row["sha256"])) and fs.digest_file(fs.private(path)) ==
                (row["size"], row["sha256"].lower()), "APP payload digest differs")
    hist, refs = db._capture_meta(folder)
    fs.need(set(refs) == set(names) and all(refs[row["name"]] == row["size"] for row in stock["media"]),
            "SQLite and APP media lineage disagree")
    return stock, hist


def latest(ring, now):
    """Official APP names only. Revalidate exact candidate with descriptor/metadata before copying."""
    ring = fs.no_links(ring)
    fd = app.folder(ring)
    try:
        s = os.fstat(fd)
        volume=fs.no_links(ring.parent).lstat()
        fs.need(ring.name==app.DIRECTORY and app.trust(s,volume.st_dev,volume.st_uid), "untrusted APP auto ring")
        names = []
        for i, entry in enumerate(os.scandir(fd)):
            fs.need(i < app.MAX_DIRS, "unbounded APP inventory")
            if app.NAME.fullmatch(entry.name):
                at, _ = app.bundle(fd,entry.name,s.st_dev,s.st_uid,now.timestamp())
                names.append((at,entry.name))
        fs.need(names, "no complete APP backup")
        at, name = max(names)
        fs.need(0 <= now.timestamp()-at <= 3600, "latest APP point outside RPO")
        return ring / name
    finally:
        os.close(fd)


def seal(stage, point, classes, context, templates, *, live_media=None):
    """Caller holds both incumbent locks and a stable active release; disagreement/rotation fails closed."""
    fs.private(stage, True)
    fs.need(not any(stage.iterdir()) and app.NAME.fullmatch(point.name), "unrecognized APP point or stage")
    context = release_context(context)
    labels(classes, "0"*64)
    full = bool(set(classes) & {"nightly","weekly","pre-deploy"})
    fs.need((not full and not templates) or (full and set(templates) == set(CONFIG)), "missing recovery templates")
    dirs = [point, point / db.MEDIA]
    before = [app.stat_mark(fs.no_links(p).lstat()) for p in dirs]
    media = fs.mkdir(stage, db.MEDIA)
    for n in (META, db.DB):
        fs.copy_private(point/n,stage/n)
    doc = fs.read_json(stage/META, app.MAX_MANIFEST)
    fs.need(type(doc) is dict and type(doc.get("media")) is list and len(doc["media"]) <= app.MAX_MEDIA,
            "unbounded stock media inventory")
    for row in doc["media"]:
        name = row.get("name") if type(row) is dict else None
        fs.need(type(name) is str and app.MEDIA.fullmatch(name), "outside stock media inventory")
        fs.copy_private(point/db.MEDIA/name,media/name)
    fs.need(set(os.listdir(point)) == {db.DB, db.MEDIA, META} and set(os.listdir(point/db.MEDIA)) == set(os.listdir(media))
            and before == [app.stat_mark(fs.no_links(p).lstat()) for p in dirs], "APP point rotated or changed")
    stock, hist = _sealed_data(stage)
    fs.need(digest(canonical([r[0] for r in hist])) == context["ef_ids_sha256"], "APP release and captured EF differ")
    paths = [META, db.DB, *(db.MEDIA + "/" + n for n in sorted(os.listdir(media)))]
    if full:
        fs.need(live_media is not None, "complete media inventory required for full class")
        extra = fs.mkdir(stage, EXTRA)
        def media_marks():
            return {n:app.stat_mark(fs.regular(live_media/n)) for n in db._media_names(live_media)}
        previous=media_marks()
        for n in sorted(previous):
            if (media/n).exists():
                fs.need(fs.digest_file(live_media/n) == fs.digest_file(media/n), "live key no longer matches captured bytes")
            else:
                fs.copy_private(live_media/n,extra/n); paths.append(EXTRA+"/"+n)
        fs.need(previous == media_marks(), "full media changed during inventory")
        recovery = fs.mkdir(stage, REC)
        for k in CONFIG:
            raw=templates[k]
            fs.need(type(raw) is bytes and 0 < len(raw) <= 262144 and digest(raw) == context["approved_templates"][k],
                    "unreviewed or modified recovery template")
            name=Path(k).name
            write(recovery,name,raw);paths.append(REC+"/"+name)
        write(recovery,"RECOVERY.txt",RECIPE); paths.append(REC+"/RECOVERY.txt")
    filemap = {k:list(fs.digest_file(stage/k)) for k in sorted(paths)}
    record = {"kind":"gfctl-offsite-point/1","context":context,"captured_utc":stock["createdAtUtc"],
              "classes":classes,"scope":"all-media+recovery" if full else "referenced-media",
              "files":filemap,"ef_history":hist}
    fs.write_json(stage / DESC,record)
    verify(stage,hashpoint(stage))
    return record


def verify(folder, pin):
    fs.private(folder,True)
    fs.need(HEX.fullmatch(str(pin)) and hashpoint(folder) == pin, "unsealed or different recovery descriptor")
    d=fs.read_json(fs.private(folder/DESC));ctx=release_context(d["context"]); labels(d["classes"],pin)
    fs.need(set(d) == {"kind","context","captured_utc","classes","scope","files","ef_history"} and
            d["kind"] == "gfctl-offsite-point/1" and isinstance(d["files"],dict), "unknown recovery schema")
    full = bool(set(d["classes"]) & {"nightly","weekly","pre-deploy"})
    fs.need(d["scope"] == ("all-media+recovery" if full else "referenced-media"), "class/scope mismatch")
    expected_dirs={db.MEDIA} | ({EXTRA,REC} if full else set())
    fs.need(set(os.listdir(folder)) == {db.DB,META,DESC,*expected_dirs}, "extra or missing backup entry")
    stock,hist = _sealed_data(folder); when(d["captured_utc"])
    fs.need(d["captured_utc"] == stock["createdAtUtc"] and hist == d["ef_history"] and
            digest(canonical([r[0] for r in hist])) == ctx["ef_ids_sha256"], "recovery lineage differs")
    paths={META,db.DB,*(db.MEDIA+"/"+r["name"] for r in stock["media"])}
    if full:
        extras=db._media_names(fs.private(folder/EXTRA,True))
        fs.need(not (extras & {r["name"] for r in stock["media"]}), "extra file aliases referenced media")
        paths.update(EXTRA+"/"+n for n in extras)
        recovery=fs.private(folder/REC,True)
        fs.need(set(os.listdir(recovery)) == {Path(k).name for k in CONFIG} | {"RECOVERY.txt"} and
                fs.digest_file(recovery/"RECOVERY.txt")[1] == digest(RECIPE), "incomplete recovery kit")
        for k,h in ctx["approved_templates"].items():
            fs.need(fs.digest_file(recovery/Path(k).name)[1] == h, "different recovery template")
        paths.update(REC+"/"+n for n in os.listdir(recovery))
    fs.need(set(d["files"]) == paths and all(list(fs.digest_file(fs.private(folder/p))) == d["files"][p] for p in paths),
            "sealed backup member mismatch")
    return d
