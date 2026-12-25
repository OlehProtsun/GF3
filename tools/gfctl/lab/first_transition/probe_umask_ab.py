"""Disposable nonroot synthetic OCI, exact owned daemon A/B by child process umask.
No GF3 build, source data, credential, registry push or production effect.
"""
from __future__ import annotations
import argparse, contextlib, gzip, hashlib, importlib.util, io, json, os, re, shutil, stat, struct, subprocess as sp, sys, tarfile, tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import primary_network as pn

HERE=Path(__file__).resolve().parent
REF="refs/heads/codex/gf3-daily-umask-diagnostic-1225"
PUB_SHA="036c8d1d25dc1025593ed889724217bc42ad9638ebc0aa045725e6d928ad29df"
NET_SHA="f746232bb844144e6b425c292a515a84d3b328b780e99ba8b75515ed040b48a2"
FIXED=b"GF3_DIAG_UID1654\n"
SOURCE=b""".global _start
.section .text
_start:
  mov $102, %eax
  syscall
  cmp $1654, %eax
  jne fail
  mov $104, %eax
  syscall
  cmp $1654, %eax
  jne fail
  mov $1, %eax
  mov $1, %edi
  lea message(%rip), %rsi
  mov $17, %edx
  syscall
  cmp $17, %eax
  jne fail
  xor %edi, %edi
  mov $60, %eax
  syscall
fail:
  mov $3, %edi
  mov $60, %eax
  syscall
.section .rodata
message:
  .ascii "GF3_DIAG_UID1654\\n"
.section .note.GNU-stack,"",@progbits
"""
DOCKERFILE=b'FROM scratch\nCOPY probe /bin/probe\nENV PATH=/bin\nUSER 1654:1654\nENTRYPOINT ["probe"]\n'
DIG=re.compile(r"sha256:[a-f0-9]{64}\Z")
FLAGS=(" --pull never --network none --read-only --cap-drop ALL --security-opt no-new-privileges "
       "--tmpfs /tmp:rw,noexec,nosuid,nodev,size=32m -e ASPNETCORE_ENVIRONMENT=GfctlEvidenceLab "
       "-e DOTNET_ENVIRONMENT=GfctlEvidenceLab").split()
ARG="--gfctl-v2-inspect-ef"
LIMIT=16<<20

def need(v,m):
    if not v:raise ValueError(m)
def sha(b):return hashlib.sha256(b).hexdigest()
def canon(v):return (json.dumps(v,ensure_ascii=True,sort_keys=True,separators=(",",":"))+"\n").encode("ascii")
def scope():
    need(os.geteuid()==0 and os.environ.get("GITHUB_REPOSITORY")=="OlehProtsun/GF3" and os.environ.get("GITHUB_REF")==REF and
         os.environ.get("GITHUB_EVENT_NAME")=="push" and os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and
         re.fullmatch(r"[1-9][0-9]{0,15}",os.environ.get("GITHUB_RUN_ID","")) and
         os.uname().nodename.split(".")[0]!="gf-prod-01" and
         not any(os.path.lexists(p) for p in ("/opt/gf","/etc/gfctl","/var/lib/gf3-deploy","/etc/gfctl-disposable.json","/etc/gfctl-v2-managed-hooks")),
         "not clean designated disposable diagnostic runner")
def load_publisher():
    p=HERE/"daily_support/publisher_image.py";need(sha(p.read_bytes())==PUB_SHA and sha((HERE/"primary_network.py").read_bytes())==NET_SHA,"frozen source differs")
    s=importlib.util.spec_from_file_location("umask_frozen_publisher",p);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
def elf_static(raw):
    need(type(raw) is bytes and 64<=len(raw)<=1<<20 and raw[:6]==b"\x7fELF\x02\x01","not bounded little-endian ELF64")
    typ,mach=struct.unpack_from("<HH",raw,16);off=struct.unpack_from("<Q",raw,32)[0];size,count=struct.unpack_from("<HH",raw,54)
    need(typ==2 and mach==62 and size>=56 and 0<count<=32 and off+size*count<=len(raw),"unexpected synthetic program architecture")
    kinds=[struct.unpack_from("<I",raw,off+i*size)[0] for i in range(count)]
    need(1 in kinds and 3 not in kinds,"unexpected dynamic interpreter in synthetic ELF")
