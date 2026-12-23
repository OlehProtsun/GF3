"""One fixed producer and exact-object cleanup under an enrolled single-host Storage grant; no generic cleanup endpoint."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import time

from gfctl.adapters import same_host_cache_cleanup as engine
from gfctl.adapters import single_host_storage_images as images
from gfctl.adapters import single_host_observation as obs
from gfctl.adapters import single_host_deploy as stock
from gfctl.adapters.existing_backup import BoundBackupSpace, ExistingBackup
from gfctl.adapters.installed_identity import trusted_file
from gfctl.contracts import canonical, digest
from gfctl.contracts.production_observation import machine_binding
from gfctl.core.lab import Blocked, Recovery
from gfctl.core.storage_objects import Catalog
from gfctl.core.storage_scan import filesystems

ROOT=engine.ROOT
VAULT=ROOT/"restore-verification"
GRANT=Path("/etc/gfctl/same-host-storage.json")
ROLE_KEYS=Path("/etc/gfctl/storage-owner.allowed_signers")
SITE_KEY=Path("/etc/gfctl-v2-managed-hooks/trust/site")
ROLE_NS="gfctl-v2-single-host-storage-role"
ROLE_ID="gfctl-storage-site"
SCOPE=["write-local-analysis-cache","clean-one-expired-cache"]
FIELDS={"kind","realm","machine","instance","host_id","control_review","scope","issued","expires",
        "cache_inode","volume_inode","volume_owner","vault_inode"}
ACTION="storage-clean-one"


def need(ok):
    if not ok:
        raise Blocked("no current registered same-host Storage role, cache or completed receipt")


def _role(ctrl):
    need(os.geteuid()==os.getuid()==0)
    raw=trusted_file(GRANT,8192)
    key=trusted_file(ROLE_KEYS,512)
    images._match_existing_key(key,trusted_file(SITE_KEY,512),ROLE_ID,ROLE_NS,
                               "gf3-hook-site","gf3-same-host-managed-hooks-site-v1")
    images._signed_bytes(raw,key,trusted_file(GRANT.with_suffix(".json.sig"),8192),ROLE_NS,ROLE_ID)
    g=json.loads(raw,object_pairs_hook=stock.pairs)
    m=machine_binding(trusted_file(Path("/etc/machine-id"),64))
    st=ctrl.load()
    need(type(g) is dict and set(g)==FIELDS and g["kind"]==ROLE_NS+"/1" and g["realm"]=="managed-single-host"
         and g["scope"]==SCOPE and g["machine"]==m and g["control_review"]==st["review"]
         and type(g["host_id"]) is str and re.fullmatch(r"[a-z][a-z0-9-]{0,62}",g["host_id"])
         and stock.exact(g["instance"],32) and type(g["issued"]) is type(g["expires"]) is int
         and 0<g["issued"]<=int(time.time())<g["expires"] and g["expires"]-g["issued"]<=366*86400
         and type(g["volume_owner"]) is int and 0<=g["volume_owner"]<2**32)
    for k in ("cache_inode","volume_inode","vault_inode"):
        v=g[k]
        need(type(v) is list and len(v)==2 and all(type(n) is int and n>0 for n in v))
    root=engine.anchor(ROOT)
    # This fixed private child may not itself be a bind mount/alias of protected application data.
    fd=os.open(ROOT.parent,os.O_DIRECTORY|os.O_NOFOLLOW|os.O_RDONLY|os.O_CLOEXEC)
    try:
        need(root[2]==engine.mount_id(fd) and root[0]==os.fstat(fd).st_dev)
    finally:
        os.close(fd)
    data=obs.volume()
    vs=data.path.lstat()
    vault=engine.anchor(VAULT)
    need(list(root[:2])==g["cache_inode"] and data.path==obs.DATA and vs.st_uid==g["volume_owner"]
         and [vs.st_dev,vs.st_ino]==g["volume_inode"] and list(vault[:2])==g["vault_inode"]
         and list(root[:2])!=g["volume_inode"] and root[2]==vault[2] and root!=vault and ROOT!=data.path and not ROOT.is_relative_to(data.path))
    bind=engine.RegisteredCache(ROOT,root,m,ctrl.boot_id(),g["instance"],0,st["generation"],
                                hashlib.sha256(raw).hexdigest(),"managed-single-host")
    backup=BoundBackupSpace("installed-single-host",g["host_id"],m,data.path,tuple(g["volume_inode"]),vs.st_uid,
                            VAULT,tuple(g["vault_inode"]))
    return bind,backup


@contextmanager
def _held(ctrl,fds):
    ctrl._app_locks_held(fds)
    try:
        yield
    finally:
        ctrl._app_locks_held(fds)


def _installed_parts(ctrl,fds,lease):
    # No path discovery, implicit registration, owner change, allocation or deletion.
    backup=ExistingBackup(lambda:_role(ctrl)[1])
    protected=engine.StockProtection(ctrl,backup,images.retained_image_reader(ctrl,lease),lease)
    return engine.CacheCleanup(registered=lambda:_role(ctrl)[0],host_locks=lambda:_held(ctrl,fds),observe=protected)


def _idle(ctrl):
    st=ctrl.load()
    need(st["owner"]=="v2" and st["active"] is None)
    ctrl.maintenance_idle()
    return st


def usage(ctrl):
    """Fixed observation only. No write role, catalog provisioning, mutation plan or clearance implied."""
    from gfctl.adapters.single_host_storage_usage import collect
    with ctrl.app_locks() as fds:
        state = _idle(ctrl)
        workload = obs.inventory()  # Bind /data to the actual incumbent, not merely a similarly named directory.
        volume = obs.volume()
        report = collect(volume, ctrl.state.parent)
        ctrl._app_locks_held(fds)
        need(ctrl.load() == state and obs.volume().identity == volume.identity and obs.inventory() == workload)
        return report


def view(ctrl):
    with ctrl.app_locks() as fds:
        _idle(ctrl)
        op=_installed_parts(ctrl,fds,None)
        with op._locked() as (b,cat,src,hold,same):
            op._idle(cat,b,src,hold)
            d=cat.read()
            sid=None if d["current"] is None else cat.exact(d,d["current"],src,rehash=False)["producer"]
            # No separate lock acquisition or implicit mkdir after the bound namespace check.
            items=cat.inspect_locked(d,src,registered_limit=256)
            same()
            candidates=[r for r in items if r["selectable"]]
            return {"scan":sid,"items":items,"paths":{"cache":str(ROOT)},
                    "candidate_count":len(candidates),"candidate_allocated_bytes":sum(r["allocated_bytes"] for r in candidates)}


def scan(ctrl):
    # On-demand only. Record actual capacity facts; do not inventory secrets, manufacture large filler, or clean anything.
    with ctrl.app_locks() as fds:
        state=_idle(ctrl)
        ingress=ctrl.current_v2_ingress()
        op=_installed_parts(ctrl,fds,None)
        with op._locked() as (b,cat,src,hold,same):
            op._idle(cat,b,src,hold)
            d=cat.read()
            if d["current"] is not None:
                last=cat.exact(d,d["current"],src,rehash=False)
                need(0<=int(time.time())-last["created"] and last["created"]+60<=int(time.time()))
            sid=secrets.token_hex(16)
            fs,mapping=filesystems({"system":Path("/"),"data":obs.DATA,"docker":Path("/var/lib/docker"),
                                    "cache":ROOT,"stock-state":ctrl.state.parent})
            need(set(mapping)=={"system","data","docker","cache","stock-state"})
            payload=canonical({"kind":"gfctl-v2-single-host-storage-capacity/1","scan":sid,"utc":int(time.time()),
                               "volume_roles":mapping,"filesystems":fs})
            same()
        need(ctrl.load()==state and ctrl.current_v2_ingress()==ingress)
        # publish() admits only its own fresh exact inode; previous points never get removed here.
        oid=cat.publish(sid,[payload],ttl=86400)
        return {"scan":sid,"cache":oid,"filesystems":fs,"cache_ttl_s":86400}


def plan(ctrl, scan_id, key, *, parts=_installed_parts):
    need(engine.token(engine.SID,scan_id) and engine.token(engine.OID,key))
    with ctrl.app_locks() as fds:
        _idle(ctrl)
        request=secrets.token_hex(16)
        native=parts(ctrl,fds,None).plan(scan_id,key,request)
        outer=ctrl.storage_plan(request,native["approval"],native["plan"]["issued"],fds=fds)
    return {"control":outer,"native":native["plan"],"approval":digest(outer)}


def _outcome(ctrl,row,inner,req,*,fds,reconcile):
    info=inner.result(req,row["target"])
    need(info["request"]==req and info["approval"]==row["target"] and info["replay_allowed"] is False
         and info["completed"] is True and info["state"] in {"complete","refused-no-effect"})
    result=digest(info)
    if row["status"]=="live-intent":
        if reconcile:
            ctrl.storage_finish(req,row["target"],verified=info["state"],result_sha=result,fds=fds)
    else:
        need(row["status"]==("cache-completed" if info["state"]=="complete" else "cache-refused")
             and result==row["result_sha256"])
    return info


def apply(ctrl,review,typed,*,parts=_installed_parts):
    outer,native=review["control"],review["native"]
    req=outer["request"]
    need(outer["action"]==ACTION and stock.exact(req,32) and native["request"]==req and outer["target"]==digest(native)
         and review["approval"]==digest(outer) and typed=="CLEAN "+native["object"])
    with ctrl.app_locks() as fds:
        before=ctrl.load()
        old=before["requests"].get(req)
        if old is not None:
            need(old["action"]==ACTION and old["target"]==outer["target"] and old["approval"]==review["approval"]
                 and old["status"] in {"cache-completed","cache-refused"})
            return _outcome(ctrl,old,parts(ctrl,fds,None),req,fds=fds,reconcile=False)
        pre=parts(ctrl,fds,None)
        pre.recheck(native,outer["target"])  # Untrusted/missing files are refused BEFORE the Control intent.
        ctrl.storage_begin(outer,review["approval"],fds=fds)
        lease=engine.ExactCacheLease(req,outer["target"],review["approval"],outer["ingress_sha256"],fds)
        bounded=parts(ctrl,fds,lease)
        try:
            bounded.apply(native,outer["target"])
        except (Blocked,Recovery,OSError,ValueError):
            # Durable native journal, not process status, determines whether this exact inode was removed.
            pass
        return _outcome(ctrl,ctrl.load()["requests"][req],bounded,req,fds=fds,reconcile=True)


def inspect_request(ctrl,req,*,reconcile=False,parts=_installed_parts):
    need(stock.exact(req,32) and type(reconcile) is bool)
    with ctrl.app_locks() as fds:
        state=ctrl.load(); row=state["requests"].get(req)
        if row is None:return {"request":req,"state":"not-admitted"}
        need(row["action"]==ACTION)
        outcome=_outcome(ctrl,row,parts(ctrl,fds,None),req,fds=fds,reconcile=reconcile)
        return {**outcome,"control_pending":ctrl.load()["active"]==req}
