"""Explicit disposable lab identity and filesystem operations. No env/remote discovery."""
import json
import os
import re
import stat
import tempfile
import uuid
from pathlib import Path

from gfctl.contracts import canonical

HOSTS = ("lab-a", "lab-b")
MARKER = ".gfctl-lab.json"


class Blocked(RuntimeError):
    """Policy or concurrency conflict; no permission to proceed."""


class Recovery(Blocked):
    """Unknown/possibly partial external effect. Do not retry blindly."""


class Dependency(RuntimeError):
    """An explicitly requested local dependency or adapter is unavailable."""


def linklike(p):
    s = p.lstat()
    return stat.S_ISLNK(s.st_mode) or bool(getattr(s, "st_file_attributes", 0) & 0x400)


def local_candidate(p):
    p=Path(p)
    raw=str(p)
    if not p.is_absolute() or raw.startswith(("\\\\","//")) or ".." in p.parts:
        raise Blocked("a local unambiguous directory is required")
    if os.name=="nt":
        import ctypes
        # Reject UNC, mapped network, unknown and unsupported/removable drives before file probes.
        if not re.fullmatch(r"[a-zA-Z]:",p.drive) or ctypes.windll.kernel32.GetDriveTypeW(p.anchor)!=3:
            raise Blocked("only fixed local lab storage is admissible")
    return p


def private_path(p, *, directory=False):
    p = Path(p)
    if any(linklike(parent) for parent in p.parents):
        raise Blocked("managed path has a linked ancestor")
    s = p.lstat()
    if linklike(p) or (not stat.S_ISDIR(s.st_mode) if directory else not stat.S_ISREG(s.st_mode) or s.st_nlink!=1):
        raise Blocked("non-ordinary managed path")
    if os.name == "posix" and (s.st_uid != os.geteuid() or s.st_mode & 0o077):
        raise Blocked("untrusted owner or permissions")
    return p


def read_private(path, *, limit=1048576):
    p = private_path(path)
    if p.stat().st_size > limit:
        raise Blocked("local object too large")
    with p.open("rb") as stream:
        return json.load(stream)


def sync_dir(p):
    if os.name == "posix":
        fd = os.open(p, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def atomic_json(path, value):
    path = Path(path)
    private_path(path.parent, directory=True)
    if path.exists() or path.is_symlink():
        private_path(path)
    fd, tmp = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(canonical(value) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
        sync_dir(path.parent)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def create_lab(parent, *, host="lab-a"):
    parent = local_candidate(parent)
    if any(linklike(p) for p in (parent,*parent.parents)):
        raise Blocked("linked or redirected lab parent")
    if host not in HOSTS or not parent.is_dir() or linklike(parent):
        raise Blocked("an explicit local lab parent and supported host are required")
    root = Path(tempfile.mkdtemp(prefix="gfctl-lab-", dir=parent)).resolve()
    marker = {"format":1, "environment":"lab", "host_id":host, "instance":uuid.uuid4().hex,
              "adapter":"fixture", "legacy_executor":"disabled", "network":"none"}
    atomic_json(root / MARKER, marker)
    for name in ("locks", "work", "packages"):
        (root/name).mkdir(mode=0o700)
    atomic_json(root/"state.json", {"identity":"fixture-v1", "generation":0, "last_operation":None, "app":"stopped"})
    from gfctl.core.journal import initialize
    initialize(root)
    return root


def open_lab(root):
    root = local_candidate(root)
    if not root.is_absolute() or not root.name.startswith("gfctl-lab-") or root != root.resolve():
        raise Blocked("an exact disposable lab directory is required")
    private_path(root, directory=True)
    m = read_private(root/MARKER)
    if (type(m) is not dict or set(m) != {"format","environment","host_id","instance","adapter","legacy_executor","network"}
        or m["format"] != 1 or m["environment"] != "lab" or m["adapter"] != "fixture"
        or m["host_id"] not in HOSTS or not re.fullmatch(r"[a-f0-9]{32}",str(m["instance"]))
        or m["legacy_executor"] != "disabled" or m["network"] != "none"):
        raise Blocked("unknown, shared, or unconfirmed lab identity")
    return m
