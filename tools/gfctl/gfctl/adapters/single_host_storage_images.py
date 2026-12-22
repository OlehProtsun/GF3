"""Read-only, same-host receipt for StockProtection. Not an image importer, signer, cleanup grant or general executor."""
from __future__ import annotations

from contextlib import ExitStack
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import time

from gfctl.adapters import same_host_cache_cleanup as cache
from gfctl.adapters import single_host_deploy as stock
from gfctl.adapters.installed_identity import trusted_file
from gfctl.adapters.installed_image_receipt import evidence
from gfctl.contracts import canonical, digest
from gfctl.core.lab import Blocked

ROOT = Path("/etc/gfctl/same-host-retained-images")
SIGNERS = Path("/etc/gfctl/storage-release.allowed_signers")
NS = "gfctl-v2-same-host-storage-retained-images"
PRINCIPAL = "gfctl-storage-release"
KIND = NS + "/1"
SLOTS = ("current", "prior")
SHA = re.compile(r"[a-f0-9]{64}")
DIG = re.compile(r"sha256:[a-f0-9]{64}")
REV = re.compile(r"[a-f0-9]{40}")
TAG = re.compile(r"rollback-[a-zA-Z0-9_-]{1,72}")
MAX = 4 << 20
OCI = "application/vnd.oci.image."
MAN, CONFIG = OCI + "manifest.v1+json", OCI + "config.v1+json"
LAYERS = {OCI+"layer.v1.tar", OCI+"layer.v1.tar+gzip", OCI+"layer.v1.tar+zstd"}
# Formatted projections deliberately omit all image environment, credentials, labels except revision and raw Docker errors.
FMT = ('{{json .Id}}\n{{json .Os}}\n{{json .Architecture}}\n{{json .RootFS.Type}}\n'
       '{{json .RootFS.Layers}}\n{{json (index .Config.Labels "org.opencontainers.image.revision")}}\n'
       '{{json .RepoDigests}}\n{{json (index . "Descriptor")}}')
ENV = {"PATH":"/usr/bin:/bin","LC_ALL":"C","HOME":"/nonexistent","DOCKER_HOST":"unix:///var/run/docker.sock"}


def need(ok):
    if not ok:
        raise Blocked("no verified ordered current/prior retained image evidence")


def match(rx, value):
    return type(value) is str and rx.fullmatch(value) is not None


def sha(raw):
    return "sha256:"+hashlib.sha256(raw).hexdigest()


def desc(doc, kinds, limit):
    need(type(doc) is dict and doc.get("mediaType") in kinds and match(DIG,doc.get("digest"))
         and type(doc.get("size")) is int and 0 < doc["size"] <= limit and "urls" not in doc and "data" not in doc)


def _source(slot, platform_bytes, config_bytes):
    need(type(slot) is dict and set(slot) == {"release","platform_digest","config_digest","runtime_image_id",
                                               "id_semantics","rootfs_chain_sha256"})
    evidence(slot)  # Distinct signed platform and configuration; qualified runtime-ID semantics only.
    need(match(REV,slot["release"]) and all(type(raw) is bytes and 0<len(raw)<=MAX for raw in (platform_bytes,config_bytes)))
    need(sha(platform_bytes)==slot["platform_digest"] and sha(config_bytes)==slot["config_digest"])
    platform = json.loads(platform_bytes,object_pairs_hook=stock.pairs)
    cfg = json.loads(config_bytes,object_pairs_hook=stock.pairs)
    need(type(platform) is dict and type(platform.get("schemaVersion")) is int and platform["schemaVersion"]==2
         and platform.get("mediaType")==MAN and not platform.get("artifactType") and not platform.get("subject"))
    desc(platform.get("config"),{CONFIG},MAX)
    need(platform["config"]["digest"]==slot["config_digest"] and platform["config"]["size"]==len(config_bytes))
    layers=platform.get("layers")
    need(type(layers) is list and 0<len(layers)<=128)
    for layer in layers:
        desc(layer,LAYERS,8<<30)
    need(type(cfg) is dict and (cfg.get("os"),cfg.get("architecture"))==("linux","amd64")
         and type(cfg.get("rootfs")) is dict and cfg["rootfs"].get("type")=="layers"
         and type(cfg.get("config")) is dict and type(cfg["config"].get("Labels")) is dict
         and cfg["config"]["Labels"].get("org.opencontainers.image.revision")==slot["release"])
    chain=cfg["rootfs"].get("diff_ids")
    need(type(chain) is list and len(chain)==len(layers) and all(match(DIG, v) for v in chain)
         and sha(canonical(chain))==slot["rootfs_chain_sha256"])
    return chain


