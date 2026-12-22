"""Root-only, fixed Docker/SQLite actuators, admitted only inside a verified isolated installed guest.

No user-provided path, Docker command, compose file, repository, URL or option is accepted.
Ordinary startup, inspect, maintenance and verification all come from the actual signed image.
"""
from contextlib import closing
import json
import os
from pathlib import Path
import re
import tempfile
import time
from gfctl.contracts import digest
from gfctl.core import backup,migrations
from gfctl.core.backup_fs import digest_file
from gfctl.core.lab import Blocked

def require(test,reason):
    if not test:raise Blocked(reason)

def maintenance_marker_matches(marker,boot,checksum,release):
    return (type(marker) is dict and set(marker)=={"boot_id","set_sha256","release","operation"}
            and marker["boot_id"]==boot and marker["set_sha256"]==checksum and marker["release"]==release
            and type(marker["operation"]) is str and re.fullmatch("[0-9a-f]{32}",marker["operation"]) is not None)

def media_hashes(volume):
    """Fingerprint actual bytes; verify_rehearsal expects {relative GIF name: SHA-256}.

    A recovery bundle can contain referenced GIFs only, while a fenced pre-release
    point includes orphans too. Never infer the checked set from database references.
    """
    folder=volume/backup.MEDIA
    def inventory():
        result={}
        for name in backup._media_names(folder):
            st=backup.regular(folder/name)
            result[name]=(st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns)
        return result
    stamps=inventory();out={}
    for name in sorted(stamps):
        size,sha256=digest_file(folder/name)
        require(size==stamps[name][2],"media size changed while proving the release")
        out[name]=sha256
    require(inventory()==stamps,"media inventory changed while proving the release")
    return out


def prepare_readonly_verification(path):
    """Let SQLite open WAL state on the fenced host before a read-only container bind."""
    backup.regular(path)
    sidecars=[path.with_name(path.name+suffix) for suffix in ("-wal","-shm","-journal")]
    for item in sidecars:
        if os.path.lexists(item):backup.regular(item)
    # Last-close checkpoint can leave a WAL-mode database without either
    # sidecar. mode=ro creates the index if needed and sees all committed frames.
    with closing(migrations._open(path)) as db:
        if db.execute("PRAGMA journal_mode").fetchone()==("wal",):
            for item in sidecars[:2]:backup.regular(item)


def current_db(path):
    with closing(migrations._open(path)) as db:
        require(not migrations.doctor_lock(db)["blocking"],"unresolved EF lock")
        return migrations.schema_stamp(db),migrations.read_history(db)

def profile(h,base,slot):
    p=h.MEDIA/"r4-releases"/slot["release"]/"compiled-ef.json"
    h.trusted(p,bounded=8<<20)
    cat=json.loads(p.read_bytes(),object_pairs_hook=h.pairs)
    require(digest(cat)==slot["catalog_sha256"],"signed EF catalog mismatch")
    return cat

