"""Bounded metadata-only filesystem accounting for the installed lab's Storage screen."""
import hashlib, os, re, secrets, stat, time
from pathlib import Path
from gfctl.core.storage_objects import mount_id
from gfctl.monitor_signals import utc
CATS={
 "sqlite":("SQLite","protected"),"wal":("WAL / SHM / journals","protected"),"media":("Application media","protected"),
 "backups":("Local backup sets","protected"),"restic":("Restic / external repositories","protected"),
 "deploy":("Deployment staging","protected"),"releases":("Retained and rollback releases","protected"),"gfctl-temp":("gfctl private analysis cache","review"),
 "images":("Docker images and shared layers","review"),"build-cache":("Docker build cache","review"),
 "containers":("Stopped containers","unknown"),"volumes":("Persistent Docker volumes","protected"),
 "app-logs":("Application / proxy / Docker logs","review"),"journal":("System journal","protected"),
 "packages":("System package cache and kernels","protected"),"open-deleted":("Unlinked but open files","unknown"),"other":("Other / not accounted","unknown")}
def devkey(d):return f"fs-{os.major(d)}-{os.minor(d)}"
ACTION_ROLES={"backup":("backups","staging"),"restore":("restore","staging"),"deploy":("docker","release-backups","rehearsal","release-policy","data")}
def changed_mounts(action,prior,current,identities,old_fs,old_boot,boot):
    if old_boot!=boot or not isinstance(prior,dict):return True
    for role in ACTION_ROLES.get(action,()):
        old=prior.get(role);new=current.get(role)
        if old!=new or old and old in old_fs and old_fs[old].get("identity_token")!=identities.get(new):return True
    return False
def filesystem(path):
    s=os.stat(path,follow_symlinks=False);v=os.statvfs(path);n=v.f_frsize
    if stat.S_ISLNK(s.st_mode) or not n:return None
    fsid=getattr(v,"f_fsid",None);token=hashlib.sha256((str(s.st_dev)+":"+str(fsid)).encode("ascii")).hexdigest()[:20] if type(fsid) is int and fsid else None
    return {"id":devkey(s.st_dev),"label":devkey(s.st_dev),"identity_token":token,"capacity_bytes":v.f_blocks*n,"free_bytes":v.f_bfree*n,
      "available_bytes":v.f_bavail*n,"used_bytes":(v.f_blocks-v.f_bfree)*n,"free_inodes":v.f_favail,"total_inodes":v.f_files,
      "used_percent":round(100*(v.f_blocks-v.f_bfree)/v.f_blocks,2) if v.f_blocks else None,"roles":[]}
def locations(root,marker):
    data=Path("/var/lib/gfctl-lab-data")/marker["run_id"]/"primary"
    return {"system":Path("/"),"data":data,"docker":Path("/var/lib/docker"),"backups":root/"work"/"installed-vault","staging":root/"work","state":root,
        "restore":root/"work"/"installed-restores","release-backups":data.parent/"release-vault","rehearsal":data.parent/"release-jobs","release-policy":data.parent}
def filesystems(loc):
    reach={};mapping={}
    for role,p in loc.items():
        try:
            projected=False
            if not os.path.lexists(p) and role in ("backups","restore","release-backups","rehearsal"):
                p=p.parent;projected=True  # known new private child only; never guess an absent image store device
            if not p.exists() or p.resolve(strict=True)!=p:continue
            f=filesystem(p)
            if f:
                k=f["id"];mapping[role]=k;found=reach.setdefault(k,f);found["roles"].append(role)
                if projected:found.setdefault("projected_new_child_roles",[]).append(role)
        except (OSError,ValueError):pass
    return list(reach.values()),mapping
def row(k):
    label,status=CATS[k]
    return {"id":k,"label":label,"status":status,"coverage":"unknown","logical_bytes":None,"allocated_bytes":None,
      "delta_day_bytes":None,"delta_week_bytes":None,"delta_release_bytes":None,"reclaimable_bytes":0 if status=="protected" else None,
      "reason":"Read-only. No authoritative size or ownership evidence."}
