"""Fixed, local, metadata-only usage for the existing-v1 host. This reader cannot authorize cleanup."""
from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import stat
import time

from gfctl.core.lab import Blocked
from gfctl.core.storage_objects import mount_id
from gfctl.core.storage_scan import devkey


# Stay off autofs, FUSE, network storage and pseudo filesystems. In particular never traverse Restic/BX11.
LOCAL = {b"ext2", b"ext3", b"ext4", b"xfs", b"btrfs", b"zfs", b"f2fs", b"tmpfs", b"overlay"}
FLAGS = getattr(os, "O_PATH", 0) | os.O_CLOEXEC | os.O_NOFOLLOW
GROUPS = (
    ("sqlite", "data", ("SQLite.db",), False),
    ("sidecars", "data", ("SQLite.db-wal", "SQLite.db-shm", "SQLite.db-journal"), True),
    ("media", "data", ("communication-gifs",), True),
    ("v1-auto", "data", ("backups",), True),
    ("v1-manual", "data", ("DatabaseCopyManual",), True),
    ("v2-backups", "state", ("managed-local-backups",), True),
    ("v2-restore-checks", "state", ("managed-restore-verification",), True),
    ("journal", "logs", ("journal",), True),
)


def _mounts():
    with open("/proc/self/mountinfo", "rb") as f:
        raw = f.read((1 << 20) + 1)
    if len(raw) > 1 << 20:
        raise Blocked("local mount inventory unavailable")
    return {int(line.split(b" ", 1)[0]) for line in raw.splitlines()
            if line.split(b" - ", 1)[1].split(b" ", 1)[0] in LOCAL}


@contextmanager
def _directory(path, local, expected):
    # Walk each component through a retained descriptor: no symlink or network-mount ancestor.
    if not getattr(os, "O_PATH", 0) or not path.is_absolute() or ".." in path.parts:
        raise Blocked("local metadata descriptors required")
    fd = os.open("/", FLAGS | os.O_DIRECTORY)
    try:
        for component in path.parts[1:]:
            if mount_id(fd) not in local:
                raise Blocked("non-local storage role")
            nxt = os.open(component, FLAGS | os.O_DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = nxt
        st = os.fstat(fd)
        if mount_id(fd) not in local or expected is not None and (st.st_dev, st.st_ino) != expected:
            raise Blocked("unverified storage role")
        yield fd
    finally:
        os.close(fd)


def _row(fd, names, optional, budget):
    # Count allocations of unique visible regular inodes, not file contents or names. A bounded partial
    # view is useful; unknown is never displayed as zero. Inode totals are not reclaimable-byte estimates.
    out = {"coverage": "unknown", "allocated_bytes": None, "logical_bytes": None, "files": None}
    if fd is None or budget["left"] <= 0 or time.monotonic() >= budget["end"]:
        return out
    seen = set()
    known = partial = False
    allocated = logical = count = 0
    boundary = mount_id(fd)

    def visit(parent, name, depth):
        nonlocal known, partial, allocated, logical, count
        if budget["left"] <= 0 or time.monotonic() >= budget["end"]:
            partial = True
            return
        budget["left"] -= 1
        try:
            child = os.open(name, FLAGS, dir_fd=parent)
        except FileNotFoundError:
            if optional and depth == 0:
                known = True
            else:
                partial = True
            return
        except OSError:
            partial = True
            return
        try:
            st = os.fstat(child)
            if mount_id(child) != boundary or not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
                partial = True
                return
            # A tracked file must not turn into a directory tree, or conversely.
            if depth == 0 and stat.S_ISREG(st.st_mode) != name.startswith("SQLite.db"):
                partial = True
                return
            key = st.st_dev, st.st_ino
            if key in seen:
                return
            seen.add(key)
            if stat.S_ISREG(st.st_mode):
                known = True
                allocated += st.st_blocks * 512
                logical += st.st_size
                count += 1
                return
            if depth >= 5:
                partial = True
                return
            # Only directory metadata is opened for reading, never file data or a special file.
            rd = os.open(".", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NOATIME | os.O_CLOEXEC,
                         dir_fd=child)
            try:
                with os.scandir(rd) as entries:
                    for ent in entries:
                        if budget["left"] <= 0 or time.monotonic() >= budget["end"]:
                            partial = True
                            break
                        visit(rd, ent.name, depth + 1)
                known = True
                after = os.fstat(rd)
                partial |= (after.st_mtime_ns, after.st_ctime_ns) != (st.st_mtime_ns, st.st_ctime_ns)
            finally:
                os.close(rd)
        except (OSError, Blocked):
            partial = True
        finally:
            os.close(child)

    before = os.fstat(fd)
    for name in names:
        visit(fd, name, 0)
    after = os.fstat(fd)
    partial |= (after.st_mtime_ns, after.st_ctime_ns) != (before.st_mtime_ns, before.st_ctime_ns)
    if known:
        out.update(coverage="partial" if partial else "complete", allocated_bytes=allocated,
                   logical_bytes=logical, files=count)
    return out


def _collect(roots, *, entries=2400, seconds=2):
    devices = {}
    local = _mounts()
    budget = {"left": entries, "end": time.monotonic() + seconds}
    with ExitStack() as stack:
        fds = {}
        for role, (path, expected) in roots.items():
            try:
                fd = stack.enter_context(_directory(path, local, expected))
                v = os.fstatvfs(fd)
                dev = devkey(os.fstat(fd).st_dev)
                if v.f_frsize <= 0 or not 0 <= v.f_bavail <= v.f_bfree <= v.f_blocks:
                    continue
                fds[role] = fd
                row = devices.setdefault(dev, {"id": dev, "roles": [], "capacity_bytes": v.f_blocks*v.f_frsize,
                    "available_bytes": v.f_bavail*v.f_frsize, "used_bytes": (v.f_blocks-v.f_bfree)*v.f_frsize})
                row["roles"].append(role)
            except (OSError, Blocked):
                continue
        rows = {k: _row(fds.get(role), names, optional, budget) for k, role, names, optional in GROUPS}
    return {"kind": "gfctl-v2-single-host-protected-usage/1", "sampled_utc": int(time.time()),
            "filesystems": list(devices.values()), "unavailable_roles": sorted(set(roots)-set(fds)),
            "categories": rows, "sampled_entries": entries-budget["left"], "entry_limit": entries}


def collect(volume, state):
    identity = volume.identity
    return _collect({"system": (Path("/"), None), "data": (volume.path, (identity["mount_device"], identity["mount_inode"])),
                     "docker": (Path("/var/lib/docker"), None), "state": (state, None), "logs": (Path("/var/log"), None)})
