"""Pure validation of first-party, independently attested LAB permission exercises.

No sockets, paths, credentials, mutation operations or privilege grant. The storage observer
attests outcomes; a separate console pins the expected run, store, principals and challenge.
An old/missing/ambiguous observation is unknown, never an assertion of immutability.
"""
from . import utc
from hashlib import sha256
import re

KIND = "gfctl-disposable-access/2"
LABEL = "lab-v2-existing-canary"
CACHE_TTL = 900
PROVIDER_TTL = 4200
PROOF_TTL = 86400
WINDOW = 300
SITE = ("run_id", "repository_id", "storage_vm_uuid", "storage_disk_uuid")
SCOPE = frozenset((*SITE, "writer_id", "reader_id", "canary_nonce"))
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
EFFECTS = ("created", "before", "overwrite", "delete", "after", "reader_write")


def within(now, stamp, seconds):
    try:
        # Do not truncate before comparison: expiry applies down to the actual timestamp.
        return 0 <= (now - utc(stamp)).total_seconds() <= seconds
    except (ValueError, TypeError, OverflowError):
        return False


def scope_valid(s):
    if type(s) is not dict or set(s) != SCOPE:
        return False
    return (all(type(s[k]) is str and re.fullmatch(pattern, s[k]) for k, pattern in (
        ("run_id", r"[a-f0-9]{32}"), ("repository_id", r"[a-f0-9]{64}"),
        ("canary_nonce", r"[a-f0-9]{32}"), ("writer_id", r"[a-f0-9]{64}"),
        ("reader_id", r"[a-f0-9]{64}"), ("storage_vm_uuid", UUID), ("storage_disk_uuid", UUID)))
        and s["reader_id"] != s["writer_id"])


def canary_bytes(scope):
    if not scope_valid(scope):
        raise ValueError("no disposable challenge enrollment")
    return ("gfctl-disposable-access-canary-v2\n" + scope["run_id"] + "\n" +
            scope["repository_id"] + "\n" + scope["canary_nonce"] + "\n").encode("ascii")


def proof_time(p, provider, expected):
    """Return canonical successful exercise time or None. No assertion from partial evidence."""
    if (not scope_valid(expected) or type(provider) is not dict or
        provider.get("kind") != "gfctl-storage-observer/1" or provider.get("reachable") is not True or
        any(provider.get(k) != expected[k] for k in SITE) or type(p) is not dict or
        set(p) != {"kind", "scope", "completed_utc", "producer_raw_sftp_absent", *EFFECTS} or
        p["kind"] != KIND or p["scope"] != expected or p["producer_raw_sftp_absent"] is not True):
        return None
    payload = canary_bytes(expected)
    obj = sha256(payload).hexdigest()
    fresh = sha256(payload + b"reader-create-exclusive\n").hexdigest()
    writer, reader = expected["writer_id"], expected["reader_id"]
    # Typed 403 from the authenticated writer, not a string, 401, 404, timeout or transport failure.
    # SSH_FX_PERMISSION_DENIED=3 for the independent reader's safe create-exclusive challenge.
    checks = ((writer, "http_status", (200, 201, 204)), (reader, "sha256", (obj,)),
              (writer, "http_status", (403,)), (writer, "http_status", (403,)),
              (reader, "sha256", (obj,)), (reader, "sftp_status", (3,)))
    order = []
    try:
        for name, (who, field, accepted) in zip(EFFECTS, checks):
            e = p[name]
            fields = {"principal_id", "object_id", "at_utc", field}
            if name == "reader_write":
                fields |= {"before_sftp_status", "after_sftp_status"}
                if type(e) is not dict or any(type(e.get(k)) is not int or e[k] != 2 for k in ("before_sftp_status","after_sftp_status")):
                    return None  # The separate create-exclusive target must be known absent both times.
            if (type(e) is not dict or set(e) != fields or
                e["principal_id"] != who or e["object_id"] != (fresh if name == "reader_write" else obj) or
                type(e[field]) is not type(accepted[0]) or e[field] not in accepted):
                return None
            order.append(utc(e["at_utc"]))
        end = utc(p["completed_utc"])
        if (order != sorted(order) or order[-1] > end or end > utc(provider["observed_utc"]) or
            (end - order[0]).total_seconds() > WINDOW):
            return None
        return end.isoformat()
    except (ValueError, TypeError, OverflowError, KeyError):
        return None


def current(doc, when):
    """Snapshot and UI can independently expire sampled rights. Never consult a backend."""
    v=doc.get("verification")
    if type(v) is not dict:
        return None, None
    source=doc.get("availability")
    if (doc.get("state") != "observed" or type(source) is not dict or source.get("state") != "reachable"
        or v.get("access_proof_scope") != LABEL or not within(when, doc.get("as_of_utc"), CACHE_TTL)
        or not within(when, source.get("observed_utc"), PROVIDER_TTL)):
        return None, None
    def sampled(key, timestamp):
        if v.get(key) is not True or not within(when, v.get(timestamp), PROOF_TTL):
            return None
        # The cached evidence could not have been issued *after* either source timestamp.
        if utc(v[timestamp]) > utc(source["observed_utc"]) or utc(source["observed_utc"]) > utc(doc["as_of_utc"]):
            return None
        return True
    return sampled("independent_read_credentials", "read_proof_utc"), sampled("writer_cannot_delete", "delete_proof_utc")
