#!/usr/bin/env python3
"""Read-only effective-config discriminator; if demonstrably private only, observe unchanged helper.
No GF3 checkout/build, actual release, registry publication, primary daemon mutation, or production."""
from __future__ import annotations
import argparse, contextlib, hashlib, importlib.util, json, os, re, stat, subprocess, sys
import tempfile, time, tomllib
from pathlib import Path
from types import SimpleNamespace
PUB="df6709e9308b06ac245c8fb2ec219db03d328e81f079f21851b2309984fb1974"
REF="refs/heads/codex/gf3-daily-daemon-diagnostic-1225"
BUILDER="buildx_buildkit_gf3-daemon-diagnostic0"
HERE=Path(__file__).resolve().parent
def need(v,m):
    if not v:raise ValueError(m)
def canon(v):return (json.dumps(v,ensure_ascii=True,sort_keys=True,separators=(",",":"))+"\n").encode("ascii")
def digest(b):return hashlib.sha256(b).hexdigest()
def load_publisher():
    local=HERE/"daily_support"/"publisher_image.py"
    if not local.is_file():local=HERE/"publisher_image.py"  # exact hash required for local component tests
    need(digest(local.read_bytes())==PUB,"frozen diagnostic publisher differs")
    sp=importlib.util.spec_from_file_location("diag_frozen_publisher",local);pub=importlib.util.module_from_spec(sp);sp.loader.exec_module(pub);return pub
def scope():
    need(os.geteuid()==0 and os.environ.get("GITHUB_REPOSITORY")=="OlehProtsun/GF3" and os.environ.get("GITHUB_REF")==REF and
         os.environ.get("GITHUB_EVENT_NAME")=="push" and os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and
         re.fullmatch(r"[1-9][0-9]{0,15}",os.environ.get("GITHUB_RUN_ID","")) and
         os.uname().nodename.split(".")[0]!="gf-prod-01" and
         not any(os.path.lexists(p) for p in ("/opt/gf","/etc/gfctl","/var/lib/gf3-deploy","/etc/gfctl-disposable.json")),"not clean designated disposable diagnostic runner")
def describe(path):
    s=Path(path).lstat();return [s.st_dev,s.st_ino]
def read_bounded(p,cap=1<<20):
    st=p.lstat();need(stat.S_ISREG(st.st_mode) and not p.is_symlink() and st.st_nlink==1 and st.st_size<=cap,"unexpected owned diagnostic input")
    return p.read_bytes()
def endpoint_kind(value,expected):
    if type(value) is not str:return "unknown"
    if value==str(expected):return "exact-private"
    if value in ("","none"):return "empty"
    if value.startswith(("/run/containerd/","/var/run/containerd/")):return "system-default"
    return "nonprivate-or-other"
def inspect_effective(raw,plan):
    doc=tomllib.loads(raw.decode("utf-8"));v=doc.get("version")
    need(type(v) is int and v in (3,4),"unknown actual config schema")
    plugins=doc.get("plugins",{});need(type(plugins) is dict,"invalid plugin config")
    disabled=doc.get("disabled_plugins",[])
    need(type(disabled) is list and all(type(x) is str for x in disabled),"unknown disabled plugin config")
    ct=plan["csock"];root=plan["ctroot"];state=plan["ctstate"]
    # v3 TTRPC empty/omitted derives grpcAddress+'.ttrpc' (official config man page).
    if v==3:
        grpc=doc.get("grpc",{});ttrpc=doc.get("ttrpc",{});db=doc.get("debug",{});metrics=doc.get("metrics",{})
        tcp=grpc.get("tcp_address","") if isinstance(grpc,dict) else None
        gv=grpc.get("address") if isinstance(grpc,dict) else None
        tv=ttrpc.get("address","") if isinstance(ttrpc,dict) else None
        if tv=="" and gv==str(ct):tv=str(ct)+".ttrpc"
        dv=db.get("address","") if isinstance(db,dict) else None;mv=metrics.get("address","") if isinstance(metrics,dict) else None
    else:
        def plug(name):
            item=plugins.get("io.containerd.server.v1."+name,{})
            return item if isinstance(item,dict) else {}
        grpc=plug("grpc");ttrpc=plug("ttrpc")
        gv=grpc.get("address");tv=ttrpc.get("address")
        tcp=plug("grpc-tcp").get("address","")
        dv=plug("debug").get("address","")
        mv=plug("metrics").get("address","")
    proof={"config_version":v,"root_distinct_exact":doc.get("root")==str(root),"state_distinct_exact":doc.get("state")==str(state),
        "grpc_endpoint":endpoint_kind(gv,ct),"ttrpc_endpoint":endpoint_kind(tv,str(ct)+".ttrpc"),
        "tcp_disabled":tcp=="","debug_disabled":dv=="","metrics_disabled":mv=="",
        "cri_disabled":all(x in disabled for x in ("io.containerd.grpc.v1.cri","io.containerd.cri.v1.images","io.containerd.cri.v1.runtime")),
        "nri_disabled":"io.containerd.nri.v1.nri" in disabled,
        "grpc_length":len(os.fsencode(gv)) if type(gv) is str else None,
        "ttrpc_length":len(os.fsencode(tv)) if type(tv) is str else None,
        "legacy_grpc_moved":v==4}
    proof["all_effective_private"]=all(proof[k] for k in ("root_distinct_exact","state_distinct_exact","tcp_disabled","debug_disabled","metrics_disabled","cri_disabled","nri_disabled")) and proof["grpc_endpoint"]==proof["ttrpc_endpoint"]=="exact-private"
    return proof
