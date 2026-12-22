"""Root-side guard for a disposable GF3 guest. The caller cannot supply a path/command/address.
Only stdout of defined contracts is public; no external resolver, pull or inherited Docker context.
"""
import hashlib
import http.client
import json
import os
from pathlib import Path
import platform
import re
import secrets
import ssl
import stat
import subprocess
import sys
import tempfile
import time
import zipfile

ETC = Path("/etc/gfctl-v2")
TRUST = Path("/etc/gfctl-lab-trust")
MEDIA = Path("/mnt/gfctl-offline")
RUN = Path("/run/gfctl-lab")
BASE = Path("/var/lib/gfctl-lab-data")
CONSOLE = Path("/etc/gfctl-disposable.json")
MANIFEST = "installed-manifest.json"
WHEEL = "gfctl-2.0.0-py3-none-any.whl"
TLS = {"lab-tls.crt", "lab-tls.key"}
HEX = r"[0-9a-f]{64}"
D = "sha256:" + HEX
ID = r"[0-9a-f]{32}"
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
FPR = r"(?:[A-F0-9]{40}|[A-F0-9]{64})"
REPO = "localhost:5000/gfctl-disposable@"
ENV = {"PATH":"/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL":"C", "HOME":"/nonexistent",
       "DOCKER_CONFIG":"/etc/gfctl-v2/docker-cli"}
FIXED = {"format","host_id","vm_uuid","machine_id","run_id","instance","installation_id","volume_id","release",
         "image_digest","image_id","schema_sha256","volume_device","volume_inode","db_device","db_inode",
         "backup_manifest_sha256","scenario","files","signer","isolation","generation","volume_type"}

class Refused(ValueError):
    pass

def need(ok, reason):
    if not ok:
        raise Refused(reason)

def match(val, pattern):
    return type(val) is str and re.fullmatch(pattern, val) is not None

def pairs(rows):
    need(len(dict(rows)) == len(rows), "duplicate field")
    return dict(rows)

def trusted(p, *, directory=False, bounded=262144, private=False):
    for ancestor in reversed(p.parents):
        st=ancestor.lstat()
        need(stat.S_ISDIR(st.st_mode) and st.st_uid == 0 and not st.st_mode & 0o022, "untrusted parent")
    st=p.lstat()
    need(st.st_uid == 0 and not st.st_mode & (0o077 if private else 0o022), "untrusted owner or permissions")
    if directory:
        need(stat.S_ISDIR(st.st_mode), "ordinary directory required")
    else:
        need(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and 0 <= st.st_size <= bounded, "ordinary bounded file required")
    return st

def doc(p):
    trusted(p)
    obj=json.loads(p.read_bytes(), object_pairs_hook=pairs)
    need(type(obj) is dict, "malformed document")
    return obj

def execute(argv, timeout=30, check=True):
    proc=subprocess.run(argv, env=ENV, cwd="/", stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, check=False)
    if check:
        need(proc.returncode==0, "fixed local tool returned failure: "+Path(argv[0]).name)
    need(len(proc.stdout) <= 8*1024*1024 and len(proc.stderr)<=8*1024*1024, "oversize tool response")
    return proc

def dock(*argv, **kw):
    return execute(["/usr/bin/docker","--host","unix:///run/docker.sock","--config",str(ETC/"docker-cli"),*argv], **kw)

def djson(*argv):
    return json.loads(dock(*argv).stdout, object_pairs_hook=pairs)

def single(rows):
    need(type(rows) is list and len(rows)==1 and type(rows[0]) is dict,"unique object required")
    return rows[0]

def emit(p, data, mode=0o644):
    trusted(p.parent, directory=True)
    if p.exists() or p.is_symlink():
        trusted(p, bounded=4*1024*1024)
        if p.read_bytes()==data and stat.S_IMODE(p.stat().st_mode)==mode:
            return
    fd, tmp=tempfile.mkstemp(dir=p.parent,prefix=".pending-")
    try:
        with os.fdopen(fd,"wb") as stream:
            stream.write(data); os.fchmod(stream.fileno(),mode); stream.flush(); os.fsync(stream.fileno())
        os.replace(tmp,p)
        d=os.open(p.parent,os.O_DIRECTORY)
        try: os.fsync(d)
        finally: os.close(d)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)

def publish(p,d,mode=0o644):
    emit(p,(json.dumps(d,sort_keys=True,separators=(",",":"))+"\n").encode(),mode)

def verified_signature(status, pinned):
    ok=[l.split() for l in status.splitlines() if l.startswith("[GNUPG:] VALIDSIG ")]
    errors=("BADSIG","ERRSIG","EXPSIG","EXPKEYSIG","REVKEYSIG","KEYREVOKED","NO_PUBKEY","FAILURE")
    need(len(ok)==1 and len(ok[0])>=12 and ok[0][9] in {"8","9","10"}
         and (ok[0][-1]==pinned or ok[0][2]==pinned) and not any(
             l.startswith("[GNUPG:] "+e+" ") for e in errors for l in status.splitlines()),"untrusted lab publisher")

def validate(m,c):
    need(set(m)==FIXED and type(m["format"]) is int and m["format"]==1 and m["generation"]=="v2","invalid manifest/generation")
    need(m["volume_type"]=="preexisting-synthetic" and m["isolation"]=="internal-only-no-shares","unqualified mount or isolation")
    for k,p in {"machine_id":ID,"run_id":ID,"instance":ID,"vm_uuid":UUID,"installation_id":UUID,"volume_id":"vol-"+ID,
                "release":"[0-9a-f]{40}","image_id":D,"image_digest":D,"schema_sha256":HEX,"signer":FPR}.items():
        need(match(m[k],p),"bad "+k)
    need(m["host_id"] in {"lab-a","lab-b"} and m["scenario"] in {"new","disk-loss","planned-move"}, "inactive host/scenario")
    need((m["scenario"]=="new" and m["backup_manifest_sha256"] is None) or
         (m["scenario"]!="new" and match(m["backup_manifest_sha256"],HEX)),"missing or unexpected recovery provenance")
    for k in ("volume_device","volume_inode","db_device","db_inode"):
        need(type(m[k]) is int and m[k]>=(1 if k.endswith("inode") else 0),"invalid inode/device")
    need(m["volume_device"]==m["db_device"],"cross-device database")
    for k in ("installation_id","volume_id","instance","backup_manifest_sha256","signer"):
        need(k in c and c[k]==m[k],"console enrollment mismatch: "+k)
    need(c.get("kind")=="gfctl-disposable-vm" and c.get("host")==m["host_id"] and c.get("run")==m["run_id"]
         and c.get("uuid")==m["vm_uuid"] and c.get("block_external_egress") is True
         and c.get("independent_console") is True and c.get("delivery_sinks")=="loopback-only"
         and c.get("v1_disabled") is True and c.get("image_digest")==m["image_digest"]
         and c.get("qualified_guest")=={"distribution":"Ubuntu","version":"26.04","architecture":"amd64","qualification":"candidate-only"},
         "console identity or isolated qualification missing")
    files=m["files"]
    need(type(files) is dict and WHEEL in files and TLS.issubset(files) and 3<=len(files)<=36,"missing offline artifact")
    for name,val in files.items():
        need(name in TLS or match(name,r"[A-Za-z0-9_][A-Za-z0-9._+-]{0,135}\.whl"),"unexpected artifact")
        need(match(val,HEX),"artifact digest required")
    return m

def operator_keys(c):
    keys=c.get("operator_keys")
    need(type(keys) is dict and set(keys)=={"gfctl-operator","gfctl-viewer","gfctl-backup-operator","gfctl-restore-operator"}
         and len(set(keys.values()))==4 and all(match(k,r"ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAI[A-Za-z0-9+/]{42,43}=?") for k in keys.values()),
         "four distinct purpose-bound lab SSH keys required")
    return keys

def guest():
    need(sys.platform=="linux" and os.geteuid()==0 and platform.machine()=="x86_64", "root in confirmed amd64 guest only")
    need(platform.freedesktop_os_release().get("ID")=="ubuntu" and platform.freedesktop_os_release().get("VERSION_ID")=="26.04","unqualified guest release")
    execute(["/usr/bin/systemd-detect-virt","--vm","--quiet"])
    c=doc(CONSOLE)
    needle=c.get("signer")
    need(match(needle,FPR),"independently enrolled guest signer missing")
    mid=Path("/etc/machine-id").read_text().strip(); uid=Path("/sys/class/dmi/id/product_uuid").read_text().strip().lower()
    need(match(mid,ID) and uid==c.get("uuid"),"firmware identity mismatch")
    # Proved physical isolation (internal-only NIC/no host mounts) is independently bound by VM controller.
    # Do not treat this guest-side cross-check as independent network proof.
    for family in ("-4","-6"):
        routes=json.loads(execute(["/usr/sbin/ip","-j",family,"route","show","table","all"]).stdout)
        need(not any(x.get("dst")=="default" for x in routes), "default route present")
    mounts=Path("/proc/self/mountinfo").read_text().splitlines()
    need(not any(x.split(" - ",1)[1].split()[0] in {"vboxsf","9p","virtiofs","cifs","nfs","nfs4","fuse.sshfs"} for x in mounts), "shared mount present")
    media=[x for x in mounts if x.split()[4]==str(MEDIA)]
    need(len(media)==1 and "ro" in media[0].split()[5].split(",") and media[0].split(" - ",1)[1].split()[0] in {"iso9660","udf"}, "offline CD must be independently read-only")
    trusted(TRUST/"publisher.gpg", bounded=2**20)
    trusted(MEDIA/MANIFEST);trusted(MEDIA/(MANIFEST+".sig"))
    out=execute(["/usr/bin/gpgv","--homedir",str(TRUST),"--keyring",str(TRUST/"publisher.gpg"),"--status-fd","1",
                 str(MEDIA/(MANIFEST+".sig")),str(MEDIA/MANIFEST)])
    verified_signature(out.stdout.decode("utf-8"),needle)
    m=validate(doc(MEDIA/MANIFEST),c)
    need(m["machine_id"]==mid,"wrong machine")
    return m

def datadir(m):
    return BASE/m["run_id"]/"primary"

def volume_stamp(m):
    # The console and the signed manifest agree on the prefixed ID (validate).
    # GF3 startup accepts the 32 lowercase hex characters only, with optional LF.
    value=m.get("volume_id")
    need(match(value,"vol-"+ID),"invalid enrolled volume ID")
    return value[4:].encode("ascii")

