#!/usr/bin/env python3
"""Independent publisher OCI, exact-input verification and offline qualification.
No registry push, mutable release tag, private-key operations, live DB access,
deployment, enrollment or managed control effects. A positive isolated-lab
observation is never a canonical publisher qualification.
"""
from __future__ import annotations
import argparse, contextlib, hashlib, importlib.util, io, json, os, re, secrets, shutil
import sqlite3, stat, subprocess, sys, tarfile, tempfile, time, tomllib
from pathlib import Path, PurePosixPath

PIN={
 "deploy/security/gf3_release.py":"eb8bda51e88950fa4a3a7c4275e7d41e4e7e2a77f4e2eec72f689dbe90fd56c0",
 "deploy/security/gf3_prepare_release.py":"154d002c5b91ff808e62007e09ee69a7e054a6e4dbfb9191fb808fd2b80b7ff8",
 "deploy/security/gf3_same_host_control.py":"12bfc2a040279bc194646c79b8c807e7f4509dc6bc575a752709e6c7a414da26",
 "tools/gfctl/pipeline/inspect_oci.py":"7ce4843a2002ccedaa8475671c873d101bd36a846efc5a73982efc125fc0cfc7",
}
SHA40=re.compile(r"[0-9a-f]{40}\Z"); SHA256=re.compile(r"[0-9a-f]{64}\Z"); DIG=re.compile(r"sha256:[0-9a-f]{64}\Z")
SCOPES={"isolated-lab","publisher-canonical"}
LOCAL=frozenset(("HOSTNAME","LANG","LC_ALL","TERM","PATH","HOME"))
IMAGE_FIELDS=frozenset(("kind","scope","target","release_tree","archive_sha256","archive_bytes","platform_digest","config_digest","rootfs_sha256","rootfs_layers","git_source_file_count","provenance","publisher_build_id"))
IDENTITY_FIELDS=frozenset(("release_image_id","platform_digest","config_digest","id_semantics","rootfs_sha256"))
PRODUCTION_MARKERS=("/etc/gfctl/approved-release.conf","/etc/gfctl-v2-managed-hooks/startup/profile.json","/var/lib/gf3-deploy/active-release.json")
LIMIT=20<<30

def need(v,m):
    if not v:raise ValueError(m)
def sha(b):return hashlib.sha256(b).hexdigest()
def canonical(v):return (json.dumps(v,ensure_ascii=True,sort_keys=True,separators=(",",":"))+"\n").encode("ascii")
def json_doc(b):
    def pairs(xs):
        a=dict(xs);need(len(a)==len(xs),"duplicate JSON property");return a
    return json.loads(b,object_pairs_hook=pairs,parse_constant=lambda p:(_ for _ in ()).throw(ValueError("nonfinite JSON")))
def distinct(path):
    p=Path(path);s=p.lstat()
    need(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and not p.is_symlink(),"not a regular named file")
    return s
def stkey(s):return (s.st_dev,s.st_ino,s.st_mode,s.st_nlink,s.st_uid,s.st_gid,s.st_size,s.st_ctime_ns,s.st_mtime_ns)
def file_sha(p,maxbytes=LIMIT):
    p=Path(p);a=distinct(p);need(0<a.st_size<=maxbytes,"missing or oversized file")
    h=hashlib.sha256()
    with os.fdopen(os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC),"rb") as f:
        need(stkey(a)==stkey(os.fstat(f.fileno())),"file replaced")
        for b in iter(lambda:f.read(1<<20),b""):h.update(b)
        need(stkey(a)==stkey(os.fstat(f.fileno()))==stkey(p.lstat()),"file changed")
    return h.hexdigest(),a.st_size
def write_new(p,b,mode=0o600):
    p=Path(p)
    with os.fdopen(os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,mode),"wb") as f:
        f.write(b);f.flush();os.fsync(f.fileno())
def canonical_file(p,cap=4<<20):
    p=Path(p);digest,size=file_sha(p,cap);raw=p.read_bytes()
    need(sha(raw)==digest,"file changed after verified read")
    d=json_doc(raw);need(type(d) is dict and canonical(d)==raw,"not a canonical statement")
    return d,digest
def read_bounded(p,cap=16<<20):
    p=Path(p);digest,_=file_sha(p,cap);raw=p.read_bytes();need(sha(raw)==digest,"bounded file changed");return raw
def run(args,*,timeout=90,capture=True,check=True,env=None,data=None):
    e={k:v for k,v in os.environ.items() if k in LOCAL}
    e.update(GIT_TERMINAL_PROMPT="0",LC_ALL="C",PYTHONDONTWRITEBYTECODE="1")
    if env:e.update(env)
    p=subprocess.run([str(x) for x in args],input=data,stdout=subprocess.PIPE if capture else None,
                     stderr=subprocess.PIPE,timeout=timeout,env=e,check=False)
    if check:need(p.returncode==0,f"{Path(args[0]).name} {args[1]} failed (rc={p.returncode}); no positive observation")
    return p
def git(repo,*args):
    return run(("git","-c","safe.directory="+str(repo),"-c","core.hooksPath=/dev/null","-C",repo,*args),env={"GIT_CONFIG_NOSYSTEM":"1","GIT_CONFIG_GLOBAL":"/dev/null"}).stdout
def readref(repo,rev):
    return git(repo,"rev-parse","--verify",rev).decode("ascii").strip()
def tool_pin(tool):
    tool=Path(tool).resolve(strict=True)
    for n,d in PIN.items():need(file_sha(tool/n,2<<20)[0]==d,"unreviewed or modified stock module "+Path(n).name)
    return tool
def rest_transport():
    # Verify bytes before executing a helper; no sys.path import or fallback.
    path=Path(__file__).resolve().with_name('daily_rest.py')
    raw=path.read_bytes()
    need(len(raw)<65536 and hashlib.sha256(raw).hexdigest()=='e43346fe9008b9533fbfa87642ac1afd182af912b22fdec146e5ebf5420559df','unreviewed external GitHub transport')
    from types import ModuleType
    module=ModuleType('_gfctl_readonly_rest');exec(compile(raw,str(path),'exec'),module.__dict__);return module

def stock(tool,key):
    tool=tool_pin(tool);p=tool/key
    name="publisher_stock_"+p.stem
    spec=importlib.util.spec_from_file_location(name,p);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
    if key=='deploy/security/gf3_prepare_release.py':
        r=rest_transport();r.use_preparer(m,'site' if Path(__file__).resolve().parent==r.SITE else 'owner')
    return m
def scope_guard(scope):
    need(scope in SCOPES,"unknown publisher scope")
    need(os.uname().nodename.split(".")[0]!="gf-prod-01","production host refused")
    active=any(os.path.lexists(p) for p in PRODUCTION_MARKERS)
    if active:
        # Only the existing exact, uncommissioned hosted disposable LAB role may execute effects here.
        marker=Path("/etc/gfctl-disposable.json")
        need(scope=="isolated-lab" and os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and
             os.environ.get("GITHUB_REPOSITORY")=="OlehProtsun/GF3" and re.fullmatch(r"[1-9][0-9]{0,15}",os.environ.get("GITHUB_RUN_ID","")) is not None
             and marker.is_file() and not marker.is_symlink() and json_doc(read_bounded(marker,8192))=={"test_only":True,"release_eligible":False},
             "commissioned host is not a disposable publisher")
