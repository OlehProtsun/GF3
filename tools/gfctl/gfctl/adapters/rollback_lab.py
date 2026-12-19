"""Image-only rollback in the owned portable fixture. Never selects a Docker host, restores a DB or runs Down.
Retained OCI platform/config/layer bytes are real; the application capabilities below are the *synthetic*
employee/notes fixture, not evidence about two actual GF3 runtime images. Unknown adapters fail closed.
"""
from contextlib import closing
import hashlib
import hmac
import os
import secrets
import sqlite3
import tempfile
import time
from pathlib import Path

from gfctl.contracts import digest
from gfctl.core import backup, migrations
from gfctl.core.backup_fs import private, new_file, sync_dir, write_json
from gfctl.core.lab import Blocked, Recovery, atomic_json, open_lab
from gfctl.core.release import canonical, parse_json
from gfctl.core.release_sequence import WRITE_BOUNDARY, project_release, split_image_rollback
from .release_cli import ReleaseAdapter, _open, insist
from .release_lab import OLD_SHA, NEW_SHA, M0, M1, connect

PROOF="rollback-isolated-proof.json"
SOURCE="portable synthetic OCI/SQLite lab (not installed GF3/Docker)"
CHECKS=["independent-pins","schema-history","read","write-commit-second-reader","media","worker-commit"]
LIFETIME=86400


def old_contract(l):
    # Revalidate the retained manifest, issuer, latest exact CI, config and every OCI layer.
    l.verify_pins()
    pkg=private(l.artifacts/l.old[7:]/"blobs", True)
    man=parse_json(private(pkg/l.old[7:]).read_bytes())
    cfg_digest=man["config"]["digest"]
    cfg=parse_json(private(pkg/cfg_digest[7:]).read_bytes())
    value=cfg["config"]["Labels"].get("org.gfctl.synthetic.runtime-contract")
    insist(isinstance(value,str),"Prior image is missing an independently checkable runtime contract.")
    v=parse_json(value.encode())
    insist(v.get("format")=="gfctl-synthetic-app/1","Unknown prior fixture runtime.")
    return cfg_digest,v


def state_evidence(l):
    phases=[r[2] for r in l._journal()]
    parsed=project_release(phases=phases,journal_verified=l.journal_ok(phases=phases))
    insist(parsed["journal_verified"] and parsed["durable_write_boundary"] is True,
           "Write-boundary journal or ownership uncertain; preserve current data.")
    insist(split_image_rollback(phases)[1] is None,"An image rollback was already attempted; inspect the retained operation.")
    s=l.state()
    insist(s["owner"]=="v2" and not s["foreign_writer"] and s["active"]==l.new,
           "Prior rollback target is not the measured active release, or conflicting writer.")
    # Only a successfully completed, independently healthy release, or the explicitly
    # fenced post-marker recovery state may be considered. A partial live writer cannot.
    complete=(l.has("healthy") and l.has("completed") and s["writers"]==s["ingress"]==s["admit"]==s["workers"]==1
              and not s["boot_fenced"])
    fenced=l.fenced()
    insist(complete or fenced,"Unproved active/fenced state; preserve current data.")
    data=private(l.path.parent,True)
    private(data/backup.DB)
    media=data/backup.MEDIA
    if os.path.lexists(media):
        private(media,True)
        files=list(media.iterdir())
        insist(len(files)<=256,"Synthetic rollback media inventory exceeds owned fixture budget")
        for f in files:
            private(f)
            insist(f.stat().st_size<=16*1024*1024,"Unexpected media size")
    cfg,v=old_contract(l)
    with closing(connect(l.path,ro=True)) as c:
        c.execute("BEGIN")
        schema=migrations.schema_stamp(c)
        history=migrations.read_history(c)
        insist(c.execute("PRAGMA integrity_check").fetchall()==[("ok",)]
               and c.execute("PRAGMA foreign_key_check").fetchone() is None,"Integrity or foreign-key failure.")
        insist(not migrations.doctor_lock(c)["blocking"],"Unknown EF lock; no rollback writes permitted.")
    insist(v.get("schema")==schema and v.get("history")==history,
           "Prior image rejects current schema/history; retain all data and qualify a forward fix.")
    insist(v.get("program")=="employee-notes/1" and history==[M0,M1],
           "No qualified app read/write/media/worker probe for this earlier runtime.")
    b=l.binding()
    return {"source":SOURCE,"stage":l.plan.seal(),"instance":l.target,"release_operation":l.operation,
            "current_digest":l.new,"prior_digest":l.old,"prior_config":cfg,
            "current_schema":schema,"history":migrations.history_stamp(history),"volume":b.volume_id,
            "data":b.database,"media":b.media,"host_config":b.config,
            "phase":"completed" if complete else "fenced-post-marker"}


