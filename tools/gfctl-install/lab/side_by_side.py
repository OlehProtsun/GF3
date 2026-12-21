"""Two host-controlled phases of a real v1/v2 coexistence rehearsal. Never reboots a machine.
The hypervisor owner does the one bounded reboot *between* phases. No production profile or SSH alias exists here."""
import argparse,base64,hashlib,json,os,re,secrets,socket,stat,struct,subprocess,sys,tempfile,time
from pathlib import Path
from prepare_fixture import PRIOR,R3,need,h,canon

GUEST="/run/gfctl-v1-fixture/fixture/guest_cycle.py"
MENU="582200f62900359d7e7593ba430c3d35ce10129e47842826bd585bab9b7b995a"
def safe_material(path,private=True):
    p=path.resolve(strict=True);s=p.lstat()
    need(path.absolute()==p and stat.S_ISREG(s.st_mode) and s.st_nlink==1 and s.st_uid in {os.getuid(),0} and
         (not private or not s.st_mode&0o077), "unexpected runner test file provenance")
    return p
def jsonfile(path):return json.loads(path.read_bytes())
def store(path,x):
    with path.open("xb") as f:f.write(canon(x));f.flush();os.fsync(f.fileno())
    path.chmod(0o600)
def attest_hypervisor(proof,port):
    need(proof.get("kind")=="gf3-ephemeral-qemu/1" and proof.get("port")==port and 1024<=port<=65535 and proof.get("egress_denied") is True
         and proof.get("serial_console") is True and type(proof.get("shared_mounts")) is int and proof["shared_mounts"]==0 and
         proof.get("guest_address")=="192.0.2.15" and re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}",str(proof.get("vm_uuid"))) and
         re.fullmatch("[a-f0-9]{32}",str(proof.get("machine_id"))) and re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}",str(proof.get("boot_id"))),
         "missing source-bound hypervisor identity/isolation evidence")
    path=Path(proof["qmp_path"]);s=path.lstat();need(path==path.resolve() and stat.S_ISSOCK(s.st_mode) and s.st_uid in {0,os.getuid()},"unexpected QMP peer")
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as q:
        q.settimeout(4);q.connect(str(path));pid,uid,_=struct.unpack("3i",q.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
        need(uid in {os.getuid(),0} and Path(os.readlink(f"/proc/{pid}/exe")).name.startswith("qemu-system-"),"firmware proof did not come from QEMU")
        args=[x.decode() for x in Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0") if x]
        need(not any(x in args for x in ("-virtfs","-fsdev","-net","-readconfig","-incoming")) and
             not any("vhost-user-fs" in x or "virtio-9p" in x or "mount_tag=" in x for x in args),"unapproved host sharing")
        net=[args[i+1] for i,x in enumerate(args[:-1]) if x=="-netdev"]
        need(len(net)==1 and net[0].startswith("user,") and re.search(r"(?:^|,)restrict=(?:on|yes)(?:,|$)",net[0]) and
             re.search(r"(?:^|,)hostfwd=tcp:127\.0\.0\.1:"+str(port)+r"-(?:192\.0\.2\.15)?:22(?:,|$)",net[0])
             and net[0].count("hostfwd=")==1 and not re.search(r"(?:guestfwd|smb|tftp|bootfile)=",net[0]),"unqualified loopback-only NIC")
        for i,x in enumerate(args[:-1]):
            if x=="-nic":need(args[i+1]=="none","unexpected additional network interface")
        f=q.makefile("rwb",buffering=0)
        def read():
            b=f.readline(65536);need(0<len(b)<65536,"invalid QMP reply");return json.loads(b)
        need("QMP" in read(),"missing authentic QMP greeting")
        def command(verb):
            f.write(canon({"execute":verb})+b"\n")
            for _ in range(10):
                out=read()
                if "event" in out:continue
                need("return" in out and "error" not in out,"QMP observation failed");return out["return"]
            raise ValueError("unexpected QMP event burst")
        command("qmp_capabilities");need(command("query-status").get("running") is True and command("query-uuid").get("UUID","").lower()==proof["vm_uuid"]
              and command("query-kvm").get("enabled") is True,"QEMU UUID, running state or KVM differs")
        blocks=command("query-block");need(sum(x.get("inserted",{}).get("ro") is True for x in blocks)>=2,"two read-only input media required")
def run(a):
    need(sys.platform=="linux" and os.geteuid()!=0,"run as the dedicated unprivileged QEMU controller")
    w=a.work.resolve(strict=True);ctl=w/"v1-control"; secrets_dir=ctl
    need(ctl.is_dir() and not stat.S_IMODE(ctl.stat().st_mode)&0o077,"unsecured issuer working directory")
    inv=jsonfile(safe_material(ctl/"inventory.json"))
    pf=jsonfile(safe_material(a.host_proof,False));attest_hypervisor(pf,a.port)
    need(a.user=="gfctl-lab" and 1024<=a.port<=65535,"fixed disposable SSH role required")
    hk=safe_material(a.known_hosts,False); key=safe_material(a.identity)
    pin=pf.get("host_key","");need(re.fullmatch("ssh-ed25519 [A-Za-z0-9+/=]+",pin) and
        hk.read_text().strip()==f"[127.0.0.1]:{a.port} {pin}","tester key does not match the independently witnessed host key")
    ss=["ssh","-T","-F","/dev/null","-o","StrictHostKeyChecking=yes","-o","BatchMode=yes","-o","IdentitiesOnly=yes","-o","IdentityAgent=none",
        "-o","ProxyCommand=none","-o","ProxyJump=none","-o","ClearAllForwardings=yes","-o","GlobalKnownHostsFile=/dev/null","-o","UserKnownHostsFile="+str(hk),"-o","ConnectTimeout=5",
        "-i",str(key),"-p",str(a.port),a.user+"@127.0.0.1"]
    def ssh(command,body=None,timeout=60,soft=False):
        p=subprocess.run(ss+[command],input=body,stdin=None if body is not None else subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout)
        need(len(p.stdout)<=65536 and len(p.stderr)<=65536,"oversized SSH evidence")
        if p.returncode!=0:
            try:why=json.loads(p.stdout).get("reason","")
            except Exception:why=""
            raise ValueError("guest test step failed (rc %s): %s"%(p.returncode,why[:120]))
        return p.stdout
    host=ssh("hostname").decode().strip();need(re.fullmatch("gf3ev-adoption-[a-f0-9]{8}",host),"wrong disposable hostname")
    nonce=host[-8:];now=time.time();base={"nonce":nonce,"uuid":pf["vm_uuid"],"inventory_sha256":h(canon(inv))}
    def guest(step,args=None,timeout=60):
        need(re.fullmatch("[a-z-]+",step),"invalid fixture phase")
        return json.loads(ssh("sudo -n /usr/bin/python3 -I -B "+GUEST+" "+step,canon({**base,**(args or {})}),timeout=timeout))
    def measured(step,**kw):
        start=time.monotonic();v=guest(step,**kw);print(json.dumps({"step":step,"seconds":round(time.monotonic()-start,1)}),flush=True);return v
    who=guest("identity");need(who=={"vm_uuid":pf["vm_uuid"],"machine_id":pf["machine_id"],"boot_id":pf["boot_id"]},"guest identity disagrees with hypervisor records")
    def signed(role,data):
        k=safe_material(secrets_dir/(role+".private"));body=canon(data)
        with tempfile.NamedTemporaryFile(dir=ctl) as f:
            f.write(body);f.flush();s=subprocess.run(["openssl","pkeyutl","-sign","-rawin","-inkey",str(k),"-in",f.name],stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True,timeout=8).stdout
        need(len(s)==64,"wrong test issuer algorithm")
        return {"payload":base64.b64encode(body).decode(),"signature":base64.b64encode(s).decode()}
    p1=ctl/"before-reboot.json";p2=ctl/"after-reboot.json";rows=[];ph=a.phase
    need(not (p1 if ph=="before" else p2).exists(),"phase already has a durable result, do not replay")
    if ph=="before":
        evidence=measured("setup",timeout=1020);runid=secrets.token_hex(16)
    else:
        old=jsonfile(safe_material(p1));runid=old["run"]
        need(old["boot_id"]!=who["boot_id"] and old["machine_id"]==who["machine_id"] and old["vm_uuid"]==who["vm_uuid"] and old["inventory"]==base["inventory_sha256"],"no independently re-observed OS reboot of this prepared guest")
        end=time.monotonic()+210;evidence=None
        while time.monotonic()<end:
            try:evidence=guest("evidence");break
            except (ValueError,subprocess.SubprocessError):time.sleep(3)
        need(evidence is not None,"v1 services did not recover automatically")
        for k in ("app","app_image","nginx","nginx_image","menu_sha","schema","copy_sha","gif_sha","release"):
            need(evidence[k]==old["v1"][k],"v1 assets changed across actual reboot")
        # No mounts, service starts or installer invocation are needed for the installed operator.
        rows.append({"postboot_selected":measured("operator",args={"expected":inv["packages"]["candidate"]["source"]})})
    need(evidence["menu_sha"]==MENU and evidence["release"]==R3 and evidence["https"] is True and evidence["restore_preboot_health"] is True and evidence["sole_live_consumer"] is True,"real v1 evidence is incomplete")
    rows.append({("linked_before_first_v2_install" if ph=="before" else "linked_before_postboot_tool_changes"):measured("linked")})
    # Wait (no service start) for stock Guard OnActiveSec/OnUnitInactiveSec=5min.
    end=time.monotonic()+440;guard=None
    while time.monotonic()<end:
        try:guard=guest("guard");break
        except (ValueError,subprocess.SubprocessError):time.sleep(6)
    need(guard and re.fullmatch("[a-f0-9]{32}",str(guard.get("id",""))) and (ph=="before" or guard["id"]!=old["guard"]["id"]),"missing distinct non-skipped Guard run after real timer activation")
    def operation(slot,action,wanted):
        measured("mount",args={"slot":slot});ev=guest("evidence");ident=inv["packages"][slot]["sha256"]
        need(ev["vm_uuid"]==who["vm_uuid"] and ev["machine_id"]==who["machine_id"] and ev["boot_id"]==who["boot_id"],"evidence changed boot")
        enroll={"format":1,"kind":"gfctl-r4-disposable-enrollment","target":"v1-analogue","host":"lab-a","run":runid,"dmi_uuid":ev["vm_uuid"],
                "machine":h(ev["machine_id"].encode()),"package_sha256":ident,"independent_console":True,"internal_only":True,"synthetic_nonempty":True,"no_shared_folders":True,
                "purpose":"place-tool-only","not_after":int(time.time())+600,"production":False}
        attest_hypervisor(pf,a.port)
        guest("enroll",{"signed":signed("lab-authority",enroll)})
        facts=guest("facts");need(facts["result"]=="OBSERVATION_ONLY" and facts["blockers"]==[] and facts["machine"]=={"machine":enroll["machine"],"boot":h(ev["boot_id"].encode())}
              and facts["app"]["container"]==ev["app"] and facts["app"]["image"]==ev["app_image"] and facts["active"]["sha"]==R3 and facts["source"]==inv["packages"][slot]["source"],"independent v1 identities disagree")
        issued=int(time.time());wish={"kind":"gf3-v1-observations-v1","binding":facts["v1_binding"],"issued":issued,"expires":issued+230,
                 "schema":ev["schema"],"writer":"v1-only","backup":"lab-"+nonce+"-verified","restore_tested":True,"backup_time":ev["restore_time"],"proxy_tls_health":True}
        guest("witness",{"signed":signed("observations",wish)})
        got=guest("exercise",{"action":action});plan=got["plan"]
        need(got["result"]=="PLAN_ONLY" and h(canon(plan))==got["approval"] and plan["action"]==action and plan["host"]["vm_uuid"]==who["vm_uuid"] and
             plan["host"]["run"]==runid and plan["target"]==wanted and plan["invoked"]==ident and plan["source"]==inv["packages"][slot]["source"] and
             plan["v1_snapshot"]["release"]==R3 and plan["expires"]==got["expires"] and issued<=plan["expires"]<=issued+125,"plan scope changed")
        receipt=guest("apply",{"action":action,"expires":got["expires"],"approval":got["approval"]})
        need(receipt["result"]==("TOOL_UNINSTALLED" if wanted is None else "TOOL_PLACED") and receipt["receipt"]==got["approval"] and receipt["slot"]==wanted and
             all(receipt[k] is False for k in ("v1_replaced","app_restarted","services_changed","writer_activated","data_changed")),"invalid apply outcome")
        after=guest("evidence");need(all(after[k]==ev[k] for k in ("app","nginx","app_image","nginx_image","release","menu_sha","boot_id","machine_id","gif_sha","copy_sha","live_logical_sqlite_sha256")),"v1 identity, live SQLite contents or media changed during software placement")
        return {"action":action,"slot":wanted,"result":receipt["result"],"approval":got["approval"],"v1_unchanged":True,"live_sqlite_logical_sha256":after["live_logical_sqlite_sha256"]}
    prior=inv["packages"]["prior"];cur=inv["packages"]["candidate"]
    need(prior["source"]==PRIOR and prior["sha256"]!=cur["sha256"],"distinct exact signed software generations required")
    if ph=="before":
        rows.append(operation("prior","place",prior["sha256"]));rows.append(guest("operator",{"expected":prior["source"]}))
        rows.append(operation("candidate","place",cur["sha256"]));rows.append(guest("operator",{"expected":cur["source"]}))
    else:
        rows.append(operation("candidate","tool-rollback",prior["sha256"]));rows.append(guest("operator",{"expected":prior["source"]}))
        rows.append(operation("candidate","uninstall",None));rows.append(guest("withdrawn"))
    doc={"kind":"gf3-r4-disposable-side-by-side/"+ph,"scope":"synthetic v1, software-only v2; not a fresh writer, offsite restore or production approval",
         **who,"run":runid,"inventory":base["inventory_sha256"],"v1":evidence,"guard":guard,"operations":rows,"production":False}
    store(p1 if ph=="before" else p2,doc);print(json.dumps({"phase":ph,"result":"PASS","receipt_sha256":h(canon(doc))},sort_keys=True))
if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--phase",choices=("before","after"),required=True);p.add_argument("--work",required=True,type=Path)
    p.add_argument("--host-proof",required=True,type=Path);p.add_argument("--port",required=True,type=int);p.add_argument("--user",required=True)
    p.add_argument("--identity",required=True,type=Path);p.add_argument("--known-hosts",required=True,type=Path)
    try:run(p.parse_args())
    except Exception as e:
        print(json.dumps({"result":"BLOCKED","reason":str(e) if type(e) in (ValueError,RuntimeError) else type(e).__name__}));sys.exit(3)