def check_volume_marker(m, directory_fd):
    expected=volume_stamp(m)
    try:
        fd=os.open(".gfctl-volume-id",os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=directory_fd)
    except FileNotFoundError as e:
        raise Refused("prepared data volume has no identity marker; never auto-enroll") from e
    try:
        st=os.fstat(fd)
        need(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and st.st_uid==0
             and st.st_dev==m["volume_device"] and not st.st_mode & 0o022 and st.st_mode & 0o004
             and st.st_size in (32,33),"invalid data volume identity record")
        need(os.read(fd,34) in (expected,expected+b"\n"),"data volume identity differs from approved enrollment")
    finally: os.close(fd)

def enrolled_volume(m, *, install=False):
    # Never derive an expectation from the writable /data mount, even on restore.
    # An existing record (including an interrupted write) is checked, never repaired.
    p=ETC/"enrolled-volume"; payload=volume_stamp(m)+b"\n"
    if install and not p.exists() and not p.is_symlink():
        create_record(p,payload,0o444)
    st=trusted(p,bounded=33)
    need(st.st_mode & 0o004 and p.read_bytes()==payload,"independent volume enrollment missing or changed")
    return st

def volume(m):
    p=datadir(m)
    trusted(p.parent,directory=True)
    flags=os.O_RDONLY|os.O_NOFOLLOW
    df=os.open(p,flags|os.O_DIRECTORY)
    try:
        st=os.fstat(df)
        need(st.st_uid==1654 and not st.st_mode & 0o022 and (st.st_dev,st.st_ino)==(m["volume_device"],m["volume_inode"]),"foreign data volume")
        check_volume_marker(m,df)
        fd=os.open("SQLite.db",flags|os.O_NONBLOCK,dir_fd=df)
        try:
            s=os.fstat(fd)
            need(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and s.st_size>=100 and s.st_uid==1654 and not s.st_mode & 0o022
                 and (s.st_dev,s.st_ino)==(m["db_device"],m["db_inode"]), "foreign or missing database")
            need(os.read(fd,16)==b"SQLite format 3\x00","not SQLite")
        finally: os.close(fd)
    finally: os.close(df)
    return st,s

def name(m):
    return "gfctl-lab-"+m["run_id"]

OCI_MANIFEST = "application/vnd.oci.image.manifest.v1+json"
OCI_CONFIG = "application/vnd.oci.image.config.v1+json"
OCI_LAYERS = {"application/vnd.oci.image.layer.v1.tar","application/vnd.oci.image.layer.v1.tar+gzip"}
OCI_PLATFORM_FILE, OCI_CONFIG_FILE = "installed-oci-manifest.json", "installed-oci-config.json"
OCI_METADATA_LIMIT = 4*1024*1024

def raw_digest(data):
    return "sha256:"+hashlib.sha256(data).hexdigest()

def content_descriptor(d, types_, limit):
    need(type(d) is dict and type(d.get("mediaType")) is str and d["mediaType"] in types_ and match(d.get("digest"),D)
         and type(d.get("size")) is int and 0<d["size"]<=limit and "urls" not in d and "data" not in d,
         "incomplete local OCI descriptor")

def signed_image_source(m, platform_bytes, config_bytes):
    """Both raw JSON byte strings are transitively authorized by the unchanged signed host manifest."""
    need(all(type(b) is bytes and 0<len(b)<=OCI_METADATA_LIMIT for b in (platform_bytes,config_bytes))
         and raw_digest(platform_bytes)==m["image_digest"] and raw_digest(config_bytes)==m["image_id"]
         and m["image_digest"]!=m["image_id"],"OCI platform or configuration bytes differ from signed identities")
    manifest=json.loads(platform_bytes,object_pairs_hook=pairs);config=json.loads(config_bytes,object_pairs_hook=pairs)
    need(type(manifest) is dict and type(manifest.get("schemaVersion")) is int and manifest["schemaVersion"]==2 and manifest.get("mediaType")==OCI_MANIFEST
         and not manifest.get("subject") and not manifest.get("artifactType"),"not a single OCI image manifest")
    desc=manifest.get("config");content_descriptor(desc,{OCI_CONFIG},OCI_METADATA_LIMIT)
    need(desc["digest"]==m["image_id"] and desc["size"]==len(config_bytes),"platform does not address the signed config")
    layers=manifest.get("layers");need(type(layers) is list and 1<=len(layers)<=128,"missing or excessive image layers")
    for item in layers:content_descriptor(item,OCI_LAYERS,8<<30)
    need(type(config) is dict and config.get("os")=="linux" and config.get("architecture")=="amd64"
         and type(config.get("rootfs")) is dict and config["rootfs"].get("type")=="layers",
         "unknown configuration platform or root filesystem")
    diff=config["rootfs"].get("diff_ids");run=config.get("config")
    need(type(diff) is list and len(diff)==len(layers) and all(match(x,D) for x in diff),
         "incomplete signed root filesystem chain")
    need(type(run) is dict and type(run.get("Labels")) is dict
         and run["Labels"].get("org.opencontainers.image.revision")==m["release"],"configuration release mismatch")
    return {"platform_digest":m["image_digest"],"config_digest":m["image_id"],"manifest_size":len(platform_bytes),
            "rootfs_diff_ids":diff,"config":run}

def member_matches(d,source):
    content_descriptor(d,{OCI_MANIFEST},OCI_METADATA_LIMIT)
    need(d["digest"]==source["platform_digest"] and d["size"]==source["manifest_size"],
         "local descriptor differs from the signed Linux image")
    if "platform" in d:
        p=d["platform"]
        need(type(p) is dict and (p.get("os"),p.get("architecture"))==("linux","amd64")
             and p.get("variant") in (None,"","v1"),"local image descriptor is a different platform")

def local_image_identity(m,source,obj):
    """Two qualified store contracts, not an unrestricted choice between two digests."""
    ref=REPO+m["image_digest"];cfg=obj.get("Config");root=obj.get("RootFS");owned=obj.get("RepoDigests")
    need(type(owned) is list and owned.count(ref)==1 and (obj.get("Os"),obj.get("Architecture"))==("linux","amd64")
         and type(root) is dict and root.get("Type")=="layers" and root.get("Layers")==source["rootfs_diff_ids"],
         "daemon platform, canonical repository pin or full rootfs chain mismatch")
    need(type(cfg) is dict and cfg.get("Entrypoint")==["dotnet","WebApi.dll"] and not cfg.get("Cmd")
         and not cfg.get("Volumes") and not cfg.get("OnBuild"),"unexpected GF3 entrypoint or image side effects")
    # Docker may normalize null/absent collections to empty collections. Never normalize a wrong type.
    kinds={"Entrypoint":list,"Cmd":list,"Env":list,"User":str,"WorkingDir":str,"Volumes":dict,"OnBuild":list,
           "Labels":dict,"Healthcheck":dict,"Shell":list,"ExposedPorts":dict}
    for field,t in kinds.items():
        lhs,rhs=cfg.get(field),source["config"].get(field)
        need((lhs is None or type(lhs) is t) and (rhs is None or type(rhs) is t)
             and (lhs or None)==(rhs or None),"daemon startup configuration mismatch")
        if t is list:
            need(all(type(v) is str for v in (rhs or [])),"malformed startup configuration list")
    descriptor=obj.get("Descriptor")
    if descriptor is None:
        # Record only proven identity semantics; a missing API field cannot establish the daemon/store type.
        need(obj.get("Id")==source["config_digest"],"image ID is not the expected verified configuration")
        mode="config-id-match"
    else:
        # Descriptor-bearing store must return the actual signed single-platform target, never an index or tag.
        member_matches(descriptor,source)
        need(obj.get("Id")==source["platform_digest"],"descriptor store ID differs from its verified manifest")
        mode="descriptor-platform-id"
    chain=raw_digest(json.dumps(source["rootfs_diff_ids"],separators=(",",":")).encode("ascii"))
    return {"platform_digest":source["platform_digest"],"config_digest":source["config_digest"],
            "manifest_size":source["manifest_size"],"rootfs_chain_sha256":chain,
            "runtime_image_id":obj["Id"],"id_semantics":mode}

RELEASE_SET = "r4-release-set.json"
SLOT_FIELDS = {"release","image_digest","image_id","schema_sha256","catalog_sha256","ci_run_id","ci_proof_sha256","rollback_compatible"}
BIND_FIELDS = ("host_id","vm_uuid","machine_id","run_id","instance","installation_id","volume_id")

def release_set(base):
    """Two independent pins: immutable publisher signature and the console-enrolled payload hash."""
    need(base["host_id"]=="lab-a" and base["scenario"]=="new","no release execution on recovery roles")
    p=MEDIA/RELEASE_SET; sig=MEDIA/(RELEASE_SET+".sig")
    trusted(p);trusted(sig)
    c=doc(CONSOLE);checksum=hashlib.sha256(p.read_bytes()).hexdigest()
    need(c.get("r4_release_set_sha256")==checksum,"release set not independently enrolled")
    out=execute(["/usr/bin/gpgv","--homedir",str(TRUST),"--keyring",str(TRUST/"publisher.gpg"),"--status-fd","1",str(sig),str(p)])
    verified_signature(out.stdout.decode(),base["signer"])
    d=doc(p)
    need(set(d)=={"format","binding","slots"} and d["format"]=="gfctl-release-set/1"
         and d["binding"]=={k:base[k] for k in BIND_FIELDS},"release set belongs to another enrollment")
    slots=d["slots"]
    need(type(slots) is list and 1<=len(slots)<=16,"an ordered reviewed baseline is required")
    seen=set()
    for s in slots:
        need(type(s) is dict and set(s)==SLOT_FIELDS and match(s["release"],r"[0-9a-f]{40}")
             and match(s["image_digest"],D) and match(s["image_id"],D) and match(s["schema_sha256"],HEX)
             and match(s["catalog_sha256"],HEX) and match(s["ci_proof_sha256"],HEX) and type(s["ci_run_id"]) is int and s["ci_run_id"]>0
             and type(s["rollback_compatible"]) is bool and s["release"] not in seen,"invalid or duplicate signed release")
        seen.add(s["release"])
    need(all(slots[0][k]==base[k] for k in ("release","image_digest","image_id","schema_sha256")),
         "release chain does not start at the independent bootstrap baseline")
    return checksum,slots

