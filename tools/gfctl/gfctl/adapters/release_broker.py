"""One systemd accepted connection, one fixed operation. No command execution from client data.
The runner authenticates the operator/one-time consent. This broker re-resolves everything
under the same legacy lock, owns the durable stop/write boundary, and never repeats an intent.
"""
from datetime import datetime,timezone
import importlib.util
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import time
from gfctl.adapters.channel import peer_uid,read_frame,send_frame
from gfctl.adapters.installed_identity import shared_lock
from gfctl.adapters.installed_release import ACTIONS,SOCKET
from gfctl.adapters.release_runtime import Runtime,media_hashes,require
from gfctl.contracts import digest,validate,utc
from gfctl.core import backup,migrations
from gfctl.core.lab import Blocked,Recovery

ID=r"[0-9a-f]{32}"
def load_helper():
    path=Path("/usr/libexec/gfctl-lab/installed_host.py")
    require(os.geteuid()==0,"root socket service required")
    for p in (path,*path.parents):
        s=p.lstat()
        require(s.st_uid==0 and not s.st_mode&0o022 and (stat.S_ISDIR(s.st_mode) if p!=path else stat.S_ISREG(s.st_mode) and s.st_nlink==1),"untrusted installed helper")
    spec=importlib.util.spec_from_file_location("_gfctl_sealed_privileged",path)
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m

def synced_remove(h,path):
    h.trusted(path);path.unlink()
    fd=os.open(path.parent,os.O_DIRECTORY)
    try:os.fsync(fd)
    finally:os.close(fd)

def role(h,plan):
    peer=plan.get("consent",{}).get("actor","")
    require(type(peer) is str and re.fullmatch("uid-[1-9][0-9]{0,8}",peer) and
            "release" in h.doc(h.ETC/"disposable-lab.json").get("roles",{}).get(peer[4:],[]),
            "operator does not hold a release grant")

