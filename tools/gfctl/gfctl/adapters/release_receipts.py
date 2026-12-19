"""Read back an owned synthetic operation without running, changing or repairing it."""
from __future__ import annotations

import os
import re
import sqlite3

from gfctl.contracts import utcnow
from gfctl.core import backup
from gfctl.core.backup_fs import private
from gfctl.core.release import fingerprint
from gfctl.core.release_sequence import project_release, split_image_rollback

_SEAL = "sealed-final-copy.json"
_HEX = re.compile(r"[0-9a-f]{64}\Z")
_BUNDLE = re.compile(r"gf-[a-f0-9]{32}\Z")
_READ_ERROR = (OSError, sqlite3.Error, ValueError, TypeError, KeyError)


def copy_summary(doc, expected_digest):
    return {"id":doc["backup_id"], "kind":doc["backup_type"], "manifest_digest":expected_digest,
            "captured_at":doc["captured_at"], "source_schema":doc["compatibility"]["ef_prefix"][-1][0]}


def final_copy_evidence(lab, *, committed):
    """Report a final bundle only with its own operation receipt and actual contents."""
    empty = {"state":"unavailable" if committed else "not_created", "id":None, "kind":"pre-release",
             "manifest_digest":None, "captured_at":None, "source_schema":None}
    path = lab.root / _SEAL
    if not os.path.lexists(path):
        return empty, None
    try:
        from .release_lab import OLD_SHA
        doc = backup.read_json(private(path))
        if (set(doc) != {"operation","bundle","manifest_digest","source"} or doc["operation"] != lab.operation
                or doc["source"] != lab.old or not _BUNDLE.fullmatch(doc["bundle"])
                or not _HEX.fullmatch(doc["manifest_digest"])):
            return {**empty, "state":"unavailable"}, None
        bundle = lab.vault / doc["bundle"]
        contents = backup.verify(bundle, doc["manifest_digest"])
        compat = contents["compatibility"]
        if (contents["backup_type"] != "pre-release" or contents["backup_id"] != doc["bundle"]
                or compat["release"] != OLD_SHA or compat["image_digest"] != lab.old):
            return {**empty, "state":"unavailable"}, None
        return {**copy_summary(contents, doc["manifest_digest"]),
                "state":"verified" if committed else "unattested"}, bundle if committed else None
    except _READ_ERROR:
        return {**empty, "state":"unavailable"}, None


def current_write_status(state):
    """An observed writer behind closed ingress is still writable."""
    if state is None or state.get("owner") != "v2" or state.get("foreign_writer") != 0:
        return None
    if state.get("writers") == 1:
        return True
    if state.get("boot_fenced") == 1 and all(state.get(k)==0 for k in (
            "ingress","admit","signalr","tx","workers","writers","restart","deliveries")):
        return False
    return None


def inspect_release(lab, *, failed_phase=None):
    """Current fixture evidence is independent of historical phase/rows; fail closed on ambiguity."""
    from .release_lab import M0, M1, db_state

    try:
        phases = [row[2] for row in lab._journal()]
        # Check the anchor against THIS exact snapshot; cannot pair a stale list with newer acknowledgement.
        journal = lab.journal_ok(phases=phases)
    except _READ_ERROR:
        phases, journal = [], False
    trace = project_release(phases=phases, journal_verified=journal)
    rollback=split_image_rollback(phases) if trace["journal_verified"] else None
    copy, bundle = final_copy_evidence(lab,committed="final_backup" in trace["completed_phases"])
    if not trace["journal_verified"] and copy["state"] == "not_created":
        copy["state"]="unknown"

    try:
        observed = lab.state()
    except _READ_ERROR:
        observed = None
    data = None
    try:
        if observed:
            path = private(private(lab.path.parent,True) / backup.DB)
            data = db_state(path,include_schema_stamp=True)
            if observed != lab.state():
                observed, data = None, None  # state changed during readback
    except _READ_ERROR:
        data = None

    actual_schema = history_tip = schema_stamp = rows = user = startup = None
    if data:
        history = [r[0] for r in data["history"]]
        history_tip = history[-1] if history else None
        schema_stamp = data.pop("schema_stamp")
        expected = (lab.enrolled_schema if history==[M0] else (lab.migration_proof or {}).get("targetSchema")
                    if history==[M0,M1] else None)
        if expected and schema_stamp==expected:
            actual_schema=history_tip
        notes = data["notes"]
        if notes is not None or history == [M0]:
            notes = notes or ()
            rows = len(notes)
            user = sum(r[1] == "synthetic-user-write" for r in notes)
            startup = sum(r[1] == "startup-behind-closed-ingress" for r in notes)

    current = current_write_status(observed)
    unchanged = False
    if lab.plan and current is False and trace["durable_write_boundary"] is False and rows == 0:
        try:
            bound = lab.binding()
            initial = lab.plan.binding
            if (bound.target_id,bound.volume_id,bound.media,bound.active_digest)==(
                    initial.target_id,initial.volume_id,initial.media,initial.active_digest):
                unchanged = bound.database == initial.database
                if not unchanged and bundle and actual_schema == M1:
                    before = db_state(private(bundle / backup.DB))
                    unchanged = (fingerprint(before) == initial.database and before["old"] == data["old"]
                                 and lab.matches_rehearsal_output(data, bound))
        except _READ_ERROR:
            pass
    view = project_release(phases=phases, current_writes_allowed=current, journal_verified=journal,
                           synthetic_new_rows=rows, no_unplanned_writes_proven=unchanged,
                           failed_phase=failed_phase, final_copy_verified=bundle is not None)
    if view["pre_boundary_recovery_proven"] and bundle is not None:
        try:
            if fingerprint(db_state(private(bundle / backup.DB))) != lab.plan.binding.database:
                view["pre_boundary_recovery_proven"]=False
        except _READ_ERROR:
            view["pre_boundary_recovery_proven"]=False
    return {**view, "image_rollback":rollback[1] if rollback else None, "source":"isolated synthetic release journal / SQLite readback", "observed_at":utcnow(),
            "release_operation":lab.operation, "active_digest":observed.get("active") if observed else None,
            "active_schema":actual_schema, "active_history_tip":history_tip, "observed_schema_digest":schema_stamp,
            "maintenance_active":bool(not observed["ingress"] and observed["boot_fenced"])
            if observed else None, "synthetic_user_rows":user, "synthetic_startup_rows":startup,
            "final_copy":copy, "previous_image_digest":lab.old,
            "previous_image_compatible_with_active_schema":None,
            "previous_image_compatibility_schema":actual_schema, "rollback_image_allowed":False,
            "previous_image_compatibility_evidence":"not qualified against the observed active schema"}
