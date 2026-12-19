"""Explicit projection from a verified local GFCTL journal; no repeated scans on a view."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from .core import journal
from .core.lab import Blocked, atomic_json, open_lab
from .monitor_drift import small_json
from .monitor_signals import epoch, utc


def sync_receipts(lab_root, *, now=None):
    """For an explicit producer/rehearsal only. Never called by cli_view or periodic polling."""
    root = Path(lab_root)
    open_lab(root)
    now = time.time() if now is None else now
    last_capture = last_restore = None
    active = {}
    with journal.connect(root) as db:
        head = journal.head(db)
        if head[0] > 100000:
            raise Blocked("journal projection budget exceeded; use an offline checkpoint")
        for (body,) in db.execute("SELECT body FROM events ORDER BY seq"):
            event = json.loads(body)
            phase, op = event["phase"], event["operation_id"]
            at = epoch(event["timestamp"])
            if at is None or at > now + 2:
                raise Blocked("journal observation clock unavailable")
            if phase in ("succeeded", "reconciled"):
                active.pop(op, None)
            else:
                active[op] = at
            result = event.get("result")
            if phase != "succeeded" or not isinstance(result, dict):
                continue
            b = result.get("backup")
            if not isinstance(b,str) or not re.fullmatch(r"gf-[a-f0-9]{32}",b):
                continue
            if (result.get("action") == "backup" and result.get("source") == "synthetic WAL/media capture"
                    and isinstance(result.get("manifest_digest"),str)
                    and re.fullmatch(r"[a-f0-9]{64}", result["manifest_digest"])):
                last_capture = max(last_capture or at, at)
            if (result.get("action") == "restore" and result.get("source") == "new isolated volume (never the origin)"
                    and result.get("health") == "synthetic smoke passed"):
                last_restore = max(last_restore or at, at)
    # A concurrent operation AFTER this read makes the old head mismatch rather than fresh.
    proof = {"head": head, "host_id":open_lab(root)["host_id"], "projected_at":utc(now),
             "captured_at": utc(last_capture) if last_capture is not None else None,
             "restored_at": utc(last_restore) if last_restore is not None else None,
             "oldest_active_at": utc(min(active.values())) if active else None}
    atomic_json(root/"monitor-operation-receipts.json", proof)
    return proof


def receipt_samples(lab_root, now):
    """Do not open the operations DB or recompute chain/integrity on each poll."""
    root = Path(lab_root)
    marker = open_lab(root)
    try:
        witness = small_json(root/"journal-head.json")
        proof = small_json(root/"monitor-operation-receipts.json")
    except (OSError,ValueError):
        return {}
    if (witness.get("state") != "stable" or proof.get("host_id") != marker["host_id"]
            or not isinstance(witness.get("head"),list) or witness["head"] != proof.get("head")):
        return {}
    projected = epoch(proof.get("projected_at"))
    if projected is None or projected > now+2:
        return {}
    out = {}
    for key, field in (("backup_age_s","captured_at"), ("restore_age_s","restored_at"),
                       ("operation_idle_s","oldest_active_at")):
        when = epoch(proof.get(field))
        if when is not None and when <= min(now+2, projected+2):
            out[key] = {"value": max(0,now-when), "observed_at":utc(now)}
        elif field=="oldest_active_at" and field in proof and proof[field] is None:
            out[key] = {"value":0,"observed_at":utc(now)}
    return out