def release_manifest(base,slot):
    if slot["release"]==base["release"]:return base
    return {**base,**{k:slot[k] for k in ("release","image_id","image_digest","schema_sha256")},"_r4_slot":slot["release"]}

def active_manifest(base):
    p=ETC/"release-active.json"
    if not p.exists() and not p.is_symlink():return base
    a=doc(p);checksum,slots=release_set(base)
    need(set(a)=={"set_sha256","release"} and checksum==a["set_sha256"],"stale active release identity")
    chosen=[s for s in slots if s["release"]==a["release"]]
    need(len(chosen)==1,"active release absent from signed chain")
    return release_manifest(base,chosen[0])

def release_media(m):
    if "_r4_slot" not in m:return MEDIA
    need(m["_r4_slot"]==m["release"] and match(m["release"],r"[0-9a-f]{40}"),"invalid release directory")
    folder=MEDIA/"r4-releases"/m["release"]; trusted(folder,directory=True)
    return folder

def image(m):
    # Read-only ISO membership/root-protected paths are already checked at each guest() admission.
    # No registry, image save, daemon import, resolver, caller-supplied path, or Docker mutation.
    members=[]
    for name_ in (OCI_PLATFORM_FILE,OCI_CONFIG_FILE):
        p=release_media(m)/name_;trusted(p,bounded=OCI_METADATA_LIMIT);members.append(p.read_bytes())
    source=signed_image_source(m,*members)
    pinned=local_image_identity(m,source,single(djson("image","inspect",REPO+m["image_digest"])))
    if pinned["id_semantics"]=="config-id-match":
        # A second positive lookup, by the authorized configuration itself (never by tag),
        # must independently resolve the same complete repository/config/ordered layer identity.
        by_config=local_image_identity(m,source,single(djson("image","inspect",source["config_digest"])))
        need(by_config==pinned,"configuration lookup disagrees with canonical repository lookup")
    return pinned

def receipt_image(identity):
    return {k:identity[k] for k in ("platform_digest","config_digest","runtime_image_id","id_semantics","rootfs_chain_sha256")}


def verified_container_image(m,row,identity):
    need(type(row) is dict and type(row.get("Config")) is dict and type(identity) is dict,
         "invalid local container image identity")
    need(identity["platform_digest"]==m["image_digest"] and identity["config_digest"]==m["image_id"]
         and row.get("Image")==identity["runtime_image_id"] and row.get("Config",{}).get("Image")==REPO+m["image_digest"],
         "container image differs from the locally qualified immutable import")
    manifest=row.get("ImageManifestDescriptor")
    if identity["id_semantics"]=="descriptor-platform-id":
        need(manifest is not None,"container lacks its platform-specific manifest descriptor")
        member_matches(manifest,identity)
    else:
        need(identity["id_semantics"]=="config-id-match","unknown image store identity")
        if manifest is not None:member_matches(manifest,identity)

def container_record(m,rid,identity):
    need(match(rid,HEX),"invalid independently observed container ID")
    return {"format":3,"container_id":rid,"run_id":m["run_id"],"installation_id":m["installation_id"],
            **identity}

def labels(m):
    return {"gfctl.host":m["host_id"],"gfctl.owner":m["run_id"],"gfctl.volume":m["volume_id"],"gfctl.install":m["installation_id"]}

def app_binds(m):
    return [(str(datadir(m)),"/data",False),
            (str(ETC/"enrolled-generation"),"/run/gfctl/enrolled-generation",True),
            (str(ETC/"enrolled-volume"),"/run/gfctl/enrolled-volume",True)]

def check_compose_binds(m, mounts):
    expected=app_binds(m)
    need(type(mounts) is list and len(mounts)==len(expected),"unexpected Compose bind count")
    observed=[]
    for mount in mounts:
        need(type(mount) is dict and mount.get("type")=="bind","unexpected Compose mount")
        options=mount.get("bind",{})
        need(type(options) is dict and options.get("create_host_path") is False
             and set(options)<={"create_host_path","propagation"} and options.get("propagation")=="rprivate","unexpected Compose bind options")
        ro=mount.get("read_only",False)
        need(type(ro) is bool,"invalid Compose bind mode")
        observed.append((mount.get("source"),mount.get("target"),ro))
    need(all(observed.count(item)==1 for item in expected),"unexpected Compose bind source, destination or mode")

def compose_plugin_version():
    return dock("compose","version","--short").stdout.decode("ascii").strip()

def checked_bind_projection(m,raw,effective,version=compose_plugin_version):
    """2.40.3 omits the explicit false when formatting config. Never authorize a missing *input* flag.
    Only the three approved binds on an independently measured, existing disk qualify;
    the actual stopped container's full private mount set is checked again after create.
    """
    check_compose_binds(m,raw)
    need(type(effective) is list and len(effective)==len(raw),"unexpected Compose bind count")
    normalized=[];omitted=False
    for mount in effective:
        need(type(mount) is dict and type(mount.get("bind")) is dict,"unexpected Compose bind options")
        opt=mount["bind"]
        need(set(opt)<={"propagation","create_host_path"},"unexpected Compose bind options")
        if "create_host_path" not in opt:
            omitted=True
            opt={**opt,"create_host_path":False}
        normalized.append({**mount,"bind":opt})
    if omitted:
        need(version() in {"2.40.3","v2.40.3","2.40.3+ds1","2.40.3+ds1-0ubuntu1"},
             "unknown Compose bind normalization")
    check_compose_binds(m,normalized)

def bind_anchors(m):
    directory,database=volume(m)
    gen=ETC/"enrolled-generation";gs=trusted(gen,bounded=3)
    need(gs.st_mode & 0o004 and gen.read_bytes()==b"v2\n","independent generation record changed")
    vs=enrolled_volume(m)
    return tuple((s.st_dev,s.st_ino,stat.S_IFMT(s.st_mode),s.st_uid) for s in (directory,database,gs,vs))

LAB_CIDR = "172.30.246.0/28"
LAB_GATEWAY = "172.30.246.1"
LAB_APP_IP = "172.30.246.2"
LAB_APP_PORT = 8080

def compose(m, key):
    need(match(key,r"[0-9a-f]{96}"),"invalid guest-only runtime key")
    name_=name(m)
    def bind(src,dst,readonly):
        return {"type":"bind","source":str(src),"target":dst,"read_only":readonly,"bind":{"create_host_path":False,"propagation":"rprivate"}}
    return {"name":name_,"services":{"app":{"image":REPO+m["image_digest"],"pull_policy":"never","restart":"no",
        "container_name":name_+"-app","entrypoint":["dotnet","WebApi.dll"],"command":[],"working_dir":"/app","user":"1654:1654",
        "read_only":True,"privileged":False,"cap_drop":["ALL"],"security_opt":["no-new-privileges:true"],"pids_limit":192,
        "tmpfs":["/tmp:rw,noexec,nosuid,nodev,size=48m"],"mem_limit":"1g","logging":{"driver":"local","options":{"max-size":"5m","max-file":"2"}},
        "networks":{"sealed":{"ipv4_address":LAB_APP_IP}},"volumes":[bind(*fields) for fields in app_binds(m)],"labels":labels(m),
        "environment":{"ASPNETCORE_ENVIRONMENT":"Production","DOTNET_ENVIRONMENT":"Production","ASPNETCORE_URLS":"http://+:8080",
         "ConnectionStrings__Default":"Data Source=/data/SQLite.db","DatabaseStartup__Generation":"v2",
         "DatabaseStartup__RequireExistingDatabase":"true","DatabaseStartup__BackupBeforeMigrate":"true","DatabaseStartup__ExpectedSchemaSha256":m["schema_sha256"],
         "GF3_TRUSTED_PROXY_CIDR":LAB_CIDR,"AllowedHosts":"localhost;127.0.0.1","Jwt__SigningKey":key,"Push__Enabled":"false",
         "Smtp__Host":"127.0.0.1","Smtp__Port":"2525","Smtp__UserName":"","Smtp__Password":"","AdminTools__Enabled":"false"}}},
        "networks":{"sealed":{"name":name_+"-sealed","driver":"bridge","internal":True,"ipam":{"driver":"default","config":[{"subnet":LAB_CIDR,"gateway":LAB_GATEWAY}]},"labels":labels(m)}}}

def compose_argv(m,*args):
    return ["compose","--project-name",name(m),"--project-directory",str(ETC),"--env-file","/dev/null",
            "--file",str(ETC/"installed-compose.json"),*args]

def c_id(m,identity=None):
    identity=image(m) if identity is None else identity
    d=doc(ETC/"installed-container.json")
    need(d==container_record(m,d.get("container_id"),identity),"unexpected container or runtime-image enrollment")
    return d["container_id"]

def validate_net(m,n):
    need(type(n) is dict and type(n.get("Labels")) is dict and (n.get("Containers") is None or type(n["Containers"]) is dict),"invalid network inspection shape")
    need(n.get("Name")==name(m)+"-sealed" and n.get("Driver")=="bridge" and n.get("Internal") is True
         and not n.get("Ingress") and not n.get("Attachable") and n.get("Scope")=="local"
         and all((n.get("Labels") or {}).get(k)==v for k,v in labels(m).items()),"unexpected Docker network")
    ipam=n.get("IPAM")
    fixed={"Subnet":LAB_CIDR,"Gateway":LAB_GATEWAY}
    # Engine API 1.52 explicitly serializes the zero optional IPRange as an empty string.
    # An extra route, aux address, nonempty pool or non-default driver option is never equivalent.
    config=ipam.get("Config") if type(ipam) is dict else None
    ordinary=config==[fixed]
    measured_152=(config==[{**fixed,"IPRange":""}] and n.get("EnableIPv4") is True
                  and n.get("EnableIPv6") is False and n.get("Options")=={} and "Options" in ipam and ipam["Options"] is None)
    need(type(ipam) is dict and set(ipam)<={"Driver","Options","Config"} and ipam.get("Driver")=="default"
         and ipam.get("Options") in (None,{}) and (ordinary or measured_152) and n.get("Options") in (None,{})
         and n.get("EnableIPv4",True) is True and n.get("EnableIPv6",False) is False,
         "private proxy CIDR differs from the real sealed Docker network")
    need(match(n.get("Id"),HEX),"invalid network ID")
    return n

def check_compose_endpoint(service):
    need(type(service) is dict and service.get("ports") in (None,[]) and not service.get("network_mode")
         and service.get("networks")=={"sealed":{"ipv4_address":LAB_APP_IP}},
         "unexpected Compose private endpoint or published host port")

