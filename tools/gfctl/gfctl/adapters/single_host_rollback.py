"""One reviewed, same-schema image reversal. No database restoration, registry I/O, arbitrary Git ref or generic command."""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import time

from gfctl.adapters import single_host_backup as backup
from gfctl.adapters import single_host_deploy as stock
from gfctl.adapters import single_host_storage_images as images
from gfctl.adapters import single_host_rollback_data as data
from gfctl.adapters import single_host_lifecycle_workload as workload
from gfctl.adapters.installed_identity import trusted_file
from gfctl.contracts.production_observation import machine_binding
from gfctl.core import backup_fs as fs
from gfctl.core.lab import Blocked, Recovery

ACTION="rollback-image"
NS="gfctl-v2-single-host-image-only-rollback"
PRINCIPAL="gfctl-rollback-publisher"
ART=Path("/etc/gfctl/same-host-rollback")
TRUST=Path("/etc/gfctl/rollback-release.allowed_signers")
PUB=Path("/etc/gfctl-v2-managed-hooks/trust/publisher")
SHELF="gfctl-managed-rollback"
STARTUP_ROOT=Path("/etc/gfctl-v2-managed-hooks/startup")
ENROLLED=("enrolled-generation","enrolled-volume")
PHASES=("admitted","stage-intent","staged","stop-intent","stopped","git-intent","git-selected",
        "select-intent","selected","writes-may-resume","verified")
HEALTH_FLAGS={"disposable_data_copy","previous_image_healthy","existing_database_only","normal_start_verify_only",
              "no_migrations","no_restore","unchanged_logical_rows","unchanged_media","current_config"}
REF=re.compile(r"[a-f0-9]{40}")
H64=re.compile(r"[a-f0-9]{64}")


def need(v):
    if not v: raise Blocked("exact same-host rollback evidence missing, incompatible or changed")


def canonical_mount_rows(rows):
    """Docker derives inspect.Mounts from a map; only its outer ordering is meaningless."""
    need(type(rows) is list and 0<len(rows)<=256)
    seen=set()
    for row in rows:
        need(type(row) is dict)
        dest=row.get("Destination")
        need(type(dest) is str and len(dest)<=4096 and dest.startswith("/") and dest.isprintable()
             and all(part not in ("",".","..") for part in dest[1:].split("/")) and dest not in seen)
        seen.add(dest)
    # Retain every original field/row (including future fields). Do not sort nested lists
    # or HostConfig, where array order can carry meaning. Do not repair ambiguous paths.
    return sorted(rows,key=lambda row:row["Destination"])


def _hash(raw): return hashlib.sha256(raw).hexdigest()


def _read_claim(ctrl, *, read=trusted_file, verify=images._signed_bytes, wall=time.time):
    raw=read(ART/"qualification.json",32768)
    key=read(TRUST,512)
    images._match_existing_key(key,read(PUB,512),PRINCIPAL,NS,"gf3-hook-publisher","gf3-same-host-managed-hooks-publisher-v1")
    verify(raw,key,read(ART/"qualification.json.sig",8192),NS,PRINCIPAL)
    q=json.loads(raw,object_pairs_hook=stock.pairs)
    need(type(q) is dict and set(q)=={"kind","machine","control_review","scope","issued","expires","source","target",
        "source_tree","target_tree","migration_fingerprint","schema","history_sha256","current_compose_sha256","drill_sha256"}
        and q["kind"]==NS+"/1" and q["scope"]=="one-retained-prior;image-only;no-database-restore"
        and q["machine"]==machine_binding(read(Path("/etc/machine-id"),64)) and q["control_review"]==ctrl.load()["review"]
        and type(q["issued"]) is type(q["expires"]) is int and 0<q["issued"]<=int(wall())<q["expires"]<=q["issued"]+86400)
    need(all(stock.exact(q[k],64) for k in ("schema","history_sha256","current_compose_sha256","migration_fingerprint","drill_sha256"))
         and all(stock.exact(q[k],40) for k in ("source_tree","target_tree")))
    for k in ("source","target"):
        p=read(ART/(k+"-platform.json"),images.MAX); c=read(ART/(k+"-config.json"),images.MAX)
        chain=images._source(q[k],p,c)
        # Recheck both immutable local image IDs, not just a moving tag.
        images._local(q[k],len(p),chain,images._projection(q[k]["runtime_image_id"]))
    need(q["source"]["release"]!=q["target"]["release"] and q["source"]["runtime_image_id"]!=q["target"]["runtime_image_id"])
    drill=read(ART/"restore-free-drill.json",32768)
    need(_hash(drill)==q["drill_sha256"])
    d=json.loads(drill,object_pairs_hook=stock.pairs)
    need(type(d) is dict and set(d)=={"kind","source","target","source_id","target_id","source_tree","target_tree","schema",
         "history_sha256","migration_fingerprint","current_compose_sha256","checks","observations"}
         and d["kind"]=="gfctl-verify-only-image-rollback-drill/1"
         and all(d[k]==q[k] for k in ("source_tree","target_tree","schema","history_sha256","migration_fingerprint","current_compose_sha256"))
         and all(d[k]==q[k]["release"] and d[k+"_id"]==q[k]["runtime_image_id"] for k in ("source","target"))
         and type(d["checks"]) is dict and set(d["checks"])==HEALTH_FLAGS and all(v is True for v in d["checks"].values()))
    samples=d["observations"]
    need(type(samples) is dict and set(samples)=={"before","after"})
    fields={"release","git_tree","image_id","platform_digest","container_id","db_node","volume_node","schema",
            "history_sha256","logical_rows_sha256","media_sha256","ef_count","pending_migrations","https_status","db_can_connect"}
    for at,k in (("before","source"),("after","target")):
        v=samples[at]
        need(type(v) is dict and set(v)==fields and v["release"]==q[k]["release"]
             and v["git_tree"]==q[k+"_tree"] and v["image_id"]==q[k]["runtime_image_id"]
             and v["platform_digest"]==q[k]["platform_digest"] and stock.exact(v["container_id"],64)
             and v["schema"]==q["schema"] and v["history_sha256"]==q["history_sha256"]
             and all(stock.exact(v[i],64) for i in ("logical_rows_sha256","media_sha256"))
             and type(v["ef_count"]) is int and 0<v["ef_count"]<=4096 and type(v["pending_migrations"]) is int
             and v["pending_migrations"]==0 and type(v["https_status"]) is int and v["https_status"]==200
             and v["db_can_connect"] is True)
        for key in ("db_node","volume_node"):
            need(type(v[key]) is list and len(v[key])==2 and all(type(i) is int and i>0 for i in v[key]))
    need(samples["before"]["container_id"]!=samples["after"]["container_id"] and
         all(samples["before"][i]==samples["after"][i] for i in ("db_node","volume_node","ef_count","logical_rows_sha256","media_sha256")))
    return q,_hash(raw)


