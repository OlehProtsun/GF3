"""Read-only reconciliation of signed inventory with durable installed upload receipts.

The provider list is not the upload ledger. Neither source alone attests a
currently present full point. No identities from either source reach a viewer.
"""
from dataclasses import dataclass, field
from datetime import datetime
import re
from . import utc

RECONCILED = "signed-inventory-reconciled"
MISSING = "verified-snapshot-missing"
MAX_AGE = 4200
MAX_ITEMS = 1024
HEX32 = r"[0-9a-f]{32}"
HEX64 = r"[0-9a-f]{64}"
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
FIELDS = ("run_id", "repository_id", "storage_vm_uuid", "storage_disk_uuid")


def matches(pattern, value):
    return type(value) is str and re.fullmatch(pattern, value) is not None


def when(value):
    if type(value) is not str or len(value) > 35:
        return None
    try:
        return utc(value)
    except (ValueError, TypeError, OverflowError):
        return None


def scope(doc, repository="repository_id"):
    if type(doc) is not dict:
        return None
    values = tuple(doc.get(key if key != "repository_id" else repository) for key in FIELDS)
    return values if all(matches(pattern, v) for pattern, v in zip((HEX32, HEX64, UUID, UUID), values)) else None


@dataclass(frozen=True)
class Enrollment:
    scope: tuple[str, str, str, str]
    instance: str

    @classmethod
    def from_console(cls, conf, console):
        offsite = console.get("offsite")
        bound = scope({**offsite, "run_id": conf.get("run_id")}) if type(offsite) is dict else None
        if bound is not None and conf.get("host_id") == "lab-a" and matches(HEX32, conf.get("instance")):
            return cls(bound, conf["instance"])
        return None


def current_timestamp(observed, now):
    t = when(observed)
    return t if t is not None and 0 <= (now - t).total_seconds() <= MAX_AGE else None


@dataclass
class Reconciliation:
    enrollment: Enrollment
    observed: datetime
    rows: dict[str, tuple[datetime, bool]]
    missing: bool = False
    # Positive proof is at most one entry per row in the bounded inventory.
    present: dict[str, tuple[datetime, str]] = field(default_factory=dict)
    ambiguous: set[str] = field(default_factory=set)

    @classmethod
    def from_observation(cls, provider, enrollment, now):
        if (type(provider) is not dict or not isinstance(enrollment, Enrollment)
                or provider.get("kind") != "gfctl-storage-observer/1"
                or scope(provider) != enrollment.scope or provider.get("reachable") is not True
                or provider.get("complete_inventory") is not True):
            return None
        t = current_timestamp(provider.get("observed_utc"), now)
        count, rows = provider.get("snapshot_count"), provider.get("snapshots")
        if t is None or type(rows) is not list or type(count) is not int or count != len(rows) or count > MAX_ITEMS:
            return None
        seen = {}
        for row in rows:
            if (type(row) is not dict or set(row) != {"snapshot", "captured_at", "verified", "restore_tested", "held"}
                    or not matches(HEX64, row["snapshot"]) or row["snapshot"] in seen
                    or any(type(row[k]) is not bool for k in ("verified", "restore_tested", "held"))
                    or (row["restore_tested"] and not row["verified"])):
                return None
            captured = when(row["captured_at"])
            if captured is None or captured > t:
                return None
            seen[row["snapshot"]] = (captured, row["verified"])
        return cls(enrollment, t, seen)

    def upload(self, event, intent):
        if (type(intent) is not dict or event.get("phase") != "succeeded"
                or event.get("checkpoint") != "observed-effect"
                or intent.get("phase") != "intent" or intent.get("checkpoint") != "accepted-before-effect"
                or not matches(HEX32, event.get("operation_id"))
                or not matches(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,62}", event.get("request_id"))
                or not matches(r"uid-[1-9][0-9]{0,8}", event.get("actor"))
                or not matches(UUID, event.get("boot_id"))
                or any(intent.get(k) != event[k] for k in ("operation_id", "request_id", "actor", "boot_id"))):
            return
        selected = intent.get("result")
        r = event.get("result")
        if (type(selected) is not dict or selected.get("action") != "offsite-upload" or not matches(HEX64, selected.get("plan_digest")) or not matches(HEX32, selected.get("plan_id"))
                or type(r) is not dict
                or r.get("action") != "offsite-upload" or r.get("verification") != "VERIFIED"
                or not matches(HEX64, r.get("snapshot")) or not matches(HEX64, r.get("manifest"))
                or not matches("gf-" + HEX32, r.get("backup")) or type(r.get("full_media")) is not bool):
            return
        target = selected.get("target")
        if (scope(target, "repository") != self.enrollment.scope
                or target.get("component") != "append-only-lab-storage" or target.get("state") != "sealed-transfer"
                or target.get("host_id") != "lab-a" or target.get("instance") != self.enrollment.instance
                or not matches(HEX64, target.get("restic"))
                or target.get("backup_id") != r["backup"] or target.get("manifest") != r["manifest"]):
            return
        start, done, capture = (when(x) for x in (intent.get("timestamp"), event.get("timestamp"), r.get("captured_at")))
        if None in (start, done, capture) or not capture <= start <= done < self.observed:
            return
        sid = r["snapshot"]
        if sid not in self.rows:
            self.missing = True
        elif self.rows[sid] == (capture, True) and r["full_media"] is True and sid not in self.ambiguous:
            point = (capture, r["manifest"])
            if sid in self.present and self.present[sid] != point:
                self.ambiguous.add(sid)
                self.present.pop(sid)
            else:
                self.present[sid] = point
        elif self.rows[sid][0] != capture:
            # The ID appears, so this is not disappearance. Contradictory capture metadata
            # also makes this ID ineligible even if another receipt claims it.
            self.ambiguous.add(sid)
            self.present.pop(sid, None)

    def age(self, now):
        if not self.present:
            return None
        capture = max(t for t, _ in self.present.values())
        return int((now - capture).total_seconds())
