"""Local vault retention: scan every sealed point, protect missing offsite proof, exact-plan approval only."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

from .backup import MANIFEST, MEDIA, manifest_digest, verify
from .backup_fs import mutation_lock, need, private, publish, sync_dir
from gfctl.adapters.restic_local import retention


def plan_local(vault, remote_evidence, *, rollback, incidents, hours=10):
    private(vault, True)
    ids, points, inventory, held = set(), [], {}, set(rollback) | set(incidents)
    known_good = []
    for p in sorted(vault.iterdir()):
        if p.name == ".gfctl-mutation":
            continue
        # Quarantines (even our own) require separate operator recovery, never a global cleanup.
        need(re.fullmatch(r"gf-[a-f0-9]{32}", p.name), "unsealed or unknown entry; retention blocked")
        doc = verify(p)
        key = doc["backup_id"]
        need(key == p.name and key not in ids, "foreign or ambiguous backup identity")
        ids.add(key)
        pin = manifest_digest(p)
        inventory[key] = pin
        points.append({"snapshot": key, "captured_at": doc["captured_at"]})
        if doc["backup_type"] == "pre-release":
            held.add(key)
        r = remote_evidence.get(key, {})
        if (r.get("backup_id") != key or r.get("manifest") != pin or r.get("available") is not True
                or r.get("complete") is not True or r.get("stage") not in {"VERIFIED", "RESTORE_TESTED"}):
            held.add(key)
        elif r.get("stage") == "RESTORE_TESTED":
            known_good.append((doc["captured_at"], key))
    need(known_good and held <= ids, "incomplete local/independent recovery-point inventory")
    held.add(max(known_good)[1])
    return {"vault": str(vault), "inventory": inventory, "protected": sorted(held),
            "remove": retention(points, protected=held, tiers={"hour":hours}), "hours": hours}


def fingerprint(plan):
    return hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def apply_local(vault: Path, plan, *, approved_digest, current_offsite_and_holds):
    """Caller's trusted source re-reads current independent status/holds while the vault is locked."""
    with mutation_lock(vault):
        evidence, rollback, incidents = current_offsite_and_holds()
        need(fingerprint(plan) == approved_digest and plan == plan_local(vault, evidence, rollback=rollback,
             incidents=incidents, hours=plan["hours"]), "stale or unapproved local retention plan")
        count = size = 0
        for key in plan["remove"]:
            p = vault / key
            d = verify(p, plan["inventory"][key])
            retired = vault / ("retiring-" + key)
            publish(p, retired)  # On interruption, no corrupt visible recovery point.
            for e in d["files"]:
                f = private(retired / e["name"])
                f.unlink()
                size += e["size"]
            (retired / MANIFEST).unlink()
            (retired / MEDIA).rmdir()
            retired.rmdir()
            sync_dir(vault)
            count += 1
        return {"removed": count, "payload_bytes_freed": size}
