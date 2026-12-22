"""Observe a separately enrolled Linux host. This adapter cannot operate it."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import stat
import subprocess
import sys
import time

from gfctl.adapters import postboot_sources as postboot
from gfctl.adapters import single_host_observation as workload
from gfctl.adapters.installed_identity import boot_id, trusted_file
from gfctl.adapters.monitor_sources import host_signals, reading
from gfctl.contracts import production_observation as contract
from gfctl.core import guard_telemetry as guard
from gfctl.core.lab import Blocked
from gfctl.monitor_signals import sample, utc

REGISTRY = Path("/etc/gfctl-v2/production-observer")
MACHINE_ID = Path("/etc/machine-id")
SSH_KEYGEN = "/usr/bin/ssh-keygen"
LAB_MARKERS = (Path("/etc/gfctl-v2/disposable-lab.json"), Path("/etc/gfctl-disposable.json"))
FILES = {"admission.json": contract.MAX_DOCUMENT, "admission.json.sig": 2048, "authority": 512}
UNITS = ("docker.service", "containerd.service", "ssh.socket", "ssh.service",
         "gf3-guard.timer", "gf3-guard.service")
FIELDS = (
    "kernel_active", "kernel_installed_count", "kernel_installed", "reboot_required",
    "systemd_state", "systemd_failed_count", "systemd_failed_units",
    "docker_state", "docker_boot", "containerd_state", "containerd_boot",
    "ssh_socket_state", "ssh_socket_boot", "ssh_service_state", "ssh_service_boot",
    "guard_timer_state", "guard_timer_boot", "guard_service_state", "guard_cycle",
    "guard_last_trigger_at", "guard_next_at", "guard_last_completed_at",
    "cpu_percent", "host_uptime_s", "ram_total_bytes", "ram_available_bytes", "ram_used_percent",
    "swap_total_bytes", "swap_used_bytes", "disk_free_percent", "disk_available_bytes",
    "inode_free_percent", "inode_available_count", "net_rx_bps", "net_tx_bps",
)


def _require(ok, reason):
    if not ok:
        raise Blocked(reason)


def _not_lab():
    for path in LAB_MARKERS:
        try:
            path.lstat()  # Even a dangling marker is a refusal, never a fallback to production.
        except FileNotFoundError:
            continue
        raise Blocked("a disposable identity cannot use production observation")


def _stamp(info):
    return (info.st_dev, info.st_ino, info.st_uid, info.st_gid, info.st_mode, info.st_nlink,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns)


@contextmanager
def _records():
    """Open fixed root-owned inodes read-only; pass the verified open FDs to OpenSSH."""
    with ExitStack() as stack:
        dflags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        parent = None
        for segment in REGISTRY.parts:
            nxt = os.open(segment, dflags, dir_fd=parent)
            stack.callback(os.close, nxt)
            info = os.fstat(nxt)
            _require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022,
                     "untrusted production observation directory")
            parent = nxt
        records = {}
        for name, limit in FILES.items():
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=parent)
            stream = stack.enter_context(os.fdopen(fd, "rb"))
            st = os.fstat(fd)
            _require(stat.S_ISREG(st.st_mode) and st.st_uid == 0 and st.st_nlink == 1
                     and not st.st_mode & 0o022 and 0 < st.st_size <= limit,
                     "untrusted production observation record")
            value = stream.read(limit + 1)
            _require(len(value) == st.st_size and _stamp(os.fstat(fd)) == _stamp(st),
                     "production observation record changed while reading")
            stream.seek(0)
            records[name] = (fd, value, _stamp(st))
        yield records


def _signature_command(binary: str, authority: str, signature: str) -> list[str]:
    return [binary, "-Y", "verify", "-I", contract.PRINCIPAL, "-n", contract.NAMESPACE,
            "-f", authority, "-s", signature]


def _verify(records):
    key, pinned, _ = records["authority"]
    sig, _, _ = records["admission.json.sig"]
    _require(contract.authority_line(pinned), "no independently pinned production observation authority")
    result = subprocess.run(
        _signature_command(SSH_KEYGEN, f"/proc/self/fd/{key}", f"/proc/self/fd/{sig}"),
        input=records["admission.json"][1], pass_fds=(key, sig), stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, env={"LC_ALL": "C", "PATH": "/usr/bin:/bin", "HOME": "/nonexistent"},
        cwd="/", timeout=2, check=False,
    )
    _require(result.returncode == 0, "production observation signature not verified")


def _current_machine():
    return contract.machine_binding(trusted_file(MACHINE_ID, limit=64))


def _system(now, mono):
    data = postboot.state_signals(now)
    try:
        text = postboot.run(
            [*postboot.CTL, "show", "--all", "-p", "Id", "-p", "LoadState", "-p", "ActiveState",
             "-p", "SubState", "-p", "UnitFileState", "-p", "Result", "--", *UNITS],
            limit=8192, codes=(0, 1, 4))
        units = postboot.unit_fields(text)
        if not units.keys() <= set(UNITS):
            raise Blocked("foreign unit in production observation")
    except postboot.FAIL:
        return data
    data.update(postboot.unit_signals(units, now))
    timer = units.get("gf3-guard.timer", {})
    service = units.get("gf3-guard.service", {})
    if timer or service:
        schedule = execution = None
        try:
            if timer.get("LoadState") == "loaded":
                schedule = postboot.guard_schedule()
            if service.get("LoadState") == "loaded":
                value = postboot.guard_execution()
                if len(value) == 2:
                    execution = value
        except postboot.FAIL:
            pass
        now_us = round(mono * 1e6)
        cycle = guard.assess(timer, service, now_us=now_us, schedule=schedule, execution=execution)
        # No journal/success witness is available in this scope. A guessed overdue
        # scan is not an observed failure; a timer/exit zero is never proof of completion.
        data["guard_cycle"] = reading("unverified" if cycle in ("missed", "completed") else cycle, now)
        if schedule and timer.get("ActiveState") == "active":
            _, due, trigger, _, _ = schedule
            if 0 < trigger <= now_us:
                data["guard_last_trigger_at"] = reading(utc(now + trigger / 1e6 - mono), now)
            if now_us <= due <= now_us + 86400 * 10**6:
                data["guard_next_at"] = reading(utc(now + due / 1e6 - mono), now)
    return data


def _capture():
    now, mono = time.time(), time.monotonic()
    evidence = {**postboot.kernel_signals(now), **postboot.reboot_signals(now), **_system(now, mono)}
    # Two short observations, never read/write a sampler cache or DB. Filesystem
    # measurements describe / only, not the GF3 data volume or a remote store.
    _, previous = host_signals(Path("/"), time.time(), {})
    time.sleep(.15)
    host, _ = host_signals(Path("/"), time.time(), previous)
    return {**evidence, **host}


def observe():
    """Return one partial live observation only with a current production read grant."""
    if sys.platform != "linux" or not 0 < os.geteuid() == os.getuid():
        raise Blocked("production observation requires an enrolled unprivileged Linux reader")
    uid = os.geteuid()
    try:
        _not_lab()
        with _records() as records:
            _verify(records)
            raw = records["admission.json"][1]
            machine, boot = _current_machine(), boot_id()
            wall, mono = time.time(), time.monotonic()
            grant = contract.admission(raw, now=int(wall), uid=uid, machine=machine)
            evidence = _capture()
            same_host = workload.read(now=time.time(), machine=machine, boot=boot)
            with _records() as current:
                _require(all(records[name][1:] == current[name][1:] for name in FILES),
                         "production observation admission changed")
        _not_lab()
        _require(boot_id() == boot and _current_machine() == machine, "local observation identity changed")
        now = time.time()
        elapsed = time.monotonic() - mono
        _require(0 <= elapsed <= 15 and abs((now - wall) - elapsed) <= 2,
                 "local observation clock changed")
        contract.admission(raw, now=int(now), uid=uid, machine=machine)
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError) as exc:
        raise Blocked("no current independently signed production observation admission") from exc
    signals = {name: sample(name, evidence.get(name), now) for name in FIELDS}
    for name,record in same_host.items():
        fresh=sample(name,record,now)
        # Never mask a valid direct reading with a missing or stale optional source.
        if fresh["quality"]=="fresh" or name not in signals:
            signals[name]=fresh
    unverified = ["GF3 release identity and actual restore",
                  "offsite storage and integrity"]
    for names, label in ((("app_state","nginx_container_state"), "GF3 and Nginx containers"),
                         (("https_reachable","gf3_db_health"), "HTTPS and SQLite health"),
                         (("auto_backup_inventory",), "automatic backup metadata"),
                         (("guard_last_completed_at",), "Guard completion and feeds")):
        if not all(signals.get(n,{}).get("quality")=="fresh" for n in names):
            unverified.append(label)
    return {
        "schema_version": 2, "kind": "ProductionObservation", "environment": "production",
        "scope": contract.SCOPE, "host_id": grant["host_id"], "timestamp": utc(now),
        "state": "partial", "mutation_authorized": False,
        "signals": signals, "unverified": unverified,
    }