def git_pair(git,source,target,source_tree,target_tree):
    need(all(stock.exact(x,40) for x in (source,target,source_tree,target_tree)) and source!=target)
    need(git("rev-parse","--verify",source+"^{tree}").strip()==source_tree and
         git("rev-parse","--verify",target+"^{tree}").strip()==target_tree)
    git("merge-base","--is-ancestor",target,source)
    # No release machinery, root-executed hooks, Docker, deployment configuration or path attributes may change.
    changed=git("diff","--no-ext-diff","--no-renames","--name-only","-z",target,source,"--").split("\0")
    need(changed[-1]=="" and 0<len(changed)-1<=10000)
    for path in changed[:-1]:
        need(re.fullmatch(r"(FrontEnd|GF3.WebApi|BusinessLogicLayer|DataAccessLayer|GF3.Tests)/[a-zA-Z0-9_./() +@\[\]-]{1,320}",path)
             and not any(p.startswith(".") or p==".." for p in path.split("/"))
             and not path.startswith(("DataAccessLayer/Migrations/","GF3.WebApi/Infrastructure/"))
             and path!="GF3.WebApi/Program.cs")
    # No custom checkout executable filters, sparse paths, submodules, links or hidden index entries.
    for ref in (source,target):
        rows=git("ls-tree","-r","-z",ref,"--",*changed[:-1]).split("\0")
        need(all(row.startswith(("100644 blob ","100755 blob ")) for row in rows if row))
    attrs=git("check-attr","-z","filter","working-tree-encoding","--",*changed[:-1]).split("\0")
    need(attrs[-1]=="" and len(attrs)==6*len(changed[:-1])+1 and all(v in ("unspecified","unset") for v in attrs[2::3]))
    return changed[:-1]


def select_git(git,check,source,target):
    need(check()==source and stock.exact(source,40) and stock.exact(target,40))
    git("-c","core.hooksPath=/dev/null","-c","core.fsmonitor=false","-c","submodule.recurse=false",
        "checkout","--no-recurse-submodules","--no-overwrite-ignore","-B","PROD2",target)
    need(check()==target)


def _latest_backup(ctrl,dbrow,source,target):
    state=ctrl.load()
    candidates=sorted(((row["issued"],rid,row) for rid,row in state["requests"].items()
                      if row["action"]==backup.ACTION and row["status"]=="backup-completed"),reverse=True)
    need(candidates)
    issued,rid,row=candidates[0]
    need(0<=int(ctrl.now())-issued<=7200 and ctrl.backup_site()==row["backup_site"])
    folder=backup._shelf(ctrl,create=False)/("local-"+rid)
    doc=fs.read_json(fs.private(folder/backup.MANIFEST))
    ident=doc["identity"]
    bind={k:(rid if k=="request" else row[k]) for k in backup.BIND}
    bind["approval"]=row["approval"]
    need(ident["release"] in (source,target) and ident["db_inode"]==dbrow["db_inode"]
         and [ident["volume"]["mount_device"],ident["volume"]["mount_inode"]]==dbrow["volume_inode"]
         and backup.digest(doc["ef_history"])==dbrow["history_sha256"])
    result=backup.verify_point(folder,bind,ident,expected=row["result_sha256"])
    return {"request":rid,"manifest_sha256":result["manifest_sha256"]}