def canonical_ci(target,tool,scope):
    need(SHA40.fullmatch(target),"full target required")
    if scope=="isolated-lab":
        return {"kind":"gf3-publisher-ci-subject/1","scope":scope,"target":target,"canonical_push_verified":False}
    need(scope=="publisher-canonical","unknown publisher scope");m=stock(tool,"deploy/security/gf3_prepare_release.py")
    need(m.public_tip()==target,"target is not the current canonical PROD2 tip")
    run_id,attempt=m.verify_ci(target)
    need(m.public_tip()==target and m.verify_ci(target)==(run_id,attempt),"canonical CI changed during verification")
    return {"kind":"gf3-publisher-ci-subject/1","scope":scope,"target":target,"canonical_push_verified":True,
            "repository":m.REPOSITORY,"event":"push","branch":"PROD2","run_id":run_id,"attempt":attempt,
            "required_jobs":sorted(m.JOBS),"observed_utc":int(time.time())}
def same_ci(before,after):
    a=dict(before);b=dict(after);a.pop("observed_utc",None);b.pop("observed_utc",None)
    need(a==b,"canonical CI attempt or exact target changed before observation")
def safe_name(n):
    p=PurePosixPath(n)
    need(n and p.as_posix()==n and not p.is_absolute() and not set(p.parts)&{".",".."} and
         all(not x.startswith(".git/") and not x==".git" for x in p.parts) and
         not any(c in n for c in ("\\","\x00","\r","\n",":")),"untrusted archive path")
    return n
def git_roster(repo,target,tree):
    need(SHA40.fullmatch(target) and SHA40.fullmatch(tree) and readref(repo,target+"^{commit}")==target and readref(repo,target+"^{tree}")==tree,"wrong target Git object/tree")
    rows=git(repo,"ls-tree","-r","-z","--full-tree",target).split(b"\0");need(rows[-1]==b"","malformed Git tree");out={}
    for row in rows[:-1]:
        info,n=row.split(b"\t",1);mode,kind,oid=info.decode("ascii").split();n=safe_name(n.decode("utf-8"))
        need(kind=="blob" and mode in ("100644","100755") and SHA40.fullmatch(oid) and n not in out,"unreviewed source entry mode/type")
        out[n]=(mode,oid)
    need(len(out)<=40000 and {"Dockerfile",".dockerignore"}<=out.keys(),"incomplete target build tree")
    return out
def git_source(repo,target,tree,where):
    expected=git_roster(repo,target,tree);where.mkdir(mode=0o700)
    # Stream exact committed bytes; git archive export-ignore/subst differences are rejected.
    command=("git","-c","safe.directory="+str(repo),"-C",repo,"archive","--format=tar",target)
    e={k:v for k,v in os.environ.items() if k in LOCAL};e.update(GIT_CONFIG_NOSYSTEM="1",GIT_CONFIG_GLOBAL="/dev/null",GIT_TERMINAL_PROMPT="0",LC_ALL="C")
    seen=set()
    with subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env=e) as p:
        try:
            with tarfile.open(fileobj=p.stdout,mode="r|") as ar:
                total=0
                for m in ar:
                    name=safe_name(m.name.rstrip("/"));path=where/name
                    if m.isdir():
                        need(any(x.startswith(name+"/") for x in expected),"unknown archive directory");path.mkdir(mode=0o755,parents=True,exist_ok=True);continue
                    need(m.isfile() and name in expected and name not in seen and 0<=m.size<=128<<20,"unreviewed Git archive member")
                    mode,oid=expected[name]
                    need((m.mode&0o111 != 0)==(mode=="100755"),"source executable mode mismatch")
                    total+=m.size;need(total<=2<<30,"Git export exceeds budget")
                    f=ar.extractfile(m);h=hashlib.sha1(b"blob "+str(m.size).encode("ascii")+b"\0")
                    path.parent.mkdir(mode=0o755,parents=True,exist_ok=True)
                    with path.open("xb") as o:
                        n=0
                        for b in iter(lambda:f.read(1<<20),b""):h.update(b);o.write(b);n+=len(b)
                    need(n==m.size and h.hexdigest()==oid,"Git export bytes differ from reviewed tree")
                    path.chmod(0o755 if mode=="100755" else 0o644);seen.add(name)
            need(p.wait(timeout=20)==0 and seen==expected.keys(),"incomplete exact Git context")
        finally:
            if p.poll() is None:p.terminate();p.wait(timeout=5)
    need(readref(repo,target+"^{tree}")==tree,"source object changed")
    return len(seen)

class Daemon:
    def __init__(self,socket,data_root):
        s=Path(socket).resolve(strict=True);need(s.is_absolute() and stat.S_ISSOCK(s.lstat().st_mode),"explicit local Unix Docker socket required")
        d=Path(data_root).resolve(strict=True);need(d.is_absolute() and d.is_dir(),"explicit real Docker data-root required")
        self.socket=s;self.root=d
        info=self.doc("info","--format","{{json .}}",timeout=30)
        need(type(info) is dict and info.get("DockerRootDir")==str(d) and info.get("OSType")=="linux" and info.get("Architecture") in ("x86_64","amd64"),"Docker identity/root/platform differs")
    def command(self,*args,**kw):return run(("docker","--host","unix://"+str(self.socket),*args),**kw)
    def doc(self,*args,**kw):return json_doc(self.command(*args,**kw).stdout)
    def inspect(self,id):
        need(DIG.fullmatch(id),"typed image digest required")
        p=self.command("image","inspect",id,check=False)
        if p.returncode:return None
        rows=json_doc(p.stdout);need(type(rows) is list and len(rows)==1,"ambiguous Docker image identity")
        return rows[0]

def verify_builder(daemon,name):
    """Buildx may target a remote or multi-node engine despite Docker --host. Only one vetted local node."""
    raw=daemon.command("buildx","inspect",name,timeout=30).stdout.decode("utf-8")
    drivers=re.findall(r"^Driver:\s+([^\s]+)\s*$",raw,re.M)
    endpoints=re.findall(r"^Endpoint:\s+([^\s]+)\s*$",raw,re.M)
    need(len(drivers)==len(endpoints)==1 and drivers[0] in ("docker","docker-container"),"not one local Docker Buildx node")
    endpoint=endpoints[0]
    if endpoint=="default":
        d=daemon.doc("context","inspect","default")
        need(type(d) is list and len(d)==1 and d[0].get("Name")=="default","unknown default local Docker context")
        endpoint=d[0]["Endpoints"]["docker"]["Host"]
    need(type(endpoint) is str and endpoint.startswith("unix:///") and
         Path(endpoint.removeprefix("unix://")).resolve(strict=True)==daemon.socket,
         "Buildx node points at an unapproved daemon")
    return drivers[0],str(daemon.socket)

def measured_archive(out,tool,target):
    out=Path(out)
    archive=out/"image.oci.tar";orig=file_sha(archive);raw={}
    inspector=stock(tool,"tools/gfctl/pipeline/inspect_oci.py")
    report=inspector.inspect_archive(archive,target,metadata_out=raw);need(file_sha(archive)==orig,"OCI archive changed during verification")
    config=json_doc(raw["installed-oci-config.json"]);manifest=json_doc(raw["installed-oci-manifest.json"])
    layers=config["rootfs"]["diff_ids"];need(type(layers) is list and 0<len(layers)<=128 and all(DIG.fullmatch(x) for x in layers),"unexpected layer history")
    build=config.get("config",{}).get("Labels",{}).get("io.gf3.publisher.build-id")
    need(type(build) is str and re.fullmatch(r"publisher-"+target+r"-[0-9a-f]{24}",build),"publisher build identity is absent or not independent")
    return {"target":report["source_sha"],"publisher_build_id":build,"archive_sha256":orig[0],"archive_bytes":orig[1],"platform_digest":report["platform_digest"],
            "config_digest":report["config_digest"],"rootfs_layers":layers,
            "rootfs_sha256":sha(json.dumps(layers,separators=(",",":")).encode("ascii"))},raw
