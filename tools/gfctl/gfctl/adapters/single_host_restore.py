"""Recover a completed local Backup to a separate private folder; never touch the live volume.

A second invocation verifies a previously published verified copy. It never replaces one.
An interrupted copy is quarantined behind its point-specific intent: no automatic retry.
"""
import os
from pathlib import Path
import time
from gfctl.adapters import single_host_backup as backup
from gfctl.core import backup_fs as fs

ROOT = "managed-restore-verification"


def need(ok):
    fs.need(ok, "local recovery point, authority or isolated destination is not verified")


def _parts(ctrl, request, fds):
    need(backup.stock.exact(request, 32))
    ctrl._app_locks_held(fds)
    state = ctrl.load()
    ctrl.maintenance_idle()
    need(state["owner"] == "v2" and state["active"] is None)
    row = state["requests"].get(request)
    need(type(row) is dict and row["action"] == backup.ACTION and row["status"] == "backup-completed"
         and backup.stock.exact(row["result_sha256"], 64) and ctrl.backup_site() == row["backup_site"])
    point = backup._shelf(ctrl, create=False) / ("local-" + request)
    doc = fs.read_json(fs.private(point / backup.MANIFEST))
    binding = {k: (request if k == "request" else row[k]) for k in backup.BIND}
    binding["approval"] = row["approval"]
    ident = doc["identity"]
    summary = backup.verify_point(point, binding, ident, expected=row["result_sha256"])
    return point, binding, ident, doc, {"kind":"gfctl-isolated-local-restore/1",
        "request":request, "manifest_sha256":summary["manifest_sha256"], "release":ident["release"],
        "database_bytes":summary["database_bytes"], "media_count":summary["media_count"],
        "media_bytes":summary["media_bytes"], "ef_count":summary["ef_count"],
        "boot":ctrl.boot_id(), "owner_generation":state["generation"], "ledger_sha256":backup.digest(state),
        "ingress_sha256":ctrl.current_v2_ingress()}


def plan(ctrl, request):
    """No changes, even when the restore shelf doesn't exist."""
    with ctrl.app_locks() as fds:
        *_, details = _parts(ctrl, request, fds)
        details["issued"] = int(time.time())
        return details


def _root(ctrl):
    p = ctrl.state.parent / ROOT
    if not os.path.lexists(p):
        p.mkdir(mode=0o700)
        fs.sync_dir(p.parent)
    fs.private(p, True)
    need(p.stat().st_dev == p.parent.stat().st_dev)
    return p


def materialize(ctrl, review, confirmation):
    """Only materialize below a fixed, private sibling of the backup shelf using no-replace."""
    need(type(review) is dict and backup.stock.exact(review.get("request"), 32)
         and confirmation == "RESTORE " + review["request"] and type(review.get("issued")) is int)
    request = review["request"]
    with ctrl.app_locks() as fds:
        original, binding, ident, doc, current = _parts(ctrl, request, fds)
        def guard():
            ctrl._app_locks_held(fds)
            state = ctrl.load()
            need(state["owner"] == "v2" and state["active"] is None and ctrl.boot_id() == current["boot"]
                 and backup.digest(state) == current["ledger_sha256"]
                 and ctrl.current_v2_ingress() == current["ingress_sha256"]
                 and review["issued"] <= int(time.time()) < review["issued"] + 300)
        need({**current, "issued":review["issued"]} == review)
        guard()
        root = _root(ctrl)
        final = root / original.name
        intent = root / ("intent-" + request + ".json")
        note = {"kind":"gfctl-local-restore-copy-intent/1", "request":request,
                "manifest_sha256":current["manifest_sha256"], "source_site":ctrl.backup_site(),
                "destination_parent":backup._node(root.stat())}
        def verify(p):
            x = backup.verify_point(p, binding, ident, expected=current["manifest_sha256"])
            for rel in (backup.MANIFEST, *(e["name"] for e in doc["files"])):
                need(not os.path.samestat((original / rel).lstat(), (p / rel).lstat()))
            return x
        replay = os.path.lexists(final)
        if replay:
            need(fs.read_json(fs.private(intent)) == note)
        else:
            size = current["database_bytes"] + current["media_bytes"] + (original/backup.MANIFEST).stat().st_size
            sv = os.statvfs(root)
            need(sv.f_bavail * sv.f_frsize >= size + backup.MIN_FREE and sv.f_favail >= 24 + current["media_count"])
            # O_EXCL records commitment before any bytes are copied. A crash cannot start a second copy.
            fs.write_json(intent, note)
            fs.sync_dir(root)
            with fs.staging(root) as stage:
                media = fs.mkdir(stage, backup.data.MEDIA)
                for entry in doc["files"]:
                    name = entry["name"]  # verify_point compared against a strict media filename inventory
                    need(fs.copy_private(original / name, stage / name) == (entry["size"], entry["sha256"]))
                need(fs.copy_private(original / backup.MANIFEST, stage / backup.MANIFEST)[1] == current["manifest_sha256"])
                verify(stage)
                fs.sync_dir(media)
                fs.sync_dir(stage)
                guard()
                need(_parts(ctrl, request, fds)[-1] == current)
                fs.publish(stage, final)
        post = verify(final)
        guard()
        return {**post, "verified_separate_copy":True, "already_published":replay,
                "location":ROOT + "/" + final.name, "live_volume_changed":False,
                "application_started":False, "offsite_verified":False}