class Controller:
    def __init__(self,rt):
        self.rt=rt;self.h=rt.h
    def job(self,op):
        require(type(op) is str and re.fullmatch(ID,op),"invalid operation")
        return self.rt.root/op

    def status(self,op):
        p=self.job(op)/"state.json"
        return self.h.doc(p) if os.path.lexists(p) else None

    def changed(self,op,phase,writes="unchanged"):
        order=("APPROVED","REHEARSING_PRIVATE_COPY","STOPPING_EXACT_WRITER","WRITES_QUIESCED","FINAL_RECOVERY_POINT","SCHEMA_WRITE_BOUNDARY",
               "VERIFYING_CURRENT_VOLUME","REPLACING_STOPPED_IMAGE","WRITES_MAY_RESUME","COMPLETED")
        pos=order.index(phase);last=self.status(op)
        require(not last or order.index(last["phase"])<pos,"nonmonotonic root journal; inspect before further action")
        rec={"phase":phase,"writes":writes,"utc":datetime.now(timezone.utc).isoformat()}
        self.h.creation(self.job(op)/("checkpoint-%02d-%s.json"%(pos,phase.lower())),rec)
        self.h.publish(self.job(op)/"state.json",rec,0o600)

    def start(self,target,op,approved,old,new,final,qualification):
        rt=self.rt;h=self.h;m=rt.signed(new);work=self.job(op)
        # Revoke the old boot grant before changing manifests. Keep copies in protected operation evidence.
        identity=h.image(m);rid=h.c_id(m,identity)
        require(not h.observed_row(m,rid,identity=identity)["State"]["Running"],"writer already started unexpectedly")
        if target["action"] in ("deploy","rollback"):
            # This is an intent, not success. It pins the evidence BEFORE the HTTP response
            # can be lost. Rechecking later is allowed to write receipts, never application data.
            h.creation(work/"start-intent.json",{"operation":op,"approved":approved,"boot_id":rt.boot,
                "target_sha256":digest(target),"container_id":rid,"pre_release":final,"private_qualification":qualification})
        for src,key in ((h.ETC/"writer-boundary.json","before-writer.json"),(h.RUN/"writer-permit.json","before-permit.json")):
            h.creation(work/key,h.doc(src));synced_remove(h,src)
        self.changed(op,"WRITES_MAY_RESUME","may_resume")
        h.enrolled_writer(m,approve=approved)
        # The latch still blocks every unrelated start. Only this confirmed and locked operator may open the writer.
        h.sealed(m);h.volume(m);rt.runner_set([]);h.legacy()
        h.dock("start",rid,timeout=45)
        due=time.monotonic()+105
        while time.monotonic()<due:
            if rt.live(new)==(rid,identity,True,True):return rid
            time.sleep(1)
        raise Recovery("writer may have run; independent service readback not healthy")

    def exchange_container(self,old,new,op):
        rt=self.rt;h=self.h;base=rt.signed(old);next_=rt.signed(new);work=self.job(op)
        identity=h.image(base);rid=h.c_id(base,identity)
        require(not h.observed_row(base,rid,identity=identity)["State"]["Running"] and rt.fenced(old),"enrolled container is not stopped")
        for fname in ("installed-container.json","installed-compose.json"):
            # Original compose holds a test secret: stays root-only and is never returned to operator or reports.
            h.creation(work/("previous-"+fname),h.doc(h.ETC/fname))
        h.dock("container","rm",rid,timeout=25) # stopped exact container, never volumes or images
        require(not h.dock("ps","--all","--quiet","--filter","name=^/"+h.name(next_)+"-app$").stdout.strip(),"container slot occupied")
        key=h.ETC/"runtime.key";h.trusted(key,private=True)
        cfg=h.compose(next_,key.read_text().strip());h.publish(h.ETC/"installed-compose.json",cfg,0o600)
        resolved=h.djson(*h.compose_argv(next_,"config","--format","json"))
        require(set(resolved["services"])=={"app"} and set(resolved.get("networks") or {})=={"sealed"} and not resolved.get("volumes")
                and resolved["services"]["app"].get("build") is None and resolved["services"]["app"]["image"]==cfg["services"]["app"]["image"],"compose expansion changed target")
        require(h.doc(h.ETC/"installed-compose.json")==cfg,"raw Compose input differs")
        h.check_compose_endpoint(resolved["services"]["app"])
        h.checked_bind_projection(next_,cfg["services"]["app"]["volumes"],resolved["services"]["app"].get("volumes"))
        anchors=h.bind_anchors(next_)
        h.dock(*h.compose_argv(next_,"create","--no-build","--no-recreate","--pull","never","app"),timeout=90)
        identity=h.image(next_);row=h.observed_row(next_,identity=identity)
        require(h.bind_anchors(next_)==anchors,"enrolled bind identity changed during create")
        require(row["State"]["Status"] in {"created","exited"} and row["State"]["Running"] is False,"candidate was not created stopped")
        h.publish(h.ETC/"installed-container.json",h.container_record(next_,row["Id"],identity))
        h.publish(h.ETC/"release-active.json",{"release":new["release"],"set_sha256":rt.checksum},0o600)
        h.sealed(next_);h.volume(next_)

    def apply(self,action,op,doc,approved):
        rt=self.rt;h=self.h;work=self.job(op);validate(doc)
        require(doc.get("kind")=="OperationPlan" and doc.get("action")==action and doc.get("environment")=="lab"
                and type(doc.get("id")) is str and re.fullmatch(ID,doc["id"])
                and doc.get("consent",{}).get("single_use") is True and approved==digest(doc),"invalid exact consent")
        role(h,doc)
        with shared_lock(action):
            require(utc(doc["timestamp"])<=datetime.now(timezone.utc)<utc(doc["expires_at"]) and
                    (utc(doc["expires_at"])-utc(doc["timestamp"])).total_seconds()<=300,"stale approval")
            state=rt.peek(action);t=state["target"]
            require(doc.get("target")==t and doc.get("current")==state["current"]
                    and all(doc.get("preconditions",{}).get(k)==v for k,v in state["preconditions"].items()),"live target differs from confirmed plan")
            old=rt.active();new=next(s for s in rt.slots if s["release"]==t["release"]);active=rt.signed(old)
            # Refuse before any side effect if phase data, backup or projection would exhaust this host.
            root=rt.root.parent
            h.trusted(root,directory=True);available=shutil.disk_usage(root).free
            folder=h.datadir(active);size=(folder/backup.DB).stat().st_size
            photos=backup._media_names(folder/backup.MEDIA)
            footprint=size+sum((folder/backup.MEDIA/n).stat().st_size for n in photos)
            for ext in ("-wal","-shm","-journal"):
                side=folder/(backup.DB+ext)
                if os.path.lexists(side):footprint+=backup.regular(side).st_size
            from gfctl.core.release_space import release_floor
            floor=release_floor(size,footprint,len(photos))
            require(floor.database_within_limit and available>=floor.required_bytes and os.statvfs(root).f_favail>=floor.required_free_inodes,
                    "insufficient disk blocks or inodes for two rehearsals plus independent fenced recovery")
            h.dirs_checked(rt.root,0o700)
            if os.path.lexists(work):raise Recovery("operation already has a root intent; inspection only")
            os.mkdir(work,0o700);h.creation(work/"approved.json",{"operation":op,"approval_digest":approved,"plan":doc})
            self.changed(op,"APPROVED")
            # Bind a second operator-visible execution of the same plan ID, even with a different job ID, to no new effects.
            h.creation(rt.root/("consent-"+doc["id"]+".json"),{"operation":op,"approved":approved})
            final=None;test=None;rid=t["from_container"];boundary=False
            if action in ("deploy","rollback","release-rehearse"):
                self.changed(op,"REHEARSING_PRIVATE_COPY")
                pack=rt.capture(old)
                test=rt.rehearsal(old,new,pack,work,"initial",t)
                # Revalidate the exact source, including app ID, signed image, EF and healthy proxy after the private rehearsal.
                require(rt.peek(action)==state,"source changed during private qualification")
            if action!="release-rehearse":
                h.creation(rt.inflight,{"operation":op,"approved":approved,"boot_id":rt.boot,"release":old["release"],"target":new["release"]})
                if action!="maintenance-off":
                    self.changed(op,"STOPPING_EXACT_WRITER","unknown")
                    h.dock("stop","--time","20",rid,timeout=45)
                    require(rt.fenced(old),"writer not fenced")
                    self.changed(op,"WRITES_QUIESCED","quiesced")
                if action in ("deploy","rollback"):
                    bundle=rt.capture(old,True);final={"backup_id":bundle.name,"manifest_sha256":backup.manifest_digest(bundle)}
                    h.creation(work/"pre-release.json",final);self.changed(op,"FINAL_RECOVERY_POINT","quiesced")
                    # Rehearse AGAIN from the final fenced point, never from a stale online copy.
                    test=rt.rehearsal(old,new,bundle,work,"fenced",t)
                    require(rt.fenced(old) and rt.schema()==(t["before_schema"],[m["id"] for m in profile_catalog(rt,old)["migrations"]]),
                            "fenced source history changed")
                    if t["pending"]:
                        self.changed(op,"SCHEMA_WRITE_BOUNDARY","unknown")
                        rt.app_run(new,h.datadir(active),h.ETC/"enrolled-volume","migrate",t)
                    self.changed(op,"VERIFYING_CURRENT_VOLUME","quiesced")
                    rt.app_run(new,h.datadir(active),h.ETC/"enrolled-volume","verify",t)
                    # Compare all existing rows and media on the actual volume, not only integrity or the history count.
                    oldcat=profile_catalog(rt,old);newcat=profile_catalog(rt,new)
                    proof=migrations.verify_rehearsal(oldcat,newcat,bundle/backup.DB,h.datadir(active)/backup.DB,
                            baseline_schema=t["before_schema"],before_media=media_hashes(bundle),after_media=media_hashes(h.datadir(active)),
                            scratch_root=work,quota_bytes=512<<20,timeout=240)
                    require(proof.get("allowed") is True and proof["targetSchema"]==test["target_schema"]
                            and proof["targetHistory"]==test["target_history"],"final volume differs from qualified clone")
                    require(rt.fenced(old),"unexpected writer after maintenance operation")
                    self.changed(op,"REPLACING_STOPPED_IMAGE","quiesced")
                    self.exchange_container(old,new,op)
                if action=="maintenance-on":
                    h.creation(rt.maintenance,{"boot_id":rt.boot,"set_sha256":rt.checksum,"release":old["release"],"operation":op})
                else:
                    if action=="maintenance-off":
                        require(rt.fenced(old),"cannot resume from unproven maintenance")
                        rt.app_run(new,h.datadir(active),h.ETC/"enrolled-volume","verify",t)
                    rid=self.start(t,op,approved,old,new,final,test);boundary=True
                    if action=="maintenance-off":synced_remove(h,rt.maintenance)
            result={"action":action,"release":new["release"],"image_digest":t["platform_digest"],"container_id":rid,
                    "volume_id":t["volume_id"],"schema_sha256":t["schema_sha256"],"writes_may_resume_recorded":boundary,
                    "rollback_database_restored":False,"pre_release":final,"private_qualification":test}
            h.creation(work/"complete.json",{"target":t,"boot_id":rt.boot,"result":result})
            if action!="release-rehearse":synced_remove(h,rt.inflight)
            self.changed(op,"COMPLETED","may_resume" if boundary else "quiesced" if action=="maintenance-on" else "unchanged")
            return result

    def approval(self,op,t):
        """Match both immutable receipts; no path or plan ID is taken from client input."""
        rt=self.rt;h=self.h;work=self.job(op)
        a=h.doc(work/"approved.json");d=a["plan"];validate(d)
        require(d["kind"]=="OperationPlan" and d["environment"]=="lab" and d["target"]==t
                and d["action"]==t["action"] and d["consent"]["single_use"] is True
                and type(d["id"]) is str and re.fullmatch(ID,d["id"]) and a["operation"]==op
                and a["approval_digest"]==digest(d),"operation is not bound to the reviewed plan")
        require(h.doc(rt.root/("consent-"+d["id"]+".json"))=={"operation":op,"approved":a["approval_digest"]},
                "operation does not own the original single-use consent")
        return a

    def failed_without_live_effect(self,action,op,t):
        rt=self.rt;h=self.h;work=self.job(op);phase=self.status(op)
        if os.path.lexists(rt.inflight) or os.path.lexists(work/"complete.json") or not phase or phase["phase"] not in {"APPROVED","REHEARSING_PRIVATE_COPY"}:
            return False
        approval=self.approval(op,t);plan=approval["plan"]
        if t["action"]!=action:return False
        fresh=rt.peek(action)
        return (fresh["target"]==t and fresh["current"]==plan["current"]
                and all(plan["preconditions"].get(k)==v for k,v in fresh["preconditions"].items()))

    def review(self,action,op,t):
        """Optional operator-requested closure of *our* journal/fence, under the legacy host lock.
        No start/stop, database open for write, name lookup fallback, or reset of someone else's latch.
        Before WRITES_MAY_RESUME a refusal with verified unchanged current state is distinguished.
        """
        rt=self.rt;h=self.h;work=self.job(op)
        if self.reconcile(action,op,t):return "completed"
        if self.failed_without_live_effect(action,op,t):return "no-effect"
        if action not in ("deploy","rollback") or not os.path.lexists(rt.inflight):return "unknown"
        phase=self.status(op)
        if not phase or phase["phase"] not in ("WRITES_MAY_RESUME","COMPLETED") or phase["writes"]!="may_resume":return "unknown"
        a=self.approval(op,t);approved=a["approval_digest"]
        latch={"operation":op,"approved":approved,"boot_id":rt.boot,"release":t["from_release"],"target":t["release"]}
        if (t["action"]!=action or t["set_sha256"]!=rt.checksum or t["boot_id"]!=rt.boot or h.doc(rt.inflight)!=latch
            or os.path.lexists(rt.maintenance)):return "unknown"
        intent=h.doc(work/"start-intent.json")
        if (intent["operation"]!=op or intent["approved"]!=approved or intent["target_sha256"]!=digest(t)
            or intent["boot_id"]!=rt.boot):return "unknown"
        s=rt.active()
        if not s or s["release"]!=t["release"]:return "unknown"
        m=rt.signed(s);expected=h.writer_identity(m,rt.boot,approved)
        if h.doc(h.ETC/"writer-boundary.json")!=expected or h.doc(h.RUN/"writer-permit.json")!=expected:return "unknown"
        # live() independently checks both HTTPS/DB and Docker health, enrolled volume, no other
        # running container and no legacy writer. The read-only EF connection includes the WAL.
        rid,identity,running,healthy=rt.live(s)
        if (not running or not healthy or rid!=intent["container_id"] or identity["runtime_image_id"]!=t["runtime_image_id"]
            or identity["platform_digest"]!=t["platform_digest"] or s["schema_sha256"]!=t["schema_sha256"]):return "unknown"
        schema,ids=rt.schema()
        if schema!=t["schema_sha256"] or ids!=[row["id"] for row in profile_catalog(rt,s)["migrations"]]:return "unknown"
        from gfctl.adapters.installed_ci import verify_slot
        if verify_slot(h,rt.base,s)!=t["qualification_lane"]:return "unknown"
        final=intent["pre_release"];q=intent["private_qualification"]
        if (h.doc(work/"pre-release.json")!=final or not re.fullmatch("gf-[0-9a-f]{32}",final["backup_id"])
            or q["backup_id"]!=final["backup_id"] or q["manifest_sha256"]!=final["manifest_sha256"]
            or q["target_schema"]!=schema or q["target_history"]!=migrations.history_stamp(ids)):return "unknown"
        manifest=backup.verify(rt.vault/final["backup_id"],final["manifest_sha256"])
        if (manifest["backup_type"]!="pre-release" or manifest["backup_id"]!=final["backup_id"]
            or manifest["compatibility"]["release"]!=t["from_release"] or manifest["compatibility"]["image_digest"]!=t["from_image"]):return "unknown"
        result={"action":action,"release":s["release"],"image_digest":t["platform_digest"],"container_id":rid,
                "volume_id":t["volume_id"],"schema_sha256":schema,"writes_may_resume_recorded":True,
                "rollback_database_restored":False,"pre_release":final,"private_qualification":q}
        complete={"target":t,"boot_id":rt.boot,"result":result}
        if os.path.lexists(work/"complete.json"):
            if h.doc(work/"complete.json")!=complete:return "unknown"
        else:h.creation(work/"complete.json",complete)
        # A previous collector may have disappeared after the immutable checkpoint was fsynced
        # but before its state pointer was published. Never overwrite another checkpoint.
        cp=work/"checkpoint-09-completed.json"
        if os.path.lexists(cp):
            checked=h.doc(cp)
            if set(checked)!={"phase","writes","utc"} or checked["phase"]!="COMPLETED" or checked["writes"]!="may_resume":return "unknown"
            utc(checked["utc"])
            if phase!=checked:h.publish(work/"state.json",checked,0o600)
        else:self.changed(op,"COMPLETED","may_resume")
        require(h.doc(rt.inflight)==latch,"release fence changed during readback")
        synced_remove(h,rt.inflight)
        return "completed"

    def reconcile(self,action,op,t):
        rt=self.rt;h=self.h;p=self.job(op)/"complete.json"
        if os.path.lexists(rt.inflight) or not os.path.lexists(p):return False
        rec=h.doc(p)
        if rec.get("target")!=t or rec["boot_id"]!=rt.boot or t.get("action")!=action:return False
        s=rt.active();q=rec["result"];rid,identity,running,ok=rt.live(s)
        if action=="release-rehearse":
            ql=q["private_qualification"]
            return (running and ok and rid==t["from_container"] and s["release"]==t["from_release"] and ql["target_schema"]==t["schema_sha256"]
                    and backup.manifest_digest(rt.vault/ql["backup_id"])==ql["manifest_sha256"])
        schema,ids=rt.schema()
        return (rid==q["container_id"] and s["release"]==t["release"] and schema==t["schema_sha256"]
                and ids==[m["id"] for m in profile_catalog(rt,s)["migrations"]] and identity["platform_digest"]==t["platform_digest"]
                and (not running and os.path.lexists(rt.maintenance) if action=="maintenance-on" else running and ok and not os.path.lexists(rt.maintenance)))

