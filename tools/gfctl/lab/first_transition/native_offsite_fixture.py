"""Fresh GitHub-hosted Ubuntu VM ONLY. Actual signed slot + stock operator installer + systemd timer.
No remote repository/config/secrets, no cloud API, no Docker operation, no production flags.
"""
import argparse
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import runpy
import stat
import traceback
import subprocess as sp
import tempfile
import time
import threading
import zipfile


def require(x,msg):
    if not x:raise RuntimeError(msg)
def canon(obj):return json.dumps(obj,separators=(",",":"),sort_keys=True).encode()
def h(raw):return hashlib.sha256(raw).hexdigest()
def run(*cmd,**kw):return sp.run(list(cmd),stdout=sp.PIPE,stderr=sp.PIPE,check=True,timeout=60,**kw).stdout
ACL_NAMES=("system.posix_acl_access","system.posix_acl_default")

def acl_flags(fd):
    present=set(os.listxattr(fd));return [name in present for name in ACL_NAMES]


def verify_fixture_fd(fd,path,*,directory,require_private=False):
    st=os.fstat(fd)
    require((stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode) and st.st_nlink==1)
            and st.st_uid==st.st_gid==0 and not st.st_mode&0o022 and os.path.samestat(st,path.lstat()),
            "untrusted fixture inode or unexpected writable mode")
    if require_private:require(not any(acl_flags(fd)),"fixture inode still has extended ACL")
    return st


def clean_created(fd,path,*,directory,mode):
    # ONLY a newly atomically created inode; creation used 0700 directory / 0600 file.
    # A hostile/default inherited ACL may exist even with umask. Do not remove any ACL on
    # an existing path; fd ownership, name, link count, type and effective write mask first.
    st=verify_fixture_fd(fd,path,directory=directory)
    require(stat.S_IMODE(st.st_mode)&0o077==0,"unexpected initially shared fixture inode")
    for name,present in zip(ACL_NAMES,acl_flags(fd)):
        if present:os.removexattr(fd,name)
    os.fchmod(fd,mode)
    end=verify_fixture_fd(fd,path,directory=directory,require_private=True)
    require(os.path.samestat(st,end) and stat.S_IMODE(end.st_mode)==mode,"private fixture permissions not confirmed")


def fixture_directory(path):
    """Return verified directory fd, making only missing LAB fixture components one at a time."""
    flags=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC
    try:fd=os.open(path,flags)
    except FileNotFoundError:
        require(path!=path.parent,"fixture parent missing")
        parent=fixture_directory(path.parent)
        try:
            os.mkdir(path.name,0o700,dir_fd=parent)  # EEXIST is a refusal, never cleanup of raced data.
            fd=os.open(path.name,flags,dir_fd=parent)
            try:clean_created(fd,path,directory=True,mode=0o700)
            except BaseException:os.close(fd);raise
        finally:os.close(parent)
        return fd
    try:verify_fixture_fd(fd,path,directory=True)
    except BaseException:os.close(fd);raise
    return fd  # existing root-owned ACL/mode is not touched here.


def write_created(parent,p,b,mode):
    fd=os.open(p.name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=parent)
    try:clean_created(fd,p,directory=False,mode=mode)
    except BaseException:os.close(fd);raise
    with os.fdopen(fd,"wb") as f:f.write(b)


def write(p,b,mode=0o600):
    parent=fixture_directory(p.parent)
    try:write_created(parent,p,b,mode)
    finally:os.close(parent)


