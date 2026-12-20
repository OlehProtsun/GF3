"""Read-only admission and independent stage signatures for a *disposable* site controller.

The public key and short-lived grant are independently provisioned under a fixed
root-controlled hierarchy. No target, key, verifier, program or policy path can
come from a CLI argument, guest, proof directory, environment or plan. An
admission is not a fence, a grant of a writer lease, or an observed migration.
"""
from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

from gfctl.contracts import utc
from gfctl.core.lab import Blocked, Dependency

POLICY = Path("/etc/gfctl-lab-fence")
PUBLIC_KEY = POLICY / "authority-public.pem"
ADMISSION = POLICY / "controller-admission.json"
SIGNATURE = POLICY / "controller-admission.sig"
OPENSSL = Path("/usr/bin/openssl")
GATES = ("private_target", "source_storage_and_delivery_fence", "source_reboot_interlock",
         "final_capture_and_restore", "single_writer_release", "independent_commit_and_delivery")
ROW = ("host", "uuid", "run", "installation_id", "volume_id", "image_digest", "backup_manifest_sha256")
HEX = re.compile(r"[a-f0-9]{64}")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def protected(path, limit=None):
    if not sys.platform.startswith("linux") or not path.is_absolute():
        raise Dependency("a dedicated Linux controller is required")
    for item in (path, *path.parents):
        st = item.lstat()
        if stat.S_ISLNK(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o022:
            raise Blocked("external authority input is not protected by an independent root owner")
    st = path.stat()
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise Blocked("external authority input is not an ordinary independent file")
    if limit is None:
        return path
    if not 0 < st.st_size <= limit:
        raise Blocked("external authority input size is invalid")
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        raw = stream.read(limit + 1)
        end = os.fstat(stream.fileno())
    if (opened.st_dev, opened.st_ino, opened.st_ctime_ns) != (st.st_dev, st.st_ino, st.st_ctime_ns) or \
       (end.st_ctime_ns, len(raw)) != (opened.st_ctime_ns, st.st_size):
        raise Blocked("external authority input changed while reading")
    return raw


def unique_json(raw):
    def pairs(items):
        if len(items) != len(dict(items)):
            raise ValueError("duplicate authority field")
        return dict(items)
    def invalid(_):
        raise ValueError("invalid numeric value")
    return json.loads(raw, object_pairs_hook=pairs, parse_constant=invalid)


def _ed25519_public(key):
    # RFC 8410 SubjectPublicKeyInfo prefix: an Ed25519 algorithm identifier and
    # a 32-byte public key. OpenSSL, not this format check, verifies signatures.
    try:
        lines = key.strip().splitlines()
        if lines[0] != b"-----BEGIN PUBLIC KEY-----" or lines[-1] != b"-----END PUBLIC KEY-----":
            return False
        der = base64.b64decode(b"".join(lines[1:-1]), validate=True)
        return len(der) == 44 and der.startswith(bytes.fromhex("302a300506032b6570032100"))
    except (ValueError, IndexError):
        return False


def verify_bytes(raw, signature, key):
    """Verify exact byte buffers, never reopen operator-writable paths in OpenSSL."""
    if not sys.platform.startswith("linux") or not hasattr(os, "memfd_create"):
        raise Dependency("independent Linux signature verification is unavailable")
    if not (0 < len(raw) <= 16384 and len(signature) == 64 and len(key) <= 4096 and _ed25519_public(key)):
        raise Blocked("missing, oversized or malformed independent stage or signature")
    import fcntl
    from contextlib import ExitStack
    openssl = protected(OPENSSL)
    with ExitStack() as stack:
        def sealed(value):
            fd = os.memfd_create("gfctl-authority-verify", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
            stack.callback(os.close, fd)
            with os.fdopen(os.dup(fd), "wb") as stream:
                stream.write(value)
            fcntl.fcntl(fd, fcntl.F_ADD_SEALS,
                        fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL)
            os.lseek(fd, 0, os.SEEK_SET)
            return fd
        data_fd, sig_fd, key_fd = [sealed(v) for v in (raw, signature, key)]
        names = ["/proc/self/fd/" + str(fd) for fd in (data_fd, sig_fd, key_fd)]
        result = subprocess.run([str(openssl), "pkeyutl", "-verify", "-rawin", "-pubin",
                                 "-inkey", names[2], "-in", names[0], "-sigfile", names[1]],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, pass_fds=(data_fd, sig_fd, key_fd),
                                cwd="/", env={"PATH":"/usr/bin:/bin", "LANG":"C", "OPENSSL_CONF":"/dev/null"},
                                shell=False, timeout=5)
        if result.returncode:
            raise Blocked("independent signature was not verified")


def check_binding(doc, rows, driver, now):
    if len(rows) != 2 or not isinstance(doc, dict):
        raise Blocked("not a two-guest controller admission")
    fields = {"kind", "scope", "driver_sha256", "authority", "epoch", "source", "destination",
              "controls", "issued_at", "expires_at"}
    if (set(doc) != fields or doc["kind"] != "gfctl-disposable-cutover-admission-v1" or
        doc["scope"] != "dispatch-only-no-writer-rights" or not HEX.fullmatch(driver or "") or
        doc["driver_sha256"] != driver or not re.fullmatch(r"[a-f0-9]{32}", str(doc["epoch"])) or
        not re.fullmatch(r"fence-[a-f0-9]{32}", str(doc["authority"])) or
        doc["controls"] != list(GATES) or {r["host"] for r in rows} != {"lab-a", "lab-b"}):
        raise Blocked("unknown controller admission or incomplete independently operated controls")
    if any(not rows[0].get(k) or not rows[1].get(k) or rows[0][k] == rows[1][k]
           for k in ("uuid", "installation_id", "volume_id")):
        raise Blocked("external authority needs two distinct enrolled guests, installations and disks")
    if not HEX.fullmatch(str(rows[1].get("backup_manifest_sha256", ""))):
        raise Blocked("no independent rehearsal restore point for the approved destination")
    for key, row in zip(("source","destination"), rows):
        if row.get("fence_authority") != doc["authority"] or doc[key] != {k:row[k] for k in ROW}:
            raise Blocked("controller admission is not for these exact guests, disks and releases")
    issued, end = utc(doc["issued_at"]), utc(doc["expires_at"])
    if not issued <= now < end or not 0 < (end - issued).total_seconds() <= 300:
        raise Blocked("controller admission is stale, future or overly broad")
    return end


def read_admission(rows, driver):
    key, raw, sig = protected(PUBLIC_KEY, 4096), protected(ADMISSION, 16384), protected(SIGNATURE, 64)
    verify_bytes(raw, sig, key)
    doc = unique_json(raw)
    end = check_binding(doc, rows, driver, datetime.now(timezone.utc))
    return {"authority_key_sha256":sha(key), "admission_sha256":sha(raw), "authority_epoch":doc["epoch"],
            "expires_at":end.isoformat()}


def verify_stage(raw, signature, approved):
    key = protected(PUBLIC_KEY, 4096)
    if sha(key) != approved.get("authority_key_sha256"):
        raise Blocked("external authority changed since the approved plan")
    verify_bytes(raw, signature, key)
