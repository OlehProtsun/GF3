"""Physical same-schema [11] rehearsal. Only isolated TEST authorities, never production admission.
Unmodified installed TUI/adapter, native Control protocol, signer verifiers, stock prepare and engine.
The two external boundaries are an explicitly separate LAB ingress grant and a local-only Git/CI mirror.
"""
import base64, contextlib, datetime, fcntl, hashlib, importlib.util, json, os, re, secrets, shutil, socket, sqlite3, stat, struct, subprocess as sp, sys, tempfile, time
from pathlib import Path
from types import SimpleNamespace
from prepare_images import BASE,ASSET,ASSET_BYTES,REF,check_host,cmd,digest,git,need
import bridge_scope as transport
HERE=Path(__file__).resolve().parent
R=Path("/var/lib/gfctl-first-lab-"+os.environ.get("GITHUB_RUN_ID","invalid"))
META=R/"inputs.json"; STATE=R/"state"; SRC=R/"source"; BIN=R/"installed"; REG=R/"site"; TRUST=R/"trust"; MIRROR=R/"isolated-mirror.git"
DOMAIN="gfctl-first.invalid"; VOL="gf3-data"; NET="gf3_gf3-internal"
ORDER=("v1","v2","next","next2"); LABEL="org.gf3.disposable.first-transition"
NGINX="nginx@sha256:83cc137be6094da4a311e2882a048eb15d463ff06250f4c05dd611d27468bdce"
GIF=bytes.fromhex("47494638396101000100800000000000ffffff21ff0b")+b"NETSCAPE2.0"+bytes.fromhex("0301000000")+bytes.fromhex("2c0000000001000100000202440100")*2+b"\x3b"
def canon(x):return json.dumps(x,ensure_ascii=True,sort_keys=True,separators=(",",":")).encode()
def data(p):return json.loads(Path(p).read_bytes())
def write(p,b,mode=0o600):
    if not isinstance(b,bytes):b=canon(b)+b"\n"
    p.write_bytes(b);p.chmod(mode)
def append(tag,**d):
    with open(R/"steps.jsonl","ab") as f:f.write(canon(dict(stage=tag,timestamp=int(time.time()),**d))+b"\n");f.flush();os.fsync(f.fileno())
def mkdir(p,mode=0o700):
    p.mkdir(mode,parents=True,exist_ok=False);p.chmod(mode)
def mod(name,p):
    spec=importlib.util.spec_from_file_location(name,p);m=importlib.util.module_from_spec(spec);sys.modules[name]=m;spec.loader.exec_module(m);return m
def dk(*args,**kw):return cmd("docker",*args,**kw)
def describe(path):
    s=path.lstat();return [s.st_dev,s.st_ino]
def runtime_source():
    need(os.geteuid()==0 and os.environ.get("GF3_BRIDGE_LAB")=="retained-synthetic-only","root LAB session not requested")
    check_host()
    need(re.fullmatch(r"[1-9][0-9]{0,15}",os.environ["GITHUB_RUN_ID"]) and os.uname().nodename!="gf-prod-01","not disposable")
def labkey(role):
    path=R/"keys"/role
    cmd("ssh-keygen","-q","-t","ed25519","-N","","-f",path)
    return b" ".join(path.with_suffix(".pub").read_bytes().split()[:2])
def signed(path,body,role,ns):
    write(path,body)
    named=path.with_name(path.name+".sig")
    if named.exists():
        need(named.parent==REG and named.is_file() and not named.is_symlink(),"unknown signature location");named.unlink()
    cmd("ssh-keygen","-q","-Y","sign","-n",ns,"-f",R/"keys"/role,path)
def connected():
    with socket.socket() as sock:
        try:sock.bind(("127.0.0.1",443))
        except OSError:return True
    return False
def localgit(*args):return git(SRC,*args)
def trusted_mirror():
    need(localgit("remote")== "origin" and localgit("remote","get-url","--all","origin")==str(MIRROR)
         and localgit("remote","get-url","--push","--all","origin")=="disabled://no-publication","LAB mirror is not local-only")
def make_ca():
    cmd("openssl","req","-x509","-nodes","-newkey","rsa:2048","-days","2","-subj","/CN="+DOMAIN,
        "-addext","subjectAltName=DNS:"+DOMAIN,"-keyout",R/"privkey.pem","-out",R/"fullchain.pem",timeout=30)
    (R/"fullchain.pem").chmod(0o644)