def build_once(source_checkout,target,out,*,tool,expected_tree,builder_socket=Path("/var/run/docker.sock"),builder_root=Path("/var/lib/docker"),builder_name="default",scope="isolated-lab",claim=None):
    scope_guard(scope);tool=tool_pin(tool);source_checkout=Path(source_checkout).resolve(strict=True);out=Path(out).absolute()
    need(SHA40.fullmatch(target) and SHA40.fullmatch(expected_tree),"pin exact source and tree")
    ci=canonical_ci(target,tool,scope);daemon=Daemon(builder_socket,builder_root)
    need(type(builder_name) is str and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}",builder_name),"explicit named local Buildx builder required")
    builder_endpoint=verify_builder(daemon,builder_name)
    if claim is None:out.mkdir(mode=0o700,parents=False,exist_ok=False)
    else:need(callable(claim) and scope=="publisher-canonical" and not os.path.lexists(out.parent),"managed output already claimed")
    # Persistent new dir prevents an invisible retry/rebuild under the same evidence identity.
    with tempfile.TemporaryDirectory(prefix="git-input-",dir=out if claim is None else None) as td:
        context=Path(td)/"tree";files=git_source(source_checkout,target,expected_tree,context)
        build_id="publisher-"+target+"-"+secrets.token_hex(12)
        if claim is not None:
            # All CI, Buildx node checks and exact source materialization above are still non-effectful.
            claim()  # commits the already prepared incumbent + material directory without replacing any SHA
        daemon.command("buildx","build","--builder",builder_name,"--platform=linux/amd64","-t","gf3-publisher-local:"+target,"--provenance=false","--sbom=false",
                      "--label","org.opencontainers.image.revision="+target,"--label","io.gf3.publisher.build-id="+build_id,"--build-arg","GF3_BUILD_ID="+build_id,
                      "--output","type=oci,oci-mediatypes=true,dest="+str(out/"image.oci.tar"),
                      context,timeout=2400,capture=False)
    need(verify_builder(daemon,builder_name)==builder_endpoint,"Buildx local node changed")
    measured,raw=measured_archive(out,tool,target)
    need(measured["publisher_build_id"]==build_id,"actual archive did not record independent build identity")
    after=canonical_ci(target,tool,scope);same_ci(ci,after)
    row={"kind":"gf3-publisher-oci/1","scope":scope,"release_tree":expected_tree,"git_source_file_count":files,
         "provenance":"independent-publisher-build-once",**measured}
    need(set(row)==IMAGE_FIELDS,"image statement roster")
    # Freeze archive and metadata against incidental rewrite before transport; receiver re-hashes.
    (out/"image.oci.tar").chmod(0o400)
    for name,b in raw.items():write_new(out/name,b)
    write_new(out/"canonical-ci.json",canonical(after));write_new(out/"image.json",canonical(row));return row
def verify_archive(out,tool):
    out=Path(out);row,ih=canonical_file(out/"image.json")
    need(set(row)==IMAGE_FIELDS and row["kind"]=="gf3-publisher-oci/1" and row["provenance"]=="independent-publisher-build-once" and
         row["scope"] in SCOPES and SHA40.fullmatch(row["target"]) and SHA40.fullmatch(row["release_tree"]) and
         type(row["git_source_file_count"]) is int and 0<row["git_source_file_count"]<=40000,"invalid publisher provenance")
    observed,raw=measured_archive(out,tool,row["target"])
    need(all(row[k]==v for k,v in observed.items()),"archive identity differs from original publisher build")
    for n,b in raw.items():need(read_bounded(out/n,4<<20)==b,"raw OCI metadata changed")
    ci,ch=canonical_file(out/"canonical-ci.json")
    need(ci.get("target")==row["target"] and ci.get("scope")==row["scope"] and ci.get("canonical_push_verified") is (row["scope"]=="publisher-canonical"),"CI scope mismatch")
    same_ci(ci,canonical_ci(row["target"],tool,row["scope"]));return row,ih,ci,ch
def identity_for(out,daemon,tool,row):
    obs=[]
    for id in (row["platform_digest"],row["config_digest"]):
        item=daemon.inspect(id)
        if item is not None:obs.append(item)
    need(obs,"no locally imported digest image")
    item=obs[0];need(all(x["Id"]==item["Id"] for x in obs),"ambiguous local image config/platform")
    need(item.get("Config",{}).get("User")=="app" and item["Config"].get("Labels",{}).get("io.gf3.publisher.build-id")==row["publisher_build_id"],"unexpected target runtime user or publisher build identity")
    id=item["Id"];desc=item.get("Descriptor")
    mode="descriptor-platform-id" if desc is not None else "config-id-match"
    q={"release_image_id":id,"platform_digest":row["platform_digest"],"config_digest":row["config_digest"],
       "rootfs_sha256":row["rootfs_sha256"],"id_semantics":mode}
    need(item["RootFS"]["Layers"]==row["rootfs_layers"],"ordered imported rootfs differs")
    # Actual stock function and actual local Docker inspection, only selected private Unix socket.
    r=stock(tool,"deploy/security/gf3_release.py");r.ENV["DOCKER_HOST"]="unix://"+str(daemon.socket)
    r.verify_profile_image({**q,"target":row["target"]})
    return q
def load_exact(out,socket,*,tool,data_root,require_empty=True):
    row,_,_,_=verify_archive(out,tool);scope_guard(row["scope"]);daemon=Daemon(socket,data_root)
    need(type(require_empty) is bool,"invalid clean-import policy")
    if require_empty:
        need(not daemon.command("image","ls","-aq","--no-trunc").stdout.strip() and
             not daemon.command("container","ls","-aq","--no-trunc").stdout.strip(),"import daemon is not clean")
    need(all(daemon.inspect(id) is None for id in (row["platform_digest"],row["config_digest"])),"target already in receiving daemon; no clean import witness")
    daemon.command("load","--input",Path(out)/"image.oci.tar",timeout=240)
    need(file_sha(Path(out)/"image.oci.tar")== (row["archive_sha256"],row["archive_bytes"]),"archive mutated during Docker import")
    return identity_for(out,daemon,tool,row)
def verify_loaded(out,socket,*,tool,data_root):
    row,_,_,_=verify_archive(out,tool);scope_guard(row["scope"]);daemon=Daemon(socket,data_root)
    return identity_for(out,daemon,tool,row)

