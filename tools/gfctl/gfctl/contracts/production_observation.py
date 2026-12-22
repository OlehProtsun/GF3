"""A signed admission for local production observation, never for a write."""
from __future__ import annotations

import hashlib
import json
import re

from gfctl.core.backup_fs import pairs

KIND = "gfctl-production-observer/1"
SCOPE = "local-read-only-status"
PRINCIPAL = "gfctl-production-observer"
NAMESPACE = "gfctl-production-observe-v1"
MAX_LEASE = 86400
MAX_DOCUMENT = 2048
FIELDS = frozenset(("kind", "scope", "host_id", "machine_id_sha256", "reader_uid",
                    "valid_from", "expires_at"))
LABEL = re.compile(r"[a-z][a-z0-9-]{0,62}")
RESERVED = frozenset(("lab", "lab-a", "lab-b", "staging", "production-example"))
ALLOWED_SIGNER = re.compile(
    (PRINCIPAL + ' namespaces="' + NAMESPACE + '" ssh-ed25519 ').encode("ascii")
    + rb"[A-Za-z0-9+/]{68}\n")


def machine_binding(raw: bytes) -> str:
    """Bind the profile to the local machine without emitting its raw machine ID."""
    local_id = raw.removesuffix(b"\n")
    if re.fullmatch(rb"[0-9a-f]{32}", local_id) is None or local_id == b"0" * 32:
        raise ValueError("invalid machine identity")
    return hashlib.sha256(b"gfctl-production-observer-machine-v1:" + local_id).hexdigest()


def authority_line(raw: bytes) -> bool:
    # Single pinned public key, no wildcard principal, cert-authority, extra
    # options or secondary roots. OpenSSH validates the actual Ed25519 blob.
    return ALLOWED_SIGNER.fullmatch(raw) is not None


def admission(raw: bytes, *, now: int, uid: int, machine: str) -> dict:
    """Validate the payload *after* verifying its detached OpenSSH signature."""
    if not 0 < len(raw) <= MAX_DOCUMENT:
        raise ValueError("bounded observation admission required")
    doc = json.loads(raw.decode("ascii"), object_pairs_hook=pairs)
    if type(doc) is not dict or set(doc) != FIELDS:
        raise ValueError("unknown observation admission schema")
    host = doc["host_id"]
    start, end = doc["valid_from"], doc["expires_at"]
    if (doc["kind"] != KIND or doc["scope"] != SCOPE or type(host) is not str
            or LABEL.fullmatch(host) is None or host in RESERVED or host.startswith("lab-")
            or type(doc["reader_uid"]) is not int or not 1 <= doc["reader_uid"] < 2**31
            or doc["reader_uid"] != uid or type(doc["machine_id_sha256"]) is not str
            or re.fullmatch(r"[a-f0-9]{64}", doc["machine_id_sha256"]) is None
            or doc["machine_id_sha256"] != machine or type(start) is not int or type(end) is not int
            or not 0 < start <= now < end < 2**53 or end - start > MAX_LEASE):
        raise ValueError("foreign, expired or out-of-scope observation admission")
    return doc
