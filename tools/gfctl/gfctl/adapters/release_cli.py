"""Bridge the isolated release scenario to persistent plan/consent/apply.

stage builds/qualifies once. All later processes reopen only this marked lab's same
child, private synthetic issuer, immutable pins, sealed migration proof and database.
There is no way here to select an existing GF volume, host, image URI or credential.
"""
from __future__ import annotations

from contextlib import closing
from dataclasses import asdict
import hmac
import os
from pathlib import Path
import re
import time

from gfctl.contracts import digest
from gfctl.core import backup, migrations
from gfctl.core.backup_fs import new_file, no_links, private, sync_dir, write_json
from gfctl.core.lab import Blocked, Recovery, open_lab
from gfctl.core.release import HostBinding, ReleasePlan, canonical, fingerprint
from .release_lab import LabRelease, NEW_SHA, OLD_SHA, M1, connect

INDEX = "sealed-release-stage.json"
KEY = "synthetic-release-issuer.bin"
CLAIM = "release-stage-intent.json"


def insist(ok, message):
    if not ok:
        raise Blocked(message)


def lab_root(root):
    root=Path(root)
    open_lab(root)
    return private(no_links(root),True)


def stage(root):
    """Call only from an explicit rehearsal action; never from plan/status/constructor."""
    root=lab_root(root)
    marker=open_lab(root)
    if os.path.lexists(root/INDEX):
        return ReleaseAdapter(root).stage_status()
    # Durable one-shot claim: a second session cannot build a second active target. No stale takeover.
    if os.path.lexists(root/CLAIM):
        raise Recovery("incomplete release rehearsal; inspect the retained lab, do not replay")
    write_json(root/CLAIM,{"instance":marker["instance"],"kind":"synthetic-rehearsal"})
    sync_dir(root)
    l=LabRelease(private(root/"work",True))
    l.step("prepared",l.prepare)
    with new_file(root/KEY) as f:
        f.write(l.key)
        f.flush()
        os.fsync(f.fileno())
    # No key or external data is in the candidate or any publicly returned record.
    payload={"version":1,"instance":marker["instance"],"host_id":marker["host_id"],"child":l.root.name,
             "old":l.old,"new":l.new,"operation":l.operation,"plan":asdict(l.plan),
             "rehearsal":l.prepared_rehearsal,"original":l.original,"schema":l.enrolled_schema,
             "media":l.media_hash,"ci":l.trusted_ci,"manifest":l.manifest,"host_proof":l.migration_proof,
             "timings":l.timings,"loopback_reads":l.registry_reads,"loopback_bytes":l.registry_bytes}
    # Publication is exclusive; no slot is reset to a baseline on a second invocation.
    write_json(root/INDEX,{"payload":payload,"mac":hmac.digest(l.key,b"release-stage\0"+canonical(payload),"sha256").hex()})
    sync_dir(root)
    return ReleaseAdapter(root).stage_status()


def _open(root):
    root=lab_root(root)
    marker=open_lab(root)
    if not os.path.lexists(root/INDEX):
        if os.path.lexists(root/CLAIM):
            raise Recovery("release rehearsal has no completed signed stage")
        raise Blocked("no prepared release; run deploy rehearse in this lab first")
    key=private(root/KEY).read_bytes()
    insist(len(key)==32,"isolated synthetic issuer unavailable")
    record=backup.read_json(private(root/INDEX))
    p=record["payload"]
    insist(isinstance(record.get("mac"),str) and hmac.compare_digest(
        hmac.digest(key,b"release-stage\0"+canonical(p),"sha256").hex(),record["mac"]),"stage envelope differs")
    insist(p["version"]==1 and p["instance"]==marker["instance"] and p["host_id"]==marker["host_id"]
            and re.fullmatch(r"gfctl-release-[a-zA-Z0-9_-]{6,32}",p["child"]),"stage host or child mismatch")
    l=LabRelease.__new__(LabRelease)  # intentionally no fresh construction, initialization, build or rehearsal
    l.root=private(no_links(root/"work"/p["child"]),True)
    l.target=l.root.name
    l.vault,l.volumes,l.artifacts=(private(l.root/s,True) for s in ("vault","volumes","artifacts"))
    l.sql,l.anchor,l.lockfile=(private(l.root/s) for s in ("operation.db","journal-anchor.db","mechanism.db"))
    l.key,l.old,l.new,l.operation=key,p["old"],p["new"],p["operation"]
    l.registry,l.target_builds=None,1
    l.plan=ReleasePlan(**{**p["plan"],"binding":HostBinding(**p["plan"]["binding"])})
    l.enrolled_schema,l.media_hash,l.migration_proof,l.prepared_rehearsal=p["schema"],p["media"],p["host_proof"],p["rehearsal"]
    l.original,l.trusted_ci,l.manifest=p["original"],p["ci"],p["manifest"]
    l.mechanical_writer_rights={"v1":False,"v2":True}
    l.started,l.cpu_start=time.monotonic(),time.process_time()
    l.timings=dict(p["timings"])
    l.registry_reads,l.registry_bytes=p["loopback_reads"],p["loopback_bytes"]
    l.freeze_time=l.ingress_time=l.approval_start=l.ref=l.final=l.final_hash=l.fault=None
    l.recorded_phases=[row[2] for row in l._journal()]
    return l