def isolated_daemon_spec(home,version,namespace):
    """Docker29's data-root is not an independent containerd image-store root."""
    home=Path(home).resolve(strict=True)
    need(type(version) is int and version in (3,4) and re.fullmatch(r"gf3-pub-[0-9a-f]{12}",namespace),
         "unsupported private containerd config version/namespace")
    root=home/"data";ctroot=home/"ct-root";ctstate=home/"ct-state";csock=home/"ct.sock";sock=home/"docker.sock"
    ttrpc=Path(str(csock)+".ttrpc")
    for endpoint in (sock,csock,ttrpc):
        need(len(os.fsencode(endpoint))<100 and not os.path.lexists(endpoint),"short NEW private daemon endpoint required")
    # Containerd 2.4.3 config v4 physically refused legacy grpc fields: both effective sockets were system-default.
    # v4 TTRPC is independent of gRPC; never rely on defaults or a legacy migration within a v4 file.
    disabled=["io.containerd.grpc.v1.cri","io.containerd.cri.v1.images","io.containerd.cri.v1.runtime","io.containerd.nri.v1.nri"]
    sections=(['[grpc]','address = '+json.dumps(str(csock)),'tcp_address = ""',
               '[ttrpc]','address = '+json.dumps(str(ttrpc)),'[debug]','address = ""','[metrics]','address = ""'] if version==3 else
              ['[plugins."io.containerd.server.v1.grpc"]','address = '+json.dumps(str(csock)),
               '[plugins."io.containerd.server.v1.ttrpc"]','address = '+json.dumps(str(ttrpc)),
               '[plugins."io.containerd.server.v1.grpc-tcp"]','address = ""',
               '[plugins."io.containerd.server.v1.debug"]','address = ""',
               '[plugins."io.containerd.server.v1.metrics"]','address = ""'])
    config=("\n".join(["version = "+str(version),
        "disabled_plugins = "+json.dumps(disabled),
        "root = "+json.dumps(str(ctroot)), "state = "+json.dumps(str(ctstate)),*sections,""])).encode("ascii")
    cmd=("/usr/bin/dockerd","--config-file",str(home/"daemon.json"),"--host","unix://"+str(sock),
        "--data-root",str(root),"--exec-root",str(home/"exec"),"--pidfile",str(home/"dockerd.pid"),
        "--feature=containerd-snapshotter=true","--containerd",str(csock),
        "--containerd-namespace",namespace,"--containerd-plugins-namespace",namespace+"-plugins",
        "--bridge=none","--iptables=false","--ip6tables=false","--ip-forward=false","--ip-masq=false")
    need(len({root,ctroot,ctstate})==3,"containerd and Docker roots must be different")
    return {"root":root,"ctroot":ctroot,"ctstate":ctstate,"csock":csock,"ttrpc":ttrpc,"sock":sock,"version":version,
            "disabled":tuple(disabled),"config":config,"dockerd":cmd}

def verify_effective_containerd_config(path,plan):
    """Read-only actual binary config before launching any process; refuse all shared/unknown endpoints."""
    path=Path(path);expected=plan["config"]
    need(read_bounded(path,2<<20)==expected,"private containerd config changed before introspection")
    raw=run(("/usr/bin/containerd","--config",str(path),"config","dump"),timeout=15).stdout
    need(type(raw) is bytes and 0<len(raw)<=2<<20 and read_bounded(path,2<<20)==expected,"unavailable or changed effective private config")
    d=tomllib.loads(raw.decode("utf-8"));version=d.get("version")
    need(type(version) is int and version==plan["version"] and version in (3,4),"unexpected effective private config version")
    need(d.get("root")==str(plan["ctroot"]) and d.get("state")==str(plan["ctstate"]),"effective private containerd root/state mismatch")
    disabled=d.get("disabled_plugins")
    need(type(disabled) is list and all(type(x) is str for x in disabled) and set(plan["disabled"]).issubset(disabled),"effective CRI/NRI isolation mismatch")
    if version==3:
        grpc=d.get("grpc",{});ttrpc=d.get("ttrpc",{});debug=d.get("debug",{});metrics=d.get("metrics",{})
        need(all(type(x) is dict for x in (grpc,ttrpc,debug,metrics)),"unknown effective v3 listener config")
        tcp=grpc.get("tcp_address","")
    else:
        plugins=d.get("plugins");need(type(plugins) is dict,"unknown effective v4 plugins")
        def server(n):
            x=plugins.get("io.containerd.server.v1."+n,{})
            need(type(x) is dict,"unknown effective v4 listener config");return x
        grpc,ttrpc,debug,metrics=(server(n) for n in ("grpc","ttrpc","debug","metrics"));tcp=server("grpc-tcp").get("address","")
    # Both sockets are explicitly supplied even on v3. Missing values or default/other addresses are refusal, never inferred.
    need(grpc.get("address")==str(plan["csock"]) and ttrpc.get("address")==str(plan["ttrpc"]),"effective private gRPC/TTRPC endpoint mismatch")
    need(tcp==debug.get("address","")==metrics.get("address","")=="","effective private containerd has unexpected TCP/debug/metrics listener")
    need(all(not os.path.lexists(k) for k in (plan["csock"],plan["ttrpc"],plan["sock"])),"private endpoint appeared before daemon launch")
    return {"kind":"gf3-private-containerd-effective-config/1","config_version":version,
            "root_state_endpoints_exact_private":True,"tcp_debug_metrics_cri_nri_disabled":True,
            "config_sha256":sha(expected),"effective_dump_sha256":sha(raw)}

def netns_stamp(st):return (st.st_dev,st.st_ino)

def private_netns_inventory(pid):
    """Read the actual owned process' network namespace, not host interface metadata."""
    need(type(pid) is int and pid>1,"invalid owned network namespace pid")
    root=Path("/proc")/str(pid)/"net"
    def bounded(name):
        raw=(root/name).read_bytes();need(len(raw)<=64<<10,"unbounded private network inventory");return raw.decode("ascii").splitlines()
    dev=bounded("dev");need(len(dev)>=3,"private network interfaces unavailable")
    interfaces=sorted(line.split(":",1)[0].strip() for line in dev[2:] if ":" in line)
    ipv4=[line for line in bounded("route") if line.strip() and not line.startswith("Iface")]
    ipv6=[line.split() for line in bounded("ipv6_route") if line.strip()]
    need(interfaces==["lo"] and not ipv4 and all(len(row)==10 and row[-1]=="lo" for row in ipv6),"private daemon namespace has unexpected interface or route")
    return {"only_loopback":True,"no_ipv4_routes":True,"no_nonloopback_ipv6_routes":True}

def pin_owned_netns(process,host_stamp):
    need(process.poll() is None,"owned containerd exited before network isolation proof")
    path=Path("/proc")/str(process.pid)/"ns/net"
    fd=os.open(path,os.O_RDONLY|os.O_CLOEXEC)  # intentional kernel namespace fd, not a mutable user path
    try:
        stamp=netns_stamp(os.fstat(fd));need(stamp!=host_stamp and stamp==netns_stamp(path.stat()) and process.poll() is None,"private containerd network namespace not distinct")
        inventory=private_netns_inventory(process.pid)
        need(stamp==netns_stamp(path.stat()) and process.poll() is None,"owned containerd network namespace changed")
        return fd,stamp,inventory
    except BaseException:
        os.close(fd);raise

def verify_private_netns(process,stamp,host_stamp):
    need(process.poll() is None and stamp!=host_stamp and netns_stamp((Path("/proc")/str(process.pid)/"ns/net").stat())==stamp,
         "private daemon did not join the owned network namespace")
    inventory=private_netns_inventory(process.pid)
    need(process.poll() is None and netns_stamp((Path("/proc")/str(process.pid)/"ns/net").stat())==stamp,"owned daemon network namespace changed")
    return inventory

def process_umask(pid):
    need(type(pid) is int and pid>0,"invalid process for private umask proof")
    raw=(Path("/proc")/str(pid)/"status").read_bytes()
    need(0<len(raw)<=32768,"unbounded private process status")
    masks=re.findall(rb"^Umask:[ \t]*([0-7]{4})[ \t]*$",raw,re.M)
    need(len(masks)==1,"actual private process umask unavailable")
    return masks[0].decode("ascii")

