#!/usr/bin/env python3
"""Actual independent empty Ubuntu/KVM Docker runtime witnesses. No production paths, published ports, external network or issuer secrets."""
import contextlib,datetime,hashlib,importlib.util,json,os,re,secrets,shutil,sqlite3,stat,struct,subprocess,sys,time,uuid
from pathlib import Path
M=Path("/run/gf3-evening-media");D=Path("/root/gf3-clean-case")
def need(v,m):
    if not v:raise RuntimeError(m)
def sha(p):
    with p.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()
def proc(a,body=None,t=120,check=True):
    r=subprocess.run(list(map(str,a)),input=body,stdin=None if body is not None else subprocess.DEVNULL,
                     capture_output=True,timeout=t,env={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C","HOME":"/nonexistent","DOCKER_CONFIG":"/nonexistent"})
    if check and r.returncode:raise RuntimeError("fixed native tool failed "+Path(a[0]).name+" rc="+str(r.returncode))
    return r
docker=["/usr/bin/docker","--host","unix:///run/docker.sock"]
def dock(*argv,body=None,t=90,check=True):return proc([*docker,*argv],body,t,check)
def importfile(n,p):
    sp=importlib.util.spec_from_file_location(n,p);mod=importlib.util.module_from_spec(sp);sp.loader.exec_module(mod);return mod
def verified_dir():
    uid,boot=sys.argv[1:];mid=Path("/etc/machine-id").read_text().strip()
    need(os.geteuid()==0 and Path("/etc/gf3-qemu-attached").read_text().strip()==uid==Path("/sys/class/dmi/id/product_uuid").read_text().strip().lower() and
         boot==Path("/proc/sys/kernel/random/boot_id").read_text().strip() and not Path("/opt/gf").exists() and
         proc(["/usr/bin/systemd-detect-virt","--vm"]).stdout.strip()==b"kvm" and re.fullmatch(r"[a-f0-9]{32}",mid),"unqualified physical guest")
    need(not D.exists() and not Path("/etc/gfctl-v2").exists() and M.is_mount() and all(not any(x.get("dst")=="default" for x in
         json.loads(proc(["/usr/sbin/ip","-j",af,"route","show","table","all"]).stdout)) for af in ("-4","-6")),"not an empty no-route guest")
    mounts=Path("/proc/self/mountinfo").read_text().splitlines();mounted=[x for x in mounts if x.split()[4]==str(M)]
    need(len(mounted)==1 and "ro" in mounted[0].split()[5].split(",") and mounted[0].split(" - ",1)[1].split()[0]=="iso9660" and
         not any(l.split(" - ",1)[1].split()[0] in {"cifs","nfs","nfs4","virtiofs","9p","vboxsf","fuse.sshfs"} for l in mounts),"unqualified guest mounts")
    proc(["/usr/bin/systemctl","is-active","--quiet","docker.service"])
    need(not dock("ps","-aq").stdout.strip() and not dock("image","ls","-aq").stdout.strip() and not dock("volume","ls","-q").stdout.strip(),"reuse of a nonempty Docker daemon refused")
    return uid,mid,boot

def main():
    uid,mid,boot=verified_dir();os.umask(0o077);D.mkdir(mode=0o700)
    e=json.loads(Path("/etc/gf3-expected-stock.json").read_bytes());prod=json.loads((M/"producer.json").read_bytes())
    # Executed only after a new positively identified VM and independent source-signing ring are present; preserve safe negative labels.
    pp=proc(["/usr/bin/python3","-IB",M/"strict_import.py",uid],t=780,check=False)
    if pp.returncode:
        flags=[l for l in pp.stderr.decode(errors="replace").splitlines() if l.startswith(("RuntimeError:","ValueError:"))]
        raise RuntimeError("source import failed: "+(flags[-1][:210] if flags else "no verified terminal import"))
    transport=json.loads(pp.stdout)
    h=importfile("installed_host",M/"installed_host.py");image={"release":e["product_sha"],"image_digest":e["platform_digest"],"image_id":e["config_digest"]}
    meta=h.signed_image_source(image,(M/"installed-oci-manifest.json").read_bytes(),(M/"installed-oci-config.json").read_bytes())
    ref="localhost:5000/gfctl-disposable@"+e["platform_digest"]
    identity=h.local_image_identity(image,meta,json.loads(dock("image","inspect",ref).stdout)[0])
    need(transport["runtime_id"]==identity["runtime_image_id"] and transport["empty_daemon_original"] is True,"runtime/source evidence mismatch")
    # Real unconfigured WebApi.dll introspection; no candidate-provided command or SQL enters the host.
    cat=dock("run","--rm","--pull","never","--network","none","--read-only","--cap-drop","ALL","--security-opt","no-new-privileges",
             "--tmpfs","/tmp:rw,noexec,nosuid,nodev,size=48m","-e","ASPNETCORE_ENVIRONMENT=GfctlEvidenceLab","-e","DOTNET_ENVIRONMENT=GfctlEvidenceLab",
             ref,"--gfctl-v2-inspect-ef",t=100).stdout
    catalog=json.loads(cat);need(0<len(cat)<=8<<20 and len(catalog["migrations"])==e["ef_count"],"unqualified compiled migration catalog")
    (D/"compiled-ef.json").write_bytes(cat)
    # Positively observe an internal private bridge with no public interface; app itself has no NIC, HTTP is read inside it.
    cidr="192.168.248.0/29"
    net=dock("network","create","--driver","bridge","--internal","--ipv6=false","--subnet",cidr,"--gateway","192.168.248.1",
             "--opt","com.docker.network.bridge.name=br-gf3proxy","gf3-clean-trusted").stdout.decode().strip()
    n=json.loads(dock("network","inspect",net).stdout)[0]
    need(n["Id"]==net and n["Internal"] is True and n["Scope"]=="local" and not n["EnableIPv6"] and not n["Containers"]
         and n["IPAM"]["Config"][0]["Subnet"]==cidr,"wrong synthetic proxy bridge")
    root=Path("/var/lib/gfctl-clean-case");need(not root.exists(),"existing synthetic data");root.mkdir(mode=0o755)
    data=root/"synthetic";shutil.copytree(M/"seed",data);checks=json.loads((M/"fixture.json").read_bytes());db=data/"SQLite.db"
    need(sha(db)==checks["database_sha256"],"fixture SHA differs")
    for p in (data,*data.rglob("*")):
        need(not p.is_symlink() and (p.is_file() or p.is_dir()),"foreign fixture member");os.chown(p,1654,1654);p.chmod(0o700 if p.is_dir() else 0o600)
    def state():
        with contextlib.closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as c:
            need(c.execute("PRAGMA integrity_check").fetchall()==[("ok",)] and not c.execute("PRAGMA foreign_key_check").fetchall(),"integrity or FK error")
            history=[x[0] for x in c.execute('SELECT MigrationId FROM "__EFMigrationsHistory" ORDER BY MigrationId COLLATE BINARY')]
            rows=c.execute("SELECT id,gif_attachment_json FROM communication_message WHERE gif_attachment_json IS NOT NULL").fetchall()
            need(len(rows)==1,"wrong original fixture");key=json.loads(rows[0][1]);gid=uuid.UUID(key["Key"])
            need(sha(data/"communication-gifs"/(gid.hex+".gif"))==checks["original_gif_sha256"],"original GIF changed")
            return history,rows[0][0],gid,key
    before,msg,gid,attrs=state();need(len(before)==90,"unexpected original GF DB")
    hh=hashlib.sha256(b"gfctl-sqlite-history-v1\0")
    for k in before:
        b=k.encode();hh.update(struct.pack(">I",len(b))+b)
    stamps=root/"independent";stamps.mkdir();stamps.chmod(0o755);ticket=secrets.token_hex(16)
    for p,body in ((stamps/"generation","v2"),(stamps/"volume",ticket),(data/".gfctl-volume-id",ticket)):
        need(not p.exists(),"existing marker");p.write_text(body+"\n");p.chmod(0o444)
    values={"ASPNETCORE_ENVIRONMENT":"Production","DatabaseStartup__Generation":"v2","DatabaseStartup__RequireExistingDatabase":"true",
            "DatabaseStartup__BackupBeforeMigrate":"true","DatabaseStartup__ExpectedSchemaSha256":e["schema"],"ConnectionStrings__Default":"Data Source=/data/SQLite.db",
            "GF3_TRUSTED_PROXY_CIDR":cidr,"AllowedHosts":"localhost;127.0.0.1","Jwt__SigningKey":secrets.token_hex(48),"Push__Enabled":"false",
            "Smtp__Host":"127.0.0.1","Smtp__Port":"2525","AdminTools__Enabled":"false"}
    ep=D/"test.env";ep.write_text("".join(k+"="+v+"\n" for k,v in values.items()))
    args=["--pull","never","--network","none","--cap-drop","ALL","--security-opt","no-new-privileges","--read-only",
          "--tmpfs","/tmp:rw,noexec,nosuid,nodev,size=48m","--user","1654:1654","--pids-limit","192","--memory","1g","--env-file",str(ep)]
    for src,dst,ro in ((data,"/data",False),(stamps/"generation","/run/gfctl/enrolled-generation",True),(stamps/"volume","/run/gfctl/enrolled-volume",True)):
        args+=["--mount",f"type=bind,source={src},target={dst},bind-propagation=rprivate"+(",readonly" if ro else "")]
    if e["ef_count"]!=90:
        z=dock("run","--rm",*args,"-e","DatabaseStartup__BeforeSchemaSha256=409025dbfc4154af603c0966cc9f5f390b5cf0ee4560695dab43deab6a002263",
               "-e","DatabaseStartup__BeforeHistorySha256="+hh.hexdigest(),ref,"--gf3-maintenance-migrate",t=140,check=False)
        if z.returncode:raise RuntimeError("actual maintenance did not prepare synthetic DB rc="+str(z.returncode))
    hist,_,_,_=state();need(len(hist)==e["ef_count"],"wrong actual migrated history")
    cid=dock("create","--restart","no",*args,ref).stdout.decode().strip()
    def row():
        im=json.loads(dock("inspect",cid).stdout)[0];h.verified_container_image(image,im,identity)
        need(im["Id"]==cid and im["HostConfig"]["NetworkMode"]=="none" and not im["HostConfig"]["Privileged"] and
             not im["HostConfig"]["PortBindings"] and im["Config"]["Image"]==ref and
             {x["Destination"] for x in im["Mounts"] if x.get("Type")=="bind"}=={"/data","/run/gfctl/enrolled-generation","/run/gfctl/enrolled-volume"} and
             all(x.get("Type")=="bind" or (x.get("Type")=="tmpfs" and x.get("Destination")=="/tmp") for x in im["Mounts"]),"unsafe app placement")
        return im
    need(row()["State"]["Status"]=="created","already running unexpected app")
    def http(method,path,body=None,token=None):
        need(re.fullmatch(r"/[A-Za-z0-9_./-]*",path) and method in ("POST","GET"),"wrong test route")
        cfg='url = "http://127.0.0.1:8080'+path+'"\n'
        if token:
            need(re.fullmatch(r"[A-Za-z0-9._-]+",token),"invalid test auth");cfg+='header = "Authorization: Bearer '+token+'"\n'
        if body is not None:
            obj=json.dumps(body,separators=(",",":"));cfg+='header = "Content-Type: application/json"\ndata-binary = "'+obj.replace("\\","\\\\").replace('"','\\"')+'"\n'
        z=dock("exec","--interactive",cid,"curl","--noproxy","*","--max-time","8","--silent","--show-error","--request",method,"--header","Host: localhost",
               "--write-out","\n%{http_code}","--config","-",body=cfg.encode(),t=12,check=False)
        need(z.returncode==0 and b"\n" in z.stdout,"fixed local HTTP unavailable")
        raw,code=z.stdout.rsplit(b"\n",1);need(code==b"200" and len(raw)<8<<20,"fixed local HTTP returned "+code.decode(errors="replace"));return raw
    dock("start",cid);marker="isolation-canary-"+secrets.token_hex(10)
    try:
        for i in range(65):
            rr=row();need(rr["State"]["Running"],"normal app exited code="+str(rr["State"]["ExitCode"]))
            try:
                hs=json.loads(http("GET","/api/health"))
                if hs.get("status")=="ok" and hs.get("canConnect") is True:break
            except (ValueError,RuntimeError):pass
            time.sleep(1)
        else: raise RuntimeError("no healthy installed app HTTP")
        need(dock("exec",cid,"id","-u").stdout.strip()==b"1654","root application refused")
        index=http("GET","/");assets=e["assets"];need(hashlib.sha256(index).hexdigest()==assets["index"],"served HTML differs from OCI")
        js=http("GET",assets["js_path"]);need(len(js)>100 and hashlib.sha256(js).hexdigest()==assets["js"],"served JS differs from OCI")
        ver=http("GET","/version.json");need(hashlib.sha256(ver).hexdigest()==assets["version"] and json.loads(ver)["buildId"].endswith(e["product_sha"]),"served version differs")
        login=json.loads(http("POST","/api/auth/login",{"username":(M/"manager-name").read_text().strip(),"password":(M/"manager-password").read_text().strip()}))
        need(login["session"]["isSystemManager"] is False,"unexpected privilege")
        mode=json.loads(http("POST","/api/auth/manager-mode",{"mode":"pc"},login["accessToken"]));need(mode["session"]["workspaceMode"]=="pc","no normal manager session")
        token=mode["accessToken"];listing=json.loads(http("GET","/api/communications",token=token))
        need(any(z["id"]==msg and uuid.UUID(z["gif"]["key"])==gid for z in listing if z.get("gif")),"no original communication via GF")
        got=http("GET",f"/api/communications/{msg}/gif/{gid}",token=token)
        need(len(got)==attrs["Size"] and hashlib.sha256(got).hexdigest()==checks["original_gif_sha256"],"served GF GIF differs")
        when=datetime.datetime.now(datetime.timezone.utc)
        pushed=json.loads(http("POST","/api/communications",{"title":marker,"body":"Disposable independent witness","visibleFromUtc":(when-datetime.timedelta(minutes=1)).isoformat(),
                            "deadlineAtUtc":(when+datetime.timedelta(days=1)).isoformat()},token))
        need(type(pushed.get("id")) is int and pushed["title"]==marker,"no synthetic stock committed write")
    finally:
        if row()["State"]["Running"]:dock("stop","--time","20",cid,t=50)
    need(not row()["State"]["Running"],"writer still running");after,_,_,_=state();need(hist==after,"history changed during ordinary use")
    with contextlib.closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as cr:
        need(cr.execute("SELECT title FROM communication_message WHERE id=?",(pushed["id"],)).fetchall()==[(marker,)],"normal API write not durable")
    need(all(not proc(["/usr/sbin/ip",af,"route","show","default"]).stdout.strip() for af in ("-4","-6")),"a default route became active")
    result={"format":"gfctl-native-stock-observed/1","scope":"disposable-lab-only","release_eligible":False,"consumer_vm_uuid":uid,"consumer_machine_id":mid,
            "boot_id":boot,"product_sha":e["product_sha"],"product_tree":e["product_tree"],"archive_sha256":e["archive_sha256"],
            "producer_workflow_sha":e["controller_sha"],"producer_run_id":e["run"],"producer_attempt":e["attempt"],
            "platform_digest":e["platform_digest"],"config_digest":e["config_digest"],"runtime_image_id":identity["runtime_image_id"],
            "id_semantics":identity["id_semantics"],"rootfs_chain_sha256":identity["rootfs_chain_sha256"],"container_id":cid,
            "health_200":True,"html_equals_archive":True,"actual_js_bytes":len(js),"authenticated_gif_verified":True,
            "integrity_ok":True,"no_external_route":True,"producer_signature_verified":True,"ef_entry_count":len(after),"fk_violations":0,
            "real_authorized_gf_write_committed":True,"compiled_bytes_sha256":sha(D/"compiled-ef.json"),"stock_maintenance_used":e["ef_count"]!=90,
            "transport":transport["transport"],"actual_native_daemon_started_empty":True}
    print(json.dumps(result,sort_keys=True))

if __name__=="__main__":main()
