"""Policy boundary and durable operation coordinator. Never imports app/production configuration."""
import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from gfctl import PROTOCOL, SCHEMA
from gfctl.contracts import Invalid, digest, record, utc, utcnow, validate
from gfctl.core import journal
from gfctl.core.lab import Blocked, Recovery, atomic_json, open_lab, read_private
from gfctl.core.locks import acquire, conflicts

SUPPORTED = {"app-start":"running", "app-restart":"running", "app-stop":"stopped"}
ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,62}\Z")
DONE = {"succeeded", "failed-no-effect", "reconciled"}
SUMMARY = ("before_sha","after_sha","image_digest","migration_ids","backup","duration_seconds","downtime_seconds","health","rollback_available")


def now():
    return datetime.now(timezone.utc)


def unknown_snapshot(host="none"):
    return record("StatusSnapshot", host_id=host, environment="unknown", signals={
        "health":{"source":"no-adapter","value":None,"unit":None,"observed_at":None,
                  "quality":"unknown","error":"No verified lab snapshot."}})


class FixtureAdapter:
    """Writes only fixture state; never starts/stops a host service or reads live GF."""
    supported = SUPPORTED

    def __init__(self, root):
        self.root = root

    def observe(self):
        state = read_private(self.root/"state.json")
        if (not isinstance(state,dict) or state.get("identity")!="fixture-v1" or type(state.get("generation")) is not int
            or state["generation"] < 0 or state.get("app") not in {"running","stopped"}):
            raise Recovery("lab state is incomplete")
        return state

    def execute(self, action, operation_id, target):
        old = self.observe()
        atomic_json(self.root/"state.json", {**old, "app":self.supported[action],
                    "generation":old["generation"]+1, "last_operation":operation_id})
        return {"source":"isolated-fixture","health":None}

    def reconcile(self, operation_id, target):
        s = self.observe()
        return s["last_operation"] == operation_id and s["app"] == target["state"]