def verify_private_containerd_umask(process,parent_before,home,plan):
    """The actual owned overlay creator must use 022, not the caller's private evidence umask."""
    need(process.poll() is None,"owned containerd exited before umask proof")
    child=process_umask(process.pid);parent_after=process_umask(os.getpid())
    need(child=="0022" and parent_after==parent_before and process.poll() is None,
         "private containerd child umask or caller umask mismatch")
    dirs=(home,plan["root"],plan["ctroot"],plan["ctstate"])
    configs=(home/"daemon.json",home/"containerd.toml",home/"containerd-effective.json")
    need(all(stat.S_ISDIR(p.lstat().st_mode) and stat.S_IMODE(p.lstat().st_mode)==0o700 for p in dirs) and
         all(stat.S_IMODE(distinct(p).st_mode)==0o600 for p in configs),"private daemon root/config file modes changed")
    return {"kind":"gf3-private-containerd-child-umask/1","containerd_umask":child,
            "parent_umask_before":parent_before,"parent_umask_after":parent_after,
            "private_root_dirs_mode_0700":True,"private_config_files_mode_0600":True}

def owned_stop(process):
    if process is None:return True
    if process.poll() is None:
        process.terminate()
        try:process.wait(timeout=45)
        except subprocess.TimeoutExpired:
            # Only the PID we just created in this disposable runner. Never delete or stop primary images/daemon.
            process.kill();process.wait(timeout=10);return False
    return process.poll() in (0,-15)

@contextlib.contextmanager
def fresh_daemon(parent):
    """Actual clean local Docker and separately owned containerd on disposable hosted Linux LAB.
    Docker29 separate --data-root alone was physically refused for sharing image-store contents.
    """
    scope_guard("isolated-lab")
    need(os.geteuid()==0 and os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and
         os.environ.get("GITHUB_REPOSITORY")=="OlehProtsun/GF3","fresh daemon requires disposable hosted LAB root")
    parent=Path(parent).resolve(strict=True);need(parent.is_dir(),"parent for isolated daemon")
    with _isolated_daemon(Path(tempfile.mkdtemp(prefix="gf3-pub-",dir=parent))) as engine:yield engine

def _private_anchor(path, *, mode=None):
    path=Path(path);need(path.is_absolute() and path.resolve(strict=True)==path,"unexpected receiver path")
    for node in (path,*path.parents):
        st=node.lstat();need(st.st_uid==0 and stat.S_ISDIR(st.st_mode) and not st.st_mode&0o022,"untrusted receiver ancestors")
        names=os.listxattr(node,follow_symlinks=False)
        need(not any(n in names for n in ("system.posix_acl_access","system.posix_acl_default")),"receiver ancestor ACL is not qualified")
    if mode is not None:need(stat.S_IMODE(path.stat().st_mode)==mode,"private receiver directory mode differs")
    return path

def _no_submounts(path):
    raw=Path("/proc/self/mountinfo").read_bytes();need(0<len(raw)<=4<<20,"unavailable mount inventory")
    for line in raw.splitlines():
        fields=line.split(b" ");need(len(fields)>=10,"unknown mount inventory")
        # Kernel escapes whitespace and backslash in mountpoints (mountinfo(5)).
        mount=re.sub(rb"\\([0-7]{3})",lambda m:bytes([int(m[1],8)]),fields[4]);p=Path(os.fsdecode(mount))
        need(p.is_absolute() and p!=path and path not in p.parents,"mount still present under private receiver")

def _check_owner_receiver():
    import socket, configparser
    scope_guard("publisher-canonical")
    need(sys.platform=="linux" and os.getuid()==os.geteuid()==0 and
         socket.gethostname().split(".")[0].lower()!="gf-prod-01" and not any(os.environ.get(k) for k in
         ("SSH_AUTH_SOCK","SSH_CONNECTION","SSH_CLIENT","SSH_TTY","WSL_INTEROP","GITHUB_ACTIONS","CI","GITHUB_RUN_ID","RUNNER_ENVIRONMENT","GF3_BRIDGE_LAB","DOCKER_HOST","DOCKER_CONTEXT")),
         "dedicated local keyless publisher required; not CI, not a site")
    here=Path(__file__).resolve().parent
    need(here==Path("/opt/gfctl-owner/OWNER"),"owner receiver can run only from the fixed installed issuer")
    _private_anchor(here);cfg=Path("/etc/gfctl-owner-publisher.json");_private_anchor(cfg.parent)
    files=[cfg,here/"publisher_image.py",here/"prepare_canonical.py",here/"daily.py"]
    if "microsoft" in Path("/proc/sys/kernel/osrelease").read_text().lower():files.append(Path("/etc/wsl.conf"))
    for f in files:
        st=distinct(f);need(st.st_uid==0 and not st.st_mode&0o022 and not set(os.listxattr(f,follow_symlinks=False))&{"system.posix_acl_access"},"untrusted owner issuer input")
    if len(files)>4:
        conf=configparser.ConfigParser();conf.read(files[-1]);need(not conf.getboolean("interop","enabled",fallback=True) and
          not conf.getboolean("automount","enabled",fallback=True) and "drvfs" not in Path("/proc/self/mountinfo").read_text() and
          not any(p.read_text().startswith("enabled") for p in Path("/proc/sys/fs/binfmt_misc").glob("WSLInterop*")),"WSL isolation not proved")
    enrollment=json_doc(read_bounded(cfg,65536));need(enrollment.get("receiver")=="per-request-private-v1" and
      set(enrollment)=={"receiver","builder","builder_socket","builder_root","restore","reader_gid"},"per-request receiver not enrolled")
    return _private_anchor(Path("/var/lib/gfctl-owner-publisher/receivers"),mode=0o700)

@contextlib.contextmanager
def owner_receiver():
    """Only a pre-enrolled keyless issuer: exclusive root, unique socket, namespace and filesystem.
    No system daemon, registry, prune or shared store. An interrupted teardown is HOLD, never guessed cleanup.
    """
    with _receiver_lease(_check_owner_receiver()) as engine:yield engine

