"""Bounded observation of the exact existing disposable publisher EF Docker command."""
from __future__ import annotations
import contextlib, hashlib, json, os, re, stat, subprocess, sys
from pathlib import Path

REF="refs/heads/codex/gf3-single-server-simplified-lab-1225"
DIGEST=re.compile(r"sha256:[a-f0-9]{64}\Z")
HEX=re.compile(r"[a-f0-9]{64}\Z")
CAP=65536
RECEIPT="compile-observations.jsonl"
MARKERS={
 "oci-runtime":r"oci runtime (?:create|start) failed|oci runtime error",
 "runc":r"\brunc(?: create| start| init)? (?:failed|error)|\brunc:|\brunc did not terminate",
 "containerd-shim":r"failed to create (?:shim )?task|containerd-shim|failed to start shim|failed to load shim|shim disconnected",
 "namespace":r"network namespace|mount namespace|pid namespace|setns|unshare|namespace path",
 "mount":r"failed to mount|error mounting|mount .* failed|mount source path|failed to setup mount|overlayfs",
 "cgroup":r"cgroup|resource temporarily unavailable|failed to set .* limit",
 "permission":r"permission denied|operation not permitted|access denied",
 "disk-space":r"no space left on device|disk quota exceeded|not enough disk space",
 "oom":r"out of memory|oom-kill|cannot allocate memory|memory allocation failed",
 "missing-path":r"no such file or directory|executable file not found|file does not exist",
 "image-not-found":r"no such image|image not found|unable to find image",
 "engine-unavailable":r"cannot connect to the docker daemon|connection refused|context deadline exceeded|transport is closing",
 "address-in-use":r"address already in use|device or resource busy",
 "runtime-init":r"failed to create container|failed to start container|failed to initialize|container init caused",
 "dotnet":r"unhandled exception|failed to load coreclr|fatal error|\bSystem\.[A-Za-z]+Exception\b",
 "sqlite-ef":r"sqlite error|sqliteexception|entityframeworkcore|migration catalog",
 "application-refused":r"GFCTL_V2_REFUSED",
}

def canon(x):return json.dumps(x,ensure_ascii=True,sort_keys=True,separators=(",",":")).encode("ascii")
def digest(b):return hashlib.sha256(b).hexdigest()
def expected_argv(sock,image):
    return ("docker","--host","unix://"+str(sock),"run","--rm","--pull","never","--network","none","--read-only",
            "--cap-drop","ALL","--security-opt","no-new-privileges","--tmpfs","/tmp:rw,noexec,nosuid,nodev,size=32m",
            "-e","ASPNETCORE_ENVIRONMENT=GfctlEvidenceLab","-e","DOTNET_ENVIRONMENT=GfctlEvidenceLab",
            image,"--gfctl-v2-inspect-ef")
def argv_identity(argv):
    a=list(argv);a[2]="unix://<private-socket>"
    return digest(canon(a))
def known_failure(raw):
    if not isinstance(raw,(str,bytes)):return []
    if isinstance(raw,bytes):raw=(raw[:CAP]+raw[-CAP:]).decode("utf-8","replace")
    else:raw=raw[:CAP]+raw[-CAP:]
    return sorted(k for k,v in MARKERS.items() if re.search(v,raw,re.I))
def output_length(raw):
    return len(raw) if isinstance(raw,(str,bytes)) else None
def process_result(returncode,stdout,stderr,*,exception=None):
    rc=returncode if type(returncode) is int and -256<=returncode<=256 else None
    outcome={"returncode":rc,"stdout_bytes_or_chars":output_length(stdout),"stderr_bytes_or_chars":output_length(stderr),
             "stdout_markers":known_failure(stdout) if rc!=0 else [],"stderr_markers":known_failure(stderr),
             "exception":exception,"direct_signal":-rc if rc is not None and rc<0 else None,
             "container_signal_hint":rc-128 if rc is not None and 129<=rc<=192 else None,
             "docker_cli_status":{125:"engine-run-error",126:"command-cannot-invoke",127:"command-not-found"}.get(rc)}
    return outcome
def small(path,limit=16384):
    # All callers address fixed files in owned LAB paths or the kernel proc/cgroup interface.
    with Path(path).open("rb") as f:b=f.read(limit+1)
    if len(b)>limit:raise ValueError("unbounded diagnostic read")
    return b
def numeric(text):
    if text=="max":return "max"
    if re.fullmatch(r"[0-9]{1,20}",text):return int(text)
    return None