def check_endpoint(m,row,net):
    # The internal bridge deliberately has no NAT/port publisher. Compare the configured
    # address and, whenever running, both independent live Docker inspection surfaces.
    # A mere private address or a non-running container is never proof of live reachability.
    rid=row["Id"];owned=name(m)+"-sealed";state=row["State"];ns=row["NetworkSettings"];end=ns["Networks"][owned]
    need("PortBindings" in row["HostConfig"] and row["HostConfig"]["PortBindings"] in ({},None)
         and "Ports" in ns and (ns["Ports"] in ({},None) or type(ns["Ports"]) is dict and all(
             re.fullmatch(r"[1-9][0-9]{0,4}/(?:tcp|udp)",k) and v is None for k,v in ns["Ports"].items())),
         "published host or container ports refused")
    static=end.get("IPAMConfig")
    need(type(static) is dict and static.get("IPv4Address")==LAB_APP_IP and not static.get("IPv6Address")
         and not static.get("LinkLocalIPs") and not end.get("GlobalIPv6Address")
         and end.get("Gateway") in (None,"",LAB_GATEWAY),"wrong private endpoint configuration")
    points=net.get("Containers") or {}
    need(set(points)<={rid},"unrelated network endpoint")
    connected=end.get("NetworkID"); live=end.get("IPAddress"); eid=end.get("EndpointID")
    # Independent by-ID and by-name observations of API 1.52: reservation on create,
    # actual peer only while running, then cleared assignment with retained network ID.
    observed_152=net.get("IPAM",{}).get("Config")==[{"Subnet":LAB_CIDR,"Gateway":LAB_GATEWAY,"IPRange":""}]
    if observed_152:
        need(static=={"IPv4Address":LAB_APP_IP,"IPv6Address":""} and end.get("Gateway")==""
             and end.get("IPv6Gateway","")=="" and end.get("GlobalIPv6Address","")=="",
             "wrong private endpoint configuration")
        if state["Status"]=="created":
            need(connected=="" and live==LAB_APP_IP and eid=="","stopped container retains a live or foreign endpoint")
        elif state["Status"]=="exited":
            need(connected==net["Id"] and live=="" and eid=="","stopped container retains a live or foreign endpoint")
    if state["Status"]=="running":
        peer=points.get(rid)
        need(state.get("Running") is True and type(peer) is dict and connected==net["Id"]
             and live==LAB_APP_IP and end.get("IPPrefixLen")==28 and match(eid,HEX)
             and peer.get("EndpointID")==eid and peer.get("IPv4Address")==LAB_APP_IP+"/28"
             and not peer.get("IPv6Address"),"live private app endpoint disagrees with bridge inspection")
    else:
        need(state["Status"] in {"created","exited"} and state.get("Running") is False
             and connected in (None,"",net["Id"]) and live in (None,"",LAB_APP_IP)
             and end.get("Gateway") in (None,"") and type(end.get("IPPrefixLen")) is int and end["IPPrefixLen"]==0
             and end.get("IPv6Gateway") in (None,"") and type(end.get("GlobalIPv6PrefixLen",0)) is int
             and end.get("GlobalIPv6PrefixLen",0)==0 and eid in (None,"") and not points,
             "stopped container retains a live or foreign endpoint")

def validate_runtime(m,row,net,exact=None,*,identity):
    """Check actual Docker admission AND execution properties, never labels alone."""
    verified_container_image(m,row,identity)
    need(type(net) is dict and all(type(row.get(k)) is dict for k in ("Config","HostConfig","State","NetworkSettings"))
         and type(row.get("Mounts")) is list and all(type(x) is dict for x in row["Mounts"]),
         "invalid local container inspection shape")
    cfg=row["Config"]; host=row["HostConfig"]; state=row["State"]; rid=row["Id"]
    need(type(cfg.get("Labels")) is dict and type(cfg.get("Env")) is list and all(type(v) is str for v in cfg["Env"])
         and type(host.get("RestartPolicy")) is dict and type(host.get("SecurityOpt")) is list
         and all(type(x) is str for x in host["SecurityOpt"]) and type(host.get("CapDrop")) is list
         and type(row["NetworkSettings"].get("Networks")) is dict
         and all(type(x) is dict for x in row["NetworkSettings"]["Networks"].values())
         and ("Health" not in state or type(state["Health"]) is dict), "malformed container execution or health facts")
    need(match(rid,HEX) and (exact is None or rid==exact) and row["Name"]=="/"+name(m)+"-app"
         and row["Path"]=="dotnet" and row["Args"]==["WebApi.dll"] and cfg["User"]=="1654:1654"
         and cfg["WorkingDir"]=="/app","wrong container executable or identity")
    need(all(cfg["Labels"].get(k)==v for k,v in labels(m).items()),"wrong container enrollment")
    mode=host["NetworkMode"]; owned=name(m)+"-sealed"
    need(mode==owned and set(row["NetworkSettings"]["Networks"])=={owned} and host["ReadonlyRootfs"] is True
         and host["Privileged"] is False
         and host["RestartPolicy"]["Name"]=="no" and not host.get("PublishAllPorts") and not host.get("VolumesFrom")
         and not host.get("ExtraHosts") and not host.get("CapAdd") and set(host["CapDrop"])=={"ALL"}
         and not host.get("Devices") and not host.get("DeviceRequests") and not host.get("GroupAdd")
         and not host.get("PidMode") and host.get("IpcMode") in {"private","",None} and not host.get("UTSMode")
         and set(x.replace("=",":") for x in host["SecurityOpt"])=={"no-new-privileges:true"}
         and set(host["Tmpfs"])=={"/tmp"} and not host.get("Binds"), "custom mounts, permissions, routing, or namespaces refused")
    actual=[]
    for x in row["Mounts"]:
        if x["Type"]=="tmpfs" and x["Destination"]=="/tmp": continue
        need(x["Type"]=="bind" and x.get("Propagation")=="rprivate","unexpected non-private mount")
        need(type(x.get("RW")) is bool,"invalid runtime bind mode")
        actual.append((x["Source"],x["Destination"],x["RW"]))
    expected=[(src,dst,not ro) for src,dst,ro in app_binds(m)]
    need(len(actual)==len(expected) and all(actual.count(item)==1 for item in expected),"unexpected binds")
    check_endpoint(m,row,net)
    need(state["Status"] in {"running","created","exited"} and not state.get("Restarting") and not state.get("Dead"),"unknown container state")
    envlist=[k.split("=",1) for k in cfg.get("Env") or []]
    need(all(len(x)==2 for x in envlist) and len({k.casefold() for k,v in envlist})==len(envlist),"ambiguous image environment")
    env=dict(envlist)
    expected=compose(m,env.get("Jwt__SigningKey",""))["services"]["app"]["environment"]
    harmless={"PATH","APP_UID","ASPNETCORE_HTTP_PORTS","DOTNET_RUNNING_IN_CONTAINER","DOTNET_VERSION","ASPNET_VERSION",
              "DOTNET_SYSTEM_GLOBALIZATION_INVARIANT","LANG","LC_ALL","TZ","HOME","HOSTNAME"}
    need(set(env)<=set(expected)|harmless and all(env.get(k)==v for k,v in expected.items()),"changed app configuration")
    return row

def observed_row(m, exact=None, *, identity=None):
    identity=image(m) if identity is None else identity
    row=single(djson("container","inspect",name(m)+"-app"))
    net=validate_net(m,single(djson("network","inspect",name(m)+"-sealed")))
    return validate_runtime(m,row,net,exact,identity=identity)

def health_evidence(secure):
    """Separate verified HTTP/TLS transport from GF3's exact JSON and database outcome."""
    conn=None; transport=False
    try:
        if secure:
            ctx=ssl.create_default_context(cafile=str(ETC/"lab-tls.crt"))
            conn=http.client.HTTPSConnection("127.0.0.1",18443,timeout=1,context=ctx)
        else:
            conn=http.client.HTTPConnection(LAB_APP_IP,LAB_APP_PORT,timeout=1)
        conn.request("GET","/api/health",headers={"Host":"localhost","Connection":"close"})
        res=conn.getresponse();transport=True
        body=res.read(4097)
        if len(body)<=4096 and res.getheader("Content-Type","").split(";",1)[0].strip().lower()=="application/json":
            obj=json.loads(body,object_pairs_hook=pairs)
            if type(obj) is dict and set(obj)=={"status","canConnect"} and type(obj["canConnect"]) is bool:
                good=(obj["status"],obj["canConnect"])==("ok",True) and res.status==200
                bad=(obj["status"],obj["canConnect"])==("unavailable",False) and res.status==503
                if good or bad:return {"reachable":True,"healthy":good,"database":obj["canConnect"]}
    except (OSError,http.client.HTTPException,ValueError):
        pass
    finally:
        if conn:conn.close()
    return {"reachable":transport,"healthy":False,"database":None}

def local_health(secure):
    """Existing release/readiness gate remains exact, including the response body and DB."""
    return health_evidence(secure)["healthy"]


GUARD_FEEDS = ("spamhaus-v4","spamhaus-v6","blocklist-strongips")
GUARD_TOTALS = ("blocked","allowed","auto","manual","events","malformed","auto_bans")
GUARD_WINDOW = 16
GUARD_RANGE = 24 * 60 * 60

def guard_number(v):
    return v if type(v) is int and 0<=v<=10**9 else None

def guard_error(raw, *, feed=False):
    """Classify known producers without emitting any original text, keys, addresses or paths."""
    if raw is None:return None
    if type(raw) is not str:return "unclassified"
    if feed:
        if raw=="invalid cache":return "invalid-cache"
        if raw.startswith("feed refresh failed ("): return "feed-refresh-failed"
        return "unclassified"
    for prefix,label in (("Nginx command","nginx-command"),("Nginx did not start new workers","nginx-reload"),
            ("Docker CLI unavailable","docker-unavailable"),("Deployment guard could not acquire","lock-contended")):
        if raw.startswith(prefix):return label
    return "guard-error"

