#!/usr/bin/env python3
"""Independent admin witness for an enrolled synthetic guest release matrix. Standalone, no controller imports."""
import contextlib,datetime,hashlib,http.client,json,os,re,sqlite3,ssl,subprocess,sys,time,uuid
from pathlib import Path
C=Path("/etc/gfctl-disposable.json");E=Path("/etc/gfctl-v2");F=Path("/run/gf3-evening-media")
def need(v,tag):
    if not v:raise SystemExit("GFCTL_ENROLL_"+tag)
def sh(argv):
    return subprocess.run(argv,check=True,timeout=30,env={"PATH":"/usr/bin:/bin","LC_ALL":"C","HOME":"/nonexistent"},capture_output=True,stdin=subprocess.DEVNULL).stdout
def read(p):return json.loads(p.read_bytes())
def sha(data):return hashlib.sha256(data).hexdigest()
def main(boot,vm,release,mode):
    c=read(C);m=read(E/"installed-enrollment.json")
    need(os.geteuid()==0 and sh(["/usr/bin/systemd-detect-virt","--vm"]).strip()==b"kvm" and not Path("/opt/gf").exists() and
         m["host_id"]==c["host"]=="lab-a" and c.get("r4_release_lane")=="isolated-qualification@1" and m["scenario"]=="new" and
         vm==c["uuid"]==m["vm_uuid"]==Path("/sys/class/dmi/id/product_uuid").read_text().strip().lower() and
         boot==Path("/proc/sys/kernel/random/boot_id").read_text().strip() and mode in ("read","one-write") and
         release in c["r4_qualification_receipts"],"RELEASE_WITNESS_IDENTITY")
    for af in ("-4","-6"):
        need(not any(x.get("dst")=="default" for x in json.loads(sh(["/usr/sbin/ip","-j",af,"route","show","table","all"]))),"GUEST_ROUTED")
    cur=read(E/"release-active.json")["release"] if (E/"release-active.json").exists() else m["release"];need(cur==release,"WRONG_ACTIVE_RELEASE")
    dr=Path("/var/lib/gfctl-lab-data")/c["run"]/"primary";db=dr/"SQLite.db"
    need((dr.stat().st_dev,dr.stat().st_ino,db.stat().st_dev,db.stat().st_ino)==tuple(m[k] for k in ("volume_device","volume_inode","db_device","db_inode"))
         and (dr/".gfctl-volume-id").read_text().strip()==c["volume_id"][4:],"VOLUME_CHANGED")
    docker=["/usr/bin/docker","--host","unix:///run/docker.sock","--config","/nonexistent"]
    cid=sh([*docker,"ps","--no-trunc","--quiet"]).decode().split();need(len(cid)==1 and re.fullmatch(r"[a-f0-9]{64}",cid[0]),"WRITER_COUNT")
    row=json.loads(sh([*docker,"inspect",cid[0]]))[0];need(cid[0]==read(E/"installed-container.json")["container_id"] and
         row["State"]["Running"] is True and row["State"]["Health"]["Status"]=="healthy" and row["Config"]["Labels"]["org.opencontainers.image.revision"]==release and
         row["HostConfig"]["PortBindings"] in (None,{}) and len(row["NetworkSettings"]["Networks"])==1,"WRITER_IDENTITY")
    slot=next(s for s in read(Path("/mnt/gfctl-offline/r4-release-set.json"))["slots"] if s["release"]==release)
    need(row["Image"] in {slot["image_id"],slot["image_digest"]} and read(E/"writer-boundary.json")["boot_id"]==boot,"WRITER_IDENTITY")
    ctx=ssl.create_default_context(cafile=str(E/"lab-tls.crt"))
    def call(method,path,body=None,token=None,*,status_only=False):
        headers={"Connection":"close","Host":"localhost"}
        if token:headers["Authorization"]="Bearer "+token
        data=None if body is None else json.dumps(body,separators=(",",":")).encode()
        if data:headers["Content-Type"]="application/json"
        conn=http.client.HTTPSConnection("127.0.0.1",18443,timeout=12,context=ctx)
        try:
            conn.request(method,path,body=data,headers=headers);res=conn.getresponse();b=res.read(2<<20)
            if status_only:return res.status
            need(res.status==200,"PRIVATE_GF_HTTP");return b
        finally:conn.close()
    need(json.loads(call("GET","/api/health"))=={"status":"ok","canConnect":True},"PRIVATE_GF_HEALTH")
    pin="gfctl-installed-release-"+c["run"][:16];guard=Path("/var/lib/gfctl-lab-data")/c["run"]/"one-release-write.json"
    if mode=="one-write":
        need(release=="e65a767ad7c58d983484375073a958bd944f6a93" and not guard.exists() and not guard.is_symlink(),"WRONG_FIXTURE_WRITE")
        logged=json.loads(call("POST","/api/auth/login",{"username":(F/"manager-name").read_text().strip(),"password":(F/"manager-password").read_text().strip()}))
        need(logged["session"]["isSystemManager"] is False,"WRONG_MANAGER")
        session=json.loads(call("POST","/api/auth/manager-mode",{"mode":"pc"},logged["accessToken"]));need(session["session"]["workspaceMode"]=="pc","WRONG_MANAGER")
        # Mark intent *before* exactly one business write, not counted login/token handshakes. Never resubmit after uncertainty.
        with guard.open("x") as f:f.write(pin+"\n");f.flush();os.fsync(f.fileno())
        now=datetime.datetime.now(datetime.timezone.utc)
        pushed=json.loads(call("POST","/api/communications",{"title":pin,"body":"Disposable installed release witness",
            "visibleFromUtc":(now-datetime.timedelta(minutes=1)).isoformat(),"deadlineAtUtc":(now+datetime.timedelta(days=1)).isoformat()},session["accessToken"]))
        need(type(pushed.get("id")) is int and pushed.get("title")==pin,"NO_CONFIRMED_WRITE")
        # Fault only the enrolled guest's private TLS health route after the committed POST.
        # Keep the original file and Docker writer in place. Never retry the POST.
        conf=E/"private-nginx.conf";primary=conf.read_bytes();route=b"        location / {"
        need(not conf.is_symlink() and conf.stat().st_uid==0 and primary.count(route)==1 and
             b"listen 127.0.0.1:18443 ssl;" in primary,"UNRECOGNIZED_PROXY")
        def reload_health(contents,status):
            with conf.open("r+b") as output:
                output.write(contents);output.truncate();output.flush();os.fsync(output.fileno())
            sh(["/usr/bin/systemctl","kill","--kill-whom=main","--signal=HUP","gfctl-lab-nginx.service"])
            end=time.monotonic()+10
            while time.monotonic()<end:
                if call("GET","/api/health",status_only=True)==status:return
                time.sleep(.1)
            need(False,"FAULT_RESPONSE")
        try:
            reload_health(primary.replace(route,b"        location = /api/health { return 503; }\n"+route),503)
            need(sh([*docker,"ps","--no-trunc","--quiet"]).decode().split()==cid,"WRITER_CHANGED_ON_FAULT")
        finally:
            reload_health(primary,200)
        need(conf.read_bytes()==primary and json.loads(call("GET","/api/health"))=={"status":"ok","canConnect":True},
             "PROXY_RECOVERY")
    with contextlib.closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as sql:
        sql.execute("PRAGMA query_only=ON");sql.execute("BEGIN")
        need(sql.execute("PRAGMA integrity_check").fetchall()==[("ok",)] and not sql.execute("PRAGMA foreign_key_check").fetchall(),"SQLITE_CHECK")
        ids=[x[0] for x in sql.execute('SELECT MigrationId FROM "__EFMigrationsHistory" ORDER BY MigrationId COLLATE BINARY')]
        gifs=sql.execute("SELECT id,gif_attachment_json FROM communication_message WHERE gif_attachment_json IS NOT NULL").fetchall();need(len(gifs)==1,"ORIGINAL_GIF_MISSING")
        meta=json.loads(gifs[0][1]);gid=uuid.UUID(meta["Key"]);gf=dr/"communication-gifs"/(gid.hex+".gif");b=gf.read_bytes()
        need(len(b)==meta["Size"] and sha(b)==read(F/"fixture.json")["original_gif_sha256"],"ORIGINAL_GIF_CHANGED")
        stores=sql.execute("SELECT id FROM communication_message WHERE title=?",(pin,)).fetchall()
        need(len(stores)==(1 if guard.exists() else 0) and (mode!="one-write" or stores==[(pushed["id"],)]),"POST_WRITE_LOST_OR_DUPLICATED")
    print(json.dumps({"format":"gfctl-native-installed-release-observation/1","release":release,"vm_uuid":vm,"boot_id":boot,"container_id":cid[0],
          "db_device":db.stat().st_dev,"db_inode":db.stat().st_ino,"volume_id":c["volume_id"],"ef_count":len(ids),"ef_head":ids[-1],
          "healthy":True,"integrity_ok":True,"fk_count":0,"gif_sha256":sha(b),"business_marker_count":len(stores),
          "post_commit_tls_503_then_200":mode=="one-write","business_marker_id":stores[0][0] if stores else None}))
if __name__=="__main__":main(*sys.argv[1:])
