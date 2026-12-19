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
import sqlite3
import time

from gfctl.contracts import digest, utcnow
from gfctl.core import backup, migrations
from gfctl.core.backup_fs import new_file, no_links, private, sync_dir, write_json
from gfctl.core.lab import Blocked, Recovery, open_lab
from gfctl.core.release import HostBinding, ReleasePlan, canonical, fingerprint
from gfctl.core.release_sequence import WRITE_BOUNDARY, project_release
from .release_lab import LabRelease, NEW_SHA, OLD_SHA, M1, connect
from .release_receipts import copy_summary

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
    profile_file=root/"release-fixture-profile.json"
    same=False
    if os.path.lexists(profile_file):
        profile=backup.read_json(private(profile_file))
        insist(profile=={"instance":marker["instance"],"new_fixture":"same-schema"},"invalid initial test fixture profile")
        same=True
    l=LabRelease(private(root/"work",True),same_schema=same)
    l.step("prepared",l.prepare)
    with new_file(root/KEY) as f:
        f.write(l.key)
        f.flush()
        os.fsync(f.fileno())
    # No key or external data is in the candidate or any publicly returned record.
    payload={"version":1,"instance":marker["instance"],"host_id":marker["host_id"],"child":l.root.name,
             "same_schema":l.same_schema,"old":l.old,"new":l.new,"operation":l.operation,"plan":asdict(l.plan),
             "rehearsal":l.prepared_rehearsal,"original":l.original,"schema":l.enrolled_schema,
             "media":l.media_hash,"ci":l.trusted_ci,"manifest":l.manifest,"host_proof":l.migration_proof,
             "timings":l.timings,"loopback_reads":l.registry_reads,"loopback_bytes":l.registry_bytes,
             "rehearsal_copy":l.rehearsal_copy}
    # Publication is exclusive; no slot is reset to a baseline on a second invocation.
    write_json(root/INDEX,{"payload":payload,"mac":hmac.digest(l.key,b"release-stage\0"+canonical(payload),"sha256").hex()})
    sync_dir(root)
    return ReleaseAdapter(root).stage_status()


def _open(root, *, inspect_only=False):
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
    l.sql,l.anchor,l.lockfile=(l.root/s for s in ("operation.db","journal-anchor.db","mechanism.db"))
    for filepath in (l.sql,l.anchor,l.lockfile):
        try:
            private(filepath)
        except FileNotFoundError:
            if not inspect_only:
                raise
    l.same_schema=p.get("same_schema",False)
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
    l.rehearsal_copy = p.get("rehearsal_copy")
    l.failed_phase = None
    l.recorded_phases=[] if inspect_only else [row[2] for row in l._journal()]
    return l

def rehearsal_copy(lab):
    """The already verified rehearsal source is never represented as the final point."""
    known = lab.rehearsal_copy
    absent = {"state":"unavailable","id":None,"kind":"regular-dr","manifest_digest":None,
              "captured_at":None,"source_schema":None}
    if not isinstance(known,dict) or not re.fullmatch(r"gf-[a-f0-9]{32}",str(known.get("id"))):
        return absent
    try:
        manifest = backup.verify(lab.vault / known["id"],known["manifest_digest"])
        if manifest["backup_type"] != "regular-dr" or copy_summary(manifest,known["manifest_digest"]) != known:
            return absent
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error):
        return absent
    return {**known,"state":"verified"}

