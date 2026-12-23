#!/usr/bin/python3 -ISB
"""One root-private read-only view, with a durable enrolled inode; no CLI arguments or writer."""
import ctypes
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

SERVICE="gfctl-v2-workload-mirror.service"
HELPER=Path("/usr/local/libexec/gfctl-v2-workload-mirror")
CONFIG=Path("/etc/gfctl-v2-managed-hooks/workload-mirror")
SYSTEM=Path("/etc/systemd/system")
UNITFILE=SYSTEM/SERVICE
LINK=SYSTEM/"multi-user.target.wants"/SERVICE
ROOT=Path("/run/gfctl-v2-workload-mirror")
TARGET=ROOT/"data"
RECEIPT=ROOT/"boot.json"
MACHINE=Path("/etc/machine-id")
VOLUMES=Path("/var/lib/docker/volumes")
ENROLLED=Path("/etc/gfctl-v2-managed-hooks/startup/enrolled-volume")
UNIT=b"""[Unit]
Description=Private read-only view of the enrolled GF3 volume
After=local-fs.target

[Service]
Type=oneshot
User=root
Group=root
UMask=0077
NoNewPrivileges=yes
CapabilityBoundingSet=CAP_SYS_ADMIN CAP_DAC_READ_SEARCH
ExecStart=/usr/bin/python3 -I -S -B /usr/local/libexec/gfctl-v2-workload-mirror
RemainAfterExit=yes
TimeoutStartSec=25s

[Install]
WantedBy=multi-user.target
"""
FLAGS=os.ST_RDONLY|os.ST_NOSUID|os.ST_NODEV|os.ST_NOEXEC
O_DIR=os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_RDONLY
ACL={"system.posix_acl_access","system.posix_acl_default"}
ENV={"PATH":"/usr/bin:/bin","LC_ALL":"C","HOME":"/nonexistent"}


def need(ok):
    if not ok: raise ValueError("fixed-readonly-mirror-not-verified")


def sha(raw): return hashlib.sha256(raw).hexdigest()


def canon(d): return (json.dumps(d,sort_keys=True,separators=(",",":"),allow_nan=False)+"\n").encode("ascii")


def record(raw):
    obj=json.loads(raw)
    need(isinstance(obj,dict) and canon(obj)==raw)
    return obj


def id_(s): return (s.st_dev,s.st_ino)


def safe_dir(p,private=False):
    for d in (*reversed(p.parents),p):
        st=d.lstat()
        need(stat.S_ISDIR(st.st_mode) and st.st_uid==st.st_gid==0 and not st.st_mode&0o022
             and not ACL.intersection(os.listxattr(d,follow_symlinks=False)))
    if private:need(stat.S_IMODE(p.lstat().st_mode)==0o700)


def raw_file(path,limit,mode=None,data_leaf=False):
    if not data_leaf:safe_dir(path.parent)
    fd=os.open(path,os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK|os.O_RDONLY)
    with os.fdopen(fd,"rb") as f:
        s=os.fstat(fd)
        need(stat.S_ISREG(s.st_mode) and s.st_uid==s.st_gid==0 and s.st_nlink==1 and not s.st_mode&0o7022
             and (mode is None or stat.S_IMODE(s.st_mode)==mode) and not ACL.intersection(os.listxattr(fd))
             and 0<s.st_size<=limit and os.path.samestat(s,path.lstat()))
        data=f.read(limit+1);end=os.fstat(fd)
        need(len(data)==s.st_size==end.st_size and s.st_ctime_ns==end.st_ctime_ns and os.path.samestat(end,path.lstat()))
        return data


def mounts_at(p):
    # All public paths are fixed ASCII, without mountinfo escape sequences.
    root=os.fsencode(p);need(not any(c in root for c in (b" ",b"\\",b"\t",b"\n")))
    with open("/proc/self/mountinfo","rb") as f:b=f.read((2<<20)+1)
    need(len(b)<=2<<20)
    rows=[]
    for line in b.splitlines():
        x=line.split(b" ");need(len(x)>=10 and x[0].isdigit())
        if x[4]==root or x[4].startswith(root+b"/"):
            rows.append((x[4],int(x[0]),set(x[5].split(b","))))
    return rows


def location(volume):
    # The stock signed installer can only enroll gf3-data. Isolated KVM has the same
    # bytes; its independent custodian provisions exactly its physical, synthetic inode.
    need(type(volume) is str and re.fullmatch(r"gf3-data|gf3-analogue-[a-f0-9]{8}",volume))
    return VOLUMES/volume/"_data"