def _env(app):
    rows=app["Config"]["Env"]
    need(type(rows) is list and all(type(i) is str and "=" in i for i in rows))
    out=dict(i.split("=",1) for i in rows)
    need(len(out)==len(rows))
    return out


def _compose_mounts(config, volume):
    """The signed, persisted Compose must retain the exact non-creating bind profile."""
    rows=config["services"]["gf3-app"]["volumes"]
    need(type(rows) is list and len(rows)==3 and all(type(row) is dict for row in rows))
    by_path={row["target"]:row for row in rows}
    need(set(by_path)=={"/data",*("/run/gfctl/"+name for name in ENROLLED)})
    dat=by_path["/data"]
    need(dat.get("type")=="volume" and dat.get("source")==volume
         and dat.get("read_only",False) is False)
    for name in ENROLLED:
        target="/run/gfctl/"+name
        need(by_path[target]=={"type":"bind","source":str(STARTUP_ROOT/name),"target":target,
                              "read_only":True,"bind":{"create_host_path":False}})


def _live_startup_mounts(app):
    """Docker metadata cannot prove a running process sees the currently enrolled inode."""
    pid=app["State"]["Pid"]
    cid=app["Id"]
    need(app["State"]["Running"] is True and type(pid) is int and 0<pid<2**31 and stock.exact(cid,64))
    workload._host_kernel_views()
    proc=workload.PROC/str(pid)
    view=workload._proc_identity(proc)
    need(view[1]==("0::/system.slice/docker-"+cid+".scope\n").encode("ascii"))
    for name in ENROLLED:
        source=STARTUP_ROOT/name
        visible=proc/"root/run/gfctl"/name
        before=source.lstat()
        need(stat.S_ISREG(before.st_mode) and before.st_uid==0 and before.st_nlink==1 and not before.st_mode&0o022)
        trusted_file(source,64)
        inside=visible.lstat()
        need(stat.S_ISREG(inside.st_mode) and os.path.samestat(before,inside)
             and os.statvfs(visible).f_flag & os.ST_RDONLY and os.path.samestat(before,source.lstat()))
    need(workload._proc_identity(proc)==view)


def _recorded_app_policy(app,schema,vol):
    """Persisted/host facts only. Never constitutes live proof or a Start permit."""
    e=_env(app); need(all(e.get(k)==v for k,v in {
        "DatabaseStartup__Generation":"v2","DatabaseStartup__ExpectedSchemaSha256":schema,
        "DatabaseStartup__RequireExistingDatabase":"true","DatabaseStartup__BackupBeforeMigrate":"true",
        "ConnectionStrings__Default":"Data Source=/data/SQLite.db","DOTNET_ENVIRONMENT":"Production",
        "ASPNETCORE_ENVIRONMENT":"Production"}.items()) and e.get("GF3_CONNECTION_STRING") in (None,"","Data Source=/data/SQLite.db"))
    h=app["HostConfig"]
    need(not h["Privileged"] and not h.get("PortBindings") and h["RestartPolicy"]["Name"]=="unless-stopped"
         and not h.get("CapAdd") and h.get("PidMode") not in {"host"} and h.get("IpcMode") not in {"host"})
    mounts={i["Destination"]:i for i in app["Mounts"]}
    need(set(mounts)=={"/data","/run/gfctl/enrolled-generation","/run/gfctl/enrolled-volume"} and len(mounts)==len(app["Mounts"]) and mounts["/data"]["Type"]=="volume" and mounts["/data"]["Name"]==vol
         and mounts["/data"]["RW"] is True)
    trusted={}
    for dest in ("/run/gfctl/enrolled-generation","/run/gfctl/enrolled-volume"):
        row=mounts[dest]; need(row["Type"]=="bind" and row["RW"] is False
                                      and row["Source"]==str(STARTUP_ROOT/dest.rsplit("/",1)[-1]))
        trusted[dest]=trusted_file(Path(row["Source"]),64).removesuffix(b"\n")
    need(trusted["/run/gfctl/enrolled-generation"]==b"v2" and re.fullmatch(rb"[0-9a-f]{32}",trusted["/run/gfctl/enrolled-volume"]))
    marker=Path(mounts["/data"]["Source"])/".gfctl-volume-id"
    with fs.reader(marker) as stream:
        need(stream.read(65).removesuffix(b"\n")==trusted["/run/gfctl/enrolled-volume"] and not stream.read(1))
    # Do not let a tag or revision change conceal changed volumes, command, capabilities or effective environment.
    return backup.digest({"volume_marker":trusted["/run/gfctl/enrolled-volume"].decode("ascii"),"env":e,"executable":app["Config"]["Entrypoint"],"cmd":app["Config"]["Cmd"],
        "user":app["Config"]["User"],"mounts":sorted([[k,v["Type"],v["Source"],v["RW"]] for k,v in mounts.items()]),
        "security":[h.get(k) for k in ("Privileged","PortBindings","CapAdd","CapDrop","SecurityOpt","ReadonlyRootfs",
                                       "UsernsMode","PidMode","IpcMode","RestartPolicy")]})