def init(meta,tool,product,pyz,*,ssh=False):
    runtime_source();need(not R.exists() and not os.path.lexists("/opt/gf") and not connected(),"runner port or isolated directory occupied")
    for p in ("/etc/systemd/system/gf3-guard.service","/etc/systemd/system/gf3-guard.timer","/etc/gfctl-disposable.json"):
        need(not os.path.lexists(p),"foreign GF3 marker/unit")
    need(not dk("ps","-aq").strip() and subprocess_bad("docker","volume","inspect",VOL) and subprocess_bad("docker","network","inspect",NET),"not an empty disposable Docker engine")
    m=data(meta/"subjects.json");need(m["subjects"]["v1"]["revision"]==BASE and git(product,"rev-parse","HEAD")==m["subjects"]["v2"]["revision"] and len(m["ids"])==90,"wrong pinned subjects")
    transport.prepare()  # empty disposable engine only, before any GF3 marker or serving process
    mkdir(R);write(R/"LAB-ONLY.json",dict(kind="DISPOSABLE_UNAUTHORIZED_PRODUCTION/1",run=os.environ["GITHUB_RUN_ID"],marker=secrets.token_hex(32)))
    write(Path("/etc/gfctl-disposable.json"),dict(test_only=True,release_eligible=False))
    marker_dir=Path("/opt/gf");mkdir(marker_dir)
    write(marker_dir/".gfctl-first-lab-cwd",("inert-guard-cwd:"+os.environ["GITHUB_RUN_ID"]+":"+digest((R/"LAB-ONLY.json").read_bytes())+"\n").encode())
    runtime_source()
    for p in (R/"keys",STATE,BIN,REG,TRUST,R/"acme",R/"acme/.well-known",R/"acme/.well-known/acme-challenge"):mkdir(p)
    for p in (R/"acme",R/"acme/.well-known",R/"acme/.well-known/acme-challenge"):p.chmod(0o755)
    cmd("git","init","--bare",MIRROR);s=m["subjects"]
    for k,target in s.items():cmd("git","-c","safe.directory="+str(product),"-C",product,"-c","core.hooksPath=/dev/null","push",str(MIRROR),target["revision"]+":refs/heads/LAB-"+k)
    cmd("git","--git-dir",MIRROR,"update-ref","refs/heads/PROD2",s["v2"]["revision"])
    cmd("git","clone","--no-hardlinks","--no-checkout",MIRROR,SRC)
    cmd("git","-C",SRC,"checkout","-B","PROD2",BASE);cmd("git","-C",SRC,"remote","set-url","--push","origin","disabled://no-publication")
    with (SRC/".git/info/exclude").open("a") as out:out.write("\n/deploy/.env\n/deploy/security/runtime/\n")
    trusted_mirror()
    sec=product/"deploy/security"
    for name in ("gf3_prepare_release.py","gf3_release.py","gf3_guard.py","gf3_maintenance.py","gf3_same_host_control.py"):
        shutil.copyfile(sec/name,BIN/name);(BIN/name).chmod(0o700)
    for name in ("gf3-guard.service","gf3-guard.timer"):
        shutil.copyfile(sec/name,Path("/etc/systemd/system")/name);(Path("/etc/systemd/system")/name).chmod(0o644)
    cmd("systemctl","daemon-reload")
    # These three directories exist in 1a8d5da. Verify only the original .gitkeep, do not
    # replace working paths or silently accept anything from another installation.
    for k in ("nginx","state","logs"):
        rel="deploy/security/runtime/"+k;node=SRC/rel;keep=node/".gitkeep"
        need(node.is_dir() and not node.is_symlink() and list(node.iterdir())==[keep] and keep.is_file() and not keep.is_symlink()
             and localgit("hash-object",str(keep))==localgit("rev-parse",BASE+":"+rel+"/.gitkeep"),"foreign files in baseline runtime tree")
    write(SRC/"deploy/security/runtime/state/guard.lock",b"");write(STATE/"gfctl-prepare.lock",b"");write(STATE/"deploy.lock",b"");write(STATE/"gfctl-operator-entry.lock",b"")
    shutil.copyfile(pyz,BIN/"gfctl-live-r4.pyz");(BIN/"gfctl-live-r4.pyz").chmod(0o555)
    write(META,{**m,"tool":git(tool,"rev-parse","HEAD"),"lab_ci":[int(os.environ["GITHUB_RUN_ID"]),int(os.environ["GITHUB_RUN_ATTEMPT"])],
                "kit_pyz_sha256":digest(pyz.read_bytes()),"reviewed_tree":{"product":git(product,"rev-parse","HEAD^{tree}"),"tool":git(tool,"rev-parse","HEAD^{tree}")}})
    sys.path.insert(0,str(BIN/"gfctl-live-r4.pyz"))
    from live_bundle import unpack
    manifest,installed=unpack((BIN/"gfctl-live-r4.pyz").read_bytes());need(manifest["source_sha"]==git(tool,"rev-parse","HEAD"),"wrong packaged wheel source")
    for filename,body in installed.items():
        dest=BIN/"runtime"/filename;dest.parent.mkdir(parents=True,exist_ok=True);write(dest,body,0o444)
    write(R/"phase.json",{"slot":"v2"});make_ca()
    kernel=transport.create(NET,"--label","com.docker.compose.project=gf3","--label","com.docker.compose.network=gf3-internal","--label",LABEL+"=yes")
    net,_=transport.bridge_rows(NET);need(len(net["IPAM"]["Config"])==1,"unreviewed LAB bridge subnet")
    write(R/"network-scope.json",{"network":net["Id"],"kernel":kernel})
    dk("volume","create","--label",LABEL+"=yes",VOL)
    dbroot=volume();dbroot.chmod(0o755);os.chown(dbroot,1654,1654)
    shutil.copyfile(meta/"SQLite.db",dbroot/"SQLite.db");os.chown(dbroot/"SQLite.db",1654,1654);(dbroot/"SQLite.db").chmod(0o600)
    media=dbroot/"communication-gifs";mkdir(media,0o755);os.chown(media,1654,1654)
    legacy="aabbccddeeff00112233445566778899.gif";shutil.copyfile(meta/legacy,media/legacy);os.chown(media/legacy,1654,1654)
    # References are real GF3 rows and files in the *synthetic* fixture. No schema or migration changes.
    create_canary("first",dbroot)
    env={"GF3_IMAGE":s["v1"]["image"],"GF3_SERVER_NAME":DOMAIN,"GF3_REQUIRE_EXISTING_DATABASE":"true","GF3_BACKUP_BEFORE_MIGRATE":"true",
         "GF3_DATA_VOLUME":VOL,"GF3_ADMIN_DEVELOPER_PASSWORD":"disposable-"+secrets.token_hex(16),"GF3_BOOTSTRAP_MANAGER_PASSWORD":str(secrets.randbelow(900000)+100000),
         "Jwt__SigningKey":secrets.token_hex(48),"GF3_TLS_CERT_PATH":str(R/"fullchain.pem"),"GF3_TLS_KEY_PATH":str(R/"privkey.pem"),
         "GF3_ACME_WEBROOT":str(R/"acme"),"GF3_HTTP_PORT":"127.0.0.1:80","GF3_HTTPS_PORT":"127.0.0.1:443","GF3_TRUSTED_PROXY_CIDR":net["IPAM"]["Config"][0]["Subnet"]}
    write(SRC/"deploy/.env",("".join(k+"="+v+"\n" for k,v in env.items())).encode());dk("pull",NGINX,timeout=240)
    # Exact baseline Compose, with only the documented local pinned scanner and two loopback bindings.
    # Fix initial scanner image to the same approved Nginx digest used for all cutovers.
    base=("compose","--project-directory",str(SRC/"deploy"),"-p","gf3","--env-file",str(SRC/"deploy/.env"),"-f",str(SRC/"deploy/docker-compose.yml"),"-f",str(SRC/"deploy/docker-compose.https.yml"))
    cfg=json.loads(dk(*base,"config","--format","json"))
    cfg["services"]["nginx"]["image"]=NGINX
    r=modules()[0];r.freeze(cfg,VOL)
    cur=STATE/("release-"+BASE[:12]+"-LABv1");mkdir(cur);r.save_compose(cur,cfg);shutil.copyfile(SRC/"deploy/.env",cur/"deploy.env");write(cur/"guard-enabled",b"")
    write(cur/"release.json",{"sha":BASE});r.activate(cur)
    dk(*r.compose_args(),"-f",cur/"compose.json","up","-d","--no-build","--pull","never","--wait","--wait-timeout","120",timeout=150)
    cmd("systemctl","enable","--now","gf3-guard.timer")
    # No canonical active manifest is installed in this standalone test. Verify the unit's own
    # ExecCondition deliberately skips it, without a drop-in, masking, fake success or real feed contact.
    cmd("systemctl","start","gf3-guard.service")
    facts=dict(x.split("=",1) for x in cmd("systemctl","show","gf3-guard.service","--property=Result,ActiveState,ExecMainStartTimestampMonotonic").decode().splitlines())
    need(facts["ActiveState"]=="inactive" and facts["Result"] in ("success","exec-condition") and facts["ExecMainStartTimestampMonotonic"]=="0"
         and not os.path.lexists("/var/lib/gf3-deploy"),"stock scheduled Guard did not intentionally skip the disposable fixture")
    append("natural-guard-scope",fixture="inert test WorkingDirectory, no canonical active manifest",timer_enabled=True,stock_ExecCondition="skipped",systemd_result=facts["Result"],
           real_postreboot_guard_requalified=False,transaction_guard="real stock algorithm and three bounded offline fixture feeds")
    # Verify production-shaped 127.0.0.1 publication without enabling container egress.
    network_receipt(r)
    r.verify_web(cur)  # unchanged: verifies canConnect, served TLS fingerprint and exact HTTP-01 bytes
    append("baseline-stock-https",stock_verify_web=True,db_connected=True,served_tls_fingerprint=True,exact_http01=True)
    need(r.container("gf3-app")["Image"]==s["v1"]["image"] and len(r.container("gf3-app")["Mounts"])==1,"not real unmodified v1 baseline")
    write(R/"approved-release.conf",("APPROVED_SHA="+BASE+"\nNGINX_IMAGE="+NGINX+"\n").encode())
    before=database_basis();need(before["ef"]==m["ids"] and before["checks"]==["ok",0],"baseline DB not exact EF90")
    write(R/"original-basis.json",before)
    c=modules()[2];org=c.Control
    try:org().reviewed_tools()
    except c.Refused as err:need("disposable LAB" in str(err),"stock rejected for wrong reason")
    else:raise ValueError("stock production admitted disposable VM")
    for role,pr,ns in (("approval","gf3-hook-approval","gf3-same-host-managed-hooks-stage-approval-v1"),("site","gf3-hook-site","gf3-same-host-managed-hooks-site-v1"),("publisher","gf3-hook-publisher","gf3-same-host-managed-hooks-publisher-v1")):
        pub=labkey(role);write(TRUST/role,(pr+' namespaces="'+ns+'" ').encode()+pub+b"\n")
        if role=="site":write(TRUST/"startup-profile",(c.STARTUP_ID+' namespaces="'+c.STARTUP_NS+'" ').encode()+pub+b"\n")
        if role=="publisher":write(TRUST/"startup-qualification",b'gf3-managed-startup-publisher namespaces="gf3-single-host-startup-qualification-v1" '+pub+b"\n")
    stamp=secrets.token_hex(16).encode()+b"\n"
    write(REG/"enrolled-generation",b"v2\n",0o444);write(REG/"enrolled-volume",stamp,0o444);write(dbroot/".gfctl-volume-id",stamp,0o444)
    wire();ctrl=CTX["ctrl"];proof=ctrl.reviewed_tools()[0];write(STATE/"control.json",{"kind":CTX["c"].SCHEMA,"review":proof,"generation":0,"owner":"v1","active":None,"requests":{}})
    with ctrl.both_locks(switching=True):plan=ctrl.plan(ctrl.load(),"activate-v2",secrets.token_hex(16))
    ctrl.apply("activate-v2",plan["request"],plan["issued"],c.digest(plan))
    need(ctrl.load()["generation"]==1 and ctrl.load()["owner"]=="v2","cold analogue is not v2 owner")
    if ssh:
        import ssh_native
        ssh_native.seed_initial()
    else:seal_startup("v2");readonly_discriminator()
    grant=CTX["pp"].first_transition_delta(r.git,BASE,s["v2"]["revision"]);now=int(time.time())
    signed(REG/"first-transition.json",{**grant,"machine_sha256":machine_sha(),"ci":{"run":m_ci()[0],"attempt":m_ci()[1]},"issued":now,"expires":now+1800},"approval","gf3-single-host-first-transition-v1")
    append("BASELINE",before=BASE,git_tree=s["v1"]["tree"],physical_app=s["v1"]["image"],ef=90,stock_installer_admission=False,
           source_db_inode=before["inode"],compiled=m["compiled_sha256"],cold_commission_repeated=False)