def _local(slot, platform_size, chain, view):
    # No pull/registry probing. Both identity semantics require exact revision and complete local layer diff IDs.
    need(type(view) is list and len(view)==8)
    ident, kernel, arch, shape, layers, revision, owned, descriptor=view
    need(ident==slot["runtime_image_id"] and (kernel,arch,shape)==("linux","amd64","layers")
         and layers==chain and revision==slot["release"])
    if descriptor is None:
        # Merely having a config and tag is not proof this specific platform representation was retained.
        need(slot["id_semantics"]=="config-id-match" and type(owned) is list and len(owned)<=256
             and any(type(v) is str and re.fullmatch(r"[a-z0-9][a-z0-9._:/-]{0,255}@" + slot["platform_digest"],v)
                     for v in owned))
    else:
        desc(descriptor,{MAN},MAX)
        need(slot["id_semantics"]=="descriptor-platform-id" and descriptor["digest"]==slot["platform_digest"]
             and descriptor["size"]==platform_size)
        if "platform" in descriptor:
            pf=descriptor["platform"]
            need(type(pf) is dict and (pf.get("os"),pf.get("architecture"))==("linux","amd64")
                 and pf.get("variant") in (None,"","v1"))


def _projection(ref):
    need(match(DIG,ref) or re.fullmatch(r"gf3-gf3-app:rollback-[a-zA-Z0-9_-]{1,72}",ref))
    p=subprocess.run(["/usr/bin/docker","-H","unix:///var/run/docker.sock","image","inspect","--format",FMT,"--",ref],
                     stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL,stdout=subprocess.PIPE,cwd="/",env=ENV,
                     timeout=5,check=False)
    need(p.returncode==0 and 1<=len(p.stdout)<=64<<10)
    return [json.loads(v,object_pairs_hook=stock.pairs) for v in p.stdout.splitlines()]


def _released(ctrl):
    prep=ctrl.stock_preparer()
    head=prep.check_checkout()
    _,current=prep.active_release()
    need(current.get("sha")==head and match(REV,head) and type(current.get("previous")) is str)
    release=prep.release
    prev=Path(current["previous"])
    need(prev.parent==release.STATE and match(TAG,prev.name))
    release.safe_path(prev,private=True)
    prior=release.protected_json(prev/"release.json")
    need(type(prior) is dict and match(REV,prior.get("sha")) and prior["sha"]!=head)
    # This tag is derived exactly as stock snapshot() tags the retained gf3-app. No user-controlled image tag.
    q=subprocess.run(["/usr/bin/docker","-H","unix:///var/run/docker.sock","container","inspect","--format",
                      '{{.Image}}|{{index .Config.Labels "org.opencontainers.image.revision"}}',"--","gf3-gf3-app-1"],
                     stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL,stdout=subprocess.PIPE,cwd="/",env=ENV,
                     timeout=5,check=False)
    need(q.returncode==0 and 1<=len(q.stdout)<256)
    current_id,cursha=q.stdout.decode("ascii").strip().split("|")
    need(match(DIG,current_id) and cursha==head)
    return (head,current_id),(prior["sha"],"gf3-gf3-app:"+prev.name)


def _signed_bytes(raw, authority, sig, namespace, principal):
    # Verify exactly the bytes already read from the protected files. Pin them by sealed
    # anonymous descriptors; re-opening mutable registry paths in a child would be racy.
    need(type(raw) is type(authority) is type(sig) is bytes and 0<len(raw)<=32<<10
         and 0<len(authority)<=4096 and 0<len(sig)<=8192)
    need(re.fullmatch((principal+' namespaces="'+namespace+'" ssh-ed25519 ').encode("ascii")
                      +rb"[A-Za-z0-9+/]{68}\n",authority) is not None)
    with ExitStack() as stack:
        fds=[]
        for contents in (authority,sig):
            fd=os.memfd_create("gfctl-verifier",os.MFD_CLOEXEC|os.MFD_ALLOW_SEALING)
            stack.callback(os.close,fd)
            need(os.write(fd,contents)==len(contents))
            os.lseek(fd,0,os.SEEK_SET)
            # Linux UAPI F_SEAL_SEAL|SHRINK|GROW|WRITE. Some Python Linux builds omit the names.
            # Always demand and read the actual kernel seals; no fallback to unsealed descriptors.
            seals=0x000f
            fcntl.fcntl(fd,getattr(fcntl,"F_ADD_SEALS",1033),seals)
            need(fcntl.fcntl(fd,getattr(fcntl,"F_GET_SEALS",1034))&seals==seals)
            fds.append(fd)
        p=subprocess.run(["/usr/bin/ssh-keygen","-Y","verify","-f",f"/proc/self/fd/{fds[0]}","-I",principal,
                          "-n",namespace,"-s",f"/proc/self/fd/{fds[1]}"],input=raw,pass_fds=tuple(fds),
                         stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=ENV,cwd="/",timeout=5,check=False)
        need(p.returncode==0)


