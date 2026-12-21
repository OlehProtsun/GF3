"""On-demand shared installed Storage views. No cleanup timer or production data source."""
from collections import deque
from pathlib import Path
import json, os, re, secrets, threading, time
from gfctl.contracts import canonical
from gfctl.core.lab import Blocked,atomic_json,read_private
from gfctl.core.storage_objects import Catalog,OID,SID,need
from gfctl.core import storage_scan as scan
from gfctl.monitor_signals import utc
class Storage:
    def __init__(self,root,identity,snapshot,boot):
        self.root=Path(root);self.identity=identity;self.snapshot=snapshot;self.boot=boot;self.cat=Catalog(root)
        self.mutex=threading.RLock();self.job=None;self.thread=None;self.event=threading.Event();self.op_cancel={};self.cap_cache=None;self.cap_cached_at=0;self.mview=None;self.m_at=0
    def marker(self):
        m=self.identity(self.root);need(m.get("adapter")=="installed-lab-service" and m.get("environment")=="lab"
            and m.get("host_id") in ("lab-a","lab-b") and m.get("legacy_executor")=="disabled","not an enrolled disposable installed profile")
        return m
    def stored(self,name,default):
        p=self.cat.home/name
        if not os.path.lexists(p):return default
        return read_private(p,limit=768<<10)
    def _capacity(self,m):
        now=time.monotonic()
        if self.cap_cache is not None and 0<=now-self.cap_cached_at<2:return self.cap_cache
        fs,mapping=scan.filesystems(scan.locations(self.root,m));signals={};stamp=utc(time.time())
        try:
            v=self.snapshot()
            for k in ("disk_free_percent","inode_free_percent","disk_available_bytes","inode_available_count"):
                sig=v.get("signals",{}).get(k,{})
                if isinstance(sig,dict):signals[k]={a:sig.get(a) for a in ("value","quality","observed_at","source")}
        except (ValueError,OSError,Blocked):pass
        self.cap_cached_at=now;self.cap_cache=(fs,mapping,signals,stamp);return self.cap_cache
    def base(self,m):
        fs,mapping,s,stamp=self._capacity(m);cats=[scan.row(k) for k in scan.CATS]
        return {"schema_version":1,"kind":"StorageSummary","host_id":m["host_id"],"environment":"lab","instance":m["instance"],"measurement_boot":self.boot,"measured_at":stamp,
         "scan_id":None,"state":"not-scanned","progress":{"objects":0,"object_limit":1800},"filesystems":fs,"filesystem_bindings":mapping,"categories":cats,"objects":[],"history":[],
         "reservations":scan.reservations(fs,mapping,cats),"notices":["No automatic cleanup. Only explicit, superseded private gfctl cache entries may be selected."],
         "monitor_capacity":s,"capacity_measured_at":stamp,"automatic_cleanup":False}
    def summary(self):
        with self.mutex:
            # Outer wire checks current_view_grant (boot and both registered, root-owned authorities) for every viewer request.
            # Coalesce duplicate VM identity subprocesses only for this read-only projection; no mutation uses this grant.
            now=time.monotonic()
            if self.mview is None or now-self.m_at>=2:self.mview=self.marker();self.m_at=now
            m=self.mview
            cached=self.job if self.job is not None else self.stored("latest.json",None)
            if cached is None or cached.get("host_id")!=m["host_id"] or cached.get("instance")!=m["instance"] or cached.get("environment")!="lab":
                return self.base(m)
            out=json.loads(json.dumps(cached));out["kind"]="StorageSummary"
            fs,mapping,s,stamp=self._capacity(m);prior={r["id"]:r for r in out["filesystems"]}
            out["capacity_measured_at"]=stamp;out["monitor_capacity"]=s
            out["filesystems"]=[{**prior.get(f["id"],{}),**f,"accounting_measured_at":out["measured_at"]} for f in fs]
            ff={f["id"]:f for f in fs}
            identities={f["id"]:f.get("identity_token") for f in fs}
            for forecast in out["reservations"]:
                if scan.changed_mounts(forecast["operation"],out.get("filesystem_bindings"),mapping,identities,prior,out.get("measurement_boot"),self.boot):
                    forecast.update(state="unknown",filesystems=[],missing=["Filesystem enrollment, identity or boot changed since this analysis; analyze again."],
                                    policy_blockers=[],cleanup_credit_bytes=0);continue
                for r in forecast["filesystems"]:
                    f=ff.get(r["filesystem"])
                    if not f:
                        forecast["missing"]=sorted(set(forecast["missing"]+["previously measured filesystem is unavailable"]))
                        r.update(available_bytes=None,deficit_bytes=None,available_inodes=None);continue
                    r.update(available_bytes=f["available_bytes"],deficit_bytes=max(0,r["peak_bytes"]-f["available_bytes"]),available_inodes=f["free_inodes"])
                short=any((r.get("deficit_bytes") or 0)>0 or type(r.get("available_inodes")) is int and r["available_inodes"]<r.get("min_free_inodes",32) for r in forecast["filesystems"])
                forecast["state"]="insufficient" if short or forecast.get("policy_blockers") else "unknown" if forecast["missing"] or not forecast["filesystems"] else "sufficient"
            if self.job is None:out["notices"].append("Cached detailed analysis; opening this screen never starts a scan.")
            if out.get("measurement_boot")!=self.boot:out["notices"].append("Detailed accounting belongs to a previous boot; run a new analysis before planning.")
            return out
    def start(self,uid):
        with self.mutex:
            m=self.marker()
            if self.thread is not None and self.thread.is_alive():return {**self.summary(),"kind":"StorageScan"}
            # A second simultaneous viewer attaches to this same bounded worker task.
            self.cat.prepare();self.event=threading.Event();sid=secrets.token_hex(16);self.owner=uid
            self.job={**self.base(m),"kind":"StorageScan","state":"running","scan_id":sid}
            def update(n):
                with self.mutex:self.job["progress"]["objects"]=n
            self.thread=threading.Thread(target=self._run,args=(m,sid,update,self.event),name="gfctl-storage-metadata",daemon=True)
            self.thread.start();return {**self.summary(),"kind":"StorageScan"}
    def _run(self,m,sid,update,event):
        try:
            from gfctl.adapters.installed_release import exchange
            def inv():
                from gfctl.adapters.storage_capacity import latest
                info={}
                if m["host_id"]=="lab-a":
                    try:info=exchange({"verb":"storage-docker-view"})
                    except (OSError,ValueError,Blocked):pass
                try:info["backup"]=latest(self.root,budget=.65)
                except (OSError,ValueError,Blocked):pass
                return info
            start=time.monotonic();cpu=time.thread_time()
            content=scan.scan(self.root,m,self.cat,event,update,inventory=inv)
            if event.is_set():
                with self.mutex:self.job.update(state="cancelled",progress=content["progress"])
                return
            need(m==self.marker(),"installed source changed")
            # Cache only the anonymized analysis; no original filename, path or file contents are persisted.
            try:
                self.cat.publish(sid,[canonical({"version":1,"scan":sid,"categories":content["categories"],"objects":content["objects"]})])
            except Blocked as e:
                if str(e)!="unreviewed retained cache limit reached":raise
                # A full managed shelf must not lock users out of reviewing/eliminating its verified expired objects.
                content["notices"]=["Additional cache publication skipped: retention limit reached; no automatic removal."]
            except OSError as e:
                if e.errno not in (28,122,30):raise
                content["notices"]=["The new cache could not be persisted. No removal or space credit assumed."]
            current=self.cat.inspect();content["objects"]=sorted(current,key=lambda x:(not x["selectable"],-(x["allocated_bytes"] or 0)))[:16]+[o for o in content["objects"] if o["category"]!="gfctl-temp"][:10]
            for c in content["categories"]:
                if c["id"]=="gfctl-temp":
                    c["reclaimable_lower_bound"]=True;c["catalog_sample_limit"]=128;c["reclaimable_bytes"]=sum(x["allocated_bytes"] or 0 for x in current if x["selectable"]);c["status"]="recommended" if any(x["selectable"] for x in current) else "review"
            last=self.stored("history.json",[]);t=int(time.time())
            release=None
            try:
                from gfctl.adapters.installed_volume import resolve_volume
                release=resolve_volume(self.root).identity["release"]
            except (OSError,ValueError,TypeError,KeyError,Blocked):pass
            before_release=next((x for x in reversed(last) if release and x.get("release") and x["release"]!=release),None)
            for c in content["categories"]:
                for field,cut,maxage in (("delta_day_bytes",86400,129600),("delta_week_bytes",604800,777600),("delta_release_bytes",None,None)):
                    b=before_release if cut is None else next((x for x in reversed(last) if cut<=t-x["at"]<=maxage),None)
                    prior=b and b.get("categories",{}).get(c["id"])
                    if type(prior) is int and c["coverage"]=="complete" and type(c["allocated_bytes"]) is int:
                        c[field]=c["allocated_bytes"]-prior;c.setdefault("comparison_basis",{})[field]={"earlier_at":utc(b["at"]),"earlier_release":b.get("release")}
                c["anomalous_growth"]=any(type(c[x]) is int and c[x]>max(64<<20,(c["allocated_bytes"] or 0)//3) for x in ("delta_day_bytes","delta_week_bytes","delta_release_bytes"))
            for fs in content["filesystems"]:
                for name,cut,maxage in (("day",86400,129600),("week",604800,777600),("release",None,None)):
                    b=before_release if cut is None else next((x for x in reversed(last) if cut<=t-x["at"]<=maxage),None)
                    prior=b and b.get("filesystems",{}).get(fs["id"])
                    visible=(type(prior) is list and len(prior)==2 and all(type(v) is int for v in prior) and fs.get("identity_token") is not None
                             and b.get("filesystem_identities",{}).get(fs["id"])==fs["identity_token"])
                    fs["available_delta_"+name+"_bytes"]=fs["available_bytes"]-prior[0] if visible else None
                    fs["inode_delta_"+name]=fs["free_inodes"]-prior[1] if visible else None
            aggregate={"at":t,"release":release,"scan_id":sid,"categories":{c["id"]:c["allocated_bytes"] if c["coverage"]=="complete" else None for c in content["categories"]},
                       "filesystems":{f["id"]:[f["available_bytes"],f["free_inodes"]] for f in content["filesystems"]},
                       "filesystem_identities":{f["id"]:f.get("identity_token") for f in content["filesystems"]}}
            # At most one durable aggregate per hour, plus a changed release boundary; retain 8+ days even under heavy use.
            if last and t//3600==last[-1]["at"]//3600 and release==last[-1]["release"]:last=last[:-1]
            last=(last+[aggregate])[-200:];atomic_json(self.cat.home/"history.json",last)
            with self.mutex:
                if event.is_set():
                    self.job.update(state="cancelled",progress=content["progress"]);return
                content["progress"].update(task_elapsed_ms=round((time.monotonic()-start)*1000),task_thread_cpu_ms=round((time.thread_time()-cpu)*1000))
                self.job.update(content);self.job.update(state="partial" if content["progress"]["partial"] or any(c["coverage"]!="complete" for c in content["categories"]) else "complete",
                  measured_at=utc(t),measured_epoch=t,history=last[-2:],release=release)
                atomic_json(self.cat.home/"latest.json",self.job)
        except Exception as e:
            with self.mutex:self.job.update(state="failed",notices=["Analysis stopped without any cleanup. Source, permissions, cache capacity or evidence is unavailable."])
    def show(self,ident):
        need(type(ident) is str and SID.fullmatch(ident),"invalid scan id")
        out=self.summary();need(out.get("scan_id")==ident,"unknown scan or superseded result");return {**out,"kind":"StorageScan"}
    def history(self):
        m=self.marker();entries=self.stored("history.json",[])
        # Give bounded aggregate summaries; no private names or per-file rows.
        return {"kind":"StorageHistory","schema_version":1,"host_id":m["host_id"],"environment":"lab","history":entries[-12:],"retained_count":len(entries)}
    def cancel(self,uid,ident):
        need(type(ident) is str and SID.fullmatch(ident),"invalid requested cancellation")
        self.marker()
        with self.mutex:
            if self.job and self.job["scan_id"]==ident:
                need(uid==self.owner,"only initiating peer may cancel this analysis")
                if self.job["state"]=="running":self.event.set()
                return {"schema_version":1,"kind":"StorageCancel","id":ident,"state":"cancellation-requested" if self.job["state"]=="running" else self.job["state"]}
            entry=self.op_cancel.get(ident);need(entry is not None and entry[0]==uid,"no matching running cleanup")
            entry[1].set();return {"schema_version":1,"kind":"StorageCancel","id":ident,"state":"cancellation-requested","deleted_objects_undoable":False}
    def confirm_options(self,scan_id,keys):
        result=self.show(scan_id);need(result["state"] in ("partial","complete") and result.get("measurement_boot")==self.boot and 0<=time.time()-result.get("measured_epoch",0)<=900,"on-demand scan expired or incomplete")
        need(type(keys) is list and 1<=len(keys)<=16 and all(type(k) is str and OID.fullmatch(k) for k in keys) and len(set(keys))==len(keys),"explicit distinct cache IDs required")
        selected={o["id"] for o in result["objects"] if o.get("selectable") is True};need(all(k in selected for k in keys),"unreviewed or protected selection")
        return sorted(keys)
    def guard(self):
        from gfctl.adapters.installed_app import InstalledApp
        from gfctl.core.storage_objects import required_source
        from gfctl.adapters.storage_capacity import latest
        from gfctl.adapters.installed_release import exchange
        def app_facts():
            x=InstalledApp(self.root).observe();need(x["healthy"] is True and x["proxy_healthy"] is True,"healthy application and proxy must be observed");return x
        def image_facts():
            x=exchange({"verb":"storage-protected-images"})
            need(type(x) is dict and x.get("status") in ("present","no-previous-signed-release") and x.get("active"),"no verified active/rollback availability observation");return x
        app=required_source("fresh-workload-health",app_facts);b=required_source("sealed-backup-members",lambda:latest(self.root))
        images=required_source("signed-local-images",image_facts)
        return {"health":True,"container":app["container_id"],"backup":b["id"],"backup_manifest":b["manifest"],"backup_members":b["members"],"backup_member_identities":b["members_stat_digest"],"backup_observation":b["observation"],
            "rollback_images":images["status"],"protected_image_readback":images,"rollback_observation":"independent signed ordered release set and immutable local image identity; availability, not a rollback execution"}