def network_receipt(r):
    r.verify_ipv6();app=r.container("gf3-app");ng=r.container("nginx");bridge,_=transport.bridge_rows(NET)
    need(set(bridge["Containers"])=={app["Id"],ng["Id"]} and all(set(x["NetworkSettings"]["Networks"])=={NET} for x in (app,ng)),
         "unreviewed live LAB endpoint")
    expected={f"{n}/tcp":[{"HostIp":"127.0.0.1","HostPort":str(n)}] for n in (80,443)}
    requested=ng["HostConfig"]["PortBindings"]==expected;effective=ng["NetworkSettings"]["Ports"]==expected
    application_private=not app["HostConfig"]["PortBindings"] and not any((app["NetworkSettings"]["Ports"] or {}).values())
    append("loopback-map",requested=requested,effective=effective,application_private=application_private)
    need(requested and effective and application_private,"physical loopback port mapping differs from the declared one")
    direct=ng["NetworkSettings"]["Networks"][NET]["IPAddress"]
    import ipaddress
    ip=ipaddress.ip_address(direct);need(ip.version==4 and ip in ipaddress.ip_network(bridge["IPAM"]["Config"][0]["Subnet"]),
         "Nginx peer is not on the enrolled LAB bridge")
    def tls(addr):
        reply=transport.run("curl","--noproxy","*","--silent","--show-error","--fail","--connect-timeout","3","--max-time","8",
             "--resolve",DOMAIN+":443:"+addr,"--cacert",R/"fullchain.pem","--output","/dev/null","--write-out","%{http_code}",
             "https://"+DOMAIN+"/api/health",check=False)
        return {"rc":reply.returncode,"http":int(reply.stdout or b"0")}
    probes={"direct":tls(direct),"loopback":tls("127.0.0.1")}
    append("loopback-transport",engine=transport.out("docker","version","--format","{{.Server.Version}}"),probes=probes)
    need(all(x=={"rc":0,"http":200} for x in probes.values()),"measured baseline TLS did not return 200")
    denied=transport.egress_test(NET,ng["Id"]);r.verify_ipv6()
    append("synthetic-egress-denial",proof=denied,targets="two TCP destinations on a local-only dummy",no_foreign_target=True)

def subprocess_bad(*a):return sp.run(a,stdin=sp.DEVNULL,stdout=sp.DEVNULL,stderr=sp.DEVNULL,timeout=30).returncode!=0
def volume():
    v,=json.loads(dk("volume","inspect",VOL));p=Path(v["Mountpoint"])
    need(v["Name"]==VOL and v["Driver"]=="local" and not v.get("Options") and v["Labels"].get(LABEL)=="yes" and
         p==Path("/var/lib/docker/volumes/gf3-data/_data") and p.is_dir() and not p.is_symlink(),"foreign Docker volume");return p
def create_canary(tag,root):
    need(tag in ("first","next","next2","pre-rollback") and root==volume(),"canary outside disposable volume")
    import uuid
    key=uuid.uuid5(uuid.NAMESPACE_URL,"https://gfctl-first.invalid/"+tag);file=root/"communication-gifs"/(key.hex+".gif")
    with file.open("xb") as out:out.write(GIF)
    os.chown(file,1654,1654);file.chmod(0o644)
    # Independent simulated committed application write. GF3 API-specific upload is VM35 evidence.
    with contextlib.closing(sqlite3.connect(root/"SQLite.db")) as db,db:
        db.execute("""INSERT INTO communication_message
          (title,body,deadline_at_utc,created_at_utc,created_by_manager_name,visible_from_utc,gif_attachment_json)
          VALUES(?,?,'2037-01-01T00:00:00Z','2026-01-01T00:00:00Z','GF3 LAB','2026-01-01T00:00:00Z',?)""",
          ("GFCTL first transition "+tag,"Synthetic business witness",json.dumps({"key":str(key),"size":len(GIF),"fileName":"lab.gif","contentType":"image/gif"})))
def database_basis():
    root=volume(); dbp=root/"SQLite.db"
    with contextlib.closing(sqlite3.connect(dbp.as_uri()+"?mode=ro",uri=True)) as db:
        db.execute("PRAGMA query_only=ON");db.execute("BEGIN")
        ef=[row[0] for row in db.execute("SELECT MigrationId FROM __EFMigrationsHistory ORDER BY MigrationId")]
        rows=list(db.execute("SELECT id,title,body,created_by_manager_name,gif_attachment_json FROM communication_message WHERE title LIKE 'GFCTL first transition %' ORDER BY id"))
        hashes={}
        for _,_,_,_,meta in rows:
            import uuid
            d=json.loads(meta);name=uuid.UUID(d["key"]).hex+".gif";b=(root/"communication-gifs"/name).read_bytes()
            need(len(b)==d["size"] and b==GIF,"protected GIF mismatch");hashes[name]=digest(b)
        check=[db.execute("PRAGMA integrity_check").fetchone()[0],len(db.execute("PRAGMA foreign_key_check").fetchall())]
    return {"ef":ef,"inode":describe(dbp),"volume_inode":describe(root),"messages":len(rows),"rows":digest(canon(rows)),"media":hashes,"checks":check}