def guard_line(line, boot, now, mono_ns):
    """Return one bounded summary. Never emit native cursor, invocation/run ID or journal text."""
    row=json.loads(line,object_pairs_hook=pairs)
    need(type(row) is dict and row.get("_BOOT_ID")==boot.replace("-",""),"journal boot does not match")
    timestamp=row.get("__REALTIME_TIMESTAMP");mono=row.get("__MONOTONIC_TIMESTAMP");message=row.get("MESSAGE")
    need(match(timestamp,r"[0-9]{1,19}") and match(mono,r"[0-9]{1,19}")
         and type(message) is str and 0<len(message)<=4096,"invalid Guard journal row")
    t,us=int(timestamp)/1e6,int(mono)
    need(0<t<=now+1 and 0<us<=mono_ns//1000 and (mono_ns//1000-us)<=GUARD_RANGE*1000000,
         "Guard journal timestamp out of bounds")
    event={"at":t,"monotonic_usec":us,"outcome":"failed","error":None,"reloaded":None}
    if message.startswith("GF3 guard: "):
        event["error"]=guard_error(message[len("GF3 guard: "):])
        return event,None,None
    d=json.loads(message,object_pairs_hook=pairs)
    need(type(d) is dict,"Guard message is not a summary")
    if set(d)=={"status"} and d["status"]=="another guard run holds the lock":
        event.update(outcome="skipped",error="lock-contended")
        return event,None,None
    need(d.get("outcome")=="completed" and "last_error" in d and match(d.get("last_run_id"),ID)
         and type(d.get("reloaded")) is bool,"not a real completed Guard record")
    event["error"]=guard_error(d["last_error"])
    if event["error"]:return event,None,d["last_run_id"]
    event.update(outcome="completed",reloaded=d["reloaded"])
    totals={k:guard_number(d.get(k)) for k in GUARD_TOTALS}
    feeds={}
    if type(d.get("sources")) is dict:
        for ident in GUARD_FEEDS:
            s=d["sources"].get(ident)
            if (type(s) is dict and {"age_seconds","active","stale","last_error"}<=set(s) and
                type(s["stale"]) is bool and guard_number(s["active"]) is not None and
                (s["age_seconds"] is None or guard_number(s["age_seconds"]) is not None)):
                feeds[ident]={"age_seconds":s["age_seconds"],"active":s["active"],"stale":s["stale"],
                              "error":guard_error(s["last_error"],feed=True)}
    return event,{"totals":totals,"feeds":feeds},d["last_run_id"]

def guard_completion(boot, binding=None):
    """Current-boot root-owned journal receipt, including failures and explicit skips.
    Timer triggers, flock exit 0 and ExecCondition skips without Guard output are not completions.
    """
    binding={} if binding is None else {k:binding[k] for k in ("host_id","run_id","instance","machine_id")}
    now=time.time();mono=time.monotonic_ns();path=RUN/"guard-monitor.json"
    try:
        old=doc(path)
        if (old.get("format")==2 and old.get("boot")==boot and old.get("binding")==binding
            and type(old.get("observed_monotonic_ns")) is int and 0<=mono-old["observed_monotonic_ns"]<=10_000_000_000):
            return old
    except (OSError,ValueError,TypeError):
        pass
    out={"format":2,"boot":boot,"binding":binding,"checked_at":now,"observed_monotonic_ns":mono,
         "journal":"unavailable","history":[],"summary":None}
    try:
        argv=["/usr/bin/journalctl","--system","--boot","--no-pager","--since=-1day","--reverse",
            "--lines=32","--output=json","--output-fields=MESSAGE,__REALTIME_TIMESTAMP,__MONOTONIC_TIMESTAMP,_BOOT_ID",
            r'--grep=("outcome": *"completed"|^GF3 guard: |^\{"status": "another guard run holds the lock"\}$)',
            "_SYSTEMD_UNIT=gf3-guard.service","_TRANSPORT=stdout","_UID=0"]
        p=execute(argv,timeout=2,check=False)
        if p.returncode==0 and len(p.stdout)<=131072:
            out["journal"]="available"; seen=set(); event_keys=set(); collected=[]
            for line in p.stdout.splitlines()[:32]:
                try:
                    event,summary,rid=guard_line(line,boot,now,mono)
                except (ValueError,KeyError,TypeError,RecursionError):
                    continue
                key=(event["monotonic_usec"],event["outcome"])
                if key in event_keys or (rid is not None and rid in seen):continue
                event_keys.add(key)
                if rid is not None:seen.add(rid)
                collected.append((event,summary))
            collected.sort(key=lambda i:i[0]["monotonic_usec"],reverse=True)
            out["history"]=[e for e,_ in collected[:GUARD_WINDOW]]
            completed=next(((e,s) for e,s in collected if e["outcome"]=="completed"),None)
            if completed is not None:
                e,s=completed
                out.update(completed_at=e["at"],reloaded=e["reloaded"],summary={"event":e,**s})
    except (OSError,ValueError,TypeError,subprocess.SubprocessError):
        pass
    publish(path,out)
    return out



def container_usage(proc, cid):
    """Only this enrolled container's cgroup-v2 counters; do not aggregate host/user processes."""
    def read_small(path):
        with path.open("rb") as f: data=f.read(4097)
        if len(data)>4096:raise ValueError("oversized cgroup counter")
        return data.decode("ascii").strip()
    if not match(cid,HEX):return None
    try:
        # systemd and cgroupfs Docker layouts, no arbitrary path from /proc.
        layouts=("/system.slice/docker-"+cid+".scope","/docker/"+cid)
        entry=read_small(proc/"cgroup")
        if entry not in ("0::"+p for p in layouts):return None
        dir=Path("/sys/fs/cgroup")/entry[4:]
        cpu=[v for line in read_small(dir/"cpu.stat").splitlines() if len(parts:=line.split())==2
             for k,v in [parts] if k=="usage_usec" and v.isdecimal()]
        memory=read_small(dir/"memory.current")
        if len(cpu)!=1 or not memory.isdecimal():return None
        usec,ram=int(cpu[0]),int(memory)
        if max(usec,ram)>2**53:return None
        return {"cpu_usec":usec,"memory_bytes":ram}
    except (OSError,ValueError):return None


def observations(m):
    st,db=volume(m)
    identity=image(m);row=observed_row(m,c_id(m,identity),identity=identity)
    s=row["State"]; cid=row["Id"]; running=s["Status"]=="running"
    need(type(s.get("Running")) is bool and (s["Running"] is running) and not s.get("Paused"),
         "contradictory actual Docker running state")
    private=health_evidence(False);proxy=health_evidence(True)
    private_ok,proxy_ok=private["healthy"],proxy["healthy"]
    boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    common={k:m[k] for k in ("host_id","run_id","instance","machine_id")}
    common.update(format=2,boot_id=boot)
    now=time.monotonic_ns
    if not running:
        need(not private_ok and not proxy_ok,"stopped unit still serves traffic")
    app={"state":"running" if running else "stopped","container_id":cid,**receipt_image(identity),"started_at":s["StartedAt"],
         "healthy":running and s.get("Health",{}).get("Status")=="healthy" and private_ok,
         "restart_policy":row["HostConfig"]["RestartPolicy"]["Name"]}
    evidence={**common,"observed_monotonic_ns":now(),"app":app,"proxy_healthy":proxy_ok,
              "https_reachable":proxy["reachable"],"gf3_database":private["database"]}
    if type(row.get("RestartCount")) is int and row["RestartCount"]>=0:
        app["restart_count"]=row["RestartCount"]
    vp=RUN/"installed-volume.json"
    if running:
        pid=s.get("Pid"); need(type(pid) is int and pid>1,"container host PID missing")
        proc=Path("/proc")/str(pid)
        need((proc/"cmdline").read_bytes().split(b"\0")[:2]==[b"dotnet",b"WebApi.dll"],"PID no longer owns GF3")
        ticks=int((proc/"stat").read_text().rsplit(")",1)[1].split()[19])
        usage=container_usage(proc,cid)
        if usage is not None:evidence["container_usage"]=usage
        outside=enrolled_volume(m)
        inside=(proc/"root/run/gfctl/enrolled-volume").stat()
        need((outside.st_dev,outside.st_ino)==(inside.st_dev,inside.st_ino),"container volume enrollment mount mismatch")
        child=(proc/"root"/"data").stat()
        need((child.st_dev,child.st_ino)==(st.st_dev,st.st_ino),"container namespace mount mismatch")
        childdb=(proc/"root"/"data"/"SQLite.db").stat()
        need((childdb.st_dev,childdb.st_ino)==(db.st_dev,db.st_ino),"container database mismatch")
        publish(vp,{**common,"observed_monotonic_ns":now(),"volume":"primary","path":str(datadir(m)),"db":"SQLite.db",
                "mount_device":st.st_dev,"mount_inode":st.st_ino,"db_device":db.st_dev,"db_inode":db.st_ino,
                "container_id":cid,**receipt_image(identity),"image_digest":identity["platform_digest"],"release":m["release"],"pid":pid,"pid_start_ticks":ticks})
    elif vp.exists():
        trusted(vp);vp.unlink()
    publish(RUN/"observation.json",evidence)
    return evidence

def core_wheel(p):
    with zipfile.ZipFile(p) as wheel:
        entries=wheel.infolist()
        need(len(entries)<=2000 and len({e.filename for e in entries})==len(entries)
             and sum(e.file_size for e in entries)<48*1024*1024,"unqualified gfctl wheel contents")
        for e in entries:
            parts=e.filename.split("/")
            need(parts[0] in {"gfctl","gfctl-2.0.0.dist-info"} and len(parts)>=2 and all(z not in {"",".",".."} for z in parts)
                 and "\\" not in e.filename and not stat.S_ISLNK(e.external_attr>>16) and not e.filename.endswith(".pth"),
                 "unqualified paths or startup hooks in gfctl wheel")
        need(wheel.testzip() is None,"damaged gfctl wheel")
        meta=json.loads(wheel.read("gfctl/package-info.json"),object_pairs_hook=pairs)
        need(meta.get("distribution")=="gfctl" and meta.get("package_version")=="2.0.0" and meta.get("origin")=="gfctl-reviewed-tools"
             and meta.get("protocol_min")==1 and meta.get("protocol_max")==2 and meta.get("journal_write")==2 and meta.get("journal_read")==[1,2],
             "unknown gfctl protocol, provenance, or journal")
        for f in ("gfctl/__main__.py","gfctl/cli/__init__.py","gfctl/adapters/linux_lab.py","gfctl/core/engine.py"):
            need(f in wheel.namelist(),"missing reviewed runtime modules")

