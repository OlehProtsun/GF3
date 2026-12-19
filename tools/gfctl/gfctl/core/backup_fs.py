"""Filesystem primitives for a single-owner backup vault (no recursive chmod or deletion)."""
from __future__ import annotations

import ctypes
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import uuid
from contextlib import contextmanager


class BackupError(ValueError):
    """Stop: no recovery evidence was accepted."""


def need(condition, reason):
    if not condition:
        raise BackupError(reason)


def no_links(path: Path) -> Path:
    path = Path(path)
    if os.name == "nt":
        from .lab import local_candidate
        local_candidate(path)  # Reject mapped/network drives before filesystem access.
    need(path.is_absolute() and ".." not in path.parts, "absolute, unambiguous local path required")
    need(not str(path).startswith(("//", "\\\\")), "network path not allowed")
    for item in reversed((path, *path.parents)):
        info = item.lstat()
        need(not stat.S_ISLNK(info.st_mode) and not (getattr(info, "st_file_attributes", 0) & 0x400),
             "symlink or reparse point refused")
    return path


def private(path: Path, directory=False):
    info = no_links(path).lstat()
    need(stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1,
         "unexpected entry type or hard link")
    if os.name == "posix":
        need(info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == (0o700 if directory else 0o600),
             "wrong backup owner or permissions")
        if hasattr(os, "listxattr"):
            # Never inherit an unexpected named principal, even if its current mask is zero.
            need(not {"system.posix_acl_access", "system.posix_acl_default"}.intersection(os.listxattr(path)),
                 "unexpected POSIX ACL on backup path")
    return path


def leaf(name):
    need(type(name) is str and bool(re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,95}", name))
         and not name.endswith(".") and name.split(".")[0] not in
         {"con", "aux", "nul", "prn", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))},
         "invalid local resource name")
    return name


def mkdir(parent: Path, name: str):
    private(parent, True)
    path = parent / leaf(name)
    os.mkdir(path, 0o700)
    return private(path, True)


def new_file(path):
    private(path.parent, True)
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
                 | getattr(os, "O_BINARY", 0), 0o600)
    try:
        private(path)
    except BaseException:
        os.close(fd)
        raise
    return os.fdopen(fd, "wb")


def regular(path):
    info = no_links(path).lstat()
    need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "expected ordinary single-linked file")
    return info


@contextmanager
def reader(path):
    original = regular(path)
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
    with os.fdopen(descriptor, "rb") as stream:
        actual = os.fstat(stream.fileno())
        need(stat.S_ISREG(actual.st_mode) and actual.st_nlink == 1 and os.path.samestat(original, actual),
             "source replaced during open")
        yield stream


def write_json(path, value):
    with new_file(path) as output:
        output.write((json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
                      + "\n").encode())
        output.flush()
        os.fsync(output.fileno())


def pairs(values):
    keys = [key.casefold() for key, _ in values]
    need(len(keys) == len(set(keys)), "duplicate JSON property")
    return dict(values)


def read_json(path, limit=8 << 20):
    with reader(path) as stream:
        text = stream.read(limit + 1)
    need(len(text) <= limit, "metadata exceeds limit")
    return json.loads(text, object_pairs_hook=pairs)


def digest_file(path, copy_to=None):
    digest = hashlib.sha256()
    size = 0
    with reader(path) as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            size += len(chunk)
            digest.update(chunk)
            if copy_to is not None:
                copy_to.write(chunk)
    return size, digest.hexdigest()


def copy_private(src, dst):
    with new_file(dst) as stream:
        captured = digest_file(src, stream)
        stream.flush()
        os.fsync(stream.fileno())
    # Detect replacement/change while copying or destination corruption.
    need(captured == digest_file(src) == digest_file(dst), "source or copy changed during capture")
    return captured


def sync_dir(root):
    if os.name != "posix":
        return  # Windows functional simulation; POSIX crash-durability evidence is separate.
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish(stage, destination):
    need(stage.parent == destination.parent and stage != destination, "cross-vault rename refused")
    private(stage.parent, True)
    private(stage, True)
    if os.name == "nt":
        os.rename(stage, destination)  # Win32 fails when destination exists.
    elif sys.platform.startswith("linux"):
        libc = ctypes.CDLL(None, use_errno=True)
        rename = getattr(libc, "renameat2", None)
        need(rename is not None, "atomic no-replace unavailable")
        if rename(-100, os.fsencode(stage), -100, os.fsencode(destination), 1) != 0:
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code), str(destination))
    else:
        raise BackupError("atomic no-replace not qualified on this platform")
    sync_dir(destination.parent)


@contextmanager
def staging(root):
    # On error retain as non-published quarantine; never clean up a path belonging to another operation.
    path = mkdir(root, "incomplete-" + uuid.uuid4().hex)
    yield path


@contextmanager
def mutation_lock(root):
    """Private, nonblocking interprocess ownership; an interrupted lock is never forcibly broken."""
    marker = root / ".gfctl-mutation"
    try:
        f = new_file(marker)
    except FileExistsError as exc:
        raise BackupError("vault busy or recovery of an interrupted request required") from exc
    inode = os.fstat(f.fileno())
    try:
        with f:
            f.write((uuid.uuid4().hex + "\n").encode())
            f.flush()
            os.fsync(f.fileno())
        sync_dir(root)
        yield
    finally:
        if os.path.samestat(marker.lstat(), inode):
            marker.unlink()
            sync_dir(root)