def _app_policy(app,schema,vol):
    """Rollback is always a running-source/target protocol; never accept stopped metadata."""
    value=_recorded_app_policy(app,schema,vol)
    _live_startup_mounts(app)
    return value


def _clean_exit(state,started):
    # Never infer a graceful, drained exit from Running=false alone, even if a
    # point-in-time SQLite witness happens to match. An ambiguous stop cannot replay.
    stamp=re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]{8,18}Z")
    finished=state["FinishedAt"]
    need(state["Running"] is False and state["Status"]=="exited" and type(state["Pid"]) is int and state["Pid"]==0
         and type(state["ExitCode"]) is int and state["ExitCode"]==0 and state["OOMKilled"] is False
         and state["Error"]=="" and state["Dead"] is False and state["Restarting"] is False and state["Paused"] is False
         and state["StartedAt"]==started and type(finished) is str and stamp.fullmatch(finished)
         and not finished.startswith("0001-") and finished!=started)


class Installed:
    """Fixed root-only installed adapter. No URL, ref, file/volume path or argv is accepted from the terminal."""
    def __init__(self, ctrl):
        self.ctrl=ctrl; self.prep=ctrl.stock_preparer(); self.r=self.prep.release
        need(os.geteuid()==os.getuid()==0 and self.r.STATE==ctrl.state.parent and self.r.ROOT==Path("/opt/gf"))
    def guard(self):
        lock=self.r.RUNTIME/"state/guard.lock"
        fs.regular(lock)  # Do not create a missing unqualified Guard lock.
        self.r.safe_path(lock,private=True)
        return self.r.lock(lock)
    def protected(self):
        r=self.r; n=r.container("nginx"); timer=r.timer_state()
        need(timer==(True,True) and n["State"]["Running"] and stock.exact(n["Id"],64)
             and images.match(images.DIG,n["Image"]) and n["HostConfig"]["RestartPolicy"]["Name"]=="unless-stopped")
        network,=r.docker_json("network","inspect",r.NETWORK)
        need(network["Name"]==r.NETWORK and network["Driver"]=="bridge" and stock.exact(network["Id"],64))
        return {"nginx_id":n["Id"],"nginx_image":n["Image"],"nginx_started":n["State"]["StartedAt"],
                "nginx_host_sha256":backup.digest([canonical_mount_rows(n["Mounts"]),n["HostConfig"]]),"guard_timer":[*timer],"network":network["Id"]}
    def source(self,native):
        n=native["source_bundle"]
        need(type(n) is str and re.fullmatch(r"release-[0-9a-f]{12}-[a-zA-Z0-9_-]{1,72}",n))
        folder=self.r.STATE/n; self.r.safe_path(folder,private=True)
        return folder
    def candidate(self,native):
        need(stock.exact(native["request"],32))
        return self.r.STATE/("release-"+native["target"][:12]+"-rollback"+native["request"])
    def db(self): return self.r.maintenance_database("gf3-data")
    def claim(self,request,native=None):
        return _read_claim(self.ctrl)
    def recent_point(self,witness,source,target,request):
        return _latest_backup(self.ctrl,witness,source,target)
    def qualified(self,native):
        q,sha=self.claim(native["request"],native)
        need(sha==native["qualification"] and q["source"]["release"]==native["source"] and q["target"]["release"]==native["target"])
        return q
    def plan(self,request):
        r=self.r; source=self.prep.check_checkout(); original,manifest=self.prep.active_release()
        q,sha=self.claim(request)
        cur,prev=images._released(self.ctrl)
        need(cur==(source,q["source"]["runtime_image_id"]) and cur[0]==q["source"]["release"] and prev[0]==q["target"]["release"])
        target=prev[0]
        need(images._projection(prev[1])[0]==q["target"]["runtime_image_id"])
        git_pair(r.git,source,target,q["source_tree"],q["target_tree"])
        fingerprint=r.migration_fingerprint(r.ROOT,source)
        need(fingerprint==r.migration_fingerprint(r.ROOT,target)==q["migration_fingerprint"])
        cfg=trusted_file(original/"compose.json",8<<20)
        need(_hash(cfg)==q["current_compose_sha256"])
        _compose_mounts(json.loads(cfg,object_pairs_hook=stock.pairs),"gf3-data")
        name=original.name
        need(re.fullmatch(r"release-[0-9a-f]{12}-[a-zA-Z0-9_-]{1,72}",name))
        app=r.container("gf3-app"); base=r.topology(); vol=base[2]; protected=self.protected()
        need(vol=="gf3-data" and base[0]==protected["network"] and tuple(manifest["baseline"])==base
             and app["Image"]==cur[1] and stock.exact(app["Id"],64))
        self.prep.verify_health(source,base,self.prep.read_approval()[2])
        db=self.db(); r.docker_data_users(db,vol,{app["Id"]})
        witness=data.proof(db)
        need(witness["schema"]==q["schema"] and witness["history_sha256"]==q["history_sha256"])
        proof=self.recent_point(witness,source,target,request)
        return {"kind":"gfctl-observed-image-only-rollback/1","request":request,"source":source,"target":target,
                "source_bundle":name,"source_manifest_sha256":_hash(trusted_file(original/"release.json",32768)),
                "source_compose_sha256":q["current_compose_sha256"],"source_container":app["Id"],"source_started":app["State"]["StartedAt"],"source_id":cur[1],
                "target_id":q["target"]["runtime_image_id"],"qualification":sha,"baseline":list(base),
                "protected":protected,"app_runtime_sha256":_app_policy(app,q["schema"],vol),"data":witness,"backup":proof}
    def static(self,n):
        q=self.qualified(n); r=self.r; src=self.source(n)
        need(r.migration_fingerprint(r.ROOT,n["source"])==r.migration_fingerprint(r.ROOT,n["target"])==q["migration_fingerprint"]
             and _hash(trusted_file(src/"release.json",32768))==n["source_manifest_sha256"]
             and _hash(trusted_file(src/"compose.json",8<<20))==n["source_compose_sha256"]
             and self.protected()==n["protected"])
        git_pair(r.git,n["source"],n["target"],q["source_tree"],q["target_tree"])
    def files(self,n):
        source=self.source(n)
        raw=trusted_file(source/"compose.json",8<<20)
        need(_hash(raw)==n["source_compose_sha256"] and (source/"guard-enabled").is_file())
        cfg=json.loads(raw,object_pairs_hook=stock.pairs)
        need(set(cfg["services"])=={"gf3-app","nginx"} and cfg["volumes"]["gf3-data"]=={"name":"gf3-data","external":True})
        _compose_mounts(cfg,"gf3-data")
        svc=cfg["services"]["gf3-app"]
        need("build" not in svc and "env_file" not in svc and not svc.get("ports") and not svc.get("privileged")
             and svc.get("restart")=="unless-stopped")
        e=svc["environment"]
        need(e.get("DatabaseStartup__ExpectedSchemaSha256")==n["data"]["schema"] and e.get("DatabaseStartup__Generation")=="v2")
        svc["image"]=n["target_id"]
        # The previous snapshot belongs to the source→target arrow. Advertising it again after reversal would
        # describe a bogus reverse operation. Preserve source/retained bundles, require a new grant to roll forward.
        manifest={"sha":n["target"],"baseline":n["baseline"],"managed_image_rollback":n["request"],
                  "source_sha":n["source"],"qualification_sha256":n["qualification"]}
        return cfg,manifest
    def prepare(self,n):
        cfg,manifest=self.files(n); p=self.candidate(n)
        if os.path.lexists(p):
            self.verify_candidate(n); return
        os.mkdir(p,0o700); fs.sync_dir(p.parent)
        fs.write_json(p/"compose.json",cfg); fs.write_json(p/"release.json",manifest)
        with fs.new_file(p/"guard-enabled") as f: f.flush(); os.fsync(f.fileno())
        fs.sync_dir(p)
        self.verify_candidate(n)
    def verify_candidate(self,n):
        p=fs.private(self.candidate(n),True)
        need({v.name for v in p.iterdir()}=={"release.json","compose.json","guard-enabled"})
        cfg,meta=self.files(n)
        need(fs.read_json(fs.private(p/"compose.json"))==cfg and fs.read_json(fs.private(p/"release.json"))==meta
             and fs.private(p/"guard-enabled").stat().st_size==0)
    def placements(self,n):
        return self.prep.check_checkout(),self.r.active_bundle()
    def quiet(self,n):
        r=self.r; app=r.container("gf3-app"); db=self.db()
        need(app["Id"]==n["source_container"] and app["Image"]==n["source_id"]
             and app["HostConfig"]["RestartPolicy"]["Name"]=="unless-stopped")
        _clean_exit(app["State"],n["source_started"])
        r.docker_data_users(db,"gf3-data",{app["Id"]})
        r.host_database_users(db,lambda p:(p,*(p.with_name(p.name+s) for s in ("-wal","-shm","-journal"))))
        need(data.proof(db,frozen=True)==n["data"] and self.protected()==n["protected"])
    def source_still_serving(self,n):
        # A normal employee write does not turn an undispatched stop into an application effect.
        # This readback never claims DB bytes are unchanged or permits a different/restarted writer.
        app=self.r.container("gf3-app"); db=self.db(); vs=db.parent.lstat(); ds=fs.regular(db)
        need(self.placements(n)==(n["source"],self.source(n)) and self.protected()==n["protected"]
             and app["Id"]==n["source_container"] and app["Image"]==n["source_id"]
             and app["State"]["StartedAt"]==n["source_started"] and app["State"]["Running"] is True
             and app["Config"]["Labels"].get("org.opencontainers.image.revision")==n["source"]
             and _app_policy(app,n["data"]["schema"],"gf3-data")==n["app_runtime_sha256"]
             and [vs.st_dev,vs.st_ino]==n["data"]["volume_inode"] and [ds.st_dev,ds.st_ino]==n["data"]["db_inode"]
             and _hash(trusted_file(self.source(n)/"release.json",32768))==n["source_manifest_sha256"])
        self.prep.verify_health(n["source"],tuple(n["baseline"]),self.prep.read_approval()[2])
        need(self.placements(n)==(n["source"],self.source(n)) and self.r.container("gf3-app")["Id"]==n["source_container"])

    def stop(self,n):
        app=self.r.container("gf3-app")
        need(self.placements(n)==(n["source"],self.source(n)) and app["Id"]==n["source_container"]
             and app["Image"]==n["source_id"] and app["State"]["Running"] is True
             and _app_policy(app,n["data"]["schema"],"gf3-data")==n["app_runtime_sha256"])
        self.r.docker_data_users(self.db(),"gf3-data",{app["Id"]})
        # Do not let Docker turn a graceful stop into an implicit SIGKILL.
        # A client timeout leaves the durable stop-intent unresolved; no replay.
        self.r.command("docker","container","stop","--signal=SIGTERM","--timeout=-1","--",n["source_container"],timeout=75)
    def select_git(self,n):
        select_git(self.r.git,self.prep.check_checkout,n["source"],n["target"])
    def select_manifest(self,n):
        need(self.placements(n)==(n["target"],self.source(n)))
        self.r.activate(self.candidate(n)); fs.sync_dir(self.r.STATE)
    def start(self,n):
        need(self.placements(n)==(n["target"],self.candidate(n)))
        self.r.backend(self.candidate(n))  # Existing fixed --no-deps, --no-build, --pull never gf3-app only.
    def verified(self,n):
        r=self.r; self.verify_candidate(n)
        need(self.placements(n)==(n["target"],self.candidate(n)) and self.protected()==n["protected"])
        app=r.container("gf3-app"); db=self.db()
        need(app["Image"]==n["target_id"] and app["Id"]!=n["source_container"] and stock.exact(app["Id"],64)
             and app["Config"]["Labels"].get("org.opencontainers.image.revision")==n["target"]
             and app["State"]["Running"] is True and app["State"]["Health"]["Status"]=="healthy"
             and _app_policy(app,n["data"]["schema"],"gf3-data")==n["app_runtime_sha256"])
        r.docker_data_users(db,"gf3-data",{app["Id"]})
        self.prep.verify_health(n["target"],tuple(n["baseline"]),self.prep.read_approval()[2])
        need(data.proof(db)==n["data"] and self.placements(n)==(n["target"],self.candidate(n))
             and self.protected()==n["protected"] and r.container("gf3-app")["Id"]==app["Id"])
        return {"request":n["request"],"state":"verified","source":n["source"],"target":n["target"],
                "git_head":n["target"],"active_manifest":n["target"],"image_id":app["Image"],"container_id":app["Id"],
                "data_proof_sha256":backup.digest(n["data"]),"protected_sha256":backup.digest(n["protected"]),
                "qualification_sha256":n["qualification"],"restored_database":False,"replay_allowed":False}


