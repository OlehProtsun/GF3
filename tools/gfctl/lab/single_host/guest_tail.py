# Appended only to the independently pinned baseline subset by prepare.py.
# There is deliberately no command to select/install an operator or to alter writer authority.
LOCKS=(Path("/var/lib/gf3-deploy/gfctl-prepare.lock"),Path("/run/lock/gf3-prod-deploy.lock"))
LEGACY_FILES={"menu":Path("/usr/local/bin/gfctl"),
    **{n:Path("/usr/local/libexec/gf3")/n for n in ("gf3_prepare_release.py","gf3_release.py",
       "gf3_maintenance.py","gf3_guard.py")},
    **{n:Path("/etc/systemd/system")/n for n in ("gf3-guard.service","gf3-guard.timer")}}
FORBIDDEN_BOOTSTRAP=(Path("/opt/gfctl-v2-live-tool"),Path("/etc/gfctl-v2-live-placement"))

def strict_json(raw):
    def pairs(xs):
        d=dict(xs);need(len(d)==len(xs),"duplicate fixture JSON field");return d
    return json.loads(raw,object_pairs_hook=pairs)

def checked_media(inv):
    need(inv["kind"]=="gfctl-native-v1-baseline-kit/1" and inv["scope"]=="isolated-existing-v1-single-host-lab"
         and inv["status"]=="MEDIA_CONTENTS_READY_NOT_BOOTED" and inv["test_authority_only"] is True
         and inv["native_acceptance"] is False and inv["writer_authorized"] is False,"not a baseline-only kit")
    expect={"assemble_stack.py","verify_restore.py","verified_nginx.py","linked_gif.py",
            "v1-menu","source.pack","nginx.oci.tar","baseline-only.py","lock_probe.py"}
    need(type(inv["files"]) is dict and set(inv["files"])==expect,"unknown native media members")
    for n,v in inv["files"].items():
        p=M/"fixture"/n;protected_root(p)
        need(p.is_file() and p.stat().st_nlink==1 and 0<p.stat().st_size<=60<<20 and fh(p)==v,"fixture media member differs")
    check_helper_inputs(inv)

def stamp(p,read_hash=False):
    st=p.lstat()
    need(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and (not read_hash or
         st.st_uid==0 and not st.st_mode&0o022 and st.st_size<=2<<20),"unexpected pinned file")
    return {"device":st.st_dev,"inode":st.st_ino,"uid":st.st_uid,"gid":st.st_gid,
            "mode":stat.S_IMODE(st.st_mode),**({"sha256":fh(p)} if read_hash else {})}