def modules():
    # Keep sealed candidate and copied installed hook bytes separate from this LAB-only adapter.
    if "r" in CTX:return CTX["r"],CTX["pp"],CTX["c"]
    r=mod("gf3_release_under_lab",BIN/"gf3_release.py"); pp=mod("gf3_preparer_under_lab",BIN/"gf3_prepare_release.py");pp.release=r
    c=mod("gf3_control_under_lab",BIN/"gf3_same_host_control.py")
    r.ROOT,r.STATE,r.RUNTIME,r.DOMAIN,r.STARTUP_ROOT=SRC,STATE,SRC/"deploy/security/runtime",DOMAIN,REG
    r.SAME_HOST_PATH=BIN/"gf3_same_host_control.py";r.SAME_HOST_REVIEW=R/"site-review.json";r.SAME_HOST_STATE=STATE/"control.json"
    r.DEPLOY_LOCK=pp.DEPLOY_LOCK=STATE/"deploy.lock"; r.ENV.update(SSL_CERT_FILE=str(R/"fullchain.pem"),CURL_CA_BUNDLE=str(R/"fullchain.pem"))
    pp.APPROVAL=R/"approved-release.conf"; pp.MAINTENANCE_TOOLING_REVIEW=R/"maintenance-review.absent"
    validate=r.validate;r.validate=lambda config,cidr,vol,*,managed=None:validate(config,cidr,vol,domain=DOMAIN,managed=managed)
    # Never resolve a production hostname. TLS/ACME are still physically verified on private loopback/bridge only.
    def ipv6():
        approved=data(R/"network-scope.json");bridge,_=transport.bridge_rows(NET)
        need(bridge["Id"]==approved["network"] and transport.seal(NET)==approved["kernel"],"LAB bridge identity or kernel isolation changed")
    r.verify_ipv6=ipv6; r.verify_ssh_and_certbot=runtime_source; pp.check_origin=trusted_mirror
    CTX.update(r=r,pp=pp,c=c);return r,pp,c
CTX={}
def machine_sha():
    return digest(b"gf3-same-host-release-v1:"+Path("/etc/machine-id").read_bytes().strip())
def m_ci():return data(META)["lab_ci"]
def phase():return data(R/"phase.json")["slot"]
def subject(slot=None):return data(META)["subjects"][slot or phase()]
def private_compose_observer(r):
    # Test-only observation of the original stock subprocess result, BEFORE recovery replaces the
    # failed private stack. No capture, args, stdin, env, result, exception or control flow is changed.
    original=r.subprocess
    class Watch:
        def __getattr__(self,key):return getattr(original,key)
        def run(self,argv,*a,**kw):
            result=original.run(argv,*a,**kw)
            prefix=("docker","compose","-p","gf3","--env-file","/dev/null","-f")
            if result.returncode and isinstance(argv,(tuple,list)) and tuple(argv[:7])==prefix and len(argv)>=9:
                path=Path(argv[7])
                if path.parent.name=="health" and path.name=="compose.json" and path.parent.parent.parent==STATE and re.fullmatch(r"release-[a-f0-9]{12}-[a-zA-Z0-9_-]+",path.parent.parent.name):
                    try:private_compose_receipt(path,argv[8:],result)
                    except Exception:
                        # Diagnostics must never replace a product result or modify fail-closed recovery.
                        try:append("private-compose-diagnosis-unavailable")
                        except Exception:pass
            return result
    r.subprocess=Watch()

def classify_private_error(raw):
    if not isinstance(raw,(str,bytes)):return "no-output"
    text=(raw[:65536].decode("utf-8","replace") if isinstance(raw,bytes) else raw[:65536]).lower()
    for marker,typ in (("attempt to write a readonly database","sqlite-readonly"),("sqlite error 8:","sqlite-readonly"),
        ("unable to open database file","sqlite-cantopen"),("sqlite error 14:","sqlite-cantopen"),("unhealthy","unhealthy"),
        ("port is already allocated","port-conflict"),("bind source path does not exist","bind-missing"),
        ("no such image","image-missing"),("invalid mount","mount-invalid"),("permission denied","permission"),
        ("exited","process-exited"),("not running","not-running"),("unknown flag","unknown-flag")):
        if marker in text:return typ
    for match in re.finditer(r"\bgfctl_v2_refused ([a-z0-9_]+)\b",text):
        code=match[1].upper()
        if code in {"DATABASE_MISSING","ENROLLMENT_INVALID","ENROLLMENT_MISSING","ENROLLMENT_UNREADABLE",
            "EXPECTED_DIGEST_INVALID","GENERATION_MISMATCH","GENERATION_UNKNOWN","HISTORY_DIVERGED","HISTORY_MISSING",
            "HISTORY_NEWER","HISTORY_UNAUTHORIZED","INTEGRITY_FAILED","LOCK_HELD","LOCK_UNKNOWN","MIGRATIONS_PENDING",
            "SCHEMA_MISMATCH","VOLUME_MISMATCH"}:return code
    return "unclassified"

def private_compose_receipt(path,args,result):
    target=subject("v2")
    need(phase()=="v2" and path.parent.parent.name.startswith("release-"+target["revision"][:12]+"-"),"not the enrolled first private stage")
    verbs={"up","create","exec","config","stop"}
    service="both" if "gf3-app" in args and "nginx" in args else next((svc for svc in ("gf3-app","nginx") if svc in args),"none")
    record=dict(verb=args[0] if args[0] in verbs else "other",service=service,code=int(result.returncode),
                compose=classify_private_error(result.stderr),subjects={})
    # This first bounded record survives even if already replaced, unavailable, or a later probe fails.
    append("private-compose-refused",**record)
    image=target["image"]
    for svc in ("gf3-app","nginx"):
        fmt=('{{.Id}}|{{index .Config.Labels "com.docker.compose.project"}}|{{index .Config.Labels "com.docker.compose.service"}}|'
             '{{index .Config.Labels "com.docker.compose.project.config_files"}}|{{.Image}}|{{.State.Status}}|{{.State.ExitCode}}|'
             '{{.State.OOMKilled}}|{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}')
        probe=sp.run(["docker","inspect","--type","container","--format",fmt,"gf3-"+svc+"-1"],capture_output=True,timeout=4)
        vals=probe.stdout[:4096].decode("utf-8","replace").strip().split("|")
        if probe.returncode or len(vals)!=9 or vals[1:3]!=["gf3",svc] or not re.fullmatch(r"[a-f0-9]{64}",vals[0]):
            record["subjects"][svc]={"observed":False};continue
        ident,_,_,source,img,status,code,oom,health=vals
        governed=source==str(path) and (svc=="nginx" or img==image)
        sample={"observed":True,"owned_private_subject":governed,"state":status if status in
                {"created","running","paused","restarting","removing","exited","dead"} else "other",
                "exit":int(code) if re.fullmatch(r"[0-9]{1,3}",code) else None,"oom":oom=="true",
                "health":health if health in {"none","starting","healthy","unhealthy"} else "other"}
        if governed and svc=="gf3-app":
            low=sp.run(["docker","logs","--tail","60",ident],capture_output=True,timeout=4)
            sample["application_category"]=classify_private_error(low.stderr[:32768]+low.stdout[:32768])
        record["subjects"][svc]=sample
    # Header & sidecar metadata only: no SQLite connection, no creation/checkpoint, no contents returned.
    db=volume()/"SQLite.db";fd=os.open(db,os.O_NOFOLLOW|os.O_NOATIME|os.O_RDONLY)
    try:
        st=os.fstat(fd);need(stat.S_ISREG(st.st_mode) and st.st_nlink==1,"unexpected diagnostic database file")
        h=os.pread(fd,20,0);need(len(h)==20 and h[:16]==b"SQLite format 3\0","unexpected diagnostic database header")
        record["sqlite_rw_format"]=[h[18],h[19]]
    finally:os.close(fd)
    for suffix in ("-wal","-shm"):
        q=db.with_name(db.name+suffix)
        try:
            t=q.lstat();record[suffix[1:]+"_size"]=t.st_size if stat.S_ISREG(t.st_mode) and t.st_nlink==1 else "unknown"
        except FileNotFoundError:record[suffix[1:]+"_size"]=None
    append("private-compose-details",**record)

