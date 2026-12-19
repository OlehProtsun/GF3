"""Normalize two Linux procfs captures offline (no /proc discovery or process enumeration).

Inventory names the ONE target mount, leaf block device and interface. Never sum
partitions with parents or veth/overlay paths. Output contains no device/interface names.
"""
import math
import re

from .monitor_signals import epoch, utc


def _text(payload, key):
    value = payload.get(key)
    if not isinstance(value, str) or len(value) > 32768:
        raise ValueError("invalid proc record")
    return value


def _counters(payload, name, device, interface):
    if name == "cpu":
        parts = _text(payload, "stat").splitlines()[0].split()
        if parts[0] != "cpu" or len(parts) < 5:
            raise ValueError("aggregate cpu missing")
        values = [int(x) for x in parts[1:9]]
        if min(values) < 0:
            raise ValueError("negative counter")
        return (sum(values), values[3] + (values[4] if len(values) > 4 else 0))
    if name == "disk":
        for row in _text(payload, "diskstats").splitlines():
            p = row.split()
            if len(p) >= 10 and p[2] == device:
                return (int(p[5]) * 512, int(p[9]) * 512)
    if name == "net":
        for row in _text(payload, "net_dev").splitlines():
            label, sep, body = row.partition(":")
            if sep and label.strip() == interface:
                fields = body.split()
                return (int(fields[0]), int(fields[8]))
    raise ValueError("selected counter unavailable")


def proc_evidence(document, now):
    """Raw captures are supplied by an authorized fixture producer, never by a UI reload."""
    if not isinstance(document, dict):
        return {}
    a, b = document.get("previous"), document.get("current")
    if not isinstance(b, dict):
        return {}
    seen = epoch(b.get("observed_at"))
    if seen is None or seen > now:
        return {}
    output = {}
    def set_value(key, v):
        if type(v) in (float, int) and math.isfinite(v) and v >= 0:
            output[key] = {"value": round(v, 3), "observed_at": utc(seen)}
    try:
        # Use MemAvailable, not MemFree: reclaimable page cache is not busy RAM.
        mem = {p[0].rstrip(":"): int(p[1]) for row in _text(b, "meminfo").splitlines()
               if len(p := row.split()) == 3 and p[2] == "kB" and p[0] in ("MemTotal:", "MemAvailable:")}
        if 0 <= mem["MemAvailable"] <= mem["MemTotal"] and mem["MemTotal"] > 0:
            set_value("ram_used_percent", (1-mem["MemAvailable"]/mem["MemTotal"])*100)
    except (ValueError, KeyError, IndexError):
        pass
    try:
        row = next(r for r in _text(b, "memory_pressure").splitlines() if r.startswith("some "))
        value = float(next(x.split("=")[1] for x in row.split() if x.startswith("avg10=")))
        if 0 <= value <= 100:
            set_value("ram_pressure_percent", value)
    except (ValueError, IndexError, StopIteration):
        pass
    try:
        set_value("host_uptime_s", float(_text(b, "uptime").split()[0]))
    except (ValueError, IndexError):
        pass
    for target, total, free in (("disk_free_percent", "blocks", "bavail"), ("inode_free_percent", "files", "favail")):
        size, avail = b.get(total), b.get(free)
        if type(size) is int and type(avail) is int and size > 0 and 0 <= avail <= size:
            set_value(target, 100*avail/size)
    if not isinstance(a, dict):
        return output
    first = epoch(a.get("observed_at"))
    if (first is None or not 0 < seen-first <= 10 or not isinstance(b.get("boot_id"), str)
            or not re.fullmatch(r"[a-zA-Z0-9._-]{1,64}", b["boot_id"]) or a.get("boot_id") != b["boot_id"]):
        return output
    for name in ("cpu", "disk", "net"):
        device, interface = document.get("device"), document.get("interface")
        selection = device if name == "disk" else interface
        if name != "cpu" and (not isinstance(selection, str) or not re.fullmatch(r"[a-zA-Z0-9._-]{1,32}", selection)):
            continue
        try:
            old = _counters(a, name, device, interface)
            new = _counters(b, name, device, interface)
            d1, d2 = new[0]-old[0], new[1]-old[1]
            if min(*old, d1, d2) < 0:
                continue
            if name == "cpu":
                if d1 and d2 <= d1:
                    set_value("cpu_percent", 100*(1-d2/d1))
            else:
                k1,k2 = ("io_read_bps","io_write_bps") if name == "disk" else ("net_rx_bps","net_tx_bps")
                set_value(k1,d1/(seen-first))
                set_value(k2,d2/(seen-first))
        except (ValueError, IndexError, OverflowError):
            pass
    return output