def unobserved_release(state):
    return {**project_release(),"source":"isolated synthetic release journal / SQLite readback",
            "observed_at":utcnow(),"stage_state":state,"release_operation":None,"active_digest":None,
            "active_schema":None,"active_history_tip":None,"observed_schema_digest":None,"maintenance_active":None,"synthetic_user_rows":None,"synthetic_startup_rows":None,
            "final_copy":{"state":"not_created" if state=="not-prepared" else "unknown","id":None,"kind":"pre-release",
                          "manifest_digest":None,"captured_at":None,"source_schema":None},
            "previous_image_digest":None,"previous_image_compatible_with_active_schema":None,
            "previous_image_compatibility_schema":None,"rollback_image_allowed":False,
            "previous_image_compatibility_evidence":"not qualified against the observed active schema"}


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

    def inspect_release(self, *, operation_id=None, operation_target=None):
        """Read-only, including on an uncertain or partially unavailable journal."""
        root=lab_root(self.root)
        if not os.path.lexists(root/INDEX):
            return unobserved_release("interrupted-stage" if os.path.lexists(root/CLAIM) else "not-prepared")
        try:
            l=_open(root,inspect_only=True)
            if operation_id is not None:
                receipt=backup.read_json(private(self._receipt(operation_id)))
                if (receipt.get("operation")!=operation_id or receipt.get("stage")!=l.plan.seal()
                        or (operation_target is not None and receipt.get("target")!=digest(operation_target))):
                    return unobserved_release("operation-not-attested")
            observed=l.recovery_evidence()
            if os.path.lexists(root/"rollback-isolated-proof.json"):
                from .rollback_lab import require_proof
                try: rollback=require_proof(root,l)
                except (Blocked,ValueError,OSError,KeyError,sqlite3.Error): pass
                else:
                    observed.update(previous_image_compatible_with_active_schema=True,rollback_image_allowed=True,
                           previous_image_compatibility_schema=observed["active_schema"],
                           previous_image_compatibility_evidence="verified private portable fixture probe "+digest(rollback))
            return {**observed,"stage_state":"attested","stage":l.plan.seal()}
        except (OSError,ValueError,TypeError,KeyError,sqlite3.Error,Blocked):
            return unobserved_release("unavailable")

    def stage_status(self):
        l=_open(self.root)
        trace=project_release(phases=l.recorded_phases,journal_verified=l.journal_ok(phases=l.recorded_phases))
        insist(trace["journal_verified"] and "prepared" in trace["completed_phases"],"release journal missing or inconsistent")
        return {"source":"isolated persistent release rehearsal","stage":l.plan.seal(),
                "sha":NEW_SHA,"image_digest":l.new,"target_builds":l.target_builds,
                "phase":"completed" if l.has("completed") else "partial" if l.has("intent:approved") else "prepared",
                "rehearsal":l.prepared_rehearsal,"rehearsal_copy":rehearsal_copy(l),"production_authorized":False}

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
        state=s["phase"]
        facts = l.recovery_evidence()
        return {"host_id":marker["host_id"],"instance":marker["instance"],"component":"qualified-release-fixture",
                "state":"no-op" if s["phase"]=="completed" else self.supported[action],"sha":NEW_SHA,
                "platform_digest":l.new,"migration_plan":l.plan.migration_digest,"rehearsal":l.prepared_rehearsal,
                "stage":s["stage"],"rehearsal_copy":rehearsal_copy(l),"final_copy":facts["final_copy"] if state=="completed"
                else {"state":"not_created","id":None,"kind":"pre-release"}}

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
                    "health":"observed healthy","rollback_available":False,"release_evidence":l.recovery_evidence()}
        # Engine checked the operator, OUTER plan digest/expiry and single-use consent under its lock.
        # Inner runner rechecks host-specific stage, immutable blobs, freshness, DB/media, and checkpoint.
        result=l.run(staged_consent={"accepted":True,"plan":l.plan.seal(),"time":time.time()})
        if result["outcome"]!="COMPLETE":
            raise Recovery("release stopped: "+(result["error"] or result["outcome"]))
        return {"source":"isolated-release","before_sha":OLD_SHA,"after_sha":NEW_SHA,"image_digest":l.new,
                "migration_ids":[] if l.same_schema else [M1],"backup":result["copy_manifest"],"health":"loopback healthy",
                "downtime_seconds":result["timings_seconds"]["ingress_unavailable"],"rollback_available":False,
                "writes_may_resume_recorded":True,"target_builds":l.target_builds,"release_operation":l.operation,
                "release_evidence":result["release_evidence"]}

    def reconcile(self,op,target):
        p=self._receipt(op)
        if not os.path.lexists(p):
            return False
        l=_open(self.root)
        receipt=backup.read_json(private(p))
        if (receipt!={"operation":op,"stage":l.plan.seal(),"target":digest(target)}
                or not l.journal_ok() or not all(l.has(phase) for phase in ("schema_data_verified",WRITE_BOUNDARY,"healthy","completed"))):
            return False
        s=l.state()
        return s["active"]==target.get("platform_digest")==l.new and s["writers"]==1 and s["ingress"]==1 and healthy_existing(l)
