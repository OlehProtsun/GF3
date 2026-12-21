"""Guest-side nonproduction acceptance, fixed media/commands; stdout contains public lab receipts only."""
import argparse, base64, hashlib, io, json, os, platform, pty, re, select, shutil, sqlite3, stat, subprocess, sys, tarfile, time
from pathlib import Path
M=Path("/run/gfctl-v1-fixture");FIRST=Path("/run/gf3-evening-media");SEL=Path("/mnt/gfctl-offline")
INSTALL=Path("/opt/gfctl-v2-tool");ETC=Path("/etc/gfctl-r4")
R3="3da3c9d10177e75ceeb9508dcecfe7fd06049492";TREE="a0bf238fb368d59d23ad5334f275da8280f37902"
APP_ARCH="3a52204b22c8255d751ef3aaa95ce4a96a032ea957354c90638494632974b283"
MNF="sha256:4c1b3242a7d09a785451ff86f10f7c2d7f03132a926e11e0309ad3da8e49456d"
CFG="sha256:eba6f5939eb404e0a077c4e5c0040a16b54494b94519f71befe706852206ea8e"
GIF="communication-gifs/aabbccddeeff00112233445566778899.gif"
MENU="582200f62900359d7e7593ba430c3d35ce10129e47842826bd585bab9b7b995a"
SAFE={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LANG":"C.UTF-8","LC_ALL":"C.UTF-8","HOME":"/root","OPENSSL_CONF":"/dev/null","NO_PROXY":"*","no_proxy":"*","GIT_CONFIG_NOSYSTEM":"1","GIT_CONFIG_GLOBAL":"/dev/null","GIT_OPTIONAL_LOCKS":"0","GIT_TERMINAL_PROMPT":"0"}
def need(c,m):
    if not c:raise RuntimeError(m)
def h(x):return hashlib.sha256(x).hexdigest()
def fh(p):
    with p.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()
def canon(d):return json.dumps(d,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False).encode()
def cmd(*args,body=None,expect=0,timeout=60,extra=None):
    p=subprocess.run([str(x) for x in args],input=body,stdin=None if body is not None else subprocess.DEVNULL,
      stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout,env={**SAFE,**(extra or {})})
    if p.returncode!=expect:
        # Never propagate child output, subprocess arguments, env, or credentials.
        # Report only fixed shipped source names + line numbers and one fixed tool name.
        label=Path(str(args[0])).name
        allowed={"assemble_stack.py","verify_restore.py","verified_nginx.py","linked_gif.py","lab_tls.py"}
        frames=[]
        for fn,line in re.findall(rb'File "[^"\n]*/([A-Za-z0-9_]+[.]py)", line ([0-9]{1,5})',p.stderr[-12000:]):
            name=fn.decode("ascii")
            if name in allowed:frames.append(name+":"+line.decode("ascii"))
        raise RuntimeError("lab command "+label+" failed (rc "+str(p.returncode)+")"+(" at "+",".join(frames[-3:]) if frames else ""))
    return p.stdout
def val(*a,**kw):return cmd(*a,**kw).decode().strip()
def j(*a,**kw):return json.loads(cmd(*a,**kw))
def write(path,b,mode=0o600):
    with path.open("xb") as f:f.write(b)
    path.chmod(mode)
def is_ro(p):
    q=j("/usr/bin/findmnt","--json","-T",p,"-o","TARGET,FSTYPE,OPTIONS")["filesystems"]
    need(len(q)==1 and q[0]["target"]==str(p) and q[0]["fstype"]=="iso9660" and "ro" in q[0]["options"].split(","),"unexpected fixture media mount")
def boot():return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
def mid():return Path("/etc/machine-id").read_text().strip()
def dmi():return Path("/sys/class/dmi/id/product_uuid").read_text().strip().lower()
def nonempty_assertions():
    need(sys.flags.optimize==0 and os.geteuid()==0 and platform.machine()=="x86_64" and
      platform.freedesktop_os_release().get("VERSION_ID")=="26.04" and
      val("/usr/bin/systemd-detect-virt","--vm") in ("kvm","qemu"),"wrong test guest")
    need(not val("/usr/sbin/ip","-4","route","show","table","all","default") and not val("/usr/sbin/ip","-6","route","show","table","all","default"),"default route in test guest")
    m=Path("/proc/self/mountinfo").read_bytes()
    need(not re.search(rb" - (?:vboxsf|9p|virtiofs|nfs4?|cifs|fuse\.sshfs) ",m),"host sharing detected")
    is_ro(M);is_ro(FIRST)
def check_helper_inputs(inv):
    need(inv["r3"]==R3 and inv["tree"]==TREE and inv["media_sha256"]=="ef1955ae757c8b966c83248350331bd3a30f658ced11f387f8ebf05ab3368629","unexpected structural payload")
def protected_root(p):
    for x in (p,*p.parents):
        s=x.lstat();need(s.st_uid==0 and not stat.S_ISLNK(s.st_mode) and not s.st_mode&0o022,"unsafe test root")
def primary_setup(w,nonce,inv):
    # Not repeatable on an existing host. No writes before the no-default-route, signed scope & sterile preflight.
    need(not any(os.path.lexists(p) for p in (w,INSTALL,ETC,Path("/opt/gf"),Path("/var/lib/gf3-deploy"),Path("/usr/local/bin/gfctl"),Path("/etc/gfctl"))),"guest is not fresh for optional v1 analogue")
    need(not val("docker","ps","-aq") and val("systemctl","is-active","docker.service")=="active"
         and val("systemctl","is-enabled","docker.service")=="enabled","unexpected Docker insertion or boot policy")
    fx=M/"fixture"; stock=FIRST/"application.oci.tar";protected_root(fx)
    need(fh(stock)==APP_ARCH and fh(fx/"source.pack")==inv["source_pack_sha256"] and fh(fx/"nginx.oci.tar")==inv["nginx_sha256"],"wrong pinned binaries")
    with tarfile.open(stock,"r:") as ar:
        def entry(d):
            r=ar.getmember("blobs/sha256/"+d[7:]);need(r.isfile() and r.size<2**20,"expected image metadata")
            b=ar.extractfile(r).read();need(h(b)==d[7:],"modified original OCI blob");return json.loads(b)
        man,cfg=entry(MNF),entry(CFG);need(man["config"]["digest"]==CFG and cfg["config"]["Labels"]["org.opencontainers.image.revision"]==R3 and len(man["layers"])==9,"wrong R3 GF3 original")
    w.mkdir(mode=0o700);os.chdir(w)
    fixture=json.loads((FIRST/"fixture.json").read_bytes())
    need(set(fixture)=={"database_sha256","original_gif_sha256"} and fixture["original_gif_sha256"]==inv["media_sha256"]
         and re.fullmatch("[a-f0-9]{64}",fixture["database_sha256"]),"invalid independently prepared R3 synthetic seed identity")
    seed=FIRST/"seed";need({f.relative_to(seed).as_posix() for f in seed.rglob("*") if f.is_file()}=={"SQLite.db",GIF},"unexpected media files")
    for rel,d in (("SQLite.db",fixture["database_sha256"]),(GIF,inv["media_sha256"])):
        f=seed/rel;protected_root(f);need(f.is_file() and f.stat().st_size<16*1024**2 and fh(f)==d,"fresh signed seed differs")
        dest=w/"synthetic"/rel;dest.parent.mkdir(exist_ok=True,parents=True,mode=0o700);write(dest,f.read_bytes())
    # Verify the actual fields, not expectations copied into a fixture JSON.
    with sqlite3.connect((w/"synthetic/SQLite.db").as_uri()+"?mode=ro&immutable=1",uri=True) as db:
        history=db.execute("select count(*),max(MigrationId) from __EFMigrationsHistory").fetchone()
        refs=db.execute("select gif_attachment_json from communication_message where gif_attachment_json is not null").fetchall()
        need(history==(90,"20261219160000_AddEmployeeHeroThemes") and db.execute("pragma integrity_check").fetchall()==[("ok",)]
             and not db.execute("pragma foreign_key_check").fetchall() and len(refs)==1,"wrong EF90 schema, integrity or linked GIF inventory")
        import uuid
        ref={k.lower():v for k,v in json.loads(refs[0][0]).items()}
        need(uuid.UUID(ref["key"]).hex==Path(GIF).stem and ref["size"]==(w/"synthetic"/GIF).stat().st_size==42,"linked GIF does not match seed")
    need(fh(fx/"v1-menu")==MENU,"pinned v1 menu differs");write(w/"v1-menu",(fx/"v1-menu").read_bytes())
    cmd("git","init","-q","--initial-branch=PROD2","/opt/gf")
    cmd("git","-C","/opt/gf","index-pack","--stdin",body=(fx/"source.pack").read_bytes())
    write(Path("/opt/gf/.git/shallow"),(R3+"\n").encode())
    cmd("git","-C","/opt/gf","update-ref","refs/heads/PROD2",R3);cmd("git","-C","/opt/gf","read-tree","HEAD");cmd("git","-C","/opt/gf","checkout-index","--all")
    cmd("git","-C","/opt/gf","fsck","--strict","--no-reflogs");need(val("git","-C","/opt/gf","rev-parse","HEAD^{tree}")==TREE,"wrong local v1 analogue checkout")
    for p in ("/usr/local/libexec/gf3","/var/lib/gf3-deploy","/etc/gfctl","/var/backups/gf3","/var/lib/gfctl"):
        loc=Path(p);loc.mkdir(mode=0o700,parents=True,exist_ok=True);protected_root(loc)
    for n in ("gf3_prepare_release.py","gf3_release.py","gf3_maintenance.py","gf3_guard.py"):
        write(Path("/usr/local/libexec/gf3")/n,(Path("/opt/gf/deploy/security")/n).read_bytes())
    for n in ("gf3-guard.service","gf3-guard.timer"):
        write(Path("/etc/systemd/system")/n,(Path("/opt/gf/deploy/security")/n).read_bytes(),0o644)
    write(Path("/usr/local/bin/gfctl"),(w/"v1-menu").read_bytes(),0o755)
    for n,x in (("gf3.oci.tar",stock),("nginx.oci.tar",fx/"nginx.oci.tar"),("verified_local_mirror.py",fx/"verified_nginx.py")):
        (w/n).symlink_to(x)
    a={"source_sha":R3,"prior_ef":"20261219160000_AddEmployeeHeroThemes","seed_files":{"primary/"+GIF:inv["media_sha256"]}}
    from_nginx={"nginx_pin":"nginx@sha256:e34b30a4e3653605a212b827a52133b54fb40b187547e5899ecd5f0cbe5f9e90",
        "nginx_config":"sha256:4e1344beeb5325f610d40944e24a9cdfda2854969343779710cd8bfab9b5b09b","nginx_manifest":"sha256:e34b30a4e3653605a212b827a52133b54fb40b187547e5899ecd5f0cbe5f9e90"}
    k={"gf3_manifest":MNF,"gf3_config":CFG,"source_sha":R3,"gf3_diff_ids":cfg["rootfs"]["diff_ids"],**from_nginx}
    write(w/"analogue-objects.json",canon(a));write(w/"expected.json",canon(k))
    for n in ("assemble_stack.py","verify_restore.py"):
        cmd("/usr/bin/python3","-I","-B",fx/n,extra={"GF3_TEST_NONCE":nonce},timeout=790)
    # Bootstrap authority package keys originate on a distinct runner private dir; no private key enters this VM.
    for p in (ETC,ETC/"trust"):p.mkdir(mode=0o755)
    for n in ("publisher.pem","observations.pem","lab-authority.pem"):
        write(ETC/"trust"/n,(M/"trust"/n).read_bytes(),0o444)
    return {"setup":True,**independent(w,nonce,inv)}
def guard():
    # OnActiveSec=5min is untouched: no manual start, no timer acceleration. Only this real boot counts.
    cmd("/usr/bin/systemctl","is-active","--quiet","gf3-guard.timer")
    need(val("/usr/bin/systemctl","show","gf3-guard.service","-p","Result","--value")=="success","Guard has not completed successfully")
    p=cmd("/usr/bin/journalctl","--system","--boot","--no-pager","--quiet","--lines=1","--output=json",
          "--output-fields=MESSAGE,__REALTIME_TIMESTAMP",'--grep="outcome": *"completed"',"_SYSTEMD_UNIT=gf3-guard.service","_TRANSPORT=stdout","_UID=0")
    need(0<len(p)<=16384,"no recent completed Guard stdout in this boot");entry=json.loads(p);body=json.loads(entry["MESSAGE"])
    age=time.time()-int(entry["__REALTIME_TIMESTAMP"])/1e6
    need(0<=age<=450 and body.get("outcome")=="completed" and "last_error" in body and body["last_error"] is None and
         re.fullmatch("[a-f0-9]{32}",body.get("last_run_id","")) and type(body.get("reloaded")) is bool,"stale, skipped or failed Guard completion")
    feeds=body.get("sources") or {};return {"id":body["last_run_id"],"reloaded":body["reloaded"],"age_s":round(age,2),
       "offline_feed_failures":sum(1 for row in feeds.values() if row.get("last_error"))}


def linked(container):
    import importlib.util
    sp=importlib.util.spec_from_file_location("linked_gif",M/"fixture/linked_gif.py");mod=importlib.util.module_from_spec(sp);sp.loader.exec_module(mod)
    return mod.check(container,FIRST/"seed/SQLite.db",json.loads((FIRST/"fixture.json").read_bytes()))


def selected(slot):
    need(slot in ("prior","candidate"),"unknown fixture slot")
    if SEL.is_mount():
        current=val("findmnt","-n","-o","FSROOT","--mountpoint",SEL)
        need(current in ("/prior","/candidate"),"refuse to unmount a foreign filesystem")
        cmd("/usr/bin/umount",SEL)
    if not SEL.exists():SEL.mkdir(mode=0o755)
    protected_root(SEL);need(not any(SEL.iterdir()),"occupied disposable bootstrap destination")
    cmd("/usr/bin/mount","--bind",M/slot,SEL);cmd("/usr/bin/mount","-o","remount,bind,ro",SEL);is_ro(SEL)
    need(val("findmnt","-n","-o","FSROOT","--mountpoint",SEL)=="/"+slot,"wrong immutable operator slot medium")
def independent(w,nonce,inv):
    need(w.is_dir(),"v1 fixture not prepared");os.chdir(w)
    db=Path("/var/lib/docker/volumes")/("gf3-analogue-"+nonce)/"_data"
    app=j("docker","inspect","gf3-gf3-app-1")[0];ng=j("docker","inspect","gf3-nginx-1")[0]
    # Do not export container environment or credentials. Verify the pinned runtime and exact one working volume consumer.
    need(app["State"]["Status"]=="running" and app["State"]["Health"]["Status"]=="healthy" and app["Image"] in {CFG,MNF} and ng["State"]["Status"]=="running","v1 containers not both ready")
    cfg=json.loads((w/"expected.json").read_bytes())
    need(ng["Image"]==val("docker","image","inspect","--format","{{.Id}}",cfg["nginx_pin"]) and ng["Image"] in {cfg["nginx_manifest"],cfg["nginx_config"]},"wrong v1 proxy")
    need(all(x["HostConfig"]["RestartPolicy"]["Name"]=="unless-stopped" for x in (app,ng)) and
         val("docker","ps","-q","--no-trunc","--filter","volume=gf3-analogue-"+nonce)==app["Id"],"wrong restart policy or extra writer")
    need(val("systemctl","is-active","gf3-guard.timer")=="active" and val("systemctl","is-enabled","gf3-guard.timer")=="enabled","Guard autostart unavailable")
    for n in ("gf3_prepare_release.py","gf3_release.py","gf3_maintenance.py","gf3_guard.py"):
        need(fh(Path("/usr/local/libexec/gf3")/n)==fh(Path("/opt/gf/deploy/security")/n),"unexpected v1 helper")
    for n in ("gf3-guard.timer","gf3-guard.service"):
        need(fh(Path("/etc/systemd/system")/n)==fh(Path("/opt/gf/deploy/security")/n),"unexpected Guard unit")
    need(fh(Path("/usr/local/bin/gfctl"))==MENU and b"GF3 Production Control" in cmd("/usr/local/bin/gfctl","help"),"v1 menu not preserved")
    net=j("docker","network","inspect","gf3_gf3-internal")[0]
    ns=ng["NetworkSettings"]["Networks"]; aps=app["NetworkSettings"]["Networks"]
    need(net["Internal"] is True and net["Driver"]=="bridge" and net["IPAM"]["Config"][0]["Subnet"]=="172.29.76.0/24"
         and set(ns)==set(aps)=={"gf3_gf3-internal"} and ns["gf3_gf3-internal"]["NetworkID"]==aps["gf3_gf3-internal"]["NetworkID"]==net["Id"]
         and ns["gf3_gf3-internal"]["IPAddress"]=="172.29.76.3" and aps["gf3_gf3-internal"]["IPAddress"]=="172.29.76.2"
         and not ng["HostConfig"]["PortBindings"] and not any((ng["NetworkSettings"]["Ports"] or {}).values()),"proxy not confined to enrolled private bridge")
    health=j("curl","--noproxy","*","--silent","--fail","--max-time","8","--cacert",w/"tls/lab-ca.pem",
            "--resolve","gf3-v1-lab.invalid:443:172.29.76.3","https://gf3-v1-lab.invalid/api/health")
    need(health["status"]=="ok" and health["canConnect"] is True,"actual v1 TLS application health failed")
    ev=json.loads((w/"restore-evidence.json").read_bytes())
    copy=w/"recovery-point";need(ev["integrity"] is True and ev["actual_restored_gf3_http_health"] is True and ev["synthetic"] is True and
          time.time()-7200<=ev["captured_at"]<=time.time()+1 and fh(copy/GIF)==fh(db/GIF)==inv["media_sha256"],"backup/restore witness absent")
    with sqlite3.connect((copy/"SQLite.db").as_uri()+"?mode=ro&immutable=1",uri=True) as con:
        need(con.execute("pragma integrity_check").fetchall()==[("ok",)] and not con.execute("pragma foreign_key_check").fetchall(),"restore copy invalid")
        count,head=con.execute("select count(*),max(MigrationId) from __EFMigrationsHistory").fetchone()
        need(count==90 and head=="20261219160000_AddEmployeeHeroThemes","restored schema differs")
    # Read a coherent online SQLite snapshot, not mutable raw SQLite/WAL bytes.
    import importlib.util
    sp=importlib.util.spec_from_file_location("fixture_live_db",M/"fixture/synthetic_db.py");reader=importlib.util.module_from_spec(sp);sp.loader.exec_module(reader)
    live_digest=reader.logical_sha(db/"SQLite.db")
    v1_release=json.loads(Path("/var/lib/gf3-deploy/active/release.json").read_bytes())["sha"]
    need(v1_release==val("git","-C","/opt/gf","rev-parse","HEAD")==R3,"release checkout differs")
    return {"boot_id":boot(),"machine_id":mid(),"vm_uuid":dmi(),"app":app["Id"],"app_image":app["Image"],"nginx":ng["Id"],"nginx_image":ng["Image"],
            "menu_sha":MENU,"schema":head,"restore_time":ev["captured_at"],"copy_sha":fh(copy/"SQLite.db"),"live_logical_sqlite_sha256":live_digest,"gif_sha":fh(copy/GIF),"release":R3,"https":True,
            "restore_preboot_health":True,"sole_live_consumer":True,"guard_timer_enabled_active":True,"private_tls_peer":"172.29.76.3:443","published_host_ports":0}
def checked_record(name,body):
    need(name in ("disposable-v1.json","v1-observations.json") and isinstance(body,dict) and set(body)=={"payload","signature"},"unknown stage record")
    d=base64.b64decode(body["payload"],validate=True);sig=base64.b64decode(body["signature"],validate=True)
    need(0<len(d)<=8192 and len(sig)==64,"bad externally signed record")
    which="lab-authority" if name=="disposable-v1.json" else "observations"
    # Replace only the explicitly named synthetic read-only record after verifying signature on the same bytes.
    p=ETC/("next-"+name);ps=ETC/("next-"+name+".sig");write(p,d);write(ps,sig)
    try:
        cmd("openssl","pkeyutl","-verify","-rawin","-pubin","-inkey",ETC/"trust"/(which+".pem"),"-in",p,"-sigfile",ps)
        os.replace(ps,ETC/(name+".sig"));os.replace(p,ETC/name)
    finally:
        if p.exists():p.unlink()
        if ps.exists():ps.unlink()
def launcher(*a,expect=0):return j("/bin/sh",SEL/"run-verified",*a,expect=expect)
def tui(as_user=None):
    master,slave=pty.openpty();buf=b""
    import fcntl,termios,struct
    fcntl.ioctl(slave,termios.TIOCSWINSZ,struct.pack("HHHH",32,120,0,0))
    proc=subprocess.Popen([str(INSTALL/"current/gfctl")],stdin=slave,stdout=slave,stderr=slave,close_fds=True,start_new_session=True,
                         cwd="/",env={**SAFE,"HOME":as_user.pw_dir if as_user else "/root","TERM":"xterm-256color","COLUMNS":"120","LINES":"32"},
                         **({"user":as_user.pw_uid,"group":as_user.pw_gid,"extra_groups":[]} if as_user else {}));os.close(slave)
    try:
        until=time.monotonic()+14
        while time.monotonic()<until and len(buf)<1024**2:
            if select.select([master],[],[],.3)[0]:
                try:buf+=os.read(master,65536)
                except OSError:break
            if all(x in buf for x in (b"READ ONLY",b"GF3:",b"unknown")):break
        need(b"READ ONLY" in buf and b"GF3:" in buf and b"unknown" in buf,"packaged installed TUI did not render actual passive screen")
        os.write(master,b"q");need(proc.wait(timeout=8)==0,"installed TUI failed to exit on q")
    finally:
        if proc.poll() is None:proc.kill();proc.wait()
        os.close(master)
    return True
def operator(expected,plain_user="gfctl-lab"):
    c=INSTALL/"current/gfctl";s=j(c,"--json","self","check");status=j(c,"--json","status")
    need(s.get("core")=="stdlib" and status.get("source")==expected and status["live"] is False and status["writer_connected"] is False,"incorrect selected side-by-side client")
    blocked=j(c,"--json","app","start",expect=3);need(blocked.get("result")=="BLOCKED","writer unexpectedly exposed on v1")
    import pwd
    need(plain_user in ("gfctl-lab","nobody"),"unexpected test ordinary-user role")
    user=pwd.getpwnam(plain_user);need(user.pw_uid>0 and user.pw_gid>0,"privileged test ordinary user")
    def as_plain(*args,code=0):
        proc=subprocess.run([str(c),*args],cwd="/",stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
            env={**SAFE,"HOME":user.pw_dir},user=user.pw_uid,group=user.pw_gid,extra_groups=[],timeout=15)
        need(proc.returncode==code,"ordinary-user command returned an unexpected status");return json.loads(proc.stdout)
    u=as_plain("--json","status")
    need(u.get("source")==expected and u["live"] is False and u["writer_connected"] is False and
         as_plain("--json","app","start",code=3).get("result")=="BLOCKED","ordinary user obtained unexpected managed access")
    return {"source":expected,"self_check":True,"real_terminal":tui(),"ordinary_user_real_terminal":tui(user),"ordinary_user_status":True,
            "ordinary_user_writer_blocked":True,"live":False,"writer_blocked":True}
def main(a):
    spec=json.loads(sys.stdin.buffer.read(32769));need(len(canon(spec))<=32768 and isinstance(spec,dict),"oversized request")
    nonempty_assertions();nonce=spec["nonce"]
    need(re.fullmatch("[0-9a-f]{8}",nonce) and val("hostname")=="gf3ev-adoption-"+nonce and spec["uuid"]==dmi(),"not commissioned disposable v1 guest")
    w=Path("/root/gf3-v1-qual-"+nonce);inv=json.loads((M/"inventory.json").read_bytes());check_helper_inputs(inv)
    need(h(canon(inv))==spec["inventory_sha256"],"supplemental medium differs")
    if a=="setup":return primary_setup(w,nonce,inv)
    if a=="identity":return {"vm_uuid":dmi(),"boot_id":boot(),"machine_id":mid()}
    if a=="evidence":return independent(w,nonce,inv)
    if a=="guard":return guard()
    if a=="linked":return linked("gf3-gf3-app-1")
    if a=="mount":selected(spec["slot"]);return {"selected":spec["slot"]}
    if a=="enroll":checked_record("disposable-v1.json",spec["signed"]);return {"enrolled":True}
    if a=="witness":checked_record("v1-observations.json",spec["signed"]);return {"witness":True}
    if a=="facts":return launcher("facts")
    if a=="exercise":
        action=spec["action"];need(action in ("place","tool-rollback","uninstall"),"unknown tool action")
        p=launcher("plan",action);need(p["result"] in ("PLAN_ONLY","NO_CHANGE") and p["production"] is False,"no valid software plan")
        plan=p["plan"];need(all(plan[k] is False for k in ("v1_replacement","service_start","writer_activation","database_restore","application_restart")),"installer proposed disallowed side effects")
        # Host checks and separately signs/requests the exact plan before an apply call; never self-approve here.
        return {"result":p["result"],"approval":p["approval"],"expires":p["expires"],"plan":plan}
    if a=="apply":
        need(spec["action"] in ("place","tool-rollback","uninstall") and re.fullmatch("[a-f0-9]{64}",spec["approval"]) and type(spec["expires"]) is int,"explicit approval missing")
        return launcher("apply",spec["action"],"--confirm",spec["approval"],"--expires",str(spec["expires"]))
    if a=="operator":return operator(spec["expected"])
    if a=="withdrawn":
        need(not os.path.lexists(INSTALL/"current/gfctl") and not os.path.lexists(INSTALL/"current/client.py"),"v2 executable still installed")
        return {"executable_removed":True}
    raise ValueError("unknown fixture command")
if __name__=="__main__":
    try:print(json.dumps(main(sys.argv[1]),sort_keys=True));sys.exit(0)
    except Exception as e:
        print(json.dumps({"result":"BLOCKED","reason":str(e) if type(e) in (RuntimeError,ValueError) else type(e).__name__}));sys.exit(3)
