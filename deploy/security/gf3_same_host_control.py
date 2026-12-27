#!/usr/bin/env python3
"""Root-only, opt-in ownership of the reviewed same-host GF3 release paths."""

import argparse
from contextlib import contextmanager, ExitStack
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import tempfile
import time
from types import ModuleType


POLICY = Path("/etc/gfctl/same-host-release-review.json")
STATE = Path("/var/lib/gf3-deploy/gfctl-same-host-control.json")
PREPARE = STATE.parent / "gfctl-prepare.lock"
DEPLOY = Path("/run/lock/gf3-prod-deploy.lock")
FILES = {
    "menu": Path("/opt/gf/ops/gfctl"),
    "prepare": Path("/usr/local/libexec/gf3/gf3_prepare_release.py"),
    "engine": Path("/usr/local/libexec/gf3/gf3_release.py"),
    "maintenance": Path("/usr/local/libexec/gf3/gf3_maintenance.py"),
    "control": Path("/usr/local/libexec/gf3/gf3_same_host_control.py"),
}
LABS = (Path("/etc/gfctl-disposable.json"), Path("/etc/gfctl-v2/disposable-lab.json"),
        Path("/etc/gfctl-r4/disposable-v1.json"))
MACHINE = Path("/etc/machine-id")
BOOT = Path("/proc/sys/kernel/random/boot_id")
ENGINE = "gf3-stock-same-host-release-v1"
SCHEMA = "gf3-same-host-control-v1"
SWITCH = {"activate-v2": ("v1", "v2"), "return-v1": ("v2", "v1")}
APPS = {"app-start": "start", "app-stop": "stop", "app-restart": "restart"}
BACKUP = "backup-local"
STORAGE = "storage-clean-one"
ROLLBACK = "rollback-image"
REQUESTS = {*SWITCH, *APPS, BACKUP, STORAGE, ROLLBACK, "deploy", "legacy-prepare", "legacy-engine"}
PHASES = {"running", "live-intent", "applied", "release-completed", "lifecycle-completed", "backup-completed", "backup-not-published", "cache-completed", "cache-refused", "rollback-completed", "rollback-no-live-effect",
          "no-live-intent", "refused-before-live-intent", "deploy-recovered"}
RUNTIME = {"running", "live-intent"}
MUTATIONS = {"deploy", "maintenance-deploy", "rollback"}
MAX_RECEIPTS = 4096
MAX_LEDGER = 2 << 20
MAX_AGE = 300
FD_ENV = "GF3_HANDOFF_PREPARE_FD"
REQ_ENV = "GF3_HANDOFF_REQUEST"
ENTRY_ENV = "GF3_V1_OPERATOR_FD"
TICKET_ENV = "GF3_V1_OPERATOR_GENERATION"
MENU_PINS = frozenset({"582200f62900359d7e7593ba430c3d35ce10129e47842826bd585bab9b7b995a",
                       "b54f28e0e4e4a36c2296e96e069d0f4cb0a179eb18847fda91eb8d88e6759313"})
MENU_WRAPPER = b"#!/bin/sh\nexec /usr/bin/python3 -I -S -B /usr/local/libexec/gf3/gf3_same_host_control.py run-v1-menu \"$@\"\n"
MENU_ARGV = frozenset({(), ("menu",), ("status",), ("doctor",), ("logs",), ("logs", "all"),
                       ("logs", "app"), ("logs","nginx"), ("storage",), ("cleanup",), ("cleanup","--apply"),
                       ("backup",), ("offsite",), ("offsite-backup",), ("cert",), ("check",), ("deploy",),
                       ("rollback",), ("help",), ("--help",), ("-h",)})

V1_SESSION_ENV="GF3_V1_OPERATOR_REQUEST"
V1_PROMPT=b'        read -r -p "  Select operation: " choice\n'
V1_BEFORE_WRITE_DIRS=(Path("/var/backups/gf3"),Path("/var/lib/gfctl"))
# The sealed *original* is sourced unchanged. Only its known top-level choice intake is intercepted.
# The synchronously fsynced hook must return success before Bash dispatches any operator command.
# A stock/shell regression outside the two pinned originals must not gain this recovery classification.
V1_INTERACTIVE_DRIVER=r"""
read() {
  if [[ "$#" -eq 4 && "$1" == "-r" && "$2" == "-p" && "$3" == "  Select operation: " && "$4" == "choice" ]]; then
    builtin read "$@" || return $?
    case "${choice,,}" in
      r|refresh|0|q|quit|exit) ;;
      *) /usr/bin/python3 -I -S -B /usr/local/libexec/gf3/gf3_same_host_control.py v1-selection || exit 3 ;;
    esac
    return 0
  fi
  builtin read "$@"
}
readonly -f read
__gfctl_script="$1"; shift
source "$__gfctl_script" "$@"
"""


