"""Append/verify only on the separately witnessed, isolated lab storage VM.

There is no general REST endpoint parameter, external network lookup, remote initialization,
retention authority, inherited environment, or fallback to local storage in this adapter.
"""
from __future__ import annotations
import json
import hashlib
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys

from gfctl.adapters.installed_volume import (CONSOLE, PROFILE, HEX32, HEX64, UUID, matches,
                                            require, trusted_json)
from gfctl.adapters.restic_local import LocalRepository
from gfctl.core.backup_fs import digest_file, mkdir, private, reader, regular
from gfctl.adapters import installed_identity
from gfctl.core.lab import Blocked

STORAGE = Path("/etc/gfctl-v2/offsite-lab.json")
CA = Path("/etc/gfctl-v2/offsite-ca.pem")
APPEND = Path("/etc/gfctl-v2/offsite-append.secret")
PASSWORD = Path("/etc/gfctl-v2/offsite-key.secret")
FIELDS = frozenset(("run_id", "host_id", "vm_uuid", "source_disk_uuid", "storage_vm_uuid", "storage_disk_uuid",
                    "repository_id", "ca_sha256", "network_id", "append_only"))
IP = "192.0.2.13"


def enrolled_identity(root, m, c, profile, witness):
    require(m == installed_identity.expected_marker(profile) and type(witness) is dict and set(witness) == FIELDS and witness == c.get("offsite")
            and c.get("kind") == "gfctl-disposable-vm" and c.get("block_external_egress") is True
            and c.get("independent_console") is True and c.get("delivery_sinks") == "loopback-only"
            and m.get("host_id") in ("lab-a", "lab-b") and m["host_id"] == c.get("host")
            == profile.get("host_id") == witness.get("host_id") and profile.get("root") == str(root)
            and matches(HEX32, m.get("instance")) and m["instance"] == profile.get("instance")
            and profile.get("operator_console") is True and profile.get("isolated") is True and profile.get("v1_disabled") is True,
            "no independent offline storage and console enrollment for this lab")
    require(witness["append_only"] is True and matches(HEX32, witness["run_id"])
            and witness["run_id"] == c.get("run") == profile.get("run_id")
            and matches(UUID, witness["vm_uuid"]) and witness["vm_uuid"] == c.get("uuid") == profile.get("vm_uuid")
            and all(matches(UUID, witness[k]) for k in ("source_disk_uuid", "storage_vm_uuid", "storage_disk_uuid"))
            and witness["vm_uuid"] != witness["storage_vm_uuid"] and witness["source_disk_uuid"] != witness["storage_disk_uuid"]
            and matches(HEX64, witness["ca_sha256"]) and matches(HEX64, witness["repository_id"])
            and witness["network_id"] == "gfctl-final-"+witness["run_id"][:8],
            "storage is not separate, immutable, append-only and bound to this run")
    return witness


def route_check(host, *, source_address=True):
    """Admit only a direct TEST-NET-1 route with this guest's assigned IP; no default path."""
    import fcntl
    import struct
    routes = [s.split() for s in Path("/proc/net/route").read_text().splitlines()[1:] if s.strip()]
    require(bool(routes) and all(len(r) >= 8 for r in routes), "cannot establish lab routing")
    usable = [r for r in routes if int(r[3], 16) & 1]
    require(not any(r[1] == "00000000" and r[7] == "00000000" for r in usable), "default route blocks lab Restic")
    # /proc/net/route is little endian; the only storage peer is 192.0.2.13, not a DNS name.
    subnet = [r for r in usable if r[1:3] == ["000200C0", "00000000"] and r[7] == "00FFFFFF"]
    require(len(subnet) == 1 and re.fullmatch(r"[a-zA-Z0-9._-]{1,15}", subnet[0][0]),
            "missing or ambiguous private storage network")
    require(not any(int(r[8], 16)&1 and r[0] == "0"*32 and r[1]=="00"
                    for r in (s.split() for s in Path("/proc/net/ipv6_route").read_text().splitlines())),
            "IPv6 default route blocks lab Restic")
    if not source_address:
        # The AF_UNIX-only GF service performs all route-table checks. The enrolled TLS
        # relay must independently verify this NIC's source IP before opening ANY IPv4 socket to storage.
        require(host in {"lab-a","lab-b"}, "unknown source role")
        return
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as control:
        addr = fcntl.ioctl(control, 0x8915, struct.pack("256s", subnet[0][0].encode("ascii")))[20:24]
    require(socket.inet_ntoa(addr) == {"lab-a": "192.0.2.11", "lab-b": "192.0.2.12"}[host],
            "wrong source address for independent lab storage")


def fixed_file(path, *, secret=False):
    for p in path.parents:
        info = p.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022, "untrusted config directory")
    info = regular(path)
    require(info.st_uid == 0 and info.st_size <= 8192 and not info.st_mode & 0o022, "untrusted lab storage credential")
    if secret:
        require(stat.S_IMODE(info.st_mode) in (0o440, 0o640)
                and info.st_gid in {os.getegid(), *os.getgroups()}, "credential not scoped to the lab service")
    return path


