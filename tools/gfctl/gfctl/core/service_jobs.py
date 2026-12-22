"""Service-owned bounded job coordinator. Enqueue never performs the external effect.
Durable intent precedes dispatch; a restart observes, never repeats an external effect.
"""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
import threading
import time
from uuid import uuid4

from gfctl.contracts import digest, validate
from gfctl.core import journal, op_pages
from gfctl.core.engine import Engine, DONE, SUMMARY
from gfctl.core.lab import Blocked, Recovery, Dependency
from gfctl.core.locks import acquire, conflicts

ROLE={"app-start":"operate","app-stop":"operate","app-restart":"operate",
      "backup":"backup","restore":"restore","offsite-upload":"backup","offsite-verify":"backup","offsite-restore":"restore",
      "private-move-restore":"restore"}
# The verification action intentionally holds no capability to mutate application data.
ROLE["observe-health"]="operate"
ROLE["cleanup"]="storage-cleanup"
ROLE.update(dict.fromkeys(("deploy","rollback","release-rehearse","maintenance-on","maintenance-off"),"release"))

class DurableService:
    def __init__(self,root,*,factory,identity,boot_id,authorize,snapshot,clock=None,max_workers=2,external_lock=None):
        self.root,self.factory,self.identity,self.boot,self.authorize,self.snapshot_provider=(
            root,factory,identity,boot_id,authorize,snapshot)
        self.clock=clock
        self.external_lock=external_lock or (lambda action: nullcontext())
        self.db_guard=threading.RLock()
        self.pending=OrderedDict()
        self.pool=ThreadPoolExecutor(max_workers=max_workers,thread_name_prefix="gfctl-owned-job")
        self.workers=max_workers
        self.active={}
        self.mutex=threading.RLock()
        self.closed=False
        self.quarantined=False
        self._checkpoint_log=(0,None)

    def close(self):
        with self.mutex:
            self.closed=True
        self.pool.shutdown(wait=True,cancel_futures=False)

    def engine(self,action,selection=None):
        if not isinstance(action,str) or action not in ROLE:
            raise Blocked("no verified installed executor for this named action")
        adapter=self.factory(action,selection)
        kw={"clock":self.clock} if self.clock else {}
        return Engine(self.root,adapter=adapter,boot_id=self.boot,identity=self.identity,**kw)

    @contextmanager
    def db(self,*,write=False):
        with self.db_guard,journal.connect(self.root,write=write) as db:
            yield db

    def permit(self,uid,action=None):
        if action is not None and (not isinstance(action,str) or action not in ROLE):
            raise Blocked("unknown fixed operation")
        role=ROLE[action] if action else "view"
        if type(uid) is not int or uid<1 or not self.authorize(uid,role):
            raise Blocked("peer identity lacks required capability")

    def snapshot(self):
        return validate(self.snapshot_provider())

    def capabilities(self,uid):
        self.permit(uid)
        actions={}
        try:
            if self.quarantined: raise Recovery("journal quarantined")
            with self.db() as db: unresolved=self.unresolved(db)
        except (Recovery,Blocked,OSError,ValueError):
            return {"source":"installed-service","host_id":self.identity(self.root)["host_id"],
                    "actions":{k:{"available":False,"reason":"unverified durable journal"} for k in ROLE}}
        for name in ROLE:
            try:
                self.permit(uid,name)
                if any(old not in ROLE or conflicts(name,old) for old in unresolved):
                    raise Blocked("unresolved conflicting operation")
                adapter=self.engine(name).adapter
                # A selectable restore still requires its exact backup ID during plan creation.
                check=getattr(adapter,"available",None)
                if check:
                    check(name)
                actions[name]={"available":name in adapter.supported,"reason":None}
            except (Blocked,Dependency,OSError,ValueError):
                actions[name]={"available":False,"reason":"unverified adapter or insufficient role"}
        return {"source":"installed-service","host_id":self.identity(self.root)["host_id"],"actions":actions}

    def plan(self,uid,action,selection=None):
        self.permit(uid,action)
        if self.quarantined:raise Recovery("journal requires verified recovery before planning")
        engine=self.engine(action,selection)
        doc=engine.make_plan(action,actor=f"uid-{uid}")
        # A client cannot invent a fresh plan from recorded input or reuse another actor's plan.
        with self.mutex:
            t=time.monotonic()
            while self.pending and next(iter(self.pending.values()))[1]<t:
                self.pending.popitem(last=False)
            if len(self.pending)>=256:
                raise Blocked("review-plan capacity reached; retry after expiration")
            self.pending[doc["id"]]=(digest(doc),t+300)
        return doc

    @staticmethod
    def selection(doc):
        t=doc["target"]
        if doc.get("action")=="private-move-restore":return t.get("private_claim")
        return {"scan_id":t.get("scan_id"),"ids":t.get("ids")} if doc.get("action")=="cleanup" else t.get("backup_id")

    def log_checkpoints(self,uid):
        """One shared bounded projection; no per-client journal walk or query fields."""
        from gfctl.core.log_evidence import PERIOD, checkpoint_document
        self.permit(uid)
        with self.db_guard:
            if self.quarantined:raise Recovery("journal quarantined")
            now=time.monotonic()
            due,doc=self._checkpoint_log
            if now<due:
                if doc is None:raise Dependency("checkpoint source unavailable")
                return doc
            doc=None
            try:
                snap=self.snapshot()
                if snap["environment"]!="lab":raise Blocked("checkpoint logs are LAB only")
                with self.db() as db:
                    doc=checkpoint_document(op_pages.recent(db),snap["host_id"])
                return doc
            finally:
                # The cooldown starts at the end of one read, including failure.
                self._checkpoint_log=(time.monotonic()+PERIOD,doc)

    def read(self,uid,method,*args):
        self.permit(uid)
        with self.db() as db:
            return method(db,*args)

    @staticmethod
    def unresolved(db):
        import json
        rows=db.execute("SELECT e.op,e.body FROM events e JOIN (SELECT MAX(seq) AS latest FROM events GROUP BY op) "
                        "heads ON e.seq=heads.latest")
        return [json.loads(db.execute("SELECT body FROM events WHERE op=? ORDER BY seq LIMIT 1",(op,)).fetchone()[0])
                .get("result",{}).get("action") for op,raw in rows if json.loads(raw)["phase"] not in DONE]

    def submit(self,uid,doc,request_id,confirm):
        if self.quarantined:raise Recovery("journal requires inspection before execution")
        validate(doc); op_pages.valid_id(request_id)
        if doc.get("kind")!="OperationPlan" or doc["consent"].get("actor")!=f"uid-{uid}" or digest(doc)!=confirm:
            raise Blocked("exact server-issued plan and peer-bound confirmation required")
        actor=f"uid-{uid}"; action=doc["action"]; self.permit(uid,action)
        payload=digest({"plan_digest":confirm,"actor":actor})
        with self.mutex,self.db() as db:
            row=db.execute("SELECT payload,op FROM requests WHERE request=?",(request_id,)).fetchone()
            if row:
                if row[0]!=payload:
                    raise Blocked("request id already bound to different content")
                return op_pages.show(db,row[1],actor)
        engine=self.engine(action,self.selection(doc))
        with self.mutex:
            # The fast-path above also works while a job is already inside its external effect.
            with self.db() as db:
                row=db.execute("SELECT payload,op FROM requests WHERE request=?",(request_id,)).fetchone()
                if row:
                    if row[0]!=payload: raise Blocked("request id already bound to different content")
                    return op_pages.show(db,row[1],actor)
            if self.closed or len(self.active)>=self.workers:
                raise Blocked("worker capacity reached; no request accepted")
            offered=self.pending.get(doc["id"])
            if not offered or offered[0]!=confirm or offered[1]<time.monotonic():
                raise Blocked("unknown, expired or consumed server-issued consent")
            with self.external_lock(action),acquire(self.root,action):
                self.permit(uid,action); engine.check_plan(doc,actor=actor)
                with self.db(write=True) as db:
                    # No transaction remains open while the job runs.
                    if db.execute("SELECT 1 FROM requests WHERE plan=? OR op=?",(doc["id"],request_id)).fetchone():
                        raise Blocked("consent consumed or ambiguous request id")
                    if any(old not in ROLE or conflicts(action,old) for old in self.unresolved(db)):
                        raise Recovery("unresolved conflicting job; inspect instead of replaying")
                    op=uuid4().hex
                    db.execute("INSERT INTO requests VALUES(?,?,?,?)",(request_id,payload,op,doc["id"]))
                    engine._event(db,op,request_id,actor,"intent",checkpoint="accepted-before-effect",
                         result={"action":action,"target":doc["target"],"plan_digest":confirm,"plan_id":doc["id"]},
                         next_action="attach by operation or request id; do not repeat the external effect")
            del self.pending[doc["id"]]
            self.active[op]=True
            try:
                self.pool.submit(self._run,engine,uid,op,request_id,doc)
            except RuntimeError as exc:
                self.active.pop(op,None)
                raise Recovery("durable intent exists; inspect after worker interruption") from exc
        return {"operation_id":op,"request_id":request_id,"state":"ACCEPTED","terminal":False}

    def _run(self,engine,uid,op,rid,doc):
        actor=f"uid-{uid}"; action=doc["action"]; crossed=False; may_resume=False; start=time.monotonic()
        def mark(phase,checkpoint,result=None,writes="unchanged",next_action=None):
            with self.db(write=True) as db:
                return engine._event(db,op,rid,actor,phase,checkpoint=checkpoint,result=result,
                                     writes=writes,next_action=next_action)
        def progress(checkpoint,result=None):
            nonlocal may_resume
            if (ROLE[action]=="release" and checkpoint in ("WRITES_MAY_RESUME","COMPLETED")
                and type(result) is dict and result.get("root_checkpoint")==checkpoint and result.get("writes")=="may_resume"):
                may_resume=True
            return mark("progress",checkpoint,result,writes="may_resume" if may_resume else "unknown")
        try:
            with self.external_lock(action),acquire(self.root,action):
                self.permit(uid,action); engine.check_plan(doc,actor=actor)
                mark("started","before-external-execution",{"action":action},next_action="observe before any retry")
                crossed=True
                if hasattr(engine.adapter,"execute_approved"):
                    result=engine.adapter.execute_approved(doc,op,progress)
                elif hasattr(engine.adapter,"execute_job"):
                    result=engine.adapter.execute_job(action,op,doc["target"],progress)
                else:
                    result=engine.adapter.execute(action,op,doc["target"])
                if not engine.adapter.reconcile(op,doc["target"]):
                    raise Recovery("independent readback did not match")
                facts={k:None for k in SUMMARY}
                facts.update(result,action=action,duration_seconds=round(time.monotonic()-start,3))
                mark("succeeded","observed-effect",facts,writes=("may_resume" if result.get("writes_may_resume_recorded") is True else "quiesced" if action=="maintenance-on" else "unknown" if action in {"restore","offsite-restore"} else "unchanged"))
        except Exception as exc:
            try:
                # A failed private rehearsal is not a live failure. Only an independent root
                # receipt + current-state readback can reduce the uncertainty after dispatch.
                clean = False
                if crossed and hasattr(engine.adapter,"failed_without_live_effect"):
                    try:may_resume=may_resume or engine.adapter.writes_may_have_resumed(op) is True
                    except Exception:pass
                    if not may_resume:
                        try:clean=engine.adapter.failed_without_live_effect(op,doc["target"]) is True
                        except Exception:pass
                if clean:crossed=False
                mark("recovery" if crossed else "failed-no-effect","unknown-effect" if crossed else "private-failure-live-unchanged" if clean else "preflight-refused",
                     {"action":action,"reason":type(exc).__name__},"may_resume" if may_resume else "unknown" if crossed else "unchanged",
                     "inspect independent state; do not replay" if crossed else "review a fresh plan")
            except Exception:
                # The durable nonterminal intent must block every new conflicting job.
                pass
        finally:
            with self.mutex:
                self.active.pop(op,None)

    @staticmethod
    def past_write_boundary(db,op):
        # A later readback must never downgrade a durable writer-boundary observation,
        # even if a different component now incorrectly reports a pre-live failure.
        import json
        return any(json.loads(row[0]).get("writes")=="may_resume"
                   for row in db.execute("SELECT body FROM events WHERE op=?",(op,)))

    def recheck_release(self,uid,identity):
        """Explicit operator inspection only. Never delegates execute, starts a process, or retries the change."""
        import json
        self.permit(uid);op_pages.valid_id(identity)
        if self.quarantined:raise Recovery("journal quarantined; no release review permitted")
        with self.mutex,self.db() as db:
            actor=f"uid-{uid}"
            op=op_pages.resolve(db,identity,actor)
            if not op:raise Blocked("unknown operation or not the original operator")
            first=json.loads(db.execute("SELECT body FROM events WHERE op=? ORDER BY seq LIMIT 1",(op,)).fetchone()[0])
            action=first["result"]["action"]
            self.permit(uid,action)
            if ROLE[action]!="release":raise Blocked("recheck applies only to release operations")
            head=op_pages.show(db,op)
            if op in self.active or head["state"]!="RECOVERY_REQUIRED":return head
        engine=self.engine(action);target=first["result"]["target"]
        with self.external_lock(action),acquire(self.root,action):
            self.permit(uid,action)
            try:outcome=engine.adapter.review(op,target)
            except (Blocked,Dependency,OSError,ValueError):outcome="unknown"
            confirmed=outcome=="completed";clean=outcome=="no-effect"
            with self.db(write=True) as db:
                if op_pages.resolve(db,identity,actor)!=op:raise Blocked("original reviewer binding changed")
                if clean and self.past_write_boundary(db,op):return op_pages.show(db,op)
                if op_pages.show(db,op)["state"]=="RECOVERY_REQUIRED" and (confirmed or clean):
                    journal.append(db,op,dict(request_id=first["request_id"],actor=f"uid-{uid}",boot_id=self.boot,
                        phase="reconciled" if confirmed else "failed-no-effect",checkpoint="operator-readback-no-replay",
                        result={"action":action,"completed":bool(confirmed),"live_unchanged":bool(clean)},next_action=None,
                        writes="unchanged" if clean or action=="release-rehearse" else "quiesced" if action=="maintenance-on" else "may_resume"))
                return op_pages.show(db,op)

    def inspect_interrupted(self):
        """Startup under the unique service lease. Resolve solely by corroboration, never execute."""
        import json
        # Verify a pending commit witness before inspecting an interrupted external effect.
        with self.db(write=True) as db:
            rows=db.execute("SELECT e.op,e.body FROM events e JOIN (SELECT MAX(seq) AS latest FROM events GROUP BY op) "
                            "heads ON e.seq=heads.latest").fetchall()
            unresolved=[]
            for op,raw in rows:
                latest=json.loads(raw)
                if latest["phase"] in op_pages.FINAL: continue
                intent=json.loads(db.execute("SELECT body FROM events WHERE op=? ORDER BY seq LIMIT 1",(op,)).fetchone()[0])
                unresolved.append((op,intent,self.past_write_boundary(db,op)))
        for op,first,may_resume in unresolved:
            r=first["result"]; action=r["action"]; target=r["target"]
            # Unknown adapter, permission, boot, observer or evidence never implies the job succeeded.
            try:
                engine=self.engine(action,self.selection({"action":action,"target":target}))
                with self.external_lock(action),acquire(self.root,action):
                    confirmed=engine.adapter.reconcile(op,target)
            except Exception:
                confirmed=False
            with self.db(write=True) as db:
                journal.append(db,op,dict(request_id=first["request_id"],actor=first["actor"],boot_id=self.boot,
                    phase="reconciled" if confirmed else "recovery",checkpoint="restart-readback",
                    result={"action":action,"confirmed_by_adapter":bool(confirmed)},
                    next_action=None if confirmed else "RECOVERY_REQUIRED: inspect external state; no effect replayed",
                    writes="may_resume" if may_resume else "unknown"))
