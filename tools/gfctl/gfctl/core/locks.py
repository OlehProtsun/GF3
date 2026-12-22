"""Fail-fast cross-process locks. SAFE ORDER is independent of request ordering."""
import os
from contextlib import ExitStack, contextmanager
from pathlib import Path

from gfctl.core.lab import Blocked, private_path

ORDER = ("host-change", "db-media", "proxy-guard", "sealed-storage")
_GROUPS = {
    "deploy": ORDER[:3], "backup": ORDER[:2], "restore": ORDER[:3], "rollback": ORDER[:3],
    "move": ORDER, "migration": ORDER, "migrate": ORDER, "cleanup": ORDER, "maintenance": ORDER[:3], "self-update": (ORDER[0],),
    "self-rollback": (ORDER[0],), "guard": (ORDER[2],), "certbot": (ORDER[0], ORDER[2]),
    "timer": (ORDER[0],), "maintenance-on": ORDER[:3], "maintenance-off": ORDER[:3], "power-on": ORDER[:3], "app-start": ORDER[:3], "app-stop": ORDER[:3], "app-restart": ORDER[:3],
    "container-restart": ORDER[:3], "nginx-restart": (ORDER[0], ORDER[2]),
    "reboot": ORDER[:3], "shutdown": ORDER[:3], "offsite-upload": (ORDER[3],),
    "observe-health": (), "offsite-verify": (ORDER[3],), "offsite-restore": ORDER, "private-move-restore": ORDER,
    "rehearse": ORDER[:3], "dr-rehearse": ORDER[:2], "release-rehearse": ORDER[:3],
}


def conflicts(first, second):
    return not set(_GROUPS[first]).isdisjoint(_GROUPS[second])


@contextmanager
def file_lock(path):
    parent = private_path(Path(path).parent, directory=True)
    if path.exists() or path.is_symlink():
        private_path(path)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os,"O_NOFOLLOW",0), 0o600)
    with os.fdopen(fd, "r+b", buffering=0) as stream:
        try:
            if os.name == "nt":
                import msvcrt
                stream.seek(0)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (OSError, BlockingIOError) as exc:
            raise Blocked("busy lock: " + path.name) from exc
        try:
            yield
        finally:
            if os.name == "nt":
                stream.seek(0)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(fd, fcntl.LOCK_UN)


@contextmanager
def acquire(root, action):
    if action not in _GROUPS:
        raise Blocked("unknown lock policy")
    with ExitStack() as stack:
        for name in ORDER:
            if name in _GROUPS[action]:
                stack.enter_context(file_lock(root/"locks"/(name+".lock")))
        yield