class Engine:
    """The owner is a local service in the Linux adapter; clients only submit fixed requests."""
    def __init__(self, root, *, adapter=None, clock=now, boot_id=None, identity=open_lab):
        self.root = Path(root)
        self.identity = identity
        self.marker = identity(self.root)
        self.clock = clock
        self.boot = boot_id or "fixture-" + self.marker["instance"]
        self.adapter = adapter or FixtureAdapter(self.root)

    def _identity(self):
        if self.identity(self.root)!=self.marker:
            raise Blocked("selected lab identity changed")

    def snapshot(self):
        self._identity()
        if (self.root/"monitor-store.sqlite3").is_file():
            from gfctl.monitoring import read_snapshot
            return validate(read_snapshot(self.root))
        snap = self.root/"snapshot.json"
        if snap.exists():
            val=validate(read_private(snap))
            if val["kind"]!="StatusSnapshot" or val["host_id"]!=self.marker["host_id"] or val["environment"]!="lab":
                raise Blocked("snapshot identity mismatch")
            return val
        doc=unknown_snapshot(self.marker["host_id"])
        doc["environment"]="lab"
        return doc

    def _basis(self, action, actor):
        m=self.identity(self.root)
        if m != self.marker or not ID.fullmatch(actor):
            raise Blocked("invalid profile or actor")
        if action not in self.adapter.supported:
            raise Blocked("no verified executor for this action in the selected lab")
        current=self.adapter.observe()
        target = (self.adapter.target(action,m) if hasattr(self.adapter,"target") else {
            "host_id":m["host_id"], "instance":m["instance"], "component":"lab-app",
            "state":self.adapter.supported[action]})
        extra = self.adapter.preconditions() if hasattr(self.adapter, "preconditions") else {}
        return {
            "action":action,"environment":"lab","host_id":m["host_id"],"current":current,
            "target":target,
            "preconditions":{"legacy_executor":m["legacy_executor"],"network":m["network"],"current_digest":digest(current),**extra},
            "risks":(self.adapter.risks() if hasattr(self.adapter,"risks") else ["changes only the stated target in the isolated lab; inspect before retrying an unknown result"]),
            "policy":{"protocol":PROTOCOL,"adapter":type(self.adapter).__name__,"rollback":"never replace the current database; recovery copies require a new verified volume"},
            "consent":{"actor":actor,"single_use":True},
        }

    def make_plan(self, action, target=None, *, actor="local-operator"):
        base = self._basis(action, actor)
        if target is not None and target != base["target"]:
            raise Blocked("requested target differs from resolved lab identity")
        start=self.clock().astimezone(timezone.utc)
        return validate({"kind":"OperationPlan", "schema_version":SCHEMA, "timestamp":start.isoformat(),
                         "expires_at":(start+timedelta(minutes=5)).isoformat(), "id":uuid.uuid4().hex, **base})

    def check_plan(self,plan,*,actor="local-operator"):
        validate(plan)
        if plan["kind"]!="OperationPlan" or plan["schema_version"]!=SCHEMA:
            raise Blocked("unsupported mutation schema")
        clock=self.clock()
        if not utc(plan["timestamp"]) <= clock < utc(plan["expires_at"]) or utc(plan["expires_at"])-utc(plan["timestamp"])>timedelta(minutes=5):
            raise Blocked("stale or future plan; replan")
        expected=self._basis(plan["action"],actor)
        if set(plan)!=set(expected)|{"kind","schema_version","id","timestamp","expires_at"} or any(plan[k]!=v for k,v in expected.items()):
            raise Blocked("live identity, policy, consent or precondition changed; replan")
        return True

    def events(self, operation_id):
        self._identity()
        if not isinstance(operation_id,str) or not ID.fullmatch(operation_id):
            raise Blocked("invalid operation id")
        with journal.connect(self.root) as db:
            row=db.execute("SELECT op FROM requests WHERE request=?",(operation_id,)).fetchone()
            return journal.events(db,row[0] if row else operation_id)

    def history(self):
        self._identity()
        with journal.connect(self.root) as db:
            items={}
            for event in journal.events(db):
                items[event["operation_id"]]=event
            return list(items.values())

    def _event(self, db, op, req, actor, phase, *, checkpoint, result=None, next_action=None, writes="unchanged"):
        return journal.append(db,op,{"request_id":req,"actor":actor,"boot_id":self.boot,"phase":phase,
                              "checkpoint":checkpoint,"writes":writes,"result":result,"next_action":next_action})

    def apply(self, plan, *, request_id, consent_digest, actor="local-operator"):
        # Authorization happens at the socket before this call; actor never comes from client JSON.
        self._identity()
        validate(plan)
        if (plan["kind"]!="OperationPlan" or plan["schema_version"]!=SCHEMA or not ID.fullmatch(request_id)
            or not ID.fullmatch(actor) or plan["consent"].get("actor")!=actor or consent_digest!=digest(plan)):
            raise Blocked("unapproved plan, actor or request")
        action=plan["action"]
        payload=digest({"plan_digest":consent_digest,"actor":actor})
        with acquire(self.root,action):
            with journal.connect(self.root,write=True) as db:
                row=db.execute("SELECT payload,op FROM requests WHERE request=?",(request_id,)).fetchone()
                if row:
                    if row[0]!=payload:
                        raise Blocked("request id already bound to different content")
                    op=row[1]
                    previous=journal.events(db,op)[-1]
                    if previous["phase"] in DONE:
                        return previous
                    if self.adapter.reconcile(op,plan["target"]):
                        return self._event(db,op,request_id,actor,"reconciled",checkpoint="observed-effect",
                            result={"source":"explicit adapter readback","effect":"confirmed"},writes="unknown" if action=="deploy" else "unchanged")
                    raise Recovery("intent exists; effect not attested; inspect and do not replay")
                else:
                    prior=journal.events(db)
                    unresolved={e["operation_id"]:e for e in prior}
                    actions={e["operation_id"]:(e["result"] or {}).get("action") for e in prior if e["phase"]=="intent"}
                    if any(e["phase"] not in DONE and (not actions.get(opid) or conflicts(action,actions[opid]))
                           for opid,e in unresolved.items()):
                        raise Recovery("unresolved prior operation; inspect before mutation")
                    if db.execute("SELECT 1 FROM requests WHERE plan=?",(plan["id"],)).fetchone():
                        raise Blocked("plan consent already consumed")
                    clock=self.clock()
                    self.check_plan(plan,actor=actor)
                    op=uuid.uuid4().hex
                    db.execute("INSERT INTO requests VALUES(?,?,?,?)",(request_id,payload,op,plan["id"]))
                    self._event(db,op,request_id,actor,"intent",checkpoint="before-effect",
                          result={"action":action,"target":plan["target"],"plan_digest":consent_digest,"plan_id":plan["id"]},
                          next_action="inspect job and actual state before any new execution")
            # Intent commit is durable BEFORE crossing this point. No external API guarantees exactly once.
            try:
                result=self.adapter.execute(action,op,plan["target"])
                if not self.adapter.reconcile(op,plan["target"]):
                    raise Recovery("effect did not match readback")
            except Exception as exc:
                with journal.connect(self.root,write=True) as db:
                    self._event(db,op,request_id,actor,"recovery",checkpoint="effect-unknown",writes="unknown",
                           result={"action":action,"reason":type(exc).__name__},next_action="rescue; inspect actual state")
                raise Recovery("possible external effect; no automatic retry") from exc
            elapsed=max(0,(self.clock()-clock).total_seconds())
            facts={k:None for k in SUMMARY}
            facts.update(action=action,duration_seconds=elapsed,**result)
            with journal.connect(self.root,write=True) as db:
                return self._event(db,op,request_id,actor,"succeeded",checkpoint="observed-effect",result=facts,
                    writes="may_resume" if result.get("writes_may_resume_recorded") else "unknown" if action=="deploy" else "unchanged")
