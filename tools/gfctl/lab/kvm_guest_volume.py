#!/usr/bin/env python3
"""Create ONE synthetic first-writer volume on an empty, specifically witnessed native VM.
Run from the controller over its independently pinned administrative SSH. This never repairs or adopts.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import sqlite3
import stat
import subprocess
from contextlib import closing

MEDIA = Path("/run/gf3-evening-media")
BASE = Path("/var/lib/gfctl-lab-data")
GIF = "aabbccddeeff00112233445566778899.gif"
POLICY = b"#!/bin/sh\nexit 101\n"
ID = r"[0-9a-f]{32}"
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
SHA = r"[0-9a-f]{64}"


def need(v, msg):
    if not v:
        raise ValueError(msg)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read(path):
    return Path(path).read_text().strip()


def cmd(*args, check=True):
    return subprocess.run(args, check=check, stdin=subprocess.DEVNULL, capture_output=True,
                          timeout=25, text=True, env={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL":"C",
                          "HOME":"/nonexistent", "DOCKER_CONFIG":"/nonexistent"})


def fresh(a):
    for value, regex in ((a.vm_uuid, UUID), (a.boot_id, UUID), (a.run, ID), (a.volume, "vol-"+ID), (a.fixture_sha256, SHA)):
        need(isinstance(value, str) and re.fullmatch(regex, value), "invalid independently supplied binding")
    need(os.geteuid()==0 and platform.system()=="Linux" and platform.machine()=="x86_64", "dedicated Ubuntu guest required")
    osinfo=platform.freedesktop_os_release()
    need((osinfo["ID"],osinfo["VERSION_ID"])==("ubuntu","26.04") and
         cmd("/usr/bin/systemd-detect-virt","--vm").stdout.strip() in {"kvm","qemu"}, "not native disposable Ubuntu")
    need(re.fullmatch(r"gf3ev-[a-z0-9-]{4,48}",platform.node()) and
         read("/etc/gf3-qemu-attached")==a.vm_uuid==read("/sys/class/dmi/id/product_uuid").lower() and
         read("/proc/sys/kernel/random/boot_id")==a.boot_id, "stale or foreign specific VM")
    for x in ("/opt/gf","/etc/gfctl-v2","/etc/gfctl-disposable.json","/etc/gfctl-lab-trust",
              "/usr/local/bin/gfctl","/var/lib/gfctl-lab",str(BASE)):
        need(not os.path.lexists(x), "previous installation, writer or partially prepared disk; refuse adoption")
    machine=read("/etc/machine-id");need(re.fullmatch(ID,machine), "no machine identity")
    for af in ("-4","-6"):
        routes=json.loads(cmd("/usr/sbin/ip","-j",af,"route","show","table","all").stdout)
        need(not any(x.get("dst")=="default" for x in routes), "guest can route externally")
    mounts=Path("/proc/self/mountinfo").read_text().splitlines()
    need(not any(x.split(" - ",1)[1].split()[0] in {"cifs","nfs","nfs4","virtiofs","9p","vboxsf","fuse.sshfs"} for x in mounts), "shared mount")
    at=[x for x in mounts if x.split()[4]==str(MEDIA)]
    need(len(at)==1 and at[0].split(" - ",1)[1].split()[0]=="iso9660" and "ro" in at[0].split()[5].split(","), "fixed read-only seed CD required")
    cmd("/usr/bin/systemctl","is-active","--quiet","docker.service")
    need(cmd("/usr/bin/docker","--host","unix:///run/docker.sock","ps","-aq").stdout.strip()=="", "container or previous writer exists")
    for unit in ("gf3-guard.service","gf3-guard.timer","gf3-backup.timer","gf3-maintenance.service","gf3-app.service","nginx.service"):
        z=cmd("/usr/bin/systemctl","show",unit,"-p","LoadState","-p","ActiveState",check=False)
        s=dict(v.split("=",1) for v in z.stdout.splitlines() if "=" in v)
        need(z.returncode in (0,4) and s.get("ActiveState")=="inactive" and
             (s.get("LoadState") in {"not-found","masked"} or
              (unit=="nginx.service" and cmd("/usr/bin/systemctl","is-enabled",unit,check=False).stdout.strip() in {"masked","disabled"})),
             "legacy manager or system proxy not excluded")
    f=MEDIA/"fixture.json"; need(sha(f)==a.fixture_sha256,"wrong controller-pinned test fixture")
    data=json.loads(f.read_bytes())
    db=MEDIA/"seed/SQLite.db"; gif=MEDIA/"seed/communication-gifs"/GIF
    need(set(data)=={"database_sha256","original_gif_sha256"} and
         set(x.name for x in db.parent.iterdir())=={"SQLite.db","communication-gifs"} and
         set(x.name for x in gif.parent.iterdir())=={GIF}, "unexpected test volume members")
    for p in (db,gif,f):
        need(stat.S_ISREG(p.lstat().st_mode) and not p.is_symlink() and 0<p.stat().st_size<=128<<20,"unexpected seed member")
    need(sha(db)==data["database_sha256"] and sha(gif)==data["original_gif_sha256"] and
         gif.read_bytes()[:6] in (b"GIF87a",b"GIF89a"), "source test bytes changed")
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro&immutable=1",uri=True)) as c:
        need(c.execute("PRAGMA integrity_check").fetchall()==[("ok",)] and not c.execute("PRAGMA foreign_key_check").fetchall()
             and c.execute('SELECT count(*) FROM "__EFMigrationsHistory"').fetchone()==(90,), "unqualified R3 baseline")
    # These are exclusive creates on a positively identified empty machine. Failures are retained for review.
    os.umask(0o077)
    BASE.mkdir(mode=0o755)
    rr=BASE/a.run;rr.mkdir(mode=0o755)
    p=rr/"primary";p.mkdir(mode=0o700)
    q=p/"communication-gifs";q.mkdir(mode=0o700)
    for source,out in ((db,p/"SQLite.db"),(gif,q/GIF)):
        with source.open("rb") as src,out.open("xb") as dst:
            shutil.copyfileobj(src,dst);dst.flush();os.fsync(dst.fileno())
        need(sha(out)==sha(source), "new volume readback mismatch")
        os.chown(out,1654,1654);out.chmod(0o600)
    marker=p/".gfctl-volume-id"
    with marker.open("xb") as out:
        out.write((a.volume[4:]+"\n").encode());out.flush();os.fsync(out.fileno())
    marker.chmod(0o444)
    # This root-owned ancestor must be traversable by the service; data itself remains owner-only.
    BASE.chmod(0o755);rr.chmod(0o755)
    os.chown(p,1654,1654);os.chown(q,1654,1654)
    for d in (q,p,rr,BASE,BASE.parent):
        fd=os.open(d,os.O_DIRECTORY)
        try: os.fsync(fd)
        finally: os.close(fd)
    pol=Path("/usr/sbin/policy-rc.d")
    if not os.path.lexists(pol):
        with pol.open("xb") as out:
            out.write(POLICY);out.flush();os.fsync(out.fileno())
        pol.chmod(0o755)
    st=pol.lstat()
    need(stat.S_ISREG(st.st_mode) and st.st_uid==0 and not st.st_mode & 0o022 and
         pol.read_bytes()==POLICY and cmd(str(pol),"docker","start",check=False).returncode==101, "no exact deny-start policy")
    vs=p.stat();ds=(p/"SQLite.db").stat()
    return dict(kind="gfctl-native-fresh-volume/1",vm_uuid=a.vm_uuid,machine_id=machine,boot_id=a.boot_id,
                run=a.run,volume_id=a.volume,volume_device=vs.st_dev,volume_inode=vs.st_ino,db_device=ds.st_dev,db_inode=ds.st_ino,
                database_sha256=sha(p/"SQLite.db"),gif_sha256=sha(q/GIF),fixture_sha256=sha(f),
                policy_rc_sha256=sha(pol),v1_disabled=True,empty_docker=True,delivery_sinks="loopback-only")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("vm-uuid","boot-id","run","volume","fixture-sha256"):
        p.add_argument("--"+name,required=True)
    print(json.dumps(fresh(p.parse_args()),sort_keys=True))