def kv_numbers(raw,keys):
    found={}
    for s in raw.decode("ascii").splitlines():
        p=s.split()
        if len(p)>=2 and p[0].rstrip(":") in keys:
            v=numeric(p[1]);k=p[0].rstrip(":")
            if type(v) is int:found[k]=v
    return found
def host_resources(data_root):
    row={}
    try:row["host_kib"]=kv_numbers(small("/proc/meminfo"),{"MemAvailable","MemFree","SwapFree","SwapTotal"})
    except (OSError,ValueError,UnicodeError):row["host_kib"]=None
    try:
        s=os.statvfs(data_root);row["private_store_free_bytes"]=s.f_bavail*s.f_frsize;row["private_store_free_inodes"]=s.f_favail
    except (OSError,ValueError,AttributeError):row["private_store_free_bytes"]=None;row["private_store_free_inodes"]=None
    return row
def cgroup_resources(pid):
    try:
        raw=small(Path("/proc")/str(pid)/"cgroup").decode("ascii").splitlines()
        paths=[s[3:] for s in raw if s.startswith("0::/")]
        if len(paths)!=1:return None
        base=Path("/sys/fs/cgroup").resolve(strict=True)
        candidate=(base/paths[0].lstrip("/")).resolve(strict=True)
        if candidate!=base and not candidate.is_relative_to(base):return None
        row={}
        for name in ("memory.current","memory.max","pids.current","pids.max"):
            try:row[name]=numeric(small(candidate/name,128).decode("ascii").strip())
            except (OSError,ValueError,UnicodeError):row[name]=None
        try:row["memory.events"]=kv_numbers(small(candidate/"memory.events",1024),{"low","high","max","oom","oom_kill","oom_group_kill"})
        except (OSError,ValueError,UnicodeError):row["memory.events"]=None
        return row
    except (OSError,ValueError,UnicodeError):return None
def daemon_snapshot(sock,data_root):
    row=host_resources(data_root);home=sock.parent
    row.update(private_socket=False,private_data_root=False,owned_dockerd=False,private_namespace_distinct=None,
               process_info=None,dockerd_cgroup=None,observer_cgroup=cgroup_resources(os.getpid()))
    try:row["private_socket"]=stat.S_ISSOCK(sock.lstat().st_mode) and not sock.is_symlink()
    except OSError:pass
    try:row["private_data_root"]=data_root==home/"data" and data_root.is_dir() and not data_root.is_symlink()
    except OSError:pass
    try:
        file=home/"dockerd.pid";info=file.lstat()
        if not stat.S_ISREG(info.st_mode) or file.is_symlink() or info.st_nlink!=1 or info.st_size>32:return row
        text=small(file,32).decode("ascii").strip()
        if not re.fullmatch(r"[1-9][0-9]{0,9}",text):return row
        pid=int(text)
        if pid<=1:return row
        proc=Path("/proc")/str(pid)
        exe=proc/"exe"
        if os.readlink(exe)!="/usr/bin/dockerd":return row
        row["owned_dockerd"]=True
        a=(proc/"ns/net").stat();b=Path("/proc/self/ns/net").stat()
        row["private_namespace_distinct"]=(a.st_dev,a.st_ino)!=(b.st_dev,b.st_ino)
        row["process_info"]=kv_numbers(small(proc/"status"),{"VmRSS","Threads","FDSize"})
        row["dockerd_cgroup"]=cgroup_resources(pid)
    except (OSError,ValueError,UnicodeError):pass
    return row
def context_metadata(kwargs):
    e=kwargs.get("env");actual=e if isinstance(e,dict) else os.environ
    # Presence only: no values or unapproved key names are copied.
    return {"check_requested":kwargs.get("check") is True,"stdout_pipe":kwargs.get("stdout")==subprocess.PIPE,
            "stderr_pipe":kwargs.get("stderr")==subprocess.PIPE,"environment_explicit":isinstance(e,dict),
            "has_home":"HOME" in actual,"has_path":"PATH" in actual,"has_docker_host":"DOCKER_HOST" in actual,
            "has_docker_context":"DOCKER_CONTEXT" in actual,"has_docker_config":"DOCKER_CONFIG" in actual,
            "has_xdg_runtime_dir":"XDG_RUNTIME_DIR" in actual}