def guard_state():
    out=subprocess.run(["/usr/bin/journalctl","--system","--boot","--no-pager","--quiet","--lines=1",
        "--output=json","--output-fields=MESSAGE",'--grep="outcome": *"completed"',
        "_SYSTEMD_UNIT=gf3-guard.service","_TRANSPORT=stdout","_UID=0"],
        stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=SAFE,timeout=12)
    need(len(out.stdout)<=16384 and not out.stderr and out.returncode in (0,1),"cannot read current-boot Guard")
    if out.stdout:
        need(out.returncode==0,"inconsistent Guard journal result")
        return {"completed":guard(),"pending_next_s":None}
    unit="/org/freedesktop/systemd1/unit/gf3_2dguard_2e"
    bus=("/usr/bin/busctl","--system","--no-pager","get-property","org.freedesktop.systemd1")
    last=val(*bus,unit+"service","org.freedesktop.systemd1.Service","ExecMainStartTimestampMonotonic",timeout=12)
    due=val(*bus,unit+"timer","org.freedesktop.systemd1.Timer","NextElapseUSecMonotonic",timeout=12)
    need(last=="t 0" and re.fullmatch(r"t [1-9][0-9]{0,18}",due) and
        val("/usr/bin/systemctl","show","gf3-guard.service","-p","Result","--value")=="success",
        "Guard no longer awaiting its first start or timer unavailable")
    gap=int(due[2:])-time.clock_gettime_ns(time.CLOCK_MONOTONIC)//1000
    need(0<=gap<=400000000,"unknown first Guard deadline")
    return {"completed":None,"pending_next_s":(gap+999999)//1000000}

def native_observation(w,nonce,inv):
    # The preserved old probe verifies the actual healthy GF3, Nginx, local TLS and distinct restored copy.
    ev=independent(w,nonce,inv)
    volume=Path("/var/lib/docker/volumes")/("gf3-analogue-"+nonce)/"_data"
    recovery=w/"recovery-point"/"SQLite.db"
    with sqlite3.connect(recovery.as_uri()+"?mode=ro&immutable=1",uri=True) as db:
        rows=db.execute("select id,gif_attachment_json from communication_message where gif_attachment_json is not null").fetchall()
        need(len(rows)==1 and type(rows[0][0]) is int,"restored-copy linked row unavailable")
        history=[x[0] for x in db.execute("select MigrationId from __EFMigrationsHistory order by MigrationId collate binary")]
    try:witness=guard_state()
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,subprocess.SubprocessError):
        # A first run can be between trigger and journal commit. This is neither success nor pending proof.
        witness={"completed":None,"pending_next_s":None,"unavailable":True}
    anchors={k:stamp(p,True) for k,p in LEGACY_FILES.items()}
    active=Path("/var/lib/gf3-deploy/active")
    target=active.resolve(strict=True)
    need(active.is_symlink() and active.lstat().st_uid==0 and target.parent==active.parent and target.name.startswith("release-"),"unexpected active release pointer")
    anchors["active-manifest"]=stamp(target/"release.json",True)
    local_restore_hash=h(canon({"kind":"fixture-local-restored-copy/1","copy":ev["copy_sha"],"gif":ev["gif_sha"],
        "restore_proof":fh(w/"restore-evidence.json")}))
    result={**ev,"machine_sha256":h(ev["machine_id"].encode()),"database":stamp(volume/"SQLite.db"),
            "immutable_clone_schema_sha256":h(canon(history)),"immutable_clone_linked_row_sha256":h(canon(rows[0])),
            "local_fixture_restore_witness_sha256":local_restore_hash,
            "legacy":anchors,"guard_current_boot":witness,"active_business_row_verified":False}
    del result["machine_id"]
    # Do not log full Docker inspect or SQL values. Probe must never declare ownership/approval.
    result.update(witness_scope="native-synthetic-v1-observation-only",writer_authority_inferred=False)
    return result

