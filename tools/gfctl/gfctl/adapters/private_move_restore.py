"""One pinned private F staging job on an enrolled destination B. Never promotes a volume or writer."""
from __future__ import annotations

import json
from pathlib import Path

from gfctl.adapters import cold_selection_claim as claim, installed_identity as ii
from gfctl.adapters import cutover_authority as ca
from gfctl.adapters.installed_backup import IndependentRecovery
from gfctl.contracts import digest, utc
from gfctl.core import backup, op_pages
from gfctl.core.backup_fs import private
from gfctl.core.lab import Blocked, Recovery, read_private

ACTION = "private-move-restore"
BASE_REF_KEYS = {"request_id", "plan_sha256", "restore_uid", "claim_sha256"}
REF_KEYS = BASE_REF_KEYS | {"stage_grant_sha256"}
GRANT = claim.POLICY/"stage-authorization.json"
GRANT_SIG = claim.POLICY/"stage-authorization.sig"
GRANT_KIND = "gfctl-disposable-private-stage-authorization/1"
GRANT_SCOPE = "restore-exact-final-to-fresh-private-volume-no-activation"
GRANT_READBACK = {"request_id","plan_sha256","authority_epoch","destination_boot","destination_installation",
                  "destination_volume","restore_uid","rehearsal_sha256","final_selection_sha256",
                  "source_fence_sha256","cold_point_sha256","review_sha256"}
GRANT_FIELDS = GRANT_READBACK | {"kind","scope","claim_sha256","issued_at","expires_at"}


def need(ok):
    if not ok:
        raise Blocked("no matching enrolled private move staging claim")


def ref_from(record,grant=None):
    ref={k:record[k] for k in BASE_REF_KEYS-{"claim_sha256"}} | {"claim_sha256":digest(record)}
    if grant is not None:
        ref["stage_grant_sha256"]=grant
    return ref


def internal_request(ref):
    # Reissuing a grant cannot change the prior durable job identity or release its latch.
    return "d05-private-"+digest({"purpose":ACTION, **{k:ref[k] for k in BASE_REF_KEYS}})[:32]


def active_authorization(root,marker,doc):
    """The claim intends review only. A matching, separately signed grant permits one fresh private restore."""
    boot=ii.boot_id()
    need(doc["destination_boot"]==boot and utc(doc["recorded_at"])<=claim.now()<utc(doc["expires_at"]))
    v=claim.verify(root,marker,boot,doc["restore_uid"],doc["request_id"],doc["plan_sha256"])
    need({k:w for k,w in doc.items() if k!="recorded_at"}==v.record)
    claim.current(root,marker,v)
    try:
        protected=ca.protected
        key=protected(ca.PUBLIC_KEY,4096)
        raw,sig=protected(GRANT,16384),protected(GRANT_SIG,64)
        need(ca.sha(key)==v.root_proofs[ca.PUBLIC_KEY])
        ca.verify_bytes(raw,sig,key)
        g=claim.load(raw,GRANT_FIELDS)
        need(g["kind"]==GRANT_KIND and g["scope"]==GRANT_SCOPE and g["claim_sha256"]==digest(doc) and
             all(type(g[k]) is type(doc[k]) and g[k]==doc[k] for k in GRANT_READBACK))
        start,end=utc(g["issued_at"]),utc(g["expires_at"])
        need(utc(doc["recorded_at"])<=start<=claim.now()<end<=utc(doc["expires_at"]) and
             protected(GRANT,16384)==raw and protected(GRANT_SIG,64)==sig and protected(ca.PUBLIC_KEY,4096)==key)
        need(start<=claim.now()<end)
        return v.final_selection,ca.sha(raw)
    except (OSError,ValueError,TypeError,KeyError,OverflowError,RecursionError) as exc:
        raise Blocked("no valid independent, current private restore grant; the claim does not authorize staging") from exc