def manifest_artifacts(m):
    # The bootstrapped external signer attests the code; also constrain the wheel set to our reviewed lock.
    lock=Path(__file__).with_name("tui.lock")
    trusted(lock)
    known=set()
    for ln in lock.read_text().splitlines():
        if ln and not ln.startswith("#"):
            x=re.fullmatch(r"([a-zA-Z0-9_-]+)==([a-zA-Z0-9.]+) --hash=sha256:([a-f0-9]{64})",ln)
            need(x is not None,"invalid reviewed wheel pin")
            normalized=x[1].lower().replace("-","_")+"-"+x[2]+"-py3-none-any.whl"
            matched=[n for n in m["files"] if n.lower() in {normalized, normalized.replace("-py3-none-any.whl","-py2.py3-none-any.whl")}]
            need(len(matched)==1 and m["files"][matched[0]]==x[3],"missing or different locked dependency")
            known.add(matched[0])
    need(set(m["files"])==known|TLS|{WHEEL},"unknown offline artifacts")
    for n,h in m["files"].items():
        p=MEDIA/n
        trusted(p,bounded=48*1024*1024)
        with p.open("rb") as stream:
            need(hashlib.file_digest(stream,"sha256").hexdigest()==h,"offline artifact hash mismatch")
    core_wheel(MEDIA/WHEEL)
    return sorted(known|{WHEEL})

def dirs_checked(p,mode):
    if not p.exists() and not p.is_symlink():
        trusted(p.parent,directory=True);p.mkdir(mode=mode)
    st=trusted(p,directory=True)
    need(stat.S_IMODE(st.st_mode)==mode,"private directory has unexpected mode")

def sealed(m):
    snap=doc(ETC/"installed-enrollment.json")
    need((snap==m and not os.path.lexists(ETC/"release-active.json")) or (snap==doc(MEDIA/MANIFEST) and active_manifest(snap)==m), "candidate differs from enrolled release")
    enrolled_volume(m)
    trusted(ETC/"enrolled-generation")
    need((ETC/"enrolled-generation").read_bytes()==b"v2\n","missing independent generation")
    token=ETC/"runtime.key";trusted(token,private=True)
    cfg=ETC/"installed-compose.json";trusted(cfg,private=True)
    need(doc(cfg)==compose(m,token.read_text().strip()),"unapproved Compose changes")
    return snap

def docker_local():
    # Never activate a stopped daemon by touching its systemd socket.
    execute(["/usr/bin/systemctl","is-active","--quiet","docker.service"])
    s=Path("/run/docker.sock").lstat()
    need(stat.S_ISSOCK(s.st_mode) and s.st_uid==0 and not s.st_mode & 0o007,"untrusted Docker endpoint")
    info=djson("system","info","--format","{{json .}}")
    need(info.get("OSType")=="linux" and info.get("Swarm",{}).get("LocalNodeState")=="inactive","non-local or clustered Docker refused")
    # No TCP daemon endpoints, insecure or foreign contexts on the guest.
    lines=execute(["/usr/bin/ss","-H","-ltnp"]).stdout.decode()
    need(not any("dockerd" in line for line in lines.splitlines()),"Docker TCP listener refused")

def legacy():
    for service in ("gf3-guard.service","gf3-guard.timer","gf3-backup.timer","gf3-maintenance.service","gf3-app.service","nginx.service"):
        result=execute(["/usr/bin/systemctl","show",service,"--property=LoadState,ActiveState","--no-pager"],check=False)
        need(result.returncode in {0,4},"legacy manager state unavailable")
        val=dict(l.split("=",1) for l in result.stdout.decode().splitlines() if "=" in l)
        need((val.get("LoadState") in {"not-found","masked"} or (service=="nginx.service" and val.get("LoadState")=="loaded" and
             execute(["/usr/bin/systemctl","is-enabled",service],check=False).stdout.strip() in {b"disabled",b"masked"})) and
             val.get("ActiveState")=="inactive","unknown v1/system proxy state: "+service)
    for name_ in ("gf3-app","gf3-nginx"):
        need(not dock("ps","--all","--quiet","--filter","name=^/"+name_+"$").stdout.strip(),"foreign managed container")

def preflight(m):
    volume(m)
    p=ETC/"enrolled-volume"
    if p.exists() or p.is_symlink(): enrolled_volume(m)
    docker_local();identity=image(m)
    need(sys.version_info>=(3,11),"Python >=3.11 required")
    for binary in ("/usr/sbin/nginx","/usr/bin/setfacl","/usr/bin/gpgv","/usr/bin/pkcheck","/usr/bin/openssl","/usr/bin/systemctl"):
        trusted(Path(binary),bounded=40*1024*1024)
    legacy()
    return {**{k:m[k] for k in ("host_id","vm_uuid","run_id","instance","installation_id","volume_id","backup_manifest_sha256","scenario","image_digest","release")},
            "verified_local_image":identity}

def provision(m):
    preflight(m)
    operator_keys(doc(CONSOLE))
    wheels=manifest_artifacts(m)
    # Reject foreign fixed container/network even when labels look plausible. Never use Compose up to replace one.
    a=dock("ps","--all","--quiet","--filter","name=^/"+name(m)+"-app$").stdout.strip()
    n=dock("network","ls","--quiet","--filter","name=^"+name(m)+"-sealed$").stdout.strip()
    pinned=(ETC/"installed-container.json").exists()
    if pinned: sealed(m);observed_row(m,c_id(m))
    else: need(not a and not n,"existing or interrupted Docker enrollment requires review; never adopt")
    root=Path("/opt/gfctl-lab");dirs_checked(root,0o755)
    venv=root/"verified"
    if venv.exists():
        trusted(venv,directory=True)
        need(doc(root/"package-receipt.json")==m["files"],"existing or interrupted runtime needs review")
    else:
        execute(["/usr/bin/python3","-I","-m","venv","--copies",str(venv)],timeout=120)
        execute([str(venv/"bin/python"),"-I","-m","pip","--isolated","--disable-pip-version-check","--no-cache-dir","install","--no-deps","--no-index",
                 "--only-binary=:all:",*[str(MEDIA/x) for x in wheels]],timeout=180)
        execute([str(venv/"bin/python"),"-I","-m","pip","--isolated","--disable-pip-version-check","check"])
        execute([str(venv/"bin/python"),"-I","-B","-m","gfctl","--help"])
        publish(root/"package-receipt.json",m["files"])
    dirs_checked(RUN,0o755)
    token=ETC/"runtime.key"
    if not token.exists(): emit(token,(secrets.token_hex(48)+"\n").encode(),0o600)
    trusted(token,private=True);key=token.read_text().strip()
    enrolled_volume(m,install=True)
    emit(ETC/"enrolled-generation",b"v2\n")
    publish(ETC/"installed-enrollment.json",m)
    for n in TLS:
        emit(ETC/n,(MEDIA/n).read_bytes(),0o600 if n.endswith(".key") else 0o644)
    cfg=compose(m,key);publish(ETC/"installed-compose.json",cfg,0o600)
    # Use one explicit sealed descriptor. Docker compose performs no automatic pull or network merge.
    merged=djson(*compose_argv(m,"config","--format","json"))
    need(set(merged["services"])=={"app"} and set(merged.get("networks") or {})=={"sealed"} and not merged.get("volumes")
         and merged["services"]["app"].get("build") is None and merged["services"]["app"]["image"]==cfg["services"]["app"]["image"],
         "unexpected Compose expansion")
    check_compose_endpoint(merged["services"]["app"])
    need(doc(ETC/"installed-compose.json")==cfg,"raw Compose input differs")
    checked_bind_projection(m,cfg["services"]["app"]["volumes"],merged["services"]["app"].get("volumes"))
    if not pinned:
        # Only a synthetic, idle volume may receive narrow read ACLs; never follow application symlinks.
        # Directory traverse for the runner, files read-only, no docker/root/group membership.
        def acl(path,spec,check_stat,folder=False):
            # A pathname may be swapped by an app writer: act only on the opened, validated inode.
            fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|(os.O_DIRECTORY if folder else 0))
            try:
                need(check_stat(os.fstat(fd)), "unrecognized inode for source read ACL")
                cmd=["/usr/bin/setfacl","-m",spec,"--",f"/proc/self/fd/{fd}"]
                sub=subprocess.run(cmd,env=ENV,cwd="/",stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL,pass_fds=(fd,),timeout=5,check=False)
                need(sub.returncode==0,"unable to grant narrow tested source ACL")
            finally: os.close(fd)
        for parent in (BASE,datadir(m).parent):
            expected=trusted(parent,directory=True)
            acl(parent,"u:gfctl-runner:--x",lambda st:(st.st_dev,st.st_ino)==(expected.st_dev,expected.st_ino),True)
        d=datadir(m); volume(m)
        for folder in (d,d/"communication-gifs"):
            if not folder.exists() and not folder.is_symlink(): continue
            st=folder.lstat();need(stat.S_ISDIR(st.st_mode) and st.st_uid==1654 and st.st_dev==m["volume_device"],"foreign media directory")
            acl(folder,"u:gfctl-runner:r-x,d:u:gfctl-runner:r-x",lambda fs:fs.st_uid==1654 and (fs.st_dev,fs.st_ino)==(st.st_dev,st.st_ino),True)
            for pp in folder.iterdir():
                if folder==d and pp.name not in {"SQLite.db","SQLite.db-wal","SQLite.db-shm"}: continue
                need(folder==d or match(pp.name,r"[0-9a-f]{32}\.gif"),"unrecognized media file")
                ss=pp.lstat()
                need(stat.S_ISREG(ss.st_mode) and ss.st_nlink==1 and ss.st_dev==m["volume_device"] and ss.st_uid==1654,"unsafe application data file")
                acl(pp,"u:gfctl-runner:r--",lambda fs:stat.S_ISREG(fs.st_mode) and fs.st_nlink==1 and fs.st_uid==1654
                    and (fs.st_dev,fs.st_ino)==(ss.st_dev,ss.st_ino))
        anchors=bind_anchors(m)
        dock(*compose_argv(m,"create","--no-build","--pull","never","app"),timeout=90)
        identity=image(m);row=observed_row(m,identity=identity)
        need(bind_anchors(m)==anchors,"enrolled bind identity changed during create")
        publish(ETC/"installed-container.json",container_record(m,row["Id"],identity))
    return {"staged":True,"container_id":c_id(m),"installed":False}

def writer_identity(m,boot,plan):
    need(m["scenario"]=="new" and m["host_id"]=="lab-a","recovery/move needs external writer fence; destination remains stopped")
    need(match(boot,UUID) and match(plan,HEX),"boot or approval is not exact")
    return {"phase":"WRITES_MAY_RESUME","format":1,"boot_id":boot,"approved_plan_sha256":plan,
            **{k:m[k] for k in ("host_id","vm_uuid","machine_id","run_id","instance","installation_id","volume_id","release","image_digest","schema_sha256")}}

