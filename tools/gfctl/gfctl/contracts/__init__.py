"""Wire formats. All times are UTC; unknown measurements are JSON null, not zero."""
import hashlib
import json
import math
import re
from datetime import datetime, timezone

from gfctl import READABLE_SCHEMAS, SCHEMA

REQUIRED = {
    "StatusSnapshot": "host_id environment signals",
    "OperationPlan": "id action environment host_id current target preconditions risks policy consent expires_at",
    "OperationEvent": "request_id operation_id seq actor boot_id phase checkpoint writes result next_action",
    "ReleaseManifest": "repository sha workflow run attempt platform_digest provenance protocol_range migration_plan",
    "MigrationPlan": "baseline_history prior_identities target_schema operations invariants risk decision evidence",
    "BackupManifest": "backup_type files integrity captured_at compatibility restore_evidence",
    "RecoveryPlan": "observed_state write_boundary allowed blocked reasons expires_at",
}
QUALITY = {"good", "fresh", "ok", "unknown", "partial", "stale", "error", "denied", "unavailable", "disconnected"}
IDENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
SHA = re.compile(r"[a-f0-9]{40}\Z")
DIGEST = re.compile(r"sha256:[a-f0-9]{64}\Z")


class Invalid(ValueError):
    """Invalid or unsupported wire record."""


def utcnow():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def utc(text):
    if not isinstance(text, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)", text):
        raise Invalid("expected RFC3339 UTC time")
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise Invalid("invalid calendar time") from exc


def canonical(obj):
    try:
        return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise Invalid("non-canonical JSON value") from exc


def digest(obj):
    return hashlib.sha256(canonical(obj)).hexdigest()


def check(condition, message):
    if not condition:
        raise Invalid(message)


def validate(doc):
    check(type(doc) is dict, "record is not an object")
    kind = doc.get("kind")
    check(isinstance(kind, str) and kind in REQUIRED, "unknown kind")
    check(type(doc.get("schema_version")) is int and doc["schema_version"] in READABLE_SCHEMAS, "unsupported record schema")
    utc(doc.get("timestamp"))
    check(all(k in doc for k in REQUIRED[kind].split()), "missing " + kind + " fields")

    def typed(key, expected):
        check(type(doc[key]) is expected, "invalid " + key)

    def identifier(value):
        return isinstance(value, str) and IDENT.fullmatch(value) is not None

    if kind == "StatusSnapshot":
        typed("signals", dict)
        check(identifier(doc["host_id"]) and doc["environment"] in ("unknown", "demo", "lab"), "invalid host")
        for key, s in doc["signals"].items():
            check(identifier(key) and type(s) is dict and {"source","value","unit","observed_at","quality","error"} <= s.keys(), "invalid signal")
            check(s["quality"] in QUALITY and isinstance(s["source"], str) and (s["unit"] is None or isinstance(s["unit"], str)), "invalid signal metadata")
            if s["observed_at"] is not None:
                utc(s["observed_at"])
            check(s["value"] is None or s["observed_at"] is not None, "measurement without time")
            check(s["quality"] != "unknown" or s["value"] is None, "unknown cannot be zero")
    elif kind == "OperationPlan":
        for key in ("id", "action", "host_id"):
            check(identifier(doc[key]), "invalid " + key)
        check(doc["environment"] in ("lab", "demo"), "unsupported execution environment")
        for key in ("current", "target", "preconditions", "policy", "consent"):
            typed(key, dict)
        typed("risks", list)
        check(utc(doc["expires_at"]) > utc(doc["timestamp"]), "invalid expiry")
    elif kind == "OperationEvent":
        for key in ("request_id", "operation_id", "actor", "boot_id", "phase", "checkpoint"):
            check(identifier(doc[key]), "invalid " + key)
        typed("seq", int)
        check(doc["seq"] >= 1 and doc["writes"] in ("unknown","unchanged","quiesced","may_resume"), "invalid checkpoint")
    elif kind == "ReleaseManifest":
        check(isinstance(doc["repository"], str) and "/" in doc["repository"] and isinstance(doc["workflow"], str) and doc["workflow"], "invalid release origin")
        check(SHA.fullmatch(str(doc["sha"])) and DIGEST.fullmatch(str(doc["platform_digest"])), "invalid release identity")
        for key in ("run","attempt"):
            typed(key, int)
            check(doc[key] > 0, "missing run identity")
        bounds = doc["protocol_range"]
        check(type(bounds) is list and len(bounds)==2 and all(type(x) is int and x>0 for x in bounds) and bounds[0]<=bounds[1], "invalid protocol range")
        typed("provenance", dict)
    elif kind == "MigrationPlan":
        for key in ("baseline_history", "operations", "invariants"):
            typed(key, list)
        check(isinstance(doc["risk"], str) and isinstance(doc["decision"], str), "invalid migration policy")
    elif kind == "BackupManifest":
        typed("backup_type", str)
        typed("files", list)
        typed("integrity", dict)
        typed("compatibility", dict)
        typed("restore_evidence", list)
        utc(doc["captured_at"])
    elif kind == "RecoveryPlan":
        for key in ("allowed","blocked","reasons"):
            typed(key, list)
        check(not set(doc["allowed"]).intersection(doc["blocked"]), "conflicting recovery decisions")
        utc(doc["expires_at"])
    canonical(doc)
    return doc


def record(kind, **fields):
    if {"kind", "schema_version", "timestamp"} & fields.keys():
        raise Invalid("reserved record fields")
    return validate({"kind":kind, "schema_version":SCHEMA, "timestamp":utcnow(), **fields})