def _valid(review):
    need(type(review) is dict and set(review)=={"control","native","approval"})
    c,n=review["control"],review["native"]
    need(c["action"]==ACTION and stock.exact(c["request"],32) and  c["request"]==n["request"]
         and c["target"]==backup.digest(n) and review["approval"]==backup.digest(c))
    return c,n,c["request"]


def _area(ctrl,req,create=False):
    need(stock.exact(req,32))
    shelf=ctrl.state.parent/SHELF
    if create and not os.path.lexists(shelf): os.mkdir(shelf,0o700); fs.sync_dir(shelf.parent)
    fs.private(shelf,True)
    p=shelf/req
    if create: os.mkdir(p,0o700); fs.sync_dir(shelf)
    return fs.private(p,True)


def _read(ctrl,row,req):
    p=_area(ctrl,req)
    rev=fs.read_json(fs.private(p/"review.json"),128<<10)
    c,n,rid=_valid(rev)
    need(rid==req and row["action"]==ACTION and row["target"]==c["target"] and row["approval"]==rev["approval"]
         and row["generation"]==c["generation"] and row["boot"]==c["boot"] and row["issued"]==c["issued"])
    previous=rev["approval"]; known={"review.json"}; entries=[]
    for i,phase in enumerate(PHASES):
        file=p/(str(i).zfill(2)+"-"+phase+".json")
        if not os.path.lexists(file): break
        known.add(file.name); rec=fs.read_json(fs.private(file),8192)
        need(type(rec) is dict and set(rec)=={"request","seq","phase","previous","payload"}
             and rec["request"]==req and rec["seq"]==i and rec["phase"]==phase and rec["previous"]==previous)
        need(type(rec["payload"]) is dict if phase=="verified" else rec["payload"] is None)
        entries.append(rec); previous=backup.digest(rec)
    if os.path.lexists(p/"cancelled-before-stop.json"):
        need(entries and entries[-1]["phase"] in {"admitted","stage-intent","staged"})
        known.add("cancelled-before-stop.json")
    need({x.name for x in p.iterdir()}==known and entries)
    return rev,entries