def create_record(p,payload,mode):
    # Exclusive: never overwrite an old, ambiguous or half-written identity/boundary.
    trusted(p.parent,directory=True)
    fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"wb") as file:
        file.write(payload)
        file.flush();os.fchmod(file.fileno(),mode);os.fsync(file.fileno())
    d=os.open(p.parent,os.O_DIRECTORY)
    try: os.fsync(d)
    finally:os.close(d)

def creation(p,data):
    create_record(p,(json.dumps(data,sort_keys=True,separators=(",",":"))+"\n").encode(),0o600)

def enrolled_writer(m,*,approve=None):
    boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    durable=ETC/"writer-boundary.json";volatile=RUN/"writer-permit.json"
    if approve is None:
        plan=doc(durable).get("approved_plan_sha256")
    else: plan=approve
    expected=writer_identity(m,boot,plan)
    if approve is not None and not durable.exists() and not durable.is_symlink():
        need(not volatile.exists() and not volatile.is_symlink(),"orphan writer grant")
        row=observed_row(m,c_id(m))
        need(row["State"]["Status"] in {"created","exited"} and row["State"]["Running"] is False,
             "initial bootstrap may not adopt an already-running writer")
        creation(durable,expected)  # durable UTC-independent identity before a write-capable process exists
        creation(volatile,expected) # no automatic renewal after reboot, interrupted issuance or journal ambiguity
    need(doc(durable)==expected and doc(volatile)==expected,"old boot or ambiguous grant; external fencing required")
    return {"writer_enrolled_for_current_boot":True,"phase":"WRITES_MAY_RESUME"}

def control(m,verb):
    sealed(m);docker_local();volume(m);identity=image(m);rid=c_id(m,identity);row=observed_row(m,rid,identity=identity)
    if verb=="start":
        need(not any(os.path.lexists(ETC/x) for x in ("release-inflight.json","maintenance.json")),"explicit recovery or maintenance exit required")
        legacy();enrolled_writer(m)
        need(row["State"]["Status"] in {"created","exited","running"},"cannot start")
        if not row["State"]["Running"]:dock("start",rid,timeout=40)
    elif verb=="stop":
        if row["State"]["Running"]:dock("stop","--time","20",rid,timeout=40)
    return {"requested":verb,"container_id":rid}

def staging_profile(m):
    return m["host_id"]=="lab-b" and m["scenario"] in {"planned-move","disk-loss"} and match(m.get("backup_manifest_sha256"),HEX)


# These are absent, not merely stopped, on a private destination. No polkit
# grant to start an app unit is installed on this type of host.
WRITER_UNITS=("gfctl-lab-app.service","gfctl-lab-nginx.service","gfctl-lab-observe.service","gfctl-lab-observe.timer",
              "gfctl-lab-monitor.service","gfctl-lab-release.socket","gfctl-lab-release@.service",
              "gfctl-lab-peer-policy.socket","gfctl-lab-peer-policy@.service")

def unused_writer_paths():
    return [Path("/etc/systemd/system")/n for n in WRITER_UNITS]+[Path("/etc/polkit-1/rules.d/60-gfctl-lab.rules")]


def staging_bindings(m,reg,viewer,restore):
    need(staging_profile(m) and viewer!=restore and all(match(uid,r"[1-9][0-9]{0,8}") for uid in (viewer,restore))
         and all(reg.get(k)==m[k] for k in ("host_id","instance","vm_uuid","run_id","machine_id")) and
         reg.get("roles")=={viewer:["view"],restore:["view","restore"]},"unexpected restore-only peer grants")


def stage_idle(m,row,rid,running):
    need(row["Id"]==rid and row["State"].get("Status")=="created" and row["State"].get("Running") is False and
         row["HostConfig"]["RestartPolicy"]["Name"]=="no" and running==b"","destination already started or can restart a container")


def staging_state(m,ready):
    import grp,pwd
    need(staging_profile(m),"private recovery requires enrolled B and a signed backup provenance")
    sealed(m);legacy();volume(m);docker_local()
    reg=doc(ETC/"disposable-lab.json")
    viewer=str(pwd.getpwnam("gfctl-viewer").pw_uid);restore=str(pwd.getpwnam("gfctl-restore-operator").pw_uid)
    staging_bindings(m,reg,viewer,restore)
    forbidden=unused_writer_paths()+[ETC/"writer-boundary.json",RUN/"writer-permit.json",ETC/"release-active.json",
                                    ETC/"release-inflight.json",Path("/run/gfctl-lab-release.sock"),Path("/run/gfctl-lab-peer-policy.sock")]
    need(not any(os.path.lexists(p) for p in forbidden),"destination has a writer, grant or unresolved selection")
    for unit in WRITER_UNITS:
        q=execute(["/usr/bin/systemctl","show",unit.replace("@.","@gfctl-probe."),"-p","LoadState","-p","ActiveState","--no-pager"],check=False)
        state=dict(line.split("=",1) for line in q.stdout.decode("ascii").splitlines() if "=" in line)
        need(q.returncode in (0,4) and state=={"LoadState":"not-found","ActiveState":"inactive"},"destination has managed activation units")
    rid=c_id(m);row=observed_row(m,rid)
    stage_idle(m,row,rid,dock("ps","--quiet","--no-trunc").stdout.strip())
    if not ready:return {"stage_check":"inactive","host_id":m["host_id"]}
    verify_peers(m)
    execute(["/usr/bin/systemctl","is-active","--quiet","gfctl-lab.socket"])
    execute(["/usr/bin/systemctl","is-enabled","--quiet","gfctl-lab.socket"])
    sock=Path("/run/gfctl-lab.sock").lstat()
    need(stat.S_ISSOCK(sock.st_mode) and sock.st_uid==0 and sock.st_gid==grp.getgrnam("gfctl-operators").gr_gid
         and stat.S_IMODE(sock.st_mode)==0o660,"wrong private restore socket")
    return {**{k:m[k] for k in ("host_id","run_id","installation_id","volume_id","image_digest","scenario","backup_manifest_sha256")},
            "container_id":rid,"status":"staged-restore-only","service":"gfctl-lab.socket","generation":"v2",
            "application_started":False,"writer_enabled":False,"restore_completed":False}


def admission(m):
    # Fresh guest must not turn a preexisting privileged account/unit/key/home or directory into ours.
    # An interrupted install is reviewed from the independent VM console; no blind ownership takeover.
    import grp, pwd
    # A fresh writer never adopts a host with an existing v1 operator menu;
    # the distinct R4 tool-only package can coexist without touching v1.
    v1_menu=Path("/usr/local/bin/gfctl")
    need(not (v1_menu.exists() or v1_menu.is_symlink()),"existing v1 menu: independent handover required")
    here=ETC/"installed-enrollment.json"
    fixed=[ETC,Path("/usr/libexec/gfctl-lab"), Path("/opt/gfctl-lab"),Path("/var/lib/gfctl-lab"),
           Path("/usr/local/bin/gfctl-v2"),Path("/etc/polkit-1/rules.d/60-gfctl-lab.rules"),
           Path("/etc/tmpfiles.d/gfctl-lab.conf"),Path("/run/lock/gf3-prod-deploy.lock"),RUN]
    units=["gfctl-lab.socket","gfctl-lab.service","gfctl-lab-release.socket","gfctl-lab-release@.service","gfctl-lab-peer-policy.socket","gfctl-lab-peer-policy@.service","gfctl-lab-app.service","gfctl-lab-nginx.service","gfctl-lab-observe.service","gfctl-lab-observe.timer","gfctl-lab-monitor.service"]
    fixed += [Path("/etc/systemd/system")/x for x in units]
    names=tuple(operator_keys(doc(CONSOLE)))+("gfctl-runner","gfctl-proxy")
    if here.exists():
        sealed(m);observed_row(m,c_id(m))
        if staging_profile(m):
            absent=unused_writer_paths()
            need(not any(os.path.lexists(p) for p in absent),"unexpected writer configuration on restore-only host")
            fixed=[p for p in fixed if p not in absent]
        for pp in fixed:
            if pp==Path("/run/lock/gf3-prod-deploy.lock"):continue
            if pp in (RUN,ETC,Path("/usr/libexec/gfctl-lab"),Path("/opt/gfctl-lab"),Path("/var/lib/gfctl-lab")):
                trusted(pp,directory=True)
            else: trusted(pp,bounded=2**20)
        verify_peers(m)
        return {"admitted":"same-enrollment"}
    need(not os.path.lexists("/run/gfctl-lab-peer-policy.sock"),"occupied peer policy socket; do not adopt")
    need(not any(pp.exists() or pp.is_symlink() for pp in fixed),"occupied installation path; do not adopt")
    for n in names:
        try: pwd.getpwnam(n)
        except KeyError: pass
        else: raise Refused("reserved test account already exists")
        need(not (Path("/home")/n).exists() and not (Path("/home")/n).is_symlink(),"reserved home already exists")
    for n in ("gfctl-runner","gfctl-operators","gfctl-proxy"):
        try: grp.getgrnam(n)
        except KeyError: pass
        else: raise Refused("reserved group already exists")
    return {"admitted":"new-disposable"}

def sudo_denied(name):
    # Ubuntu 26.04 sudo -l -U can return zero for both grants and denials.
    result=execute(["/usr/bin/sudo","-n","-l","-U",name],check=False)
    node=platform.node()
    denied={f"User {name} is not allowed to run sudo on {host}.".encode("ascii")
            for host in (node,node.split(".")[0]) if host}
    return result.returncode in (0,1) and (result.stdout.strip(),result.stderr.strip()) in {
        pair for line in denied for pair in ((line,b""),(b"",line))}

def peer_access(name,path):
    # Ubuntu test(1) may report mode bits instead of the kernel's named ACL decision.
    probe="""import os,pwd,stat,sys
name,path=sys.argv[1:]
if not os.getuid()==os.geteuid()==pwd.getpwnam(name).pw_uid or not os.getuid():sys.exit(2)
mode=os.lstat(path).st_mode
if path=="/run/docker.sock":
    if not stat.S_ISSOCK(mode):sys.exit(2)
else:
    if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):sys.exit(2)
    if stat.S_ISDIR(mode) and not os.access(path,os.X_OK):sys.exit(2)
    os.close(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK))
print("writable" if os.access(path,os.W_OK) else "denied")
"""
    result=execute(["/usr/sbin/runuser","-u",name,"--","/usr/bin/python3","-I","-B","-c",probe,name,str(path)],check=False)
    if result.returncode or result.stderr or result.stdout not in (b"denied\n",b"writable\n"):return None
    return result.stdout==b"writable\n"

