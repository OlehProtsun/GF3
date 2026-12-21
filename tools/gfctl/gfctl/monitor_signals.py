"""Typed, bounded monitoring signals. Lab collectors never contact a service."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any


def utc(value: float) -> str:
    return datetime.fromtimestamp(value, tz=timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def epoch(value: Any) -> float | None:
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None or dt.utcoffset() is None:
            return None
        return dt.timestamp()
    except (ValueError, TypeError, AttributeError, OSError, OverflowError):
        return None


@dataclass(frozen=True)
class Spec:
    source: str
    unit: str
    interval: int
    values: tuple[str, ...] = ()
    ceiling: float | None = None
    live: bool = False
    pattern: str | None = None


SPECS: dict[str, Spec] = {
    "cpu_percent": Spec("proc.stat", "%", 2, ceiling=100, live=True),
    "ram_used_percent": Spec("proc.meminfo", "%", 2, ceiling=100, live=True),
    "io_read_bps": Spec("proc.diskstats", "B/s", 2, live=True),
    "io_write_bps": Spec("proc.diskstats", "B/s", 2, live=True),
    "net_rx_bps": Spec("proc.net.dev", "B/s", 2, live=True),
    "net_tx_bps": Spec("proc.net.dev", "B/s", 2, live=True),
    "disk_free_percent": Spec("filesystem.statvfs", "%", 60, ceiling=100),
    "inode_free_percent": Spec("filesystem.statvfs", "%", 60, ceiling=100),
    "ram_pressure_percent": Spec("proc.pressure.memory", "%", 60, ceiling=100),
    "host_uptime_s": Spec("proc.uptime", "s", 60),
    "containers_running": Spec("container.inventory", "containers", 30),
    "container_restarts_delta": Spec("container.inventory", "restarts/interval", 30),
    "protected_images": Spec("container.inventory", "state", 30, ("present", "missing")),
    "private_health": Spec("health.private", "state", 15, ("ok", "fail")),
    "public_health": Spec("health.public", "state", 30, ("ok", "fail")),
    "proxy_health": Spec("health.proxy", "state", 30, ("ok", "fail")),
    "db_connectivity": Spec("sqlite.readonly", "state", 45, ("ok", "fail")),
    "db_integrity": Spec("sqlite.integrity_receipt", "state", 300, ("ok", "fail")),
    "db_schema": Spec("migration.verification", "state", 60, ("match", "mismatch")),
    "ef_lock": Spec("migration.lock_owner", "state", 60, ("absent", "active", "present_owner_unknown", "possibly_orphaned")),
    "release_state": Spec("release.journal", "state", 60, ("confirmed", "pending", "failed")),
    "backup_age_s": Spec("backup.capture_receipt", "s", 120),
    "upload_age_s": Spec("backup.upload_receipt", "s", 300),
    "restore_age_s": Spec("restore.verification_receipt", "s", 300),
    "guard_scan": Spec("guard.scan_receipt", "state", 60, ("ok", "failed")),
    "guard_reload": Spec("guard.reload_receipt", "state", 60, ("ok", "failed", "not_requested")),
    "guard_skip": Spec("guard.skip_receipt", "state", 60, ("none", "maintenance", "contended", "unexpected")),
    "tls_remaining_days": Spec("cert.expiry", "days", 21600),
    "timers": Spec("timer.inventory", "state", 60, ("ok", "late", "failed")),
    "operation_idle_s": Spec("operation.checkpoint", "s", 60),
    "maintenance": Spec("maintenance.state", "state", 60, ("on", "off")),
    "manifest_drift": Spec("manifest.comparison", "state", 60, ("match", "allowed_local", "different")),
    "ram_total_bytes": Spec("proc.meminfo", "B", 2),
    "ram_available_bytes": Spec("proc.meminfo", "B", 2),
    "swap_total_bytes": Spec("proc.meminfo", "B", 2),
    "swap_used_bytes": Spec("proc.meminfo", "B", 2),
    "disk_available_bytes": Spec("filesystem.statvfs", "B", 5),
    "inode_available_count": Spec("filesystem.statvfs", "inodes", 5),
    "sqlite_bytes": Spec("sqlite.enrolled_file", "B", 30),
    "sqlite_wal_bytes": Spec("sqlite.enrolled_file", "B", 30),
    "ef_applied_count": Spec("sqlite.ef_history_readonly", "migrations", 30),
    "ef_applied_head": Spec("sqlite.ef_history_readonly", "id", 30, pattern=r"[0-9]{14}_[A-Za-z][A-Za-z0-9_]{0,95}"),
    "app_state": Spec("container.inventory", "state", 10, ("running","stopped")),
    "app_memory_bytes": Spec("container.cgroup_v2", "B", 15),
    "app_cpu_one_core_percent": Spec("container.cgroup_v2", "% of one CPU", 15),
    "app_restart_count": Spec("container.inventory", "restarts", 10),
    "nginx_state": Spec("systemd.nginx", "state", 15, ("active","inactive","failed","activating","deactivating","reloading")),
    "nginx_memory_bytes": Spec("systemd.nginx_cgroup", "B", 15),
    "nginx_cpu_one_core_percent": Spec("systemd.nginx_cgroup", "% of one CPU", 15),
    "guard_timer_state": Spec("systemd.timer", "state", 30, ("active","inactive","failed")),
    "guard_completed_age_s": Spec("guard.completed_journal", "s", 60),
    "backup_retained_count": Spec("backup.manifest_inventory", "copies", 60),
    "backup_indexed_count": Spec("backup.enrolled_ledger", "entries", 60),
    "external_heartbeat": Spec("peer.fixture", "state", 30, ("on_time", "missing")),
}


def sample(name: str, record: Any, now: float) -> dict:
    """Do not propagate arbitrary producer strings, raw errors or unverifiable values."""
    spec = SPECS[name]
    result = {"source": spec.source, "unit": spec.unit, "observed_at": None,
              "value": None, "quality": "unknown", "error": "no_evidence"}
    if not isinstance(record, dict):
        return result
    provided_source = record.get("source", spec.source)
    quality = record.get("quality", "fresh")
    if provided_source != spec.source or not isinstance(quality, str) or quality not in (
            "fresh", "good", "ok", "stale", "unknown", "unavailable"):
        result["error"] = "unverified_source_or_quality"
        return result
    if quality in ("unavailable","unknown") and record.get("value") is None and record.get("observed_at") is None:
        result.update(quality=quality,error="no_evidence");return result
    when = epoch(record.get("observed_at"))
    if when is None or when > now + 2:
        result["error"] = "invalid_timestamp"
        return result
    result["observed_at"] = utc(when)
    if record.get("quality") in {"unavailable", "unknown"}:
        result.update(quality=record["quality"], error="source_unavailable")
        return result
    v = record.get("value")
    if spec.pattern is not None:
        valid = isinstance(v,str) and re.fullmatch(spec.pattern,v) is not None
    elif spec.values:
        valid = isinstance(v, str) and v in spec.values
    else:
        valid = type(v) in (float, int) and abs(v) <= 2**53 and math.isfinite(v)
        valid = valid and (v >= 0 or name == "tls_remaining_days")
        valid = valid and (spec.ceiling is None or v <= spec.ceiling)
    if not valid:
        result["error"] = "invalid_value"
        return result
    # Receipts are independently observed status snapshots, not the underlying event time.
    stale = record.get("quality") == "stale" or now - when > 2 * spec.interval
    result.update(value=v, quality="stale" if stale else "fresh",
                  error="evidence_stale" if stale else None)
    return result


def snapshot(host: str, samples: dict, now: float) -> dict:
    if host not in ("lab-a", "lab-b"):
        raise ValueError("unrecognized lab host")
    if not isinstance(samples, dict):
        samples = {}
    return {"schema_version": 2, "kind": "StatusSnapshot", "timestamp": utc(now),
            "host_id": host, "environment": "lab",
            "signals": {key: sample(key, samples.get(key), now) for key in SPECS}}
