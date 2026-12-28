"""Prepare an authenticated TOOL candidate in the existing immutable slot store."""
import fcntl
import os
import stat

import live_slots as slots
from live_wire import canonical, need, opened, sha
from tool_release import admit_release


STAGING = slots.HOME.with_name("gfctl-v2-live-tool-staging")


def contents(raw, signature, manifest, values, core_signature=None):
    wanted = {name: (value, 0o444) for name, value in values.items()}
    wanted.update({"release.json": (canonical(manifest), 0o444),
                   "release.zip": (raw, 0o444),
                   "release.zip.sig": (signature, 0o444)})
    if core_signature is not None:
        wanted["core.sig"] = (core_signature, 0o444)
    return wanted


def stage_release(raw, signature, *, checkpoint=lambda _label: None, **policy):
    manifest, values = admit_release(raw, signature, **policy)
    digest = sha(raw)
    target = STAGING / ("slot-" + digest)
    wanted = contents(raw, signature, manifest, values, policy.get("core_signature"))
    room = sum(len(body) for body, _ in wanted.values())
    directories = {parent for name in wanted for parent in (target / name).parents
                   if target in parent.parents or parent == target}
    with opened(STAGING, directory=True) as (fd, info):
        need(info.st_gid == 0 and stat.S_IMODE(info.st_mode) == 0o700, "untrusted-tool-staging-mode")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            need(False, "concurrent-tool-staging")
        if target.exists():
            slots.full_tree(target, wanted)
            slots.sync(STAGING)
            return digest, manifest
        space = os.fstatvfs(fd)
        # Each read-only file and directory may allocate a full block beyond its payload bytes.
        entries = len(wanted) + len(directories)
        unit = space.f_frsize or space.f_bsize
        need(space.f_bavail * unit >= room + entries * unit and space.f_favail >= entries,
             "tool-staging-space-or-inodes-insufficient")
        slots.tree(target, wanted, checkpoint=checkpoint)
    return digest, manifest
