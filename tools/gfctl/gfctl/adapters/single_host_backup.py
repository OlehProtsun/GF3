"""One fixed online local-data backup for a commissioned v2 owner. No service control, restore, retention or offsite access."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
from types import ModuleType

from gfctl.adapters import single_host_deploy as stock
from gfctl.adapters import single_host_observation as obs
from gfctl.adapters.installed_identity import trusted_file
from gfctl.core import backup as data
from gfctl.core import backup_fs as fs
from gfctl.core.lab import Blocked

ACTION = "backup-local"
FORMAT = "gfctl-v2-same-host-local-data/1"
DEST = "managed-local-backups"
MANIFEST = "backup-manifest.json"
MIN_FREE = 256 << 20
BIND = ("request", "generation", "boot", "target", "issued")
HOST = re.compile(r"[a-f0-9]{64}")


def need(ok):
    fs.need(ok, "same-host local backup is unavailable or changed; no new point confirmed")


def digest(value):
    return hashlib.sha256(stock.canonical(value)).hexdigest()


def open_controller():
    """Only the currently reviewed fixed file, never an ambient module or a caller-selected command."""
    stock.verify_tools()
    registry = json.loads(trusted_file(stock.REVIEW, 8192), object_pairs_hook=stock.pairs)
    raw = trusted_file(stock.GATE, 2 << 20)
    need(hashlib.sha256(raw).hexdigest() == registry["sha256"]["control"])
    gate = ModuleType("_gfctl_reviewed_local_backup_gate")
    gate.__file__ = str(stock.GATE)
    try:
        exec(compile(raw, gate.__file__, "exec", dont_inherit=True), gate.__dict__)
    except SystemExit:
        # A reviewed but CLI-only/incompatible artifact must fail closed, not terminate a Textual worker or the operator.
        # Never try a different path, parser, legacy shell, or simulated authority.
        raise Blocked("reviewed same-host Control cannot provide the installed authority") from None
    ctrl = gate.Control()
    ctrl.reviewed_tools()
    return ctrl


def _node(st):
    return [st.st_dev, st.st_ino]


def _snapshot_identity(ctrl):
    """Fixed local volume, known healthy incumbent, its exact EF source history, destination parent."""
    current = ctrl.workload()
    prep = ctrl.stock_preparer()
    head = prep.check_checkout()
    _, active = prep.active_release()
    app, nginx = obs.inventory()
    vol = obs.volume()
    src = vol.path / data.DB
    st = fs.regular(src)
    need(src.parent == obs.DATA and active["sha"] == head and stock.exact(head, 40)
         and stock.exact(current, 64) and app[2] == "running" and app[5] == "healthy" and nginx[2] == "running")
    for sfx in ("-wal", "-shm", "-journal"):
        side = src.with_name(src.name + sfx)
        if os.path.lexists(side):
            fs.regular(side)
    # These are database schema identities, not data. No secrets or row values enter the plan/receipt.
    _, raw = ctrl.reviewed_tools()
    helper = ModuleType("_gfctl_verified_migration_inventory")
    helper.__file__ = str(ctrl.files["maintenance"])
    exec(compile(raw["maintenance"], helper.__file__, "exec", dont_inherit=True), helper.__dict__)
    ids = list(helper.migration_ids(prep.release.git, head))
    need(0 < len(ids) <= 4096 and all(type(x) is str and data.MID.fullmatch(x) for x in ids))
    parent = ctrl.state.parent
    # State was just sealed-read by Control.load on the same pair of incumbent locks.
    pst = parent.lstat()
    need(stat.S_ISDIR(pst.st_mode) and pst.st_uid == ctrl.uid and not pst.st_mode & 0o022)
    return {"release": head, "workload_sha256": current, "app_container": app[0],
            "volume": vol.identity, "db_inode": _node(st), "shelf_parent": _node(pst),
            "ef_ids_sha256": digest(ids)}, src


def plan(ctrl, *, read=_snapshot_identity):
    with ctrl.app_locks() as fds:
        state = ctrl.load()
        need(state["owner"] == "v2" and state["active"] is None)
        identity, _ = read(ctrl)
        proposal = ctrl.backup_plan(secrets.token_hex(16), digest(identity), fds=fds)
    return {"plan": proposal, "approval": digest(proposal), "identity": identity}


def _capacity(root):
    s = os.statvfs(root)
    return s.f_bavail * s.f_frsize


def _source_size(src):
    n = fs.regular(src).st_size
    for sfx in ("-wal", "-shm", "-journal"):
        side = src.with_name(src.name + sfx)
        if os.path.lexists(side):
            n += fs.regular(side).st_size
    folder = src.parent / data.MEDIA
    n += sum(fs.regular(folder / name).st_size for name in data._media_names(folder))
    return n


def _shelf(ctrl, *, create):
    parent = ctrl.state.parent
    shelf = parent / DEST
    if create and not os.path.lexists(shelf):
        os.mkdir(shelf, 0o700)
        fs.sync_dir(parent)
    fs.private(shelf, True)
    need(shelf.stat().st_dev == parent.stat().st_dev)
    return shelf


def _binding(review):
    p = review["plan"]
    return {**{k: p[k] for k in BIND}, "approval": review["approval"]}


def verify_point(folder, binding, identity, *, expected=None):
    """Re-open durable bytes. A data capture does not confer release, writer, or independent DR authority."""
    fs.private(folder, True)
    need({p.name for p in folder.iterdir()} == {data.DB, data.MEDIA, MANIFEST})
    manifest_file = fs.private(folder / MANIFEST)
    body = fs.read_json(manifest_file)
    manifest_sha = fs.digest_file(manifest_file)[1]
    need(expected is None or manifest_sha == expected)
    need(type(body) is dict and set(body) == {"kind", "point", "created_utc", "identity", "files", "ef_history",
                                               "scope", "control"} and body["kind"] == FORMAT
         and body["scope"] == "local-data-online-full" and body["control"] == binding
         and body["identity"] == identity and body["point"] == "local-" + binding["request"]
         and type(body["created_utc"]) is str and len(body["created_utc"]) <= 64
         and digest(identity) == binding["target"])
    media = fs.private(folder / data.MEDIA, True)
    names = sorted(data._media_names(media))
    files = body["files"]
    need(type(files) is list and [e["name"] for e in files] == [data.DB, *(data.MEDIA + "/" + n for n in names)])
    for e in files:
        need(type(e) is dict and set(e) == {"name","mode","size","sha256"} and e["mode"] == "0600"
             and type(e["size"]) is int and e["size"] > 0
             and fs.digest_file(fs.private(folder / e["name"])) == (e["size"], e["sha256"]))
    history, refs = data._capture_meta(folder)
    need(body["ef_history"] == history and digest([r[0] for r in history]) == identity["ef_ids_sha256"]
         and set(refs) <= set(names) and all((media / n).stat().st_size == size for n, size in refs.items()))
    return {"manifest_sha256": manifest_sha, "database_bytes": files[0]["size"], "media_count": len(names),
            "media_bytes": sum(e["size"] for e in files[1:]), "ef_count": len(history), "point": body["point"]}


def _point(ctrl, review, src, guard):
    shelf = _shelf(ctrl, create=False)
    src = fs.no_links(src)
    need(src.name == data.DB and not shelf.is_relative_to(src.parent) and not src.parent.is_relative_to(shelf))
    def reserve():
        need(_capacity(shelf) >= MIN_FREE)
    need(_capacity(shelf) >= MIN_FREE + 2 * _source_size(src))
    name = "local-" + review["plan"]["request"]
    target = shelf / fs.leaf(name)
    need(not os.path.lexists(target))
    binding, ident = _binding(review), review["identity"]
    # Fixed protected destination, two stock locks throughout. A new stage is never a published point.
    with fs.staging(shelf) as stage:
        entries, ef, utc, unchanged = data._capture_data(stage, src, all_media=True, reserve_check=reserve)
        need(digest([row[0] for row in ef]) == ident["ef_ids_sha256"])
        fs.write_json(stage / MANIFEST, {"kind": FORMAT, "scope":"local-data-online-full", "control": binding,
                      "identity": ident, "point": name, "created_utc": utc, "files": entries, "ef_history": ef})
        result = verify_point(stage, binding, ident)
        fs.sync_dir(stage / data.MEDIA)
        fs.sync_dir(stage)
        guard()
        unchanged()
        fs.publish(stage, target)  # Atomic no-replace on the same filesystem.
        return verify_point(target, binding, ident, expected=result["manifest_sha256"])


def apply(ctrl, review, confirmation, *, read=_snapshot_identity):
    """Never re-execute a request. Capture in process while holding both actual stock flock descriptions."""
    p = review["plan"]
    need(stock.exact(p.get("request"), 32) and confirmation == "BACKUP " + p["request"]
         and review["approval"] == digest(p) and p.get("action") == ACTION and digest(review["identity"]) == p["target"])
    with ctrl.app_locks() as fds:
        state = ctrl.load()
        old = state["requests"].get(p["request"])
        if old is not None:
            need(old["action"] == ACTION and old["approval"] == review["approval"]
                 and old["target"] == p["target"] and old["status"] == "backup-completed")
            result = verify_point(_shelf(ctrl, create=False) / ("local-" + p["request"]),
                                  _binding(review), review["identity"], expected=old["result_sha256"])
            return dict(result, replayed_readback=True)
        identity, src = read(ctrl)
        need(identity == review["identity"] and src.name == data.DB)
        # Complete checks which are safe before the effect; invalid or stale confirmation creates no stage/receipt.
        need(ctrl.backup_plan(p["request"], digest(identity), issued=p["issued"], fds=fds) == p)
        need(_capacity(ctrl.state.parent) >= MIN_FREE + 2 * _source_size(src))
        # Creating an empty private shelf is not publishing backup data. Pin its inode on the lease
        # before creating any stage, so "no published point" can be proved after a disconnect/reboot.
        _shelf(ctrl, create=True)
        ctrl.backup_begin(p, review["approval"], digest(identity), fds=fds)
        def guard():
            checked = ctrl.load()
            need(checked["owner"] == "v2" and checked["active"] == p["request"] and checked["generation"] == p["generation"]
                 and ctrl.boot_id() == p["boot"] and checked["requests"][p["request"]].get("ingress_sha256")
                 == ctrl.current_v2_ingress() == p["ingress_sha256"]
                 and read(ctrl) == (identity, src))
            ctrl._app_locks_held(fds)
        result = _point(ctrl, review, src, guard)
        ctrl.backup_finish(p["request"], review["approval"], result["manifest_sha256"], fds=fds)
        return dict(result, replayed_readback=False)


def inspect_request(ctrl, request, *, reconcile=False):
    """Fixed readback; never calls capture. Busy locks and any invalid visible point are unresolved."""
    need(stock.exact(request, 32) and type(reconcile) is bool)
    with ctrl.app_locks() as fds:
        state = ctrl.load()
        row = state["requests"].get(request)
        if row is None:
            return {"status": "not-admitted", "request": request}
        need(row["action"] == ACTION and ctrl.backup_site() == row["backup_site"])
        shelf = _shelf(ctrl, create=False)
        point = shelf / ("local-" + request)
        present = os.path.lexists(point)
        if row["status"] == "backup-not-published":
            need(not present)
            return {"status": "never-published", "request": request}
        need(row["status"] in {"backup-completed", "live-intent"})
        # For a terminal success, a missing or corrupted point is UNKNOWN, not success.
        if not present:
            need(row["status"] == "live-intent" and state["active"] == request)
            if reconcile:
                ctrl.backup_reconcile(request, row["approval"], result_sha=None, fds=fds)
            return {"status": "never-published" if reconcile else "not-published-pending", "request": request}
        fs.private(point, True)
        doc = fs.read_json(fs.private(point / MANIFEST))
        binding = {key: (request if key == "request" else row[key]) for key in BIND}
        binding["approval"] = row["approval"]
        out = verify_point(point, binding, doc["identity"], expected=row["result_sha256"])
        if row["status"] == "backup-completed":
            return {**out, "status": "verified", "request": request}
        need(state["active"] == request)
        if reconcile:
            ctrl.backup_reconcile(request, row["approval"], result_sha=out["manifest_sha256"], fds=fds)
        return {**out, "status": "verified" if reconcile else "verified-pending", "request": request}
