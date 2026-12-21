"""Private, read-only broker projections. There is no client-controlled Docker API, selector or destination."""
import hashlib,http.client,json,os,re,socket,stat,subprocess,time
from pathlib import Path
from gfctl.core.lab import Blocked
from gfctl.core.storage_objects import need
LIMIT=192<<10
RESOURCES={
 "containers":"/v1.44/containers/json?all=1&limit=33",
 "images":"/v1.44/images/json?all=0",
 "volumes":"/v1.44/volumes",
 "build-cache":"/v1.44/system/df?type=build-cache"}
class _BudgetExpired(BaseException):
    pass
def limited_read(rt,which):
    # This process receives one fixed request on a socket-activated root broker; do not extend expensive probes past the caller's deadline.
    import signal,threading
    need(which in ("storage-docker-view","storage-protected-images") and threading.current_thread() is threading.main_thread()
         and signal.getitimer(signal.ITIMER_REAL)==(0.0,0.0),"dedicated bounded read worker required")
    def timeout(*_):raise _BudgetExpired()
    old=signal.signal(signal.SIGALRM,timeout);signal.setitimer(signal.ITIMER_REAL,1.35 if which=="storage-docker-view" else 3.2)
    try:return inventory(rt) if which=="storage-docker-view" else protected(rt)
    except _BudgetExpired as ex:raise Blocked("bounded root observation expired; no data or mutation claimed") from ex
    finally:
        signal.setitimer(signal.ITIMER_REAL,0);signal.signal(signal.SIGALRM,old)
def daemon_active():
    # A connection to an inactive socket-activated daemon could start Docker: do not make that connection.
    rc=subprocess.run(["/usr/bin/systemctl","--system","is-active","--quiet","docker.service"],stdin=subprocess.DEVNULL,
      stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=False,timeout=.45,env={"PATH":"/usr/bin:/bin","LANG":"C"}).returncode
    need(rc in (0,3),"Docker unit state unavailable");return rc==0
def remaining(due):
    n=due-time.monotonic();need(n>.015,"Docker observation time limit reached");return min(n,.35)
def fixed_get(kind,due,*,enrolled_id=None):
    if kind=="enrolled-log":
        need(type(enrolled_id) is str and re.fullmatch("[0-9a-f]{64}",enrolled_id),"no independently authenticated application id")
        path="/v1.44/containers/"+enrolled_id+"/json"
    else:path=RESOURCES[kind]
    ctl=Path("/run/docker.sock");mode=ctl.lstat()
    need(ctl.parent.resolve(strict=True)==Path("/run") and stat.S_ISSOCK(mode.st_mode) and mode.st_uid==0 and not mode.st_mode&0o007,"untrusted Docker listener")
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as s:
        s.settimeout(remaining(due));s.connect(str(ctl))
        from gfctl.adapters.channel import peer_uid
        need(peer_uid(s)==0,"only root-owned Docker engine accepted")
        s.sendall(("GET "+path+" HTTP/1.1\r\nHost: local\r\nConnection: close\r\n\r\n").encode("ascii"))
        with http.client.HTTPResponse(s) as resp:
            resp.begin();need(resp.status==200,"read-only Docker resource unavailable")
            if resp.length is not None:need(0<=resp.length<=LIMIT,"Docker inventory exceeds response bound")
            b=bytearray()
            while True:
                s.settimeout(remaining(due));chunk=resp.read1(min(8192,LIMIT-len(b)+1))
                if not chunk:break
                b.extend(chunk);need(len(b)<=LIMIT,"Docker inventory exceeds response bound")
            return json.loads(b)
def project(kind,raw,salt):
    if kind=="volumes":raw=raw.get("Volumes")
    if kind=="build-cache":raw=raw.get("BuildCache")
    if raw is None:raise Blocked("no coverage for this resource")
    need(type(raw) is list and all(type(x) is dict for x in raw),"unexpected Docker inventory")
    rows=raw[:32];truncated=len(raw)>len(rows);z={"count":len(rows),"coverage":"partial" if truncated else "inventory","lower_bound":truncated}
    # These are API logical sizes, never POSIX allocated blocks or a guaranteed amount reclaimable.
    if kind=="containers":
        seen=[];total=0
        for r in rows:
            cid=r.get("Id");state=r.get("State");need(type(cid) is str and re.fullmatch("[0-9a-f]{64}",cid) and state in ("created","running","paused","restarting","removing","exited","dead"),"unknown container identity/state")
            if state not in ("created","exited","dead"):continue
            total+=1;oid=hashlib.sha256((salt+cid).encode("ascii")).hexdigest()[:10]
            if len(seen)<6:seen.append({"id":"view-container-"+oid,"category":"containers","label":"Stopped container / "+oid,
                "allocated_bytes":None,"logical_bytes":None,"age_seconds":None,"status":"unknown","recoverable":False,"selectable":False,
                "reason":"A stopped container may retain private state. Age and name do not establish ownership; never remove from Storage."})
        z.update(count=total,objects=seen)
    if kind=="images":z["size_note"]="Docker layers may be shared; per-image logical sizes are never summed."
    if kind=="build-cache":
        used=[r.get("Size") for r in rows if r.get("Shared") is False and r.get("InUse") is False]
        if all(type(x) is int and x>=0 for x in used):z["reported_nonshared_logical_bytes"]=sum(used)
    return z