def descriptor(volume):
    path=location(volume);safe_dir(path.parent);s=path.lstat()
    need(stat.S_ISDIR(s.st_mode) and not s.st_mode&0o022 and not ACL.intersection(os.listxattr(path,follow_symlinks=False))
         and not mounts_at(path))
    pin=raw_file(ENROLLED,64);marker=path/".gfctl-volume-id"
    need(re.fullmatch(rb"[a-f0-9]{32}\n?",pin) and raw_file(marker,64,data_leaf=True)==pin
         and marker.lstat().st_dev==s.st_dev)
    machine=raw_file(MACHINE,64).rstrip(b"\n")
    need(re.fullmatch(rb"[a-f0-9]{32}",machine) and machine!=b"0"*32)
    return {"machine":sha(b"gf3-same-host-release-v1:"+machine),"volume":volume,"source_dev":s.st_dev,
            "source_ino":s.st_ino,"marker_ino":marker.lstat().st_ino,"marker_sha256":sha(pin)}


def enrollment(volume,helper_bytes):
    need(type(helper_bytes) is bytes and 0<len(helper_bytes)<=32768)
    return {"kind":"gfctl-fixed-readonly-mirror/1","scope":"local-read-only-no-writer-no-app-control",
            "target":str(TARGET),"unit_sha256":sha(UNIT),"helper_sha256":sha(helper_bytes),**descriptor(volume)}


def _sync(p):
    fd=os.open(p,O_DIR)
    try:os.fsync(fd)
    finally:os.close(fd)


def _put(p,data,mode):
    if os.path.lexists(p):
        need(raw_file(p,len(data),mode)==data);return
    safe_dir(p.parent);fd,tmp=tempfile.mkstemp(prefix=".gfctl-rview-",dir=p.parent)
    try:
        with os.fdopen(fd,"wb") as f:
            os.fchmod(f.fileno(),mode);f.write(data);f.flush();os.fsync(f.fileno())
        lib=ctypes.CDLL(None,use_errno=True)
        need(lib.renameat2(-100,os.fsencode(tmp),-100,os.fsencode(p),1)==0)
        _sync(p.parent);need(raw_file(p,len(data),mode)==data)
    finally:
        if os.path.lexists(tmp):os.unlink(tmp)


def _unit_surface():
    safe_dir(SYSTEM);safe_dir(LINK.parent)
    # Never install over a vendor/runtime unit, per-unit drop-in, alias, or mask.
    for d in (SYSTEM,Path("/run/systemd/system"),Path("/usr/local/lib/systemd/system"),Path("/usr/lib/systemd/system")):
        need(not os.path.lexists(d/(SERVICE+".d")) and (d==SYSTEM or not os.path.lexists(d/SERVICE)))


def _exact(doc,helper):
    _unit_surface();safe_dir(CONFIG,True)
    need(raw_file(CONFIG/"approved.json",4096,0o600)==canon(doc) and set(x.name for x in CONFIG.iterdir())=={"approved.json"}
         and raw_file(HELPER,32768,0o700)==helper and raw_file(UNITFILE,4096,0o644)==UNIT
         and LINK.is_symlink() and os.readlink(LINK)==str(UNITFILE) and LINK.lstat().st_uid==0
         and doc==enrollment(doc["volume"],helper))


def _place_files(doc,helper_bytes):
    """Private filesystem part, only after external site authentication and stock locks. No source mutation."""
    need(doc==enrollment(doc["volume"],helper_bytes));_unit_surface();safe_dir(CONFIG.parent);safe_dir(HELPER.parent)
    if not os.path.lexists(CONFIG):
        need(not any(os.path.lexists(p) for p in (UNITFILE,LINK,HELPER,ROOT)))
        CONFIG.mkdir(mode=0o700);_sync(CONFIG.parent)
    safe_dir(CONFIG,True)
    if not os.path.lexists(CONFIG/"approved.json"):
        need(not any(CONFIG.iterdir()) and not any(os.path.lexists(p) for p in (UNITFILE,LINK,HELPER,ROOT)))
    _put(CONFIG/"approved.json",canon(doc),0o600)
    _put(HELPER,helper_bytes,0o700);_put(UNITFILE,UNIT,0o644)
    if not os.path.lexists(LINK):os.symlink(str(UNITFILE),LINK);_sync(LINK.parent)
    _exact(doc,helper_bytes)


def _kernel_ro(doc):
    safe_dir(ROOT,True);src=location(doc["volume"]);rows=mounts_at(ROOT)
    need(len(rows)==1 and rows[0][0]==os.fsencode(TARGET) and {b"ro",b"nosuid",b"nodev",b"noexec"}<=rows[0][2]
         and b"rw" not in rows[0][2] and id_(src.lstat())==id_(TARGET.lstat())==(doc["source_dev"],doc["source_ino"])
         and os.statvfs(TARGET).f_flag&FLAGS==FLAGS)
    boot=Path("/proc/sys/kernel/random/boot_id").read_text("ascii").strip()
    need(re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}",boot))
    return {"kind":"gfctl-fixed-readonly-boot/1","boot":boot,"mount_id":rows[0][1],"source_dev":doc["source_dev"],
            "source_ino":doc["source_ino"],"enrollment_sha256":sha(canon(doc)),"kernel_readonly":True}


def verify_view(doc):
    helper=raw_file(HELPER,32768,0o700);_exact(doc,helper);facts=_kernel_ro(doc)
    need(raw_file(RECEIPT,4096,0o600)==canon(facts) and set(x.name for x in ROOT.iterdir())=={"data","boot.json"})
    return facts