@contextlib.contextmanager
def _receiver_lease(parent):
    import fcntl
    fd=os.open(parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        need(os.path.samestat(parent.stat(),os.fstat(fd)) and not os.listdir(fd),"private receiver busy or unfinished; do not remove or replay")
        home=Path(tempfile.mkdtemp(prefix="gf3-pub-",dir=parent));stamp=home.lstat()
        # Do not destroy unknown running processes or any arbitrary imported image. Cleanup only after
        # _isolated_daemon positively returned having stopped its two owned PIDs and closed its netns fd.
        launch_issued=False
        def before_launch():
            nonlocal launch_issued
            launch_issued=True  # immediately before first Popen, not from inference about an absent PID file
        try:
            with _isolated_daemon(home,retire=True,before_launch=before_launch) as engine:
                try:yield engine
                except Exception as e:failure=(e,e.__traceback__)
                else:failure=None
        except Exception as e:
            # A synchronous config/identity failure before the first Popen can release ONLY this newly
            # allocated workspace. On a crash, unknown startup or failed teardown keep it for inspection.
            if launch_issued:raise
            failure=(e,e.__traceback__)
        need(os.path.samestat(home.lstat(),stamp) and os.path.samestat(parent.stat(),os.fstat(fd)) and
             home.parent==parent and home.name.startswith("gf3-pub-") and shutil.rmtree.avoids_symlink_attacks,
             "private receiver identity changed; no cleanup")
        _no_submounts(home);shutil.rmtree(home.name,dir_fd=fd);os.fsync(fd)
        if failure is not None:raise failure[0].with_traceback(failure[1])
    finally:os.close(fd)

@contextlib.contextmanager
def _isolated_daemon(home,*,retire=False,before_launch=None):
    namespace="gf3-pub-"+secrets.token_hex(6)
    # Determine the installed official containerd config schema, not a mutable global production config.
    default=run(("/usr/bin/containerd","config","default"),timeout=15).stdout.decode("ascii")
    versions=re.findall(r"^version\s*=\s*([0-9]+)\s*$",default,re.M)
    need(len(versions)==1,"could not identify official containerd config version")
    plan=isolated_daemon_spec(home,int(versions[0]),namespace);sock=plan["sock"];root=plan["root"];ct=plan["csock"]
    for folder in (root,plan["ctroot"],plan["ctstate"]):folder.mkdir(mode=0o700)
    write_new(home/"daemon.json",b"{}\n");write_new(home/"containerd.toml",plan["config"])
    # Actual version-specific effective config, not the intended TOML, must be demonstrably private before Popen.
    proof=verify_effective_containerd_config(home/"containerd.toml",plan)
    write_new(home/"containerd-effective.json",canonical(proof))
    e={k:v for k,v in os.environ.items() if k in LOCAL};e.update(LC_ALL="C")
    cp=dp=None;netfd=None
    host_stamp=netns_stamp(Path("/proc/self/ns/net").stat())
    def ctr(*args,**kw):return run(("/usr/bin/ctr","--address",str(ct),"--namespace",namespace,*args),**kw)
    with (home/"containerd-private.log").open("xb") as cl, (home/"dockerd-private.log").open("xb") as dl:
        try:
            # --bridge=none may remove docker0 in Moby's network namespace. A second data-root is not kernel-network isolation.
            # unshare without --fork execs only after the kernel creates a new netns; never start a second daemon in the host namespace.
            # Overlay snapshots use mkdir(0755) and inherit this process's umask. Keep the caller's private 077 unchanged.
            parent_mask=process_umask(os.getpid())
            if before_launch is not None:before_launch()
            cp=subprocess.Popen(("/usr/bin/unshare","--net","--","/usr/bin/containerd","--config",str(home/"containerd.toml")),
                stdin=subprocess.DEVNULL,stdout=cl,stderr=cl,env=e,start_new_session=True,umask=0o022)
            until=time.monotonic()+70;ready=False
            while cp.poll() is None and time.monotonic()<until:
                if ct.exists():
                    try:ready=stat.S_ISSOCK(ct.lstat().st_mode) and ctr("version",timeout=8,check=False).returncode==0
                    except (OSError,ValueError,subprocess.TimeoutExpired):ready=False
                    if ready:break
                time.sleep(1)
            need(ready and cp.poll() is None,"isolated explicit containerd endpoint did not start")
            umask_proof=verify_private_containerd_umask(cp,parent_mask,home,plan)
            write_new(home/"containerd-umask.json",canonical(umask_proof))
            need(stat.S_IMODE(distinct(home/"containerd-umask.json").st_mode)==0o600,"private umask proof file mode changed")
            # Namespace creation and reads refer ONLY to the newly started private socket.
            ctr("namespaces","create",namespace,timeout=10)
            need(not ctr("images","ls","-q",timeout=10).stdout.strip() and
                 not ctr("containers","ls","-q",timeout=10).stdout.strip(),"new separate containerd namespace is not empty")
            netfd,private_stamp,before_net=pin_owned_netns(cp,host_stamp)
            # Use a held namespace fd, not a reusable PID path. nsenter execs dockerd only after joining that exact namespace.
            dp=subprocess.Popen(("/usr/bin/nsenter","--net=/proc/self/fd/"+str(netfd),"--",*plan["dockerd"]),
                stdin=subprocess.DEVNULL,stdout=dl,stderr=dl,env=e,start_new_session=True,pass_fds=(netfd,))
            deadline=time.monotonic()+90;d=None
            while cp.poll() is None and dp.poll() is None and time.monotonic()<deadline:
                if sock.exists():
                    try:d=Daemon(sock,root)
                    except (OSError,ValueError,subprocess.TimeoutExpired):pass
                    if d is not None:break
                time.sleep(1)
            need(d is not None and d.root==root and cp.poll() is None and dp.poll() is None,"clean local dockerd with explicit private containerd did not start")
            after_ct=verify_private_netns(cp,private_stamp,host_stamp);after_docker=verify_private_netns(dp,private_stamp,host_stamp)
            need(netns_stamp(os.fstat(netfd))==private_stamp and netns_stamp(Path("/proc/self/ns/net").stat())==host_stamp,
                 "private or host network namespace stamp changed")
            write_new(home/"containerd-network-isolation.json",canonical({"kind":"gf3-private-daemon-network-isolation/1",
                "private_namespace_distinct":True,"containerd_dockerd_same_namespace":True,
                "checked_before_dockerd":before_net,"containerd_after_start":after_ct,"dockerd_after_start":after_docker}))
            info=d.doc("info","--format","{{json .}}",timeout=30)
            need(any(isinstance(v,list) and "io.containerd.snapshotter.v1" in v for v in info.get("DriverStatus",())),"clean secondary Docker lacks actual containerd snapshotter")
            counts=[len(d.command("container","ls","-aq").stdout.strip().split()),len(d.command("image","ls","-aq").stdout.strip().split()),
                    len(ctr("images","ls","-q",timeout=10).stdout.strip().split()),len(ctr("containers","ls","-q",timeout=10).stdout.strip().split())]
            need(counts==[0,0,0,0],"new separate Docker/containerd engine not empty counts="+str(counts))
            yield sock,root
            if retire:
                need(cp.poll() is None and dp.poll() is None and not d.command("container","ls","-aq").stdout.strip() and
                     not ctr("tasks","ls","-q",timeout=10).stdout.strip() and not ctr("containers","ls","-q",timeout=10).stdout.strip(),
                     "private receiver not idle; no retirement")
        finally:
            # Daemon is a client of this exact containerd; shut it down first. No command targets system containerd.
            try:
                graceful_docker=owned_stop(dp)
            finally:
                try:graceful_containerd=owned_stop(cp)
                finally:
                    if netfd is not None:os.close(netfd)
            if sys.exc_info()[0] is None:need(graceful_docker and graceful_containerd,"isolated Docker/containerd did not cleanly stop")


def compiled_ids(raw):
    obj=json_doc(raw);need(type(obj) is dict and obj.get("hasRuntimeSeed") is False and type(obj.get("migrations")) is list,"unexpected compiled EF catalog")
    mids=[r.get("id") for r in obj["migrations"]];need(0<len(mids)<=4096 and all(type(m) is str and re.fullmatch(r"[0-9]{14}_[a-zA-Z0-9_]{1,160}",m) for m in mids)
          and len(set(mids))==len(mids) and mids==sorted(mids),"invalid exact compiled migrations")
    return obj,mids
def compile_observe(daemon,image):
    raw=daemon.command("run","--rm","--pull","never","--network","none","--read-only","--cap-drop","ALL",
        "--security-opt","no-new-privileges","--tmpfs","/tmp:rw,noexec,nosuid,nodev,size=32m",
        "-e","ASPNETCORE_ENVIRONMENT=GfctlEvidenceLab","-e","DOTNET_ENVIRONMENT=GfctlEvidenceLab",
        image,"--gfctl-v2-inspect-ef",timeout=120).stdout
    need(0<len(raw)<=16<<20,"unexpected compiled EF output budget")
    compiled_ids(raw);return raw
def restored_witness(directory,ctl,*,require_sidecar_free):
    directory=Path(directory);s=directory.lstat();need(stat.S_ISDIR(s.st_mode) and not directory.is_symlink(),"restored data must be a separate real directory")
    db=directory/"SQLite.db";a=distinct(db);need(0<a.st_size<=512<<20,"invalid restored database")
    sidecars=[db.with_name(db.name+end) for end in ("-wal","-shm","-journal")]
    if require_sidecar_free:
        need(all(not os.path.lexists(p) for p in sidecars),"source restore is not a standalone checkpointed database")
    stable=all(not os.path.lexists(p) or distinct(p).st_size==0 for p in sidecars[:2])
    need(not os.path.lexists(sidecars[2]),"unresolved rollback journal")
    pair=ctl._startup_catalog(db,fenced=True)
    # This database copy is private and no process is allowed to be writing. For nonempty WAL, read it normally.
    uri=db.as_uri()+"?mode=ro"+("&immutable=1" if stable else "")
    with contextlib.closing(sqlite3.connect(uri,uri=True,timeout=2)) as conn:
        conn.execute("PRAGMA query_only=ON");conn.execute("PRAGMA trusted_schema=OFF")
        need(conn.execute("PRAGMA integrity_check").fetchall()==[("ok",)],"restored database integrity failed")
        need(conn.execute("PRAGMA foreign_key_check").fetchone() is None,"restored database foreign key errors")
        ids=[t[0] for t in conn.execute('SELECT MigrationId FROM "__EFMigrationsHistory" ORDER BY MigrationId COLLATE BINARY')]
    media=directory/"communication-gifs";need(media.is_dir() and not media.is_symlink(),"restored media missing")
    files={}
    for p in sorted(media.rglob("*")):
        need(not p.is_symlink(),"unsafe restored media path")
        if not p.is_dir():
            name=safe_name(p.relative_to(media).as_posix());files[name]=file_sha(p,64<<20)[0]
    need(len(files)<=20000,"restored media roster exceeded")
    need((db.stat().st_dev,db.stat().st_ino)==(a.st_dev,a.st_ino),"restored database replaced")
    return {"schema":pair[0],"history":pair[1],"ids":ids,"db_inode":[a.st_dev,a.st_ino],
        "db_sha256":file_sha(db,512<<20)[0],"media":files}
def clone_restore(source,where,ctl):
    # Source is an already separately restored private copy, never /data or live Docker storage.
    source=Path(source).absolute();need(source==source.resolve(strict=True) and str(source)!="/data" and
        not str(source).startswith(("/var/lib/docker/volumes/","/opt/gf/")),"refusing a live service data path")
    pre=restored_witness(source,ctl,require_sidecar_free=True)
    where.mkdir(mode=0o755)
    shutil.copyfile(source/"SQLite.db",where/"SQLite.db")
    shutil.copytree(source/"communication-gifs",where/"communication-gifs",symlinks=False)
    initial=restored_witness(where,ctl,require_sidecar_free=True)
    need(pre==restored_witness(source,ctl,require_sidecar_free=True) and initial["db_sha256"]==pre["db_sha256"] and
         initial["media"]==pre["media"] and initial["db_inode"]!=pre["db_inode"] and initial["ids"]==pre["ids"],"independent restored copy diverged")
    return pre,initial

def verify_normal_image_command(imageinfo):
    """OCI image Cmd may be omitted; only the exact zero-argument GF3 entry is valid."""
    need(type(imageinfo) is dict and type(imageinfo.get("Config")) is dict,"missing normal image config")
    config=imageinfo["Config"];cmd=config.get("Cmd")
    need(config.get("Entrypoint")==["dotnet","WebApi.dll"] and (cmd is None or type(cmd) is list and not cmd),
         "normal image entrypoint or default command is not exact zero-argument GF3")

def verify_normal_command(imageinfo,info):
    """Container API Cmd is required even if null. Attest actual effective process argv and private network."""
    verify_normal_image_command(imageinfo)
    need(type(info) is dict and type(info.get("Config")) is dict and type(info.get("HostConfig")) is dict,
         "missing normal container config")
    config=info["Config"];cmd=config.get("Cmd")
    need(config.get("Entrypoint")==["dotnet","WebApi.dll"] and "Cmd" in config and (cmd is None or type(cmd) is list and not cmd) and
         config.get("User")=="1654:1654" and info.get("Path")=="dotnet" and info.get("Args")==["WebApi.dll"] and
         info["HostConfig"].get("NetworkMode")=="none","normal container command, user or network differs")

def write_normal_probe_markers(probe,scratch,marker):
    """The three generated non-secret records must be readable by the disposable nonroot app, even with owner umask077."""
    need(type(marker) is str and re.fullmatch(r"[a-f0-9]{32}\n",marker) and scratch==probe/"data" and
         all(p.is_dir() and not p.is_symlink() and p.stat().st_uid==os.geteuid() for p in (probe,scratch)),
         "unknown private normal probe marker scope")
    for p,b in ((scratch/".gfctl-volume-id",marker.encode("ascii")),(probe/"enrolled-volume",marker.encode("ascii")),
                (probe/"enrolled-generation",b"v2\n")):
        with os.fdopen(os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600),"wb") as f:
            f.write(b);f.flush();os.fchmod(f.fileno(),0o444);os.fsync(f.fileno())
            info=os.fstat(f.fileno())
            need(info.st_uid==os.geteuid() and stat.S_ISREG(info.st_mode) and info.st_nlink==1 and info.st_size==len(b) and
                 stat.S_IMODE(info.st_mode)==0o444 and stkey(info)==stkey(p.lstat()),"synthetic enrollment marker identity or mode differs")