def media_probe(lab, dest):
    src=lab.path.parent/backup.MEDIA
    if not os.path.lexists(src): return
    src=private(src,True)
    dest.mkdir(mode=0o700)
    for path in sorted(src.iterdir()):
        path=private(path)
        insist(path.stat().st_size <= 16*1024*1024,"Media probe exceeds owned miniature fixture budget.")
        with path.open("rb") as r, new_file(dest/path.name) as w:
            while chunk:=r.read(65536): w.write(chunk)
        def stamp(f):
            with f.open("rb") as reader: return hashlib.file_digest(reader,"sha256").digest()
        insist(stamp(dest/path.name)==stamp(path),"Media readback failed on isolated copy.")


def qualify(root):
    root=Path(root);lab=_open(root)
    with lab.lock():
        before=state_evidence(lab)
        with tempfile.TemporaryDirectory(prefix="rollback-copy-",dir=lab.root) as d:
            copy=Path(d)/backup.DB
            with new_file(copy): pass
            with closing(connect(lab.path,ro=True)) as src, closing(connect(copy)) as dst: src.backup(dst)
            media_probe(lab,Path(d)/backup.MEDIA)
            with closing(connect(copy,ro=True)) as reader:
                insist(migrations.schema_stamp(reader)==before["current_schema"] and
                       migrations.history_stamp(migrations.read_history(reader))==before["history"] and
                       reader.execute("SELECT id,marker FROM employee ORDER BY id LIMIT 1").fetchone(),
                       "Earlier runtime failed private startup or employee read.")
            # Two independent SQLite connections prove successful writes and a worker turn on the COPY.
            # Nothing here writes into or replaces the actual active data volume.
            for kind in ("request","worker"):
                value="rollback-copy-"+kind+"-"+secrets.token_hex(16)
                with closing(connect(copy)) as writer,writer:
                    writer.execute("INSERT INTO lab_notes(message) VALUES(?)",(value,))
                with closing(connect(copy,ro=True)) as reader:
                    insist(reader.execute("SELECT count(*) FROM lab_notes WHERE message=?",(value,)).fetchone()==(1,),
                           "Independent readback did not find the committed probe.")
        insist(state_evidence(lab)==before,"Active data changed during isolation; qualify a new copy.")
        p={"format":"gfctl-rollback-probe/1","checked_at":time.time(),"basis":before,"checks":CHECKS}
        atomic_json(root/PROOF,{"payload":p,"mac":hmac.digest(lab.key,b"rollback-proof\0"+canonical(p),"sha256").hex()})
        return {"source":SOURCE,"qualification":"image-only, synthetic fixture","checks":CHECKS,
                "prior_digest":lab.old,"current_schema":before["current_schema"],"proof":digest(p),"production_authorized":False}


def require_proof(root,lab):
    basis=state_evidence(lab)
    if not os.path.lexists(root/PROOF): raise Blocked("No independent rollback probe. Run rollback qualify on a new private copy.")
    doc=backup.read_json(private(root/PROOF)); p=doc.get("payload")
    insist(isinstance(p,dict) and isinstance(doc.get("mac"),str) and
           hmac.compare_digest(hmac.digest(lab.key,b"rollback-proof\0"+canonical(p),"sha256").hex(),doc["mac"]),
           "Invalid rollback probe envelope.")
    insist(p.get("format")=="gfctl-rollback-probe/1" and p.get("basis")==basis and p.get("checks")==CHECKS
           and isinstance(p.get("checked_at"),(float,int)) and 0<=time.time()-p["checked_at"]<=LIFETIME,
           "Rollback evidence expired or volume, current image, DB, media, schema or host changed. Requalify.")
    return p


