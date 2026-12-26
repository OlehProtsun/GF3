#!/usr/bin/python3 -ISB
"""Disposable GitHub-hosted offsite LAB only. Keep the runner/PID1's original /opt intact.
Copy beside native_single_host_offsite-push.py in exact TOOL checkout, fill the two release pins.
This wrapper is LAB-only, never an installer, and never enables enrolled backup/mail.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess as sp
import sys

# Root updates these two constants from the independently verified final TOOL and built kit.
PIN_TOOL="59c1c62adf2ee5cbd97f238cf493faa113c2e8e1"
PIN_KIT="4da09f63f0517ed07269cda495e631608fd5726ad60d271d53b7010ccd8d848d"
PIN_FIXTURE="aed5de23aa81216eb9a5c3eefc66b1af7b0a58d03b833ec246830252464225ad"
BRANCH="refs/heads/codex/gf3-single-server-simplified-offsite-1226"
ACL=("system.posix_acl_access","system.posix_acl_default")
TIMER=Path("/run/systemd/system/gfctl-v2-offsite.timer")
SERVICE=TIMER.with_suffix(".service")
SDROP=SERVICE.with_name(SERVICE.name+".d")
TDROP=TIMER.with_name(TIMER.name+".d")
ENABLE=TIMER.parent/"timers.target.wants"/TIMER.name
RECEIPT=Path("/var/lib/gfctl-native-offsite-receipt.json")
MOUNT_RECEIPT=Path("/var/lib/gfctl-native-offsite-mount-receipt.json")
ALIAS=Path("/usr/local/bin/gfctl-v2")
ENTRY=Path("/opt/gfctl-v2-operator/bin/gfctl")
SAFE_ENV={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C","HOME":"/nonexistent","SYSTEMD_PAGER":"cat"}


def need(ok,msg):
    if not ok:raise RuntimeError(msg)


def digest(raw):return hashlib.sha256(raw).hexdigest()

def same(a,b):return os.path.samestat(a,b)

def run(*argv,timeout=30):return sp.run(argv,stdout=sp.PIPE,stderr=sp.DEVNULL,timeout=timeout,check=True,env=SAFE_ENV).stdout


def acl_snapshot(path):
    present=set(os.listxattr(path,follow_symlinks=False))
    return tuple(os.getxattr(path,k,follow_symlinks=False) if k in present else None for k in ACL)


def opt_snapshot(path):
    st=path.lstat();need(stat.S_ISDIR(st.st_mode),"not an ordinary /opt directory")
    return (st.st_dev,st.st_ino,st.st_uid,st.st_gid,stat.S_IMODE(st.st_mode),acl_snapshot(path))


def check_hosted(e):
    need(e.get("GITHUB_ACTIONS")=="true" and e.get("RUNNER_ENVIRONMENT")=="github-hosted" and
         e.get("GITHUB_REPOSITORY")=="OlehProtsun/GF3" and e.get("GITHUB_REF")==BRANCH and
         e.get("GITHUB_EVENT_NAME") in ("workflow_dispatch","push") and
         re.fullmatch(r"[1-9][0-9]{1,19}",e.get("GITHUB_RUN_ID","")) and
         re.fullmatch(r"[1-9][0-9]{0,5}",e.get("GITHUB_RUN_ATTEMPT","")),"not exact isolated hosted offsite workflow")
    uid=int(e.get("SUDO_UID","0"));gid=int(e.get("SUDO_GID","0"))
    need(0<uid<65534 and 0<gid<65534,"expected isolated sudo-runner identity")
    return uid,gid


def listed_native_units():
    # list-units is rc0/empty for absent units, unlike status/show no-such-unit errors.
    raw=run("/usr/bin/systemctl","list-units","--all","--full","--plain","--no-pager","--no-legend",SERVICE.name,TIMER.name)
    need(len(raw)<=8192,"unexpected bounded native unit list")
    found={}
    for line in raw.decode("ascii").strip().splitlines():
        fields=line.split(maxsplit=4)
        need(len(fields)>=4 and fields[0] in (SERVICE.name,TIMER.name) and fields[0] not in found,"unknown native unit list row")
        found[fields[0]]=fields[2]  # ActiveState; never print descriptions or IDs.
    return found


def check_empty():
    # Check ORIGINAL /opt before hiding anything. Same fixed non-opt paths as the underlying fixture.
    fixed=(Path("/opt/gfctl-v2-live-tool"),Path("/opt/gfctl-v2-operator"),Path("/opt/gf"),Path("/opt/gfctl-v2-operator.pending"),
           Path("/usr/local/libexec/gf3"),Path("/usr/local/libexec/gfctl-operator-kit"),Path("/var/lib/gfctl-v2-managed-hooks"),
           Path("/usr/local/libexec/gfctl-v2"),Path("/etc/gfctl-v2-managed-hooks"),Path("/etc/gfctl"),
           Path("/var/lib/gf3-deploy"),Path("/run/lock/gf3-prod-deploy.lock"),Path("/usr/local/bin/gfctl"),ALIAS,
           Path("/etc/gfctl-v2-offsite"),Path("/etc/gfctl-v2/notifications.json"),Path("/var/lib/docker/volumes/gf3-data"),
           Path("/var/lib/gfctl-v2-offsite"),Path("/var/lib/gfctl-v2-notify"),Path("/var/lib/gfctl-v2-restore-drills"),
           RECEIPT,MOUNT_RECEIPT,SERVICE,TIMER,SDROP,TDROP,ENABLE)
    need(not any(os.path.lexists(p) for p in fixed),"existing GF3 or native fixture path; no mount or unit changes")
    need(not listed_native_units(),"native units already known to systemd; no mount or unit changes")


def new_private(fd,path,*,directory,mode):
    s=os.fstat(fd);need((stat.S_ISDIR(s.st_mode) if directory else stat.S_ISREG(s.st_mode) and s.st_nlink==1) and
                       s.st_uid==s.st_gid==0 and not s.st_mode&0o077 and same(s,path.lstat()),"not newly private created inode")
    present=set(os.listxattr(fd))
    for key in ACL:
        if key in present:os.removexattr(fd,key)
    os.fchmod(fd,mode);end=os.fstat(fd)
    need(same(s,end) and same(end,path.lstat()) and stat.S_IMODE(end.st_mode)==mode and not set(ACL).intersection(os.listxattr(fd)),
         "new fixture ACL-free inode not confirmed")
    return end


def scratch(source):
    parent=os.open(source.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    created=None
    try:
        p=os.fstat(parent);need(p.st_uid==p.st_gid==0 and not p.st_mode&0o022 and same(p,source.parent.lstat()),"scratch parent not trusted")
        os.mkdir(source.name,0o700,dir_fd=parent)  # EEXIST never allowed
        fd=os.open(source.name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=parent)
        try:created=os.fstat(fd);st=new_private(fd,source,directory=True,mode=0o700)
        finally:os.close(fd)
        return st
    except BaseException:
        if created is not None and same(created,source.lstat()) and not any(source.iterdir()):source.rmdir()
        raise
    finally:os.close(parent)


def enter_private_mount_namespace():
    before=Path("/proc/self/ns/mnt").stat();pid1=Path("/proc/1/ns/mnt").stat()
    os.unshare(os.CLONE_NEWNS)
    after=Path("/proc/self/ns/mnt").stat();need(not same(before,after) and not same(pid1,after),"private mount namespace not created")
    run("/usr/bin/mount","--make-rprivate","/")
    # Check propagation tags, not merely a successful mount command. No shared mounts can
    # propagate our "/opt" overlay to PID1 or the GitHub runner's separate mount namespace.
    rows=Path("/proc/self/mountinfo").read_text().splitlines();need(rows and len(rows)<10000,"unbounded mount inventory")
    for row in rows:
        fields=row.split();end=fields.index("-");need(not any(v.startswith(("shared:","master:")) for v in fields[6:end]),"mount propagation still enabled")


def owned_file(path,wanted):
    if not os.path.lexists(path):return False
    st=path.lstat();need(stat.S_ISREG(st.st_mode) and st.st_uid==st.st_gid==0 and st.st_nlink==1 and not st.st_mode&0o022 and
         0<=st.st_size<=65536 and path.read_bytes()==wanted,"unexpected fixture file during cleanup; do not touch")
    return True


def stop_own_units(source,product):
    # Existing paths were all absent before fixture. Nevertheless authenticate our exact known
    # product unit bytes and LAB drop-ins before stopping or unlinking anything.
    expected={SERVICE:(product/"tools/gfctl/controller-systemd"/SERVICE.name).read_bytes(),
              TIMER:(product/"tools/gfctl/controller-systemd"/TIMER.name).read_bytes(),
              SDROP/"private-opt.conf":("[Service]\nBindReadOnlyPaths="+str(source)+":/opt\n").encode("ascii"),
              TDROP/"qualify.conf":b"[Timer]\nOnActiveSec=3s\nAccuracySec=100ms\n"}
    present=[p for p,v in expected.items() if owned_file(p,v)]
    before=listed_native_units()
    known={p.name for p in (TIMER,SERVICE) if p in present}
    need(set(before)<=known,"unknown preexisting loaded native unit; keep fixture source")
    for p in (TIMER,SERVICE):
        if p.name in listed_native_units():run("/usr/bin/systemctl","stop",p.name,timeout=30)
    for name,state in listed_native_units().items():
        need(name in known and state in ("inactive","failed"),"native fixture unit is still active; keep owned source for safety")
        info=run("/usr/bin/systemctl","show",name,"--no-pager","--property=MainPID,ControlPID").decode("ascii")
        rows=dict(line.split("=",1) for line in info.splitlines() if "=" in line)
        need(rows.get("MainPID","0")=="0" and rows.get("ControlPID","0")=="0","native fixture process remains active")
    if os.path.lexists(ENABLE):
        st=ENABLE.lstat();need(stat.S_ISLNK(st.st_mode) and st.st_uid==st.st_gid==0 and os.readlink(ENABLE)==str(TIMER),"unknown timer enable link")
        ENABLE.unlink()
    for p in present:
        need(owned_file(p,expected[p]),"fixture bytes changed before cleanup")
        p.unlink()
    for p in (SDROP,TDROP):
        if os.path.lexists(p):
            st=p.lstat();need(stat.S_ISDIR(st.st_mode) and st.st_uid==st.st_gid==0 and not any(p.iterdir()),"unknown drop-in content; no recursive removal")
            p.rmdir()
    if present:run("/usr/bin/systemctl","daemon-reload",timeout=30)
    return True


def write_mount_receipt(d):
    fd=os.open(MOUNT_RECEIPT,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600)
    try:new_private(fd,MOUNT_RECEIPT,directory=False,mode=0o600)
    except BaseException:os.close(fd);raise
    with os.fdopen(fd,"wb") as f:f.write((json.dumps(d,sort_keys=True,separators=(",",":"))+"\n").encode());f.flush();os.fsync(f.fileno())


def main():
    a=argparse.ArgumentParser();a.add_argument("--kit",type=Path,required=True);a.add_argument("--tool-sha",required=True);a.add_argument("--receipt",type=Path,required=True);o=a.parse_args()
    need(os.getuid()==os.geteuid()==0 and sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode and
         Path("/proc/1/comm").read_text().strip()=="systemd" and Path("/proc/sys/kernel/hostname").read_text().strip()!="gf-prod-01",
         "root on fresh hosted systemd VM only")
    e=os.environ;uid,gid=check_hosted(e);check_empty()
    fixture=Path(__file__).resolve().with_name("native_single_host_offsite-push.py");product=fixture.parents[3]
    need(re.fullmatch(r"[0-9a-f]{40}",PIN_TOOL) and PIN_TOOL==o.tool_sha and
         run("/usr/bin/git","-c","safe.directory="+str(product),"-C",str(product),"rev-parse","HEAD").decode().strip()==PIN_TOOL,
         "final TOOL SHA not pinned or different checkout")
    need(re.fullmatch(r"[0-9a-f]{64}",PIN_KIT) and o.kit.is_file() and o.kit.stat().st_size<=32<<20 and
         digest(o.kit.read_bytes())==PIN_KIT and fixture.stat().st_size<65536 and digest(fixture.read_bytes())==PIN_FIXTURE and o.receipt==RECEIPT,
         "final kit, fixture or exact receipt bytes differ")
    kit_path=o.kit.resolve();need(not any(p.is_relative_to(Path("/opt")) for p in (fixture,product,kit_path,Path.cwd().resolve())),
                                  "fixture/interpreter inputs must not depend on original /opt")
    original=opt_snapshot(Path("/opt"));pid1=opt_snapshot(Path("/proc/1/root/opt"))
    need(original==pid1 and original[2] in (0,uid) and original[3] in (0,gid),"original hosted /opt identity/ownership unknown")
    os.umask(0o077)
    source=Path("/run")/("gfctl-native-opt-"+e["GITHUB_RUN_ID"]+"-"+e["GITHUB_RUN_ATTEMPT"])
    need(not os.path.lexists(source),"scratch already exists")
    # SIGTERM cleanup on the disposable runner. SIGKILL still destroys the private mount namespace;
    # no overlay can propagate to PID1. Only own known units are ever stopped in finally.
    def interrupted(number,_frame):raise SystemExit(128+number)
    for sig in (signal.SIGTERM,signal.SIGINT):signal.signal(sig,interrupted)
    made=None;mounted=False;stopped=False;unmounted=False;code=1
    try:
        made=scratch(source)
        fs=os.statvfs(source);need(fs.f_bavail*fs.f_frsize>=64<<20,"scratch volume lacks fixture headroom")
        enter_private_mount_namespace()
        run("/usr/bin/mount","--bind",str(source),"/opt");mounted=True
        need(same(made,Path("/opt").stat()) and opt_snapshot(Path("/proc/1/root/opt"))==original and not any(acl_snapshot(Path("/opt"))),
             "private bind not isolated from PID1 or unexpected ACL")
        allowed=("GITHUB_ACTIONS","GITHUB_REPOSITORY","GITHUB_EVENT_NAME","GITHUB_REF","GITHUB_RUN_ID","GITHUB_RUN_ATTEMPT","RUNNER_ENVIRONMENT","SUDO_UID","SUDO_GID")
        child={**SAFE_ENV,**{k:e[k] for k in allowed},"GFCTL_NATIVE_LAB_PRIVATE_OPT":"private-opt-bind-v1"}
        p=sp.run(["/usr/bin/python3","-I","-S","-B",str(fixture),"--kit",str(kit_path),"--tool-sha",PIN_TOOL,"--receipt",str(RECEIPT)],env=child,timeout=570,check=False)
        code=p.returncode
    finally:
        try:
            if made is not None:stopped=stop_own_units(source,product)
        finally:
            if mounted or (made is not None and same(made,Path("/opt").stat())):
                # Even interruption between bind and flag assignment must unmount, but never
                # issue umount in the manager namespace or against its original source.
                need(not same(Path("/proc/self/ns/mnt").stat(),Path("/proc/1/ns/mnt").stat()) and
                     same(made,Path("/opt").stat()),"unexpected mount identity; no unmount of original")
                run("/usr/bin/umount","/opt")  # NOT force/lazy; private namespace only
                unmounted=True
            else:unmounted=True
            unchanged=opt_snapshot(Path("/proc/1/root/opt"))==original and opt_snapshot(Path("/opt"))==original
            need(unchanged and unmounted,"original /opt not proven unchanged after private unmount")
            if made is not None and stopped:
                if os.path.lexists(ALIAS):
                    st=ALIAS.lstat();need(stat.S_ISLNK(st.st_mode) and st.st_uid==st.st_gid==0 and os.readlink(ALIAS)==str(ENTRY),"unexpected native alias; don't unlink")
                    ALIAS.unlink()
                need(same(made,source.lstat()) and source.lstat().st_uid==0 and not any(acl_snapshot(source)),"scratch identity not preserved; do not remove")
                mounts=[line.split()[4] for line in Path("/proc/self/mountinfo").read_text().splitlines()]
                need(not any(x==str(source) or x.startswith(str(source)+"/") for x in mounts),"unexpected mount in private scratch; no removal")
                shutil.rmtree(source)  # fd-based Linux removal of our unique new scratch only, after unmount/no active service
            outcome={"kind":"gfctl-native-private-opt-lab-only/1","tool_sha":PIN_TOOL,"kit_sha256":PIN_KIT,
                "host_opt_acl_present":[v is not None for v in original[-1]],"original_pid1_and_runner_opt_unchanged":unchanged,
                "private_unmount":unmounted,"own_units_stopped":stopped,"scratch_removed":not os.path.lexists(source),"native_exit":code}
            print(json.dumps({"lab_private_opt_teardown":outcome},sort_keys=True),flush=True)
            if code==0:
                need(stopped and outcome["scratch_removed"] and RECEIPT.is_file() and RECEIPT.stat().st_size<=65536,"missing terminal native evidence or teardown")
                rs=RECEIPT.lstat();need(stat.S_ISREG(rs.st_mode) and rs.st_uid==rs.st_gid==0 and rs.st_nlink==1 and
                    stat.S_IMODE(rs.st_mode)==0o600 and not any(acl_snapshot(RECEIPT)),"untrusted native receipt inode")
                raw=RECEIPT.read_bytes();doc=json.loads(raw);need(doc["tool_sha"]==PIN_TOOL and doc["package_sha256"]==PIN_KIT and
                    doc["actual_service_private_opt_inode_verified"] is True and doc["pid1_original_opt_separate"] is True and doc["real_systemd_trigger"] is True,
                    "native receipt did not verify actual private service mount")
                outcome["native_receipt_sha256"]=digest(raw);write_mount_receipt(outcome)
    return code


if __name__=="__main__":raise SystemExit(main())