def enrolled_log(rt,due):
    # Only the independently signed GF3 instance, and then only its private regular logfile metadata.
    remaining(due);s=rt.active();need(s is not None,"no current instance");m=rt.signed(s);cid=rt.h.c_id(m)
    row=fixed_get("enrolled-log",due,enrolled_id=cid);need(row.get("Id")==cid and row.get("HostConfig",{}).get("LogConfig",{}).get("Type")=="json-file","non-file or unknown Docker log driver")
    root=Path("/var/lib/docker");folder=root/"containers"/cid;expected=folder/(cid+"-json.log")
    need(row.get("LogPath")==str(expected) and root.resolve(strict=True)==root,"not the enrolled fixed Docker log namespace")
    from gfctl.core.storage_objects import mount_id
    fd=os.open(root,os.O_PATH|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        separate=mount_id(fd)
        for part in ("containers",cid,cid+"-json.log"):
            old=fd;fd=os.open(part,os.O_PATH|os.O_NOFOLLOW,dir_fd=old);os.close(old)
            stat_=os.fstat(fd);need(mount_id(fd)==separate and not stat.S_ISLNK(stat_.st_mode) and stat_.st_uid==0,"uncertain Docker log identity")
        need(stat.S_ISREG(stat_.st_mode) and stat_.st_nlink==1,"uncertain Docker log type")
        return {"dev":stat_.st_dev,"inode":stat_.st_ino,"logical":stat_.st_size,"allocated":stat_.st_blocks*512}
    finally:os.close(fd)
def inventory(rt):
    need(rt.base["host_id"]=="lab-a" and rt.base["scenario"]=="new","no root inventory on another role")
    due=time.monotonic()+1.15;z={"active":False,"kinds":{}}
    if not daemon_active():return z
    z["active"]=True
    try:
        # Only for a locally present, independently signed next slot. Missing inputs never become 0.
        s=rt.active();need(s is not None and s in rt.slots,"no identified source release");i=rt.slots.index(s)+1
        z["candidate"]={"state":"no-next-signed-release"}
        if i<len(rt.slots):
            t=rt.slots[i];ident=rt.h.image(rt.signed(t));need(ident["platform_digest"]==t["image_digest"],"candidate image differs")
            z["candidate"]={"state":"already-local-signed","release":t["release"],"image_incremental_bytes":0,
                "same_catalog":s["catalog_sha256"]==t["catalog_sha256"] and s["schema_sha256"]==t["schema_sha256"]}
    except (ValueError,TypeError,KeyError,OSError,RuntimeError,subprocess.SubprocessError):z["candidate"]={"state":"unknown"}
    for kind in RESOURCES:
        try:z["kinds"][kind]=project(kind,fixed_get(kind,due),rt.base["instance"])
        except (ValueError,TypeError,KeyError,OSError,http.client.HTTPException,Blocked):z["kinds"][kind]={"coverage":"unknown","count":None}
    try:z["app_log"]=enrolled_log(rt,due)
    except (ValueError,TypeError,KeyError,OSError,RuntimeError,subprocess.SubprocessError,http.client.HTTPException):pass
    return z
def protected(rt):
    """Fixed identity/signed set only. No shell, path, selector, pull, image write, or lock recursion."""
    need(rt.base["host_id"]=="lab-a" and rt.base["scenario"]=="new" and daemon_active(),"protected images unavailable on this role")
    s=rt.active();need(s is not None and s in rt.slots,"active release is not in the signed set")
    active=rt.h.image(rt.signed(s));i=rt.slots.index(s);prior=None
    if i:
        prior=rt.h.image(rt.signed(rt.slots[i-1]))
    def item(release,ident):
        need(re.fullmatch("sha256:[0-9a-f]{64}",ident["platform_digest"]) and re.fullmatch("sha256:[0-9a-f]{64}",ident["runtime_image_id"]),"unknown local image identity")
        return {"release":release,"platform_digest":ident["platform_digest"],"runtime_image_id":ident["runtime_image_id"]}
    return {"active":item(s["release"],active),"rollback":item(rt.slots[i-1]["release"],prior) if prior else None,
            "status":"present" if prior else "no-previous-signed-release","set":rt.checksum}
