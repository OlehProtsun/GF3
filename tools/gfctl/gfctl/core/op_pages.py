"""Bounded read-only views. The cursor is a verified global seq of this operation, not a row offset."""
import json
from gfctl.contracts import canonical
from gfctl.core import journal
from gfctl.core.engine import ID
from gfctl.core.lab import Blocked

MAX_EVENTS = 20
PAGE_BYTES = 22528
FINAL = {"succeeded", "failed-no-effect", "reconciled", "recovery"}
STATES = {"recovery": "RECOVERY_REQUIRED", "intent": "ACCEPTED", "started": "RUNNING",
          "progress": "RUNNING", "succeeded": "SUCCEEDED", "failed-no-effect": "FAILED_NO_EFFECT",
          "reconciled": "RECONCILED"}

def valid_id(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise Blocked("invalid operation or request id")
    return value

def bounded(body, limit=3600):
    doc=json.loads(body)
    if len(canonical(doc)) <= limit:
        return doc
    # Size budgets must never silently discard the existence of an event.
    out={k:doc[k] for k in ("kind","schema_version","seq","phase","actor","timestamp","boot_id",
                            "operation_id","request_id","checkpoint","writes")}
    result=doc.get("result")
    out.update(result={"action":result.get("action") if isinstance(result,dict) else None},
               next_action="inspect the local journal for the full record", detail_omitted=True)
    return out

def resolve(db, identity, actor=None):
    valid_id(identity)
    rows=db.execute("SELECT op FROM requests WHERE op=? OR request=?",(identity,identity)).fetchall()
    if len(rows)>1:
        raise Blocked("ambiguous request/operation identity")
    if not rows:
        return None
    op=rows[0][0]
    if actor is not None:
        row=db.execute("SELECT body FROM events WHERE op=? ORDER BY seq LIMIT 1",(op,)).fetchone()
        if not row or json.loads(row[0]).get("actor")!=actor:
            return None
    return op

def page(db, identity, cursor=0, limit=MAX_EVENTS, actor=None):
    if type(cursor) is not int or not 0<=cursor<2**63 or type(limit) is not int or not 1<=limit<=MAX_EVENTS:
        raise Blocked("invalid event cursor or page limit")
    op=resolve(db,identity,actor)
    out={"operation_id":op,"cursor":cursor,"next_cursor":cursor,"events":[],"has_more":False,
         "gap":None,"state":"UNKNOWN","terminal":False}
    if not op:
        return out
    last=db.execute("SELECT body FROM events WHERE op=? ORDER BY seq DESC LIMIT 1",(op,)).fetchone()
    head=json.loads(last[0]); out.update(state=STATES.get(head["phase"],"UNKNOWN"),terminal=head["phase"] in FINAL)
    if cursor and not db.execute("SELECT 1 FROM events WHERE op=? AND seq=?",(op,cursor)).fetchone():
        # No silent skip across a different operation, future cursor or interrupted series.
        out.update(gap={"reason":"cursor-not-in-this-operation","requested":cursor,"resume_after":0},
                   next_cursor=0,has_more=True)
        return out
    size=0
    for (body,) in db.execute("SELECT body FROM events WHERE op=? AND seq>? ORDER BY seq LIMIT ?",
                              (op,cursor,limit+1)):
        event=bounded(body); cost=len(canonical(event))
        if len(out["events"])>=limit or size+cost>PAGE_BYTES:
            out["has_more"]=True
            break
        out["events"].append(event); out["next_cursor"]=event["seq"]; size+=cost
    return out

def show(db,identity,actor=None):
    op=resolve(db,identity,actor)
    if not op:
        return {"operation_id":None,"state":"UNKNOWN","terminal":False,"event":None}
    raw=db.execute("SELECT body FROM events WHERE op=? ORDER BY seq DESC LIMIT 1",(op,)).fetchone()[0]
    head=bounded(raw,8192)
    return {"operation_id":op,"request_id":head["request_id"],"cursor":head["seq"],"event":head,
            "state":STATES.get(head["phase"],"UNKNOWN"),"terminal":head["phase"] in FINAL}

def recent(db,limit=MAX_EVENTS):
    # Ordering by the latest global sequence; never transfer full per-job histories.
    rows=db.execute("SELECT e.body FROM events e JOIN (SELECT MAX(seq) AS latest FROM events GROUP BY op) "
                    "heads ON e.seq=heads.latest ORDER BY e.seq DESC LIMIT ?",(limit,))
    return list(reversed([bounded(body,800) for (body,) in rows]))

def local(root,method,*args):
    with journal.connect(root) as db:
        return method(db,*args)