def profile_catalog(rt,slot):
    from gfctl.adapters.release_runtime import profile
    return profile(rt.h,rt.base,slot)

def dispatch(rt,req):
    require(type(req) is dict,"invalid root request")
    c=Controller(rt);kind=req.get("verb")
    if kind in ("storage-docker-view","storage-protected-images") and set(req)=={"verb"}:
        from gfctl.adapters.storage_readback import limited_read
        return limited_read(rt,kind)
    if kind=="status" and set(req)=={"verb","operation"}:return c.status(req["operation"])
    if kind=="offers" and set(req)=={"verb"}:
        with shared_lock("deploy"):
            basis=rt.base_state();off={}
            for action in ("deploy","rollback","maintenance-on","maintenance-off"):
                try:rt.peek(action,basis);off[action]=True
                except (Blocked,ValueError,OSError):off[action]=False
            return dict(off,**{"release-rehearse":off["deploy"]})
    require(type(req.get("action")) is str and req["action"] in ACTIONS,"unknown fixed release action")
    if kind=="peek" and set(req)=={"verb","action"}:
        with shared_lock(req["action"]):return rt.peek(req["action"])
    if kind=="apply" and set(req)=={"verb","action","operation","plan","approved"}:
        return c.apply(req["action"],req["operation"],req["plan"],req["approved"])
    if kind in {"reconcile","no-live-effect","review"} and set(req)=={"verb","action","operation","target"}:
        with shared_lock(req["action"]):
            verify={"reconcile":c.reconcile,"no-live-effect":c.failed_without_live_effect,"review":c.review}[kind]
            return verify(req["action"],req["operation"],req["target"])
    raise Blocked("unknown fixed root request")

def main():
    import pwd
    with socket.socket(fileno=os.dup(0)) as conn:
        require(conn.family==socket.AF_UNIX and conn.getsockname()==SOCKET and peer_uid(conn)==pwd.getpwnam("gfctl-runner").pw_uid,"unexpected caller or service socket")
        conn.settimeout(8)
        try:
            req=read_frame(conn)
            out={"value":dispatch(Runtime(load_helper()),req)}
        except Recovery:out={"code":6}
        except Exception:out={"code":3}
        try:send_frame(conn,out)
        except OSError:pass # Closing SSH or the caller socket never requests replay or rollback.
if __name__=="__main__":main()