class PrivateMoveRestore(IndependentRecovery):
    """Reuse the stock independent Restic and materialization path, but never its H selection/receipt."""
    supported={ACTION:"stage-verified-final-to-fresh-private-volume"}

    def __init__(self,root,ref):
        need(type(ref) is dict and set(ref)==REF_KEYS and claim.matches(claim.RID,ref["request_id"])
             and all(claim.matches(claim.HEX,ref[k]) for k in ("plan_sha256","claim_sha256","stage_grant_sha256"))
             and type(ref["restore_uid"]) is int and ref["restore_uid"]>0)
        super().__init__(root,action=ACTION)
        self.ref=dict(ref)
        self.home=self.work/"installed-move-private-restic"
        self.receipt=claim.ledger(self.root)/"stage-receipt.json"

    def available(self,action):
        need(action==ACTION)
        self.profile()
        return bool(self.selected())

    def record(self):
        marker=ii.identity(self.root)
        doc=claim.claim_record(self.root,marker,self.ref["restore_uid"],self.ref["request_id"])
        need(doc is not None and ref_from(doc)=={k:self.ref[k] for k in BASE_REF_KEYS})
        return marker,doc

    def selected(self):
        marker,doc=self.record()
        point,grant=active_authorization(self.root,marker,doc)
        need(grant==self.ref["stage_grant_sha256"])
        return point

    def target(self,action,marker):
        return super().target(action,marker) | {"private_claim":self.ref.copy()}

    def materializing(self):
        return True

    def output_name(self,op):
        return "private-move-"+op

    def execute(self,action,op,target):
        # A stray receipt or interrupted attempt is not permission to overwrite
        # or re-extract any data, even if an operator still has the same plan.
        import os
        if os.path.lexists(self.receipt):
            raise Recovery("existing private staging receipt; inspect, never replace")
        return super().execute(action,op,target)

    def reconcile(self,op,target):
        # Historical readback after expiry/reboot, with no executable authority
        # and no Restic dependency/retry. Validate local raw and staged bytes.
        _,doc=self.record()
        if (target.get("private_claim")!=self.ref or
            digest(target.get("selection"))!=doc["final_selection_sha256"]):
            return False
        if not super().reconcile(op,target):
            return False
        b=backup.verify(self.home/"restores"/("drill-"+op),target["manifest"])
        e=read_private(self.receipt,limit=16384)["evidence"]
        want={"backup":target["backup_id"],"snapshot":target["selection"]["snapshot"],"manifest":target["manifest"],
              "captured_at":target["selection"]["captured_at"],"stage":"VERIFIED","full_media":True,
              "application_started":False,"external_offsite":False,"independent_lab_disk":True,
              "restore_tested":False,"bytes":sum(x["size"] for x in b["files"]),"files":len(b["files"]),
              "private_volume":self.output_name(op)}
        if not all(type(e.get(k)) is type(v) and e[k]==v for k,v in want.items()):
            return False
        dst=private(self.work/"installed-restores"/self.output_name(op),True)
        media=private(dst/backup.MEDIA,True)
        return (dst.stat().st_dev==media.stat().st_dev==self.work.stat().st_dev and
                {x.name for x in dst.iterdir()}=={backup.DB,backup.MEDIA}
                and {x.name for x in media.iterdir()}=={Path(f["name"]).name for f in b["files"][1:]})


def job(service,ref):
    rid=internal_request(ref)
    actor="uid-"+str(ref["restore_uid"])
    with service.db() as db:
        head=op_pages.show(db,rid,actor)
        if not head.get("operation_id"):
            # Detect conflicts with the derived internal ID instead of treating them as an unused claim.
            if op_pages.resolve(db,rid):
                raise Recovery("private staging request is occupied; do not retry")
            return None
        row=db.execute("SELECT body FROM events WHERE op=? ORDER BY seq LIMIT 1",(head["operation_id"],)).fetchone()
        result=(json.loads(row[0]).get("result") or {}) if row else {}
        target=result.get("target") or {}
        full=target.get("private_claim")
        if (result.get("action")!=ACTION or type(full) is not dict or set(full)!=REF_KEYS or
            not claim.matches(claim.HEX,full["stage_grant_sha256"]) or {k:full[k] for k in BASE_REF_KEYS}!=ref):
            raise Recovery("private stage intent disagrees with the historical one-use claim; do not retry")
        return head,target,full


def observe(service,doc):
    public=claim.summary(doc)
    ref=ref_from(doc)
    found=job(service,ref)
    if found is None:
        return public
    head,target,full=found
    out=public | {"state":head["state"],"restore_dispatched":True,
                  "restore_operation_id":head["operation_id"],"restored_private_volume":None}
    if head["state"] in {"SUCCEEDED","RECONCILED"}:
        # Success is read back from disk, never taken from an ACK or journal field alone.
        adapter=service.engine(ACTION,full).adapter
        try:
            valid=not head["event"].get("detail_omitted") and adapter.reconcile(head["operation_id"],target)
            receipt=read_private(adapter.receipt,limit=16384) if valid else None
            valid=isinstance(receipt,dict)
            if valid:
                e=receipt["evidence"]
                valid=(e["application_started"] is False and e["independent_lab_disk"] is True and e["stage"]=="VERIFIED"
                       and all(type(e[k]) is int and e[k]>0 for k in ("bytes","files")))
        except (OSError,ValueError,TypeError,KeyError,Blocked):
            valid=False
        if not valid:
            return out | {"state":"RECOVERY_REQUIRED","reason":"private artifact readback missing or different"}
        return out | {"state":"PRIVATE_STAGED","restored_private_volume":e["private_volume"],
                      "restore_event_sha256":digest(head["event"]),"restore_receipt_sha256":digest(receipt),
                      "data_only":True}
    return out


def stage(service,uid,rid,plan):
    marker=claim.bindings(service,uid)
    need(claim.matches(claim.RID,rid) and claim.matches(claim.HEX,plan))
    with service.mutex:
        doc=claim.claim_record(service.root,marker,uid,rid)
        need(doc is not None and doc["plan_sha256"]==plan)
        ref=ref_from(doc)
        if job(service,ref) is None:
            # The stock job writes intent atomically before queueing execution.
            # The request is derived; it cannot change on reconnect or re-plan.
            _,grant=active_authorization(service.root,marker,doc)
            proposal=service.plan(uid,ACTION,ref_from(doc,grant))
            ack=service.submit(uid,proposal,internal_request(ref),digest(proposal))
            return claim.summary(doc) | {"state":"ACCEPTED","restore_dispatched":True,
                                        "restore_operation_id":ack["operation_id"],"restored_private_volume":None}
    return observe(service,doc)


def status(service,uid,rid):
    marker=claim.bindings(service,uid)
    need(claim.matches(claim.RID,rid))
    with service.mutex:
        doc=claim.claim_record(service.root,marker,uid,rid)
    return claim.not_recorded(rid) if doc is None else observe(service,doc)