def verified_archive(path,elf):
    raw=Path(path).read_bytes();need(0<len(raw)<=LIMIT,"synthetic OCI archive size")
    elf_static(elf)
    with tarfile.open(fileobj=io.BytesIO(raw),mode="r:") as t:
        items=t.getmembers();need(1<len(items)<=32 and len({m.name for m in items})==len(items),"unexpected OCI member roster")
        def member(name,cap):
            m=t.getmember(name);need(m.isfile() and 0<m.size<=cap,"invalid bounded OCI member")
            return t.extractfile(m).read()
        def blob(desc,cap):
            dig=desc.get("digest");need(type(dig) is str and DIG.fullmatch(dig) and type(desc.get("size")) is int,"invalid descriptor")
            b=member("blobs/sha256/"+dig[7:],cap);need(len(b)==desc["size"] and sha(b)==dig[7:],"OCI descriptor content differs")
            return b
        index=json.loads(member("index.json",65536));rows=index.get("manifests")
        need(type(rows) is list and len(rows)==1 and rows[0].get("platform",{}).get("os")=="linux" and rows[0]["platform"].get("architecture")=="amd64","wrong synthetic OCI platform/index")
        m=rows[0];manifest=json.loads(blob(m,65536));c=manifest["config"];cfg=json.loads(blob(c,65536))
        need(cfg.get("os")=="linux" and cfg.get("architecture")=="amd64" and cfg.get("config",{}).get("User")=="1654:1654" and
             cfg["config"].get("Entrypoint")==["probe"] and [x for x in cfg["config"].get("Env",[]) if x.startswith("PATH=")]==["PATH=/bin"],
             "synthetic nonroot executable configuration differs")
        layers=manifest.get("layers");need(type(layers) is list and len(layers)==1,"not one synthetic program layer")
        compressed=blob(layers[0],LIMIT);media=layers[0].get("mediaType")
        if media=="application/vnd.oci.image.layer.v1.tar+gzip":
            with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as gz:layer=gz.read(LIMIT+1)
        elif media=="application/vnd.oci.image.layer.v1.tar":layer=compressed
        else:raise ValueError("unexpected synthetic OCI layer codec")
        need(0<len(layer)<=LIMIT and cfg["rootfs"].get("type")=="layers" and cfg["rootfs"].get("diff_ids")==["sha256:"+sha(layer)],"synthetic rootfs digest differs")
        with tarfile.open(fileobj=io.BytesIO(layer),mode="r:") as q:
            members=q.getmembers();need(len(members)<=16 and len({x.name for x in members})==len(members),"unexpected synthetic layer member count")
            found=[x for x in members if x.name in ("bin/probe","./bin/probe")]
            need(len(found)==1 and found[0].isfile() and found[0].mode&0o777==0o755 and found[0].uid==found[0].gid==0 and
                 found[0].size==len(elf) and q.extractfile(found[0]).read()==elf,"synthetic executable not exact root-owned mode0755")
        return {"archive_sha256":sha(raw),"archive_bytes":len(raw),"platform_digest":m["digest"],"config_digest":c["digest"],
                "rootfs_diff_id":"sha256:"+sha(layer),"elf_sha256":sha(elf),"source_sha256":sha(SOURCE),"dockerfile_sha256":sha(DOCKERFILE),
                "container_uid_gid":"1654:1654","entrypoint":"probe"}
def inventory(d):
    return {k:sorted(d.command(*a).stdout.decode("ascii").splitlines()) for k,a in {
        "images":("image","ls","--no-trunc","--digests","--format","{{.ID}}|{{.Repository}}|{{.Tag}}|{{.Digest}}"),
        "containers":("container","ls","-aq","--no-trunc"),"volumes":("volume","ls","-q"),"networks":("network","ls","-q","--no-trunc")}.items()}
def exact_primary(pub):
    d=pub.Daemon(Path("/var/run/docker.sock"),Path("/var/lib/docker"))
    rows=d.command("container","ls","-a","--format","{{.Names}}").stdout.decode("ascii").splitlines()
    need(rows==[pn.BUILDER],"primary not the exact single Buildx fixture")
    return d