def _attach(doc):
    # No bind/remount fallback. Make inaccessible detached tree RO *before* attaching it.
    need(not mounts_at(ROOT) and not os.path.lexists(RECEIPT))
    safe_dir(TARGET,True);need(not any(TARGET.iterdir()))
    lib=ctypes.CDLL(None,use_errno=True)
    lib.open_tree.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_uint]
    lib.mount_setattr.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_uint,ctypes.c_void_p,ctypes.c_size_t]
    lib.move_mount.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint]
    src=os.open(location(doc["volume"]),O_DIR);dst=os.open(TARGET,O_DIR);tree=-1
    try:
        need(id_(os.fstat(src))==(doc["source_dev"],doc["source_ino"]))
        tree=lib.open_tree(src,b"",0x1000|os.O_CLOEXEC|1)  # AT_EMPTY_PATH, OPEN_TREE_CLONE
        need(tree>=0)
        attrs=(ctypes.c_uint64*4)(15,0,1<<18,0)  # RDONLY/NOSUID/NODEV/NOEXEC and MS_PRIVATE
        need(lib.mount_setattr(tree,b"",0x1000,ctypes.byref(attrs),ctypes.sizeof(attrs))==0
             and os.fstatvfs(tree).f_flag&FLAGS==FLAGS and id_(os.fstat(tree))==id_(os.fstat(src))
             and not mounts_at(ROOT) and os.path.samestat(os.fstat(dst),TARGET.lstat())
             and descriptor(doc["volume"]).items()<=doc.items())
        need(lib.move_mount(tree,b"",dst,b"",4|64)==0)  # MOVE_MOUNT_{F,T}_EMPTY_PATH
    finally:
        if tree>=0:os.close(tree)
        os.close(dst);os.close(src)


def boot():
    helper=raw_file(HELPER,32768,0o700);doc=record(raw_file(CONFIG/"approved.json",4096,0o600));_exact(doc,helper)
    safe_dir(ROOT.parent)
    if not os.path.lexists(ROOT):ROOT.mkdir(mode=0o700)
    safe_dir(ROOT,True)
    if mounts_at(ROOT) or os.path.lexists(RECEIPT):return verify_view(doc)  # never adopt a foreign or incomplete mount
    if not os.path.lexists(TARGET):TARGET.mkdir(mode=0o700)
    need({x.name for x in ROOT.iterdir()}=={"data"})
    _attach(doc);facts=_kernel_ro(doc);_put(RECEIPT,canon(facts),0o600)
    return verify_view(doc)


def _withdraw_files(doc,helper):
    _exact(doc,helper)
    if os.path.lexists(ROOT):
        safe_dir(ROOT,True)
        if mounts_at(ROOT) or os.path.lexists(RECEIPT):
            verify_view(doc)
            lib=ctypes.CDLL(None,use_errno=True)
            need(lib.umount2(os.fsencode(TARGET),8)==0)  # UMOUNT_NOFOLLOW, not force, not detach
            need(not mounts_at(ROOT));RECEIPT.unlink()
        need(not mounts_at(ROOT) and set(p.name for p in ROOT.iterdir())<={"data"})
        if os.path.lexists(TARGET):
            safe_dir(TARGET,True);TARGET.rmdir()  # empty only
        ROOT.rmdir()
    LINK.unlink();_sync(LINK.parent);UNITFILE.unlink();_sync(UNITFILE.parent)
    HELPER.unlink();_sync(HELPER.parent);(CONFIG/"approved.json").unlink();CONFIG.rmdir();_sync(CONFIG.parent)


def systemctl(*args):
    need(args in (("daemon-reload",),("start",SERVICE),("stop",SERVICE),("show","-p","DropInPaths","--value",SERVICE),
                  ("show","-p","FragmentPath","--value",SERVICE),("is-active",SERVICE),("is-enabled",SERVICE)))
    return subprocess.check_output(("/usr/bin/systemctl","--system","--no-pager",*args),stdin=subprocess.DEVNULL,
               stderr=subprocess.DEVNULL,timeout=35,cwd="/",env=ENV).strip()


def systemd_ready():
    need(systemctl("show","-p","FragmentPath","--value",SERVICE)==os.fsencode(UNITFILE)
         and systemctl("show","-p","DropInPaths","--value",SERVICE)==b""
         and systemctl("is-enabled",SERVICE)==b"enabled")


if __name__=="__main__":
    try:
        need(sys.platform=="linux" and os.getuid()==os.geteuid()==0 and Path(__file__)==HELPER and len(sys.argv)==1
             and sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode)
        os.umask(0o077);boot();print("GFCTL_FIXED_READONLY_VIEW_VERIFIED")
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError,subprocess.SubprocessError):
        print("GFCTL_FIXED_READONLY_VIEW_NOT_CONFIRMED",file=sys.stderr);raise SystemExit(3)