def wire():
    runtime_source();r,pp,c=modules()
    if "ctrl" in CTX:return
    private_compose_observer(r)
    # The stock default controller must refuse the present marker. Never remove the marker to get admission.
    Need=c.Control
    try:Need().reviewed_tools()
    except c.Refused as e:need("disposable LAB" in str(e),"stock unexpectedly did not reach scope guard")
    else:raise ValueError("stock production admission must be refused")
    sys.path.insert(0,str(BIN/"runtime/lib"))
    from gfctl.adapters import single_host_deploy as sd
    def slots():
        m=data(META);return {k:s["revision"] for k,s in m["subjects"].items()}
    class Lab(Need):
        def reviewed_tools(self):
            marker=data(R/"LAB-ONLY.json");need(marker["kind"]=="DISPOSABLE_UNAUTHORIZED_PRODUCTION/1" and marker["run"]==os.environ["GITHUB_RUN_ID"],"no LAB-only grant")
            bound={k:c.sealed_read(v,0,8<<20) for k,v in self.files.items()}
            for k,name in pp.FIRST_HOOKS.items():
                need(r.git("cat-file","blob",slots()["v2"]+":"+name).encode("utf-8","surrogateescape")==bound[k],"installed hook differs from target")
            return digest(canon({"marker":marker,"tools":{k:digest(raw) for k,raw in bound.items()}})),bound
        def stock_preparer(self):self.reviewed_tools();return pp
    files={"control":BIN/"gf3_same_host_control.py","prepare":BIN/"gf3_prepare_release.py","engine":BIN/"gf3_release.py","maintenance":BIN/"gf3_maintenance.py","menu":BIN/"gfctl-live-r4.pyz"}
    def workload():
        # Ordinary publisher/site rechecks and [11] use the real stock workload gate, including
        # matching active manifest, checkout, HTTPS, DB and Guard. Only the already accepted first
        # bootstrap analogue retains the prior local fixture witness.
        if phase() in ("next","next2"):return ctrl.stock_workload()
        app=r.container("gf3-app");ng=r.container("nginx");return digest(canon([localgit("rev-parse","HEAD"),app["Id"],app["Image"],ng["Id"],describe(volume()/"SQLite.db")]))
    def local_ci(t):
        trusted_mirror();tip=git(MIRROR,"rev-parse","refs/heads/PROD2")
        need(t in (None,tip) and tip==subject()["revision"] and phase() in ("v2","next","next2"),"scope or exact laboratory tip changed")
        return (tip,*m_ci())
    def ingress():return digest(canon([data(R/"LAB-ONLY.json")["marker"],"LAB-only test signer; canonical PROD2 not authorized",describe(volume())]))
    ctrl=Lab(uid=0,state=STATE/"control.json",policy=R/"site-review.json",prepare=STATE/"gfctl-prepare.lock",deploy=STATE/"deploy.lock",files=files,
             workload=workload,candidate=local_ci,ingress=ingress)
    c.Control=lambda:ctrl
    c.STARTUP_KEY=TRUST/"startup-profile"
    old=c.read_startup_site
    c.read_startup_site=lambda *a,**kw:old(*a,root=REG,key=TRUST/"startup-profile",fixed_db=volume()/"SQLite.db",**kw)
    pp.verify_ci=lambda sha:tuple(local_ci(sha)[1:])
    pp.public_tip=lambda:local_ci(None)[0]
    r.same_host_module=lambda:c
    native_consume=r.first_consume
    def meter(path,record):
        if path.exists() or path.name!=pp.FIRST_USED or not (STATE/record["transaction"]/"capability.json").is_file():return native_consume(path,record)
        bundle=STATE/record["transaction"];permit=data(bundle/"capability.json");now=int(time.time())
        native_consume(path,record)
        append("durable-first-spend",expiry_margin_seconds=permit["expires"]-now,grant_sha256=record["grant_sha256"],ci=record["ci"],request=record["request"])
    r.first_consume=meter
    journal_store=r.store
    def stock_store(path,payload):
        val=journal_store(path,payload)
        if isinstance(payload,dict) and isinstance(payload.get("phase"),str) and re.fullmatch(r"[A-Z_]{1,48}",payload["phase"]):
            append("stock-journal",phase=payload["phase"],slot=phase())
        return val
    r.store=stock_store
    # Stock Guard algorithm runs with three fixed LAB feeds; there is no external feed/download from the guest.
    guard=mod("gf3_guard_under_lab",BIN/"gf3_guard.py")
    def lab_guard(bundle,*args):
        def offline(url):
            fixed={v[0]:v[2] for v in guard.SOURCES.values()}
            need(url in fixed,"unknown external Guard source")
            version=fixed[url]
            lines=([str("45.66.77."+str(i)) for i in range(12,26)] if version is None else
                   [json.dumps({"cidr":("45.68."+str(i)+".0/24" if version==4 else "2606:4700:"+format(i,"x")+"::/48")}) for i in range(12,26)])
            return ("\n".join(lines)+"\n").encode("ascii")
        g=guard.Guard(r.RUNTIME,r.ROOT,fetch=offline,run_command=lambda a,**kw:sp.run(a,env=r.ENV,**kw))
        g.compose=["docker",*r.compose_args(),"-f",str(bundle/"compose.json"),"exec","-T","nginx"]
        result=g.execute(guard.arguments(args));append("guard",slot=phase(),verb=args[0],outcome=result.get("outcome"),error_present=bool(result.get("last_error")),run=result.get("last_run_id"));return result
    r.guard_result=lab_guard
    # A local LAB mirror plus an actual signed per-release grant are distinct from a canonical positive PROD2 push.
    # No stock network verifier accepts this LAB run; its ordinary strict negative is checked independently.
    def native_engine(*argv):
        control,_,rid,pfd=pp._CONTROL_SESSION
        env={**os.environ,c.REQ_ENV:rid,c.FD_ENV:str(pfd)}
        append("native-child-enter",role=phase(),verb=argv[0]);code=sp.run([sys.executable,"-I","-S","-B",str(HERE/"entry.py"),"engine",*map(str,argv)],env=env,pass_fds=(pfd,),stdin=sp.DEVNULL,timeout=800).returncode;append("native-child-exit",role=phase(),verb=argv[0],code=code);return code
    pp.engine=native_engine
    def jsongate(verb,rid=None):
        with ctrl.both_locks():
            s=ctrl.load()
            if verb=="plan":
                doc=ctrl.plan(s,"deploy",rid);return {"plan":doc,"confirmation":c.digest(doc)}
            need(verb=="status","wrong LAB read verb");v={k:s[k] for k in ("kind","owner","generation","active")}
            v["operation_state"]="running-or-unresolved" if s["active"] is not None else "idle"
            if rid is not None:v["request"]={k:j for k,j in s["requests"][rid].items() if k!="ingress_sha256"}
            return v
    def terminal(doc,approval):
        # The same public argv and inherited PTY as _terminal_prepare, but with scoped test providers.
        runner=sp.run([sys.executable,"-I","-S","-B",str(HERE/"entry.py"),"prepare","--same-host-deploy",doc["target"],"--request",doc["request"],
                        "--issued",str(doc["issued"]),"--confirm",approval],cwd="/",timeout=1050)
        append("terminal-return",role=phase(),exit_code=runner.returncode,request=doc["request"]);return runner.returncode
    sd.GATE=files["control"];sd.PREPARER=files["prepare"];sd.REVIEW=ctrl.policy
    sd._json_gate=jsongate;sd._terminal_prepare=terminal
    c.PREPARE=ctrl.prepare;c.DEPLOY=ctrl.deploy
    CTX.update(ctrl=ctrl,sd=sd,gate=jsongate)
    # Only for the TUI's retained root-tool byte check. The real stock controller, tested above, rejects the persistent marker.
    if not ctrl.policy.exists():write(ctrl.policy,{"engine":c.ENGINE,"sha256":{k:digest(v.read_bytes()) for k,v in files.items()}})
