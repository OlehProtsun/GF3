"""Trusted disposable guest identity. No discovery outside fixed local files; no production profile."""
import json
import os
import re
import stat
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from gfctl.core.lab import Blocked, Recovery, atomic_json, private_path, read_private

PROFILE=Path("/etc/gfctl-v2/disposable-lab.json")
WITNESS=Path("/etc/gfctl-disposable.json")
STATE_PARENT=Path("/var/lib/gfctl-lab")
SHARED_LOCK=Path("/run/lock/gf3-prod-deploy.lock")
ROLE_NAMES={"view","operate","backup","restore","release","storage-cleanup"}
KEYS={"host_id","machine_id","root","instance","operator_console","isolated","v1_disabled","vm_uuid","run_id","roles"}

def trusted_file(path,limit=16384):
    # Reject redirected ancestors and files; read the same verified inode. /run and /etc are canonical.
    for p in reversed(path.parents):
        s=p.lstat()
        if not stat.S_ISDIR(s.st_mode) or s.st_uid!=0 or s.st_mode&0o022:
            raise Blocked("untrusted registry/observation directory")
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    with os.fdopen(fd,"rb") as stream:
        s=os.fstat(fd)
        if not stat.S_ISREG(s.st_mode) or s.st_uid!=0 or s.st_nlink!=1 or s.st_mode&0o022 or not 1<=s.st_size<=limit:
            raise Blocked("untrusted or oversized independently owned record")
        data=stream.read(limit+1)
        if len(data)>limit: raise Blocked("oversized independently owned record")
        return data

def field32(value):
    return isinstance(value,str) and re.fullmatch(r"[a-f0-9]{32}",value)

def _current_registry(*, verify_vm):
    if sys.platform!="linux": raise Blocked("Linux service required")
    import pwd
    if os.geteuid()==0 or pwd.getpwuid(os.geteuid()).pw_name!="gfctl-runner":
        raise Blocked("requires the installed unprivileged GF lab service account")
    return _verified_registry(verify_vm=verify_vm)

def hourly_registry():
    import pwd
    if sys.platform!="linux" or os.geteuid()==0 or pwd.getpwuid(os.geteuid()).pw_name!="gfctl-backup-operator":
        raise Blocked("requires the installed backup peer")
    conf=_verified_registry(verify_vm=True)
    if "backup" not in conf["roles"].get(str(os.geteuid()),[]):
        raise Blocked("backup role revoked")
    return conf

def _verified_registry(*,verify_vm):
    conf=json.loads(trusted_file(PROFILE)); proof=json.loads(trusted_file(WITNESS))
    if type(conf) is not dict or set(conf)!=KEYS or type(proof) is not dict:
        raise Blocked("unknown fixed disposable registry")
    mid=Path("/etc/machine-id").read_text().strip()
    if (conf["host_id"] not in {"lab-a","lab-b"} or not all(conf[k] is True for k in ("isolated","v1_disabled","operator_console"))
        or conf["machine_id"]!=mid or not all(field32(conf[k]) for k in ("machine_id","run_id","instance"))
        or not re.fullmatch("[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}",str(conf["vm_uuid"]))
        or proof.get("kind")!="gfctl-disposable-vm" or proof.get("host")!=conf["host_id"]
        or proof.get("run")!=conf["run_id"] or proof.get("uuid")!=conf["vm_uuid"]
        or proof.get("independent_console") is not True or proof.get("block_external_egress") is not True
        or proof.get("delivery_sinks")!="loopback-only"):
        raise Blocked("registry does not match independently provisioned guest")
    if verify_vm:
        virt=subprocess.run(["/usr/bin/systemd-detect-virt","--vm","--quiet"],stdin=subprocess.DEVNULL,
             stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env={"LANG":"C"},timeout=3,check=False)
        if virt.returncode!=0: raise Blocked("verified disposable VM required")
    root=STATE_PARENT/("gfctl-lab-"+conf["instance"])
    if str(root)!=conf["root"] or root.parent.resolve()!=STATE_PARENT or root.resolve()!=root:
        raise Blocked("unexpected or redirected journal root")
    roles=conf["roles"]
    if (not isinstance(roles,dict) or not roles or any(not re.fullmatch("[1-9][0-9]{0,8}",str(u)) or
        not isinstance(v,list) or not v or any(not isinstance(x,str) or x not in ROLE_NAMES for x in v)
        or len(set(v))!=len(v) or "view" not in v for u,v in roles.items())):
        raise Blocked("explicit nonroot roles are required")
    return conf

def guest():
    return _current_registry(verify_vm=True)

def current_view_grant(conf, uid, boot):
    # The long-lived service fully verified this exact VM at startup. Within the same
    # boot its virtualization cannot change. Re-read all independently owned grants
    # every request, so revocation is immediate. This is NEVER a mutation grant.
    return (boot_id()==boot and _current_registry(verify_vm=False)==conf and
            "view" in conf["roles"].get(str(uid),[]))

def expected_marker(conf):
    return {"format":1,"environment":"lab","host_id":conf["host_id"],"instance":conf["instance"],
            "adapter":"installed-lab-service","legacy_executor":"disabled","network":"isolated-private",
            "machine_id":conf["machine_id"],"run_id":conf["run_id"],"vm_uuid":conf["vm_uuid"]}

def identity(root):
    conf=guest()
    if str(root)!=conf["root"]: raise Blocked("installed state root changed")
    private_path(root,directory=True)
    marker=read_private(root/".gfctl-lab.json")
    if marker!=expected_marker(conf): raise Blocked("installed journal identity does not match guest")
    return marker

def initialize_state():
    # The installer precreates only this exact empty private directory; never replace state or seed GF.
    from gfctl.core import journal
    conf=guest(); root=private_path(Path(conf["root"]),directory=True)
    if (root/".gfctl-lab.json").exists():
        identity(root)
        with journal.connect(root): pass
        return
    if any(root.iterdir()): raise Recovery("nonempty interrupted state; inspect, do not initialize")
    for n in ("work","locks","packages"): (root/n).mkdir(mode=0o700)
    journal.initialize(root)
    atomic_json(root/".gfctl-lab.json",expected_marker(conf))

def boot_id():
    boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    if not re.fullmatch("[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}",boot):
        raise Blocked("boot identity unavailable")
    return boot

@contextmanager
def shared_lock(action):
    if action in ("observe-health","offsite-upload","offsite-verify"):
        yield; return
    import fcntl
    # The trusted guest provisioner precreates the same inode used by the legacy mutation wrappers.
    # /run/lock may be a distro sticky directory; files opened with O_NOFOLLOW; must stay root-owned.
    parent=SHARED_LOCK.parent.lstat()
    if (SHARED_LOCK.parent.resolve()!=Path("/run/lock") or not stat.S_ISDIR(parent.st_mode) or parent.st_uid!=0
            or (parent.st_mode&0o022 and not parent.st_mode&stat.S_ISVTX)):
        raise Blocked("redirected legacy lock directory")
    fd=os.open(SHARED_LOCK,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    try:
        s=os.fstat(fd)
        if not stat.S_ISREG(s.st_mode) or s.st_uid!=0 or s.st_nlink!=1 or s.st_mode&0o022:
            raise Blocked("unknown owner or mode of shared legacy lock")
        try: fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as exc: raise Blocked("legacy host-change already running") from exc
        named=SHARED_LOCK.lstat()
        if (s.st_dev,s.st_ino)!=(named.st_dev,named.st_ino):
            raise Blocked("shared legacy lock identity changed")
        yield
    finally:
        os.close(fd)
