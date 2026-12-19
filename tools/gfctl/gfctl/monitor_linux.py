"""Opt-in real kernel counters ONLY after installed disposable-Linux identity verification.

No network probes, container sockets, shell or host/credential discovery. CLI/TUI
rendering never enters this module. The portable Windows tests feed fake procfiles.
"""
from pathlib import Path
import os
import re
import time

from .core.lab import atomic_json
from .monitor_drift import small_json
from .monitor_proc import proc_evidence
from .monitor_signals import SPECS, utc
from .monitor_store import fixture_evidence, sample_lab


def _lines(path, match, *, many=False):
    """Bound even pseudo-files whose st_size is zero. Retain only selected records."""
    found = []
    try:
        with path.open("rb") as f:
            data = f.read(262145)
        if len(data) > 262144:
            return ""
        for row in data.decode("ascii").splitlines():
            if len(row) <= 8192 and match(row):
                found.append(row)
                if not many:
                    break
    except (OSError, UnicodeError):
        return ""
    return "\n".join(found)


def raw_capture(proc, mount, selected, now, keys, *, statvfs):
    """Capture only due fields. This internal parser also accepts a synthetic proc tree in tests."""
    proc = Path(proc)
    d, nic = selected.get("device"), selected.get("interface")
    if type(d) is not str or not re.fullmatch(r"[a-zA-Z0-9._-]{1,32}", d):
        d = None
    if type(nic) is not str or not re.fullmatch(r"[a-zA-Z0-9._-]{1,32}", nic):
        nic = None
    keys = set(keys)
    b = {"observed_at":utc(now)}
    if "cpu_percent" in keys:
        b["stat"] = _lines(proc/"stat", lambda x:x.startswith("cpu "))
    if "ram_used_percent" in keys:
        b["meminfo"] = _lines(proc/"meminfo", lambda x:x.startswith(("MemTotal:","MemAvailable:")), many=True)
    if "host_uptime_s" in keys:
        b["uptime"] = _lines(proc/"uptime", bool)
    if "ram_pressure_percent" in keys:
        b["memory_pressure"] = _lines(proc/"pressure"/"memory", lambda x:x.startswith("some "))
    if d and keys & {"io_read_bps","io_write_bps"}:
        b["diskstats"] = _lines(proc/"diskstats", lambda x:len(x.split()) >= 3 and x.split()[2]==d)
    if nic and keys & {"net_rx_bps","net_tx_bps"}:
        b["net_dev"] = _lines(proc/"net"/"dev", lambda x:x.partition(":")[0].strip()==nic)
    if any(SPECS[k].live for k in keys):
        b["boot_id"] = _lines(proc/"sys"/"kernel"/"random"/"boot_id", lambda x:bool(re.fullmatch(r"[0-9a-f-]{36}", x)))
    if keys & {"disk_free_percent", "inode_free_percent"}:
        try:
            s = statvfs(mount)
            b.update(blocks=s.f_blocks,bavail=s.f_bavail,files=s.f_files,favail=s.f_favail)
        except OSError:
            pass
    return b


def linux_tick(*, live=False, now=None):
    """Only callable on a provisioned disposable VM; installed registry is not in this checkout."""
    from .adapters.installed_identity import guest, identity
    root = Path(guest()["root"])
    identity(root)
    now = time.time() if now is None else now
    def get(name):
        try:
            return small_json(root/name)
        except (OSError, ValueError):
            return {}

    def producer(keys, instant):
        result = fixture_evidence(root, keys, instant)
        configured = get("monitor-targets.json")  # Only short allowlisted names; never store extras.
        selected = {k:v if isinstance(v,str) and re.fullmatch(r"[a-zA-Z0-9._-]{1,32}",v) else None
                    for k,v in (("device",configured.get("device")),("interface",configured.get("interface")))}
        raw = raw_capture(Path("/proc"), root, selected, instant, keys, statvfs=os.statvfs)
        previous = get("monitor-linux-previous.json")
        # A changed device/interface is a new series: never subtract old counters across it.
        if previous.get("selection") != selected:
            previous = {}
        doc = {"device":selected.get("device"), "interface":selected.get("interface"),
               "current":raw,"previous":previous.get("current")}
        normalized = proc_evidence(doc, instant)
        for k in keys:
            if SPECS[k].source.startswith(("proc.", "filesystem.")):
                result[k] = normalized.get(k)  # Do not let a fixture replace missing real counters.
        if any(SPECS[k].live for k in keys):
            atomic_json(root/"monitor-linux-previous.json",{
                "selection":{"device":selected.get("device"), "interface":selected.get("interface")}, "current":raw})
        return result

    # Cross-session transaction ensures only one raw collection per due interval.
    return root, sample_lab(root, live=live, now=now, producer=producer)