CATEGORIES={
 "config_unknown_or_migrate":r"unknown (field|key|version)|migrat|invalid TOML|toml:|failed to load config|deprecated",
 "address_in_use":r"address already in use|bind:.*in use",
 "socket_missing_or_refused":r"no such file|connection refused|failed to dial|transport:.*dial",
 "permission_or_security":r"permission denied|operation not permitted|denied",
 "socket_path_length":r"socket.*too long|path.*too long|invalid argument.*unix",
 "readiness_timeout":r"context deadline exceeded|timed out|timeout",
 "plugin_problem":r"failed.*plugin|plugin.*failed|plugin.*skip|failed to load|failed.*init",
 "socket_server_started":r"serving.*address|containerd successfully booted|starting grpc"
}
def sanitize(text,private):
    safe=text
    for p in private:safe=safe.replace(str(p),"<PRIVATE>")
    safe=re.sub(r"(?:https?|ssh)://\S+","<URL>",safe)
    safe=re.sub(r"(?:gh[pousr]_[A-Za-z0-9]{10,}|github_pat_[A-Za-z0-9_]{10,}|AKIA[A-Z0-9]{16}|Bearer\s+\S+)","<SECRET>",safe,flags=re.I)
    safe=re.sub(r"(?i)(?:password|passwd|secret|token|key)=[^ ]+","<REDACTED>",safe)
    safe=re.sub(r"[A-Za-z0-9_.+-]+@[A-Za-z0-9.-]+\.[A-Za-z]+","<REDACTED>",safe)
    safe=re.sub(r"(?<![:\w])[/][A-Za-z0-9_./+@%-]+","<PATH>",safe)
    safe=re.sub(r"[^a-zA-Z0-9_.,:/<>\[\](){+ =!;?*|@%-]","?",safe)
    return safe[:280]
def bounded_logs(raw,private,tail=12):
    if isinstance(raw,bytes):text=raw[-65536:].decode("utf-8","replace")
    else:text=str(raw)[-65536:]
    classes={k:bool(re.search(v,text,re.I)) for k,v in CATEGORIES.items()}
    select=[]
    for line in text.splitlines():
        if re.search(r"level=(?:error|fatal|panic|warning|warn)|^ctr:|failed to dial|context deadline exceeded|address already in use|unknown (field|key|version)|serving.*address",line,re.I):
            select.append(sanitize(line,private))
    return {"categories":classes,"bounded_messages":select[-tail:],"system_socket_mentioned":"/run/containerd/containerd.sock" in text or "/var/run/containerd/containerd.sock" in text}
def inventory(d):
    return {key:sorted(d.command(*args).stdout.decode("ascii").splitlines()) for key,args in {
        "images":("image","ls","--no-trunc","--digests","--format","{{.ID}}|{{.Repository}}|{{.Tag}}|{{.Digest}}"),
        "containers":("container","ls","-aq","--no-trunc"),"container_names":("container","ls","-a","--format","{{.Names}}"),
        "volumes":("volume","ls","-q"),"networks":("network","ls","-q","--no-trunc")}.items()}
