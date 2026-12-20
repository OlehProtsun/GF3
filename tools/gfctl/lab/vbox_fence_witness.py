"""Read-only, point-in-time VirtualBox probe for a synthetic, powered-off diagnostic fixture.

Not a fence provider, credential, independent stage signer or migration executable.
Never enumerates hosts, starts a guest, or accepts a command, disk path or production VM.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import subprocess
import sys
import threading

UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
NAME = re.compile(r"gf3ev-witness-[a-f0-9]{8}")
VBOX = Path(r"C:\Program Files\Oracle\VirtualBox\VBoxManage.exe")
MAX_BYTES = 128 * 1024


class Unknown(ValueError):
    """Observation cannot be classified safely."""


def pairs(items):
    if len(items) != len(dict(items)):
        raise Unknown("duplicate observation field")
    return dict(items)


def decode_enrollment(raw, name):
    e = json.loads(raw, object_pairs_hook=pairs)
    keys = {"kind", "vm_name", "vm_uuid", "medium_uuid", "vbox_sha256"}
    if (not isinstance(e, dict) or set(e) != keys or e["kind"] != "gfctl-disposable-observation-v1"
        or not NAME.fullmatch(name) or e["vm_name"] != name
        or not all(isinstance(e[k], str) and UUID.fullmatch(e[k]) for k in ("vm_uuid", "medium_uuid"))
        or e["vm_uuid"] == e["medium_uuid"]
        or not isinstance(e["vbox_sha256"], str) or not re.fullmatch(r"[a-f0-9]{64}", e["vbox_sha256"])):
        raise Unknown("not an enrolled synthetic witness fixture")
    return e


def path_match(value, expected):
    return isinstance(value, str) and PureWindowsPath(value) == PureWindowsPath(expected)


def machine_state(raw, e, vm_dir):
    fields = {}
    keep = {"UUID", "name", "hardwareuuid", "CfgFile", "VMState", "autostart-enabled",
            "storagecontrollerportcount0", "storagecontrollertype0",
            "GF3Witness-0-0", "GF3Witness-ImageUUID-0-0"}
    for line in raw.decode("utf-8").splitlines():
        m = re.fullmatch(r'(?:"([^"]+)"|([A-Za-z0-9_-]+))=(.*)', line)
        if not m:
            continue
        key = m[1] or m[2]
        if key not in keep and not re.fullmatch(r"(?:nic|storagecontrollername)\d+", key):
            continue
        if key in fields:
            raise Unknown("duplicate selected VirtualBox field")
        fields[key] = json.loads(m[3])
    name = e["vm_name"]
    if (fields.get("name") != name or fields.get("UUID") != e["vm_uuid"]
        or fields.get("hardwareuuid") != e["vm_uuid"]
        or not path_match(fields.get("CfgFile"), vm_dir / (name + ".vbox"))
        or fields.get("VMState") != "poweroff" or fields.get("autostart-enabled") != "off"
        or {k: v for k, v in fields.items() if k.startswith("nic")} != {"nic"+str(i):"none" for i in range(1,9)}
        or {k:v for k,v in fields.items() if k.startswith("storagecontrollername")} != {"storagecontrollername0":"GF3Witness"}
        or fields.get("storagecontrollerportcount0") != "1" or fields.get("storagecontrollertype0") != "IntelAhci"):
        raise Unknown("VM identity, isolated topology or powered-off state not observed")
    slot, disk_id = fields.get("GF3Witness-0-0"), fields.get("GF3Witness-ImageUUID-0-0")
    if path_match(slot, vm_dir / "witness.vdi") and disk_id == e["medium_uuid"]:
        return "attached"
    # VirtualBox must affirmatively report the one enrolled storage slot is empty.
    if slot == "none" and disk_id is None:
        return "slot-reported-empty"
    raise Unknown("enrolled slot is unknown or inconsistent")


def medium_state(raw, e, vm_dir, slot):
    fields = {}
    for line in raw.decode("utf-8").splitlines():
        key, sep, value = line.partition(":")
        if sep and key in {"UUID", "Parent UUID", "State", "Type", "Location", "Storage format", "In use by VMs"}:
            if key in fields:
                raise Unknown("duplicate medium metadata")
            fields[key] = value.strip()
    if (fields.get("UUID") != e["medium_uuid"] or fields.get("Parent UUID") != "base"
        or fields.get("Type") != "normal (base)" or fields.get("State") != "created"
        or fields.get("Storage format") != "VDI" or not path_match(fields.get("Location"), vm_dir / "witness.vdi")):
        raise Unknown("enrolled synthetic VDI identity or expected status not observed")
    use = fields.get("In use by VMs")
    if slot == "attached" and use == e["vm_name"] + " (UUID: " + e["vm_uuid"] + ")":
        return "fixture-reference-present"
    if slot == "slot-reported-empty" and use in (None, "<none>"):
        return "no-reference-reported"
    raise Unknown("slot and medium observations do not agree")


def regular_path(p):
    for x in (p, *p.parents):
        st = x.lstat()
        if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
            raise Unknown("redirected observation path")
    st = p.stat()
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise Unknown("not a single regular fixture file")


def read_info(*args):
    # Only called with the two fixed queries below. Bound both elapsed time and stdout.
    with subprocess.Popen([str(VBOX), *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, shell=False) as proc:
        timer = threading.Timer(12, proc.kill)
        timer.daemon = True
        timer.start()
        try:
            raw = proc.stdout.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES or not raw or proc.wait(timeout=2):
                raise Unknown("bounded VirtualBox query did not complete")
            return raw
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()


def fingerprint(raw):
    return hashlib.sha256(raw).hexdigest()


def observe(name):
    if sys.platform != "win32" or not NAME.fullmatch(name):
        raise Unknown("this observer is restricted to Windows disposable witness fixtures")
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    if not local.is_absolute() or str(local).startswith("\\\\"):
        raise Unknown("local fixture folder unavailable")
    vm_dir = local / "gfctl-disposable-cutover" / name
    config, disk, enroll = vm_dir / (name+".vbox"), vm_dir / "witness.vdi", vm_dir / "observation-enrollment.json"
    for p in (config, disk, enroll, VBOX):
        regular_path(p)
    with enroll.open("rb") as f:
        blob = f.read(2049)
    if len(blob)>2048:
        raise Unknown("oversized enrollment")
    e = decode_enrollment(blob, name)
    with VBOX.open("rb") as f:
        binary_hash = hashlib.file_digest(f, "sha256").hexdigest()
    if binary_hash != e["vbox_sha256"]:
        raise Unknown("VirtualBox executable hash differs from local enrollment")
    # Use the narrow owned fixture name, not an arbitrary VM UUID, to resolve the
    # machine. Confirm both VM UUID and config directory before the medium query.
    before = read_info("showvminfo", name, "--machinereadable")
    slot = machine_state(before, e, vm_dir)
    medium = read_info("showmediuminfo", "disk", str(disk))
    use = medium_state(medium, e, vm_dir, slot)
    after = read_info("showvminfo", name, "--machinereadable")
    if machine_state(after, e, vm_dir) != slot:
        raise Unknown("fixture changed between observations")
    return {"kind":"gfctl-vbox-fixture-observation-v1", "scope":"point-in-time-observation-only",
            "observed_at":datetime.now(timezone.utc).isoformat(), "vm_uuid":e["vm_uuid"],
            "medium_uuid":e["medium_uuid"], "vbox_sha256":binary_hash, "power":"off", "nic_count":0,
            "autostart_setting":"off", "enrolled_slot":slot, "medium_reference":use,
            "query_sha256":[fingerprint(x) for x in (before, medium, after)],
            "fence_complete":False, "writer_authorized":False, "counts_as_d05":False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", required=True, help="exact enrolled disposable witness name")
    args = parser.parse_args()
    try:
        result = observe(args.fixture)
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        print(json.dumps({"scope":"point-in-time-observation-only", "status":"unknown",
                          "fence_complete":False, "writer_authorized":False, "counts_as_d05":False}))
        return 3
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