def qualify_normal(out,socket,restored_dir,*,tool,data_root,before,baseline_compiled=None):
    """Same-schema publisher qualification only: actual Docker startup and readback.
    Never migrates, seeds, or qualifies a changed EF catalog. Unsupported inputs stop.
    The immutable archive remains the one from build_once/load_exact; no image rebuild.
    """
    out=Path(out).absolute();row,ih,ci,ch=verify_archive(out,tool);scope_guard(row["scope"])
    need(SHA40.fullmatch(before) and before!=row["target"],"exact separate before and target required")
    daemon=Daemon(socket,data_root);q=identity_for(out,daemon,tool,row)
    raw=compile_observe(daemon,q["release_image_id"]);compiled,ids=compiled_ids(raw)
    if baseline_compiled is not None:
        old=read_bounded(Path(baseline_compiled),16<<20);previous,old_ids=compiled_ids(old)
        need(compiled==previous and ids==old_ids,"new compiled migration catalog differs; no ordinary same-schema qualification")
        baseline=sha(old)
    else:
        need(before=="1a8d5da3f2a1e874bba2a8e59232fee01cec880f" and row["release_tree"]=="7ac0982e4c1369a6f57ecd8e51f4e83401fc3d09","independent actual prior OCI EF catalog required; first baseline permits only exact accepted tree")
        # First-transition narrow roster and independent verified old/new EF contract remain external mandatory gates.
        baseline=None
    ctl=stock(tool,"deploy/security/gf3_same_host_control.py")
    need(os.geteuid()==0,"isolated normal probe requires own disposable user namespace/host")
    with tempfile.TemporaryDirectory(prefix="normal-probe-",dir=out) as td:
        probe=Path(td);probe.chmod(0o755);scratch=probe/"data"
        original,pre=clone_restore(Path(restored_dir),scratch,ctl)
        need(pre["ids"]==ids,"pending or differing schema/history; ordinary verify-only not allowed")
        marker=secrets.token_hex(16)+"\n"
        write_normal_probe_markers(probe,scratch,marker)
        for p in (scratch,*scratch.rglob("*")):
            if p.name!=".gfctl-volume-id":os.chown(p,1654,1654)
        # Entire env is fixture-generated locally; no real source secrets or service-specific configuration.
        env={"ASPNETCORE_ENVIRONMENT":"Production","DOTNET_ENVIRONMENT":"Production","ASPNETCORE_URLS":"http://+:8080",
            "AllowedHosts":"localhost;127.0.0.1","GF3_TRUSTED_PROXY_CIDR":"172.28.0.0/16",
            "GF3_ADMIN_DEVELOPER_PASSWORD":"Aa1!"+secrets.token_hex(20),"GF3_BOOTSTRAP_MANAGER_PASSWORD":"Aa1!"+secrets.token_hex(20),
            "Jwt__SigningKey":secrets.token_hex(48),"ConnectionStrings__Default":"Data Source=/data/SQLite.db",
            "GF3_CONNECTION_STRING":"Data Source=/data/SQLite.db","DatabaseStartup__Generation":"v2",
            "DatabaseStartup__ExpectedSchemaSha256":pre["schema"],"DatabaseStartup__BeforeSchemaSha256":pre["schema"],
            "DatabaseStartup__BeforeHistorySha256":pre["history"],"DatabaseStartup__RequireExistingDatabase":"true",
            "DatabaseStartup__BackupBeforeMigrate":"true"}
        envargs=[x for k,v in env.items() for x in ("-e",k+"="+v)]
        mounts=[x for p in ("enrolled-volume","enrolled-generation") for x in ("--mount",f"type=bind,src={probe/p},dst=/run/gfctl/{p},readonly")]
        label="gf3.publisher.private="+secrets.token_hex(16)
        image=q["release_image_id"];imageinfo=daemon.inspect(image);need(imageinfo is not None,"missing locally qualified image")
        verify_normal_image_command(imageinfo)
        ident=daemon.command("run","-d","--label",label,"--pull","never","--restart","no","--network","none","--user","1654:1654",
            "--cap-drop","ALL","--security-opt","no-new-privileges","--memory","1g","--pids-limit","192",
            "--mount",f"type=bind,src={scratch},dst=/data",*mounts,*envargs,image,timeout=90).stdout.decode("ascii").strip()
        need(re.fullmatch(r"[a-f0-9]{64}",ident),"unexpected new fixture container")
        healthy=False;stopped=None
        def inspect():
            item=daemon.doc("container","inspect",ident)[0];need(item["Id"]==ident and item["Config"]["Labels"].get("gf3.publisher.private")==label.split("=",1)[1],"probe is not owned disposable container");return item
        try:
            info=inspect();verify_normal_command(imageinfo,info)
            need(info["Image"]==image and not info["HostConfig"].get("PortBindings") and not any((info["NetworkSettings"].get("Ports") or {}).values()) and
                {(v["Destination"],v["RW"]) for v in info["Mounts"]}=={("/data",True),("/run/gfctl/enrolled-volume",False),("/run/gfctl/enrolled-generation",False)},
                "unexpected normal startup arguments, network or mounts")
            deadline=time.monotonic()+120
            while time.monotonic()<deadline:
                p=daemon.command("exec",ident,"curl","--noproxy","*","-fsS","--max-time","3","http://127.0.0.1:8080/api/health",timeout=8,check=False)
                if p.returncode==0 and 0<len(p.stdout)<65536 and json_doc(p.stdout).get("canConnect") is True:healthy=True;break
                if not inspect()["State"]["Running"]:break
                time.sleep(2)
            need(healthy,"actual normal verify-only app did not return healthy SQLite")
        finally:
            state=inspect()["State"]
            if state["Running"]:daemon.command("stop","--time","20",ident,timeout=35)
            stopped=inspect()["State"];daemon.command("rm",ident)
        need(healthy and stopped["ExitCode"]==0 and stopped["OOMKilled"] is False,"normal application did not exit gracefully")
        post=restored_witness(scratch,ctl,require_sidecar_free=False)
        need(original==restored_witness(restored_dir,ctl,require_sidecar_free=True) and
             all(pre[k]==post[k] for k in ("schema","history","ids","db_inode","media")),"source or protected data/schema drifted during normal startup")
    need(identity_for(out,daemon,tool,row)==q and file_sha(out/"image.oci.tar")== (row["archive_sha256"],row["archive_bytes"]),"same OCI disappeared or changed")
    newci=canonical_ci(row["target"],tool,row["scope"]);same_ci(ci,newci)
    obs={"kind":"gf3-publisher-observation/1","scope":row["scope"],"before":before,"target":row["target"],"release_tree":row["release_tree"],
        "image_json_sha256":ih,"archive_sha256":row["archive_sha256"],"image":q,
        "compiled_sha256":sha(raw),"compiled_ids":ids,"baseline_catalog_sha256":baseline,
        "before_schema":pre["schema"],"before_history":pre["history"],"expected_schema":post["schema"],"expected_history":post["history"],
        "normal":{"argv_count":0,"network":"none","actual_exit_code":0,"http_status":200,"can_connect":True,
                  "integrity_ok":True,"foreign_key_errors":0,"source_unchanged":True,"db_inode_unchanged":True,"media_unchanged":True},
        "canonical_ci_sha256":ch,"canonical_push_verified":ci["canonical_push_verified"]}
    write_new(out/"compiled-catalog.json",raw)
    if baseline_compiled is not None:write_new(out/"baseline-compiled-catalog.json",old)
    write_new(out/"publisher-observation.json",canonical(obs))
    return obs

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sp=parser.add_subparsers(dest="action",required=True)
    b=sp.add_parser("build-canonical")
    for x in ("tool","source","target","tree","out"):b.add_argument("--"+x,required=True)
    b.add_argument("--builder",default="default");b.add_argument("--socket",required=True);b.add_argument("--data-root",required=True)
    for act in ("verify-canonical","import-canonical","observe-canonical"):
        k=sp.add_parser(act);k.add_argument("--tool",required=True);k.add_argument("--out",required=True)
        if act!="verify-canonical":
            k.add_argument("--socket",required=True);k.add_argument("--data-root",required=True)
        if act=="observe-canonical":
            k.add_argument("--before",required=True);k.add_argument("--restored-dir",required=True);k.add_argument("--baseline-compiled")
    args=parser.parse_args()
    if args.action=="build-canonical":
        result=build_once(args.source,args.target,args.out,tool=args.tool,expected_tree=args.tree,builder_socket=args.socket,builder_root=args.data_root,builder_name=args.builder,scope="publisher-canonical")
    else:
        row,_,_,_=verify_archive(Path(args.out),args.tool)
        need(row["scope"]=="publisher-canonical","LAB image is not a real canonical publisher delivery")
        if args.action=="verify-canonical":result=row
        elif args.action=="import-canonical":result=load_exact(args.out,args.socket,tool=args.tool,data_root=args.data_root,require_empty=True)
        else:result=qualify_normal(args.out,args.socket,args.restored_dir,tool=args.tool,data_root=args.data_root,before=args.before,baseline_compiled=args.baseline_compiled)
    print(canonical(result).decode("ascii").strip())
if __name__=="__main__":
    try:main()
    except (ValueError,OSError,subprocess.TimeoutExpired) as e:
        print("PUBLISHER_REFUSED: "+str(e),file=sys.stderr);raise SystemExit(3)
