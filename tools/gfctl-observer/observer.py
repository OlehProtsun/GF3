"""Bounded v1 inventory. No DDL, database connection, helper imports, fetch, locks or services."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess

from gfctl.contracts import digest

BASE = Path("/var/lib/gf3-deploy")
TRUST = Path("/etc/gfctl-observer")
HOME = Path("/opt/gfctl-observer")
HELPERS = ("gf3_prepare_release.py", "gf3_release.py", "gf3_maintenance.py", "gf3_guard.py")
SHA = r"[0-9a-f]{40}"
HASH = r"[0-9a-f]{64}"
SAFEENV = {"LANG": "C", "LC_ALL": "C", "PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
           "HOME": "/nonexistent", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
           "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0",
           "DOCKER_CONFIG": "/nonexistent/gfctl-observer", "OPENSSL_CONF": "/dev/null"}


class Blocked(Exception):
    pass


def require(good, reason):
    if not good:
        raise Blocked(reason)


def protected(p, directory=False):
    """Fixed root-owned, non-writable-by-other, nonsymlinked local hierarchy."""
    p = Path(p)
    require(p.is_absolute() and ".." not in p.parts, "ambiguous path")
    for parent in reversed(p.parents):
        s = parent.lstat()
        require(stat.S_ISDIR(s.st_mode) and s.st_uid == 0 and not s.st_mode & 0o022,
                "untrusted directory")
    s = p.lstat()
    require(s.st_uid == 0 and not s.st_mode & 0o022 and
            (stat.S_ISDIR(s.st_mode) if directory else stat.S_ISREG(s.st_mode) and s.st_nlink == 1),
            "untrusted file or directory")
    return p


def small(p, limit):
    protected(p)
    fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as stream:
        s = os.fstat(fd)
        require(stat.S_ISREG(s.st_mode) and s.st_nlink == 1 and s.st_uid == 0 and
                not s.st_mode & 0o022 and s.st_size <= limit, "untrusted or oversized input")
        data = stream.read(limit + 1)
        require(len(data) <= limit, "input exceeded budget")
        return data


def hashed(value):
    return hashlib.sha256(value).hexdigest()


def strict(pattern, value):
    require(isinstance(value, str) and re.fullmatch(pattern, value), "unexpected inventory value")
    return value


def fixed(args):
    result = subprocess.run(args, cwd="/", env=SAFEENV, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            timeout=5, check=False)
    require(result.returncode == 0 and len(result.stdout) <= 8192, "observation unavailable")
    return result.stdout.decode("ascii").strip()


def public_id(path):
    small(path, 8192)
    result = subprocess.run(["/usr/bin/openssl","pkey","-pubin","-in",str(path),"-outform","DER"],
                            cwd="/",env=SAFEENV,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL,timeout=5,check=False)
    require(result.returncode == 0 and 0 < len(result.stdout) <= 8192, "invalid independent public key")
    return hashed(result.stdout)


def signature(data_path, sig_path, public_path):
    small(data_path, 2 * 1024 * 1024)
    small(sig_path, 4096)
    small(public_path, 8192)
    result = subprocess.run(["/usr/bin/openssl", "pkeyutl", "-verify", "-rawin", "-pubin",
                             "-inkey", str(public_path), "-in", str(data_path), "-sigfile", str(sig_path)],
                            cwd="/", env=SAFEENV, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, timeout=5, check=False)
    require(result.returncode == 0, "independent signature missing or invalid")


def machine():
    mid = strict(r"[a-f0-9]{32}", small(Path("/etc/machine-id"), 128).decode("ascii").strip())
    boot = strict(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}",
                  Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip())
    return {"machine": hashed(mid.encode()), "boot": hashed(boot.encode())}


def active():
    protected(BASE, directory=True)
    ptr = BASE / "active"
    # This one v1-owned link is intentional; its target must be an immediate protected child.
    s = ptr.lstat()
    require(stat.S_ISLNK(s.st_mode) and s.st_uid == 0, "unexpected active release pointer")
    target = Path(os.readlink(ptr))
    if not target.is_absolute():
        target = BASE / target
    require(target.parent == BASE and re.fullmatch(r"(?:release|rollback)-[A-Za-z0-9_-]{1,120}", target.name),
            "unexpected active release destination")
    raw = small(target / "release.json", 16384)
    data = json.loads(raw)
    return {"sha": strict(SHA, data["sha"]), "manifest_sha256": hashed(raw)}


def checkout():
    # The supported v1 layout has a regular root-owned .git directory and PROD2 checked out.
    # No git subprocess, helper, hooks, lazy fetch, refs update, locks, or credential access.
    gd = Path("/opt/gf/.git")
    head = small(gd / "HEAD", 256).decode("ascii").strip()
    require(head == "ref: refs/heads/PROD2", "unexpected checked-out branch")
    try:
        rev = small(gd / "refs/heads/PROD2", 128).decode("ascii").strip()
    except FileNotFoundError:
        rows = [s.split(" ", 1)[0] for s in small(gd / "packed-refs", 1048576).decode("ascii").splitlines()
                if s.endswith(" refs/heads/PROD2")]
        require(len(rows) == 1, "unknown packed PROD2 ref")
        rev = rows[0]
    return strict(SHA, rev)


DOCKER = ["/usr/bin/docker", "--host=unix:///run/docker.sock"]


def app_identity():
    # No docker start or remote context. Never request container env, logs, or raw inspect output.
    require(fixed(["/usr/bin/systemctl", "--no-pager", "show", "--property=ActiveState", "--value",
                   "docker.service"]) == "active", "Docker daemon is not active; will not activate it")
    fmt = ('{{.Id}}|{{.Image}}|{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{end}}|'
           '{{index .Config.Labels "com.docker.compose.project"}}|{{index .Config.Labels "com.docker.compose.service"}}|'
           '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Type}}:{{.Name}}:{{.Source}}:{{.RW}};{{end}}{{end}}')
    # The v1 release engine fixes PROJECT=gf3 and inspects PROJECT + "-" + service + "-1".
    fields = fixed([*DOCKER,"container","inspect","--format",fmt,"gf3-gf3-app-1"]).split("|")
    require(len(fields)==7 and fields[4:6]==["gf3","gf3-app"], "wrong GF3 service or project")
    mount = re.fullmatch(r"volume:([A-Za-z0-9][A-Za-z0-9_.-]{0,80}):([^:;]+):true;", fields[6])
    require(mount is not None, "one read-write /data volume required")
    name, src = mount.groups()
    require(src == "/var/lib/docker/volumes/"+name+"/_data", "unrecognized local volume path")
    ident = strict(HASH, fields[0])
    # Even a second running read-only consumer makes this narrow adoption profile ineligible.
    consumers = fixed([*DOCKER,"container","ls","--no-trunc","--quiet","--filter","volume="+name]).splitlines()
    require(consumers == [ident], "unexpected running volume consumer")
    return {"container":ident, "image":strict("sha256:"+HASH,fields[1]), "volume":name,
            "state":strict(r"created|running|paused|restarting|removing|exited|dead",fields[2]),
            "health":strict(r"healthy|unhealthy|starting|",fields[3]) or "unknown"}


def database_epoch(volume):
    # Metadata only: do not open SQLite/WAL/SHM. Even unrelated writes may invalidate a plan.
    # This is a conservative drift detector, NOT an attestation of EF schema or actual only-writer.
    parent = Path("/var/lib/docker/volumes") / strict(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,80}",volume)
    protected(parent,directory=True)
    fd = os.open(parent / "_data", os.O_NOFOLLOW | os.O_DIRECTORY | os.O_RDONLY | os.O_CLOEXEC)
    try:
        vs = os.fstat(fd)
        require(not vs.st_mode & 0o022, "untrusted application volume directory")
        def file_id(name, needed=False):
            try:
                s = os.stat(name,dir_fd=fd,follow_symlinks=False)
            except FileNotFoundError:
                require(not needed, "application database missing")
                return None
            require(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and (not needed or s.st_size>0),
                    "unrecognized database or WAL file")
            return [s.st_dev,s.st_ino,s.st_size,s.st_ctime_ns,s.st_mtime_ns]
        return digest({"volume":[vs.st_dev,vs.st_ino],"db":file_id("SQLite.db",True),
                       "wal":file_id("SQLite.db-wal"),"journal":file_id("SQLite.db-journal")})
    finally:
        os.close(fd)


def inventory():
    def read(fn):
        try:
            return fn()
        except (OSError, Blocked, ValueError, UnicodeError, KeyError, TypeError, subprocess.SubprocessError):
            return None
    hdir = Path("/usr/local/libexec/gf3")
    result = {
        "host": read(machine),
        "checkout": read(checkout),
        "active": read(active), "app": read(app_identity),
        "guard": read(lambda: strict(r"active|inactive|failed|activating|deactivating|reloading",
            fixed(["/usr/bin/systemctl", "--no-pager", "show", "--property=ActiveState", "--value",
                   "gf3-guard.timer"]))),
        "helpers": {h: read(lambda h=h: hashed(small(hdir / h, 1024 * 1024))) for h in HELPERS},
        "maintenance_clear": None,
    }
    # An inaccessible directory is unknown, not an absent maintenance journal.
    def no_maintenance():
        protected(BASE, directory=True)
        try:
            (BASE / "maintenance-active.json").lstat()
        except FileNotFoundError:
            return True
        return False
    result["maintenance_clear"] = read(no_maintenance)
    result["db_epoch"] = read(lambda: database_epoch(result["app"]["volume"])) if result["app"] else None
    return result


def witness(facts, path, now):
    """An independently issued short-lived snapshot, not an enrollment or a release authorization."""
    signature(path, Path(str(path) + ".sig"), TRUST / "observations.pem")
    data = json.loads(small(path, 16384))
    require(type(data) is dict and set(data) == {"kind", "binding", "issued", "expires", "schema",
            "writer", "backup", "restore_tested", "backup_time"}, "invalid observation fields")
    require(data["kind"] == "gf3-v1-observations-v1" and data["binding"] == digest(facts),
            "observations do not match this host, release, or boot")
    require(all(type(data[k]) is int for k in ("issued", "expires", "backup_time"))
            and data["issued"] <= now < data["expires"] <= data["issued"] + 300
            and data["backup_time"] <= data["issued"] and 0 <= now-data["backup_time"] <= 7200, "stale or future observations or backup")
    strict(r"[0-9]{14}_[A-Za-z][A-Za-z0-9_]{0,100}", data["schema"])
    strict(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", data["backup"])
    require(data["writer"] == "v1-only" and data["restore_tested"] is True,
            "single-writer and restore evidence missing")
    return {k: data[k] for k in ("schema","writer","backup","backup_time","restore_tested","expires")}


def check_baseline(facts):
    require(facts["host"] and facts["checkout"] and facts["active"] and facts["app"] and facts["db_epoch"] and
            facts["checkout"] == facts["active"]["sha"] and all(facts["helpers"].values()) and
            facts["app"]["state"] == "running" and facts["app"]["health"] == "healthy" and
            facts["guard"] == "active" and facts["maintenance_clear"] is True,
            "v1 host identity, release, health, Guard or maintenance state incomplete/mismatched")