def _step(p,review,entries,phase,payload=None):
    idx=len(entries); need(idx<len(PHASES) and PHASES[idx]==phase)
    rec={"request":review["control"]["request"],"seq":idx,"phase":phase,
         "previous":backup.digest(entries[-1]) if entries else review["approval"],"payload":payload}
    fs.write_json(p/(str(idx).zfill(2)+"-"+phase+".json"),rec); fs.sync_dir(p)
    entries.append(rec)


def _installed(ctrl):
    # The mutually exclusive new route requires its own dual purpose consent and two independently
    # verified landed subjects. No fallback from invalid material to unqualified rollback.
    from gfctl.adapters.ssh_managed_site import enabled
    if enabled():
        from gfctl.adapters.ssh_managed_reverse import Managed
        return Managed(ctrl)
    return Installed(ctrl)


def plan(ctrl,*,runtime=_installed):
    with ctrl.app_locks() as fds:
        st=ctrl.load(); need(st["owner"]=="v2" and st["active"] is None)
        ctrl.current_v2_ingress()
        rt=runtime(ctrl)
        with rt.guard():
            req=secrets.token_hex(16); n=rt.plan(req)
            outer=ctrl.rollback_plan(req,backup.digest(n),int(ctrl.now()),fds=fds)
    return {"control":outer,"native":n,"approval":backup.digest(outer)}