def write_record(path,doc):
    b=canon(doc)+b"\n"
    if len(b)>16384 or path.name!=RECEIPT or path.parent.name!="first-physical" or path.parent.is_symlink() or not path.parent.is_dir():
        raise ValueError("unsafe diagnostic output")
    root=path.parent.lstat()
    if not stat.S_ISDIR(root.st_mode) or root.st_uid!=os.geteuid() or root.st_mode&0o077:
        raise ValueError("diagnostic parent is not private")
    flags=os.O_WRONLY|os.O_CREAT|os.O_APPEND|os.O_NOFOLLOW|os.O_CLOEXEC
    fd=os.open(path,flags,0o600)
    with os.fdopen(fd,"ab") as f:
        s=os.fstat(f.fileno())
        if not stat.S_ISREG(s.st_mode) or s.st_nlink!=1 or s.st_uid!=os.geteuid() or s.st_mode&0o077 or s.st_size+len(b)>CAP:
            raise ValueError("unapproved diagnostic output node or budget")
        f.write(b);f.flush();os.fsync(f.fileno())
def available_snapshot(sock,root):
    try:return daemon_snapshot(sock,root)
    except Exception:return {"metadata_available":False}
def matching_scope(sock,data_root,identity,phase,slot):
    if not (os.environ.get("GITHUB_REPOSITORY")=="OlehProtsun/GF3" and os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and
            os.environ.get("GITHUB_EVENT_NAME")=="push" and os.environ.get("GITHUB_REF")==REF and
            phase in ("first-clean-import","daily-normal") and slot in ("next","next2") and
            isinstance(identity,dict) and set(identity)=={"release_image_id","config_digest","platform_digest","id_semantics","rootfs_sha256"}):
        return False
    if not (all(type(identity[k]) is str and DIGEST.fullmatch(identity[k]) for k in ("release_image_id","config_digest","platform_digest")) and
            type(identity["rootfs_sha256"]) is str and HEX.fullmatch(identity["rootfs_sha256"]) and
            identity["id_semantics"] in ("descriptor-platform-id","config-id-match")):
        return False
    return (sock.is_absolute() and sock.name=="docker.sock" and sock.parent.name.startswith("gf3-pub-") and
            sock.parent.parent.name.startswith("gf3ds-" if phase=="first-clean-import" else "gf3dn-") and data_root==sock.parent/"data")
@contextlib.contextmanager
def observe_compile(module,attr,*,sock,data_root,identity,phase,slot,work):
    """Observe exactly one existing command via the module-local subprocess seam. Never change it."""
    sock=Path(sock);data_root=Path(data_root);work=Path(work)
    if not matching_scope(sock,data_root,identity,phase,slot) or not work.is_absolute() or work.name!="first-physical":
        # The observer never grants or replaces an execution. Production and unknown commands are not observed.
        yield;return
    original=getattr(module,attr);expected=expected_argv(sock,identity["release_image_id"]);ordinal=0
    def emit(doc):
        try:write_record(work/RECEIPT,doc)
        except Exception:
            # Evidence unavailable is not permission to retry or mask the stock command result.
            try:print("LAB compile observation unavailable",file=sys.stderr)
            except Exception:pass
    class Proxy:
        def __getattr__(self,key):return getattr(original,key)
        def run(self,argv,*args,**kwargs):
            nonlocal ordinal
            match=isinstance(argv,(tuple,list)) and tuple(argv)==expected
            if not match:return original.run(argv,*args,**kwargs)
            ordinal+=1
            base={"kind":"gf3-lab-compiled-ef-command-observation/1","scope":"isolated disposable LAB",
                  "phase":phase,"slot":slot,"ordinal":ordinal,"argv_sha256":argv_identity(expected),
                  "release_image_id":identity["release_image_id"],"config_digest":identity["config_digest"],
                  "platform_digest":identity["platform_digest"],"rootfs_sha256":identity["rootfs_sha256"],
                  "before":available_snapshot(sock,data_root)}
            try:base["context"]=context_metadata(kwargs)
            except Exception:base["context"]={"metadata_available":False}
            def retain(rc,out,err,kind):
                try:emit({**base,"after":available_snapshot(sock,data_root),"result":process_result(rc,out,err,exception=kind)})
                except Exception:pass  # No observer failure may mask the actual subprocess result.
            try:
                result=original.run(argv,*args,**kwargs)
            except BaseException as e:
                # The exact exception and trace flow are preserved; never export str(e), args or raw output.
                rc=e.returncode if isinstance(e,subprocess.CalledProcessError) else None
                out=e.stdout if isinstance(e,(subprocess.CalledProcessError,subprocess.TimeoutExpired)) else None
                err=e.stderr if isinstance(e,(subprocess.CalledProcessError,subprocess.TimeoutExpired)) else None
                retain(rc,out,err,type(e).__name__)
                raise
            retain(getattr(result,"returncode",None),getattr(result,"stdout",None),getattr(result,"stderr",None),None)
            return result
    setattr(module,attr,Proxy())
    try:yield
    finally:setattr(module,attr,original)