def actual_config_dump(pub,config,plan):
    # This is read-only config introspection. Never start the binary without verifying effective addresses first.
    raw=pub.run(("/usr/bin/containerd","--config",str(config),"config","dump"),timeout=12).stdout
    need(0<len(raw)<=2<<20,"unavailable bounded effective containerd config")
    return inspect_effective(raw,plan)
def actual_probe(out):
    scope();pub=load_publisher();primary=pub.Daemon(Path("/var/run/docker.sock"),Path("/var/lib/docker"))
    before=inventory(primary)
    need(before["images"] and len(before["containers"])==1 and before["container_names"]==[BUILDER],"unexpected primary fixture; no diagnostic daemon start")
    proof={"kind":"gf3-private-containerd-diagnostic/1","scope":"isolated disposable hosted runner; no GF3 build or deploy",
        "frozen_helper_sha256":PUB,"result":"refused","primary_image_rows":len(before["images"]),"primary_containers":len(before["containers"]),
        "primary_before_sha256":digest(canon(before)),"process_started":False,"ctr_attempts":0,"private_socket_observed":False,"production_authorized":False}
    failure=None
    with tempfile.TemporaryDirectory(prefix="gf3dg-") as directory:
        parent=Path(directory);temp=parent/"config-only";temp.mkdir(mode=0o700)
        try:
            default=pub.run(("/usr/bin/containerd","config","default"),timeout=15).stdout
            version=tomllib.loads(default.decode("utf-8")).get("version");need(type(version) is int and version in (3,4),"unsupported observed config version")
            proof["installed_config_version"]=version
            proof["containerd_binary_version"]=sanitize(pub.run(("/usr/bin/containerd","--version"),timeout=10).stdout.decode("ascii").strip(),[parent])
            plan=pub.isolated_daemon_spec(temp,version,"gf3-pub-000000000001")
            cfile=temp/"containerd.toml";pub.write_new(cfile,plan["config"])
            proof["pre_effective_config"]=actual_config_dump(pub,cfile,plan)
            if not proof["pre_effective_config"]["all_effective_private"]:
                proof["failure_category"]="private_effective_config_mismatch_no_process"
                raise ValueError("private effective config mismatch; exact old helper not started")
            base_run=pub.run;real_subprocess=pub.subprocess;owned=[];attempts=[];actual_configs=[]
            # Before the *actual* helper launch inspect its generated config at its actual unique path.
            def observe_popen(args,*a,**kw):
                vector=[str(x) for x in args]
                if vector[0]=="/usr/bin/containerd" and "--config" in vector:
                    q=Path(vector[vector.index("--config")+1]);home=q.parent
                    need(home.parent==parent and q.name=="containerd.toml" and home.name.startswith("gf3-pub-") and not home.is_symlink(),"unknown owned containerd config path")
                    u=pub.isolated_daemon_spec(home,version,"gf3-pub-000000000002")
                    # Paths are still nonexistent sockets; spec-derived identical roots. Namespace only matters for dockerd; not config.
                    actual=actual_config_dump(pub,q,u);actual_configs.append(actual);proof["actual_prelaunch_config"]=actual
                    need(actual["all_effective_private"],"actual generated config would expose non-private endpoint; refuse before process")
                proc=real_subprocess.Popen(args,*a,**kw)
                if (vector[0]=="/usr/bin/containerd" and "--config" in vector) or (vector[0]=="/usr/bin/dockerd" and "--config-file" in vector):
                    owned.append((vector[0],proc));proof["process_started"]=True
                    started=time.monotonic();component=Path(vector[0]).name
                    flag="--config" if component=="containerd" else "--config-file"
                    own_endpoint=Path(vector[vector.index(flag)+1]).parent/("ct.sock" if component=="containerd" else "docker.sock")
                    original_terminate=proc.terminate
                    def observe_termination():
                        present=own_endpoint.exists()
                        proof.setdefault("owned_pre_termination",[]).append({"component":component,"alive":proc.poll() is None,
                            "elapsed_ms":int((time.monotonic()-started)*1000),"private_endpoint_present":present,
                            "private_endpoint_unix":present and stat.S_ISSOCK(own_endpoint.lstat().st_mode)})
                        return original_terminate()
                    proc.terminate=observe_termination
                return proc
            class Proxy:
                def __getattr__(self,k):return getattr(real_subprocess,k)
                def Popen(self,args,*a,**kw):return observe_popen(args,*a,**kw)
            def observed_run(args,**kw):
                vec=[str(v) for v in args];record=None
                if vec[0]=="/usr/bin/ctr" and "--address" in vec:
                    sock=Path(vec[vec.index("--address")+1]);record={"socket_present":sock.exists(),"socket_is_unix":sock.exists() and stat.S_ISSOCK(sock.lstat().st_mode),
                        "verb":vec[-1] if vec[-1] in ("version","-q") else "other-ctr","owned_containerd_running":any(k=="/usr/bin/containerd" and proc.poll() is None for k,proc in owned)}
                    proof["private_socket_observed"]|=record["socket_present"]
                try:
                    res=base_run(args,**kw)
                    if record is not None:record.update(returncode=res.returncode,diagnostic=bounded_logs(res.stderr or b"",[parent]))
                    return res
                except real_subprocess.TimeoutExpired:
                    if record is not None:record.update(timeout=True)
                    raise
                finally:
                    if record is not None:attempts.append(record);proof["ctr_attempts"]+=1
            pub.run=observed_run;pub.subprocess=Proxy()
            try:
                with pub.fresh_daemon(parent) as (sock,root):
                    sec=pub.Daemon(sock,root);seen=inventory(sec)
                    proof.update(secondary_image_rows=len(seen["images"]),secondary_containers=len(seen["containers"]),
                       distinct_socket=describe(primary.socket)!=describe(sec.socket),distinct_data_root=primary.root!=sec.root,
                       primary_unchanged_during=inventory(primary)==before)
                    need(not seen["images"] and not seen["containers"] and proof["distinct_socket"] and proof["distinct_data_root"] and proof["primary_unchanged_during"],"actual primary/secondary inventories differ")
                proof["result"]="qualified"
            finally:
                pub.run=base_run;pub.subprocess=real_subprocess
                proof["ctr_first_last_attempts"]=(attempts[:2]+attempts[-3:]) if len(attempts)>5 else attempts
                proof["owned_process_exit"]=[{"component":Path(k).name,"returncode_after_cleanup":pr.poll()} for k,pr in owned]
                for home in parent.glob("gf3-pub-*"):
                    if home.is_dir() and not home.is_symlink():
                        for name in ("containerd-private.log","dockerd-private.log"):
                            log=home/name
                            if log.is_file() and not log.is_symlink():
                                with log.open("rb") as f:f.seek(max(0,log.stat().st_size-65536));raw=f.read(65536)
                                proof[name.removesuffix(".log")]=bounded_logs(raw,[parent,home])
        except BaseException as e:
            failure=e;proof["error_type"]=type(e).__name__
            if "failure_category" not in proof:proof["failure_category"]=sanitize(str(e),[parent]) if type(e) is ValueError else type(e).__name__
        finally:
            after=inventory(primary);proof.update(primary_after_sha256=digest(canon(after)),primary_unchanged_after=after==before)
            proof["result"]="refused" if after!=before else proof["result"]
            with os.fdopen(os.open(out,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600),"wb") as f:
                f.write(canon(proof));f.flush();os.fsync(f.fileno())
    if failure is not None:raise ValueError("bounded isolation diagnostic recorded; no GF3 work")
    need(proof["result"]=="qualified" and proof["primary_unchanged_after"],"diagnostic did not qualify actual private endpoint")
def main():
    a=argparse.ArgumentParser(description=__doc__);a.add_argument("--out",required=True);v=a.parse_args();out=Path(v.out).absolute()
    need(out.name=="daemon-diagnostic.json" and out.parent.is_dir() and not out.parent.is_symlink() and not os.path.lexists(out),"new bounded diagnostic output only")
    actual_probe(out)
if __name__=="__main__":
    try:main()
    except Exception as e:print("DIAGNOSTIC_STOP: "+(str(e) if type(e) is ValueError else type(e).__name__),file=sys.stderr);raise SystemExit(3)