def _finish(ctrl,rev,row,entries,rt,fds,*,commit):
    c,n,req=_valid(rev); phase=entries[-1]["phase"]
    if phase=="verified":
        out=entries[-1]["payload"]
    else:
        need(phase=="writes-may-resume")
        # No start/recreate, Git move or pointer selection from this point forward, even after SSH loss.
        out=rt.verified(n)
    need(out["request"]==req and out["source"]==n["source"] and out["target"]==out["git_head"]==out["active_manifest"]==n["target"]
         and out["image_id"]==n["target_id"] and out["restored_database"] is False and out["replay_allowed"] is False
         and out["qualification_sha256"]==n["qualification"] and out["data_proof_sha256"]==backup.digest(n["data"])
         and out["protected_sha256"]==backup.digest(n["protected"]))
    if phase!="verified" and commit: _step(_area(ctrl,req),rev,entries,"verified",out)
    sha=backup.digest(out)
    if row["status"]=="rollback-completed": need(sha==row["result_sha256"] and phase=="verified")
    elif commit: ctrl.rollback_finish(req,c["target"],rev["approval"],sha,fds=fds)
    else: need(row["status"]=="live-intent")
    return {**out,"result_sha256":sha,"historical":phase=="verified",
            "committed":commit or row["status"]=="rollback-completed"}


def _drive(ctrl,review,rt,fds,entries):
    c,n,req=_valid(review); p=_area(ctrl,req)
    def admit():
        ctrl.rollback_effect(req,c["target"],review["approval"],fds=fds)
    # Each destructive call is preceded by its fsynced intent. A recorded intent never causes an
    # ambiguous Docker action to be performed a second time. Before writer release, an exact
    # stopped original + signed pair + intact data permits only finishing known missing placements.
    while True:
        phase=entries[-1]["phase"]
        if phase in {"writes-may-resume","verified"}:
            return _finish(ctrl,review,ctrl.load()["requests"][req],entries,rt,fds,commit=True)
        admit(); rt.static(n)
        src,dest=rt.source(n),rt.candidate(n)
        if phase=="admitted":
            need(not os.path.lexists(dest) and rt.placements(n)==(n["source"],src))
            _step(p,review,entries,"stage-intent")
        elif phase=="stage-intent":
            admit(); rt.prepare(n); _step(p,review,entries,"staged")
        elif phase=="staged":
            rt.verify_candidate(n)
            need(rt.placements(n)==(n["source"],src) and rt.plan(req)==n)
            _step(p,review,entries,"stop-intent"); admit(); rt.stop(n)
        elif phase=="stop-intent":
            need(rt.placements(n)==(n["source"],src))
            rt.quiet(n); _step(p,review,entries,"stopped")  # Never repeats an ambiguous stop.
        elif phase=="stopped":
            rt.quiet(n); need(rt.placements(n)==(n["source"],src))
            _step(p,review,entries,"git-intent")
        elif phase=="git-intent":
            rt.quiet(n); pair=rt.placements(n)
            if pair==(n["source"],src): admit(); rt.select_git(n)
            need(rt.placements(n)==(n["target"],src)); _step(p,review,entries,"git-selected")
        elif phase=="git-selected":
            rt.quiet(n); need(rt.placements(n)==(n["target"],src))
            _step(p,review,entries,"select-intent")
        elif phase=="select-intent":
            rt.quiet(n); rt.verify_candidate(n); pair=rt.placements(n)
            if pair==(n["target"],src): admit(); rt.select_manifest(n)
            need(rt.placements(n)==(n["target"],dest)); _step(p,review,entries,"selected")
        elif phase=="selected":
            rt.quiet(n); rt.verify_candidate(n); need(rt.placements(n)==(n["target"],dest))
            _step(p,review,entries,"writes-may-resume"); admit(); rt.start(n)
        else: raise Recovery("unknown rollback journal phase")