# Only the already hash-checked synthetic helpers can enter this wrapper. Never
# export exception messages, subprocess arguments/output, traceback text or data.
HELPER_PROBE=r"""
import os, re, runpy, subprocess, sys, time
from pathlib import Path

class LabHttpsFailure(RuntimeError):
    def __init__(self,code):
        super().__init__("isolated HTTPS health did not pass")
        self.code=code

def lab_proxy_bridge(config):
    # Docker 29 cannot publish from a container on an internal-only network.
    # This additional bridge is local to the already egress-denied VM, and
    # only Nginx joins it. The GF3 data plane remains on its original internal bridge.
    services=config["services"]
    networks=config["networks"]
    assert set(services)=={"nginx","gf3-app"} and set(networks)=={"gf3-internal"}
    assert networks["gf3-internal"]["internal"] is True
    assert services["gf3-app"]["networks"]==["gf3-internal"] and "ports" not in services["gf3-app"]
    assert services["nginx"]["networks"]==["gf3-internal"] and services["nginx"]["ports"]==["127.0.0.1:18443:443"]
    services["nginx"]["networks"].append("lab-loopback-ingress")
    networks["lab-loopback-ingress"]={"driver":"bridge",
        "driver_opts":{"com.docker.network.bridge.enable_ip_masquerade":"false"},
        "ipam":{"config":[{"subnet":"172.29.77.0/29"}]}}
    return config

def verified_port_inspect():
    import json
    docker="/usr/bin/docker"
    rp=subprocess.run([docker,"inspect","--format","{{json .NetworkSettings.Ports}}","gf3-nginx-1"],
        capture_output=True,stdin=subprocess.DEVNULL,check=True,timeout=10)
    port=json.loads(rp.stdout)
    assert port["443/tcp"]==[{"HostIp":"127.0.0.1","HostPort":"18443"}]
    assert all(v is None or k=="443/tcp" for k,v in port.items())
    for name,want in (("gf3-gf3-app-1",{"gf3_gf3-internal"}),
                      ("gf3-nginx-1",{"gf3_gf3-internal","gf3_lab-loopback-ingress"})):
        actual=subprocess.run([docker,"inspect","--format","{{json .NetworkSettings.Networks}}",name],
            capture_output=True,stdin=subprocess.DEVNULL,check=True,timeout=10)
        assert set(json.loads(actual.stdout))==want
    for family in ("-4","-6"):
        routes=subprocess.run(["/usr/sbin/ip",family,"route","show","table","all","default"],
            capture_output=True,stdin=subprocess.DEVNULL,check=True,timeout=10)
        assert not routes.stdout

def loopback_health(ca):
    verified_port_inspect()
    # The original pinned request/certificate/authentication and total 7s budget
    # are unchanged. Only a not-yet-listening socket may be retried.
    deadline=time.monotonic()+7
    while (left:=deadline-time.monotonic()) > .05:
        r=subprocess.run(["/usr/bin/curl","--noproxy","*","--fail","--silent",
            "--max-time",f"{left:.3f}","--cacert",str(ca),"--resolve",
            "gf3-v1-lab.invalid:18443:127.0.0.1","--write-out","\n%{http_code}",
            "https://gf3-v1-lab.invalid:18443/api/health"],stdin=subprocess.DEVNULL,
            capture_output=True,timeout=left+.1)
        body,_,status=r.stdout.rpartition(b"\n")
        if r.returncode==0 and status==b"200":
            import json
            return json.loads(body)
        if r.returncode!=7:
            if r.returncode==22 and re.fullmatch(rb"[45][0-9]{2}",status):
                raise LabHttpsFailure("http-"+status.decode("ascii"))
            raise LabHttpsFailure("curl-"+str(r.returncode))
        time.sleep(min(.2,max(0,deadline-time.monotonic())))
    raise LabHttpsFailure("curl-7")

name=sys.argv[1]
files={"assemble_stack.py":"stack","verify_restore.py":"restore",
       "verified_local_mirror.py":"mirror"}
assert name in ("assemble_stack.py","verify_restore.py")
path=Path("/run/gfctl-v1-fixture/fixture")/name
mirror=Path.cwd()/"verified_local_mirror.py"
try:
    sys.argv=[str(path)]
    if name=="assemble_stack.py":
        from hashlib import sha256
        original=path.read_bytes()
        assert sha256(original).hexdigest()=="84b7e4fea2a15fed145a3cf93fb410f5d6b9d4fa3ca256f9bf517f07c1f91977"
        code=original.decode("utf-8")
        old=next(line for line in code.splitlines() if line.startswith("health=j('curl',"))
        assert code.count(old)==1 and "https://gf3-v1-lab.invalid:18443/api/health" in old
        # Run the complete pinned fixture with only exact, LAB-only network/probe substitutions.
        # Same immutable filename keeps diagnostic source lines exact.
        port_line="comp=bundle/'compose.json';comp.write_text(json.dumps(cfg));comp.chmod(0o600)"
        assert code.count(port_line)==1
        code=code.replace(port_line,port_line.replace("json.dumps(cfg)","json.dumps(lab_proxy_bridge(cfg))"))
        root_subject="'/CN=GF3 disposable lab CA')"
        leaf_ext="extendedKeyUsage=serverAuth"
        conf="conf=bundle/'nginx-lab.conf'"
        assert code.count(root_subject)==code.count(leaf_ext)==code.count(conf)==1
        # The guest uses OPENSSL_CONF=/dev/null. Supply the actual CA and leaf
        # constraints explicitly and verify under the same trust before starting proxy.
        code=code.replace(root_subject,"'/CN=GF3 disposable lab CA','-addext',"
            "'basicConstraints=critical,CA:TRUE,pathlen:0','-addext',"
            "'keyUsage=critical,keyCertSign,cRLSign','-addext','subjectKeyIdentifier=hash')")
        code=code.replace(leaf_ext,leaf_ext+r"\nbasicConstraints=critical,CA:FALSE"
            r"\nkeyUsage=critical,digitalSignature,keyEncipherment\nsubjectKeyIdentifier=hash"
            r"\nauthorityKeyIdentifier=keyid,issuer")
        code=code.replace(conf,"run('/usr/bin/openssl','verify','-x509_strict','-purpose','sslserver',"
            "'-verify_hostname','gf3-v1-lab.invalid','-CAfile',tls/'lab-ca.pem',tls/'tls.crt');"+conf)
        exec(compile(code.replace(old,"health=loopback_health(tls/'lab-ca.pem')"),str(path),"exec"),
             {"__name__":"__main__","__file__":str(path),"loopback_health":loopback_health,
              "lab_proxy_bridge":lab_proxy_bridge})
    else:
        runpy.run_path(str(path),run_name="__main__")
except LabHttpsFailure as failure:
    print("GF3_LAB_HTTPS_FAULT="+failure.code,flush=True)
    raise SystemExit(3)
except Exception as failure:
    frames=[]
    raw_error=b""
    t=failure.__traceback__
    while t:
        p=Path(t.tb_frame.f_code.co_filename)
        if p in (path,mirror) and 1<=t.tb_lineno<=999:
            frames.append((files[p.name],t.tb_lineno))
            if t.tb_frame.f_code.co_name == "run":
                proc=t.tb_frame.f_locals.get("r")
                data=getattr(proc,"stderr",b"")
                if isinstance(data,bytes):
                    raw_error=data[:32768].lower()
        t=t.tb_next
    if frames:
        kind={AssertionError:"assert",FileNotFoundError:"missing",TimeoutError:"timeout",
              RuntimeError:"runtime",KeyError:"key",ValueError:"value"}.get(type(failure),"other")
        tag,line=frames[-1]
        outer_tag,outer_line=frames[-2] if len(frames)>1 else frames[-1]
        # Fixed allowlist of generic Docker/Compose diagnoses, never echo stderr.
        reason=next((label for tokens,label in (
            ((b"pool overlaps",b"overlaps with other"),"bridge-overlap"),
            ((b"address already in use",b"port is already allocated"),"address-in-use"),
            ((b"container is unhealthy",b"failed to start: container"),"unhealthy"),
            ((b"network is unreachable",b"no route to host"),"isolated-route"),
            ((b"no space left",),"no-space"),((b"permission denied",),"permission"),
            ((b"no such image",b"not found in content store"),"missing-image"),
            ((b"operation not permitted",),"prohibited-operation"),
        ) if any(token in raw_error for token in tokens)),"unknown")
        print(f"GF3_LAB_HELPER_FAULT={tag}-{line}-{kind}-{outer_tag}-{outer_line}-{reason}",flush=True)
    raise SystemExit(3)
"""