def reservations(fs,mapping,rows,evidence=None):
    """Same-device peaks coalesce. A signed local image may have zero *incremental* bytes, not zero size."""
    evidence=evidence or {};cats={r["id"]:r for r in rows}; fsmap={f["id"]:f for f in fs}
    def cost(k):
        c=cats[k];a=c["allocated_bytes"];n=c["logical_bytes"]
        return max(a,n if type(n) is int else 0) if c["coverage"]=="complete" and type(a) is int else None
    data=[cost(k) for k in ("sqlite","wal","media")];total=sum(data) if all(type(x) is int for x in data) else None
    last=evidence.get("backup") or {};candidate=evidence.get("candidate") or {}
    restored=last.get("copy_ceiling_bytes");cc=candidate.get("state")=="already-local-signed" and candidate.get("image_incremental_bytes")==0
    restore_missing=[] if type(restored) is int else ["fresh confirmed manifest and complete members of latest retained backup"]
    deploy_missing=[] if cc else ["locally present next signed image and its verified incremental footprint"]
    if candidate.get("same_catalog") is not True:deploy_missing.append("qualified workload bound for candidate migration/schema growth")
    from gfctl.core.release_space import release_floor
    db=cats["sqlite"];media=cats["media"];db_bytes=db.get("logical_bytes") if db["coverage"]=="complete" else None
    count=media.get("entry_count") if media["coverage"]=="complete" else None
    policy_fs=mapping.get("release-policy");policy_ok=policy_fs in fsmap and all(type(x) is int and x>=0 for x in (db_bytes,total,count))
    policy=release_floor(db_bytes,total,count) if policy_ok else None
    if not policy_ok:deploy_missing.append("existing release broker filesystem, complete database footprint and media inventory")
    times=lambda n,i:n*i if n is not None else None
    out=[]
    for action,parts,missing,label in (
        ("backup",[("backups",total),("staging",total)],[],"Conservative working copy plus materialized backup including WAL and media."),
        ("restore",[("restore",restored),("staging",restored)],restore_missing,"Latest identified installed copy into a new private location; does not replace the live database."),
        ("deploy",[("docker",0 if cc else None),("release-backups",times(total,2)),("rehearsal",times(total,2)),("rehearsal",2*(512<<20)),("data",total)],deploy_missing,
          "Both online and final fenced recovery points and their rehearsal clones; two bounded migration scratch DBs plus live WAL/workspace.")):
        needby={}
        for role,n in parts:
            dest=mapping.get(role)
            if not dest or type(n) is not int:missing.append("verified "+role+" filesystem and bounded operation size")
            else:needby[dest]=needby.get(dest,0)+n
        costs_by=[];policy_blockers=[]
        if action=="deploy" and policy is not None:
            needby.setdefault(policy_fs,0)
            if not policy.database_within_limit:policy_blockers.append("Source database exceeds the installed release broker size ceiling.")
        for key,n in needby.items():
            f=fsmap[key];reserve=max(64<<20,min(f["capacity_bytes"]//20,2<<30));need=n+reserve
            avail_inode=f.get("free_inodes");min_inode=max(32,int(last.get("members",0))*2+32) if action=="restore" else 32
            if action=="deploy" and policy is not None and key==policy_fs:
                need=max(need,policy.required_bytes);min_inode=max(min_inode,policy.required_free_inodes)
            costs_by.append({"filesystem":key,"peak_bytes":need,"reserve_bytes":reserve,"available_bytes":f["available_bytes"],
                             "deficit_bytes":max(0,need-f["available_bytes"]),"min_free_inodes":min_inode,"available_inodes":avail_inode})
        short=any(r["deficit_bytes"] or type(r["available_inodes"]) is int and r["available_inodes"]<r["min_free_inodes"] for r in costs_by)
        state="insufficient" if short or policy_blockers else ("unknown" if missing or not costs_by else "sufficient")
        out.append({"operation":action,"state":state,"filesystems":costs_by,"missing":sorted(set(missing)),"policy_blockers":policy_blockers,"cleanup_credit_bytes":0,"basis":label,
          "backup_id":last.get("id") if action=="restore" else None,"candidate_release":candidate.get("release") if action=="deploy" else None})
    return out
def scan(root,marker,cat,event,update,*,inventory=None,wall=4,cpu=1.5,budget=1800):
    start=time.monotonic();cput=time.thread_time();objects_seen=0;uniq=set();top=[];rows={k:row(k) for k in CATS};loc=locations(root,marker);fs,mapping=filesystems(loc)
    collected_byfs={}; unknown_global=False
    def over():return event.is_set() or time.monotonic()-start>=wall or time.thread_time()-cput>=cpu or objects_seen>=budget
    docker={}
    if inventory and not over():
        try:docker=inventory()
        except (ValueError,OSError,RuntimeError,TypeError):pass
    def walk(k,path):
        nonlocal objects_seen,unknown_global
        r=rows[k];partial=False;known=False;saw=0;alloc=logical=0;localtop=[]
        if over():return
        def visitor(fd,base_mount,depth):
            nonlocal objects_seen,saw,alloc,logical,partial,known
            if over():partial=True;return
            objects_seen+=1
            if objects_seen%32==0:update(objects_seen);time.sleep(.006)
            st=os.fstat(fd);d=devkey(st.st_dev); key=(st.st_dev,st.st_ino)
            if mount_id(fd)!=base_mount:partial=True;return
            if key in uniq:return
            uniq.add(key);known=True
            if stat.S_ISLNK(st.st_mode):partial=True;return
            if stat.S_ISREG(st.st_mode):
                saw+=1;alloc+=st.st_blocks*512;logical+=st.st_size;collected_byfs[d]=collected_byfs.get(d,0)+st.st_blocks*512
                tok=hashlib.sha256((marker["instance"]+str(key)).encode()).hexdigest()[:10]
                localtop.append((st.st_blocks*512,st.st_size,tok))
                if len(localtop)>12:localtop.sort(reverse=True);del localtop[6:]
                return
            if not stat.S_ISDIR(st.st_mode):partial=True;return
            if depth>=6:partial=True;return
            rd=os.open(".",os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=fd)
            try:
                with os.scandir(rd) as entries:
                    for ent in entries:
                        if over():partial=True;break
                        try:
                            child=os.open(ent.name,os.O_PATH|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=rd)
                            try:visitor(child,base_mount,depth+1)
                            finally:os.close(child)
                        except (OSError,ValueError):partial=True
            finally:os.close(rd)
        try:
            if path.resolve(strict=True)!=path:raise OSError("redirected")
            fd=os.open(path,os.O_PATH|os.O_NOFOLLOW|os.O_CLOEXEC)
            try:visitor(fd,mount_id(fd),0)
            finally:os.close(fd)
        except FileNotFoundError:
            try:known=path.parent.is_dir() and path.parent.resolve(strict=True)==path.parent and os.access(path.parent,os.R_OK|os.X_OK)
            except OSError:pass
        except (OSError,ValueError):partial=True
        if known:
            r["entry_count"]=r.get("entry_count",0)+saw
            r["coverage"]="partial" if partial or r["coverage"]=="partial" else "complete";r["allocated_bytes"]=(r["allocated_bytes"] or 0)+alloc;r["logical_bytes"]=(r["logical_bytes"] or 0)+logical
            r["reason"]="Metadata only; confirmed allocation counts unique inodes, never follows mounts or symlinks." if not partial else "Partial: access, mount or scan budget limit; recorded bytes are a lower bound."
        else:r["coverage"]="partial" if r["allocated_bytes"] is not None else "unknown";r["reason"]="Missing or inaccessible enrolled location; never eligible for removal."
        top.extend({"id":"view-"+tok,"category":k,"label":CATS[k][0]+" / "+tok,"allocated_bytes":a,"logical_bytes":n,"age_seconds":None,
          "status":CATS[k][1],"reason":"Read-only category. Object names are not stored or exported.","recoverable":False,"selectable":False} for a,n,tok in sorted(localtop,reverse=True)[:3])
        unknown_global|=partial or not known
    data=loc["data"];work=root/"work"
    for k,path in [("sqlite",data/"SQLite.db"),("wal",data/"SQLite.db-wal"),("wal",data/"SQLite.db-shm"),("wal",data/"SQLite.db-journal"),
        ("media",data/"communication-gifs"),("backups",work/"installed-vault"),("backups",data/"backups"),("backups",loc["release-backups"]),
        ("deploy",loc["rehearsal"]),("releases",Path("/opt/gfctl-v2-tool/slots")),("releases",Path("/etc/gfctl-v2/release-active.json")),
        ("gfctl-temp",cat.objects),("app-logs",Path("/var/log/gfctl-lab")),("app-logs",Path("/var/log/nginx")),
        ("journal",Path("/var/log/journal")),("journal",Path("/run/log/journal")),("packages",Path("/var/cache/apt/archives")),
        ("packages",Path("/boot")),("packages",Path("/usr/lib/modules"))]:walk(k,path)
    # Do not re-count Docker's blocks if the enrolled root-owned log aliases an already observed inode.
    dlog=docker.get("app_log",{});logs=rows["app-logs"]
    if isinstance(dlog,dict) and set(dlog)=={"dev","inode","logical","allocated"} and all(type(v) is int and v>=0 for v in dlog.values()):
        key=(dlog["dev"],dlog["inode"]);logs["enrolled_docker_file_log"]="measured"
        if key not in uniq:
            uniq.add(key);dev=devkey(key[0]);collected_byfs[dev]=collected_byfs.get(dev,0)+dlog["allocated"]
            logs["logical_bytes"]=(logs["logical_bytes"] or 0)+dlog["logical"];logs["allocated_bytes"]=(logs["allocated_bytes"] or 0)+dlog["allocated"]
    else:logs["enrolled_docker_file_log"]="unavailable or journal driver"
    logs["coverage"]="partial" if logs["allocated_bytes"] is not None else "unknown";logs["reason"]="Enrolled GF3 and Nginx log roots plus only the verified active GF3 file log when available. Rotated/other container logs may be inaccessible; no direct deletion."
    rows["packages"]["reason"]="Ubuntu package cache and kernel/module files are protected; use a separately reviewed distro package-management plan, never Storage deletion."
    rows["journal"]["reason"]="journald files are protected; review the system journal retention policy separately. No vacuum or restart is run."
    rows["releases"]["reason"]="Owned software slots and active release metadata are protected; signed GF3 image layers are not added into the filesystem sum."
    verified=cat.inspect()
    r=rows["gfctl-temp"];r["reclaimable_bytes"]=sum(x["allocated_bytes"] or 0 for x in verified if x["selectable"])
    r["status"]="recommended" if any(x["selectable"] for x in verified) else "review";r["reason"]="Only worker-owned, expired, superseded cache objects with recorded provenance are selectable."
    # Own-worker unlinked descriptors are a safe known lower bound, never a guess about host-wide usage.
    opened=rows["open-deleted"];seen_open=set();blocks=0;logical=0;fds=0
    try:
        if not over():
            with os.scandir("/proc/self/fd") as entries:
                for e in entries:
                    if fds>=64 or over():break
                    fds+=1
                    try:s=os.fstat(int(e.name))
                    except (ValueError,OSError):continue
                    k=(s.st_dev,s.st_ino)
                    if stat.S_ISREG(s.st_mode) and not s.st_nlink and k not in seen_open:
                        seen_open.add(k);blocks+=s.st_blocks*512;logical+=s.st_size
            opened.update(coverage="partial",allocated_bytes=blocks,logical_bytes=logical,observed_count=len(seen_open))
    except OSError:pass
    opened["reason"]="Only worker-owned open descriptors sampled; system-wide total unknown. Open files may retain blocks until their holder closes them; never restart automatically."
    rows["restic"]["reason"]="External repository, never traversed, never removed. Its capacity is separate."
    docker_top=[]
    for k in ("images","build-cache","containers","volumes"):
        val=docker.get("kinds",{}).get(k,{}) if type(docker) is dict else {}
        rows[k]["daemon_state"]="active" if docker.get("active") is True else "inactive" if docker.get("active") is False else "unknown"
        rows[k]["reason"]="Docker is inactive; no socket was opened and no inventory was started." if rows[k]["daemon_state"]=="inactive" else "Bounded authorized inventory unavailable. No activation, layer summing, prune or volume deletion."
        if val.get("coverage") in ("inventory","partial") and type(val.get("count")) is int:
            rows[k].update(coverage="partial",observed_count=val["count"],inventory_lower_bound=bool(val.get("lower_bound")),
              reason="Authenticated active daemon: bounded inventory, not attributable filesystem blocks. Docker references and persistent volumes are never removed.")
            if k=="build-cache" and type(val.get("reported_nonshared_logical_bytes")) is int:
                rows[k]["logical_bytes"]=val["reported_nonshared_logical_bytes"]
            if k=="containers":docker_top=val.get("objects",[])[:4]

    rows["other"]["reason"]="Filesystem totals also include inaccessible objects, metadata, reserved blocks and open unlinked files. Do not equate this gap with reclaimable space."
    for f in fs:
        f["accounted_allocated_bytes"]=collected_byfs.get(f["id"],0);f["unaccounted_bytes"]=max(0,f["used_bytes"]-f["accounted_allocated_bytes"])
    tops=sorted([x for x in top if x["category"]!="gfctl-temp"],key=lambda x:-x["allocated_bytes"])
    return {"categories":list(rows.values()),"objects":sorted(verified,key=lambda x:(not x["selectable"],-(x["allocated_bytes"] or 0)))[:16]+docker_top+tops[:max(0,10-len(docker_top))],
        "filesystems":fs,"filesystem_bindings":mapping,"reservations":reservations(fs,mapping,rows.values(),docker),"progress":{"objects":objects_seen,"object_limit":budget,
          "elapsed_ms":round((time.monotonic()-start)*1000),"thread_cpu_ms":round((time.thread_time()-cput)*1000),"wall_limit_ms":int(wall*1000),"cpu_limit_ms":int(cpu*1000),"partial":unknown_global or over()}}
