"""Read-only admission of one preexisting GF3 volume in the disposable Linux service.

The observer is a separate, root-owned process that inspects the exact live GF3 container
and bind mount. The worker has no Docker/socket access and never takes a client path.
"""
from __future__ import annotations
from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat
import sys
import time

from gfctl.core.backup_fs import no_links, read_json, regular
from gfctl.adapters import installed_identity
from gfctl.adapters.installed_image_receipt import KEYS, evidence
from gfctl.core.lab import Blocked

ATTESTATION = Path("/run/gfctl-lab/installed-volume.json")
PROFILE = Path("/etc/gfctl-v2/disposable-lab.json")
CONSOLE = Path("/etc/gfctl-disposable.json")
DATA = Path("/var/lib/gfctl-lab-data")
FIELDS = frozenset(("format", "host_id", "run_id", "instance", "machine_id", "boot_id",
                    "observed_monotonic_ns", "volume", "path", "db", "mount_device", "mount_inode",
                    "db_device", "db_inode", "container_id", *KEYS, "image_digest", "release",
                    "pid", "pid_start_ticks"))
HEX32 = re.compile(r"[a-f0-9]{32}")
HEX64 = re.compile(r"[a-f0-9]{64}")
SHA = re.compile(r"sha256:[a-f0-9]{64}")
SHA1 = re.compile(r"[a-f0-9]{40}")
UUID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")


def require(ok, msg):
    if not ok:
        raise Blocked(msg)


def matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def trusted_json(path):
    no_links(path)
    for ancestor in path.parents:
        info = ancestor.stat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022,
                "untrusted owner or mode of lab attestation directory")
    info = regular(path)
    require(info.st_uid == 0 and not info.st_mode & 0o022 and info.st_size <= 8192,
            "untrusted lab attestation")
    data = read_json(path, limit=8192)
    require(isinstance(data, dict), "invalid lab attestation")
    return data


@dataclass(frozen=True)
class Volume:
    path: Path
    # Stable identity, not timestamps: a freshly renewed observer heartbeat must not stale a plan.
    identity: dict


def binding(receipt, marker, profile, console, root, machine, boot, now_ns):
    """Validate all authorities before probing a candidate workload pathname or PID."""
    r = receipt
    require(type(r) is dict and set(r) == FIELDS and type(r["format"]) is int and r["format"] == 2,
            "unknown installed volume attestation")
    require(marker == installed_identity.expected_marker(profile) and marker.get("host_id") in ("lab-a", "lab-b") and matches(HEX32, marker.get("instance"))
            and r["host_id"] == marker["host_id"] == profile.get("host_id") == console.get("host")
            and r["instance"] == marker["instance"] == profile.get("instance")
            and profile.get("root") == str(root)
            and profile.get("isolated") is True and profile.get("v1_disabled") is True
            and profile.get("operator_console") is True, "wrong or shared installed lab")
    require(console.get("kind") == "gfctl-disposable-vm" and console.get("block_external_egress") is True
            and console.get("independent_console") is True and console.get("delivery_sinks") == "loopback-only"
            and matches(UUID, console.get("uuid")) and console["uuid"] == profile.get("vm_uuid")
            and matches(HEX32, r["run_id"]) and r["run_id"] == profile.get("run_id") == console.get("run")
            and matches(HEX32, machine) and machine == profile.get("machine_id") == r["machine_id"]
            and matches(UUID, boot) and boot == r["boot_id"], "wrong VM, boot, run or isolation")
    require(type(r["observed_monotonic_ns"]) is int and 0 <= now_ns-r["observed_monotonic_ns"] <= 15_000_000_000,
            "stale or future workload attestation")
    ids=evidence(r)
    require(matches(HEX64, r["container_id"]) and r["image_digest"]==ids["platform_digest"]==console.get("image_digest")
            and matches(SHA, r["image_digest"]) and matches(SHA1, r["release"])
            and r["volume"] == "primary" and r["db"] == "SQLite.db",
            "unknown installed workload or immutable image")
    mount = DATA / r["run_id"] / "primary"
    require(r["path"] == str(mount), "only the exact separately enrolled lab bind mount is permitted")
    for field in ("mount_device", "mount_inode", "db_device", "db_inode", "pid", "pid_start_ticks"):
        require(type(r[field]) is int and r[field] >= (0 if field.endswith("_device") else 1),
                "invalid lab file or workload identity")
    require(r["pid"] > 1, "missing GF3 process")
    return Volume(mount, {k: v for k, v in r.items() if k not in ("path", "observed_monotonic_ns", "format")})


def proc_start_ticks(pid):
    # /proc/pid/stat field 22; the comm field can contain spaces and closing parentheses.
    raw = Path("/proc", str(pid), "stat").read_text(encoding="utf-8")
    fields = raw.rsplit(")", 1)[1].split()
    require(len(fields) >= 20 and fields[0] not in ("Z", "X", "x"), "GF3 process is not live")
    return int(fields[19])


def resolve_volume(root):
    require(sys.platform == "linux" and os.geteuid() != 0, "disposable unprivileged installed Linux service required")
    root = Path(root)
    require(root.parent == Path("/var/lib/gfctl-lab"), "not an installed lab root")
    marker = installed_identity.identity(root)
    try:
        # configure() independently checked the current VM before the installed request was admitted.
        profile = trusted_json(PROFILE)
        console = trusted_json(CONSOLE)
        receipt = trusted_json(ATTESTATION)
        selected = binding(receipt, marker, profile, console, root, Path("/etc/machine-id").read_text().strip(),
                           Path("/proc/sys/kernel/random/boot_id").read_text().strip(), time.monotonic_ns())
        i = selected.identity
        require(proc_start_ticks(i["pid"]) == i["pid_start_ticks"], "GF3 process missing, restarted or PID reused")
        mount = no_links(selected.path)
        info = mount.stat()
        db = regular(mount / "SQLite.db")
        require(stat.S_ISDIR(info.st_mode) and (info.st_dev, info.st_ino) == (i["mount_device"], i["mount_inode"])
                and (db.st_dev, db.st_ino) == (i["db_device"], i["db_inode"]), "mounted data or database identity changed")
        require(not os.access(mount, os.W_OK) and not os.access(mount / "SQLite.db", os.W_OK),
                "installed backup worker must not be able to modify app data")
        for name in ("SQLite.db-wal","SQLite.db-shm","SQLite.db-journal"):
            f = mount / name
            if os.path.lexists(f):
                regular(f)
                require(not os.access(f, os.W_OK), "installed backup worker has writable database sidecars")
        media = mount / "communication-gifs"
        if os.path.lexists(media):
            require(no_links(media).is_dir() and not os.access(media, os.W_OK),
                    "installed backup worker has writable or substituted media directory")
        return selected
    except (OSError, ValueError, IndexError, KeyError) as exc:
        raise Blocked("cannot independently identify the live installed GF3 workload and existing volume") from exc