def installed_binary():
    from gfctl.adapters.restic_pins import platform_pin
    _, pin, name = platform_pin()
    require(sys.platform == "linux" and os.geteuid() != 0 and name == "restic-test",
            "installed offsite requires an unprivileged Linux service")
    binary = Path("/usr/libexec/gfctl-lab/restic-test")
    try:
        for directory in binary.parents:
            info=directory.lstat()
            require(info.st_uid == 0 and stat.S_ISDIR(info.st_mode) and not info.st_mode & 0o022,
                    "untrusted installed restic package directory")
        info=regular(binary)
        require(info.st_uid == 0 and stat.S_IMODE(info.st_mode) in (0o555,0o550,0o755,0o750) and os.access(binary,os.X_OK)
                and digest_file(binary)[1] == pin, "unqualified immutable Linux Restic")
        return binary, pin
    except (OSError,ValueError) as exc:
        raise Blocked("no separately staged Linux Restic for installed lab transport") from exc


def enrollment(root):
    require(sys.platform == "linux" and os.geteuid() != 0 and root.parent == Path("/var/lib/gfctl-lab"),
            "independent transport is installed-lab-only")
    try:
        m, console, profile = installed_identity.identity(root), trusted_json(CONSOLE), trusted_json(PROFILE)
        witness = enrolled_identity(root, m, console, profile, trusted_json(STORAGE))
        require(profile.get("machine_id") == Path("/etc/machine-id").read_text().strip(), "wrong machine")
        route_check(m["host_id"], source_address=False)
        from gfctl.adapters.offsite_relay import endpoint
        endpoint()
        require(digest_file(fixed_file(CA))[1] == witness["ca_sha256"], "lab CA is not independently pinned")
        fixed_file(APPEND, secret=True); fixed_file(PASSWORD, secret=True)
        return witness
    except (OSError, ValueError, KeyError) as exc:
        raise Blocked("independent lab storage not enrolled or unavailable") from exc


class IndependentRepository(LocalRepository):
    def __init__(self, root, lab, binary, pin, witness):
        self.root, self.lab, self.binary, self.witness = root, private(lab, True), binary, witness
        require(digest_file(binary)[1] == pin, "unqualified lab Restic")
        self.pin = pin
        def child(name):
            path = self.lab / name
            return private(path, True) if os.path.lexists(path) else mkdir(self.lab, name)
        self.evidence = child("receipts")
        for name in ("cache", "temp", "fake-home", "restores"):
            child(name)

    def _identity(self):
        actual = json.loads(self._exec(["cat", "config"]))
        require(actual.get("version") == 2 and actual.get("id") == self.witness["repository_id"],
                "controller repository does not match independent enrollment")
        return actual["id"]

    def _exec(self, args, *, cwd=None):
        require(enrollment(self.root) == self.witness and digest_file(self.binary)[1] == self.pin,
                "independent transport or exact executable changed")
        # No init, forget or prune from an app VM. Rest-server must additionally ENFORCE --append-only.
        require(args and args[0] in ("cat", "snapshots", "backup", "check", "dump", "ls", "restore"),
                "no deletion or administrative operation on this channel")
        with reader(fixed_file(APPEND, secret=True)) as stream:
            secret = stream.read(1025).rstrip(b"\r\n")
        require(16 <= len(secret) <= 1024 and all(33 <= c <= 126 for c in secret), "invalid private lab credential")
        user = "gfctl-append-"+self.witness["run_id"]
        from gfctl.adapters.offsite_relay import endpoint
        # Plain HTTP exists only on a runner-only local Unix socket. The independently enrolled
        # unprivileged relay checks the pinned CA and IP SAN before sending any bytes off-host.
        cmd = [str(self.binary), "--repo", f"rest:http+unix://{endpoint()}:/{user}/",
               "--password-file", str(PASSWORD), "--cache-dir", str(self.lab/"cache"), *args]
        env = {"LANG": "C", "TZ": "UTC", "GOMAXPROCS": "2", "HOME": str(self.lab/"fake-home"),
               "TMPDIR": str(self.lab/"temp"), "RESTIC_REST_USERNAME": user, "RESTIC_REST_PASSWORD": secret.decode("ascii")}
        p = subprocess.run(cmd, cwd=cwd or self.lab, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                           timeout=300, check=False, shell=False)
        require(not p.returncode, "lab storage operation failed; no completion or verification inferred")
        return p.stdout.decode("utf-8")

    def check_selected(self, selection):
        from gfctl.core.backup_fs import pairs
        self._identity()
        sid, pin = selection["snapshot"], selection["manifest"]
        require(sid in self.snapshot_ids(), "selected immutable recovery snapshot absent")
        self._exec(["check", "--read-data"])
        raw = self._exec(["dump", sid, "/manifest.json"]).encode("utf-8")
        require(len(raw) <= 8 << 20 and hashlib.sha256(raw).hexdigest() == pin, "independently selected manifest differs")
        doc = json.loads(raw, object_pairs_hook=pairs)
        require(doc.get("kind") == "BackupManifest" and doc.get("schema_version") == 2 and
                doc.get("backup_id") == selection["backup_id"] and doc.get("captured_at") == selection["captured_at"]
                and doc.get("backup_type") == selection["backup_type"] and doc.get("restore_evidence") == []
                and doc.get("compatibility", {}).get("release") == selection["release"]
                and doc["compatibility"].get("image_digest") == selection["image_digest"],
                "offsite manifest identity does not match the independent storage ticket")
        listing = self._exec(["ls", "--json", sid])
        remote_inventory(listing, doc, len(raw), sid)
        return doc

    def pruner(self):
        raise Blocked("append-only app host; retention belongs solely to the independent storage operator")