class RollbackAdapter:
    supported={"rollback":"replace-image-only"}
    def __init__(self,root):self.root=Path(root)
    def observe(self):
        return require_proof(self.root,_open(self.root))["basis"]
    def target(self,action,marker):
        insist(action=="rollback","Unknown rollback action")
        lab=_open(self.root);proof=require_proof(self.root,lab)
        return {"host_id":marker["host_id"],"instance":marker["instance"],"component":"qualified-rollback-fixture",
                "state":"replace-image-only","sha":OLD_SHA,"platform_digest":lab.old,"replaces":lab.new,
                "database_action":"none","source":SOURCE,"proof":digest(proof),"basis":proof["basis"]}

    def execute(self,action,op,target):
        lab=_open(self.root)
        receipt=ReleaseAdapter(self.root)._receipt(op)
        with lab.lock():
            insist(target==self.target(action,open_lab(self.root)),"Rollback plan changed; no action.")
            if os.path.lexists(receipt): raise Recovery("Rollback attempt already recorded; do not replay.")
            write_json(receipt,{"operation":op,"stage":lab.plan.seal(),"target":digest(target)})
            sync_dir(self.root)
            mark="rollback:"+op+":"
            lab.event(mark+"intent")
            try:
                lab.set(ingress=0,admit=0,signalr=0,tx=0,restart=0,workers=0,writers=0,deliveries=0,boot_fenced=1)
                insist(lab.fenced(),"Writers not fenced; cannot change image.")
                now=lab.binding();subject=target["basis"]
                insist((now.volume_id,now.media,now.database)==(subject["volume"],subject["media"],subject["data"]),
                       "Final active volume, data or media differs from independently tested state.")
                lab.verify_pins()
                # No host/app process may write before its own durable write boundary.
                lab.event(mark+WRITE_BOUNDARY)
                insist(lab.journal_ok() and lab.has(mark+WRITE_BOUNDARY),"Rollback marker not durable.")
                lab.set(active=lab.old,writers=1)
                with closing(connect(lab.path,ro=True)) as c:
                    insist(migrations.schema_stamp(c)==subject["current_schema"] and
                           c.execute("SELECT count(*) FROM lab_notes").fetchone() is not None, "Image-only readback failed.")
                lab.set(ingress=1,admit=1,restart=1,boot_fenced=0,workers=1)
                lab.event(mark+"complete")
                insist(self.reconcile(op,target),"Rollback image/data receipt did not reconcile.")
            except Exception:
                lab.set(ingress=0,admit=0,signalr=0,tx=0,restart=0,workers=0,writers=0,deliveries=0,boot_fenced=1)
                raise
            return {"source":SOURCE,"effect":"image-only; current DB and media retained","image_digest":lab.old,
                    "before_sha":NEW_SHA,"after_sha":OLD_SHA,"writes_may_resume_recorded":True,
                    "restored_database":False,"down_executed":False,"production_authorized":False}

    def reconcile(self,op,target):
        lab=_open(self.root); receipt=ReleaseAdapter(self.root)._receipt(op)
        if not receipt.is_file() or backup.read_json(private(receipt)) != {
             "operation":op,"stage":lab.plan.seal(),"target":digest(target)}:return False
        mark="rollback:"+op+":"
        phases=[r[2] for r in lab._journal()]
        parsed=split_image_rollback(phases)
        if not (parsed and parsed[1]=={"operation":op,"phase":"complete"} and lab.journal_ok(phases=phases)
                and project_release(phases=phases,journal_verified=True)["durable_write_boundary"] is True): return False
        state=lab.state(); binding=lab.binding();b=target["basis"]
        return state["active"]==lab.old==target["platform_digest"] and state["writers"]==state["ingress"]==1 and (
            binding.volume_id,binding.media,binding.database)==(b["volume"],b["media"],b["data"])
