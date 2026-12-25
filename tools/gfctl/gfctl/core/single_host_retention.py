"""One-host retention for complete, sealed points. No calendar thinning of weekly IDs."""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
import re

from gfctl.core.backup_fs import need

HEX = re.compile(r"[a-f0-9]{64}")
CLASSES = {"hourly", "nightly", "weekly", "pre-deploy"}
BASE = "gfctl-v2-single-host/1"
DEFAULT = {"hourly": 24, "nightly": 7, "night_hour_utc": 3, "week_day_utc": 6}


def digest(raw):
    return sha256(raw).hexdigest()


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def when(text):
    need(type(text) is str and len(text) <= 40 and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,7})?(?:Z|\+00:00)", text),
         "expected UTC timestamp")
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def stamp(t):
    return t.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def policy(config):
    need(type(config) is dict and set(config) == set(DEFAULT) and all(type(v) is int for v in config.values())
         and 1 <= config["hourly"] <= 240 and 1 <= config["nightly"] <= 366
         and 0 <= config["night_hour_utc"] <= 23 and 0 <= config["week_day_utc"] <= 6, "invalid retention or schedule")
    return dict(config)


def classes_at(at, config, *, completed=()):
    """UTC slot. After an interrupted timer, make today's overdue daily/this week's overdue weekly once."""
    p = policy(config)
    t = when(at)
    seen = [(when(row["captured_utc"]), set(row["classes"])) for row in completed]
    classes = {"hourly"}
    due_day = t.hour >= p["night_hour_utc"]
    if due_day and not any("nightly" in cs and v.date() == t.date() for v, cs in seen):
        classes.add("nightly")
    if (t.weekday() > p["week_day_utc"] or t.weekday() == p["week_day_utc"] and due_day) and not any(
        "weekly" in cs and v.isocalendar()[:2] == t.isocalendar()[:2] for v, cs in seen
    ):
        classes.add("weekly")
    return sorted(classes)


def labels(classes, pin):
    need(type(classes) is list and classes == sorted(set(classes)) and bool(classes)
         and set(classes) <= CLASSES and HEX.fullmatch(str(pin)), "invalid backup classification")
    return sorted([BASE, "set:" + pin, *("class:" + k for k in classes)])


def inventory(raw, repo, ledger):
    """Missing or retagged known IDs block deletion (Restic tags rewrite snapshot IDs).
    Unknown/foreign/unreceipted IDs always survive, even when they imitate an admitted tag.
    """
    need(HEX.fullmatch(str(repo)) and type(ledger) is dict and len(ledger) <= 100000 and
         type(raw) is list and len(raw) <= 100000, "repository inventory unavailable")
    ids = {}
    for value in raw:
        sid = value.get("id") if type(value) is dict else None
        need(type(sid) is str and HEX.fullmatch(sid) and sid not in ids, "ambiguous snapshot identity")
        ids[sid] = value
    need(set(ledger) <= ids.keys(), "admitted snapshot is missing")
    for sid, row in ledger.items():
        need(set(row) == {"repo", "snapshot", "captured_utc", "classes", "manifest", "status"}
             and row["repo"] == repo and row["snapshot"] == sid and row["status"] == "complete", "invalid receipt")
        when(row["captured_utc"])
        actual = ids[sid]
        need(actual.get("hostname") == "gfctl-one-host" and type(actual.get("tags")) is list
             and sorted(actual["tags"]) == labels(row["classes"], row["manifest"]), "snapshot provenance mismatch")
    return ids


def plan(raw, repo, ledger, drills, config):
    p = policy(config)
    ids = inventory(raw, repo, ledger)
    need(type(drills) is dict and drills and set(drills) <= ledger.keys(), "no complete restore evidence; retention held")
    for sid, row in drills.items():
        need(row["snapshot"] == sid and row["manifest"] == ledger[sid]["manifest"] and row["repo"] == repo
             and type(row["rto_seconds"]) in (int, float) and 0 <= row["rto_seconds"] <= 86400,
             "unbound private restore")
        when(row["restored_utc"])
    ordered = sorted(ledger, key=lambda s: (when(ledger[s]["captured_utc"]), s), reverse=True)
    keep = (set(ids) - set(ledger)) | {ordered[0], max(drills, key=lambda s: (when(drills[s]["restored_utc"]), s))}
    for kind in ("hourly", "nightly"):
        keep.update([s for s in ordered if kind in ledger[s]["classes"]][:p[kind]])
    keep.update(s for s in ordered if {"weekly", "pre-deploy"} & set(ledger[s]["classes"]))
    return {"repo": repo, "inventory_sha256": digest(canonical(sorted(ids))),
            "receipts_sha256": digest(canonical([ledger, drills, config])),
            "protected": sorted(keep), "remove": sorted(set(ids) - keep)}


def reserve(free, capacity, logical_bytes):
    need(type(free) is int and type(capacity) is int and type(logical_bytes) is int and
         0 <= free <= capacity and capacity > 0 and logical_bytes >= 0, "capacity unavailable")
    need(free >= logical_bytes + max(8 << 20, capacity // 100), "insufficient offsite reserve; weekly retained")
    return free < capacity // 5
