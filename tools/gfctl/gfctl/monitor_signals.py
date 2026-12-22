"""Typed, bounded monitoring signals. Lab collectors never contact a service."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

from .core import guard_telemetry as guard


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
    validate_value: Callable[[object],bool] | None = None


# Caps apply at publication and again at cache read; no inventory may expand a socket frame.
def texts(pattern):
    def check(v):
        return (type(v) is list and len(v)<=16 and
                all(type(s) is str and re.fullmatch(pattern,s) is not None for s in v) and
                v==sorted(set(v)))
    return check


UNIT_PATTERN = r"(?=.{1,120}$)(?:[A-Za-z0-9._:@-]|\\x[0-9a-f]{2})+\.[A-Za-z]+"
KERNEL_PATTERN = r"[0-9][A-Za-z0-9._+~-]{0,95}"
AUTO_BACKUP_MAX_DIRS = 48
AUTO_BACKUP_MAX_MEDIA = 300
AUTO_BACKUP_MAX_GIF = 3 << 20   # The stock v1 SqliteMediaBackup member limit.
AUTO_BACKUP_HISTORY_ROWS = 10


def auto_backup_sort(row):
    return row["created_at"], row["db_bytes"], row["gif_count"], row["gif_bytes"]


def auto_backup_history(v):
    """Fixed metadata-only shape: no paths, IDs, checksum bytes or raw errors."""
    if (type(v) is not dict or set(v)!={"state","retained_count","rows"}
        or type(v["rows"]) is not list or len(v["rows"])>AUTO_BACKUP_HISTORY_ROWS):
        return False
    rows, count, state = v["rows"], v["retained_count"], v["state"]
    if state=="partial":
        if count is not None:
            return False
    elif (type(count) is not int or not 0<=count<=AUTO_BACKUP_MAX_DIRS
          or state!=("present" if count else "empty") or len(rows)!=min(count,AUTO_BACKUP_HISTORY_ROWS)):
        return False
    for row in rows:
        if (type(row) is not dict or set(row)!={"created_at","db_bytes","gif_count","gif_bytes"}
            or not guard.is_utc(row["created_at"]) or (epoch(row["created_at"]) or 0)<=0
            or type(row["db_bytes"]) is not int or not 100<=row["db_bytes"]<=2**53
            or type(row["gif_count"]) is not int or not 0<=row["gif_count"]<=AUTO_BACKUP_MAX_MEDIA
            or type(row["gif_bytes"]) is not int
            or not row["gif_count"]<=row["gif_bytes"]<=row["gif_count"]*AUTO_BACKUP_MAX_GIF):
            return False
    return rows==sorted(rows,key=auto_backup_sort,reverse=True)


SYSTEM_NAMES = ("docker","containerd","gf3_unit","nginx_unit","ssh_socket","ssh_service","guard_timer")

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
    "ram_total_bytes": Spec("proc.meminfo", "B", 2, live=True),
    "ram_available_bytes": Spec("proc.meminfo", "B", 2, live=True),
    "swap_total_bytes": Spec("proc.meminfo", "B", 2, live=True),
    "swap_used_bytes": Spec("proc.meminfo", "B", 2, live=True),
    "disk_available_bytes": Spec("filesystem.statvfs", "B", 5),
    "inode_available_count": Spec("filesystem.statvfs", "inodes", 5),
    "sqlite_bytes": Spec("sqlite.enrolled_file", "B", 30),
    "sqlite_wal_bytes": Spec("sqlite.enrolled_file", "B", 30),
    "ef_applied_count": Spec("sqlite.ef_history_readonly", "migrations", 30),
    "ef_applied_head": Spec("sqlite.ef_history_readonly", "id", 30, pattern=r"[0-9]{14}_[A-Za-z][A-Za-z0-9_]{0,95}"),
    "app_state": Spec("container.inventory", "state", 10, ("running","stopped")),
    "nginx_container_state": Spec("container.inventory", "state", 20,
                                  ("running","exited","created","paused","restarting","dead","removing")),
    "app_container_health": Spec("container.inventory", "state", 20, ("healthy","unhealthy","starting","none")),
    "app_memory_bytes": Spec("container.cgroup_v2", "B", 15),
    "app_cpu_one_core_percent": Spec("container.cgroup_v2", "% of one CPU", 15),
    "app_restart_count": Spec("container.inventory", "restarts", 10),
    "nginx_state": Spec("systemd.nginx", "state", 15, ("active","inactive","failed","activating","deactivating","reloading")),
    "nginx_memory_bytes": Spec("systemd.nginx_cgroup", "B", 15),
    "nginx_cpu_one_core_percent": Spec("systemd.nginx_cgroup", "% of one CPU", 15),
    "guard_timer_state": Spec("systemd.timer", "state", 12, guard.UNIT_STATE),
    "guard_service_state": Spec("systemd.guard", "state", 12, guard.UNIT_STATE),
    "guard_cycle": Spec("systemd.guard_cycle", "state", 12, guard.CYCLES),
    "guard_last_completed_at": Spec("guard.completed_journal", "UTC", 12, pattern=guard.UTC),
    "guard_last_trigger_at": Spec("systemd.guard_trigger", "UTC", 12, pattern=guard.UTC),
    "guard_next_at": Spec("systemd.guard_schedule", "UTC", 12, pattern=guard.UTC),
    "guard_due_by": Spec("systemd.guard_accuracy_window", "UTC", 12, pattern=guard.UTC),
    "guard_details": Spec("guard.filtered_current_boot", "summary", 12, validate_value=guard.wire_details),
    "kernel_active": Spec("kernel.uname", "release", 120, pattern=KERNEL_PATTERN),
    "kernel_installed_count": Spec("dpkg.installed_images", "images", 120),
    "kernel_installed": Spec("dpkg.installed_images", "release list", 120, validate_value=texts(KERNEL_PATTERN)),
    "reboot_required": Spec("ubuntu.reboot_marker", "state", 20, ("required","not_requested")),
    "systemd_state": Spec("systemd.manager", "state", 12, ("initializing","starting","running","degraded","maintenance","stopping","offline","unknown")),
    "systemd_failed_count": Spec("systemd.failed_units", "units", 12),
    "systemd_failed_units": Spec("systemd.failed_units", "unit list", 12, validate_value=texts(UNIT_PATTERN)),
    "app_restart_policy": Spec("container.enrolled_restart_policy", "policy", 10, guard.RESTART),
    "https_reachable": Spec("health.verified_local_tls_transport", "state", 12, ("ok","fail")),
    "gf3_db_health": Spec("health.gf3_database", "state", 12, ("ok","fail")),
    "auto_backup_age_s": Spec("backup.gf3_retained_metadata", "s", 90),
    "auto_backup_latest_at": Spec("backup.gf3_retained_metadata", "UTC", 90, pattern=guard.UTC),
    "auto_backup_count": Spec("backup.gf3_retained_metadata", "copies", 90),
    "auto_backup_inventory": Spec("backup.gf3_retained_metadata", "state", 90, ("present","empty","partial")),
    "auto_backup_history": Spec("backup.gf3_retained_metadata", "summary", 10, validate_value=auto_backup_history),
    **{f"{n}_state": Spec("systemd.unit", "state", 12, guard.UNIT_STATE) for n in SYSTEM_NAMES if n!="guard_timer"},
    **{f"{n}_boot": Spec("systemd.unit_file", "state", 12, guard.UNIT_FILE) for n in SYSTEM_NAMES},
    "guard_completed_age_s": Spec("guard.completed_journal", "s", 60),
    "backup_retained_count": Spec("backup.manifest_inventory", "copies", 60),
    "backup_indexed_count": Spec("backup.enrolled_ledger", "entries", 60),
    "external_heartbeat": Spec("peer.fixture", "state", 30, ("on_time", "missing")),
}

# These installed-only facts require host enrollment and, where applicable, the fixed root observer.
# The portable fixture's SQLite scheduler must never record or poll them.
INSTALLED_ONLY=frozenset(k for k in SPECS if k.startswith(
    ("kernel_","systemd_","docker_","containerd_","gf3_unit_","nginx_unit_","ssh_socket_","ssh_service_","auto_backup_"))
    or k in {"reboot_required","app_restart_policy","https_reachable","gf3_db_health","guard_timer_state",
    "guard_timer_boot","guard_service_state","guard_cycle","guard_last_completed_at","guard_last_trigger_at",
    "guard_next_at","guard_due_by","guard_details","guard_completed_age_s","app_state","app_restart_count","app_memory_bytes",
    "app_cpu_one_core_percent","nginx_state","nginx_memory_bytes","nginx_cpu_one_core_percent","disk_available_bytes",
    "inode_available_count","sqlite_bytes","sqlite_wal_bytes","ef_applied_count","ef_applied_head",
    "backup_retained_count","backup_indexed_count"})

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
    if spec.validate_value is not None:
        valid = spec.validate_value(v)
    elif spec.pattern is not None:
        valid = isinstance(v,str) and re.fullmatch(spec.pattern,v) is not None
    elif spec.values:
        valid = isinstance(v, str) and v in spec.values
    else:
        valid = type(v) in (float, int) and abs(v) <= 2**53 and math.isfinite(v)
        valid = valid and (v >= 0 or name == "tls_remaining_days")
        valid = valid and (spec.ceiling is None or v <= spec.ceiling)
    if valid and name == "auto_backup_history":
        valid = all(epoch(row["created_at"]) <= when for row in v["rows"])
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
