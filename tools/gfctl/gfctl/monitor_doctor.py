"""Human- and machine-readable diagnostics; pure functions, no remediation."""
from __future__ import annotations

from dataclasses import dataclass
from operator import ge, le
import time

from .monitor_signals import SPECS, sample


@dataclass(frozen=True)
class Rule:
    code: str
    keys: tuple[str, ...]
    assess: object
    explanation: str
    consequence: str
    next_step: str
    approval: bool = False
    maintenance_expected: bool = False


def threshold(warn, critical, compare=ge):
    return lambda v: "critical" if compare(v, critical) else "warning" if compare(v, warn) else "ok"


def states(**mapping):
    return lambda v: mapping.get(v, "ok")


def mismatch(private, public):
    if private != public:
        return "warning"
    return "ok"


RULES = (
    Rule("DISK_FREE", ("disk_free_percent",), threshold(15, 5, le),
         "Free filesystem capacity", "Writes or local backups may fail.", "Inspect storage and preview a cleanup plan."),
    Rule("INODE_FREE", ("inode_free_percent",), threshold(15, 5, le),
         "Free inodes", "New files can fail even with free bytes.", "Inspect file counts without deleting files."),
    Rule("RAM_PRESSURE", ("ram_pressure_percent",), threshold(10, 30),
         "Memory PSI some avg10", "Memory stalls can delay requests.", "Inspect recent pressure and process limits."),
    Rule("CONTAINER_RESTARTS", ("container_restarts_delta",), threshold(1, 4),
         "Restart count during the sampled interval", "A service may be unstable.", "Inspect bounded restart events.", maintenance_expected=True),
    Rule("PRIVATE_HEALTH", ("private_health",), states(fail="critical"), "Private health check",
         "The application may not serve requests.", "Compare proxy and public health.", maintenance_expected=True),
    Rule("PUBLIC_HEALTH", ("public_health",), states(fail="critical"), "Public health evidence",
         "Users may not reach the application.", "Compare independent public/private evidence.", maintenance_expected=True),
    Rule("PROXY_HEALTH", ("proxy_health",), states(fail="warning"), "Reverse proxy health",
         "Public requests may not reach the app.", "Inspect the last proxy verification.", maintenance_expected=True),
    Rule("HEALTH_DISAGREES", ("private_health", "public_health"), mismatch, "Private versus public health",
         "One vantage point does not represent the other.", "Inspect the failing route; do not infer database health.", maintenance_expected=True),
    Rule("SQLITE_CONNECTIVITY", ("db_connectivity",), states(fail="critical"), "Read-only SQLite connection",
         "Stored data may be unavailable.", "Inspect database/file access; do not run a write probe."),
    Rule("SQLITE_SCHEMA", ("db_schema",), states(mismatch="critical"), "Expected versus observed schema",
         "The running binary and database may be incompatible.", "Review the verified migration plan."),
    Rule("SQLITE_INTEGRITY", ("db_integrity",), states(fail="critical"), "Last explicit integrity verification",
         "Corruption is possible even if connectivity passes.", "Preserve evidence before a separate integrity rehearsal."),
    Rule("EF_LOCK", ("ef_lock",), states(active="info", present_owner_unknown="warning", possibly_orphaned="warning"), "Migration lock ownership",
         "A lock can belong to a live runner.", "Review operation ownership before any approved recovery.", True),
    Rule("BACKUP_CAPTURE", ("backup_age_s",), threshold(86400, 172800), "Age of last successful backup capture",
         "Recent changes may lack a recovery point.", "Inspect the most recent sealed manifest."),
    Rule("BACKUP_UPLOAD", ("upload_age_s",), threshold(86400, 172800), "Age of last verified upload",
         "An off-host recovery point is not current.", "Inspect the upload receipt separately from restore."),
    Rule("RESTORE_VERIFIED", ("restore_age_s",), threshold(604800, 2592000), "Age of last verified restore",
         "A copied archive alone does not demonstrate recoverability.", "Plan an isolated restore rehearsal."),
    Rule("TLS_EXPIRY", ("tls_remaining_days",), threshold(21, 7, le), "Certificate validity remaining",
         "Clients may reject the certificate.", "Inspect the last certificate observation and renewal timer."),
    Rule("OPERATION_STALLED", ("operation_idle_s",), threshold(600, 1800), "Time since durable progress of an active operation",
         "A worker may be stalled; absence is not success.", "Attach to the journal and inspect its last checkpoint."),
    Rule("MAINTENANCE", ("maintenance",), states(on="info"), "Maintenance switch",
         "Ordinary availability alerts may be expected.", "Check the owning operation and write boundary."),
    Rule("MANIFEST_DRIFT", ("manifest_drift",), states(different="critical", allowed_local="info"), "Drift against pinned manifest",
         "Installed components may differ from the qualified release.", "Inspect component categories, not secret contents."),
    Rule("GUARD_SCAN", ("guard_scan",), states(failed="warning"), "Last Guard scan outcome",
         "Guard may not have evaluated the current configuration.", "Inspect scan evidence, separately from reload or skip."),
    Rule("GUARD_RELOAD", ("guard_reload",), states(failed="critical"), "Last Guard reload outcome",
         "A passing scan does not establish a successful reload.", "Inspect reload receipt and last known configuration."),
    Rule("GUARD_SKIP", ("guard_skip",), states(maintenance="info", contended="warning", unexpected="warning"),
         "Guard skip reason", "A skipped scan is not a successful scan.", "Inspect the reason and most recent actual scan."),
    Rule("PROTECTED_IMAGES", ("protected_images",), states(missing="critical"), "Current and rollback image protection",
         "Recovery may no longer be possible.", "Inspect protected digests; do not prune images."),
    Rule("RELEASE_STATE", ("release_state",), states(pending="info", failed="critical"), "Verified release result",
         "The active release is not known healthy.", "Inspect the release journal and current identity."),
    Rule("TIMER_STATE", ("timers",), states(late="warning", failed="critical"), "Timer evidence",
         "Expected scheduled checks may not run.", "Inspect last and next scheduled runs."),
    Rule("EXTERNAL_HEARTBEAT", ("external_heartbeat",), states(missing="critical"), "Independent observer heartbeat",
         "A machine cannot detect its own total loss.", "Inspect the independent isolated observer."),
)
RULE_BY_CODE = {r.code: r for r in RULES}


def doctor(view: dict, *, now: float | None = None) -> list[dict]:
    """Evaluate every check; missing, stale and impossible timestamps never pass."""
    if now is None:
        now = time.time()
    records = view.get("signals", {})
    if not isinstance(records, dict):
        records = {}
    report = []
    for r in RULES:
        if now is None:
            checked = []
        else:
            checked = [sample(k, records.get(k), now) for k in r.keys]
        dates = [s["observed_at"] for s in checked if s["observed_at"]]
        complete = bool(checked) and all(s["quality"] == "fresh" for s in checked)
        reason = r.assess(*(s["value"] for s in checked)) if complete else "unknown"
        report.append({"code": r.code, "severity": reason, "observed_at": min(dates) if dates else None,
                       "source": " + ".join(SPECS[k].source for k in r.keys),
                       "explanation": r.explanation, "consequence": r.consequence,
                       "next_step": r.next_step, "requires_approval": r.approval,
                       "quality": "fresh" if complete else "stale" if any(s["quality"] == "stale" for s in checked) else "unknown"})
    return report