def build_once(pub,work):
    src=work/"source";src.mkdir(mode=0o700)
    for n,b in (("probe.S",SOURCE),("Dockerfile",DOCKERFILE)):pub.write_new(src/n,b)
    pub.run(("/usr/bin/as","--64",src/"probe.S","-o",src/"probe.o"),timeout=15)
    pub.run(("/usr/bin/ld","-static","-nostdlib",src/"probe.o","-o",src/"probe"),timeout=15)
    elf=(src/"probe").read_bytes();elf_static(elf);(src/"probe").chmod(0o755)
    primary=exact_primary(pub);pub.verify_builder(primary,"gf3-first-lab-builder");before=inventory(primary)
    out=work/"probe.oci.tar"
    primary.command("buildx","build","--builder","gf3-first-lab-builder","--platform=linux/amd64","--provenance=false","--sbom=false",
                    "--network","none","--tag","gf3-umask-proof:synthetic","--output","type=oci,oci-mediatypes=true,dest="+str(out),src,timeout=90)
    proof=verified_archive(out,elf);pub.verify_builder(primary,"gf3-first-lab-builder")
    need(inventory(primary)==before,"primary inventory changed during synthetic archive build")
    pub.write_new(work/"archive-proof.json",canon(proof))
    return proof
def readmask(pid):
    raw=(Path("/proc")/str(pid)/"status").read_bytes()
    need(0<len(raw)<=32768,"unbounded process status")
    rows=re.findall(rb"^Umask:\s*([0-7]{4})\s*$",raw,re.M)
    need(len(rows)==1,"actual process umask unavailable")
    return rows[0].decode("ascii")
@contextlib.contextmanager
def observe_owned(pub,parent):
    original=pub.subprocess;seen={}
    class Proxy:
        def __getattr__(self,key):return getattr(original,key)
        def Popen(self,args,*a,**kw):
            v=tuple(map(str,args));role=None
            if v[:4]==("/usr/bin/unshare","--net","--","/usr/bin/containerd") and "--config" in v:
                cfg=Path(v[v.index("--config")+1])
                need(cfg.parent.parent==parent and cfg.parent.name.startswith("gf3-pub-") and cfg.name=="containerd.toml","unexpected owned containerd launch path")
                role="containerd"
            if v and v[0]=="/usr/bin/nsenter" and "/usr/bin/dockerd" in v and "--config-file" in v:
                cfg=Path(v[v.index("--config-file")+1])
                need(cfg.parent.parent==parent and cfg.name=="daemon.json","unexpected owned dockerd launch path")
                role="dockerd"
            if role:need(role not in seen,"duplicate owned process")
            proc=original.Popen(args,*a,**kw)
            if role:seen[role]=proc
            return proc
    pub.subprocess=Proxy()
    try:yield seen
    finally:pub.subprocess=original
def runtime_tools():
    # Selected paths from the actual parent's PATH, never widen or export arbitrary PATH values.
    out={}
    for name in ("runc","containerd-shim-runc-v2"):
        value=shutil.which(name);need(value is not None,"official runtime binary unavailable in inherited PATH")
        path=Path(value).resolve(strict=True)
        need(path.name==name and path.parent in (Path("/usr/bin"),Path("/usr/sbin")),"runtime binary outside approved system paths")
        s=path.stat()
        need(stat.S_ISREG(s.st_mode) and s.st_uid==0 and not s.st_mode&0o022 and s.st_mode&0o111 and 0<s.st_size<=64<<20,
             "runtime binary not protected or bounded")
        h=hashlib.sha256()
        with path.open("rb") as f:
            for part in iter(lambda:f.read(1<<20),b""):h.update(part)
        after=path.stat()
        key=lambda st:(st.st_dev,st.st_ino,st.st_mode,st.st_uid,st.st_gid,st.st_size,st.st_mtime_ns,st.st_ctime_ns)
        need(key(s)==key(after),"runtime binary changed during read-only hash")
        out[name]={"path":str(path),"sha256":h.hexdigest()}
    return out
def private_ctr_empty(pub,sock):
    ct=sock.parent/"ct.sock";need(stat.S_ISSOCK(ct.lstat().st_mode) and not ct.is_symlink(),"private containerd socket unavailable")
    def ctr(*args):return pub.run(("/usr/bin/ctr","--address",str(ct),*args),timeout=10).stdout.decode("ascii").splitlines()
    names=ctr("namespaces","list","-q")
    need(len(names)==len(set(names))<=8 and len([n for n in names if re.fullmatch(r"gf3-pub-[0-9a-f]{12}",n)])==1 and
         all(re.fullmatch(r"[a-zA-Z0-9_.-]{1,80}",n) for n in names),"unknown private containerd namespace")
    counts=[len(ctr("--namespace",n,"images","ls","-q"))+len(ctr("--namespace",n,"containers","ls","-q")) for n in names]
    need(not any(counts),"private containerd namespace is not empty")
    return {"namespace_count":len(names),"objects":sum(counts)}
