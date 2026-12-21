"""Read-only CLI/TUI projection shared by gfctl; monitoring is strictly opt-in in labs."""
from __future__ import annotations

import time

from .monitor_doctor import RULES, doctor
from .monitor_drift import compare_drift, read_drift
from .monitor_signals import SPECS, snapshot, utc
from .monitor_store import (alert_history, check_peer, history, read_snapshot, record_log_batch,
                            sample_lab, send_alerts)


def cli_view(command, view, *, now=None, lab_root=None):
    """No refresh, remediation or health probes; unavailable evidence stays unknown."""
    now = time.time() if now is None else now
    host = view.get("host_id") if isinstance(view, dict) else None
    if (not isinstance(view, dict) or view.get("environment") != "lab" or host not in ("lab-a", "lab-b")
            or view.get("schema_version") != 2 or view.get("kind") != "StatusSnapshot"):
        # Never relabel an unconfirmed target as a real or lab host.
        safe = snapshot("lab-a", {}, now)
        safe["host_id"] = None
    else:
        safe = snapshot(host, view.get("signals", {}), now)
    if command == "drift":
        if lab_root is not None and safe["host_id"]:
            from .core.lab import open_lab
            if open_lab(lab_root)["host_id"] != safe["host_id"]:
                raise ValueError("snapshot and inventory profiles differ")
            return read_drift(lab_root, now=now)
        return compare_drift(None, None, pinned_sha256=None, timestamp=utc(now))
    if command == "doctor":
        findings = doctor(safe, now=now)
        rank = ("critical", "warning", "unknown", "info", "ok")
        state = next((level for level in rank if any(x["severity"] == level for x in findings)), "unknown")
        return {"schema_version": 2, "kind": "DoctorReport", "timestamp": utc(now),
                "state": state, "host_id": safe["host_id"], "findings": findings}
    fields = {"cert status": ("tls_remaining_days",), "storage": ("disk_free_percent", "inode_free_percent"),
              "monitor": tuple(SPECS)}
    if command not in fields:
        raise ValueError("unknown monitoring view")
    keys = fields[command]
    signals = {k: safe["signals"][k] for k in keys}
    qualities = {s["quality"] for s in signals.values()}
    state = "fresh" if qualities == {"fresh"} else "partial" if "fresh" in qualities else (
        "stale" if "stale" in qualities else "unknown")
    return {"schema_version": 2, "kind": "MonitorReport", "timestamp": utc(now), "state": state,
            "host_id": safe["host_id"], "signals": signals,
            **({k:view[k] for k in ("collector_state","collector_age_s","collector_tick") if k in view}
               if isinstance(view,dict) and safe["host_id"] else {})}


__all__ = ["SPECS", "RULES", "alert_history", "check_peer", "cli_view", "compare_drift", "doctor",
           "history", "read_drift", "read_snapshot", "record_log_batch", "sample_lab", "send_alerts"]