class Refused(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise Refused(message)


def matches(value, length):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{%d}" % length, value) is not None


def canonical(doc):
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def digest(doc):
    return hashlib.sha256(canonical(doc)).hexdigest()


def pairs(rows):
    out = {}
    for key, value in rows:
        require(key not in out, "duplicate control record field")
        out[key] = value
    return out


def decode(raw):
    return json.loads(raw, object_pairs_hook=pairs)


def trusted_directory(path, uid, *, sticky_lock=False):
    require(path.is_absolute() and ".." not in path.parts, "fixed control directory required")
    for p in (path, *path.parents):
        info = p.lstat()
        sticky = sticky_lock and p in {path, Path("/tmp")} and bool(info.st_mode & stat.S_ISVTX)
        require(stat.S_ISDIR(info.st_mode) and info.st_uid in {0, uid}
                and (not info.st_mode & 0o022 or sticky), "untrusted same-host control directory")


def stamp(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid, info.st_nlink,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def sealed_read(path, uid, limit, *, private=False):
    trusted_directory(path.parent, uid)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as stream:
        s = os.fstat(fd)
        require(stat.S_ISREG(s.st_mode) and s.st_uid == uid and s.st_nlink == 1
                and not s.st_mode & 0o022 and (not private or stat.S_IMODE(s.st_mode) == 0o600)
                and 0 < s.st_size <= limit, "unsafe same-host control input")
        raw = stream.read(limit + 1)
        require(len(raw) == s.st_size and stamp(os.fstat(fd)) == stamp(s) == stamp(path.lstat()),
                "same-host control input changed during read")
        return raw


def protected_lock(path, uid):
    trusted_directory(path.parent, uid, sticky_lock=True)
    fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        verify_lock(path, fd, uid)
    except BaseException:
        os.close(fd)
        raise
    return fd


def verify_lock(path, fd, uid):
    info, named = os.fstat(fd), path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == uid and info.st_nlink == 1
            and not info.st_mode & 0o022 and stamp(info) == stamp(named),
            "legacy lock inode differs from the verified root-owned file")


def take_lock(fd):
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        raise Refused("legacy prepare/deploy or Guard is busy; no change") from exc


@contextmanager
def locked(path, uid):
    fd = protected_lock(path, uid)
    try:
        take_lock(fd)
        verify_lock(path, fd, uid)
        yield fd
    finally:
        os.close(fd)


def verify_held(path, fd, uid):
    # A reopened descriptor is not equivalent to the locked open file description.
    probe = protected_lock(path, uid)
    try:
        verify_lock(path, fd, uid)
        try:
            fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            take_lock(fd)
            verify_lock(path, fd, uid)
            return
        raise Refused("expected an inherited, held legacy lock")
    finally:
        os.close(probe)


def write_state(path, value):
    data = canonical(value) + b"\n"
    require(len(data) <= MAX_LEDGER, "same-host control ledger is full")
    fd, pending = tempfile.mkstemp(dir=path.parent, prefix=".gfctl-handoff-")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(pending, path)
        directory = os.open(path.parent, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(pending).unlink(missing_ok=True)


# One local host, one enrolled operator. This is separate from the D04/05 recovery roles.
COLD_NAMESPACE = "gf3-same-host-operator-commission-v1"
COLD_PRINCIPAL = "gf3-operator-cold"
COLD_KEY = Path("/etc/gfctl-v2-managed-hooks/trust/operator-cold")
LEGACY_ALIAS = Path("/usr/local/bin/gfctl")
COLD_KIND = "gf3-same-host-cold-commission/4"
COLD_SCOPE = "full-v1-entry;interactive-operators-only;no-deferred-writers"
SCHED_DIRS = tuple(Path(p) for p in (
    "/etc/systemd/system", "/usr/local/lib/systemd/system", "/usr/lib/systemd/system", "/run/systemd/system",
    "/run/systemd/transient", "/run/systemd/generator", "/run/systemd/generator.early", "/run/systemd/generator.late",
    "/etc/systemd/user", "/root/.config/systemd/user", "/root/.local/share/systemd/user", "/etc/systemd/system-generators", "/usr/local/lib/systemd/system-generators",
    "/usr/lib/systemd/system-generators", "/etc/cron.d", "/etc/cron.hourly", "/etc/cron.daily",
    "/etc/cron.weekly", "/etc/cron.monthly", "/etc/cron.yearly", "/etc/anacrontab", "/etc/crontab",
    "/etc/rc.local", "/etc/init.d", "/var/spool/cron/crontabs", "/var/lib/systemd/linger",
    "/usr/local/libexec/gf3/gf3_guard.py", "/opt/gf/ops/gfcheck.sh", "/opt/gf/ops/gfcleanup.sh", "/opt/gf/ops/gfstorage.sh", "/opt/gf/ops/gfoffsite.sh"))
AT_SPOOLS = tuple(Path(p) for p in ("/var/spool/cron/atjobs", "/var/spool/at", "/var/spool/atjobs"))
EMPTY_JOBS = ("/usr/bin/systemctl","--system","--plain","--no-pager","--no-legend","list-jobs")


def secure_memfd(label, raw):
    fd = os.memfd_create(label, os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    try:
        require(os.write(fd, raw) == len(raw), "short protected-memory write")
        os.lseek(fd, 0, os.SEEK_SET)
        # Stable Linux UAPI even on Python builds without exported fcntl seal names.
        flags = 0x000f
        fcntl.fcntl(fd, getattr(fcntl,"F_ADD_SEALS",1033), flags)
        require(fcntl.fcntl(fd,getattr(fcntl,"F_GET_SEALS",1034))&flags==flags,"incomplete protected-memory seals")
        return fd
    except BaseException:
        os.close(fd)
        raise


def verify_site_signature(raw, sig, key, *, uid, principal, namespace, role="site"):
    authority = sealed_read(key, uid, 512)
    prefix = (principal + ' namespaces="' + namespace + '" ssh-ed25519 ').encode("ascii")
    require(authority.startswith(prefix) and re.fullmatch(rb"[A-Za-z0-9+/]{68}\n",authority[len(prefix):])
            and sig.startswith(b"-----BEGIN SSH SIGNATURE-----\n"), "invalid purpose-specific local site authority")
    require(role in {"site","publisher"},"unknown startup signing purpose")
    site = sealed_read(key.parent/role,uid,512)
    site_prefix=(f'gf3-hook-{role} namespaces="gf3-same-host-managed-hooks-{role}-v1" ssh-ed25519 ').encode("ascii")
    require(site.startswith(site_prefix) and site[len(site_prefix):] == authority[len(prefix):],
            "purpose-specific signer is not the previously enrolled local site authority")
    _verify_purpose_signature(raw, sig, authority, principal, namespace)


def _verify_purpose_signature(raw, sig, authority, principal, namespace):
    with ExitStack() as stack:
        fds=[]
        for source in (authority, sig):
            fd=secure_memfd("gf3-one-host-reviewed-authority",source); stack.callback(os.close,fd); fds.append(fd)
        result = subprocess.run(("/usr/bin/ssh-keygen","-Y","verify","-I",principal,"-n",namespace,
                                 "-f",f"/proc/self/fd/{fds[0]}","-s",f"/proc/self/fd/{fds[1]}"),
                                input=raw,pass_fds=tuple(fds),timeout=10,cwd="/",stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,env={"HOME":"/nonexistent","LC_ALL":"C","PATH":os.defpath})
        require(result.returncode == 0, "local site signature is not authorized")



def verify_first_approval(raw, sig, *, uid):
    """Reuse the enrolled managed approval public key, never an externally supplied trust file."""
    key = STARTUP_KEY.parent / "approval"
    enrolled = sealed_read(key, uid, 512)
    prefix = b'gf3-hook-approval namespaces="gf3-same-host-managed-hooks-stage-approval-v1" ssh-ed25519 '
    principal, namespace = "gf3-first-transition-approval", "gf3-single-host-first-transition-v1"
    require(enrolled.startswith(prefix) and re.fullmatch(rb"[A-Za-z0-9+/]{68}\n", enrolled[len(prefix):])
            and sig.startswith(b"-----BEGIN SSH SIGNATURE-----\n"), "invalid enrolled first-transition approval key")
    pub = enrolled[len(prefix):]
    keys = {pub}
    for role in ("site", "publisher"):
        material = sealed_read(key.parent / role, uid, 512)
        pin = (f'gf3-hook-{role} namespaces="gf3-same-host-managed-hooks-{role}-v1" ssh-ed25519 ').encode("ascii")
        require(material.startswith(pin) and re.fullmatch(rb"[A-Za-z0-9+/]{68}\n", material[len(pin):])
                and material[len(pin):] not in keys, "first-transition approval, site and publisher must be separate")
        keys.add(material[len(pin):])
    authority = (principal + ' namespaces="' + namespace + '" ssh-ed25519 ').encode("ascii") + pub
    _verify_purpose_signature(raw, sig, authority, principal, namespace)


def verify_cold_signature(raw, sig, key, *, uid):
    return verify_site_signature(raw,sig,key,uid=uid,principal=COLD_PRINCIPAL,namespace=COLD_NAMESPACE)


# These are resource-accounting groups of two fixed Docker Compose services, not
# admission of the container's processes, images, mounts, or a scheduler/writer grant.
TRANSIENT = Path('/run/systemd/transient')
SYSTEM_SLICE = Path('/sys/fs/cgroup/system.slice')
DOCKER_SOCKET = Path('/run/docker.sock')
DOCKER_GROUP = re.compile(r'docker-([0-9a-f]{64})\.scope')
COMPOSE_SERVICES = {'/gf3-gf3-app-1':'gf3-app','/gf3-nginx-1':'nginx'}
SCHEDULER_PROFILE = 'gf3-same-host-scheduler/4'
# Measured on the stock Ubuntu 26.04 Docker/systemd pair. A differing or future
# normalized fragment or drop-in is unsupported, never automatically trusted.
# KVM 51340141868, artifact 17665926025, exact ZIP SHA256 310746a8f9b03c296baee3c6ce0a280317dc1c7385f6c0d9d56da93037cba74b.
OCI_FRAGMENT_SHA256 = "8987776da0c878cf3973db7c1608a802bc58411a2910cb679e81d1e3d77e2276"
OCI_STOCK_FILES = {
    '50-DeviceAllow.conf': 'e136ad3ea159e2296d2c3c8d43f546abe6d6226e7591a658148805709d8c9fb6',
    '50-DevicePolicy.conf': '9a448aa775588295819cc81e66ecefffdd249dfce805332098a7a379a1739242',
}
OCI_RESOURCE_FILES = {'stock':OCI_STOCK_FILES,'bounded':{**OCI_STOCK_FILES,
    '50-MemoryMax.conf': 'fc6c7f85fe87c2b1bef3f854a76cc7fc1f4efe2a64617a818cae35aa80c44723',
    '50-TasksMax.conf': '5ef07aacb87296b44ba3b36b467d1a16dbcce4800921f7983f601e4228c367f1',
}}
OCI_EFFECTIVE = ('Requires','After','Wants','Requisite','BindsTo','PartOf','OnSuccess','OnFailure','Triggers','TriggeredBy','Upholds',
                 'Before','Conflicts','PropagatesStopTo','PropagatesReloadTo','FailureAction','SuccessAction','StartLimitAction','JobTimeoutAction',
                 'Id','Names','LoadState','ActiveState','SubState','ControlGroup','Slice','Transient','FragmentPath','DropInPaths','NeedDaemonReload','DefaultDependencies','Delegate','IOAccounting','MemoryAccounting','TasksAccounting','StopWhenUnneeded',
                 'RefuseManualStop','RefuseManualStart','OOMPolicy','UnitFileState')


def _quiet_scheduler(at_spools,jobs,*,rescue):
    for root in at_spools:
        if os.path.lexists(root):
            require(root.is_dir() and not root.is_symlink() and
                    all(p.name in {".SEQ", ".lock", "spool"} for p in root.iterdir()),
                    "pending or unknown at/batch job; no ownership change")
            sub=root/"spool"
            require(not os.path.lexists(sub) or (sub.is_dir() and not sub.is_symlink() and not any(sub.iterdir())),
                    "pending at/batch spool; no ownership change")
    res=subprocess.run(jobs,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env={"LC_ALL":"C","PATH":os.defpath,
                       "HOME":"/nonexistent","SYSTEMD_PAGER":"cat"},cwd="/",timeout=8,check=False)
    lines = res.stdout.decode("ascii").strip().splitlines()
    quiet = not lines or lines == ["No jobs running."]
    if rescue and not quiet:
        quiet = all(re.fullmatch(r"\s*[0-9]+\s+(?:emergency|rescue)\.(?:target|service)\s+start\s+(?:waiting|running)\s*",v)
                    for v in lines)
    require(res.returncode == 0 and quiet,
            "system scheduler transaction active or unknown; no ownership change")


def scheduler_profile_digest(rows):
    return digest([SCHEDULER_PROFILE,rows])  # an old cold receipt is never an authority on this projection


# Two measured Ubuntu boot-time effects. The raw inventory remains byte-exact and reportable.
# No other alias, unit, drop-in, generator output, snap revision or target hash is normalized.
SNAP_RENEW_TIMER = Path('/etc/systemd/system/snap.certbot.renew.timer')
GETTY_GENERATED = Path('/run/systemd/generator')
GETTY_TEMPLATE = Path('/usr/lib/systemd/system/serial-getty@.service')
GETTY_GENERATOR = Path('/usr/lib/systemd/system-generators/systemd-getty-generator')
GETTY_OVERRIDES = tuple(Path(root)/'systemd-getty-generator' for root in
                       ('/run/systemd/system-generators','/etc/systemd/system-generators','/usr/local/lib/systemd/system-generators'))
BOOT_CMDLINE = Path('/proc/cmdline')
ACTIVE_CONSOLES = Path('/sys/class/tty/console/active')
_RENEW = re.compile(
    rb'\[Unit\]\n# Auto-generated, DO NOT EDIT\nDescription=Timer renew for snap application certbot\.renew\n'
    rb'Requires=snap-certbot-(?P<revision>[1-9][0-9]{0,9})\.mount\nAfter=snap-certbot-(?P=revision)\.mount\nX-Snappy=yes\n\n'
    rb'\[Timer\]\nUnit=snap\.certbot\.renew\.service\nOnCalendar=\*-\*-\* (?P<am>(?:0[0-9]|1[01]):[0-5][0-9])\n'
    rb'OnCalendar=\*-\*-\* (?P<pm>(?:1[2-9]|2[0-3]):[0-5][0-9])\n\n\[Install\]\nWantedBy=timers\.target\n')


def _boot_words(path, limit):
    with path.open('rb') as f:raw=f.read(limit+1)
    require(0<len(raw)<=limit and raw.endswith(b'\n') and b'\x00' not in raw,'incomplete kernel console observation')
    return raw.decode('ascii').split()


def _boot_effective(expected):
    keys=('Id','LoadState','FragmentPath','DropInPaths','NeedDaemonReload','Triggers','UnitFileState')
    output=_scope_query(('/usr/bin/systemctl','--system','show','--all',*('--property='+k for k in keys),'--',*sorted(expected)))
    seen=set()
    for block in output.strip().split('\n\n'):
        d=pairs(line.split('=',1) for line in block.splitlines());n=d.get('Id')
        require(n in expected and n not in seen and set(d)==set(keys) and d['LoadState']=='loaded' and
                d['FragmentPath']==str(expected[n]) and d['DropInPaths']=='' and d['NeedDaemonReload']=='no',
                'unverified effective generated unit or pending daemon reload')
        required={SNAP_RENEW_TIMER.name:('snap.certbot.renew.service','enabled'),
                  'snap.certbot.renew.service':('','static'),'serial-getty@ttyS0.service':('','enabled-runtime')}
        require((d['Triggers'],d['UnitFileState'])==required[n],'unexpected generated unit trigger or enable state')
        seen.add(n)
    require(seen==set(expected),'incomplete effective generated unit inventory')


def _scheduler_file_bytes(path, uid, st):
    # Packaged files may have hard links. Re-read only bounded bytes of the inspected root-owned inode.
    require(stat.S_ISREG(st.st_mode) and st.st_uid in (0,uid) and not st.st_mode&0o022 and st.st_size<=2<<20,
            'unsafe scheduler configuration file')
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    with os.fdopen(fd,'rb') as f:
        require(stamp(os.fstat(fd))==stamp(st),'scheduler file changed')
        raw=f.read((2<<20)+1)
        require(len(raw)==st.st_size and stamp(os.fstat(fd))==stamp(path.lstat())==stamp(st),
                'scheduler inventory changed during inspection')
        return raw


def _boot_bound_source(path,row,uid):
    st=path.lstat()
    require(row==[str(path),'file',stat.S_IMODE(st.st_mode),hashlib.sha256(_scheduler_file_bytes(path,uid,st)).hexdigest()],
            'generated unit source changed after raw observation')


def _stock_boot_slots(rows, *, uid, rescue):
    by_path={r[0]:r for r in rows};replace={};drop=set();expected={};guards={}
    require(len(by_path)==len(rows),'duplicate scheduler observation path')
    def row(path):return by_path.get(str(path))
    def watch(path):
        try:guards[path]=stamp(path.lstat())
        except FileNotFoundError as e:raise Refused("generated unit input is missing") from e
    # A clock change is equivalent only for this exact template, with one execution in each half-day.
    t=SNAP_RENEW_TIMER
    if row(t) is not None:
        w=t.parent/'timers.target.wants'/t.name;s=t.with_suffix('.service')
        watch(t);watch(w);watch(s);raw=sealed_read(t,uid,2048);hashed=hashlib.sha256(raw).hexdigest();m=_RENEW.fullmatch(raw)
        require(m and row(t)==[str(t),'file',0o644,hashed] and row(s) and row(s)[1:3]==['file',0o644] and
                row(w) in ([str(w),'link',str(t),hashed],[str(w),'link','../'+t.name,hashed]) and
                os.readlink(w)==row(w)[2] and w.resolve(strict=True)==t,'unreviewed snap renewal template, service or enable link')
        _boot_bound_source(s,row(s),uid)
        # Preserve *every* byte other than the two five-byte clock values, including the snap revision.
        a,b=m.span('am');x,y=m.span('pm')
        typed=digest(['snap-certbot-renew-clock/1',(raw[:a]+b'<AM>'+raw[b:x]+b'<PM>'+raw[y:]).decode('ascii')])
        for path in (t,w):replace[str(path)]=row(path)[:-1]+[typed]
        expected.update({t.name:t,s.name:s})
    # Qualify the exact generated console edge. Other console configurations remain raw, not aliased.
    g=GETTY_GENERATED;d=g/'getty.target.wants';l=d/'serial-getty@ttyS0.service';v=GETTY_TEMPLATE;gen=GETTY_GENERATOR
    if row(g) and row(g)[1]=='directory' and row(v) and row(gen):
        cmd=_boot_words(BOOT_CMDLINE,8192)
        con=[e for e in cmd if e.startswith('console=')];unit=[e for e in cmd if e.startswith('systemd.unit=')]
        closed=rescue and con==['console=tty1'] and unit in (['systemd.unit=rescue.target'],['systemd.unit=emergency.target'])
        serial=not rescue and con==['console=tty1','console=ttyS0'] and not unit
        if (closed or serial) and not any(x.startswith(('systemd.getty_auto=','rd.systemd.getty_auto=')) for x in cmd):
            active=_boot_words(ACTIVE_CONSOLES,256)
            require(active==(['tty1','ttyS0'] if serial else ['tty1']),'kernel active consoles disagree with boot')
            require(row(g)==[str(g),'directory',0o755] and row(v)[1:3]==['file',0o644] and row(gen)[1:3]==['file',0o755],
                    'unverified generated root, serial template or getty generator')
            trusted_directory(g,uid);watch(g);watch(v);watch(gen)
            _boot_bound_source(v,row(v),uid);_boot_bound_source(gen,row(gen),uid)
            require(not any(os.path.lexists(p) for p in GETTY_OVERRIDES),'unreviewed getty generator override')
            if closed:
                require(not os.path.lexists(d) and row(d) is None,'unexpected console edge on closed tty1 boot')
            else:
                watch(d);watch(l);trusted_directory(d,uid)
                require(row(d)==[str(d),'directory',0o755] and row(l)==[str(l),'link',str(v),row(v)[3]] and
                        os.readlink(l)==str(v) and l.resolve(strict=True)==v and {p.name for p in d.iterdir()}=={l.name},
                        'unverified generated ttyS0 edge, target or additional getty wants')
                drop.update((str(d),str(l)));expected[l.name]=v
            replace[str(g)]=row(g)+['measured-tty1-rescue-ttyS0-normal/1']
    if expected and not rescue:_boot_effective(expected)
    require(all(stamp(path.lstat())==st for path,st in guards.items()),'generated unit inputs changed during inspection')
    return [replace.get(r[0],r) for r in rows if r[0] not in drop]


def _scope_query(argv):
    env={'LC_ALL':'C','PATH':os.defpath,'HOME':'/nonexistent','SYSTEMD_PAGER':'cat','DOCKER_CONFIG':'/nonexistent'}
    try:r=subprocess.run(argv,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,cwd='/',env=env,timeout=6,check=False)
    except subprocess.TimeoutExpired as e:raise Refused('timeout verifying the local runtime group; no ownership change') from e
    require(r.returncode==0 and 0<len(r.stdout)<=65536,'cannot positively identify the live runtime resource group')
    return r.stdout.decode('ascii')


def _docker_scope_owners(ids):
    # Query the local daemon once, exposing *only* its identity, resource settings and PID. No environment/mount/credential data.
    fields=('.Id','.Name','.State.Status','.State.Running','.State.Pid','(index .Config.Labels "com.docker.compose.project")',
            '(index .Config.Labels "com.docker.compose.service")','.HostConfig.Memory','.HostConfig.MemorySwap','.HostConfig.PidsLimit')
    fmt='['+','.join('{{json '+field+'}}' for field in fields)+']'
    trusted_directory(DOCKER_SOCKET.parent,0);s=DOCKER_SOCKET.lstat()
    require(stat.S_ISSOCK(s.st_mode) and s.st_uid==0 and not s.st_mode&0o002,'untrusted local Docker socket')
    lines=_scope_query(('/usr/bin/docker','--host=unix:///run/docker.sock','container','inspect','--format',fmt,'--',*sorted(ids))).splitlines()
    records={}; names=set()
    for line in lines:
        v=decode(line);require(type(v) is list and len(v)==10,'unknown Docker scope identity')
        cid,name,status,running,pid,project,service,mem,swap,lim=v
        require(cid in ids and cid not in records and name in COMPOSE_SERVICES and name not in names and COMPOSE_SERVICES[name]==service and
                project=='gf3' and status=='running' and running is True and type(pid) is int and pid>1 and type(mem) is int and
                type(swap) is int and (lim is None or type(lim) is int),'other or non-running Docker group cannot be treated as GF3 accounting')
        profile=('stock' if mem==swap==0 and lim in (None,0) else 'bounded' if mem==swap==1<<30 and lim==192 else None)
        require(profile is not None,'unqualified Docker runtime resource constraints')
        records[cid]=(pid,profile);names.add(name)
    require(set(records)==ids and stamp(DOCKER_SOCKET.lstat())==stamp(s),'Docker socket or exact container set changed')
    return records


def _scope_manager(groups):
    data=_scope_query(('/usr/bin/systemctl','--system','show','--all',*('--property='+k for k in OCI_EFFECTIVE),'--',*sorted(groups)))
    docs={}
    for block in data.strip().split('\n\n'):
        d=pairs(line.split('=',1) for line in block.splitlines());name=d.get('Id')
        require(set(d)==set(OCI_EFFECTIVE) and name in groups and name not in docs,'unknown or repeated systemd runtime group')
        docs[name]=d
    require(set(docs)==groups,'incomplete systemd runtime group identity');return docs


def _scope_process(pid,name):
    root=Path('/proc')/str(pid);f=(root/'stat').read_bytes().rsplit(b') ',1)
    require(len(f)==2 and len(f[1].split())>19 and f[1].split()[19].isdigit() and
            (root/'cgroup').read_bytes()==('0::/system.slice/'+name+'\n').encode('ascii'),'container init is not in the exact kernel scope')
    return f[1].split()[19]


def _scope_files(name,profile,raw,manager):
    # raw is the full independently opened original stock inventory of this subtree, not a witness supplied by Docker.
    cid=DOCKER_GROUP.fullmatch(name).group(1);fp=TRANSIENT/name;dd=TRANSIENT/(name+'.d');pins=OCI_RESOURCE_FILES.get(profile)
    require(pins is not None,'no independently qualified resource-file profile')
    want={str(fp)}|({str(dd),*(str(dd/k) for k in pins)} if pins else set())
    require(set(raw)==want and (not pins or raw[str(dd)]==[str(dd),'directory',0o755]),'unreviewed or missing resource drop-in')
    expected={k:'' for k in OCI_EFFECTIVE}
    expected.update(Id=name,Names=name,LoadState='loaded',ActiveState='active',SubState='running',Transient='yes',NeedDaemonReload='no',
                    ControlGroup='/system.slice/'+name,Slice='system.slice',FragmentPath=str(fp),Requires='system.slice',After='system.slice',
                    FailureAction='none',SuccessAction='none',StartLimitAction='none',JobTimeoutAction='none',DefaultDependencies='no',Delegate='yes',
                    IOAccounting='yes',MemoryAccounting='yes',TasksAccounting='yes',StopWhenUnneeded='no',RefuseManualStart='no',RefuseManualStop='no',
                    OOMPolicy='continue',UnitFileState='transient')
    dropped=manager['DropInPaths'].split();require(len(dropped)==len(pins) and set(dropped)=={str(dd/k) for k in pins},'foreign effective systemd drop-in')
    require({**manager,'DropInPaths':''}==expected,'unexpected effective systemd dependency or scheduling action')
    nodes=[]
    if pins:
        st=dd.lstat();require(st.st_uid==0 and stat.S_ISDIR(st.st_mode) and stat.S_IMODE(st.st_mode)==0o755 and {x.name for x in dd.iterdir()}==set(pins),'untrusted OCI resource directory');nodes.append((dd,stamp(st)))
    else:require(not os.path.lexists(dd),'unexpected OCI drop-in directory')
    for f in (fp,*(dd/k for k in pins)):
        st=f.lstat();v=sealed_read(f,0,8192);sha=hashlib.sha256(v).hexdigest()
        require(stamp(st)==stamp(f.lstat()) and raw[str(f)]==[str(f),'file',0o644,sha],'physical resource file changed or is not the measured type')
        if f==fp:
            token=cid.encode('ascii');require(v.count(token)==1 and hashlib.sha256(v.replace(token,b'0'*64)).hexdigest()==OCI_FRAGMENT_SHA256,
                                              'not the complete known OCI accounting fragment')
        else:require(sha==pins[f.name],'unreviewed OCI resource drop-in contents')
        nodes.append((f,stamp(st)))
    return nodes


def _stable_scheduler_rows(raw,*,rescue):
    groups={}; omitted=set()
    for row in raw:
        p=Path(row[0])
        if TRANSIENT not in p.parents:continue
        base=p.relative_to(TRANSIENT).parts[0].removesuffix('.d');m=DOCKER_GROUP.fullmatch(base)
        if m is None:continue
        # All rows, including unknown nested paths, are given to the verifier.
        require(str(p) not in omitted,'repeated runtime resource path');groups.setdefault(base,{})[str(p)]=row;omitted.add(str(p))
    def kernel_names():
        if not SYSTEM_SLICE.exists():return set()
        return {p.name for p in SYSTEM_SLICE.iterdir() if DOCKER_GROUP.fullmatch(p.name)}
    require(kernel_names()==set(groups),'unpaired live kernel group or systemd transient file')
    if not groups:return raw  # rescue and stopped hosts require neither a Docker socket nor running Docker
    require(not rescue and len(groups)<=len(COMPOSE_SERVICES),'unexpected Docker groups while commissioning or unknown extra process')
    owners=_docker_scope_owners({DOCKER_GROUP.fullmatch(name).group(1) for name in groups});docs=_scope_manager(set(groups));guards=[];pids=[]
    for name,rows in groups.items():
        pid,profile=owners[DOCKER_GROUP.fullmatch(name).group(1)];pids.append((pid,name,_scope_process(pid,name)))
        guards+=_scope_files(name,profile,rows,docs[name])
    require(all(stamp(p.lstat())==st for p,st in guards) and all(_scope_process(pid,name)==start for pid,name,start in pids) and kernel_names()==set(groups),
            'Docker resource identities changed while checking stable scheduler admission')
    return [row for row in raw if row[0] not in omitted]


def _mount_rows(raw):
    require(0<len(raw)<=2<<20 and raw.endswith(b'\n'),'unbounded runtime mount observation')
    for line in raw.splitlines():
        head,sep,tail=line.partition(b' - ');fields=head.split(b' ');suffix=tail.split(b' ')
        require(sep and len(fields)>=6 and fields[0].isdigit() and fields[1].isdigit() and
                re.fullmatch(rb'[0-9]+:[0-9]+',fields[2]) and len(suffix)>=3,'unknown runtime mount observation')
        yield int(fields[0]),tuple(map(int,fields[2].split(b':'))),fields[3],fields[4],suffix[0]


def _transient_mount_guard(raw):
    # /run itself is ordinarily a tmpfs. The protected unit lookup subtree
    # must not be a separate mount (including a same-device bind mount).
    root=os.fsencode(TRANSIENT);parent=os.fsencode(TRANSIENT.parent)
    for _,_,_,mount,_ in _mount_rows(raw):
        require(mount not in (root,parent) and not mount.startswith(root+b'/'),'substituted transient runtime mount')


def _cgroup_mount_guard(raw):
    parent=os.fsencode(SYSTEM_SLICE.parent);child=os.fsencode(SYSTEM_SLICE);candidates=[]
    for mid,dev,source,mount,typ in _mount_rows(raw):
        require(mount!=child and not mount.startswith(child+b'/'),'substituted system slice mount')
        if mount==parent:candidates.append((mid,dev,source,typ))
    require(len(candidates)==1 and candidates[0][2:]==(b'/',b'cgroup2'),'actual system cgroup2 mount required')
    return candidates[0][:2]


def _runtime_dir_identity(path,*,stable_contents=False):
    before=path.lstat()
    fd=os.open(path,os.O_PATH|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        actual=os.fstat(fd)
        identity=lambda a:stamp(a) if stable_contents else stamp(a)[:5]
        require(stat.S_ISDIR(actual.st_mode) and identity(before)==identity(actual)==identity(path.lstat()),
                'runtime directory identity changed')
        with Path('/proc/self/fdinfo',str(fd)).open('rb') as f:raw=f.read(8193)
        ids=[line.split(':',1)[1].strip() for line in raw.decode('ascii').splitlines() if line.startswith('mnt_id:')]
        require(0<len(raw)<=8192 and len(ids)==1 and ids[0].isdigit(),'unknown runtime directory mount identity')
        return actual,int(ids[0])
    finally:os.close(fd)


def _transient_root_custody(*, uid=0, gid=0):
    # Defaults are the real fixed root owner. Private filesystem tests bind
    # these parameters directly, never through an operator input or argv.
    trusted_directory(TRANSIENT.parent,uid)
    with Path('/proc/self/mountinfo').open('rb') as f:_transient_mount_guard(f.read((2<<20)+1))
    parents=[_runtime_dir_identity(p) for p in TRANSIENT.parents]
    require(len(parents)>=2 and parents[0][1]==parents[1][1] and
            all(a.st_uid in (0,uid) and not a.st_mode&0o022 for a,_ in parents),
            'untrusted transient runtime parent custody')
    # Only the real immediate parent stamp is needed when absence is signed:
    # appearance/removal during admission must not be hidden by that absence.
    ancestors=tuple((stamp(a)[:5],mount) for a,mount in parents)
    try:root=TRANSIENT.lstat()
    except FileNotFoundError:return ancestors,None,stamp(parents[0][0])
    actual,mount=_runtime_dir_identity(TRANSIENT,stable_contents=True)
    require(stamp(actual)==stamp(root) and stat.S_IMODE(actual.st_mode)==0o755 and
            actual.st_uid==uid and actual.st_gid==gid and mount==parents[0][1] and
            actual.st_dev==parents[0][0].st_dev,'untrusted transient runtime root')
    return ancestors,(stamp(actual),mount),None


def _empty_docker_kernel_scopes(*, uid=0):
    # Unlike a missing cgroup root, this is a positive observation of the
    # actual system slice during closed rescue commissioning.
    trusted_directory(SYSTEM_SLICE,uid)
    with Path('/proc/self/mountinfo').open('rb') as f:mid,dev=_cgroup_mount_guard(f.read((2<<20)+1))
    parent,pmid=_runtime_dir_identity(SYSTEM_SLICE.parent);actual,smid=_runtime_dir_identity(SYSTEM_SLICE,stable_contents=True)
    require(pmid==smid==mid and (os.major(parent.st_dev),os.minor(parent.st_dev))==dev and
            actual.st_dev==parent.st_dev and actual.st_uid==uid and
            not any(DOCKER_GROUP.fullmatch(p.name) for p in SYSTEM_SLICE.iterdir()) and
            stamp(actual)==stamp(SYSTEM_SLICE.lstat()),'unknown or live kernel groups with absent transient root')
    return stamp(parent)[:5],stamp(actual),mid,dev


def scheduler_inventory(*, uid=0, roots=SCHED_DIRS, at_spools=AT_SPOOLS, jobs=EMPTY_JOBS, rescue=False):
    return scheduler_profile_digest(_scheduler_inventory_rows(uid=uid,roots=roots,at_spools=at_spools,jobs=jobs,rescue=rescue))


def _scheduler_inventory_rows(*, uid=0, roots=SCHED_DIRS, at_spools=AT_SPOOLS, jobs=EMPTY_JOBS, rescue=False):
    present=TRANSIENT in roots
    before=_transient_root_custody() if present else None
    raw=scheduler_raw_observation_rows(uid=uid,roots=roots,at_spools=at_spools,jobs=jobs,rescue=rescue)
    canonical_boot=_stock_boot_slots(raw,uid=uid,rescue=rescue)
    if not present:return canonical_boot
    rows=_stable_scheduler_rows(canonical_boot,rescue=rescue)
    path=str(TRANSIENT);root_rows=[r for r in raw if r[0]==path]
    require(len(root_rows)==1,'missing or repeated transient runtime root')
    # Real Ubuntu 26.04, systemd 259.9 (KVM run 51608229879, artifact
    # 17778171466) proved the exact sole difference: absent in rescue and
    # directory 0755 in normal. unit_make_transient creates it lazily.
    # Sign the lookup slot, never fictitious files or an omitted child.
    missing=before[1] is None
    if missing:
        require(rescue and root_rows==[[path,'absent']] and not any(TRANSIENT in Path(r[0]).parents for r in raw),
                'absent transient root outside closed rescue or with child observations')
        kernel=_empty_docker_kernel_scopes()
    else:require(root_rows==[[path,'directory',0o755]],'transient runtime root observation differs')
    rows=[[path,'transient-root-slot/1',0o755] if row[0]==path else row for row in rows]
    _quiet_scheduler(at_spools,jobs,rescue=rescue)  # after the actual runtime and scope cross-checks
    if missing:require(kernel==_empty_docker_kernel_scopes(),'closed rescue kernel view changed during admission')
    require(before==_transient_root_custody(),'transient unit directory changed during admission')
    return rows


def scheduler_raw_observation_rows(*, uid=0, roots=SCHED_DIRS, at_spools=AT_SPOOLS, jobs=EMPTY_JOBS, rescue=False):
    """Fingerprint reviewed local scheduling configuration; never execute/read out its commands.

    Full operator-authority scope is established by independent site review of this inventory,
    including transitive site-owned scripts, not by guessing a process name or a command substring.
    Delayed jobs in at or the systemd transaction queue are never grandfathered in.
    """
    _quiet_scheduler(at_spools,jobs,rescue=rescue)
    rows=[]; total=0
    def visit(path):
        nonlocal total
        require(len(rows) < 12000, "scheduler inventory exceeds the reviewed cap")
        # Only admission-tree inputs may vary here. A logind session scope cannot schedule ExecStart.
        if path.parent == Path("/run/systemd/transient") and re.fullmatch(r"session-[0-9]+\.scope",path.name):
            require(path.is_file() and not path.is_symlink() and path.lstat().st_uid == 0,
                    "unknown transient session scope")
            return
        if path == Path("/etc/systemd/system/default.target"):
            require(path.is_symlink() and path.resolve(strict=True) in
                    {Path("/usr/lib/systemd/system")/(n+".target") for n in ("rescue","emergency","multi-user","graphical")},
                    "unknown default startup target")
            return  # the separate installer checks this safety latch and never rewrites it
        try:
            a=path.lstat()
        except FileNotFoundError:
            rows.append([str(path),"absent"]);return
        require(a.st_uid in {0, uid}, "scheduler input has a non-administrative owner")
        mode=stat.S_IMODE(a.st_mode)
        if stat.S_ISLNK(a.st_mode):
            # A symlink can point outside the scanned dirs; pin its *target bytes* as well as its spelling.
            dest=path.resolve(strict=True)
            require(dest == Path("/dev/null") or dest.is_file() or
                    (dest.is_dir() and any(dest == r or r in dest.parents for r in roots)),
                    "unknown scheduler link target")
            target=None
            if dest.is_file() and dest != Path("/dev/null"):
                raw=sealed_read(dest,uid,2<<20); total+=len(raw);target=hashlib.sha256(raw).hexdigest()
            rows.append([str(path),"link",os.readlink(path),target])
        elif stat.S_ISDIR(a.st_mode):
            require(not mode & 0o022 or path == Path("/var/spool/cron/crontabs") and mode == 0o1730,
                    "writable scheduler configuration directory")
            rows.append([str(path),"directory",mode])
            for item in sorted(path.iterdir(),key=lambda x:x.name):
                visit(item)
        elif stat.S_ISREG(a.st_mode):
            raw=_scheduler_file_bytes(path,uid,a)
            total+=len(raw);rows.append([str(path),"file",mode,hashlib.sha256(raw).hexdigest()])
        else:
            raise Refused("unknown scheduler file type")
        require(total<=96<<20,"scheduler inventory exceeds byte limit")
        require(stamp(path.lstat()) == stamp(a), "scheduler path changed during inspection")
    for root in roots: visit(root)
    return rows


def checked_alias(alias, menu_path, uid, allowed_bytes):
    # A writable parent or an indirect symlink permits enrollment now and an ungated launcher later.
    trusted_directory(alias.parent,uid)
    info=alias.lstat()
    if stat.S_ISLNK(info.st_mode):
        link=os.readlink(alias)
        dest=Path(os.path.normpath(os.path.join(alias.parent,link)))
        require(info.st_uid==uid and info.st_nlink==1 and dest==menu_path and
                alias.resolve(strict=True)==menu_path and stamp(alias.lstat())==stamp(info),
                "unsupported or alternate v1 operator command")
        return True
    require(sealed_read(alias,uid,256<<10) in allowed_bytes,"unsupported or alternate v1 operator command")
    return False


# Stock producer for the only admitted v2 startup mounts. No caller path or signer selection.
STARTUP_ROOT = Path("/etc/gfctl-v2-managed-hooks/startup")
STARTUP_KEY = Path("/etc/gfctl-v2-managed-hooks/trust/startup-profile")
STARTUP_NS = "gf3-single-host-managed-startup-v1"
STARTUP_ID = "gf3-managed-startup-site"
STARTUP_SCOPE = "existing-gf3-data;two-readonly-binds;normal-verify-only"
STARTUP_DB = Path("/var/lib/docker/volumes/gf3-data/_data/SQLite.db")
CATALOG_SQL = ("SELECT type,name,tbl_name,sql FROM main.sqlite_schema WHERE substr(lower(name),1,7) <> 'sqlite_' "
               "AND name <> '__EFMigrationsLock' ORDER BY type COLLATE BINARY,name COLLATE BINARY")


def _startup_catalog(file, *, fenced=False):
    """Same byte framing as GF3 VerifyAsync; never create a WAL/SHM at the privileged boundary."""
    import sqlite3
    from contextlib import closing
    info=file.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink==1 and 0<info.st_size<=512<<20,"unexpected SQLite database")
    for suffix in ("-wal","-shm","-journal"):
        p=file.with_name(file.name+suffix)
        if os.path.lexists(p):
            x=p.lstat(); require(stat.S_ISREG(x.st_mode) and x.st_nlink==1,"unsafe SQLite sidecar")
    wal=file.with_name(file.name+"-wal"); shm=file.with_name(file.name+"-shm")
    require(not os.path.lexists(file.with_name(file.name+"-journal")),"rollback journal prevents profile admission")
    fd=os.open(file,os.O_NOFOLLOW|os.O_RDONLY|os.O_CLOEXEC)
    with os.fdopen(fd,"rb") as f:
        require(os.path.samestat(info,os.fstat(f.fileno())),"SQLite name changed")
        header=f.read(20)
    immutable=fenced and (not wal.exists() or wal.stat().st_size==0)
    require(header[:16]==b"SQLite format 3\0" and header[18:20] in (b"\1\1",b"\2\2")
            and (header[18:20]!=b"\2\2" or immutable or (wal.exists() and shm.exists() and shm.stat().st_size>0)),
            "no safe SQLite read-only snapshot")
    schema=hashlib.sha256(b"gfctl-sqlite-catalog-v1\0"); history=hashlib.sha256(b"gfctl-sqlite-history-v1\0")
    def frame(h,v):
        if v is None: h.update(b"\xff"*4);return
        require(type(v) is str and len(v)<=2<<20,"unexpected catalog value")
        x=v.encode("utf-8");h.update(len(x).to_bytes(4,"big")+x)
    def ddl(s):
        if s is None:return s
        out=[]; quoted=None; i=0
        while i<len(s):
            c=s[i]
            if quoted:
                if c==quoted:
                    if i+1<len(s) and s[i+1]==quoted and quoted!="]": out.append(c);i+=1
                    else: quoted=None
            elif c in ("'",'"',chr(96),"["):quoted="]" if c=="[" else c
            elif c=="\r" and i+1<len(s) and s[i+1]=="\n":i+=1;c="\n"
            out.append(c);i+=1
        return "".join(out)
    uri=file.as_uri()+"?mode=ro"+("&immutable=1" if immutable else "")
    with closing(sqlite3.connect(uri,uri=True,timeout=1)) as db:
        deadline=time.monotonic()+30
        db.set_progress_handler(lambda:int(time.monotonic()>deadline),10000)
        db.execute("PRAGMA trusted_schema=OFF"); db.execute("PRAGMA query_only=ON"); db.execute("BEGIN")
        before=db.execute("PRAGMA data_version").fetchone()[0]
        if db.execute("SELECT 1 FROM sqlite_schema WHERE name='__EFMigrationsLock'").fetchone():
            require(not db.execute('SELECT 1 FROM "__EFMigrationsLock" LIMIT 1').fetchone(),"active EF lock")
        ids=db.execute('SELECT MigrationId FROM "__EFMigrationsHistory" ORDER BY MigrationId COLLATE BINARY LIMIT 4097').fetchall()
        require(0<len(ids)<=4096 and len(set(ids))==len(ids),"invalid EF migration sequence")
        for (mid,) in ids:
            require(type(mid) is str and re.fullmatch(r"[0-9]{14}_[A-Za-z0-9_]{1,160}",mid),"invalid EF migration")
            frame(history,mid)
        for i,row in enumerate(db.execute(CATALOG_SQL)):
            require(i<16384,"catalog limit reached")
            for j,v in enumerate(row): frame(schema,ddl(v) if j==3 else v)
        db.rollback(); require(db.execute("PRAGMA data_version").fetchone()[0]==before,"SQLite changed during read")
    require(os.path.samestat(info,file.lstat()),"SQLite name changed during observation")
    if immutable:
        require(stamp(info)==stamp(file.lstat()) and (not wal.exists() or wal.stat().st_size==0),
                "fenced database changed during inspection")
    return schema.hexdigest(),history.hexdigest()


def read_startup_site(control, request, target, db, vol, *, fds, before, stage,
                      root=STARTUP_ROOT, key=STARTUP_KEY, fixed_db=STARTUP_DB):
    """Only callable from an already-admitted stock child while BOTH original flocks are held."""
    control._app_locks_held(fds)
    state,row=control._owned(request)
    require(state["owner"]=="v2" and row["action"]=="deploy" and row["target"]==target and matches(target,40)
            and matches(before,40) and row["generation"]==state["generation"] and row["status"] in {"running","live-intent"}
            and row.get("ingress_sha256")==control.current_v2_ingress() and stage in {"before","fenced-before","fenced-after","after"}
            and db==fixed_db and vol=="gf3-data","no exact current managed startup lease")
    uid=control.uid
    raw=sealed_read(root/"profile.json",uid,16384,private=True)
    verify_site_signature(raw,sealed_read(root/"profile.json.sig",uid,8192),key,uid=uid,principal=STARTUP_ID,namespace=STARTUP_NS)
    d=decode(raw)
    machine=sealed_read(control.machine,uid,64).decode("ascii").strip()
    require(matches(machine,32),"invalid site machine")
    fixed={"kind":STARTUP_NS+"/1","scope":STARTUP_SCOPE,"machine_sha256":hashlib.sha256(("gf3-same-host-release-v1:"+machine).encode("ascii")).hexdigest(),
           "boot":control.boot_id(),"owner":"v2","generation":state["generation"],"review":state["review"],
           "before":before,"target":target,"volume":"gf3-data"}
    digests=("before_schema","expected_schema","before_history","expected_history","stamp_sha256","qualification_sha256")
    nodes=("volume_inode","database_inode","marker_inode","generation_file_inode","volume_file_inode")
    require(type(d) is dict and set(d)==set(fixed).union(digests,nodes,{"volume_uid","issued","expires"})
        and all(type(d[k]) is type(v) and d[k]==v for k,v in fixed.items()) and all(matches(d[k],64) for k in digests)
        and all(type(d[k]) is list and len(d[k])==2 and all(type(x) is int and x>0 for x in d[k]) for k in nodes)
        and type(d["volume_uid"]) is int and 0<=d["volume_uid"]<2**32 and type(d["issued"]) is type(d["expires"]) is int
        and 0<d["issued"]<=int(control.now())<d["expires"]<=d["issued"]+86400 and canonical(d)+b"\n"==raw,
        "signed profile does not bind this host, boot, generation and release")
    qualification=sealed_read(root/"qualification.json",uid,16384,private=True)
    verify_site_signature(qualification,sealed_read(root/"qualification.json.sig",uid,8192),key.parent/"startup-qualification",
        uid=uid,principal="gf3-managed-startup-publisher",namespace="gf3-single-host-startup-qualification-v1",role="publisher")
    require(sealed_read(key.parent/"site",uid,512).split()[-1]!=sealed_read(key.parent/"publisher",uid,512).split()[-1],
            "site and release qualification must not share a public key")
    q=decode(qualification)
    require(hashlib.sha256(qualification).hexdigest()==d["qualification_sha256"] and type(q) is dict and set(q)=={
        "kind","before","target","before_schema","expected_schema","before_history","expected_history","normal","release_image_id","release_tree","platform_digest","config_digest","id_semantics","rootfs_sha256"} and
        q["kind"]=="gf3-startup-observed-qualification/1" and all(q[k]==d[k] for k in ("before","target","before_schema","expected_schema","before_history","expected_history"))
        and q["normal"]=="observed-existing-enrolled-volume-verify-only" and matches(q["release_tree"],40)
        and all(type(q[k]) is str and q[k].startswith("sha256:") and matches(q[k][7:],64) for k in ("release_image_id","platform_digest","config_digest"))
        and q["platform_digest"]!=q["config_digest"] and matches(q["rootfs_sha256"],64) and
        ((q["id_semantics"]=="config-id-match" and q["release_image_id"]==q["config_digest"]) or
         (q["id_semantics"]=="descriptor-platform-id" and q["release_image_id"]==q["platform_digest"])),
        "no site-bound qualified verify-only startup subject")
    def id2(st):return [st.st_dev,st.st_ino]
    trusted_directory(db.parent.parent,uid)
    v=db.parent.lstat();x=db.lstat()
    require(stat.S_ISDIR(v.st_mode) and v.st_uid==d["volume_uid"] and not v.st_mode&0o022 and id2(v)==d["volume_inode"]
            and stat.S_ISREG(x.st_mode) and x.st_nlink==1 and id2(x)==d["database_inode"],"registered volume or DB changed")
    files={}
    for name,pin in (("enrolled-generation","generation_file_inode"),("enrolled-volume","volume_file_inode")):
        path=root/name; value=sealed_read(path,uid,64)
        st=path.lstat()
        require(id2(st)==d[pin] and stat.S_IMODE(st.st_mode) in {0o444,0o644},"unreadable or replaced startup source")
        files[name]=value
    token=files["enrolled-volume"]
    require(files["enrolled-generation"] in (b"v2",b"v2\n") and re.fullmatch(rb"[0-9a-f]{32}\n?",token)
            and hashlib.sha256(token.removesuffix(b"\n")).hexdigest()==d["stamp_sha256"],"wrong pinned enrollment contents")
    marker=db.parent/".gfctl-volume-id"
    fd=os.open(marker,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    with os.fdopen(fd,"rb") as f:
        m=os.fstat(f.fileno())
        require(id2(m)==d["marker_inode"] and stat.S_ISREG(m.st_mode) and m.st_nlink==1 and m.st_uid==uid
                and stat.S_IMODE(m.st_mode) in {0o444,0o644} and f.read(65).removesuffix(b"\n")==token.removesuffix(b"\n")
                and stamp(m)==stamp(marker.lstat()),"wrong physical enrolled-volume marker")
    pair=_startup_catalog(db,fenced=stage.startswith("fenced-"))
    expected=((d["before_schema"],d["before_history"]) if stage in {"before","fenced-before"} else
              (d["expected_schema"],d["expected_history"]))
    require(pair==expected and id2(v)==id2(db.parent.lstat()) and id2(x)==id2(db.lstat()) and
            state["active"]==request and row["ingress_sha256"]==control.current_v2_ingress(),"live schema/EF or admission drift")
    return {"schema":d["expected_schema"],"before_schema":d["before_schema"],"before_history":d["before_history"],
            "expected_history":d["expected_history"],"source_root":str(root),"target":target,
            "release_tree":q["release_tree"],**{k:q[k] for k in ("release_image_id","platform_digest","config_digest","id_semantics","rootfs_sha256")},"site_sha256":hashlib.sha256(raw).hexdigest()}


# The signed legacy cold record remains historical. This is a different, explicit successor authorization.
SUCCESSOR_KIND = "gf3-same-host-normal-scheduler-successor/1"
SUCCESSOR_SCOPE = "existing-v1-generation0;preserve-current-data-and-slot;no-handover"
SUCCESSOR_NS = "gf3-same-host-normal-scheduler-successor-v1"
SUCCESSOR_KEY_ID = "gf3-hook-site"
PREDECESSOR_SOURCE = "c83ffed259fce347d84163a9217dc59373238e6d"
PREDECESSOR_CONTROL = "7746d47b99165e766d23a7d841c9bf7fc3062b7cdf49349998fa302efb6d6126"
PREDECESSOR_KIT = "86c23ab483157998073469f4eafd1cf06a927ee8f1d6ca80f80d9a05a44c5e21"
PREDECESSOR_SLOT = "f455c6e60225f028ecb2bfd6e7659ef323896f80018d2a5b8c56fa37b2f6c7cf"

def _successor_limits(d):
    require(type(d.get("issued")) is int and type(d.get("expires")) is int and
            0<d["issued"]<d["expires"]<=d["issued"]+300, "invalid signed successor/cold lease")

def _successor_boot(v):
    return type(v) is str and re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}",v) and any(c not in "0-" for c in v)

def verify_normal_successor_signature(raw,sig,uid):
    # Reuse the previously enrolled site key; never accept an input key, an operator key, or a stale cold signature.
    key=sealed_read(COLD_KEY.parent/"site",uid,512)
    prefix=b'gf3-hook-site namespaces="gf3-same-host-managed-hooks-site-v1" ssh-ed25519 '
    require(key.startswith(prefix) and re.fullmatch(rb"[A-Za-z0-9+/]{68}\n",key[len(prefix):])
            and sig.startswith(b"-----BEGIN SSH SIGNATURE-----\n"),"unsupported normal-successor authority")
    authority=(SUCCESSOR_KEY_ID+' namespaces="'+SUCCESSOR_NS+'" ssh-ed25519 ').encode("ascii")+key[len(prefix):]
    _verify_purpose_signature(raw,sig,authority,SUCCESSOR_KEY_ID,SUCCESSOR_NS)

def normal_successor_ingress(control,review,menu_sha,old,raw):
    # Caller has already verified the historical cold signature, wrapper, known original and protected alias.
    require(type(old) is dict and set(old)=={"kind","scope","review","menu_sha256","scheduler_sha256","request","issued","expires","publishing_boot"}
            and old["kind"]=="gf3-same-host-cold-commission/3" and old["scope"]==COLD_SCOPE and old["menu_sha256"]==menu_sha
            and matches(old["scheduler_sha256"],64) and matches(old["request"],32) and old["request"]!="0"*32
            and _successor_boot(old["publishing_boot"]) and canonical(old)+b"\n"==raw,
            "unrecognized historical cold enrollment")
    _successor_limits(old)
    policy=decode(sealed_read(control.policy,control.uid,8192,private=True))
    previous={**policy,"source":PREDECESSOR_SOURCE,"sha256":{**policy["sha256"],"control":PREDECESSOR_CONTROL}}
    require(digest(policy)==review and policy["source"]!=PREDECESSOR_SOURCE and policy["sha256"]["control"]!=PREDECESSOR_CONTROL and
            digest(previous)==old["review"],"not the exact single-hook c83 predecessor on this machine")
    his=sealed_read(control.state.parent/"gfctl-operator-publication.json",control.uid,1024,private=True)
    require(his==canonical({"kind":"gf3-one-host-publication/1","cold_sha256":hashlib.sha256(raw).hexdigest(),
                  "publishing_boot":old["publishing_boot"],"request":old["request"]})+b"\n","missing exact historical completed publication")
    p=control.state.parent/"gfctl-scheduler-successor.json"
    subject=sealed_read(p,control.uid,8192,private=True)
    sig=sealed_read(p.with_suffix(".json.sig"),control.uid,2048,private=True)
    verify_normal_successor_signature(subject,sig,control.uid)
    g=decode(subject)
    # The signed startup permit is public evidence. Preserve its original root custody and read-only or private mode.
    # Do not require rewriting a root:root 0400 historical input merely to read its independently signed bytes.
    anchor=STARTUP_ROOT.parent/"inbox"/"startup-identity"/"initial.json";st=anchor.lstat()
    require(st.st_gid in {0,control.uid} and not st.st_mode&0o7022 and
            not {"system.posix_acl_access","system.posix_acl_default"}.intersection(os.listxattr(anchor,follow_symlinks=False)),
            "untrusted startup-anchor custody")
    initial=sealed_read(anchor,control.uid,8192)
    require(stamp(st)==stamp(anchor.lstat()),"startup anchor changed during successor verification")
    fixed={"kind":SUCCESSOR_KIND,"scope":SUCCESSOR_SCOPE,"from_source":PREDECESSOR_SOURCE,"to_source":policy["source"],
        "from_review":old["review"],"to_review":review,"old_request":old["request"],"old_boot":old["publishing_boot"],
        "old_cold_sha256":hashlib.sha256(raw).hexdigest(),"old_publication_sha256":hashlib.sha256(his).hexdigest(),
        "old_scheduler_sha256":old["scheduler_sha256"],"scheduler_sha256":scheduler_inventory(uid=control.uid),
        "from_kit":PREDECESSOR_KIT,"kept_slot":PREDECESSOR_SLOT,"startup_anchor":hashlib.sha256(initial).hexdigest(),
        "machine":policy["machine_sha256"]}
    require(type(g) is dict and set(g)==set(fixed)|{"request","repair_boot","observed_v3","to_kit","issued","expires"}
            and canonical(g)+b"\n"==subject and all(g[k]==v for k,v in fixed.items()) and
            matches(g["request"],32) and g["request"] not in {"0"*32,old["request"]} and
            _successor_boot(g["repair_boot"]) and g["repair_boot"]!=old["publishing_boot"] and
            matches(g["observed_v3"],64) and matches(g["to_kit"],64) and g["to_kit"]!=PREDECESSOR_KIT and
            control.boot_id()!=old["publishing_boot"],"normal-successor scheduler or documented chain differs")
    _successor_limits(g)
    return hashlib.sha256(subject).hexdigest()


def qualified_ingress(control):
    review,files=control.reviewed_tools()
    require(files["menu"] == MENU_WRAPPER, "stock menu does not use the protected operator entry")
    original=sealed_read(control.original_menu,control.uid,256<<10,private=True)
    original_hash=hashlib.sha256(original).hexdigest()
    require(original_hash in MENU_PINS, "unrecognized original v1 menu identity")
    checked_alias(LEGACY_ALIAS,control.files["menu"],control.uid,(MENU_WRAPPER,))
    p=control.state.parent/"gfctl-operator-enrollment.json"
    raw=sealed_read(p,control.uid,8192,private=True)
    sig=sealed_read(p.with_suffix(".json.sig"),control.uid,2048,private=True)
    verify_cold_signature(raw,sig,COLD_KEY,uid=control.uid)
    d=decode(raw)
    if type(d) is dict and d.get("kind")=="gf3-same-host-cold-commission/3":
        return normal_successor_ingress(control,review,original_hash,d,raw)
    alternate=control.state.parent/"gfctl-scheduler-successor.json"
    require(not os.path.lexists(alternate) and not os.path.lexists(alternate.with_suffix(".json.sig")),"conflicting native and successor grants")
    expected={"kind":COLD_KIND,"scope":COLD_SCOPE,"review":review,"menu_sha256":original_hash,
              "scheduler_sha256":scheduler_inventory(uid=control.uid)}
    require(type(d) is dict and set(d)==set(expected)|{"publishing_boot","request","issued","expires"} and
            all(d[k]==v for k,v in expected.items()) and matches(d["request"],32) and d["request"]!="0"*32
            and type(d["publishing_boot"]) is str and re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}",d["publishing_boot"])
            and d["publishing_boot"]!="00000000-0000-0000-0000-000000000000"
            and type(d["issued"]) is type(d["expires"]) is int and 0<d["issued"]<d["expires"]<=d["issued"]+300
            and canonical(d)+b"\n"==raw,"cold enrollment or reviewed scheduler inventory differs")
    published=decode(sealed_read(control.state.parent/"gfctl-operator-publication.json",control.uid,1024,private=True))
    require(published=={"kind":"gf3-one-host-publication/1","cold_sha256":hashlib.sha256(raw).hexdigest(),
                        "publishing_boot":d["publishing_boot"],"request":d["request"]},
            "no matching durable completed publisher receipt")
    require(control.boot_id()!=d["publishing_boot"],"cold boot after closing old operator ingress not yet observed")
    return hashlib.sha256(raw).hexdigest()


class Control:
    # Production callers use the fixed defaults. Tests supply a private fixture via Python, not argv/env.
    def __init__(self, *, uid=0, policy=POLICY, state=STATE, prepare=PREPARE, deploy=DEPLOY,
                 files=None, labs=LABS, machine=MACHINE, boot=BOOT, now=time.time, workload=None, candidate=None, ingress=None):
        self.uid, self.policy, self.state = uid, policy, state
        self.prepare, self.deploy = prepare, deploy
        self.files, self.labs = FILES if files is None else files, labs
        self.machine, self.boot, self.now = machine, boot, now
        self.workload = self.stock_workload if workload is None else workload
        self.candidate = self.stock_candidate if candidate is None else candidate
        self.entry = state.parent / "gfctl-operator-entry.lock"
        self.menu_journal = state.parent / "gfctl-v1-session.json"
        self.original_menu = state.parent / "gfctl-v1-menu.original"
        self.incomplete = state.parent / "gfctl-operator-commissioning.incomplete"
        self.ingress = self.verified_ingress if ingress is None else ingress

    def reviewed_tools(self):
        require(os.geteuid() == self.uid, "same-host root authority required")
        require(not os.path.lexists(self.incomplete), "operator commissioning is incomplete; both writers are closed")
        require(not any(os.path.lexists(p) for p in self.labs), "disposable LAB cannot enroll the same-host adapter")
        expected = decode(sealed_read(self.policy, self.uid, 8192, private=True))
        machine = sealed_read(self.machine, self.uid, 64).decode("ascii").strip()
        require(matches(machine, 32), "unknown same-host machine identity")
        machine_hash = hashlib.sha256(("gf3-same-host-release-v1:" + machine).encode("ascii")).hexdigest()
        require(type(expected) is dict and set(expected) == {"schema", "engine", "machine_sha256", "source", "sha256"}
                and expected["schema"] == 1 and type(expected["schema"]) is int and expected["engine"] == ENGINE
                and expected["machine_sha256"] == machine_hash and matches(expected["source"], 40)
                and type(expected["sha256"]) is dict and set(expected["sha256"]) == set(FILES),
                "missing or unsupported separately reviewed same-host engine")
        raw = {}
        for key, path in self.files.items():
            raw[key] = sealed_read(path, self.uid, 2 << 20)
            require(hashlib.sha256(raw[key]).hexdigest() == expected["sha256"][key],
                    "installed stock control path differs from review")
        return digest(expected), raw

    def verified_ingress(self):
        # The independent cold commissioning protocol never infers safety from an empty flock.
        return qualified_ingress(self)

    def menu_record(self):
        if not os.path.lexists(self.menu_journal):
            return None
        d=decode(sealed_read(self.menu_journal,self.uid,2048,private=True))
        base={"kind","request","generation","boot","result"}
        require(type(d) is dict and matches(d.get("request"),32) and type(d.get("generation")) is int
                and d["generation"]>=0 and type(d.get("boot")) is str
                and re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}",d["boot"]),
                "invalid protected v1 session receipt")
        if d.get("kind")=="gf3-v1-operator-session/1":
            require(set(d)==base and d["result"] in {"open","terminal-exit"},"invalid initial v1 session receipt")
        else:
            require(d.get("kind")=="gf3-v1-operator-session/2" and set(d)==base|{"review","ingress","before"}
                    and all(matches(d[k],64) for k in ("review","ingress","before"))
                    and d["result"] in {"no-command","command-possible","terminal-exit","reconciled-no-command"},
                    "invalid command-bound v1 session receipt")
        return d

    def menu_idle(self):
        d=self.menu_record()
        require(d is None or d["result"] in {"terminal-exit","reconciled-no-command"},
                "an interrupted v1 menu has an uncertain outcome; inspect without replay")

    def mark_v1_selection(self, environ):
        fd=environ.get(ENTRY_ENV);ticket=environ.get(TICKET_ENV);rid=environ.get(V1_SESSION_ENV)
        require(type(fd) is str and re.fullmatch(r"[3-9]|[1-9][0-9]{1,5}",fd) and matches(rid,32),
                "v1 selection lacks a retained session")
        self.verify_v1_fd(int(fd),ticket)
        d=self.menu_record()
        require(d is not None and d["kind"]=="gf3-v1-operator-session/2" and d["request"]==rid
                and d["result"] in {"no-command","command-possible"} and d["boot"]==self.boot_id()
                and ticket==d["boot"]+":"+str(d["generation"]), "v1 selection belongs to a different session")
        state=self.load()
        self.maintenance_idle()
        require(state["active"] is None and state["review"]==d["review"] and self.ingress()==d["ingress"],
                "v1 operation no longer has current host/queue admission")
        if d["result"]=="no-command":
            write_state(self.menu_journal,{**d,"result":"command-possible"})

    def reconcile_no_command(self,request):
        require(matches(request,32),"exact v1 session request required")
        with self.both_locks(switching=True):
            state=self.load();d=self.menu_record()
            require(d is not None and d["kind"]=="gf3-v1-operator-session/2" and d["request"]==request,
                    "no positively recorded v1 no-command session")
            if d["result"]=="reconciled-no-command":
                return {"request":request,"result":"reconciled-no-command","replayed_readback":True}
            require(d["result"]=="no-command" and state["owner"]=="v1" and state["active"] is None
                    and d["generation"]==state["generation"] and d["review"]==state["review"],
                    "legacy operation may have run; independent inspection required; no reconciliation")
            self.maintenance_idle()
            require(d["ingress"]==self.ingress() and d["before"]==self.workload() and d==self.menu_record(),
                    "reviewed operator admission or GF3 state changed; do not reconcile")
            for path in V1_BEFORE_WRITE_DIRS:trusted_directory(path,self.uid)
            write_state(self.menu_journal,{**d,"result":"reconciled-no-command"})
        return {"request":request,"result":"reconciled-no-command","replayed_readback":False}

    def current_v2_ingress(self):
        # Only admission/effect calls use this; read-only status and terminal receipt recovery do not.
        self.menu_idle()
        value = self.ingress()
        require(matches(value,64), "no current reviewed cold admission for a v2 operation")
        return value

    def verify_v1_fd(self, fd, ticket):
        verify_held(self.entry, fd, self.uid)
        data = self.load()
        require(data["owner"] == "v1" and ticket == self.boot_id() + ":" + str(data["generation"]),
                "legacy operator lease belongs to a different owner, generation or boot")
        return fd

    @contextmanager
    def legacy_session(self, environ, *, terminal):
        # Start before any waiting stock lock; there is no queue at the ownership boundary.
        fd_text, ticket = environ.get(ENTRY_ENV), environ.get(TICKET_ENV)
        if fd_text is not None or ticket is not None:
            require(type(fd_text) is str and re.fullmatch(r"[3-9]|[1-9][0-9]{1,5}", fd_text)
                    and type(ticket) is str, "malformed inherited v1 operator lease")
            fd = self.verify_v1_fd(int(fd_text), ticket)
            yield fd, ticket
            return
        require(terminal, "scheduled/non-interactive legacy entry has no admitted operator lease")
        with locked(self.entry, self.uid) as fd:
            data = self.load()
            require(data["owner"] == "v1" and data["active"] is None,
                    "legacy operator does not own control or prior work is unresolved")
            self.maintenance_idle()
            self.menu_idle()
            self.ingress()
            yield fd, self.boot_id() + ":" + str(data["generation"])

    def legacy_menu(self, arguments):
        require(tuple(arguments) in MENU_ARGV and all(os.isatty(fd) for fd in (0,1,2)),
                "v1 operator requires a real terminal and an exact supported command")
        with self.legacy_session({}, terminal=True) as (lease, ticket):
            _, files = self.reviewed_tools()
            require(files["menu"] == MENU_WRAPPER, "full v1 menu is not behind the reviewed entry wrapper")
            raw = sealed_read(self.original_menu, self.uid, 256 << 10, private=True)
            require(hashlib.sha256(raw).hexdigest() in MENU_PINS, "unrecognized original v1 menu")
            # A script file sealed in memory keeps interactive stdin attached to the SSH terminal.
            script = os.memfd_create("gf3-reviewed-v1-menu", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
            try:
                require(os.write(script, raw) == len(raw), "short write of reviewed v1 menu")
                os.lseek(script, 0, os.SEEK_SET)
                flags = fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL
                fcntl.fcntl(script, fcntl.F_ADD_SEALS, flags)
                term = os.environ.get("TERM", "dumb")
                if not re.fullmatch(r"[a-zA-Z0-9._+-]{1,40}", term):
                    term = "dumb"
                env = {"HOME":"/root", "PATH":"/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
                       "LC_ALL":"C", "TERM":term, ENTRY_ENV:str(lease), TICKET_ENV:ticket}
                receipt={"kind":"gf3-v1-operator-session/1","generation":int(ticket.split(":")[1]),
                         "boot":self.boot_id(),"request":secrets.token_hex(16),"result":"open"}
                launch=("/bin/bash","--noprofile","--norc",f"/proc/self/fd/{script}",*arguments)
                if tuple(arguments) in {(),("menu",)}:
                    require(raw.count(V1_PROMPT)==1 and os.getuid()==self.uid,"unrecognized reviewed v1 prompt intake")
                    # These are the only mkdir -p at stock startup. If not already protected, do not claim no-effect.
                    for protected in V1_BEFORE_WRITE_DIRS:trusted_directory(protected,self.uid)
                    before=self.workload();review=self.load()["review"];ingress=self.ingress()
                    require(matches(before,64) and matches(ingress,64),"no stable baseline for monitored v1 intake")
                    receipt.update(kind="gf3-v1-operator-session/2",result="no-command",before=before,
                                   review=review,ingress=ingress)
                    env[V1_SESSION_ENV]=receipt["request"]
                    launch=("/bin/bash","--noprofile","--norc","-c",V1_INTERACTIVE_DRIVER,"gfctl",
                            f"/proc/self/fd/{script}",*arguments)
                write_state(self.menu_journal,receipt)
                result = subprocess.run(launch,cwd="/",env=env,pass_fds=(lease,script),check=False).returncode
                if result==0:
                    current=self.menu_record()
                    require(current is not None and current["request"]==receipt["request"],"v1 session journal changed")
                    write_state(self.menu_journal,{**current,"result":"terminal-exit"})
                return result
            finally:
                os.close(script)

    def stock_preparer(self):
        # Only the pinned stock source is executed; callers choose fixed reader functions below.
        _, raw = self.reviewed_tools()
        preparer = ModuleType("_gfctl_stock_workload_reader")
        preparer.__file__ = str(self.files["prepare"])
        exec(compile(raw["prepare"], preparer.__file__, "exec"), preparer.__dict__)
        release = preparer.release
        release.ENV = {"PATH": preparer.SYSTEM_PATH, "HOME": "/root", "LC_ALL": "C",
                       "DOCKER_HOST": "unix:///var/run/docker.sock", "GIT_TERMINAL_PROMPT": "0"}
        return preparer

    def stock_candidate(self, target):
        preparer = self.stock_preparer()
        try:
            current_tip = preparer.public_tip()
            require(target is None or target == current_tip, "canonical PROD2 tip differs from the reviewed request")
            run, attempt = preparer.verify_ci(current_tip)
            return current_tip, run, attempt
        except preparer.release.ReleaseError as exc:
            raise Refused("no confirmed latest canonical PROD2 push CI for the exact target") from exc

    def stock_workload(self):
        preparer = self.stock_preparer()
        release = preparer.release
        try:
            head = preparer.check_checkout()
            bundle, manifest = preparer.active_release()
            baseline = release.topology()
            app, nginx = release.container("gf3-app"), release.container("nginx")
            preparer.verify_health(head, baseline, preparer.read_approval()[2])
            require(preparer.active_release() == (bundle, manifest) and preparer.check_checkout() == head
                    and release.topology() == baseline
                    and app["Config"]["Labels"].get("org.opencontainers.image.revision") == head
                    and all(matches(current["Id"], 64) and current["Id"] == old["Id"]
                            and current["Image"] == old["Image"] and
                            type(current["Image"]) is str and current["Image"].startswith("sha256:")
                            and matches(current["Image"][7:], 64)
                            for current, old in ((release.container("gf3-app"), app),
                                                 (release.container("nginx"), nginx))),
                    "existing GF3 release, topology or container identity changed during review")
            return digest({"head": head, "topology": baseline, "app": [app["Id"], app["Image"]],
                           "nginx": [nginx["Id"], nginx["Image"]]})
        except (release.ReleaseError, OSError, ValueError, KeyError, TypeError, AttributeError,
                subprocess.TimeoutExpired) as exc:
            if isinstance(exc, Refused):
                raise
            raise Refused("existing stock GF3 checkout, topology, HTTPS/DB or Guard is not healthy") from exc

    def boot_id(self):
        value = self.boot.read_text(encoding="ascii").strip()
        require(re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", value) is not None,
                "same-host boot identity unavailable")
        return value

    def load(self):
        review, _ = self.reviewed_tools()
        data = decode(sealed_read(self.state, self.uid, MAX_LEDGER, private=True))
        require(type(data) is dict and set(data) == {"kind", "review", "generation", "owner", "active", "requests"}
                and data["kind"] == SCHEMA and data["review"] == review and data["owner"] in {"v1", "v2"}
                and type(data["generation"]) is int and 0 <= data["generation"] <= MAX_RECEIPTS
                and type(data["requests"]) is dict and len(data["requests"]) <= MAX_RECEIPTS,
                "invalid or missing durable same-host control state")
        ongoing = []
        owner, generation = "v1", 0
        # The state is written atomically, each owner change carries exactly the preceding generation.
        changes = {}
        for request, row in data["requests"].items():
            require(matches(request, 32) and type(row) is dict and row.get("action") in REQUESTS,
                    "invalid same-host request type")
            action = row["action"]
            fields = {"action", "target", "generation", "boot", "issued", "approval", "status"}
            if action in {*APPS, BACKUP, STORAGE, ROLLBACK}:
                fields.add("result_sha256")
            if row.get("status")=="deploy-recovered":
                fields.update(("before","recovery_sha256"))
                require(action=="deploy" and matches(row.get("before"),40) and row["before"]!=row.get("target")
                        and matches(row.get("recovery_sha256"),64),"invalid verified incumbent recovery receipt")
            if action == BACKUP:
                fields.add("backup_site")
                site = row.get("backup_site")
                require(type(site) is list and len(site) == 4 and
                        all(type(n) is int and 0 <= n < 2**64 for n in site)
                        and site[1] > 0 and site[3] > 0 and site[0] == site[2],
                        "unknown local backup destination identity")
            # Older rows remain inspectable but never authorize a new effect without a bound ingress.
            if action in {*APPS, BACKUP, STORAGE, ROLLBACK, "deploy"} and "ingress_sha256" in row:
                fields.add("ingress_sha256")
                require(matches(row["ingress_sha256"],64), "invalid private v2 ingress receipt")
            require(set(row) == fields and row["status"] in PHASES
                    and type(row["generation"]) is int and 0 <= row["generation"] <= data["generation"]
                    and type(row["boot"]) is str and re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", row["boot"]),
                    "invalid same-host request receipt")
            require((action == "deploy" and matches(row["target"], 40)) or
                    (action in {*APPS, BACKUP, STORAGE, ROLLBACK} and matches(row["target"], 64)) or
                    (action not in {*APPS, BACKUP, STORAGE, ROLLBACK, "deploy"} and row["target"] is None), "invalid same-host operation target")
            if action in {*APPS, BACKUP, STORAGE, ROLLBACK}:
                finals = ({"backup-completed"} if action == BACKUP else
                          {"cache-completed", "cache-refused"} if action == STORAGE else
                          {"rollback-completed", "rollback-no-live-effect"} if action == ROLLBACK else {"lifecycle-completed"})
                allowed = {*RUNTIME, "refused-before-live-intent", *finals}
                if action == BACKUP:
                    allowed.add("backup-not-published")
                require(row["status"] in allowed
                        and (matches(row["result_sha256"], 64) if row["status"] in finals
                             else row["result_sha256"] is None), "invalid typed mutation receipt")
            else:
                require(row["status"] not in {"backup-completed", "backup-not-published", "lifecycle-completed",
                                              "cache-completed", "cache-refused", "rollback-completed", "rollback-no-live-effect"},
                        "typed result does not belong to this operation")
            require((action.startswith("legacy-") and row["issued"] is row["approval"] is None) or
                    (not action.startswith("legacy-") and type(row["issued"]) is int
                     and row["issued"] >= 0 and matches(row["approval"], 64)), "invalid same-host receipt approval")
            if action in SWITCH:
                require(row["status"] == "applied" and row["generation"] not in changes,
                        "duplicate or incomplete same-host ownership generation")
                changes[row["generation"]] = SWITCH[action]
            else:
                require(row["status"] != "applied", "incorrect same-host operation receipt")
                if row["status"] in RUNTIME:
                    ongoing.append(request)
                    require(row["generation"] == data["generation"] and
                            (action in {*APPS, BACKUP, STORAGE, ROLLBACK, "deploy"}) == (data["owner"] == "v2"), "active request has wrong owner")
        for idx in sorted(changes):
            require(idx == generation and owner == changes[idx][0], "same-host ownership history is discontinuous")
            owner, generation = changes[idx][1], generation + 1
        require(data["owner"] == owner and data["generation"] == generation and
                ongoing == ([] if data["active"] is None else [data["active"]]),
                "same-host owner and operation receipts disagree")
        return data

    def maintenance_idle(self):
        require(not os.path.lexists(self.state.parent / "maintenance-active.json"),
                "existing stock maintenance is unresolved; no ownership change")

    def both_locks(self, *, switching=False):
        stack = ExitStack()
        try:
            if switching:
                stack.enter_context(locked(self.entry, self.uid))
            stack.enter_context(locked(self.prepare, self.uid))
            stack.enter_context(locked(self.deploy, self.uid))
        except BaseException:
            stack.close()
            raise
        return stack

    def plan(self, data, action, request, target=None, issued=None, *, required_ingress=None):
        require(action in {*SWITCH, "deploy"} and matches(request, 32), "invalid same-host request")
        expected = SWITCH[action][0] if action in SWITCH else "v2"
        require(data["owner"] == expected and data["active"] is None,
                "unexpected owner or running/unresolved request; no ownership change")
        self.maintenance_idle()
        require(len(data["requests"]) < MAX_RECEIPTS and request not in data["requests"],
                "same-host receipt limit or reused request")
        require((action == "deploy" and (target is None or matches(target, 40))) or
                (action in SWITCH and target is None), "invalid stock release target")
        now = int(self.now())
        issued = now if issued is None else issued
        require(type(issued) is int and 0 <= issued <= now < issued + MAX_AGE, "expired or future same-host plan")
        current = self.workload()
        require(matches(current, 64), "no verified same-host workload")
        plan = {"kind": SCHEMA + "-plan", "request": request, "action": action, "owner": expected,
                "generation": data["generation"], "review": data["review"], "ledger_sha256": digest(data),
                "boot": self.boot_id(), "workload_sha256": current,
                "target": target, "issued": issued, "expires": issued + MAX_AGE}
        if action in SWITCH:
            self.menu_idle()
            plan["ingress_sha256"] = self.ingress()
            require(matches(plan["ingress_sha256"], 64), "cold entry and queue baseline not confirmed")
        if action == "deploy":
            # Preserve the strict [11] wire schema while binding both the stock workload and current ingress.
            fresh = self.current_v2_ingress()
            require(required_ingress is None or required_ingress == fresh,"v2 ingress changed during plan")
            plan["workload_sha256"] = digest({"stock":current,"ingress":fresh})
            sha, run, attempt = self.candidate(target)
            require(matches(sha, 40) and (target is None or sha == target)
                    and all(type(i) is int and 0 < i < 2**63 for i in (run, attempt)),
                    "canonical PROD2 and exact CI attestation unavailable")
            require(not any(row["action"]=="deploy" and row["status"]=="deploy-recovered" and row["target"]==sha
                            for row in data["requests"].values()), "previously recovered release may not be retried; use a corrected release")
            plan.update(target=sha, ci={"run": run, "attempt": attempt})
        return plan

    def apply(self, action, request, issued, approval, *, target=None, prepare_fd=None, deploy_fd=None):
        # Both durable writer entry points share exactly the locks used by the stock v1 menu and Guard.
        if action in SWITCH:
            with self.both_locks(switching=True):
                return self._apply(action, request, issued, approval, target)
        require(action == "deploy" and matches(target, 40) and prepare_fd is not None and deploy_fd is not None,
                "deploy admission must come from the locked stock prepare entry point with its exact SHA")
        verify_held(self.prepare, prepare_fd, self.uid)
        verify_held(self.deploy, deploy_fd, self.uid)
        return self._apply(action, request, issued, approval, target)

    def _apply(self, action, request, issued, approval, target):
        require(matches(request, 32) and type(issued) is int and matches(approval, 64), "invalid request confirmation")
        state = self.load()
        previous = state["requests"].get(request)
        if previous is not None:
            require((previous["action"], previous["target"], previous["issued"], previous["approval"]) ==
                    (action, target, issued, approval), "request ID was used for a different plan")
            return False, previous
        # Re-check before and after the possibly slow canonical CI and workload review.
        ingress = self.current_v2_ingress() if action=="deploy" else None
        plan = self.plan(state, action, request, target=target, issued=issued, required_ingress=ingress)
        require(digest(plan) == approval, "exact same-host plan approval required")
        require(int(self.now()) < plan["expires"] and self.boot_id() == plan["boot"],
                "same-host plan expired during final workload verification")
        row = {key: plan[key] for key in ("action", "target", "generation", "boot", "issued")}
        row.update(approval=approval, status="applied" if action in SWITCH else "running")
        if action=="deploy":
            require(ingress == self.current_v2_ingress(), "v2 ingress changed before release admission")
            row["ingress_sha256"] = ingress
        state["requests"][request] = row
        if action in SWITCH:
            state["owner"] = SWITCH[action][1]
            state["generation"] += 1
        else:
            state["active"] = request
        write_state(self.state, state)
        # Its identity is committed by the persisted approval digest. The stock
        # preparer rechecks this same pair again before its interactive approval.
        return True, ({**row, "approved_ci": [plan["ci"]["run"], plan["ci"]["attempt"]]}
                      if action == "deploy" else row)

    def legacy(self, action, deploy_fd, prepare_fd=None):
        verify_held(self.deploy, deploy_fd, self.uid)
        if prepare_fd is not None:
            verify_held(self.prepare, prepare_fd, self.uid)
        state = self.load()
        require(action in {"legacy-engine", "legacy-prepare"} and state["owner"] == "v1"
                and state["active"] is None and len(state["requests"]) < MAX_RECEIPTS,
                "legacy executor does not own control or prior work is unresolved")
        self.maintenance_idle()
        request = secrets.token_hex(16)
        require(request not in state["requests"], "same-host request collision")
        state["active"] = request
        state["requests"][request] = {"action": action, "target": None, "generation": state["generation"],
                                      "boot": self.boot_id(), "issued": None, "approval": None,
                                      "status": "live-intent" if action == "legacy-engine" else "running"}
        write_state(self.state, state)
        return request

    def _owned(self, request):
        state = self.load()
        require(matches(request, 32) and state["active"] == request, "another request owns stock release admission")
        row = state["requests"][request]
        require(row["boot"] == self.boot_id(), "request belongs to another boot; inspect without replay")
        return state, row

    def effect(self, request, deploy_fd, target, *, prepare_fd=None):
        verify_held(self.deploy, deploy_fd, self.uid)
        state, row = self._owned(request)
        require(row["action"] in {"deploy", "legacy-prepare", "legacy-engine"} and
                (row["action"] != "deploy" or row["target"] == target),
                "stock target or action differs from the reviewed release request")
        if row["action"]=="deploy":
            require(prepare_fd is not None, "both inherited stock locks required for a v2 release effect")
            verify_held(self.prepare,prepare_fd,self.uid)
            require(self.current_v2_ingress() == row.get("ingress_sha256"),
                    "release ingress changed; no new native effect")
        if row["status"] == "running":
            row["status"] = "live-intent"
            write_state(self.state, state)

    def finish(self, request, deploy_fd, *, success):
        verify_held(self.deploy, deploy_fd, self.uid)
        state, row = self._owned(request)
        require(row["action"] in {"deploy", "legacy-prepare", "legacy-engine"},
                "a stock release result cannot finish a separate managed operation")
        if not success and row["status"] == "live-intent":
            return row   # Fail closed. A released kernel lock is not evidence that the effect was rolled back.
        row["status"] = ("release-completed" if row["status"] == "live-intent" else "no-live-intent") if success \
            else "refused-before-live-intent"
        state["active"] = None
        write_state(self.state, state)
        return row

    def finish_recovered(self, request, bundle, *, fds):
        """One proven previous live release, not a successful Deploy and not an uncertain retry.

        Only the exact native fenced transaction can publish RECOVERED. After writers
        reopen newer user data is allowed: verify the preserved DB identity and live
        schema/health, never compare or restore production rows from the older backup.
        """
        self._app_locks_held(fds)
        state,row=self._owned(request)
        require(state["owner"]=="v2" and row["action"]=="deploy" and row["status"]=="live-intent"
                and row["generation"]==state["generation"] and row["ingress_sha256"]==self.current_v2_ingress(),
                "no active exact managed recovery request")
        target=row["target"]
        require(type(bundle) is type(self.state) and bundle.parent==self.state.parent
                and re.fullmatch(r"maintenance-"+target[:12]+r"-[A-Za-z0-9_]+",bundle.name),"unknown recovery bundle")
        # A live or ambiguous journal is never terminal even if a stale archive exists.
        self.maintenance_idle()
        consent=decode(sealed_read(bundle/"daily-review.json",self.uid,4096,private=True))
        ended=decode(sealed_read(bundle/"transaction.json",self.uid,65536,private=True))
        require(type(consent) is dict and consent.get("kind")=="gf3-ssh-daily-consent/1"
                and consent.get("native")==row["approval"] and consent.get("request")==request and consent.get("target")==target
                and consent.get("restore_verified") is True and matches(consent.get("details_sha256"),64)
                and matches(consent.get("before"),40) and consent["before"]!=target
                and all(matches(consent.get(n),64) for n in ("before_schema","before_history"))
                and type(ended) is dict and ended.get("phase")=="RECOVERED"
                and ended.get("writes_may_resume") is True and ended.get("bundle")==bundle.name
                and ended.get("before")==consent["before"] and ended.get("target")==target and ended.get("volume")=="gf3-data"
                and not ended.get("restore_progress") and ended.get("database_restored") is not True
                and ended.get("failed_in") in {"FENCED","BACKED_UP","MIGRATING","VERIFYING","ACTIVATING_GIT"},
                "no exact physical previous-release completion without database replacement")
        helper=self.stock_preparer();r=helper.release
        before=consent["before"]
        def witness():
            self._app_locks_held(fds);self.maintenance_idle()
            require(self._owned(request)==(state,row) and row["ingress_sha256"]==self.current_v2_ingress()
                    and helper.check_checkout()==before,"recovery authority or checked-out release changed")
            active,manifest=helper.active_release()
            baseline=r.topology()
            db=r.maintenance_database("gf3-data")
            require(db==STARTUP_DB and baseline[2]=="gf3-data" and str(active)==consent["source_bundle"]
                    and manifest["sha"]==before and r.container("gf3-app")["Image"]==consent["source_image"]
                    and [db.stat().st_dev,db.stat().st_ino]==consent["source_db"]
                    and _startup_catalog(db)==(consent["before_schema"],consent["before_history"]),
                    "original image, manifest, database or schema is not active")
            helper.verify_health(before,baseline,helper.read_approval()[2])
            return self.workload()
        initial=witness()
        require(matches(initial,64) and witness()==initial,"previous workload changed while confirming recovery")
        proof=digest({"approval":row["approval"],"consent":digest(consent),"journal":digest(ended),"workload":initial})
        row.update(status="deploy-recovered",before=before,recovery_sha256=proof)
        state["active"]=None
        write_state(self.state,state)
        return row

    @contextmanager
    def app_locks(self):
        with locked(self.prepare, self.uid) as prepare_fd, locked(self.deploy, self.uid) as deploy_fd:
            yield prepare_fd, deploy_fd

    def _app_locks_held(self, fds):
        verify_held(self.prepare, fds[0], self.uid)
        verify_held(self.deploy, fds[1], self.uid)

    def backup_plan(self, request, identity, *, fds, issued=None):
        """One local data snapshot only. The installed typed adapter supplies the verified identity digest."""
        self._app_locks_held(fds)
        data = self.load()
        self.maintenance_idle()
        now = int(self.now())
        issued = now if issued is None else issued
        require(data["owner"] == "v2" and data["active"] is None, "v2 backup authority is not idle")
        require(matches(request, 32) and matches(identity, 64) and request not in data["requests"]
                and len(data["requests"]) < MAX_RECEIPTS, "invalid or reused backup request")
        require(type(issued) is int and 0 < issued <= now < issued + MAX_AGE, "expired or future backup review")
        return {"kind": SCHEMA + "-local-backup-plan", "owner": "v2", "action": BACKUP,
                "generation": data["generation"], "review": data["review"], "boot": self.boot_id(),
                "ledger_sha256": digest(data), "ingress_sha256": self.current_v2_ingress(), "request": request, "target": identity,
                "issued": issued, "expires": issued + MAX_AGE}

    def backup_site(self):
        parent = self.state.parent
        vault = parent / "managed-local-backups"
        trusted_directory(vault, self.uid)
        p, v = parent.lstat(), vault.lstat()
        require(v.st_uid == self.uid and stat.S_IMODE(v.st_mode) == 0o700 and p.st_dev == v.st_dev,
                "same-host backup shelf is not a private local directory")
        return [p.st_dev, p.st_ino, v.st_dev, v.st_ino]

    def backup_begin(self, plan, approval, identity, *, fds):
        current = self.backup_plan(plan["request"], identity, issued=plan["issued"], fds=fds)
        require(current == plan and digest(plan) == approval, "backup authority or workload changed")
        state = self.load()
        require(digest(state) == plan["ledger_sha256"], "backup ledger changed before capture")
        row = {key: plan[key] for key in ("action", "target", "generation", "boot", "issued")}
        require(plan["ingress_sha256"] == self.current_v2_ingress(), "backup ingress changed before admission")
        row.update(approval=approval, status="live-intent", result_sha256=None, backup_site=self.backup_site(),
                   ingress_sha256=plan["ingress_sha256"])
        state["active"] = plan["request"]
        state["requests"][plan["request"]] = row
        write_state(self.state, state)

    def backup_finish(self, request, approval, result_sha, *, fds):
        self._app_locks_held(fds)
        state, row = self._owned(request)
        require((row["action"], row["approval"], row["status"]) == (BACKUP, approval, "live-intent")
                and matches(result_sha, 64), "no matching verified backup and lease")
        row.update(status="backup-completed", result_sha256=result_sha)
        state["active"] = None
        write_state(self.state, state)
        return row

    def backup_reconcile(self, request, approval, *, result_sha, fds):
        # No worker is launched. Only the typed local reader calls this after physical readback.
        # Another boot may reconcile an old receipt, but only on the same enrolled host, generation
        # and protected destination inode with BOTH stock locks held. No release/lifecycle exception.
        self._app_locks_held(fds)
        state = self.load()
        require(state["owner"] == "v2" and state["active"] == request, "no matching active backup")
        row = state["requests"][request]
        require((row["action"], row["approval"], row["generation"], row["status"]) ==
                (BACKUP, approval, state["generation"], "live-intent") and self.backup_site() == row["backup_site"],
                "local backup request or destination changed")
        if result_sha is None:
            require(not os.path.lexists(self.state.parent / "managed-local-backups" / ("local-" + request)),
                    "a visible but unverified point must not be dismissed")
            row["status"] = "backup-not-published"
        else:
            require(matches(result_sha, 64), "verified local manifest required")
            row.update(status="backup-completed", result_sha256=result_sha)
        state["active"] = None
        write_state(self.state, state)
        return row

    def storage_plan(self, request, exact_cache_plan, issued, *, fds):
        self._app_locks_held(fds)
        data = self.load()
        self.maintenance_idle()
        now = int(self.now())
        require(data["owner"] == "v2" and data["active"] is None and len(data["requests"]) < MAX_RECEIPTS,
                "v2 Storage authority is not idle")
        require(matches(request, 32) and matches(exact_cache_plan, 64) and request not in data["requests"]
                and type(issued) is int and 0 < issued <= now < issued + 120,
                "invalid, stale or already admitted Storage request")
        return {"kind": SCHEMA + "-one-cache-plan", "owner": "v2", "action": STORAGE,
                "generation": data["generation"], "review": data["review"], "boot": self.boot_id(),
                "ledger_sha256": digest(data), "ingress_sha256": self.current_v2_ingress(), "request": request, "target": exact_cache_plan,
                "issued": issued, "expires": issued + 120}

    def storage_begin(self, plan, approval, *, fds):
        current = self.storage_plan(plan["request"], plan["target"], plan["issued"], fds=fds)
        require(current == plan and digest(plan) == approval, "single cache approval or owner changed")
        state = self.load()
        require(digest(state) == plan["ledger_sha256"], "Storage ledger changed before intent")
        row = {k: plan[k] for k in ("action","target","generation","boot","issued")}
        require(plan["ingress_sha256"] == self.current_v2_ingress(), "Storage ingress changed before admission")
        row.update(approval=approval, status="live-intent", result_sha256=None, ingress_sha256=plan["ingress_sha256"])
        state["active"] = plan["request"]
        state["requests"][plan["request"]] = row
        write_state(self.state, state)

    def storage_finish(self, request, inner_sha, *, verified, result_sha, fds):
        # The fixed inner cache receipt, never absence of an object, is the source of a terminal result.
        self._app_locks_held(fds)
        state = self.load()
        require(state["owner"] == "v2" and state["active"] == request, "no active specific Storage request")
        row = state["requests"][request]
        require(row["action"] == STORAGE and row["generation"] == state["generation"] and row["target"] == inner_sha
                and row["status"] == "live-intent" and matches(result_sha, 64)
                and verified in {"complete","refused-no-effect"}, "no verified terminal cache receipt for this operation")
        row.update(status="cache-completed" if verified == "complete" else "cache-refused", result_sha256=result_sha)
        state["active"] = None
        write_state(self.state, state)
        return row

    def rollback_plan(self, request, native_sha, issued, *, fds):
        self._app_locks_held(fds)
        self.maintenance_idle()
        state = self.load()
        require(state["owner"] == "v2" and state["active"] is None and len(state["requests"]) < MAX_RECEIPTS
                and matches(request,32) and request not in state["requests"] and matches(native_sha,64)
                and type(issued) is int and 0 < issued <= int(self.now()) < issued + 120,
                "same-host image rollback is not admissible")
        return {"kind": SCHEMA + "-image-rollback-plan", "action": ROLLBACK, "owner": "v2",
                "request": request, "target": native_sha, "issued": issued, "expires": issued + 120,
                "generation": state["generation"], "review": state["review"], "boot": self.boot_id(),
                "ledger_sha256": digest(state), "ingress_sha256": self.current_v2_ingress()}

    def rollback_begin(self, plan, approval, *, fds):
        self._app_locks_held(fds)
        current = self.rollback_plan(plan["request"],plan["target"],plan["issued"],fds=fds)
        state = self.load()
        require(current == plan and digest(plan) == approval and digest(state) == plan["ledger_sha256"]
                and self.current_v2_ingress() == plan["ingress_sha256"], "rollback review or authority changed")
        row = {k: plan[k] for k in ("action","target","generation","boot","issued","ingress_sha256")}
        row.update(approval=approval,status="live-intent",result_sha256=None)
        state["active"] = plan["request"]
        state["requests"][plan["request"]] = row
        write_state(self.state, state)

    def rollback_effect(self, request, target, approval, *, fds):
        self._app_locks_held(fds)
        self.maintenance_idle()
        state, row = self._owned(request)
        require(state["owner"]=="v2" and row["generation"]==state["generation"] and row["action"]==ROLLBACK
                and row["approval"]==approval and row["target"]==target and row["status"]=="live-intent"
                and self.current_v2_ingress()==row.get("ingress_sha256"), "rollback lost exact current authority")

    def rollback_finish(self, request, target, approval, result_sha, *, fds, before_stop=False):
        # Reconciliation is receipt-only, even following reboot: no new workload, Git or release effect.
        self._app_locks_held(fds)
        state = self.load()
        row = state["requests"].get(request)
        require(state["owner"]=="v2" and state["active"]==request and row and row["generation"]==state["generation"]
                and row["action"]==ROLLBACK and row["approval"]==approval and row["target"]==target
                and row["status"]=="live-intent" and matches(result_sha,64) and type(before_stop) is bool,
                "no matching active rollback receipt")
        row.update(status="rollback-no-live-effect" if before_stop else "rollback-completed",result_sha256=result_sha)
        state["active"] = None
        write_state(self.state, state)

    def app_plan(self, data, action, request, native_sha, workload_sha, issued, expires, *, fds):
        # No CLI or wire route calls this. The enrolled application bridge validates both typed inputs.
        self._app_locks_held(fds)
        now = int(self.now())
        self.maintenance_idle()
        require(action in APPS and matches(request, 32) and matches(native_sha, 64) and matches(workload_sha, 64),
                "invalid same-host lifecycle plan")
        require(data["owner"] == "v2" and data["active"] is None and request not in data["requests"]
                and len(data["requests"]) < MAX_RECEIPTS, "v2 does not have idle lifecycle authority")
        require(type(issued) is type(expires) is int and 0 < issued <= now < expires
                and expires - issued == 90, "expired or invalid application lifecycle approval")
        return {"kind": SCHEMA + "-app-plan", "owner": "v2", "action": action, "request": request,
                "generation": data["generation"], "review": data["review"], "boot": self.boot_id(),
                "ledger_sha256": digest(data), "target": native_sha, "workload_sha256": workload_sha,
                "ingress_sha256": self.current_v2_ingress(),
                "issued": issued, "expires": expires}

    def app_receipt(self, request, action, native_sha, issued, approval, *, fds):
        self._app_locks_held(fds)
        state = self.load()
        previous = state["requests"].get(request)
        if previous is not None:
            require((previous["action"], previous["target"], previous["issued"], previous["approval"]) ==
                    (action, native_sha, issued, approval), "request ID was used for a different operation")
        return previous

    def app_begin(self, plan, approval, *, fds):
        self._app_locks_held(fds)
        state = self.load()
        current = self.app_plan(state, plan["action"], plan["request"], plan["target"], plan["workload_sha256"],
                                plan["issued"], plan["expires"], fds=fds)
        require(current == plan and digest(plan) == approval, "exact signed lifecycle admission changed")
        row = {key: plan[key] for key in ("action", "target", "generation", "boot", "issued")}
        require(plan["ingress_sha256"]==self.current_v2_ingress(), "lifecycle ingress changed before admission")
        row.update(approval=approval, status="running", result_sha256=None, ingress_sha256=plan["ingress_sha256"])
        state["active"] = plan["request"]
        state["requests"][plan["request"]] = row
        write_state(self.state, state)

    def app_effect(self, request, action, native_sha, approval, *, fds):
        self._app_locks_held(fds)
        self.maintenance_idle()
        state, row = self._owned(request)
        require(action in APPS and (row["action"], row["target"], row["approval"], row["status"]) ==
                (action, native_sha, approval, "running"), "lifecycle lease or one-shot effect differs from review")
        require(self.current_v2_ingress()==row.get("ingress_sha256"),"lifecycle ingress changed; no new native effect")
        row["status"] = "live-intent"
        write_state(self.state, state)

    def app_finish(self, request, result_sha, *, fds):
        self._app_locks_held(fds)
        state, row = self._owned(request)
        require(row["action"] in APPS, "lifecycle result cannot finish a stock release request")
        if result_sha is None and row["status"] == "live-intent":
            return row
        require(result_sha is None or (matches(result_sha, 64) and row["status"] == "live-intent"),
                "lifecycle result has no durable effect")
        row["status"] = "refused-before-live-intent" if result_sha is None else "lifecycle-completed"
        row["result_sha256"] = result_sha
        state["active"] = None
        write_state(self.state, state)
        return row

    @contextmanager
    def engine(self, action, target, deploy_fd, environ):
        verify_held(self.deploy, deploy_fd, self.uid)
        request, raw_fd = environ.get(REQ_ENV), environ.get(FD_ENV)
        if request is not None or raw_fd is not None:
            require(matches(request, 32) and type(raw_fd) is str and re.fullmatch(r"[3-9]|[1-9][0-9]{1,5}", raw_fd),
                    "malformed stock prepare lease")
            fd = int(raw_fd)
            verify_held(self.prepare, fd, self.uid)
            os.set_inheritable(fd, False)
            _, row = self._owned(request)
            require(row["action"] in {"deploy", "legacy-prepare"} and
                    (row["action"] != "deploy" or (action != "rollback" and row["target"] == target)),
                    "wrong stock child operation for this lease")
            if action in MUTATIONS:
                self.effect(request, deploy_fd, target, prepare_fd=fd)
            elif row["action"]=="deploy":
                require(self.current_v2_ingress()==row.get("ingress_sha256"),"release ingress changed before rehearsal")
            yield
        elif action == "preflight":
            state = self.load()
            require(state["owner"] == "v1" and state["active"] is None, "legacy preflight has no control")
            yield
        else:
            require(action in MUTATIONS, "unknown stock engine operation")
            request = self.legacy("legacy-engine", deploy_fd)
            yield
            self.finish(request, deploy_fd, success=True)


def cli():
    p = argparse.ArgumentParser(description=__doc__)
    subs = p.add_subparsers(dest="verb", required=True)
    legacy = subs.add_parser("run-v1-menu", allow_abbrev=False)
    legacy.add_argument("arguments", nargs=argparse.REMAINDER)
    subs.add_parser("v1-selection",allow_abbrev=False)
    subs.add_parser("v1-session-status",allow_abbrev=False)
    rr=subs.add_parser("reconcile-v1-idle",allow_abbrev=False);rr.add_argument("--request",required=True)
    status = subs.add_parser("status")
    status.add_argument("--request")
    for verb in ("plan", "apply"):
        cmd = subs.add_parser(verb)
        cmd.add_argument("action", choices=(*SWITCH, "deploy") if verb == "plan" else tuple(SWITCH))
        cmd.add_argument("--request", required=True)
        if verb == "plan":
            cmd.add_argument("--target")
        else:
            cmd.add_argument("--issued", type=int, required=True)
            cmd.add_argument("--confirm", required=True)
    args = p.parse_args()
    control = Control()
    try:
        if args.verb == "run-v1-menu":
            return control.legacy_menu(args.arguments)
        if args.verb=="v1-selection":
            control.mark_v1_selection(os.environ)
            return 0
        if args.verb=="v1-session-status":
            control.load()
            d=control.menu_record()
            result={"state":"no-entry","request":None} if d is None else {"state":d["result"],"request":d["request"]}
        elif args.verb=="reconcile-v1-idle":
            result=control.reconcile_no_command(args.request)
        elif args.verb == "status":
            state = control.load()
            if args.request is not None:
                require(matches(args.request, 32) and args.request in state["requests"], "unknown same-host request")
            result = {k: state[k] for k in ("kind", "owner", "generation", "active")}
            result["operation_state"] = "running-or-unresolved" if state["active"] is not None else "idle"
            if args.request is not None:
                receipt = state["requests"][args.request]
                result["request"] = {k:v for k,v in receipt.items() if not (receipt["action"]=="deploy" and k in {"ingress_sha256","recovery_sha256","before"})}
        elif args.verb == "plan":
            with control.both_locks(switching=args.action in SWITCH):
                result = control.plan(control.load(), args.action, args.request, args.target)
            result = {"plan": result, "confirmation": digest(result)}
        else:
            created, result = control.apply(args.action, args.request, args.issued, args.confirm)
            result = {"request": args.request, "receipt": result, "replayed_readback": not created}
        print(canonical(result).decode("ascii"))
        return 0
    except (Refused, OSError, ValueError, TypeError) as exc:
        detail = str(exc) if isinstance(exc, Refused) else "unavailable reviewed control, lock or journal"
        print(f"GF3 same-host control: {detail}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(cli())
