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
        self.mutex=threading.RLock();self.job=None;self.thread=None;self.event=threading.Event();self.op_cancel={}
    def marker(self):
        m=self.identity(self.root);need(m.get("adapter")=="installed-lab-service" and m.get("environment")=="lab"
            and m.get("host_id") in ("lab-a","lab-b") and m.get("legacy_executor")=="disabled","not an enrolled disposable installed profile")
        return m
    def stored(self,name,default):
        p=self.cat.home/name
        if not os.path.lexists(p):return default
        return read_private(p,limit=768<<10)
    def base(self,m):
        fs,mapping=scan.filesystems(scan.locations(self.root,m));cats=[scan.row(k) for k in scan.CATS]
        s=None
        try:
            v=self.snapshot();s={k:(v.get("signals",{}).get(k) or {}).get("value") for k in ("disk_free_percent","inode_free_percent")}
        except (ValueError,OSError,Blocked):pass
        return {"schema_version":1,"kind":"StorageSummary","host_id":m["host_id"],"environment":"lab","measured_at":utc(time.time()),
         "scan_id":None,"state":"not-scanned","progress":{"objects":0,"object_limit":1800},"filesystems":fs,"categories":cats,"objects":[],"history":[],
         "reservations":scan.reservations(fs,mapping,cats),"notices":["No automatic cleanup. Only explicit, superseded private gfctl cache entries may be selected."],
         "monitor_capacity":s,"automatic_cleanup":False}
    def summary(self):
        with self.mutex:
            m=self.marker()
            if self.job is not None:return {**json.loads(json.dumps(self.job)),"kind":"StorageSummary"}
            cached=self.stored("latest.json",None)
            if cached is not None and cached.get("host_id")==m["host_id"] and cached.get("environment")=="lab":
                out={**cached,"kind":"StorageSummary"};out["notices"]=[*out["notices"],"Cached on-demand analysis; opening this screen never starts a scan."];return out
            return self.base(m)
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
            inv=(lambda:exchange({"verb":"storage-docker-view"})) if m["host_id"]=="lab-a" else None
            content=scan.scan(self.root,m,self.cat,event,update,inventory=inv)
            if event.is_set():
                with self.mutex:self.job.update(state="cancelled",progress=content["progress"])
                return
            need(m==self.marker(),"installed source changed")
            # Cache only the anonymized analysis; no original filename, path or file contents are persisted.
            self.cat.publish(sid,[canonical({"version":1,"scan":sid,"categories":content["categories"],"objects":content["objects"]})])
            current=self.cat.inspect();content["objects"]=sorted(current,key=lambda x:(not x["selectable"],-(x["allocated_bytes"] or 0)))[:16]+[o for o in content["objects"] if o["category"]!="gfctl-temp"][:10]
            for c in content["categories"]:
                if c["id"]=="gfctl-temp":
                    c["reclaimable_bytes"]=sum(x["allocated_bytes"] or 0 for x in current if x["selectable"]);c["status"]="recommended" if any(x["selectable"] for x in current) else "review"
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
                    if type(prior) is int and c["coverage"]=="complete" and type(c["allocated_bytes"]) is int:c[field]=c["allocated_bytes"]-prior
                c["anomalous_growth"]=any(type(c[x]) is int and c[x]>max(64<<20,(c["allocated_bytes"] or 0)//3) for x in ("delta_day_bytes","delta_week_bytes","delta_release_bytes"))
            aggregate={"at":t,"release":release,"scan_id":sid,"categories":{c["id"]:c["allocated_bytes"] if c["coverage"]=="complete" else None for c in content["categories"]},
                       "filesystems":{f["id"]:[f["available_bytes"],f["free_inodes"]] for f in content["filesystems"]}}
            # At most one durable aggregate per hour, plus a changed release boundary; retain 8+ days even under heavy use.
            if last and t//3600==last[-1]["at"]//3600 and release==last[-1]["release"]:last=last[:-1]
            last=(last+[aggregate])[-200:];atomic_json(self.cat.home/"history.json",last)
            with self.mutex:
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
        result=self.show(scan_id);need(result["state"] in ("partial","complete") and 0<=time.time()-result.get("measured_epoch",0)<=900,"on-demand scan expired or incomplete")
        need(type(keys) is list and 1<=len(keys)<=16 and all(type(k) is str and OID.fullmatch(k) for k in keys) and len(set(keys))==len(keys),"explicit distinct cache IDs required")
        selected={o["id"] for o in result["objects"] if o.get("selectable") is True};need(all(k in selected for k in keys),"unreviewed or protected selection")
        return sorted(keys)
    def guard(self):
        from gfctl.adapters.installed_app import InstalledApp
        from gfctl.adapters.installed_backup import InstalledBackup
        app=InstalledApp(self.root).observe();need(app["healthy"] is True and app["proxy_healthy"] is True,"healthy application and proxy must be observed")
        bl=InstalledBackup(self.root);idx=bl._index();need(0<len(idx["copies"])<=512,"no bounded catalog of backup evidence")
        # No restore/restart/rehash of arbitrary operational data: inspect fixed, protected manifests only.
        recent=[]
        from gfctl.core import backup
        from gfctl.contracts import digest
        for key,pin in idx["copies"].items():
            if not isinstance(key,str) or not re.fullmatch("gf-[0-9a-f]{32}",key):raise Blocked("unknown backup index")
            m=read_private(bl.vault/key/"manifest.json",limit=65536);need(backup.manifest_digest(bl.vault/key)==pin and m.get("backup_id")==key,"retained backup manifest disagrees")
            recent.append((m.get("captured_at",""),key,pin))
        _,key,pin=max(recent)
        from gfctl.adapters.installed_release import exchange
        images=exchange({"verb":"storage-protected-images"})
        need(type(images) is dict and images.get("status") in ("present","no-previous-signed-release") and images.get("active"),"no verified active/rollback availability observation")
        return {"health":True,"container":app["container_id"],"backup":key,"backup_manifest":pin,"backup_observation":"catalog and retained manifest present; this is not a restore rehearsal",
            "rollback_images":images["status"],"protected_image_readback":images,"rollback_observation":"independent signed ordered release set and immutable local image identity; availability, not a rollback execution"}