def mode_rows(sock):
    root=sock.parent/"ct-root/io.containerd.snapshotter.v1.overlayfs/snapshots"
    need(root.is_dir() and not root.is_symlink(),"owned overlay snapshot root unavailable")
    rows={}
    for p in root.iterdir():
        if not re.fullmatch(r"[0-9]+",p.name):continue
        f=p/"fs";s=f.lstat()
        need(p.is_dir() and not p.is_symlink() and stat.S_ISDIR(s.st_mode) and not f.is_symlink(),"unexpected private snapshot directory")
        rows[p.name]=f"{stat.S_IMODE(s.st_mode):04o}"
    need(len(rows)<=32,"unbounded synthetic snapshot directory roster")
    return rows
def loaded_identity(pub,d,proof):
    found=[x for x in (d.inspect(proof["platform_digest"]),d.inspect(proof["config_digest"])) if x is not None]
    need(found and all(x["Id"]==found[0]["Id"] for x in found),"clean imported image identity ambiguous")
    row=found[0];ident=row["Id"]
    need(ident in (proof["platform_digest"],proof["config_digest"]) and row["RootFS"]["Layers"]==[proof["rootfs_diff_id"]] and
         row["Config"]["User"]=="1654:1654" and row["Config"]["Entrypoint"]==["probe"] and
         [x for x in row["Config"]["Env"] if x.startswith("PATH=")]==["PATH=/bin"],"imported synthetic image metadata differs")
    return ident
def markers(raw):
    text=raw[:65536].decode("ascii","replace")
    patterns={"exec-probe-path-not-found":r'exec: ["\']probe["\']: executable file not found in \$PATH',
              "exec-probe-absolute-missing":r'exec /bin/probe: no such file or directory',
              "oci-runtime":r'oci runtime (?:create|start) failed',"runc":r'\brunc(?: create| start| init)? (?:failed|error)|\brunc:',
              "shim":r'failed to create (?:shim )?task|containerd-shim',"missing-path":r'no such file or directory|executable file not found',
              "permission":r'permission denied|operation not permitted'}
    return sorted(k for k,v in patterns.items() if re.search(v,text,re.I))
def observe_created(d,ident,sock):
    before=mode_rows(sock);need(before,"synthetic layer was not unpacked to private overlay")
    # No execution. This owned created container makes the actual active overlay root available for inspection.
    q=d.command("create","--label","gf3.umask.proof=synthetic","--name","gf3-umask-mode-probe",*FLAGS,ident,ARG,timeout=30)
    cid=q.stdout.decode("ascii").strip();need(re.fullmatch(r"[a-f0-9]{64}",cid),"unknown synthetic container ID")
    info=d.doc("container","inspect",cid)[0]
    need(info["Id"]==cid and info["Image"]==ident and info["Config"]["Labels"].get("gf3.umask.proof")=="synthetic" and
         info["State"]["Status"]=="created" and info["Config"]["User"]=="1654:1654" and
         info["HostConfig"]["ReadonlyRootfs"] is True and info["HostConfig"]["NetworkMode"]=="none",
         "created synthetic container identity or isolation differs")
    try:
        now=mode_rows(sock);new=sorted(v for k,v in now.items() if k not in before)
        need(0<len(new)<=4,"active synthetic snapshot unavailable")
        return new
    finally:
        d.command("container","rm",cid,timeout=30)