def write_stock_lock(p):
    # Match the stock lock's exact sticky parent exception; do NOT normalize /run/lock.
    # This particular name was checked absent before any hosted fixture setup.
    require(p==Path("/run/lock/gf3-prod-deploy.lock"),"not the exact disposable stock lock")
    parent=os.open(p.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        st=os.fstat(parent)
        require(stat.S_ISDIR(st.st_mode) and st.st_uid==st.st_gid==0 and
                (not st.st_mode&0o022 or st.st_mode&stat.S_ISVTX) and os.path.samestat(st,p.parent.lstat()),
                "stock sticky lock parent not trusted")
        write_created(parent,p,b"",0o600)
        require(os.path.samestat(st,p.parent.lstat()),"stock lock parent identity changed")
    finally:os.close(parent)


# Exact parent paths of the stock operator, runner-only units and reviewed machine file.
# This helper is run ONLY after the hosted/empty/exact-SHA gates. Never recurse, follow a
# symlink, widen permissions, touch existing GF3 data, or modify any runtime/trust file.
ANCESTORS=("/","/etc","/opt","/usr","/usr/local","/usr/local/bin","/usr/local/libexec",
           "/var","/var/lib","/run","/run/systemd","/run/systemd/system")

def seal_fixture_directory(path,runner_uid,runner_gid,*,permit_change=True,report=None):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        st=os.fstat(fd)
        before=[st.st_uid==0,st.st_gid==0,not bool(st.st_mode&0o022)];acl_before=acl_flags(fd)
        if report is not None:report({"before":before,"acl_before":acl_before})
        require(stat.S_ISDIR(st.st_mode) and os.path.samestat(st,path.lstat()) and
                st.st_uid in (0,runner_uid) and st.st_gid in (0,runner_gid),"unknown runner ancestor ownership")
        # The stock protected_dir checks root:root and mode &022; POSIX ACL's mask is encoded
        # in group mode bits. A safe existing access/default ACL is not a reason to delete it.
        # A narrowly required fchmod on a hosted ancestor can reduce the effective ACL mask;
        # never delete its access/default ACL. New descendants are scrubbed separately.
        if not all(before):
            require(permit_change,"untrusted hosted root; no automatic fix")
            if not (before[0] and before[1]):os.fchown(fd,0,0)
            if not before[2]:os.fchmod(fd,stat.S_IMODE(os.fstat(fd).st_mode)&~0o022)
        end=os.fstat(fd)
        after=[end.st_uid==0,end.st_gid==0,not bool(end.st_mode&0o022)]
        acl_after=acl_flags(fd)
        require(all(after) and acl_after==acl_before and os.path.samestat(end,st) and os.path.samestat(end,path.lstat()),
                "runner ancestor custody/ACL preservation not confirmed")
        return {"before":before,"after":after,"acl_before":acl_before,"acl_after":acl_after}
    finally:os.close(fd)


def prepare_fixture_ancestors():
    uid=int(os.environ.get("SUDO_UID","0"));gid=int(os.environ.get("SUDO_GID","0"))
    require(0<uid<65534 and 0<gid<65534,"expected isolated sudo-runner identity")
    facts=[]
    for i,name in enumerate(ANCESTORS):
        p=Path(name)
        if name=="/usr/local/libexec" and not os.path.lexists(p):continue  # created below by fixed umask
        def report(row):print(json.dumps({"lab_ancestor_before":{"ancestor_index":i,**row}},sort_keys=True),flush=True)
        try:facts.append({"ancestor_index":i,**seal_fixture_directory(p,uid,gid,permit_change=i!=0,report=report)})
        except Exception as exc:
            print(json.dumps({"lab_ancestor_refused":{"ancestor_index":i,"type":type(exc).__name__}},sort_keys=True),flush=True)
            raise
    # Path identifiers are fixed indices in ANCESTORS; only root/private flags, never uid/host-id or arbitrary output.
    print(json.dumps({"lab_ancestor_custody":facts},sort_keys=True),flush=True)
    return facts


def invoke_install(okit,*,propose=False):
    argv=["/usr/bin/python3","-I","-S","-B",str(okit/"install.py")]+(["--propose"] if propose else [])
    proc=sp.run(argv,stdout=sp.PIPE,stderr=sp.PIPE,timeout=60,check=False)
    if proc.returncode==0:return proc.stdout
    # No raw stderr or environment. Expose only exact bounded installer failure marker;
    # a read-only replay of proposal identifies the stock guard site, but NEVER grants admission.
    evidence={"phase":"proposal" if propose else "placement","rc":proc.returncode,
              "installer_refusal_marker":b"GFCTL_OPERATOR_INSTALL_NOT_CONFIRMED" in proc.stderr.splitlines()}
    if propose:
        try:
            ins=runpy.run_path(str(okit/"install.py"));payload=ins["source"](okit/"gfctl")
            op={"__file__":str(okit/"gfctl"),"__name__":"_inert_diagnostic"}
            exec(compile(payload,str(okit/"gfctl"),"exec"),op)
            ins["proposal"](payload,op)
            evidence["read_only_diagnostic"]="proposal-now-passed-still-refused"
        except Exception as exc:
            allowed={str(okit/"gfctl"):"operator",str(okit/"install.py"):"installer"}
            evidence["read_only_diagnostic"]={"type":type(exc).__name__,
                "frames":[[allowed[x.filename],x.name,x.lineno] for x in traceback.extract_tb(exc.__traceback__)
                          if x.filename in allowed][-8:]}
            if isinstance(exc,OSError):evidence["read_only_diagnostic"]["errno"]=exc.errno
    print(json.dumps({"native_install_refused":evidence},sort_keys=True),flush=True)
    raise RuntimeError("actual installed operator refused; no LAB effect")


QUEUE_REFUSAL="system scheduler transaction active or unknown; no ownership change"
JOB_COMMAND=("/usr/bin/systemctl","--system","--plain","--no-pager","--no-legend","list-jobs")
UNIT_KINDS={"service","target","mount","socket","timer","scope","device","path","slice","automount","swap"}
JOB_ACTIONS={"start","stop","restart","reload","try-restart","reload-or-start","verify-active","nop"}


def summarize_queue(rc,raw):
    # Never disclose raw unit names, job IDs, unknown string fields or stderr.
    if rc!=0:return {"status":"nonzero-exit","rc":rc}
    if len(raw)>65536:return {"status":"oversize"}
    try:rows=raw.decode("ascii").strip().splitlines()
    except UnicodeError:return {"status":"malformed"}
    if not rows or rows==["No jobs running."]:return {"status":"quiet","count":0}
    if len(rows)>256:return {"status":"too-many"}
    kinds={};states={};actions={}
    for row in rows:
        m=re.fullmatch(r"\s*([0-9]{1,16})\s+([^\s\x00-\x1f]{1,255})\s+([a-z-]{1,24})\s+(waiting|running)\s*",row,flags=re.ASCII)
        if m is None:return {"status":"malformed"}
        _id,unit,action,state=m.groups();kind=unit.rsplit(".",1)[-1]
        if kind not in UNIT_KINDS:kind="other"
        if action not in JOB_ACTIONS:action="other"
        for counts,k in ((kinds,kind),(states,state),(actions,action)):counts[k]=counts.get(k,0)+1
    return {"status":"active","count":len(rows),"unit_kinds":kinds,"actions":actions,"states":states}


def observe_queue(jobs):
    require(tuple(jobs)==JOB_COMMAND,"unexpected stock list-jobs command")
    try:
        # Same command, environment and timeout as stock _quiet_scheduler. This is diagnostic
        # only; a quiet result DOES NOT authorize the next step (real stock inventory must pass).
        with tempfile.TemporaryFile() as out:
            proc=sp.run(jobs,stdout=out,stderr=sp.DEVNULL,env={"LC_ALL":"C","PATH":os.defpath,
                        "HOME":"/nonexistent","SYSTEMD_PAGER":"cat"},cwd="/",timeout=8,check=False)
            out.seek(0);return summarize_queue(proc.returncode,out.read(65537))
    except sp.TimeoutExpired:return {"status":"probe-timeout"}
    except OSError as exc:return {"status":"probe-os-error","errno":exc.errno}


def wait_quiet_inventory(measured,refused,jobs,phase,*,seconds=100):
    began=time.monotonic();deadline=began+seconds;attempts=0;last=None
    while True:
        attempts+=1
        try:
            # ONLY this unmodified stock guard can furnish the pinned fingerprint.
            result=measured()
            if attempts>1:print(json.dumps({"lab_scheduler_quiet":{"phase":phase,"attempts":attempts,
                            "wait_seconds":round(time.monotonic()-began,2)}},sort_keys=True),flush=True)
            return result
        except refused as exc:
            if str(exc)!=QUEUE_REFUSAL:raise  # unrelated custody/hash/job types must not be retried
            last=observe_queue(jobs)
            if last["status"] not in ("active","quiet"):
                print(json.dumps({"lab_scheduler_refused":{"phase":phase,"attempts":attempts,"queue":last}},sort_keys=True),flush=True)
                raise RuntimeError("actual systemd queue observation is invalid; no retry") from None
            remaining=deadline-time.monotonic()
            if remaining<=0:
                print(json.dumps({"lab_scheduler_timeout":{"phase":phase,"attempts":attempts,
                    "wait_seconds":round(time.monotonic()-began,2),"queue":last}},sort_keys=True),flush=True)
                raise  # actual stock refusal; do not cancel, suppress, skip or fabricate any job
            if attempts==1:print(json.dumps({"lab_scheduler_wait":{"phase":phase,"queue":last}},sort_keys=True),flush=True)
            time.sleep(min(1.0,remaining))
        except sp.TimeoutExpired:
            print(json.dumps({"lab_scheduler_refused":{"phase":phase,"attempts":attempts,
                             "queue":{"status":"stock-timeout"}}},sort_keys=True),flush=True)
            raise RuntimeError("stock scheduler observation timed out; no retry") from None


# Bounded diagnostic only, never raw systemd/journal output, private paths or credentials.
UNIT_STATES={"active","inactive","failed","activating","deactivating","maintenance","reloading","refreshing"}
UNIT_SUBSTATES={"waiting","elapsed","running","dead","failed","start","start-pre","start-post","exited","stop","stop-sigterm","stop-sigkill","auto-restart","final-sigterm","final-sigkill"}
UNIT_RESULTS={"success","exit-code","signal","core-dump","timeout","watchdog","resources","protocol","start-limit-hit","dependency","oom-kill","condition","assert","skip-condition","exec-condition"}
JOURNAL_MARKERS={"unenrolled":b'{"result":"offsite-not-enrolled"}',"entry_refused":b'{"result":"offsite-entry-not-admitted"}',
                 "offsite_refused":b'{"result":"offsite-not-confirmed"}',"mail_not_confirmed":b'{"mail":"not-confirmed"}'}


def diagnostic_read(argv):
    try:
        with tempfile.TemporaryFile() as out:
            proc=sp.run(argv,stdout=out,stderr=sp.DEVNULL,timeout=8,check=False,
                        env={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C","SYSTEMD_PAGER":"cat"})
            out.seek(0);raw=out.read(65537)
        if proc.returncode!=0:return {"status":"nonzero-exit","rc":proc.returncode},b""
        if len(raw)>65536:return {"status":"oversize"},b""
        return {"status":"ok"},raw
    except sp.TimeoutExpired:return {"status":"timeout"},b""
    except OSError as exc:return {"status":"os-error","errno":exc.errno},b""


def unit_view(raw,*,timer):
    try:
        rows=dict(line.decode("ascii").split("=",1) for line in raw.splitlines() if b"=" in line)
    except (UnicodeError,ValueError):return {"status":"malformed"}
    def enum(k,values):
        x=rows.get(k);return x if x in values else (None if x in (None,"") else "other")
    def number(k):
        x=rows.get(k,"");return int(x) if re.fullmatch(r"[0-9]{1,10}",x) else None
    signed={"status":"ok","active":enum("ActiveState",UNIT_STATES),"sub":enum("SubState",UNIT_SUBSTATES),
            "result":enum("Result",UNIT_RESULTS)}
    if timer:
        signed.update(triggered=rows.get("LastTriggerUSec","") not in ("","n/a","0"),
                      trigger_monotonic=rows.get("LastTriggerUSecMonotonic","") not in ("","0","n/a"),
                      scheduled=rows.get("NextElapseUSecRealtime","") not in ("","0","n/a"),
                      monotonic_scheduled=rows.get("NextElapseUSecMonotonic","") not in ("","0","n/a"))
    else:
        signed.update(code=number("ExecMainCode"),exit_status=number("ExecMainStatus"),
                      execution_started=rows.get("ExecMainStartTimestampMonotonic","") not in ("","0","n/a"),
                      type=enum("Type",{"exec","oneshot","simple","notify","forking","dbus","idle"}))
    return signed


def journal_view(raw):
    lines=raw.splitlines()
    known={k:sum(line.strip()==v for line in lines) for k,v in JOURNAL_MARKERS.items()}
    cats={"namespace":b"NAMESPACE","exec_setup":b"203/EXEC","permission":b"Permission denied",
          "resource":b"Failed to set up","exit_code":b"Failed with result 'exit-code'",
          "condition":b"skipped because of an unmet condition","timeout":b"timed out"}
    flags={k:any(v in line for line in lines) for k,v in cats.items()}
    return {"status":"ok","line_count":len(lines),"markers":known,"categories":flags}


def timer_observation(service,timer):
    require(service.name=="gfctl-v2-offsite.service" and timer.name=="gfctl-v2-offsite.timer","not fixed native units")
    o={}
    for unit,is_timer in ((service,False),(timer,True)):
        props=("ActiveState,SubState,Result,LastTriggerUSec,LastTriggerUSecMonotonic,NextElapseUSecRealtime,NextElapseUSecMonotonic"
               if is_timer else "ActiveState,SubState,Result,Type,ExecMainCode,ExecMainStatus,ExecMainStartTimestampMonotonic")
        status,raw=diagnostic_read(["/usr/bin/systemctl","show",unit.name,"--no-pager","--property="+props])
        o["timer" if is_timer else "service"]=unit_view(raw,timer=is_timer) if status["status"]=="ok" else status
    status,raw=diagnostic_read(["/usr/bin/journalctl","-b","-u",service.name,"--no-pager","-n","40","-o","cat"])
    o["journal"]=journal_view(raw) if status["status"]=="ok" else status
    return o


def placement_observation(target,launcher):
    # Inspect only the five known installed inode kinds. The false impression of a successful
    # placement with inherited ACL on stock-owned files must not be hidden by cleaning them.
    fixed=((target,True,0o700),(target/"bin",True,0o700),(target/"bin/gfctl",False,0o700),
           (target/"admission.json",False,0o600),(target/"admission.json.sig",False,0o600))
    facts=[]
    for i,(p,directory,mode) in enumerate(fixed):
        row={"installed_index":i}
        try:
            st=p.lstat();row.update(expected_type=stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode),
                 root_owned=st.st_uid==st.st_gid==0,mode_exact=stat.S_IMODE(st.st_mode)==mode,
                 single_link=st.st_nlink==1 if not directory else None,
                 acl=[name in os.listxattr(p,follow_symlinks=False) for name in ACL_NAMES])
        except OSError as exc:row.update(errno=exc.errno)
        facts.append(row)
    # Exact pinned installed entry/active binding/verified-runtime are read-only; never dispatch mail or backup here.
    # This is diagnostic OUTSIDE systemd sandbox, not evidence that the actual timer worked.
    try:
        entry=runpy.run_path(str(launcher));raw=entry["pinned"]();op={"__file__":str(entry["ENTRY"]),"__name__":"_inert_native_probe"}
        exec(compile(raw,str(entry["ENTRY"]),"exec"),op)
        with op["view_lease"]():
            require(op["checked_command"](),"operator alias not confirmed")
            _,_,(slot,meta)=op["active_binding"](raw);op["verified_runtime"](slot,meta)
        admission={"passed":True}
    except Exception as exc:
        names={str(launcher):"offsite-launcher",str(target/"bin/gfctl"):"operator-entry"}
        admission={"passed":False,"type":type(exc).__name__,"frames":[[names[x.filename],x.name,x.lineno]
            for x in traceback.extract_tb(exc.__traceback__) if x.filename in names][-8:]}
        if isinstance(exc,OSError):admission["errno"]=exc.errno
    report={"installed_inodes":facts,"outside_systemd_admission_probe":admission}
    print(json.dumps({"lab_operator_placement":report},sort_keys=True),flush=True);return report



def isolated_opt_source(e):
    # The wrapper makes a *private* bind in its own mount namespace, never over PID1's /opt.
    # The systemd service gets the same source through a LAB-only BindReadOnlyPaths drop-in.
    require(e.get("GFCTL_NATIVE_LAB_PRIVATE_OPT")=="private-opt-bind-v1" and
            re.fullmatch(r"[1-9][0-9]{1,19}",e.get("GITHUB_RUN_ID","")) and
            re.fullmatch(r"[1-9][0-9]{0,5}",e.get("GITHUB_RUN_ATTEMPT","")),"private native LAB wrapper required")
    source=Path("/run")/("gfctl-native-opt-"+e["GITHUB_RUN_ID"]+"-"+e["GITHUB_RUN_ATTEMPT"])
    sudo_uid=int(e.get("SUDO_UID","0"));sudo_gid=int(e.get("SUDO_GID","0"));require(0<sudo_uid<65534 and 0<sudo_gid<65534,"expected isolated sudo-runner identity")
    fd=os.open(source,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        st=verify_fixture_fd(fd,source,directory=True,require_private=True)
        require(stat.S_IMODE(st.st_mode)==0o700 and os.path.samestat(st,Path("/opt").stat()) and
                not os.path.samestat(st,Path("/proc/1/root/opt").stat()) and
                not os.path.samestat(Path("/proc/self/ns/mnt").stat(),Path("/proc/1/ns/mnt").stat()),
                "private /opt bind not proven; PID1 must keep original /opt")
        require(not any(acl_flags(fd)),"new private /opt unexpectedly has ACL")
    finally:os.close(fd)
    return source


def main():
    a=argparse.ArgumentParser();a.add_argument("--kit",type=Path,required=True,help="newly built exact gfctl-live-r4.pyz")
    a.add_argument("--tool-sha",required=True);a.add_argument("--receipt",type=Path,required=True);opts=a.parse_args()
    e=os.environ;root=Path(__file__).resolve().parents[3]
    require(os.getuid()==os.geteuid()==0 and Path("/proc/1/comm").read_text().strip()=="systemd" and
            e.get("GITHUB_ACTIONS")=="true" and e.get("RUNNER_ENVIRONMENT")=="github-hosted" and
            e.get("GITHUB_REPOSITORY")=="OlehProtsun/GF3" and e.get("GITHUB_EVENT_NAME") in ("workflow_dispatch","push") and
            e.get("GITHUB_REF")=="refs/heads/codex/gf3-single-server-simplified-offsite-1226" and re.fullmatch(r"[1-9][0-9]+",e.get("GITHUB_RUN_ID","")) and
            Path("/proc/sys/kernel/hostname").read_text().strip()!="gf-prod-01","only a new isolated hosted Actions VM")
    rev=run("git","-c","safe.directory="+str(root),"-C",str(root),"rev-parse","HEAD").decode().strip()
    require(re.fullmatch(r"[a-f0-9]{40}",opts.tool_sha) and rev==opts.tool_sha,"exact product checkout required")
    base=Path("/opt/gfctl-v2-live-tool");ctr=Path("/usr/local/libexec/gf3");okit=Path("/usr/local/libexec/gfctl-operator-kit/1")
    adm=Path("/var/lib/gfctl-v2-managed-hooks/inbox/operator-console-v1")
    service=Path("/run/systemd/system/gfctl-v2-offsite.service");timer=service.with_suffix(".timer")
    launcher=Path("/usr/local/libexec/gfctl-v2/offsite-run");roll=Path("/etc/gfctl/same-host-release-review.json")
    target=Path("/opt/gfctl-v2-operator");site=Path("/etc/gfctl-v2-managed-hooks/trust/site")
    lk1=Path("/var/lib/gf3-deploy/gfctl-prepare.lock");lk2=Path("/run/lock/gf3-prod-deploy.lock")
    runtime_enable=timer.parent/"timers.target.wants"/timer.name
    service_drop=service.with_name(service.name+".d")
    source=isolated_opt_source(e)
    require(opts.receipt==Path("/var/lib/gfctl-native-offsite-receipt.json"),"exact disposable root receipt only")
    for p in (opts.receipt,base,target,ctr,okit.parent,adm.parents[1],launcher.parent,site.parents[1],roll.parent,lk1.parent,lk2,service,timer,
              timer.with_name(timer.name+".d"),service_drop,runtime_enable,Path("/opt/gf"),Path("/usr/local/bin/gfctl"),
              Path("/usr/local/bin/gfctl-v2"),Path("/etc/gfctl-v2-offsite"),Path("/etc/gfctl-v2/notifications.json"),
              Path("/var/lib/docker/volumes/gf3-data")):
        require(not os.path.lexists(p),"not an empty disposable GF3 runner")
    # Do NOT inherit sudo/runner's possibly group-writable umask for intermediates created by mkdir(parents=True).
    os.umask(0o077)
    custody=prepare_fixture_ancestors()
    raw=opts.kit.read_bytes();require(len(raw)<=32<<20,"unbounded fixture kit")
    sha=h(raw);slot=base/("slot-"+sha);lib=slot/"lib"
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        pkg=json.loads(z.read("bundle.json"));require(pkg["source_sha"]==rev,"different product kit")
        for path,want in pkg["hashes"].items():
            b=z.read(path);require(h(b)==want,"wrong package byte")
            if not path.startswith("wheels/"):continue
            with zipfile.ZipFile(io.BytesIO(b)) as whl:
                for q in whl.infolist():
                    name=PurePosixPath(q.filename)
                    require(not name.is_absolute() and ".." not in name.parts and q.file_size<=12<<20,"unsafe wheel")
                    if not q.is_dir():write(lib/str(name),whl.read(q),0o644)
    lm={str(f.relative_to(slot)):h(f.read_bytes()) for f in lib.rglob("*") if f.is_file()}
    require("lib/gfctl/adapters/offsite_enrolled.py" in lm,"P2 absent from signed fixture")
    meta=canon(dict(kind="gfctl-live-passive-slot/1",source_sha=rev,bundle_sha256=sha,library_hashes=lm,management_activation=False))
    # Real operator entry is signed below, but these inert fixture-only foundation plan/claim bytes
    # model a completed first placement; not a claim that the separate production placement ran here.
    write(slot/"package.json",meta);req=h(b"gfctl-p2-lab-request:"+sha.encode())[:32]
    plan=canon(dict(kind="gfctl-live-placement-plan/1",scope="gfctl-native-inert-lab-fixture",action="place",
                  request_id=req,before=None,source_sha=rev,target=sha,writer_authorized=False,activation_authorized=False))
    gid=h(plan);gen=base/("gen-"+gid)
    write(gen/"plan.json",plan,0o400)
    write(base/("claim-"+req+".json"),canon(dict(request_id=req,generation=gen.name,plan_sha256=gid)),0o400)
    write(gen/"state.json",canon(dict(kind="gfctl-live-passive-generation/1",action="place",source_sha=rev,slot=sha,
           slot_metadata_sha256=h(meta),plan_sha256=gid,writer_authorized=False,activation_authorized=False)))
    (base/"current").symlink_to(gen.name)
    sroot=root/"tools/gfctl-operator"
    for name in ("gfctl","install.py"):write(okit/name,(sroot/name).read_bytes(),0o700)
    files={}
    for k,n in (("prepare","gf3_prepare_release.py"),("engine","gf3_release.py"),("control","gf3_same_host_control.py"),
                ("maintenance","gf3_maintenance.py")):
        b=(root/"deploy/security"/n).read_bytes();write(ctr/n,b);files[k]=h(b)
    files["menu"]=h(b"unused inert LAB no writer");machine=h(b"gf3-same-host-release-v1:"+Path("/etc/machine-id").read_bytes().strip())
    write(roll,canon(dict(engine="gf3-stock-same-host-release-v1",schema=1,source=rev,machine_sha256=machine,sha256=files)))
    with tempfile.TemporaryDirectory(prefix="gfctl-fake-owner-") as home:
        private=Path(home);fd=os.open(private,os.O_DIRECTORY|os.O_NOFOLLOW|os.O_RDONLY|os.O_CLOEXEC)
        try:clean_created(fd,private,directory=True,mode=0o700)
        finally:os.close(fd)
        key=private/"site"
        run("ssh-keygen","-q","-t","ed25519","-N","","-f",str(key))
        pub=key.with_suffix(".pub").read_bytes().split()[:2]
        write(site,b'gf3-hook-site namespaces="gf3-same-host-managed-hooks-site-v1" '+b" ".join(pub)+b"\n")
        proposal=invoke_install(okit,propose=True)
        record=canon(json.loads(proposal));write(adm/"admission.json",record)
        sig=run("ssh-keygen","-q","-Y","sign","-n","gf3-same-host-operator-entry-v2","-f",str(key),"-",input=record)
        write(adm/"admission.json.sig",sig);require(invoke_install(okit).strip()==b"OPERATOR_ENTRY_PLACED_NO_HANDOVER","unexpected signed placement result")
    for name,path in (("gfctl-v2-offsite.service",service),("gfctl-v2-offsite.timer",timer)):
        write(path,(root/"tools/gfctl/controller-systemd"/name).read_bytes(),0o644)
    write(launcher,(sroot/"offsite-run").read_bytes(),0o700);write(lk1,b"");write_stock_lock(lk2)
    # Both LAB-only drop-ins are created BEFORE fingerprinting. Product service bytes stay exact;
    # real PID1 service must observe the same private read-only source as the fixture process.
    bind_config=("[Service]\nBindReadOnlyPaths="+str(source)+":/opt\n").encode("ascii")
    write(service_drop/"private-opt.conf",bind_config,0o644)
    write(timer.with_name(timer.name+".d")/"qualify.conf",b"[Timer]\nOnActiveSec=3s\nAccuracySec=100ms\n",0o644)
    fd=fixture_directory(runtime_enable.parent)
    try:runtime_enable.symlink_to(timer)
    finally:os.close(fd)
    run("systemctl","daemon-reload");run("systemd-analyze","verify",str(service),str(timer))
    gate=runpy.run_path(str(ctr/"gf3_same_host_control.py"))
    roots=(service,service_drop,timer,timer.with_name(timer.name+".d"),runtime_enable)
    def measured():return gate["scheduler_inventory"](uid=0,roots=roots,at_spools=(),jobs=gate["EMPTY_JOBS"])
    # Real systemd transactions can last far longer than six seconds immediately after
    # daemon-reload. Wait for the unchanged stock guard's true quiet readback, not a bypass.
    def quiet(phase):return wait_quiet_inventory(measured,gate["Refused"],gate["EMPTY_JOBS"],phase)
    pinned=quiet("before-timer");ctl=gate["Control"]()
    with ctl.app_locks():
        busy=sp.run(["/usr/bin/python3","-I","-S","-B","-c","import runpy; m=runpy.run_path("+repr(str(ctr/"gf3_same_host_control.py"))+"); m['Control']().app_locks().__enter__()"],capture_output=True,timeout=10)
        require(busy.returncode!=0,"stock incumbent exclusion missing")
    # Do not fake the operator context: prove that the *installed fixed* observer refuses while
    # the exact OPEN LIVE directory holds the real updater's exclusive kind of kernel lease.
    exfd=os.open(base,os.O_DIRECTORY|os.O_NOFOLLOW|os.O_RDONLY)
    try:
        fcntl.flock(exfd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        busy=sp.run(["/usr/bin/python3","-I","-S","-B",str(launcher)],capture_output=True,timeout=12)
        require(busy.returncode==3 and b'offsite-entry-not-admitted' in busy.stdout and
                b'offsite-not-enrolled' not in busy.stdout,"entry ran during EX update")
    finally:os.close(exfd)
    got=threading.Event();effective_opt=threading.Event();done=threading.Event();st=base.stat()
    expected_opt=source.stat();entry_sha=h((sroot/"gfctl").read_bytes())
    def monitor_kernel():
        while not done.is_set() and not got.is_set():
            for row in Path("/proc/locks").read_text().splitlines():
                fields=row.split()
                if len(fields)!=8 or fields[1:4]!=["FLOCK","ADVISORY","READ"]:continue
                key=fields[5].split(":")
                if len(key)!=3 or (int(key[0],16),int(key[1],16),int(key[2]))!=(os.major(st.st_dev),os.minor(st.st_dev),st.st_ino):continue
                pid=fields[4]
                try:
                    if ("gfctl-v2-offsite.service" not in Path("/proc",pid,"cgroup").read_text() or
                            str(launcher).encode() not in Path("/proc",pid,"cmdline").read_bytes()):continue
                    effective=Path("/proc",pid,"root","opt")
                    if not os.path.samestat(effective.stat(),expected_opt):continue
                    ep=effective/"gfctl-v2-operator/bin/gfctl"
                    with ep.open("rb") as f:raw=f.read(32769)
                    if len(raw)>32768 or h(raw)!=entry_sha:continue
                    effective_opt.set()
                except (FileNotFoundError,ProcessLookupError,PermissionError):continue
                other=os.open(base,os.O_DIRECTORY|os.O_NOFOLLOW|os.O_RDONLY)
                try:
                    try:fcntl.flock(other,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    except BlockingIOError:got.set()
                finally:os.close(other)
            done.wait(.01)
    placement=placement_observation(target,launcher)
    before=timer_observation(service,timer)
    print(json.dumps({"lab_timer_before":before},sort_keys=True),flush=True)
    require(all(before[x]["status"]=="ok" for x in ("timer","service","journal")) and
            not before["timer"]["triggered"] and not before["service"]["execution_started"] and
            before["journal"]["markers"]["unenrolled"]==0,"cannot attribute trigger to fresh timer")
    sampler=threading.Thread(target=monitor_kernel,daemon=True);sampler.start()
    try:
        run("systemctl","start",timer.name)
        require(run("systemctl","show",service.name,"-p","Type","--value").strip()==b"exec","wrong service type")
        until=time.monotonic()+80;last=before
        while time.monotonic()<until:
            last=timer_observation(service,timer);t=last["timer"];v=last["service"];j=last["journal"]
            if any(last[x]["status"]!="ok" for x in ("timer","service","journal")):
                print(json.dumps({"lab_timer_observation_invalid":last},sort_keys=True),flush=True)
                raise RuntimeError("native timer evidence unavailable")
            if v["active"]=="failed" or t["active"]=="failed":
                print(json.dumps({"lab_timer_terminal_failure":last},sort_keys=True),flush=True)
                raise RuntimeError("actual systemd service/timer failed")
            if t["triggered"] and v["execution_started"] and v["active"]=="inactive" and v["result"]=="success" and j["markers"]["unenrolled"]>0:break
            time.sleep(.25)
        else:
            print(json.dumps({"lab_timer_timeout":last},sort_keys=True),flush=True)
            raise RuntimeError("timer never completed a read-only unenrolled result")
        print(json.dumps({"lab_timer_terminal_success":last},sort_keys=True),flush=True)
        require(placement["outside_systemd_admission_probe"]["passed"] and
                quiet("after-timer")==pinned and not Path("/var/lib/gfctl-v2-offsite/ledger.json").exists(),"wrong terminal evidence")
        require(got.is_set() and effective_opt.is_set(),"no observed exact private /opt, entry bytes and EX refusal during actual systemd SH lease")
        require(not os.path.samestat(source.stat(),Path("/proc/1/root/opt").stat()),"PID1 original /opt was overlaid")
        require(not Path("/var/lib/gfctl-v2-notify").exists(),"unexpected mail/SMTP activation")
        # No writes to the selected generation or signed bytes. Add an orphaned fixture claim;
        # the same fully verified observer may diagnose but may NOT tick or send mail.
        run("systemctl","stop",timer.name)
        orphan=base/("claim-"+h(b"p2-unselected-fixture")[:32]+".json")
        write(orphan,b"{}",0o400)
        busy=sp.run(["/usr/bin/python3","-I","-S","-B",str(launcher)],capture_output=True,timeout=12)
        require(busy.returncode==3 and b'offsite-entry-not-admitted' in busy.stdout and
                b'offsite-not-enrolled' not in busy.stdout,"entry ran despite unresolved TOOL claim")
        write(opts.receipt,canon({"kind":"gfctl-native-offsite-unsigned-lab-only","tool_sha":rev,"package_sha256":sha,
             "workflow_run":e["GITHUB_RUN_ID"],"attempt":e.get("GITHUB_RUN_ATTEMPT"),"type":"exec","real_systemd_trigger":True,"timer_terminal_observation":last,"placed_inode_custody":placement,
             "actual_service_private_opt_inode_verified":True,"actual_service_entry_sha256":entry_sha,
             "lab_service_bind_dropin_sha256":h(bind_config),"pid1_original_opt_separate":True,
             "tested_scheduler_projection":pinned,"signed_operator":True,"explicit_runner_ancestor_custody":custody,"real_stock_lock_contention":True,
             "real_exclusive_update_refused_during_timer":True,"timer_refused_while_exclusive":True,"timer_refused_unselected_claim":True,
             "no_offsite_enrollment":True,"prod_cold_qualification":False})+b"\n")
    finally:
        done.set();sampler.join(timeout=2)
        sp.run(["systemctl","stop",timer.name],check=False,stdout=sp.DEVNULL,stderr=sp.DEVNULL)


if __name__=="__main__":main()