def run_baseline_helper(name,nonce):
    global BASELINE_PHASE
    p=subprocess.run(["/usr/bin/python3","-I","-B","-c",HELPER_PROBE,name],
        stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=790,
        env={**SAFE,"GF3_TEST_NONCE":nonce})
    if p.returncode:
        last=p.stdout.splitlines()[-1:] if len(p.stdout)<=65536 else []
        if last:
            https=re.fullmatch(rb"GF3_LAB_HTTPS_FAULT=((?:http-[45][0-9]{2}|curl-[0-9]{1,2}))",last[0])
            if https:
                BASELINE_PHASE="fixture-https-"+https[1].decode("ascii")
            m=re.fullmatch(rb"GF3_LAB_HELPER_FAULT=((?:stack|restore|mirror)-[1-9][0-9]{0,2}-(?:assert|missing|timeout|runtime|key|value|other)-(?:stack|restore|mirror)-[1-9][0-9]{0,2}-(?:bridge-overlap|address-in-use|unhealthy|isolated-route|no-space|permission|missing-image|prohibited-operation|unknown))",last[0])
            if m:
                BASELINE_PHASE="fixture-"+m[1].decode("ascii")
        need(False,"isolated-baseline-helper-refused")

BASELINE_PHASE="wrapper"

def entry(mode):
    global BASELINE_PHASE
    need(mode in ("setup","observe","locks"),"not a baseline-only action")
    need(sys.flags.isolated and sys.flags.dont_write_bytecode,"use the isolated fixture entry point")
    BASELINE_PHASE="request"
    request_raw=sys.stdin.buffer.read(8193)
    need(0<len(request_raw)<=8192,"bad fixture request size")
    spec=strict_json(request_raw)
    need(type(spec) is dict and set(spec)=={"scope","phase","nonce","uuid","machine_id","boot_id","inventory_sha256"}
         and spec["phase"]==mode and spec["scope"]=="isolated-existing-v1-single-host-lab","wrong fixture request")
    BASELINE_PHASE="identity"
    nonempty_assertions()
    nonce=spec["nonce"]
    uid=r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
    need(re.fullmatch(r"[0-9a-f]{8}",nonce) and val("hostname")=="gf3ev-adoption-"+nonce and
         re.fullmatch(uid,spec["uuid"]) and spec["uuid"]==dmi() and
         re.fullmatch(r"[0-9a-f]{32}",spec["machine_id"]) and spec["machine_id"]==mid() and
         re.fullmatch(uid,spec["boot_id"]) and spec["boot_id"]==boot(),"different independent guest identity")
    need(os.sysconf("SC_NPROCESSORS_ONLN")==2 and 3500000<=int(Path("/proc/meminfo").read_text().splitlines()[0].split()[1])<=4250000,
         "not the bounded 2 vCPU/4 GB fixture")
    inventory=M/"inventory.json";protected_root(inventory)
    need(inventory.is_file() and inventory.stat().st_nlink==1 and 0<inventory.stat().st_size<=16384,"untrusted fixture inventory")
    raw=inventory.read_bytes();inv=strict_json(raw)
    need(raw==canon(inv) and h(raw)==spec["inventory_sha256"],"fixture media differs from the private runner proof")
    BASELINE_PHASE="media"
    checked_media(inv)
    w=Path("/root/gf3-v1-qual-"+nonce)
    if mode=="locks":
        # Probe both already existing stock lock files; never create a missing lock.
        BASELINE_PHASE="lock-contention"
        import importlib.util
        spec=importlib.util.spec_from_file_location("fixture_lock_probe",M/"fixture/lock_probe.py")
        mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
        return {"scope":"synthetic-lab-probe-only","boot":boot(),"locks":mod.run(*LOCKS)}
    if mode=="setup":
        need(not any(os.path.lexists(p) for p in FORBIDDEN_BOOTSTRAP),"preexisting new placement scope, not a fresh fixture")
        BASELINE_PHASE="baseline-primary"
        primary_setup(w,nonce,inv)
        # Establish the preparer inode on this fresh analogue using the exact stock lock primitive
        # only. Do not fetch/deploy or fake the Guard lock; systemd creates that one on its own.
        BASELINE_PHASE="legacy-lock"
        import runpy
        engine=LEGACY_FILES["gf3_release.py"]
        need(stamp(engine,True)["sha256"]=="528cb72d40bf1f5df0b7cfb31461566e4071306b3398e98ff8181616099ddf4e",
             "unrecognized local stock lock implementation")
        namespace=runpy.run_path(str(engine))
        need(namespace["STATE"]==LOCKS[0].parent and namespace["DEPLOY_LOCK"]==LOCKS[1],"changed stock lock scope")
        with namespace["lock"](LOCKS[0]):pass
    BASELINE_PHASE="observation"
    return native_observation(w,nonce,inv)

if __name__=="__main__":
    try:
        need(len(sys.argv)==2,"single baseline action required")
        print(json.dumps(entry(sys.argv[1]),sort_keys=True))
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,ImportError,sqlite3.Error,subprocess.SubprocessError):
        print(json.dumps({"result":"BLOCKED","scope":"single-host-native-fixture","detail":"no admitted fixture outcome",
            "phase":BASELINE_PHASE},sort_keys=True))
        raise SystemExit(3)
