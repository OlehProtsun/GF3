"""GUEST-ONLY real GF3 two-image qualification on a newly generated owned specimen.
This independent rehearsal is NOT an installed server-control adapter and cannot select a host,
docker context, volume, credential, existing container, image tag or database from arguments.
Read REAL-IMAGE-QUALIFICATION.md; no fallback to fake pins, fixtures or positive results.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import subprocess
import sys
import time
import uuid

BUNDLE=Path("/run/gfctl-v2-qualified-rollback")
TRIALS=Path("/var/lib/gfctl-v2-rollback-trials")
HEX=r"[0-9a-f]{64}"
PIN=r"sha256:"+HEX
ENV={"PATH":"/usr/bin:/bin","HOME":"/nonexistent","LANG":"C","DOCKER_CONFIG":"/nonexistent"}
STATES=("prepare","plan","apply")
REPO="127.0.0.1:5000/gfctl/gf3"


def need(ok,message):
    if not ok: raise ValueError(message)


def sha(raw): return hashlib.sha256(raw).hexdigest()


def encode(obj): return json.dumps(obj,sort_keys=True,separators=(",",":"),allow_nan=False).encode()


def hfile(p):
    with p.open("rb") as f: return hashlib.file_digest(f,"sha256").hexdigest()


def trusted(p, *, directory=False, size=1<<20):
    need(p.is_absolute() and p==p.resolve(strict=True),"Missing or indirect controller-owned path")
    s=p.stat()
    need(s.st_uid==0 and s.st_mode & 0o077 == 0 and
         (stat.S_ISDIR(s.st_mode) if directory else (stat.S_ISREG(s.st_mode) and s.st_nlink==1 and s.st_size<=size)),
         "Untrusted guest enrollment, capsule or trial record")
    return p


def provisioned(lease_sha):
    need(sys.platform=="linux" and os.geteuid()==0 and re.fullmatch(HEX,lease_sha or ""),
         "BLOCKED: root inside independently enrolled disposable Linux guest required")
    trusted(BUNDLE,directory=True); trusted(TRIALS,directory=True)
    raw=trusted(BUNDLE/"lease.json").read_bytes()
    need(sha(raw)==lease_sha,"Controller console lease hash mismatch")
    d=json.loads(raw)
    need(isinstance(d,dict),"Malformed disposable lease")
    need(d["format"]=="gfctl-disposable-real-rollback/1" and d["host"] in ("lab-a","lab-b") and
         re.fullmatch("[0-9a-f]{32}",d["run"]) and d["egress"]=="blocked" and d["independent_console"] is True and
         d["synthetic_fixture"] is True and d["scenario"] in ("healthy","post-marker-503") and time.time()<d["expires_at"]<=time.time()+86400*2,
         "Unrecognized, stale or unisolated guest lease")
    need(d["machine_id"]==Path("/etc/machine-id").read_text().strip() and
         str(uuid.UUID(d["vm_uuid"]))==Path("/sys/class/dmi/id/product_uuid").read_text().strip().lower(),
         "Wrong actual guest machine/hypervisor identity")
    need(d["current"]!=d["prior"] and d["current"]["revision"]!=d["prior"]["revision"] and
         d["current"]["config"]!=d["prior"]["config"] and d["current"]["platform"]!=d["prior"]["platform"],
         "A tag or duplicate build cannot prove two genuine releases")
    for role in ("current","prior"):
        x=d[role]
        need(re.fullmatch(r"[a-f0-9]{40}",x["revision"]) and re.fullmatch(PIN,x["config"]) and re.fullmatch(PIN,x["platform"]),
             "Wrong expected image identity")
        raw=trusted(BUNDLE/(role+".oci-manifest.json")).read_bytes(); m=json.loads(raw)
        need("sha256:"+sha(raw)==x["platform"] and m.get("schemaVersion")==2 and
             m.get("mediaType") in ("application/vnd.oci.image.manifest.v1+json","application/vnd.docker.distribution.manifest.v2+json")
             and m["config"]["digest"]==x["config"] and m["layers"],"Index/tag, config ID or platform digest does not match")
    need(re.fullmatch(HEX,d["fixture_sha256"]) and re.fullmatch(HEX,d["schema"]),"Missing fixed specimen schema and hash")
    return d


def docker(*args,data=None,more_env=None,timeout=45):
    # No pull/build, client/SSH agent, contexts or registry fallback. All commands are library-constructed.
    r=subprocess.run(["/usr/bin/docker","--host","unix:///var/run/docker.sock",*args],input=data,
                     env={**ENV,**(more_env or {})},capture_output=True,timeout=timeout)
    if r.returncode: raise ValueError("Isolated Docker "+args[0]+" failed; not a compatibility result.")
    return r.stdout.decode("utf-8").strip()


def daemon_check(d):
    need(d["daemon_id"] and docker("info","--format","{{.ID}}")==d["daemon_id"],"Unexpected Docker daemon")
    for role in ("current","prior"):
        x=d[role]
        items=json.loads(docker("image","inspect",REPO+"@"+x["platform"]))
        need(len(items)==1 and items[0]["Id"]==x["config"] and items[0]["Os"]=="linux" and
             items[0]["Architecture"]=="amd64" and items[0]["Config"]["Labels"]["org.opencontainers.image.revision"]==x["revision"] and
             REPO+"@"+x["platform"] in items[0]["RepoDigests"],"Physical loaded image does not match controller/platform witness")


def record(p,doc):
    raw=encode(doc)+b"\n"; fd=os.open(p,os.O_EXCL|os.O_CREAT|os.O_WRONLY,0o600)
    with os.fdopen(fd,"wb") as w: w.write(raw); w.flush(); os.fsync(w.fileno())
    fd=os.open(p.parent,os.O_DIRECTORY|os.O_RDONLY)
    try: os.fsync(fd)
    finally: os.close(fd)
    need(json.loads(p.read_bytes())==doc,"Record was not durably read back")


def read(p): return json.loads(trusted(p).read_bytes())


def conn(path,ro=True):
    return sqlite3.connect(path.resolve(strict=True).as_uri()+("?mode=ro" if ro else "?mode=rw"),uri=True,timeout=4)


def state(data):
    with closing(conn(data/"SQLite.db")) as c:
        c.execute("BEGIN")
        need(c.execute("PRAGMA integrity_check").fetchall()==[("ok",)] and c.execute("PRAGMA foreign_key_check").fetchone() is None,
             "SQLite consistency or FK failure")
        rows=hashlib.sha256()
        for line in c.iterdump():
            b=line.encode();rows.update(len(b).to_bytes(8,"big"));rows.update(b)
        history=list(c.execute("SELECT MigrationId,ProductVersion FROM __EFMigrationsHistory ORDER BY MigrationId"))
    files={};m=data/"communication-gifs"
    for f in sorted(m.iterdir()):
        need(re.fullmatch("[0-9a-f]{32}\.gif",f.name) and not f.is_symlink() and f.is_file() and f.stat().st_nlink==1,"Unknown media")
        files[f.name]=hfile(f)
    need(files,"No independently readable synthetic media")
    return {"data":rows.hexdigest(),"media":files,"history":sha(encode(history)),
            "device":data.stat().st_dev,"inode":data.stat().st_ino}


def clone(source,dest,identity):
    dest.mkdir(mode=0o700); (dest/"communication-gifs").mkdir(mode=0o700)
    for f in (source/"communication-gifs").iterdir():
        need(re.fullmatch("[0-9a-f]{32}\.gif",f.name) and not f.is_symlink() and f.is_file() and f.stat().st_nlink==1 and
             f.stat().st_size<=1<<20,"Not a small owned fixture media file")
        (dest/"communication-gifs"/f.name).write_bytes(f.read_bytes())
    with closing(conn(source/"SQLite.db")) as src, closing(sqlite3.connect(dest/"SQLite.db")) as dst: src.backup(dst)
    (dest/".gfctl-volume-id").write_text(identity+"\n",encoding="ascii")
    for p in (dest,*dest.iterdir(),*(dest/"communication-gifs").iterdir()):
        if p.name==".gfctl-volume-id": p.chmod(0o444);continue
        os.chown(p,1654,1654);p.chmod(0o700 if p.is_dir() else 0o600)


def observed(cid,d):
    need(re.fullmatch(HEX,cid),"Unrecognized container ID")
    table=json.loads(docker("container","inspect",cid))
    need(len(table)==1 and table[0]["Id"]==cid and table[0]["Config"]["Labels"]["gfctl.v2.owned-trial"]==d["run"],
         "Container is not owned by this disposable attempt")
    return table[0]


def stop(cid,d):
    if observed(cid,d)["State"]["Running"]: docker("stop","--time","12",cid,timeout=25)
    need(not observed(cid,d)["State"]["Running"],"Container did not stop")


def spawn(role,data,w,d,phase):
    x=d[role]; binds={"enrolled-generation":"/run/gfctl/enrolled-generation","enrolled-volume":"/run/gfctl/enrolled-volume"}
    env={"ASPNETCORE_ENVIRONMENT":"Production","DOTNET_ENVIRONMENT":"Production","DatabaseStartup__Generation":"v2",
         "ConnectionStrings__Default":"Data Source=/data/SQLite.db","DatabaseStartup__RequireExistingDatabase":"true",
         "DatabaseStartup__BackupBeforeMigrate":"true","DatabaseStartup__ExpectedSchemaSha256":d["schema"],
         "GF3_TRUSTED_PROXY_CIDR":"172.31.254.0/24","AllowedHosts":"localhost;127.0.0.1","Push__Enabled":"false",
         "Jwt__SigningKey":secrets.token_hex(48)}
    flags=[]
    for src,dst in binds.items(): flags+=["--mount",f"type=bind,src={w/src},dst={dst},readonly"]
    cid=docker("create","--pull","never","--network","none","--restart","no","--read-only","--cap-drop","ALL",
               "--security-opt","no-new-privileges","--pids-limit","128","--memory","1g","--user","1654:1654",
               "--label","gfctl.v2.owned-trial="+d["run"],"--tmpfs","/tmp:rw,noexec,nosuid,nodev,size=32m",
               "--mount",f"type=bind,src={data},dst=/data",*flags,*[v for k in env for v in ("-e",k)],
               REPO+"@"+x["platform"],more_env=env)
    info=observed(cid,d)
    mounts={m["Destination"]:(m["Source"],m["RW"]) for m in info["Mounts"] if m["Type"]=="bind"}
    need(mounts=={"/data":(str(data),True),**{dst:(str(w/src),False) for src,dst in binds.items()}} and
         info["Image"]==x["config"] and info["HostConfig"]["NetworkMode"]=="none" and not info["HostConfig"]["Privileged"]
         and not info["HostConfig"]["PortBindings"] and info["HostConfig"]["RestartPolicy"]["Name"]=="no",
         "Actual mounts, image identity, privilege or networking differ")
    record(w/(phase+"-container.json"),{"id":cid,"config":x["config"],"platform":x["platform"]})
    record(w/(phase+"-WRITES_MAY_RESUME.json"),{"id":cid,"volume_inode":data.stat().st_ino,"time":time.time()})
    docker("start",cid)
    for _ in range(75):
        st=observed(cid,d)["State"]
        need(st["Running"],"Image stopped before readiness; compatibility NOT proven")
        try:
            if request(cid,"/api/health").get("canConnect") is True:return cid
        except (ValueError,TypeError):pass
        time.sleep(1)
    raise ValueError("Image failed real readiness")


def request(cid,path,method="GET",body=None,token=None):
    need(path in {"/api/health","/api/auth/login","/api/employee-ui-state","/api/employee-ui-state/notifications/read"},
         "Request outside isolated fixed probe")
    args=["exec","-i",cid,"curl","--silent","--show-error","--fail","--max-time","8","--request",method,"--config","-"]
    opts=['url = "http://127.0.0.1:8080'+path+'"','header = "Content-Type: application/json"']
    if token:
        need(re.fullmatch("[A-Za-z0-9_.-]{10,6000}",token),"Invalid lab login receipt")
        opts.append('header = "Authorization: Bearer '+token+'"')
    if body is not None:
        # curl config JSON escaping; bearer and one-time fixture credential do not enter argv or logs.
        opts.append("data = "+json.dumps(json.dumps(body,separators=(",",":"))))
    raw=docker(*args,data=("\n".join(opts)+"\n").encode())
    return json.loads(raw) if raw else {}


def login(cid):
    password=trusted(BUNDLE/"fixture-password",size=128).read_text().strip()
    need(re.fullmatch(HEX,password),"No one-time test login provisioned")
    return request(cid,"/api/auth/login","POST",{"username":"fixture-worker","password":password})["accessToken"]


def confirmed(data,marker):
    with closing(conn(data/"SQLite.db")) as c:
        return c.execute("""SELECT count(*) FROM employee_notification_read n JOIN employee_account a
          ON a.employee_id=n.employee_id WHERE a.username='fixture-worker' AND n.notification_id=?""",(marker,)).fetchone()==(1,)


def write_read(cid,data,marker,token):
    request(cid,"/api/employee-ui-state/notifications/read","POST",{"notificationIds":[marker]},token)
    need(confirmed(data,marker),"Independent second connection did not see committed GF3 marker")
    need(marker in request(cid,"/api/employee-ui-state",token=token)["readNotificationIds"],"GF3 did not read its committed marker")


def check_proxy(current,w,d,*,fault,phase):
    # This retained Nginx runs in the isolated app network namespace; no published ports or external routes.
    nginx=d.get("nginx_config_id")
    need(isinstance(nginx,str) and re.fullmatch(PIN,nginx),"Missing independently pinned Nginx config ID")
    image=json.loads(docker("image","inspect",nginx))
    need(len(image)==1 and image[0]["Id"]==nginx,"Wrong isolated proxy image")
    cfg=w/(phase+"-nginx.conf")
    handler=("add_header X-GFCTL-Test-Fault final-public always; return 503;" if fault else
             "add_header X-GFCTL-Probe real-health always; proxy_set_header Host localhost; proxy_pass http://127.0.0.1:8080/api/health;")
    cfg.write_text("pid /tmp/nginx.pid; error_log stderr; events {} http { access_log off; client_body_temp_path /tmp/body; "
                   "proxy_temp_path /tmp/proxy; fastcgi_temp_path /tmp/fcgi; uwsgi_temp_path /tmp/uwsgi; "
                   "scgi_temp_path /tmp/scgi; server { listen 127.0.0.1:18083; location = /final-health { "
                   +handler+" } } }",encoding="ascii")
    cfg.chmod(0o444)
    proxy=docker("create","--pull","never","--network","container:"+current,"--restart","no","--read-only",
                 "--label","gfctl.v2.owned-trial="+d["run"],"--cap-drop","ALL","--security-opt","no-new-privileges",
                 "--user","65534:65534","--tmpfs","/tmp:rw,noexec,nosuid,nodev,size=16m",
                 "--mount",f"type=bind,src={cfg},dst=/etc/nginx/nginx.conf,readonly","--entrypoint","nginx",
                 nginx,"-g","daemon off;")
    p=observed(proxy,d)
    need(p["Image"]==nginx and p["HostConfig"]["NetworkMode"]=="container:"+current,"Unexpected test proxy identity or network")
    record(w/(phase+"-proxy-container.json"),{"id":proxy,"config":nginx})
    try:
        docker("start",proxy)
        for _ in range(25):
            try:
                status=docker("exec",current,"curl","--silent","--show-error","--max-time","3","-D","-",
                              "http://127.0.0.1:18083/final-health")
                if fault and " 503 " in status.splitlines()[0] and "x-gfctl-test-fault: final-public" in status.lower(): return
                if (not fault and " 200 " in status.splitlines()[0] and "x-gfctl-probe: real-health" in status.lower() and
                        '"canConnect":true' in status): return
            except (ValueError,IndexError):pass
            time.sleep(.25)
        raise ValueError("Expected HTTP status/body from the isolated local proxy not observed")
    finally: stop(proxy,d)


def prepare(w,d):
    # Duplicates/reboots never reuse or replace another trial's container or data.
    w.mkdir(mode=0o700)
    identity=secrets.token_hex(16)
    for f,v in (("enrolled-generation","v2"),("enrolled-volume",identity)):
        (w/f).write_text(v+"\n",encoding="ascii");(w/f).chmod(0o444)
    src=trusted(BUNDLE/"specimen",directory=True)
    need(hfile(trusted(src/"SQLite.db",size=64<<20))==d["fixture_sha256"],"Wrong pre-generated SQLite specimen")
    need(not any(os.path.lexists(src/("SQLite.db"+suffix)) for suffix in ("-wal","-shm","-journal")),
         "Independent fixture hash must describe the entire cold SQLite source; companion journal refused")
    actual=state(src)
    need(isinstance(d.get("fixture_media"),dict) and bool(d["fixture_media"]) and actual["media"]==d["fixture_media"],
         "Independently enrolled complete synthetic media hashes differ")
    with closing(conn(src/"SQLite.db")) as c:
        need(c.execute("SELECT username FROM employee_account").fetchall()==[("fixture-worker",)] and
             c.execute("SELECT count(*) FROM employee").fetchone()==(2,),"Only the generated Hero fixture is eligible")
    data=w/"active"
    clone(src,data,identity)
    current=spawn("current",data,w,d,"original")
    marker="gfctl-current-"+secrets.token_hex(16)
    write_read(current,data,marker,login(current))
    if d["scenario"]=="post-marker-503":
        need(confirmed(data,marker),"Marker not independently committed before final public check")
        check_proxy(current,w,d,fault=True,phase="expected-503")
        stop(current,d)
        record(w/"post-marker-recovery.json",{"state":"RECOVERY_REQUIRED","status":503,"marker":marker,
                                              "writers_fenced":True,"current_db_preserved":True})
    baseline=state(data)
    clone(data,w/"private-copy",identity)
    copy=w/"private-copy"
    oldrow="gfctl-expired-"+secrets.token_hex(16)
    with closing(conn(copy/"SQLite.db",False)) as db,db:
        db.execute("""INSERT INTO employee_notification_read(employee_id,notification_id,read_at_utc)
                     SELECT employee_id,?,'2001-01-01 00:00:00' FROM employee_account WHERE username='fixture-worker'""",(oldrow,))
    need(confirmed(copy,oldrow),"Missing positive worker precondition")
    prior=spawn("prior",copy,w,d,"private-prior")
    try:
        # Check before any /employee-ui-state GET (the GET can itself remove expired rows).
        for _ in range(40):
            if not confirmed(copy,oldrow):break
            time.sleep(.25)
        need(not confirmed(copy,oldrow),"Prior real GF3 background retention job never processed the isolated row")
        oldtoken=login(prior)
        need(marker in request(prior,"/api/employee-ui-state",token=oldtoken)["readNotificationIds"],"Old image cannot read new data")
        write_read(prior,copy,"gfctl-old-write-"+secrets.token_hex(16),oldtoken)
        after=state(copy)
        need(after["history"]==baseline["history"] and after["media"]==baseline["media"],"Clone history/media changed")
    finally: stop(prior,d)
    need(state(data)==baseline and confirmed(data,marker),"Live specimen changed during old-image proof")
    result={"format":"gfctl-real-rollback-proof/1","run":d["run"],"current":d["current"],"prior":d["prior"],
            "basis":baseline,"marker":marker,"qualified_at":time.time(),"checks":["ordinary-readiness","GF3-authenticated-read",
            "GF3-authenticated-write-second-client","actual-hosted-worker","history","media","data-unchanged"],
            "production_authorized":False}
    record(w/"proof.json",result);return result


def plan(w,d,lease):
    proof=read(w/"proof.json"); basis=state(w/"active"); current=read(w/"original-container.json")["id"]
    need(proof["current"]==d["current"] and proof["prior"]==d["prior"] and proof["run"]==d["run"] and
         0<=time.time()-proof["qualified_at"]<=86400 and observed(current,d)["State"]["Running"] is (d["scenario"]=="healthy") and proof["basis"]==basis and
         confirmed(w/"active",proof["marker"]),"Qualification stale, current container unavailable or active data changed")
    need(not (w/"apply-intent.json").exists(),"An apply was already claimed; inspect actual journal/data first")
    return {"action":"return-only-prior-image","lease":lease,"proof":sha(encode(proof)),"identity":d["run"],
            "basis":basis,"prior":d["prior"],"current_id":current,"database_action":"none"}


def apply(w,d,lease,incoming,confirmation,request_id):
    x=incoming["plan"]
    need(isinstance(request_id,str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,62}",request_id) and
         sha(encode(x))==confirmation and x["at"]<=time.time()<x["at"]+600 and
         x["facts"]==plan(w,d,lease),"Separate fresh exact consent required; no mutation")
    record(w/"apply-intent.json",{"request":request_id,"plan":confirmation})
    current=x["facts"]["current_id"];data=w/"active"; prior=None
    stop(current,d)
    try:
        need(state(data)==x["facts"]["basis"],"A last-minute committed write changed the plan, keep current data")
        # No restore, destructive Down, database copy or volume replacement in this phase.
        prior=spawn("prior",data,w,d,"rollback")
        marker=read(w/"proof.json")["marker"];tok=login(prior)
        need(confirmed(data,marker) and marker in request(prior,"/api/employee-ui-state",token=tok)["readNotificationIds"],
             "Previously committed row not visible through older active GF3")
        check_proxy(prior,w,d,fault=False,phase="replacement-healthy")
        after=state(data);before=x["facts"]["basis"]
        need(all(after[k]==before[k] for k in ("inode","device","history","media")) and not observed(current,d)["State"]["Running"],
             "Wrong volume/history/media or another writer present")
        result={"outcome":"observed-real-image-only-rollback","request":request_id,"prior":d["prior"],
                "fresh_markers":True,"data_volume_preserved":True,"production_authorized":False}
        record(w/"completed.json",result);return result
    except Exception:
        if prior: stop(prior,d)
        elif (w/"rollback-container.json").is_file(): stop(read(w/"rollback-container.json")["id"],d)
        record(w/"recovery-required.json",{"preserve_current_data":True,"request":request_id})
        raise


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=STATES);parser.add_argument("--lease-sha256",required=True)
    parser.add_argument("--confirm");parser.add_argument("--request-id")
    a=parser.parse_args()
    d=provisioned(a.lease_sha256) # mandatory: before the first daemon command or any mutation
    daemon_check(d);w=TRIALS/d["run"]
    if a.action=="prepare":
        need(not os.path.lexists(w),"Existing trial: never reinitialize or replay it")
        try: result=prepare(w,d)
        except Exception:
            # Touch only the full IDs independently located in THIS new operation and labelled with its lease.
            if w.is_dir():
                for label in ("private-prior","original"):
                    entry=w/(label+"-container.json")
                    if entry.is_file(): stop(read(entry)["id"],d)
            raise
    elif a.action=="plan":
        trusted(w,directory=True);p={"at":time.time(),"facts":plan(w,d,a.lease_sha256)}
        result={"plan":p,"digest":sha(encode(p))}
    else:
        trusted(w,directory=True);raw=sys.stdin.buffer.read(16385);need(len(raw)<=16384,"Oversized plan input")
        result=apply(w,d,a.lease_sha256,json.loads(raw),a.confirm,a.request_id)
    print(json.dumps(result,sort_keys=True))


if __name__=="__main__":
    try: main()
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error,subprocess.TimeoutExpired) as exc:
        print("BLOCKED / no success receipt:",str(exc),file=sys.stderr);sys.exit(3)
