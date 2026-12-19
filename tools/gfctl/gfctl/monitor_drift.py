"""Pinned-manifest comparisons and bounded local evidence storage; no remote transport."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import stat
from pathlib import Path


COMPONENTS = ("compose", "nginx", "guard", "systemd", "scripts", "schema", "gfctl")
LOCAL = ("retention_days", "timezone")
HEX = re.compile(r"[a-f0-9]{64}\Z")
JSON_LIMIT = 128 * 1024


def small_json(path: Path):
    # lstat rejects symlinks, Windows reparse points, pipes, devices and hard links.
    from .core.lab import private_path
    private_path(path)
    meta = path.lstat()
    if (not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1
            or getattr(meta, "st_file_attributes", 0) & 0x400 or meta.st_size > JSON_LIMIT):
        raise ValueError("not a bounded regular lab file")
    with path.open("rb") as stream:
        raw = stream.read(JSON_LIMIT + 1)
    if len(raw) > JSON_LIMIT:
        raise ValueError("evidence too large")
    def unique(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError("duplicate key")
            obj[key] = value
        return obj
    try:
        result = json.loads(raw, object_pairs_hook=unique)
    except (UnicodeDecodeError, RecursionError) as err:
        raise ValueError("invalid evidence") from err
    if not isinstance(result, dict):
        raise ValueError("object required")
    return result


def pin(manifest: dict) -> str:
    """Canonical identity for comparison with a pin supplied independently by trusted provisioning."""
    data = json.dumps(manifest, separators=(",", ":"), sort_keys=True, allow_nan=False, ensure_ascii=True)
    if len(data) > JSON_LIMIT:
        raise ValueError("manifest exceeds limit")
    return hashlib.sha256(data.encode("ascii")).hexdigest()


def _valid(key, value):
    if key in COMPONENTS:
        return isinstance(value, str) and HEX.fullmatch(value) is not None
    if key == "retention_days":
        return type(value) is int and 1 <= value <= 365
    return value in ("UTC", "Europe/Warsaw")


def compare_drift(expected: dict | None, inventory: dict | None, *, pinned_sha256: str | None,
                  timestamp: str | None = None, inventory_timestamp: str | None = None) -> dict:
    """Never echo raw configuration, paths, values, secrets or unexpected key names."""
    trusted = False
    if isinstance(expected, dict) and isinstance(pinned_sha256, str) and HEX.fullmatch(pinned_sha256):
        try:
            trusted = hmac.compare_digest(pin(expected), pinned_sha256)
        except (ValueError, TypeError, RecursionError):
            pass
    inventory_available = isinstance(inventory, dict)
    rows = []
    for key in (*COMPONENTS, *LOCAL):
        if not trusted:
            status = "unknown"
        elif not inventory_available or key not in inventory:
            status = "unavailable"
        elif key not in expected or not _valid(key, expected[key]) or not _valid(key, inventory[key]):
            status = "unknown"
        elif expected[key] == inventory[key]:
            status = "match"
        elif key in LOCAL:
            status = "allowed_local"
        else:
            status = "different"
        rows.append({"component": key, "status": status, "source": "manifest.inventory",
                     "observed_at": inventory_timestamp if inventory_available else None})
    states = {x["status"] for x in rows}
    return {"schema_version": 2, "kind": "DriftReport", "timestamp": timestamp,
            "state": next((k for k in ("different", "unknown", "unavailable", "allowed_local") if k in states), "match"),
            "identity_verified": trusted, "rows": rows}


def read_drift(lab_root, *, now=None):
    """No updates: all files must already exist under an independently validated lab root.

    The pin is a lab stand-in for a separately verified installation manifest, not an
    attestation against a party with write access to this synthetic directory.
    """
    from .core.lab import open_lab
    from .monitor_signals import epoch, utc
    import time
    root = Path(lab_root)
    open_lab(root)
    def get(name):
        try:
            return small_json(root / name)
        except (OSError, ValueError):
            return {}
    now = time.time() if now is None else now
    bundle = get("monitor-manifest.json")
    observed = get("monitor-inventory.json")
    when = epoch(observed.get("observed_at"))
    current = when is not None and 0 <= now - when <= 120
    return compare_drift(bundle.get("components"), observed.get("components") if current else None,
                         pinned_sha256=get("monitor-pin.json").get("sha256"), timestamp=utc(now),
                         inventory_timestamp=utc(when) if current else None)