def healthy_existing(l):
    with closing(connect(l.path,ro=True)) as c:
        return (c.execute("PRAGMA integrity_check").fetchall()==[("ok",)]
                and c.execute("PRAGMA foreign_key_check").fetchone() is None
                and migrations.schema_stamp(c)==l.migration_proof["targetSchema"]
                and migrations.history_stamp(migrations.read_history(c))==l.migration_proof["targetHistory"])


class ReleaseAdapter:
    supported={"deploy":"activate-qualified-fixture"}

    def __init__(self,root):
        self.root=lab_root(root)

    def stage_status(self):
        l=_open(self.root)
        insist(l.journal_ok() and l.has("prepared"),"release journal missing or inconsistent")
        return {"source":"isolated persistent release rehearsal","stage":l.plan.seal(),
                "sha":NEW_SHA,"image_digest":l.new,"target_builds":l.target_builds,
                "phase":"completed" if l.has("completed") else "partial" if l.has("intent:approved") else "prepared",
                "rehearsal":l.prepared_rehearsal,"production_authorized":False}

    def observe(self):
        l=_open(self.root)
        l.verify_pins()
        status=self.stage_status()
        state=l.state()
        insist(status["phase"]!="partial","partial release; inspect recovery before any new action")
        if status["phase"]=="prepared":
            insist(l.binding()==l.plan.binding and 0<=time.time()-l.plan.prepared_at<=86400,
                    "rehearsal stale, host DB/media/identity changed, or clock uncertain")
        else:
            insist(l.has("healthy") and state["active"]==l.new and state["writers"]==1 and state["ingress"]==1 and healthy_existing(l),
                    "completed journal does not match live fixture")
        return {"source":"release-fixture","phase":status["phase"],"stage":status["stage"],
                "current_release":OLD_SHA if state["active"]==l.old else NEW_SHA,
                "active_digest":state["active"],"active_db":l.binding().database,
                "host_evidence":fingerprint(vars(l.binding())),"writer_count":state["writers"]}

    def target(self,action,marker):
        insist(action=="deploy","no verified rollback compatibility; old database is never overwritten")
        s=self.observe()
        l=_open(self.root)
        return {"host_id":marker["host_id"],"instance":marker["instance"],"component":"qualified-release-fixture",
                "state":"no-op" if s["phase"]=="completed" else self.supported[action],"sha":NEW_SHA,
                "platform_digest":l.new,"migration_plan":l.plan.migration_digest,"rehearsal":l.prepared_rehearsal,
                "stage":s["stage"]}

    def _receipt(self,op):
        insist(isinstance(op,str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,62}",op),"invalid operation")
        return self.root/("release-op-"+op+".json")

    def execute(self,action,op,target):
        marker=open_lab(self.root)
        insist(self.target(action,marker)==target,"release target or readiness changed")
        p=self._receipt(op)
        if os.path.lexists(p):
            if self.reconcile(op,target):
                return {"source":"isolated-release","effect":"already attested"}
            raise Recovery("existing release receipt is uncertain; do not replay")
        l=_open(self.root)
        write_json(p,{"operation":op,"stage":l.plan.seal(),"target":digest(target)})
        sync_dir(self.root)
        if target["state"]=="no-op":
            return {"source":"isolated-release","effect":"already-active","after_sha":NEW_SHA,"image_digest":l.new,
                    "health":"observed healthy","rollback_available":False}
        # Engine checked the operator, OUTER plan digest/expiry and single-use consent under its lock.
        # Inner runner rechecks host-specific stage, immutable blobs, freshness, DB/media, and checkpoint.
        result=l.run(staged_consent={"accepted":True,"plan":l.plan.seal(),"time":time.time()})
        if result["outcome"]!="COMPLETE":
            raise Recovery("release stopped: "+(result["error"] or result["outcome"]))
        return {"source":"isolated-release","before_sha":OLD_SHA,"after_sha":NEW_SHA,"image_digest":l.new,
                "migration_ids":[M1],"backup":result["copy_manifest"],"health":"loopback healthy",
                "downtime_seconds":result["timings_seconds"]["ingress_unavailable"],"rollback_available":False,
                "writes_may_resume_recorded":True,"target_builds":l.target_builds,"release_operation":l.operation}

    def reconcile(self,op,target):
        p=self._receipt(op)
        if not os.path.lexists(p):
            return False
        l=_open(self.root)
        receipt=backup.read_json(private(p))
        if (receipt!={"operation":op,"stage":l.plan.seal(),"target":digest(target)}
                or not l.journal_ok() or not all(l.has(phase) for phase in ("WRITES_MAY_RESUME","healthy","completed"))):
            return False
        s=l.state()
        return s["active"]==target.get("platform_digest")==l.new and s["writers"]==1 and s["ingress"]==1 and healthy_existing(l)
