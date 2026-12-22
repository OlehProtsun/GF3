"""One-shot LAB admission for a private final point, never a restore or a writer grant.

The rehearsal selection remains enrolled and is still the only input to ordinary
offsite restore. Physical fence and independent recovery signatures, with exact
local B enrollment and reservation, allow only a write to the private claim ledger.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import re

from gfctl.adapters import cutover_authority as ca, host_fence_channel as fc, independent_restic as ir, installed_identity as ii
from gfctl.contracts import digest, utc
from gfctl.core.lab import Blocked, Recovery, atomic_json, private_path, read_private, sync_dir

POLICY = ca.POLICY / "private-move"
RESERVATION = POLICY / "reservation.json"
STORAGE_KEY = POLICY / "storage-public.pem"
FINAL, FINAL_SIG = POLICY / "final-selection.json", POLICY / "final-selection.sig"
CHAIN = tuple((POLICY / (s + ".json"), POLICY / (s + ".sig")) for s in fc.STAGES[:3])
INPUTS = {
    RESERVATION: 16384, STORAGE_KEY: 4096, FINAL: 16384, FINAL_SIG: 64,
    ca.PUBLIC_KEY: 4096, ca.ADMISSION: 16384, ca.SIGNATURE: 64,
    **{p: 16384 if i == 0 else 64 for pair in CHAIN for i, p in enumerate(pair)},
}
SCOPE = "private-restore-claim-only-no-writer"
HEX, HEX32 = r"[a-f0-9]{64}", r"[a-f0-9]{32}"
COPY, VOL = r"gf-[a-f0-9]{32}", r"vol-[a-f0-9]{32}"
UUID = r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"
RID = r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}"
COMMON = {"request_id", "plan_sha256", "authority_epoch", "admission_sha256", "rehearsal_sha256",
          "restore_uid", "destination_boot"}
ROW = set(ca.ROW) | {"receipt_sha256", "fence_authority"}
RESERVED = COMMON | {"kind", "scope", "driver_sha256", "storage_key_sha256", "source", "destination",
                     "valid_from", "expires_at"}
FINAL_FIELDS = COMMON | {"kind", "scope", "destination_volume", "destination_installation",
                         "source_fence_sha256", "cold_point_sha256", "issued_at", "expires_at",
                         "final_selection"}
EVENT = {"request_id", "plan_digest", "source_uuid", "destination_uuid", "source_volume", "destination_volume",
         "fence_authority", "authority_epoch", "previous_evidence_sha256", "stage", "observed_at", "observations"}
CHANGED = {"backup_id", "snapshot", "manifest", "captured_at", "backup_type"}
LEDGER = "installed-private-move-claim"
RECORD_KIND = "gfctl-disposable-private-claim/1"
RECORD = {"kind", "request_id", "plan_sha256", "authority_epoch", "rehearsal_sha256", "final_selection_sha256",
          "source_fence_sha256", "cold_point_sha256", "review_sha256", "restore_uid", "destination_boot",
          "destination_installation", "destination_volume", "run_id", "recorded_at", "expires_at"}


@dataclass(frozen=True)
class Verified:
    """Internal verified point and revocation inputs; never emitted in a public receipt."""
    record: dict
    root_proofs: dict
    rehearsal: dict
    console: dict
    final_selection: dict


def need(ok):
    if not ok:
        raise Blocked("no matching independently reserved private final-copy claim")


def matches(pattern, value):
    return type(value) is str and re.fullmatch(pattern, value) is not None


def now():
    return datetime.now(timezone.utc)


def load(raw, fields):
    doc = ca.unique_json(raw)
    need(type(doc) is dict and set(doc) == fields)
    return doc


def row(res, field):
    d = res[field]
    need(type(d) is dict and set(d) == ROW and matches(HEX, d["receipt_sha256"]) and
         matches(UUID, d["uuid"]) and matches(UUID, d["installation_id"]) and
         matches(VOL, d["volume_id"]) and matches(HEX32, d["run"]) and
         matches(r"sha256:[a-f0-9]{64}", d["image_digest"]) and matches(HEX, d["backup_manifest_sha256"]) and
         matches(r"fence-[a-f0-9]{32}", d["fence_authority"]))
    return d


def der(key):
    need(ca._ed25519_public(key))
    return base64.b64decode(b"".join(key.strip().splitlines()[1:-1]), validate=True)


def bindings(service, uid):
    """Only the enrolled installed B local peer service can call the mutating path."""
    service.permit(uid)
    service.permit(uid, "offsite-restore")
    marker = service.identity(service.root)
    need(marker["environment"] == "lab" and marker["adapter"] == "installed-lab-service" and
         marker["host_id"] == "lab-b" and marker["legacy_executor"] == "disabled")
    boot = ii.boot_id()
    need(matches(UUID, boot) and boot == service.boot)
    return marker


def audited_console(marker):
    c = ir.trusted_json(ir.CONSOLE)
    need(c["host"] == "lab-b" and c["run"] == marker["run_id"] and c["uuid"] == marker["vm_uuid"] and
         matches(UUID, c["installation_id"]) and matches(VOL, c["volume_id"]))
    return c


def proofs():
    return {p: ca.protected(p, size) for p, size in INPUTS.items()}


def verify(root, marker, boot, uid, rid, pin):
    """Verify a fixed B-side reservation and the independently issued final selection."""
    try:
        # Cheap scope binding before other inputs or signature calls.
        need(matches(RID, rid) and matches(HEX, pin) and type(uid) is int and uid > 0)
        first = ca.protected(RESERVATION, INPUTS[RESERVATION])
        r = load(first, RESERVED)
        need(r["kind"] == "gfctl-disposable-private-reservation/1" and r["scope"] == SCOPE and
             r["request_id"] == rid and r["plan_sha256"] == pin and r["destination_boot"] == boot and
             type(r["restore_uid"]) is int and r["restore_uid"] == uid and matches(HEX32, r["authority_epoch"]) and
             all(matches(HEX,r[k]) for k in ("admission_sha256","driver_sha256","storage_key_sha256","rehearsal_sha256")))
        current = now()
        start,end = utc(r["valid_from"]),utc(r["expires_at"])
        need(start <= current < end and 0 < (end-start).total_seconds() <= 300)
        H = ir.read_ticket(root)
        need(type(H) is dict and set(H) == ir.SELECTION_FIELDS and r["rehearsal_sha256"] == digest(H))
        a,b = row(r, "source"),row(r, "destination")
        c = audited_console(marker)
        need(a["host"] == "lab-a" and b["host"] == "lab-b" and
             (a["host"],a["uuid"],b["host"],b["uuid"],b["run"]) ==
             (H["source_host"],H["source_vm_uuid"],H["recovery_host"],H["recovery_vm_uuid"],H["run_id"]) and
             b["backup_manifest_sha256"] == H["manifest"] and a["image_digest"] == H["image_digest"] and
             c["installation_id"] == b["installation_id"] and c["volume_id"] == b["volume_id"] and c["restore_selection"] == H)
        inputs = proofs()
        need(inputs[RESERVATION] == first)
        physical, storage = inputs[ca.PUBLIC_KEY], inputs[STORAGE_KEY]
        need(der(physical) != der(storage) and ca.sha(storage) == r["storage_key_sha256"] and
             ca.sha(inputs[ca.ADMISSION]) == r["admission_sha256"])
        ca.verify_bytes(inputs[ca.ADMISSION], inputs[ca.SIGNATURE], physical)
        adm = ca.unique_json(inputs[ca.ADMISSION])
        adm_end = ca.check_binding(adm, [a,b], r["driver_sha256"], current)
        need(r["authority_epoch"] == adm["epoch"] and utc(adm["issued_at"]) <= start and end <= adm_end)
        raw = inputs[FINAL]
        ca.verify_bytes(raw,inputs[FINAL_SIG],storage)
        final = load(raw, FINAL_FIELDS)
        need(final["kind"] == "gfctl-disposable-final-selection/1" and final["scope"] == SCOPE and
             all(type(final[k]) is type(r[k]) and final[k] == r[k] for k in COMMON) and
             final["destination_volume"] == b["volume_id"] and final["destination_installation"] == b["installation_id"])
        F = final["final_selection"]
        need(type(F) is dict and set(F) == ir.SELECTION_FIELDS and F["backup_type"] == "full-dr" and
             all(type(F[k]) is type(H[k]) and F[k] == H[k] for k in ir.SELECTION_FIELDS-CHANGED) and
             matches(COPY,F["backup_id"]) and all(matches(HEX,F[k]) for k in ("snapshot","manifest")) and
             all(F[k] != H[k] for k in ("backup_id","manifest","snapshot")))
        identity = dict(request_id=rid,plan_digest=pin,source_uuid=a["uuid"],destination_uuid=b["uuid"],
             source_volume=a["volume_id"],destination_volume=b["volume_id"],fence_authority=a["fence_authority"],
             authority_epoch=r["authority_epoch"])
        wanted = (
            {"source_receipt_sha256":a["receipt_sha256"],"destination_receipt_sha256":b["receipt_sha256"],
             "hardware_fence_ready":True,"restore_role_enrolled":True,"rehearsal_backup_id":H["backup_id"]},
            {"storage_fence":fc.FENCE,"delivery_fence":fc.FENCE,"old_reboot_delivery":False},
            {"source_disk_fenced":True,"capture_source":"physically-fenced-source","cold_snapshot_verified":True,
             "backup_manifest_sha256":F["manifest"],**{k:F[k] for k in ("backup_id","snapshot","repository_id",
                  "source_disk_uuid","storage_vm_uuid","storage_disk_uuid","source_instance","captured_at")}})
        previous = None
        pins, ts = [],[]
        latest = start
        for i,(path,sig) in enumerate(CHAIN):
            ca.verify_bytes(inputs[path], inputs[sig], physical)
            event = load(inputs[path], EVENT)
            need(fc.exact(event,{**identity,"stage":fc.STAGES[i],"previous_evidence_sha256":previous}))
            observed = utc(event["observed_at"])
            need(latest <= observed <= current and
                 fc.exact(event["observations"],{**fc.baseline_gates(F["manifest"])[i],**wanted[i]}))
            latest=observed; previous=ca.sha(inputs[path]); pins.append(previous); ts.append(observed)
        cold,issued,expires = utc(F["captured_at"]),utc(final["issued_at"]),utc(final["expires_at"])
        need(utc(H["captured_at"]) < cold and ts[1] <= cold <= ts[2] <= issued <= current < expires <= end and
             0 < (expires-issued).total_seconds() <= 30 and
             final["source_fence_sha256"] == pins[1] and final["cold_point_sha256"] == pins[2])
        record = {"kind":RECORD_KIND,"request_id":rid,"plan_sha256":pin,"authority_epoch":r["authority_epoch"],
                  "destination_installation":b["installation_id"],"destination_volume":b["volume_id"],
                  "run_id":b["run"],"restore_uid":uid,"destination_boot":boot,"rehearsal_sha256":digest(H),
                  "final_selection_sha256":digest(F),"source_fence_sha256":pins[1],"cold_point_sha256":pins[2],
                  "review_sha256":ca.sha(raw),"expires_at":expires.isoformat()}
        return Verified(record, {p:ca.sha(v) for p,v in inputs.items()}, H, c, F)
    except (OSError,ValueError,TypeError,KeyError,OverflowError,RecursionError) as exc:
        raise Blocked("no valid installed B reservation, fence chain or independent cold point") from exc


def ledger(root):
    return private_path(root / "work", directory=True) / LEDGER


def current(root,marker,v):
    try:
        need(audited_console(marker)==v.console and ir.read_ticket(root)==v.rehearsal and
             {p:ca.sha(buf) for p,buf in proofs().items()}==v.root_proofs)
    except (OSError,ValueError,TypeError,KeyError) as exc:
        raise Blocked("independent cold-selection review withdrawn or changed") from exc


def summary(doc):
    return {k:v for k,v in doc.items() if k != "restore_uid"} | {
        "state":"CLAIM_RECORDED","restore_dispatched":False,"writer_authorized":False,
        "read_only_observation":True,
    }


def claim(service,uid,rid,pin):
    marker = bindings(service,uid)
    v = verify(service.root,marker,service.boot,uid,rid,pin)
    # This serializes the short durable mutation and readback under the existing
    # installed singleton-worker lease. Exclusive mkdir still rejects another process.
    with service.mutex:
        if service.closed or service.quarantined or service.active:
            raise Recovery("installed worker is busy or quarantined; no private claim recorded")
        with service.db() as db:
            if service.unresolved(db):
                raise Recovery("unresolved installed job; inspect instead of admitting a private move")
        need(bindings(service,uid)==marker)
        current(service.root,marker,v)
        t = now()
        need(t < utc(v.record["expires_at"]))
        folder = ledger(service.root)
        try:
            folder.mkdir(mode=0o700)  # fixed B installation latch, never replace, undo, or recover by replay
        except FileExistsError as exc:
            raise Recovery("private claim already attempted; inspect by the same request ID, never repeat") from exc
        except OSError as exc:
            raise Recovery("could not prove the private claim state; do not retry") from exc
        try:
            sync_dir(folder.parent)  # crash here leaves a blocking interrupted latch if present
            doc = v.record | {"recorded_at":t.isoformat()}
            atomic_json(folder / "receipt.json", doc)  # fsync bytes + directory before declaring success
        except OSError as exc:
            raise Recovery("private claim receipt uncertain; do not retry or remove the latch") from exc
        return summary(doc)


def not_recorded(rid):
    return {"kind":RECORD_KIND,"state":"NOT_RECORDED","request_id":rid,
            "restore_dispatched":False,"writer_authorized":False,"read_only_observation":True}


def claim_record(root,marker,uid,rid):
    """Read exactly one B-owned historical claim; a corrupt latch cannot authorize another attempt."""
    need(matches(RID,rid) and marker["host_id"]=="lab-b" and marker["adapter"]=="installed-lab-service")
    folder=ledger(root)
    try:
        private_path(folder,directory=True)
    except FileNotFoundError:
        return None
    except (OSError,Blocked) as exc:
        raise Recovery("existing private claim latch is not trustworthy; no operation may be repeated") from exc
    try:
        doc=read_private(folder / "receipt.json",limit=8192)
        fields={"plan_sha256","rehearsal_sha256","final_selection_sha256",
                "source_fence_sha256","cold_point_sha256","review_sha256"}
        c=audited_console(marker)
        need(type(doc) is dict and set(doc)==RECORD and doc["kind"]==RECORD_KIND and
             all(matches(HEX,doc[k]) for k in fields) and matches(HEX32,doc["authority_epoch"]) and
             matches(UUID,doc["destination_boot"]) and type(doc["restore_uid"]) is int and
             doc["destination_installation"]==c["installation_id"] and doc["destination_volume"]==c["volume_id"] and
             doc["run_id"]==marker["run_id"] and utc(doc["recorded_at"]) < utc(doc["expires_at"]))
    except (OSError,ValueError,TypeError,KeyError,Blocked) as exc:
        raise Recovery("private claim latch present but receipt is not verified; no operation may be repeated") from exc
    need(doc["request_id"]==rid and doc["restore_uid"]==uid)
    return doc


def status(service,uid,rid):
    marker=bindings(service,uid)
    with service.mutex:
        doc=claim_record(service.root,marker,uid,rid)
    return not_recorded(rid) if doc is None else summary(doc)