class Runtime:
    def __init__(self,h):
        self.h=h;self.base=h.guest()
        require(self.base["host_id"]=="lab-a" and self.base["scenario"]=="new","no activation on recovery role")
        self.boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        require(h.match(self.boot,h.UUID),"boot unavailable")
        self.root=h.BASE/self.base["run_id"]/"release-jobs"
        self.vault=h.BASE/self.base["run_id"]/"release-vault"
        self.inflight=h.ETC/"release-inflight.json";self.maintenance=h.ETC/"maintenance.json"
        self.checksum,self.slots=h.release_set(self.base)

    def signed(self,slot):return self.h.release_manifest(self.base,slot)
    def active(self):
        m=self.h.active_manifest(self.base)
        return next((s for s in self.slots if s["release"]==m["release"]),None)

    def runner_set(self,allowed):
        ids=self.h.dock("ps","--no-trunc","--quiet").stdout.decode("ascii").split()
        require(len(ids)==len(set(ids)) and set(ids)==set(allowed),"another running Docker workload or missing GF writer")

    def live(self,slot):
        h=self.h;m=self.signed(slot)
        h.sealed(m);h.docker_local();h.legacy();h.volume(m)
        identity=h.image(m);rid=h.c_id(m,identity)
        row=h.observed_row(m,rid,identity=identity);state=row["State"]
        running=state["Running"] is True
        self.runner_set([rid] if running else [])
        ok=state.get("Health",{}).get("Status")=="healthy" and h.local_health(False) and h.local_health(True) if running else False
        if not running:require(not h.local_health(False) and not h.local_health(True),"stopped writer still serves requests")
        return rid,identity,running,bool(ok)

    def schema(self):
        self.h.volume(self.base)
        return current_db(self.h.datadir(self.base)/backup.DB)

    def base_state(self):
        h=self.h;s=self.active()
        require(s and not os.path.lexists(self.inflight),"an unresolved release already owns this host")
        r,id_,running,healthy=self.live(s); marker=None
        if os.path.lexists(self.maintenance):
            marker=h.doc(self.maintenance)
            require(maintenance_marker_matches(marker,self.boot,self.checksum,s["release"]),
                    "maintenance belongs to another enrollment or boot")
        h.enrolled_writer(self.signed(s))
        schema,ids=self.schema()
        from gfctl.adapters.installed_ci import verify_slot
        ci=verify_slot(h,self.base,s);cat=profile(h,self.base,s)
        return s,r,id_,running,healthy,marker,schema,ids,ci,cat

    def peek(self,action,base_state=None):
        h=self.h
        s,r,id_,running,healthy,marker,schema,ids,base_lane,basecat=base_state or self.base_state()
        maint=bool(marker)
        require((action=="maintenance-off" and maint and not running) or
                (action!="maintenance-off" and not maint and running and healthy),"wrong maintenance, writer or health state")
        ix=self.slots.index(s);step=1 if action in ("deploy","release-rehearse") else -1 if action=="rollback" else 0
        require(0<=ix+step<len(self.slots),"no adjacent reviewed release")
        t=self.slots[ix+step]
        from gfctl.adapters.installed_ci import verify_slot
        target_lane=verify_slot(h,self.base,t) if step else base_lane
        targetcat=profile(h,self.base,t) if step else basecat
        p=migrations.plan(basecat,targetcat,ids,baseline_schema=s["schema_sha256"],observed_schema=schema)
        require(p["eligible"] and (step!=0 or p["risk"]=="N"),"unknown migration, prefix, lock or physical schema")
        if action=="rollback":
            require(s["rollback_compatible"] is True and p["risk"]=="N" and s["catalog_sha256"]==t["catalog_sha256"]
                    and t["schema_sha256"]==s["schema_sha256"],"previous image cannot open current history; never restore database")
        target_id=h.image(self.signed(t)) if step else id_
        v={k:self.base[k] for k in ("host_id","instance","volume_id","installation_id","vm_uuid","db_inode","db_device","volume_inode","volume_device")}
        target={"component":"gf3-release","action":action,"state":"rehearsed" if action=="release-rehearse" else "quiesced" if action=="maintenance-on" else "serving",
                "from_release":s["release"],"release":t["release"],"from_container":r,"from_image":id_["platform_digest"],
                "platform_digest":target_id["platform_digest"],"runtime_image_id":target_id["runtime_image_id"],"schema_sha256":t["schema_sha256"],
                "before_schema":schema,"before_history":migrations.history_stamp(ids),"ci_run_id":t["ci_run_id"],"qualification_lane":target_lane,
                "release_eligible":False,"ci_proof_sha256":t["ci_proof_sha256"],"catalog_sha256":t["catalog_sha256"],
                "risk":p["risk"],"pending":p["pending"],"set_sha256":self.checksum,"boot_id":self.boot,**v}
        if action=="maintenance-off":target["maintenance_sha256"]=digest(marker)
        return {"current":{"app":"running" if running else "stopped","release":s["release"],"container_id":r,"platform_digest":id_["platform_digest"],"healthy":healthy,"maintenance":maint},
                "target":target,"preconditions":{"release_set":self.checksum,"boot_id":self.boot,"external_lock":"legacy shared deploy inode","prior_schema":schema,
                "rollback":"image only; same database and volume required"}}

    def catalog_from_image(self,slot):
        h=self.h;image=self.signed(slot);h.image(image)
        common=self.run_options()
        out=h.dock("run","--rm",*common,"--env","DOTNET_ENVIRONMENT=GfctlEvidenceLab","--env","ASPNETCORE_ENVIRONMENT=GfctlEvidenceLab",
                   h.REPO+slot["image_digest"],"--gfctl-v2-inspect-ef",timeout=120)
        actual=json.loads(out.stdout,object_pairs_hook=h.pairs)
        require(digest(actual)==slot["catalog_sha256"] and actual==profile(h,self.base,slot),"actual compiled EF catalog differs from independently signed evidence")
        return actual

    @staticmethod
    def run_options():
        return ["--pull","never","--network","none","--read-only","--cap-drop","ALL","--security-opt","no-new-privileges:true",
                "--user","1654:1654","--pids-limit","192","--memory","1g","--memory-swap","1g","--tmpfs","/tmp:rw,noexec,nosuid,nodev,size=48m",
                "--workdir","/app","--log-driver","local","--log-opt","max-size=2m","--log-opt","max-file=1","--log-opt","compress=false"]

    def app_run(self,slot,folder,marker,mode,target):
        h=self.h;m=self.signed(slot);h.image(m); h.trusted(marker,bounded=64)
        if folder==h.datadir(self.base):
            require(mode in ("verify","migrate") and marker==h.ETC/"enrolled-volume","ordinary test startup may never target the enrolled volume")
            h.volume(self.base)
        if mode=="verify":prepare_readonly_verification(folder/backup.DB)
        key=h.ETC/"runtime.key";h.trusted(key,private=True)
        env=h.compose(m,key.read_text().strip())["services"]["app"]["environment"]
        env.update(DatabaseStartup__BeforeSchemaSha256=target["before_schema"],DatabaseStartup__BeforeHistorySha256=target["before_history"])
        args=["run","--rm",*self.run_options()]
        for src,dst,ro in ((folder,"/data",mode=="verify"),(marker,"/run/gfctl/enrolled-volume",True),(h.ETC/"enrolled-generation","/run/gfctl/enrolled-generation",True)):
            args+=["--mount","type=bind,src="+str(src)+",dst="+dst+",bind-propagation=rprivate"+(",readonly" if ro else "")]
        # Docker receives an exact root-private env file; no JWT or other value appears in process argv.
        h.trusted(h.RUN,directory=True)
        fd,tmp=tempfile.mkstemp(prefix=".release-env-",dir=h.RUN)
        try:
            with os.fdopen(fd,"w",encoding="utf-8",newline="\n") as f:
                require(all("\n" not in v and "\r" not in v for v in env.values()),"multiline environment")
                f.write("".join(k+"="+v+"\n" for k,v in sorted(env.items())));f.flush();os.fsync(f.fileno())
            args+=["--env-file",tmp]
            if mode=="ordinary":args.append("--detach")
            cmd={"ordinary":[],"migrate":["--gf3-maintenance-migrate"],"verify":["--gfctl-v2-verify-restore"]}[mode]
            out=h.dock(*args,h.REPO+slot["image_digest"],*cmd,timeout=240)
        finally:os.unlink(tmp)
        if mode!="ordinary":
            expected={"gfctl":"v2","mode":"restore" if mode=="verify" else "migrate","schemaVerified":True,"workersStarted":False}
            receipts=[]
            for line in out.stdout.splitlines():
                if not line.startswith(b"{"):continue
                try:record=json.loads(line,object_pairs_hook=h.pairs)
                except (ValueError,TypeError):continue
                if type(record) is dict and "gfctl" in record:receipts.append(record)
            require(receipts==[expected] and receipts[0]["schemaVerified"] is True and receipts[0]["workersStarted"] is False,
                    "exact GF maintenance receipt absent; exit status alone is not proof")
            return
        rid=out.stdout.decode("ascii").strip();require(h.match(rid,h.HEX),"cannot identify private qualification container")
        # No port publication and no network. Exercise the normal app, not an external fake health response.
        try:
            due=time.monotonic()+70
            while time.monotonic()<due:
                state=h.single(h.djson("container","inspect",rid))
                require(state["State"].get("Running") is True and state["HostConfig"]["NetworkMode"]=="none"
                        and not state["HostConfig"].get("PortBindings") and state["Config"]["Image"]==h.REPO+slot["image_digest"],"unexpected private candidate runtime")
                probe=h.dock("exec",rid,"/usr/bin/curl","--noproxy","*","--fail","--silent","--max-time","2","http://127.0.0.1:8080/api/health",check=False,timeout=4)
                if probe.returncode==0:
                    obj=json.loads(probe.stdout)
                    if obj=={"status":"ok","canConnect":True} and obj["canConnect"] is True:return
                time.sleep(1)
            raise Blocked("ordinary candidate did not become healthy on private clone")
        finally:
            h.dock("stop","--time","12",rid,timeout=25)

    def capture(self,slot,final=False):
        h=self.h;data=h.datadir(self.base);m=self.signed(slot)
        h.dirs_checked(self.vault,0o700)
        def identity():h.volume(self.base);return True
        return backup.capture(self.vault,data/backup.DB,release=slot["release"],image_digest=slot["image_digest"],
                              kind="pre-release" if final else "regular-dr",source_guard=identity,fence=lambda:self.fenced(slot))

    def fenced(self,slot):
        h=self.h;m=self.signed(slot);h.legacy();h.volume(m)
        h.enrolled_volume(m)
        self.runner_set([])
        require(not h.local_health(False) and not h.local_health(True),"application or delivery path remains open")
        require(os.path.lexists(self.inflight),"no durable writer fence")
        # Local native app/sidecar writers also count; Docker inventory alone is insufficient.
        root=str(h.datadir(m));procs=Path("/proc");require((procs/"1/fd").is_dir(),"host process view unavailable")
        for proc in procs.iterdir():
            if not proc.name.isdecimal():continue
            try:
                for fd in (proc/"fd").iterdir():
                    try:
                        path=os.readlink(fd)
                        if path==root or path.startswith(root+"/"):
                            if int(next(x.split()[1] for x in (proc/"fdinfo"/fd.name).read_text().splitlines() if x.startswith("flags:")),8)&os.O_ACCMODE:
                                # backup.capture itself holds one SQLite IMMEDIATE transaction, not an external writer.
                                require(proc.name==str(os.getpid()),"unexpected native writer on enrolled data")
                    except FileNotFoundError:continue
            except FileNotFoundError:continue
        return True

    def rehearsal(self,old,new,bundle,work,tag,target):
        h=self.h;before=self.catalog_from_image(old);after=self.catalog_from_image(new)
        stage=work/tag;os.mkdir(stage,0o700);full=backup.manifest_digest(bundle)
        clone=backup.materialize(bundle,stage,"clone",expected_digest=full)
        # Brand-new materialization, never data from the enrolled bind. No caller/volume-provided paths.
        ident=os.urandom(16).hex();marker=stage/"enrolled-volume";h.emit(marker,(ident+"\n").encode())
        h.emit(clone/".gfctl-volume-id",(ident+"\n").encode())
        for entry in (clone/backup.MEDIA).iterdir():
            require(backup.GIF.fullmatch(entry.name) and entry.is_file() and not entry.is_symlink(),"unexpected rehearsal media")
            os.chown(entry,1654,1654)
        for entry in (clone/backup.DB,clone/backup.MEDIA,clone):os.chown(entry,1654,1654)
        self.app_run(new,clone,marker,"migrate",target)
        self.app_run(new,clone,marker,"verify",target)
        result=migrations.verify_rehearsal(before,after,bundle/backup.DB,clone/backup.DB,baseline_schema=old["schema_sha256"],
                                         before_media=media_hashes(bundle),after_media=media_hashes(clone),scratch_root=work,quota_bytes=512<<20,timeout=240)
        require(result.get("allowed") is True and result["targetSchema"]==new["schema_sha256"] and result["risk"]==target["risk"],"qualified clone differs from reviewed release")
        self.app_run(new,clone,marker,"ordinary",target)
        return {"type":"actual GF on new networkless volume","backup_id":bundle.name,"manifest_sha256":full,
                "checked_rows":result["checkedRows"],"checked_tables":result["checkedTables"],"target_history":result["targetHistory"],"target_schema":result["targetSchema"]}
