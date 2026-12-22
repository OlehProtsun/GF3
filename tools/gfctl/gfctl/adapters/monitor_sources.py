"""Fixed read-only sources for the enrolled host. No command, address or path comes from clients."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import math
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import time

from gfctl.adapters.installed_identity import trusted_file
from gfctl.core.lab import Blocked, private_path, read_private
from gfctl.monitor_linux import raw_capture
from gfctl.monitor_proc import proc_evidence
from gfctl.monitor_signals import epoch, utc

MID = re.compile(r"[0-9]{14}_[A-Za-z][A-Za-z0-9_]{0,95}")
NAME = re.compile(r"[A-Za-z0-9_.-]{1,32}")


def reading(v, when):
    return {"value": v, "observed_at": utc(when)}


def selected(mount, proc=Path("/proc"), sys=Path("/sys")):
    """One backing block device and one NIC. Never sum overlays, partitions or veths."""
    chosen = {"device": None, "interface": None}
    try:
        dev = mount.stat().st_dev
        data = (sys / "dev" / "block" / f"{os.major(dev)}:{os.minor(dev)}" / "uevent").read_text()
        name = next(line[8:] for line in data.splitlines() if line.startswith("DEVNAME="))
        if NAME.fullmatch(name):
            chosen["device"] = name
    except (OSError, StopIteration, ValueError):
        pass
    try:
        # A sealed VM may have no default route. A single physical/virtual NIC
        # with a device link remains unambiguous; never guess among several.
        lines = (proc / "net/route").read_text().splitlines()[1:]
        defaults = {p[0] for line in lines if len(p := line.split()) >= 8 and
                    p[1] == "00000000" and p[7] == "00000000" and int(p[3], 16) & 1}
        if not defaults:
            defaults = {n.name for n in (sys / "class/net").iterdir() if (n / "device").exists()}
        if len(defaults) == 1:
            nic = next(iter(defaults))
            if NAME.fullmatch(nic):
                chosen["interface"] = nic
    except (OSError, ValueError):
        pass
    return chosen


def host_signals(mount, now, prior, *, proc=Path("/proc"), sys=Path("/sys"), statvfs=None, mono=None, include_io=True):
    if statvfs is None:
        statvfs = os.statvfs
    mono = time.monotonic() if mono is None else mono
    targets = selected(mount, proc, sys) if include_io else {"device": None, "interface": None}
    keys = ("cpu_percent", "ram_used_percent", "host_uptime_s", "ram_pressure_percent",
            "io_read_bps", "io_write_bps", "net_rx_bps", "net_tx_bps", "disk_free_percent", "inode_free_percent")
    raw = raw_capture(proc, mount, targets, now, keys, statvfs=statvfs)
    old = prior.get("raw") if prior.get("selection") == targets else None
    if old and abs((now - prior["wall"]) - (mono - prior["mono"])) > .5:
        old = None
    # Use the monotonic interval for rates, not rounded whole UTC seconds or a wall-clock slew.
    def stamp(t):
        return datetime.fromtimestamp(math.floor(t*1e6)/1e6,timezone.utc).isoformat(timespec="microseconds")
    raw["observed_at"]=stamp(now)
    if old is not None:
        old={**old,"observed_at":stamp(now-(mono-prior["mono"]))}
    s = proc_evidence({**targets, "previous": old, "current": raw}, max(now,epoch(raw["observed_at"])))
    try:
        with (proc / "meminfo").open("rb") as f:
            data = f.read(16385)
        if len(data)>16384:
            raise ValueError("unexpected memory counters")
        data = data.decode("ascii")
        sizes = {k.rstrip(":"): int(n)*1024 for line in data.splitlines() if len(a := line.split()) == 3
                 for k,n,unit in [a] if unit=="kB" and n.isdigit() and k in {"MemTotal:", "MemAvailable:", "SwapTotal:", "SwapFree:"}}
        for name, field in (("ram_total_bytes", "MemTotal"), ("ram_available_bytes", "MemAvailable"),
                            ("swap_total_bytes", "SwapTotal")):
            if field in sizes:
                s[name] = reading(sizes[field], now)
        if "SwapTotal" in sizes and 0 <= sizes.get("SwapFree", -1) <= sizes["SwapTotal"]:
            s["swap_used_bytes"] = reading(sizes["SwapTotal"]-sizes["SwapFree"], now)
    except (ValueError, OSError):
        pass
    try:
        fs = statvfs(mount)
        if fs.f_frsize > 0 and 0 <= fs.f_bavail <= fs.f_blocks:
            s["disk_available_bytes"] = reading(fs.f_frsize * fs.f_bavail, now)
        if fs.f_files > 0 and 0 <= fs.f_favail <= fs.f_files:
            s["inode_available_count"] = reading(fs.f_favail, now)
    except OSError:
        pass
    return s, {"selection":targets, "raw":raw, "wall":now, "mono":mono}


def database_signals(volume, now):
    """Call only for the revalidated read-only installed volume. Never immutable=1 on live WAL."""
    p = volume.path / "SQLite.db"
    mount = volume.path.stat()
    base = p.lstat()
    i = volume.identity
    if ((mount.st_dev,mount.st_ino)!=(i["mount_device"],i["mount_inode"]) or
        (base.st_dev,base.st_ino)!=(i["db_device"],i["db_inode"]) or not stat.S_ISREG(base.st_mode)):
        raise Blocked("workload identity changed")
    result = {"sqlite_bytes": reading(base.st_size, now)}
    try:
        wal = (volume.path / "SQLite.db-wal").lstat()
        if stat.S_ISREG(wal.st_mode) and wal.st_nlink == 1:
            result["sqlite_wal_bytes"] = reading(wal.st_size, now)
    except FileNotFoundError:
        result["sqlite_wal_bytes"] = reading(0, now)  # enrolled directory readable; genuinely absent
    # Worker has read but no write access to DB/sidecars/dir (also ProtectSystem=strict).
    # If SQLite cannot consult the WAL read-only, do NOT retry using immutable or a copy.
    try:
        with closing(sqlite3.connect(p.as_uri()+"?mode=ro", uri=True, timeout=.05)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            deadline = time.monotonic()+.2
            db.set_progress_handler(lambda: int(time.monotonic()>deadline), 1000)
            db.execute("BEGIN")
            row = db.execute("SELECT type FROM main.sqlite_schema WHERE name='__EFMigrationsHistory'").fetchone()
            result["db_connectivity"] = reading("ok", now)
            lock=db.execute("SELECT type FROM main.sqlite_schema WHERE name='__EFMigrationsLock'").fetchone()
            if lock is None:
                result["ef_lock"]=reading("absent",now)
            elif lock==("table",):
                occupied=db.execute('SELECT 1 FROM main."__EFMigrationsLock" LIMIT 1').fetchone()
                result["ef_lock"]=reading("present_owner_unknown" if occupied else "absent",now)
            if row == ("table",):
                names = db.execute('SELECT MigrationId FROM main."__EFMigrationsHistory" ORDER BY MigrationId DESC LIMIT 2049').fetchall()
                if 0 < len(names) <= 2048 and all(type(x[0]) is str and MID.fullmatch(x[0]) for x in names):
                    result["ef_applied_count"] = reading(len(names), now)
                    result["ef_applied_head"] = reading(names[0][0], now)
    except sqlite3.Error:
        pass  # Lack of read access / busy is unknown, not a claim that the GF service is down.
    after = p.lstat()
    if (after.st_dev,after.st_ino)!=(base.st_dev,base.st_ino):
        raise Blocked("database changed during read")
    return result


def cert_signals(now):
    """Expiry of installed public PEM, not a positive observation of TLS from the public Internet."""
    import ssl
    path = Path("/etc/gfctl-v2/lab-tls.crt")
    data = trusted_file(path, limit=65536)
    p = subprocess.run(["/usr/bin/openssl","x509","-noout","-enddate"],input=data,capture_output=True,
                       timeout=2,env={"LC_ALL":"C","PATH":"/usr/bin:/bin"},check=True)
    s = p.stdout.decode("ascii").strip()
    if len(s)>80 or not s.startswith("notAfter="):
        return {}
    return {"tls_remaining_days":reading(round((ssl.cert_time_to_seconds(s[9:])-now)/86400,2),now)}


def backups(root, conf, now):
    """Small sealed manifest metadata only. Never hash copies or start a restore on a view/tick."""
    work = root / "work"
    i = read_private(work/"installed-backups.json", limit=262144)
    if (not isinstance(i,dict) or type(i.get('format')) is not int or i.get('format') not in (1,2) or i.get("host_id")!=conf["host_id"] or i.get("instance")!=conf["instance"] or
        not isinstance(i.get("copies"),dict) or not isinstance(i.get("sources"),dict) or i["copies"].keys()!=i["sources"].keys()):
        return {}
    from gfctl.adapters.backup_catalog import header
    try:cat=header(i)
    except (ValueError,TypeError):return {}
    count=len(i['copies'])+cat['total_archived']
    out={'backup_indexed_count':reading(count,now)}
    chosen=i['copies'].items();pointer=i.get('latest_capture')
    if pointer is not None:
        if type(pointer) is not dict or set(pointer)!={'id','manifest_sha256','captured_at'} or not isinstance(pointer['id'],str) or i['copies'].get(pointer['id'])!=pointer['manifest_sha256']:return out
        chosen=[(pointer['id'],pointer['manifest_sha256'])]
    elif count>64:return out  # No unbounded scan or speculative freshness.
    latest = None
    budget = 1 << 20
    for key,pin in chosen:
        if not re.fullmatch(r"gf-[a-f0-9]{32}", key) or not re.fullmatch(r"[a-f0-9]{64}", str(pin)):
            return out
        p = private_path(work/"installed-vault"/key/"manifest.json")
        size = p.stat().st_size
        if not 0 < size <= min(budget, 131072):
            return out
        budget -= size
        with p.open("rb") as f:
            data=f.read(size+1)
        if len(data)!=size or hashlib.sha256(data).hexdigest()!=pin:
            return out
        m=json.loads(data); src=i["sources"][key]
        if not isinstance(m,dict) or not isinstance(src,dict) or not isinstance(m.get("compatibility"),dict):
            return out
        stamp=epoch(m.get("captured_at"))
        if (m.get("kind")!="BackupManifest" or m.get("backup_id")!=key or stamp is None or stamp>now
            or (pointer is not None and m.get('captured_at')!=pointer['captured_at'])
            or src.get("host_id")!=conf["host_id"] or src.get("instance")!=conf["instance"]
            or m.get("compatibility",{}).get("release")!=src.get("release")
            or m.get("compatibility",{}).get("image_digest")!=src.get("image_digest")):
            return out
        latest=stamp if latest is None else max(latest,stamp)
    # A pointer proves the latest retained object, never all older archived payloads. Indexed count is a different fact.
    if pointer is None or count<=1:out['backup_retained_count']=reading(count,now)
    if latest is not None:
        out["backup_age_s"]=reading(round(now-latest,1),now)
    # This proves retained manifest metadata only, never restore_age or fresh offsite health.
    return out