def seal_startup(slot):
    r,pp,c=modules();ctrl=CTX["ctrl"];node=volume();s=subject(slot);before=localgit("rev-parse","HEAD");schema,history=c._startup_catalog(node/"SQLite.db");now=int(time.time())
    observed=ordinary_probe(slot,s,schema,history)
    q=dict(kind="gf3-startup-observed-qualification/1",before=before,target=s["revision"],before_schema=schema,expected_schema=schema,before_history=history,
           expected_history=history,normal="observed-existing-enrolled-volume-verify-only",release_image_id=s["image"],release_tree=s["tree"],platform_digest=s["platform"],
           config_digest=s["config"],id_semantics=s["semantics"],rootfs_sha256=s["layers"])
    signed(REG/"qualification.json",q,"publisher","gf3-single-host-startup-qualification-v1")
    d={k:v for k,v in q.items() if k in ("before","target","before_schema","expected_schema","before_history","expected_history")}
    d.update(kind=c.STARTUP_NS+"/1",scope=c.STARTUP_SCOPE,machine_sha256=machine_sha(),boot=ctrl.boot_id(),owner="v2",generation=ctrl.load()["generation"],review=ctrl.load()["review"],
        volume=VOL,stamp_sha256=digest((REG/"enrolled-volume").read_bytes().strip()),qualification_sha256=digest((REG/"qualification.json").read_bytes()),volume_uid=node.stat().st_uid,
        volume_inode=describe(node),database_inode=describe(node/"SQLite.db"),marker_inode=describe(node/".gfctl-volume-id"),
        generation_file_inode=describe(REG/"enrolled-generation"),volume_file_inode=describe(REG/"enrolled-volume"),issued=now,expires=now+1800)
    signed(REG/"profile.json",d,"site",c.STARTUP_NS)
    append("per-release-startup-grant",slot=slot,schema=schema,history=history,qualified=observed,grant_sha256=digest((REG/"profile.json").read_bytes()),publisher_sha256=digest((REG/"qualification.json").read_bytes()))

def ordinary_probe(slot,s,schema,history):
    # A *fresh copy* from the currently enrolled fixture. The app ENTRYPOINT is run with zero arguments,
    # before signing the per-release grant. This is NOT a restore-only probe or a production attestation.
    r,_,c=modules();scratch=R/("normal-probe-"+slot);mkdir(scratch);live=volume()
    with contextlib.closing(sqlite3.connect((live/"SQLite.db").as_uri()+"?mode=ro",uri=True)) as a,contextlib.closing(sqlite3.connect(scratch/"SQLite.db")) as b:
        a.backup(b);b.execute("PRAGMA journal_mode=DELETE")
    shutil.copytree(live/"communication-gifs",scratch/"communication-gifs")
    write(scratch/".gfctl-volume-id",(REG/"enrolled-volume").read_bytes(),0o444)
    scratch.chmod(0o755)
    for f in [scratch,scratch/"SQLite.db",scratch/"communication-gifs",*(scratch/"communication-gifs").iterdir()]:os.chown(f,1654,1654)
    db=scratch/"SQLite.db";origin=describe(db);pre=list(c._startup_catalog(db))
    needed={k:v for k,v in (v.split("=",1) for v in r.container("gf3-app")["Config"]["Env"]) if k in {"GF3_ADMIN_DEVELOPER_PASSWORD","GF3_BOOTSTRAP_MANAGER_PASSWORD","Jwt__SigningKey","GF3_TRUSTED_PROXY_CIDR"}}
    needed.update(ASPNETCORE_ENVIRONMENT="Production",DOTNET_ENVIRONMENT="Production",ASPNETCORE_URLS="http://+:8080",AllowedHosts="localhost;127.0.0.1",
        ConnectionStrings__Default="Data Source=/data/SQLite.db",GF3_CONNECTION_STRING="Data Source=/data/SQLite.db",DatabaseStartup__Generation="v2",
        DatabaseStartup__ExpectedSchemaSha256=schema,DatabaseStartup__RequireExistingDatabase="true",DatabaseStartup__BackupBeforeMigrate="true")
    env=[v for k,val in needed.items() for v in ("-e",k+"="+val)]
    mounts=[x for f in ("enrolled-generation","enrolled-volume") for x in ("--mount",f"type=bind,src={REG/f},dst=/run/gfctl/{f},readonly")]
    ident=dk("run","-d","--label",LABEL+"=yes","--pull","never","--network","none","--user","1654:1654","--cap-drop","ALL",
             "--security-opt","no-new-privileges","--memory","1g","--pids-limit","192","--mount",f"type=bind,src={scratch},dst=/data",*mounts,*env,s["image"]).decode().strip()
    try:
        info=json.loads(dk("inspect",ident))[0];need(info["Image"]==s["image"] and not info["Args"][1:] and info["HostConfig"]["NetworkMode"]=="none",
            "different normal app startup or network")
        ok=False;deadline=time.monotonic()+120
        while time.monotonic()<deadline:
            p=sp.run(["docker","exec",ident,"curl","-fsS","--max-time","3","http://127.0.0.1:8080/api/health"],capture_output=True,timeout=8)
            if p.returncode==0 and json.loads(p.stdout).get("canConnect") is True:ok=True;break
            if not json.loads(dk("inspect",ident))[0]["State"]["Running"]:break
            time.sleep(2)
        need(ok,"normal startup on separately restored populated DB could not verify health")
    finally:
        need(json.loads(dk("inspect",ident))[0]["Config"]["Labels"].get(LABEL)=="yes","not test verification process")
        dk("stop","--time","20",ident,timeout=35);dk("rm",ident)
    post=list(c._startup_catalog(db,fenced=True))
    need(pre==post==[schema,history] and origin==describe(db),"normal startup changed actual compiled schema, history or inode")
    return {"scope":"synthetic restored directory only","normal_arguments":0,"network":"none","http_health":True,"sqlite_connected":True,"before":pre,"after":post,"copy_inode":origin,"image_id":s["image"]}