def _signature(raw):
    # No key or path from a request, signature document or OCI configuration.
    key=trusted_file(SIGNERS,4096)
    _match_existing_key(key,trusted_file(Path("/etc/gfctl-v2-managed-hooks/trust/publisher"),512),
                        PRINCIPAL,NS,"gf3-hook-publisher","gf3-same-host-managed-hooks-publisher-v1")
    _signed_bytes(raw,key,trusted_file(ROOT/"release-set.json.sig",8192),NS,PRINCIPAL)


def _read(ctrl,b,workload, *, blob,verify,release,projection,lease=None,wall=time.time,mono=time.monotonic_ns):
    started=mono()
    expected=ctrl.load()
    need(expected["owner"]=="v2" and (expected["active"] is None or
         (type(lease) is cache.ExactCacheLease and lease.owns(ctrl,b,expected))) and expected["generation"]==b.generation
         and ctrl.boot_id()==b.boot and match(SHA,workload))
    raw=blob("release-set.json",32<<10)
    verify(raw)
    doc=json.loads(raw,object_pairs_hook=stock.pairs)
    need(type(doc) is dict and set(doc)=={"kind","realm","machine","instance","admission_sha256","control_review",
                                          "issued","expires","slots"} and doc["kind"]==KIND and doc["realm"]==("isolated-synthetic" if b.realm=="synthetic-only" else "managed-single-host")
         and (doc["machine"],doc["instance"],doc["admission_sha256"],doc["control_review"])==
             (b.machine,b.instance,b.admission_sha256,expected["review"])
         and type(doc["issued"]) is type(doc["expires"]) is int and 0<doc["issued"]<=int(wall())<doc["expires"]
         and doc["expires"]-doc["issued"]<=366*86400
         and type(doc["slots"]) is dict and set(doc["slots"])==set(SLOTS))
    resolved=release(ctrl)
    views=[]
    for ix,key in enumerate(SLOTS):
        item=doc["slots"][key]
        need(type(item) is dict and item.get("release")==resolved[ix][0])
        plat=blob(key+"-manifest.json",MAX)
        cfg=blob(key+"-config.json",MAX)
        chain=_source(item,plat,cfg)
        view=projection(resolved[ix][1])
        _local(item,len(plat),chain,view)
        views.append(digest(view))
    a,p=doc["slots"]["current"],doc["slots"]["prior"]
    need(a["release"]!=p["release"] and a["runtime_image_id"]!=p["runtime_image_id"] and
         a["platform_digest"]!=p["platform_digest"] and a["config_digest"]!=p["config_digest"]
         and blob("release-set.json",32<<10)==raw and ctrl.load()==expected and ctrl.boot_id()==b.boot
         and release(ctrl)==resolved and views==[digest(projection(row[1])) for row in resolved]
         and int(wall()) < doc["expires"] and 0<=mono()-started<=cache.WITNESS_NS)
    return cache.VerifiedLocalImages(digest(b.current()),workload,started,hashlib.sha256(raw).hexdigest(),
                                     a["release"],a["runtime_image_id"],p["release"],p["runtime_image_id"],
                                     a["platform_digest"],p["platform_digest"])


def retained_image_reader(ctrl, lease=None):
    """Fixed provider capability for the managed Storage broker only. No path, test flag, command or key in its wire interface."""
    def read(b,workload):
        need(type(b) is cache.RegisteredCache and b.realm=="managed-single-host" and b.root==cache.ROOT
             and b.owner==os.getuid()==os.geteuid()==0)
        return _read(ctrl,b,workload,blob=lambda name,limit:trusted_file(ROOT/name,limit),
                     verify=_signature,release=_released,projection=_projection,lease=lease)
    return cache.VerifiedImageReader(read)


def _match_existing_key(specific, existing, principal, namespace, existing_principal, existing_namespace):
    """Additional explicitly authorized namespace, same physical enrolled public key; never derive an implicit grant."""
    def pin(raw, p, n):
        prefix=(p+' namespaces="'+n+'" ssh-ed25519 ').encode("ascii")
        need(type(raw) is bytes and raw.startswith(prefix) and re.fullmatch(rb"[A-Za-z0-9+/]{68}\n",raw[len(prefix):]))
        return raw[len(prefix):]
    need(pin(specific,principal,namespace)==pin(existing,existing_principal,existing_namespace))