def phase(pub,work,mask,receipt):
    receipt["stage"]="verify-child-and-archive"
    need(mask in ("0022","0077") and readmask(os.getpid())==mask,"phase child did not inherit exact requested umask")
    archive=work/"probe.oci.tar";elf=(work/"source/probe").read_bytes();proof=verified_archive(archive,elf)
    need(json.loads((work/"archive-proof.json").read_bytes())==proof,"same once-built archive proof differs")
    receipt["stage"]="primary-before"
    primary=exact_primary(pub);before=inventory(primary);witness=pn.primary_network_witness(pub,primary)
    receipt.update(actual_parent_umask=readmask(os.getpid()),archive_sha256=proof["archive_sha256"],
                   primary_before=witness,primary_inventory_before_sha256=sha(canon(before)))
    receipt["runtime_tools"]=runtime_tools()
    receipt["stage"]="private-daemon-start"
    with tempfile.TemporaryDirectory(prefix="gf3um-phase-") as directory:
        parent=Path(directory).resolve()
        with observe_owned(pub,parent) as owned:
            with pub.fresh_daemon(parent) as (sock,data_root):
                need(set(owned)=={"containerd","dockerd"} and all(p.poll() is None for p in owned.values()),"actual separate owned daemon processes missing")
                receipt["daemon_umasks"]={k:readmask(p.pid) for k,p in owned.items()}
                need(all(os.readlink(Path("/proc")/str(proc.pid)/"exe")=="/usr/bin/"+role for role,proc in owned.items()),
                     "owned daemon actual executable differs")
                receipt["daemon_exec_exact"]=True
                doc,_=pub.canonical_file(sock.parent/"containerd-network-isolation.json",16384)
                need(doc.get("private_namespace_distinct") is True and doc.get("containerd_dockerd_same_namespace") is True and
                     all(set(doc.get(k,{}))=={"only_loopback","no_ipv4_routes","no_nonloopback_ipv6_routes"} and all(v is True for v in doc[k].values())
                     for k in ("checked_before_dockerd","containerd_after_start","dockerd_after_start")),"old private namespace proof differs")
                receipt["private_network_isolated"]=True
                receipt["private_network_proof"]=doc
                effective,_=pub.canonical_file(sock.parent/"containerd-effective.json",16384)
                need(effective.get("root_state_endpoints_exact_private") is True and effective.get("tcp_debug_metrics_cri_nri_disabled") is True,"old effective config proof differs")
                receipt["private_effective_config"]=True
                receipt["private_effective_proof"]=effective
                d=pub.Daemon(sock,data_root);empty=inventory(d)
                need(not empty["images"] and not empty["containers"],"secondary not empty")
                receipt["private_containerd_inventory"]=private_ctr_empty(pub,sock)
                receipt["secondary_empty"]=True
                receipt["primary_during"]=pn.primary_network_witness(pub,primary)
                need(receipt["primary_during"]==witness and inventory(primary)==before,"primary kernel/API evidence changed while secondary alive")
                receipt["stage"]="clean-private-image-load"
                d.command("load","--input",archive,timeout=45);ident=loaded_identity(pub,d,proof)
                need(sha(archive.read_bytes())==proof["archive_sha256"],"loaded archive bytes changed")
                receipt["image_id"]=ident
                receipt["stage"]="actual-nonexecuted-container-snapshot-mode"
                receipt["active_fs_modes"]=observe_created(d,ident,sock)
                need(not inventory(d)["containers"],"owned non-executed create did not get removed")
                receipt["stage"]="single-exact-nonroot-container-run"
                result=d.command("run","--rm",*FLAGS,ident,ARG,check=False,timeout=30)
                receipt["run"]={"rc":result.returncode,"stdout_exact":result.stdout==FIXED,
                               "stdout_bytes":len(result.stdout),"stderr_bytes":len(result.stderr),"failure_markers":markers(result.stderr)}
                receipt["same_archive_after"]=sha(archive.read_bytes())==proof["archive_sha256"]
                need(receipt["same_archive_after"] and not inventory(d)["containers"],"synthetic run left a container or changed archive")
    receipt["stage"]="primary-after"
    after=inventory(primary);receipt["primary_after"]=pn.primary_network_witness(pub,primary);receipt["primary_inventory_after_sha256"]=sha(canon(after))
    receipt["primary_unchanged"]=after==before and receipt["primary_before"]==receipt["primary_during"]==receipt["primary_after"]
    need(receipt["primary_unchanged"],"primary evidence changed after private daemon")
    receipt["stage"]="observed";return receipt
def classify(a,b):
    if not (a.get("mask")=="0022" and b.get("mask")=="0077" and a.get("archive_sha256")==b.get("archive_sha256") and
        a.get("image_id")==b.get("image_id") and a.get("primary_unchanged") and b.get("primary_unchanged") and
        a.get("runtime_tools")==b.get("runtime_tools") and a.get("runtime_tools") and a.get("daemon_exec_exact") is True and b.get("daemon_exec_exact") is True and
        a.get("primary_after")==b.get("primary_before") and a.get("primary_inventory_after_sha256")==b.get("primary_inventory_before_sha256")):
        return "not-reproduced"
    if (a.get("daemon_umasks",{}).get("containerd")=="0022" and b.get("daemon_umasks",{}).get("containerd")=="0077" and
        set(a.get("active_fs_modes",()))=={"0755"} and set(b.get("active_fs_modes",()))=={"0700"} and
        a["run"]["rc"]==0 and a["run"]["stdout_exact"] and b["run"]["rc"]==127 and not b["run"]["stdout_exact"] and
        "exec-probe-path-not-found" in b["run"]["failure_markers"] and
        all(x["secondary_empty"] and x["private_network_isolated"] and x["private_effective_config"] for x in (a,b))):
        return "umask-reproduced"
    return "not-reproduced"