SELECTION = Path("/etc/gfctl-v2/offsite-recovery.json")
SELECTION_FIELDS = frozenset(("format", "run_id", "recovery_host", "recovery_vm_uuid", "storage_vm_uuid",
                    "storage_disk_uuid", "repository_id", "source_host", "source_vm_uuid", "source_disk_uuid",
                    "source_instance", "backup_id", "snapshot", "manifest", "release", "image_digest", "captured_at", "backup_type"))


def ticket(doc, console, peer):
    from gfctl.adapters.installed_volume import SHA, SHA1
    require(type(doc) is dict and set(doc) == SELECTION_FIELDS and doc == console.get("restore_selection")
            and type(doc["format"]) is int and doc["format"] == 1
            and doc["recovery_host"] == peer["host_id"] and doc["recovery_vm_uuid"] == peer["vm_uuid"]
            and all(doc[k] == peer[k] for k in ("run_id", "repository_id", "storage_vm_uuid", "storage_disk_uuid")),
            "a separately supplied storage/console restore selection for this host is mandatory")
    require(doc["source_host"] in ("lab-a", "lab-b") and matches(UUID, doc["source_vm_uuid"])
            and matches(UUID, doc["source_disk_uuid"]) and doc["source_disk_uuid"] != doc["storage_disk_uuid"]
            and doc["source_vm_uuid"] != doc["storage_vm_uuid"]
            and ((doc["recovery_host"] == doc["source_host"]) == (doc["source_vm_uuid"] == doc["recovery_vm_uuid"]))
            and matches(HEX32, doc["source_instance"]) and isinstance(doc["backup_id"], str)
            and re.fullmatch(r"gf-[a-f0-9]{32}", doc["backup_id"]) and matches(HEX64, doc["snapshot"])
            and matches(HEX64, doc["manifest"]) and matches(SHA, doc["image_digest"]) and matches(SHA1, doc["release"])
            and doc["backup_type"] in ("pre-release", "regular-dr", "full-dr"), "unknown recovery source point")
    t=datetime.fromisoformat(doc["captured_at"].replace("Z","+00:00"))
    require(t.tzinfo is not None and t <= datetime.now(timezone.utc), "unknown or future capture time")
    return doc


def read_ticket(root):
    peer=enrollment(root)
    try:
        return ticket(trusted_json(SELECTION), trusted_json(CONSOLE), peer)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise Blocked("no separately enrolled storage recovery point") from exc


def remote_inventory(text, doc, manifest_size, sid):
    """Check the exact native Linux file set and private modes BEFORE extracting the archive."""
    from gfctl.core.backup import DB, GIF, MANIFEST, MEDIA, MAX_MEDIA
    wanted = {"/"+MANIFEST: ("file", manifest_size), "/"+MEDIA: ("dir", 0)}
    files=doc["files"]
    require(isinstance(files,list) and 1 <= len(files) <= 100000, "unsupported recovery file count")
    for e in files:
        name=e["name"]
        require(name == DB or isinstance(name,str) and name.startswith(MEDIA+"/") and GIF.fullmatch(name[len(MEDIA)+1:]),
                "unknown recovery member")
        require("/"+name not in wanted and e.get("mode")=="0600" and type(e["size"]) is int
                and 0 < e["size"] <= (16<<30 if name==DB else MAX_MEDIA) and matches(HEX64,e.get("sha256")),
                "unknown or duplicated recovery member")
        wanted["/"+name]=("file",e["size"])
    require("/"+DB in wanted and len(text)<=64<<20, "missing DB or excessive inventory")
    rows=[json.loads(line) for line in text.splitlines() if line.strip()]
    require(len(rows)==len(wanted)+1 and rows[0].get("struct_type")=="snapshot" and rows[0].get("id")==sid
            and rows[0].get("tags")==[doc["backup_id"]], "ambiguous or foreign offsite snapshot")
    seen=set()
    for entry in rows[1:]:
        path,typ=entry.get("path"),entry.get("type")
        require(entry.get("struct_type")=="node" and path in wanted and path not in seen and
                (typ,entry.get("size",0))==wanted[path] and entry.get("name")==path.rsplit("/",1)[1]
                and entry.get("permissions")==("drwx------" if typ=="dir" else "-rw-------")
                and not entry.get("linktarget"),"foreign, linked, non-private or duplicate archive entry")
        seen.add(path)
    require(set(wanted) == seen, "incomplete restore inventory")