def readonly_discriminator():
    # A discovered source-WAL contract must be tested before a one-time grant is issued or spent.
    # This is NOT a migration or a compatibility exception. Only new private copies may change mode.
    r,pp,c=modules();target=subject("v2");old=subject("v1");node=volume()
    normal=R/"normal-probe-v2";ref=normal/"SQLite.db";ids=tuple(data(META)["ids"])
    proof=[x for x in events() if x["stage"]=="per-release-startup-grant" and x["slot"]=="v2"]
    need(len(proof)==1 and proof[0]["qualified"]["image_id"]==target["image"] and proof[0]["qualified"]["http_health"]
         and normal.is_dir() and not normal.is_symlink() and ref.is_file() and not ref.is_symlink()
         and describe(ref)!=describe(node/"SQLite.db"),"no separate successful normal startup control")
    def no_spend():
        need(not any(os.path.lexists(p) for p in (STATE/pp.FIRST_USED,REG/"first-transition.json",REG/"first-transition.json.sig"))
             and localgit("rev-parse","HEAD")==BASE and r.container("gf3-app")["Image"]==old["image"],"discriminator must be before first grant or effect")
    def layout(db):
        fd=os.open(db,os.O_NOFOLLOW|os.O_NOATIME|os.O_RDONLY)
        try:
            st=os.fstat(fd);need(stat.S_ISREG(st.st_mode) and st.st_nlink==1,"unexpected SQLite probe file")
            raw=os.pread(fd,20,0);need(len(raw)==20 and raw[:16]==b"SQLite format 3\0","unexpected probe SQLite header")
        finally:os.close(fd)
        out={"format":list(raw[18:20])}
        for suffix in ("-wal","-shm"):
            q=db.with_name(db.name+suffix)
            try:
                meta=q.lstat();need(stat.S_ISREG(meta.st_mode) and meta.st_nlink==1,"unexpected SQLite probe sidecar")
                out[suffix[1:]]=meta.st_size
            except FileNotFoundError:out[suffix[1:]]=None
        return out
    no_spend();before=database_basis();enrolled_format=layout(node/"SQLite.db")["format"]
    need(enrolled_format in ([1,1],[2,2]),"unrecognized enrolled DB header")
    tool=r.maintenance_tool(target["revision"],BIN/"gf3_prepare_release.py")
    schema,history=proof[0]["schema"],proof[0]["history"];observed={}
    for mode in ("delete","wal"):
        scratch=R/("private-readonly-"+mode);mkdir(scratch)
        db=scratch/"SQLite.db";tool.snapshot(ref,db,ids,quiesced=True)
        need(describe(db) not in (describe(ref),describe(node/"SQLite.db")),"scratch SQLite unexpectedly aliases source")
        with contextlib.closing(sqlite3.connect(db)) as clone:
            need(clone.execute("PRAGMA journal_mode="+mode).fetchone()==(mode,),"scratch journal mode was not applied")
        shutil.copytree(normal/"communication-gifs",scratch/"communication-gifs")
        write(scratch/".gfctl-volume-id",(REG/"enrolled-volume").read_bytes(),0o444)
        scratch.chmod(0o755)
        for f in (scratch,db,scratch/"communication-gifs",*(scratch/"communication-gifs").iterdir()):os.chown(f,1654,1654)
        need(list(c._startup_catalog(db,fenced=True))==[schema,history],"discriminator scratch catalog differs")
        tool.checkpoint_for_read_only_health(db);initial=layout(db);sha=digest(db.read_bytes())
        need(initial=={"format":[2,2] if mode=="wal" else [1,1],"wal":None,"shm":None},"not the checkpointed sidecar-free discriminating case")
        needed={k:v for k,v in (v.split("=",1) for v in r.container("gf3-app")["Config"]["Env"])
                if k in {"GF3_ADMIN_DEVELOPER_PASSWORD","GF3_BOOTSTRAP_MANAGER_PASSWORD","Jwt__SigningKey","GF3_TRUSTED_PROXY_CIDR"}}
        needed.update(ASPNETCORE_ENVIRONMENT="Production",DOTNET_ENVIRONMENT="Production",ASPNETCORE_URLS="http://+:8080",AllowedHosts="localhost;127.0.0.1",
            ConnectionStrings__Default="Data Source=/data/SQLite.db",GF3_CONNECTION_STRING="Data Source=/data/SQLite.db",DatabaseStartup__Generation="v2",
            DatabaseStartup__ExpectedSchemaSha256=schema,DatabaseStartup__BeforeSchemaSha256=schema,DatabaseStartup__BeforeHistorySha256=history,
            DatabaseStartup__RequireExistingDatabase="true",DatabaseStartup__BackupBeforeMigrate="true")
        env=[v for k,val in needed.items() for v in ("-e",k+"="+val)]
        mounts=[x for f in ("enrolled-generation","enrolled-volume") for x in ("--mount",f"type=bind,src={REG/f},dst=/run/gfctl/{f},readonly")]
        ident=dk("run","-d","--label",LABEL+"=yes","--pull","never","--network","none","--user","1654:1654","--cap-drop","ALL",
            "--security-opt","no-new-privileges","--memory","1g","--pids-limit","192","--mount",f"type=bind,src={scratch},dst=/data,readonly",
            *mounts,*env,target["image"],"--gf3-maintenance-health").decode().strip()
        good=False;http=0;reason="no-refusal-observed"
        try:
            info,=json.loads(dk("inspect",ident));actual={(m["Source"],m["Destination"],m["RW"]) for m in info["Mounts"]}
            expected={(str(scratch),"/data",False),*((str(REG/f),"/run/gfctl/"+f,False) for f in ("enrolled-generation","enrolled-volume"))}
            need(re.fullmatch(r"[a-f0-9]{64}",ident) and info["Image"]==target["image"] and info["Config"]["Labels"].get(LABEL)=="yes"
                 and info["Config"]["Cmd"]==["--gf3-maintenance-health"] and info["Config"]["Entrypoint"]==["dotnet","WebApi.dll"]
                 and info["HostConfig"]["NetworkMode"]=="none" and not info["HostConfig"]["PortBindings"] and actual==expected,
                 "unreviewed private application health profile")
            until=time.monotonic()+65
            while time.monotonic()<until:
                info,=json.loads(dk("inspect",ident))
                if not info["State"]["Running"]:break
                res=sp.run(["docker","exec",ident,"curl","--noproxy","*","-sS","--max-time","3","-w","\n%{http_code}","http://127.0.0.1:8080/api/health"],
                    capture_output=True,timeout=8)
                if res.returncode==0:
                    reply,_,code=res.stdout.rpartition(b"\n");http=int(code) if re.fullmatch(rb"[0-9]{3}",code) else 0
                    try:good=http==200 and json.loads(reply).get("canConnect") is True
                    except (ValueError,TypeError,AttributeError):good=False
                    if good:break
                time.sleep(1)
            info,=json.loads(dk("inspect",ident));exit_code=int(info["State"]["ExitCode"]) if not info["State"]["Running"] else None
            if not good:
                low=sp.run(["docker","logs","--tail","60",ident],capture_output=True,timeout=4)
                reason=classify_private_error(low.stderr[:32768]+low.stdout[:32768])
        finally:
            live,=json.loads(dk("inspect",ident));need(live["Image"]==target["image"] and live["Config"]["Labels"].get(LABEL)=="yes","not the owned scratch subject")
            if live["State"]["Running"]:dk("stop","--time","12",ident,timeout=20)
            dk("rm",ident)
        end=layout(db);need(initial==end and sha==digest(db.read_bytes()),"read-only discriminator changed private SQLite bytes or sidecars")
        observed[mode]={"healthy":good,"http":http,"exit":exit_code,"category":reason,"before":initial,"after":end,"bytes_unchanged":True}
        append("pre-spend-private-health",mode=mode,target=target["revision"],image=target["image"],network="none",readonly=True,**observed[mode])
    no_spend();need(database_basis()==before,"discriminator changed original enrolled data")
    append("pre-spend-boundary",normal_control_healthy=True,source_db_format=enrolled_format,old_release=BASE,original_data_unchanged=True,
           first_grant_created=False,one_time_spent=False,readonly_controls={k:v["healthy"] for k,v in observed.items()})
    need(observed["delete"]["healthy"] and observed["wal"]["healthy"],"private application health failed before a grant or transaction")