def apply(ctrl,review,typed,*,runtime=_installed):
    c,n,req=_valid(review); need(typed=="ROLLBACK "+n["target"])
    with ctrl.app_locks() as fds:
        old=ctrl.load()["requests"].get(req)
        if old is not None:
            need(old["status"]=="rollback-completed")
            recorded,entries=_read(ctrl,old,req); need(recorded==review)
            return _finish(ctrl,recorded,old,entries,None,fds,commit=False)
        rt=runtime(ctrl)
        with rt.guard():
            need(rt.plan(req)==n and ctrl.rollback_plan(req,c["target"],c["issued"],fds=fds)==c)
            p=_area(ctrl,req,create=True); fs.write_json(p/"review.json",review); entries=[]
            _step(p,review,entries,"admitted")  # Journal exists durably before live Control admission.
            ctrl.rollback_begin(c,review["approval"],fds=fds)
            return _drive(ctrl,review,rt,fds,entries)


def _before_stop_result(ctrl,rev,row,entries,rt,fds,*,commit=False):
    c,n,req=_valid(rev); phase=entries[-1]["phase"]
    need(phase in {"admitted","stage-intent","staged"})
    p=_area(ctrl,req); path=p/"cancelled-before-stop.json"
    rec={"request":req,"state":"no-live-effect","source":n["source"],"target":n["target"],"source_id":n["source_id"],
         "last_durable_phase":phase,"last_entry_sha256":backup.digest(entries[-1]),"approval":rev["approval"],
         "stop_or_writer_dispatched":False,"replay_allowed":False}
    if os.path.lexists(path):
        need(fs.read_json(fs.private(path),8192)==rec)
    else:
        need(row["status"]=="live-intent" and rt is not None)
        rt.source_still_serving(n)
        if commit: fs.write_json(path,rec); fs.sync_dir(p)
    sha=backup.digest(rec)
    if row["status"]=="rollback-no-live-effect": need(row["result_sha256"]==sha)
    elif commit: ctrl.rollback_finish(req,c["target"],rev["approval"],sha,fds=fds,before_stop=True)
    return {**rec,"result_sha256":sha,"committed":commit or row["status"]=="rollback-no-live-effect"}


def inspect_request(ctrl,req,*,typed="",runtime=_installed):
    need(stock.exact(req,32) and typed in ("","RECONCILE "+req,"RESUME "+req,"CANCEL "+req))
    with ctrl.app_locks() as fds:
        state=ctrl.load(); row=state["requests"].get(req)
        if row is None: return {"request":req,"state":"not-admitted","replay_allowed":False}
        rev,entries=_read(ctrl,row,req); c,n,_=_valid(rev); phase=entries[-1]["phase"]
        if row["status"]=="rollback-no-live-effect" or os.path.lexists(_area(ctrl,req)/"cancelled-before-stop.json"):
            need(typed in ("","CANCEL "+req,"RECONCILE "+req))
            return _before_stop_result(ctrl,rev,row,entries,None,fds,commit=bool(typed))
        if row["status"]=="rollback-completed":
            return _finish(ctrl,rev,row,entries,None,fds,commit=False)
        need(row["status"]=="live-intent" and state["active"]==req)
        if phase=="verified":
            return _finish(ctrl,rev,row,entries,None,fds,commit=typed=="RECONCILE "+req)
        rt=runtime(ctrl)
        with rt.guard():
            if typed=="CANCEL "+req:
                return _before_stop_result(ctrl,rev,row,entries,rt,fds,commit=True)
            if phase=="writes-may-resume":
                try: return _finish(ctrl,rev,row,entries,rt,fds,commit=typed=="RECONCILE "+req)
                except (ValueError,OSError,RuntimeError,KeyError):
                    if typed: raise
                    return {"request":req,"state":"unresolved-writer-boundary","phase":phase,"replay_allowed":False}
            if typed=="RESUME "+req:
                # The exact old pair must still be enrolled and this boot/owner/ingress/lease unchanged.
                # This is explicitly requested, never a delayed or automatic operation after reboot.
                return _drive(ctrl,rev,rt,fds,entries)
            return {"request":req,"state":"manual-review","phase":phase,"source":n["source"],"target":n["target"],
                    "resume_needs_new_confirmation":True,"cancel_before_stop":phase in {"admitted","stage-intent","staged"},"replay_allowed":False}