def safe_work(p):
    p=Path(p).absolute()
    need(p.is_dir() and not p.is_symlink() and p==p.resolve() and p.name.startswith("gf3um-") and p.parent==Path("/tmp"),
         "unknown disposable synthetic work directory")
    return p
def main():
    scope();a=argparse.ArgumentParser();a.add_argument("--out");a.add_argument("--phase",choices=("0022","0077"));a.add_argument("--work");v=a.parse_args()
    pub=load_publisher()
    if v.phase:
        need(v.work and not v.out,"exact phase work only")
        receipt={"mask":v.phase,"stage":"validate-phase-work"}
        try:phase(pub,safe_work(v.work),v.phase,receipt)
        except Exception as e:
            receipt["phase_refusal"]=type(e).__name__
            # Only the expected fixed diagnostics from this fixture are included; no raw exception arguments.
            candidates=("phase child did not inherit exact requested umask","same once-built archive proof differs",
                        "actual separate owned daemon processes missing","old private namespace proof differs","old effective config proof differs",
                        "secondary not empty","primary kernel/API evidence changed while secondary alive","active synthetic snapshot unavailable",
                        "isolated explicit containerd endpoint did not start","clean local dockerd with explicit private containerd did not start",
                        "primary builder registry DNS query failed","primary builder registry HTTPS transport failed",
                        "synthetic run left a container or changed archive","primary evidence changed after private daemon")
            receipt["phase_category"]=str(e) if type(e) is ValueError and str(e) in candidates else "other-typed-refusal"
            # After an earlier failure, record one read-only primary after-witness without retrying the failed phase.
            if "primary_before" in receipt and receipt.get("stage")!="primary-after":
                try:
                    primary=exact_primary(pub);after=inventory(primary)
                    receipt["primary_after"]=pn.primary_network_witness(pub,primary)
                    receipt["primary_inventory_after_sha256"]=sha(canon(after))
                    receipt["primary_unchanged"]=(receipt["primary_inventory_before_sha256"]==receipt["primary_inventory_after_sha256"] and
                                                  receipt["primary_before"]==receipt["primary_after"])
                except Exception:receipt["primary_after_unavailable"]=True
            sys.stdout.buffer.write(canon(receipt));return 3
        sys.stdout.buffer.write(canon(receipt));return 0
    need(v.out and not v.work,"exact diagnostic output only")
    out=Path(v.out).absolute();need(out.name=="umask-probe.json" and out.parent.is_dir() and not out.parent.is_symlink() and not os.path.lexists(out),"unsafe bounded diagnostic output")
    receipt={"kind":"gf3-isolated-umask-ab/1","scope":"synthetic nonroot OCI only; no GF3 build or deploy","production_authorized":False,
             "frozen_helper_sha256":PUB_SHA,"phases":[],"result":"not-reproduced"}
    try:
        receipt["stage"]="once-built-synthetic-oci"
        with tempfile.TemporaryDirectory(prefix="gf3um-",dir="/tmp") as workdir:
            work=safe_work(workdir);receipt["subject"]=build_once(pub,work)
            receipt["stage"]="two-private-daemon-phases"
            for mask in ("0022","0077"):
                child=sp.run([sys.executable,"-I","-S","-B",str(Path(__file__).resolve()),"--phase",mask,"--work",str(work)],
                             capture_output=True,timeout=240,check=False,umask=int(mask,8))
                need(0<len(child.stdout)<=32768,"phase typed receipt missing")
                row=json.loads(child.stdout);need(type(row) is dict,"phase receipt invalid")
                receipt["phases"].append(row)
                need(child.returncode==0,"phase refused before actual observation")
            receipt["result"]=classify(*receipt["phases"]);receipt["stage"]="complete"
    except Exception as e:
        receipt["diagnostic_refusal"]=type(e).__name__
        raise
    finally:
        payload=canon(receipt);need(len(payload)<=65536,"diagnostic receipt oversized");pub.write_new(out,payload)
    need(receipt["result"]=="umask-reproduced","umask hypothesis not physically reproduced")
    return 0
if __name__=="__main__":
    try:raise SystemExit(main())
    except Exception as e:
        if "--phase" in sys.argv:sys.stdout.buffer.write(canon({"phase_refusal":type(e).__name__}))
        else:print("UMASK_DIAGNOSTIC_STOP: "+type(e).__name__,file=sys.stderr)
        raise SystemExit(3)
