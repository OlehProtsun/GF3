"""Versioned read-only Storage and exact cleanup planning for installed services."""
import re

from gfctl.contracts import Invalid, digest, validate
from gfctl.core.lab import Blocked

SCAN=r"[0-9a-f]{32}"
OBJECT=r"gfart-[0-9a-f]{32}"
MISSING_WITNESSES={
 "fresh-workload-health":"fresh GF3 and proxy health",
 "sealed-backup-members":"a sealed backup with verified SQLite and media",
 "signed-local-images":"the signed active and rollback image inventory",
}


class StorageEvidenceBlocked(Blocked):
    def __init__(self,code):
        super().__init__("Cleanup blocked: missing "+MISSING_WITNESSES[code]+".")


def installed_storage(args,key,call):
    if not args.service:
        raise Blocked("Storage detail requires the fixed installed service; no demo fallback")
    host=args.host
    if host and call("snapshot").get("host_id")!=host:
        raise Blocked("local channel host mismatch")
    if args.backup_id is not None or args.request_id is not None:
        raise Invalid("backup and apply request IDs are not valid for Storage reads or planning")
    if key=="cleanup plan":
        if not (re.fullmatch(SCAN,args.scan_id or "") and 1<=len(args.object_id)<=16
                and len(set(args.object_id))==len(args.object_id)
                and all(re.fullmatch(OBJECT,v) for v in args.object_id)):
            raise Invalid("cleanup plan requires an exact scan ID and 1–16 distinct Storage IDs")
        expected=sorted(args.object_id)
        plan=validate(call("storage-plan",{"scan_id":args.scan_id,"ids":expected}))
        target=plan.get("target",{})
        if (plan.get("kind")!="OperationPlan" or plan.get("action")!="cleanup"
                or plan.get("environment")!="lab" or host and plan.get("host_id")!=host
                or target.get("scan_id")!=args.scan_id or target.get("ids")!=expected):
            raise Blocked("cleanup plan does not match the reviewed selection")
        return {"plan":plan,"digest":digest(plan)},0
    if key=="storage offsite":
        reply=call("offsite-observations",{})
        if not (isinstance(reply,dict) and reply.get("kind")=="gfctl.offsite-observations" and reply.get("version")==1):
            raise Blocked("unsupported offsite observations result")
        return {"schema_version":1,**reply},0 if reply.get("state")=="observed" else 7
    verb={"storage":"storage-summary","storage summary":"storage-summary",
          "storage scan":"storage-start","storage show":"storage-show",
          "storage cancel":"storage-cancel","storage history":"storage-history",
          "storage result":"storage-result"}[key]
    data={}
    if verb in ("storage-show","storage-cancel","storage-result"):
        if not re.fullmatch(SCAN,args.identifier or ""):
            raise Invalid("expected an installed Storage scan or operation ID")
        data["id"]=args.identifier
    reply=call(verb,data)
    if not isinstance(reply,dict) or reply.get("schema_version")!=1:
        raise Blocked("unsupported installed Storage result")
    return reply,{"partial":7,"unavailable":7,"failed":5,"unknown":7}.get(reply.get("state"),0)