def verify_peers(m):
    import grp, pwd
    allowed=operator_keys(doc(CONSOLE))
    for n in (*allowed,"gfctl-runner","gfctl-proxy"):
        record=pwd.getpwnam(n); groups=set(os.getgrouplist(n,record.pw_gid))
        expected=grp.getgrnam("gfctl-operators" if n in allowed else n).gr_gid
        need(record.pw_uid>0 and groups=={expected} and record.pw_gid==expected,"unexpected account privilege")
        need(peer_access(n,"/run/docker.sock") is False,"direct Docker access")
        if Path("/usr/bin/sudo").exists():
            need(sudo_denied(n),"sudo denial not proven")
    for path,label in ((datadir(m),"source directory"),(datadir(m)/"SQLite.db","source database")):
        writable=peer_access("gfctl-runner",path)
        need(writable is not None,label+" read denied")
        need(writable is False,label+" writable")
    lock=Path("/run/lock/gf3-prod-deploy.lock").lstat()
    need(stat.S_ISREG(lock.st_mode) and lock.st_nlink==1 and lock.st_uid==0 and lock.st_gid==grp.getgrnam("gfctl-runner").gr_gid
         and stat.S_IMODE(lock.st_mode)==0o640,"wrong legacy lock")
    return {"peer_controls_verified":True}

def receipt(m):
    volume(m)
    return {**{k:m[k] for k in ("host_id","vm_uuid","run_id","instance","installation_id","volume_id","backup_manifest_sha256","scenario","image_digest","release")},
            "operator_keys":operator_keys(doc(CONSOLE)),"manifest_sha256":hashlib.sha256((MEDIA/MANIFEST).read_bytes()).hexdigest()}

def package_plan(d,m,approved):
    required={"format","purpose","run_id","host_id","vm_uuid","manifest_sha256","distribution","architecture","policy_rc_sha256","packages"}
    need(type(d) is dict and set(d)==required and d["format"]==1 and d["purpose"]=="offline-disposable-packages"
         and d["distribution"]=="ubuntu-26.04" and d["architecture"]=="amd64" and match(d["policy_rc_sha256"],HEX)
         and all(d[k]==m[k] for k in ("run_id","host_id","vm_uuid")) and match(approved,HEX)
         and d["manifest_sha256"]==approved,"unbound OS package transaction")
    pkgs=d["packages"]
    need(type(pkgs) is list and 1<=len(pkgs)<=256,"empty or excessive package list")
    names=set()
    for row in pkgs:
        need(type(row) is dict and set(row)=={"name","version","architecture","file","sha256"} and
             match(row["name"],r"[a-z0-9][a-z0-9+.-]{0,80}") and row["name"] not in names and
             match(row["version"],r"[0-9][0-9A-Za-z.+:~_-]{0,96}") and row["architecture"] in {"amd64","all"}
             and row["file"]==row["name"]+"_"+row["version"].replace(":","%3a")+"_"+row["architecture"]+".deb"
             and match(row["sha256"],HEX),"invalid, duplicate or unpinned package")
        names.add(row["name"])
    return pkgs

def packages(m, approved_digest):
    # This optional pre-stage never initializes a daemon, imports a foreign image or sets up a network.
    # apt downloads, arbitrary package names/commands and unsigned .debs are not an execution path.
    need(match(approved_digest,HEX),"exact operator-reviewed package plan digest required")
    c=doc(CONSOLE); path=MEDIA/"installed-debs.json";sig=MEDIA/"installed-debs.json.sig"
    trusted(path);trusted(sig)
    need(hashlib.sha256(path.read_bytes()).hexdigest()==approved_digest==c.get("debs_manifest_sha256"),"wrong signed dependency plan")
    auth=execute(["/usr/bin/gpgv","--homedir",str(TRUST),"--keyring",str(TRUST/"publisher.gpg"),"--status-fd","1",str(sig),str(path)])
    verified_signature(auth.stdout.decode(),m["signer"])
    d=doc(path); rows=package_plan(d,m,hashlib.sha256((MEDIA/MANIFEST).read_bytes()).hexdigest())
    policy=Path("/usr/sbin/policy-rc.d");trusted(policy)
    need(hashlib.sha256(policy.read_bytes()).hexdigest()==d["policy_rc_sha256"],"missing independently qualified deny-start policy")
    for unit in ("nginx","docker","containerd","ssh","polkit"):
        need(execute([str(policy),unit,"start"],check=False).returncode==101,"package-start was not denied")
    needed=[]
    for row in rows:
        a=MEDIA/row["file"];trusted(a,bounded=400*1024*1024)
        with a.open("rb") as stream: need(hashlib.file_digest(stream,"sha256").hexdigest()==row["sha256"],"offline package hash mismatch")
        for field in ("name","version","architecture"):
            ctl={"name":"Package","version":"Version","architecture":"Architecture"}[field]
            need(execute(["/usr/bin/dpkg-deb","-f",str(a),ctl]).stdout.decode().strip()==row[field],"bad package metadata")
        installed=execute(["/usr/bin/dpkg-query","-W","-f="+chr(36)+"{Status} "+chr(36)+"{Version} "+chr(36)+"{Architecture}",row["name"]],check=False)
        need(installed.returncode in {0,1},"unable to inspect package")
        if installed.returncode==1 or installed.stdout.decode()!="install ok installed "+row["version"]+" "+row["architecture"]:
            needed.append(str(a))
    if needed:
        # All archives were authenticated BEFORE the first package change.
        execute(["/usr/bin/dpkg","--force-confold","--install",*needed],timeout=600)
    need(not execute(["/usr/bin/dpkg","--audit"]).stdout.strip(),"offline package dependencies incomplete")
    return {"offline_packages_checked":len(rows),"packages_applied":len(needed),"daemon_started":False}

def main(argv):
    if len(argv)==2 and argv[0]=="verify-writer":
        need(match(argv[1],HEX),"exact operator approval required")
        m=guest()
        checks=verify_peers(m)
        need(doc(ETC/"writer-boundary.json").get("approved_plan_sha256")==argv[1],"writer approval changed")
        checks.update(enrolled_writer(m))
        return checks
    if len(argv)==2 and argv[0]=="enroll-writer":
        need(match(argv[1],HEX),"exact operator approval required")
        m=guest();sealed(m);volume(m);docker_local();verify_peers(m);return enrolled_writer(m,approve=argv[1])
    if len(argv)==2 and argv[0]=="provision":
        need(match(argv[1],HEX),"exact installed manifest digest required")
        m=guest();need(receipt(m)["manifest_sha256"]==argv[1],"newly approved candidate required")
        return provision(m)
    if len(argv)==2 and argv[0]=="packages":
        need(match(argv[1],HEX),"invalid package plan digest")
        m=guest();receipt(m);admission(m);return packages(m,argv[1])
    need(len(argv)==1 and argv[0] in {"qualify","preflight","observe","observe-periodic","ready","start","stop","admission","verify-peers","stage-check","stage-ready"},"unknown installed action")
    verb=argv[0];m=guest()
    if verb in {"stage-check","stage-ready"}:return staging_state(m,verb=="stage-ready")
    if verb=="qualify":return receipt(m)
    if verb=="admission":return admission(m)
    if verb=="verify-peers":
        need(not any(os.path.lexists(p) for p in (ETC/"writer-boundary.json",RUN/"writer-permit.json")),
             "prior writer evidence requires reconciliation")
        return verify_peers(m)
    if verb=="preflight":return {**preflight(m),"operator_keys":operator_keys(doc(CONSOLE)),"manifest_sha256":hashlib.sha256((MEDIA/MANIFEST).read_bytes()).hexdigest()}
    if verb in {"observe","observe-periodic"}:
        # Journal still refreshes when Docker failed to start. Do not query or wake its socket.
        if verb=="observe-periodic":
            boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip()
            try:guard_completion(boot,m)
            except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError):pass
        live=execute(["/usr/bin/systemctl","is-active","--quiet","docker.service"],check=False).returncode==0
        if not live and verb=="observe-periodic":return {"status":"docker-inactive","runtime_observed":False}
        need(live,"Docker is inactive; observation never activates its socket")
    m=active_manifest(m)
    if verb in {"start","stop"}:return control(m,verb)
    sealed(m)
    docker_local()
    try:
        o=observations(m)
    except Exception:
        for p in (RUN/"observation.json",RUN/"installed-volume.json"):
            if p.exists(): trusted(p);p.unlink()
        raise
    if verb in {"observe","observe-periodic"}:return o
    need(o["app"]["healthy"] and o["proxy_healthy"],"real app and TLS proxy not ready")
    for svc in ("gfctl-lab.socket","gfctl-lab-app.service","gfctl-lab-nginx.service","gfctl-lab-observe.timer","gfctl-lab-monitor.service","polkit.service"):
        execute(["/usr/bin/systemctl","is-active","--quiet",svc])
    sock=Path("/run/gfctl-lab.sock").stat()
    import grp
    need(stat.S_ISSOCK(sock.st_mode) and sock.st_uid==0 and sock.st_gid==grp.getgrnam("gfctl-operators").gr_gid
         and stat.S_IMODE(sock.st_mode)==0o660,"wrong operator socket")
    return {"status":"installed","host_id":m["host_id"],"run_id":m["run_id"],"installation_id":m["installation_id"],
            "volume_id":m["volume_id"],"container_id":o["app"]["container_id"],"image_digest":m["image_digest"],
            "service":"gfctl-lab.socket","generation":"v2","private_healthy":True,"proxy_healthy":True}

def cli(argv):
    try:
        print(json.dumps(main(argv),sort_keys=True,separators=(",",":")))
        return 0
    except (OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,subprocess.SubprocessError) as exc:
        # Keep the refusal machine readable; never emit untrusted JSON, command output or tracebacks.
        reason=str(exc) if isinstance(exc,Refused) else type(exc).__name__
        print(json.dumps({"format":1,"status":"BLOCKED","reason":reason},sort_keys=True,separators=(",",":")))
        return 3

if __name__=="__main__":
    raise SystemExit(cli(sys.argv[1:]))
