"""Fixed view-only projection of retained installed LAB job checkpoints."""
from datetime import datetime, timezone

from gfctl import READABLE_SCHEMAS
from gfctl.contracts import utc
from gfctl.core.lab import Blocked
from gfctl.core.op_pages import MAX_EVENTS, STATES

KIND="gfctl-job-checkpoints/1"
PERIOD=15
MAX_AGE=2*PERIOD+2
HOSTS=("lab-a","lab-b")
ACTIONS=frozenset(("app-start","app-stop","app-restart","observe-health","backup","restore",
                  "offsite-upload","offsite-verify","offsite-restore","cleanup","deploy","rollback",
                  "release-rehearse","maintenance-on","maintenance-off"))
CODES={
    "accepted-before-effect":"Accepted before effect",
    "before-external-execution":"Execution started",
    "observed-effect":"Effect observed",
    "unknown-effect":"Effect unknown",
    "preflight-refused":"Preflight refused",
    "private-failure-live-unchanged":"Private failure; live state unchanged",
    "restart-readback":"Restart readback",
    "operator-readback-no-replay":"Operator readback; no replay",
    "WRITES_MAY_RESUME":"Writer boundary recorded",
}
EVENT_FIELDS={"seq","at","phase","action","code"}


def when(d):
    return d.isoformat(timespec="seconds").replace("+00:00","Z")


def bounded_key(value, keys):
    return value if type(value) is str and value in keys else None


def checked_checkpoints(doc,host,*,now=None):
    """Client validates again. A foreign, stale or newer response format is not a log source."""
    now=datetime.now(timezone.utc) if now is None else now
    if (type(doc) is not dict or set(doc)!={"kind","host_id","observed_at","events"}
        or doc["kind"]!=KIND or host not in HOSTS or doc["host_id"]!=host
        or type(doc["events"]) is not list or len(doc["events"])>MAX_EVENTS):
        raise Blocked("invalid bounded checkpoint envelope")
    when_read=utc(doc["observed_at"])
    if not -2<=(now-when_read).total_seconds()<=MAX_AGE:
        raise Blocked("checkpoint receipt is not current")
    prev=0
    for e in doc["events"]:
        if (type(e) is not dict or set(e)!=EVENT_FIELDS or type(e["seq"]) is not int
            or not prev<e["seq"]<2**63 or bounded_key(e["phase"],STATES) is None
            or (e["action"] is not None and bounded_key(e["action"],ACTIONS) is None)
            or (e["code"] is not None and bounded_key(e["code"],CODES) is None)
            or (utc(e["at"])-when_read).total_seconds()>2):
            raise Blocked("invalid bounded checkpoint event")
        prev=e["seq"]
    return doc["events"]


def checkpoint_document(rows,host,*,now=None):
    """Never copy free text, request/actor IDs, raw exceptions, or job result details."""
    now=datetime.now(timezone.utc) if now is None else now
    if type(rows) is not list or len(rows)>MAX_EVENTS:
        raise Blocked("invalid bounded checkpoint source")
    projected=[]
    for e in rows:
        if (type(e) is not dict or e.get("kind")!="OperationEvent"
            or type(e.get("schema_version")) is not int or e["schema_version"] not in READABLE_SCHEMAS
            or type(e.get("checkpoint")) is not str
            or (e.get("result") is not None and type(e["result"]) is not dict)):
            raise Blocked("unverified installed operation event")
        result=e.get("result") or {}
        projected.append({"seq":e.get("seq"),"at":when(utc(e.get("timestamp"))),
                          "phase":bounded_key(e.get("phase"),STATES),
                          "action":bounded_key(result.get("action"),ACTIONS),
                          "code":bounded_key(e["checkpoint"],CODES)})
    out={"kind":KIND,"host_id":host,"observed_at":when(now),"events":projected}
    checked_checkpoints(out,host,now=now)
    return out