def events():
    return [json.loads(x) for x in (R/"steps.jsonl").read_bytes().splitlines()] if (R/"steps.jsonl").exists() else []
def alias_snapshot():
    files=(BIN/"gfctl-live-r4.pyz",BIN/"gf3_same_host_control.py",BIN/"gf3_release.py",BIN/"gf3_prepare_release.py",REG/"first-transition.json",REG/"first-transition.json.sig",*(TRUST.iterdir()))
    return {f.name:[describe(f),digest(f.read_bytes())] for f in sorted(files)}
def prepare_next():
    runtime_source();wire();need(phase()=="v2" and localgit("rev-parse","HEAD")==subject("v2")["revision"],"wrong second release predecessor")
    used=STATE/CTX["pp"].FIRST_USED
    need(used.is_file() and not used.is_symlink() and stat.S_IMODE(used.stat().st_mode)==0o600,"first grant not exclusively spent")
    write(R/"spent-once.json",{"inode":describe(used),"sha":digest(used.read_bytes()),"tools_and_roles":alias_snapshot()})
    try:CTX["r"].first_consume(used,data(used))
    except FileExistsError:pass
    else:raise ValueError("first grant was replayed")
    # Replay of a completed single-owner request is readback-only via the stock controller.
    now=CTX["ctrl"].load();req=[(k,v) for k,v in now["requests"].items() if v["action"]=="deploy"]
    need(len(req)==1 and req[0][1]["status"]=="release-completed" and now["active"] is None,"first [11] did not complete")
    create_canary("next",volume());write(R/"before-next.json",database_basis());target=subject("next")["revision"]
    cmd("git","--git-dir",MIRROR,"update-ref","refs/heads/PROD2",target,subject("v2")["revision"]);write(R/"phase.json",{"slot":"next"});seal_startup("next")
    append("first-spend-and-next",old_nonce_nonreplay=True,ordinary_asset_only=localgit("diff","--name-status",subject("v2")["revision"],target)==("A\t"+ASSET),
          old_kit_sha=digest((BIN/"gfctl-live-r4.pyz").read_bytes()))
def appcheck(slot):
    r,pp,_=modules();s=subject(slot);p=r.active_bundle();manifest=data(p/"release.json")
    pp.verify_health(s["revision"],r.topology(),NGINX);need(manifest["sha"]==s["revision"] and r.container("gf3-app")["Image"]==s["image"],"app image or manifest mismatch")
    before=data(R/("original-basis.json" if slot=="v2" else "before-"+slot+".json"));after=database_basis();need(before==after,"DB inode, protected lab rows, referenced GIF, or EF changed")
    append("release-and-content",slot=slot,sha=s["revision"],image=s["image"],ef=90,db_inode=after["inode"],volume_inode=after["volume_inode"],
           messages=after["messages"],rows_sha256=after["rows"],media=after["media"],https=True,can_connect=True,nginx_running=True,guard_timer=True,integrity="ok",foreign_key_errors=0)
def rollback():
    wire();r,pp,c=modules();need(phase()=="next","not at compatible asset child");appcheck("next")
    proof=data(R/"spent-once.json");used=STATE/pp.FIRST_USED
    need(proof=={"inode":describe(used),"sha":digest(used.read_bytes()),"tools_and_roles":alias_snapshot()},"first authority or kit replaced")
    st=CTX["ctrl"].load();need(st["owner"]=="v2" and st["generation"]==1 and st["active"] is None and
        len([v for v in st["requests"].values() if v["action"]=="deploy" and v["status"]=="release-completed"])==2,"ordinary [11] did not complete without transfer")
    first,child=subject("v2"),subject("next");bundle=Path(data(r.active_bundle()/"release.json")["previous"]);need(bundle.parent==STATE and data(bundle/"release.json")["sha"]==first["revision"],"wrong retained rollback")
    need(localgit("diff","--name-status",first["revision"],child["revision"])=="A\t"+ASSET,"only compatibility-qualified asset may roll back")
    # Exercise the actual negative before recover() can change anything.
    basis=database_basis();legacy=next((x for x in STATE.glob("rollback-*") if data(x/"release.json")["sha"]==BASE),None)
    need(legacy is not None,"missing retained first-transition evidence")
    try:r.perform(SimpleNamespace(action="rollback",bundle=legacy))
    except r.ReleaseError as e:need("cannot cross a SQLite migration" in str(e),"wrong legacy rejection")
    else:raise ValueError("legacy rollback incorrectly allowed")
    need(basis==database_basis() and r.container("gf3-app")["Image"]==child["image"],"negative refusal changed baseline")
    # This is the stock physical code-recovery engine, not a separately claimed [X] UI grant.
    from gfctl.adapters.single_host_rollback import git_pair
    need(git_pair(r.git,child["revision"],first["revision"],child["tree"],first["tree"])==[ASSET],"not the exact admissible asset-only pair")
    with CTX["ctrl"].app_locks():
        st=CTX["ctrl"].load()
        need(st["owner"]=="v2" and st["active"] is None and CTX["ctrl"].current_v2_ingress(),"test controller busy or authority no longer current")
        need(basis==database_basis() and r.container("gf3-app")["Image"]==child["image"],"rollback input changed")
        r.perform(SimpleNamespace(action="rollback",bundle=bundle))
    need(r.container("gf3-app")["Image"]==first["image"] and data(r.active_bundle()/"release.json")["sha"]==first["revision"] and database_basis()==basis,"rollback physical witnesses mismatch")
    need(r.git("rev-parse","HEAD").strip()==child["revision"],"stock low-level recovery must not rewrite Git")
    # No git reset or DB restore. A managed Git rollback belongs to a separately approved [X].
    append("rollback",slot="next-to-first",scope="stock retained-bundle physical recovery, NOT [X] Git rollback or v1 controller transfer",
           image=first["image"],active_manifest=first["revision"],git_head=child["revision"],unchanged_database=True,newer_messages=basis["messages"],
           gif_hashes=basis["media"],legacy_downgrade="refused",first_grant_unchanged=True,kit_unchanged=True)
