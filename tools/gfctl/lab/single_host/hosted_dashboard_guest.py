#!/usr/bin/env python3
"""Synthetic v1 dashboard only. Separate admission, cache and SSH role; never enables a service."""
import base64
import contextlib
import grp
import http.client
import importlib.util
import json
import os
import pwd
import socket
import ssl
import stat
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0,str(Path(__file__).parent))
import hosted_guest as fixture
import qualification as q
import hosted_dashboard_boundary as reader_boundary

SCOPE="synthetic-existing-v1-dashboard-read-only"
KIND="gfctl-synthetic-existing-v1-dashboard/1"
ROLE="gfctl-v1-lab-reader"
UID=24687
ROOT=Path("/etc/gfctl-v1-lab-view")
CACHE=Path("/run/gfctl-v2-v1-qualification-view/observation.json")
HOME=Path("/var/lib/gfctl-v1-lab-reader")
PUB=q.MEDIA/"qualification/keys/dashboard.pem"
SSH=q.MEDIA/"qualification/keys/dashboard-reader.pub"
SCRIPT=q.MEDIA/"qualification/hosted_dashboard_guest.py"
MARKER=Path("/etc/gfctl-disposable.json")
CLIENT_SHA="8556a69da111a060d6df046c5e4cc552aa2fccf806b9e6e70de24d6d55e04b82"
LIVE_DOCKER_SOCKET=Path("/run/docker.sock")
OLD_HEALTH='{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}'
HEALTH='{{$health := index .State "Health"}}{{if eq $health nil}}none{{else}}{{$health.Status}}{{end}}'
# The dashboard and owner separately verify the same immutable product Control.
MANAGED_CONTROL_SHA=q.CONTROL_SHA
MANAGED_CONTROL=q.MEDIA/"qualification"/"inputs"/"gf3_same_host_control.py"
MANAGED_DENIED=b"GF3 same-host control: disposable LAB cannot enroll the same-host adapter\n"
MANAGED_ABSENT=tuple(Path(p) for p in ("/etc/gfctl/same-host-release-review.json",
    "/var/lib/gf3-deploy/gfctl-same-host-control.json","/var/lib/gf3-deploy/gfctl-operator-enrollment.json",
    "/opt/gfctl-v2-operator/bin/gfctl"))
MASK={"app_state":"running","app_container_health":"healthy","nginx_container_state":"running","https_reachable":"ok","private_health":"ok","gf3_db_health":"ok"}
FIELDS="kind scope machine boot_id vm_uuid hostname inventory_sha256 bundle_sha256 generation reader_uid reader_key_sha256 issued expires production_authorized mutation_authorized"


def require_claim(w,identity,uid,key_sha,now):
    q.need(q.shape(w,FIELDS) and w["kind"]==KIND and w["scope"]==SCOPE and
        w["production_authorized"] is w["mutation_authorized"] is False and type(w["reader_uid"]) is int and w["reader_uid"]==uid==UID
        and w["bundle_sha256"]==q.BUNDLE and q.match(r"gen-[a-f0-9]{64}",w["generation"]) and w["reader_key_sha256"]==key_sha
        and {k:w[k] for k in identity}==identity and q.match(q.UUID,w["vm_uuid"]) and q.match(q.UUID,w["boot_id"])
        and q.match(q.H64,w["machine"]) and q.match(q.H64,w["inventory_sha256"]) and q.match(r"gf3ev-adoption-[a-f0-9]{8}",w["hostname"])
        and type(w["issued"]) is type(w["expires"]) is int and 0<w["issued"]<=now<w["expires"]<=w["issued"]+145,
        "unbound-synthetic-dashboard-grant")
    return w


def identity(vm):
    mid=q.read(Path("/etc/machine-id"),64).strip();q.need(q.match(q.H32,mid.decode("ascii")) and mid!=b"0"*32,"invalid-dashboard-machine")
    return {"vm_uuid":vm,"hostname":q.query("/usr/bin/hostname"),"boot_id":Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
            "machine":q.sha(b"gfctl-production-observer-machine-v1:"+mid),
            "inventory_sha256":q.sha(q.read(q.MEDIA/"inventory.json",16384))}


def pin_slot(doc,*,load):
    g=doc["generation"];path=q.SLOT/g/"client.py"
    raw=q.read(path,32768);q.need(q.sha(raw)==CLIENT_SHA,"different-exact-stock-dashboard-client")
    stock={"__name__":"_dashboard_stock_passive_client","__file__":str(path)}
    exec(compile(raw,str(path),"exec"),stock);stock["HOME"]=q.SLOT
    ptr,current,slot,state,meta=stock["selected"]()
    q.need(g==current and state["slot"]==q.BUNDLE and state["source_sha"]==q.SOURCE,"foreign-active-dashboard-slot")
    lib=stock["verify_lib"](slot,meta) if load else slot/"lib"
    q.need(os.readlink(ptr)==current,"changed-active-dashboard-slot")
    if load and str(lib) not in sys.path:sys.path.insert(0,str(lib))
    return lib


def proof(raw,sig,who,*,load=False):
    key=q.read(SSH,512);pub=q.read(PUB,512)
    q.need(0<len(key)<=180 and q.match(r"ssh-ed25519 [A-Za-z0-9+/]{68}\n",key.decode("ascii")),"wrong-forced-ssh-key")
    w=require_claim(q.verify(raw,sig,pub),who,UID,q.sha(key),int(time.time()))
    pin_slot(w,load=load)
    return w,key


def write(path,body,mode=0o644,gid=0):
    with path.open("xb") as f:
        f.write(body);f.flush();os.fsync(f.fileno());os.fchown(f.fileno(),0,gid);os.fchmod(f.fileno(),mode)


def command(*args):
    subprocess.run(args,cwd="/",env=q.ENV,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=10)


def provision(raw,sig,who):
    doc,key=proof(raw,sig,who)
    q.need(not any(os.path.lexists(p) for p in (ROOT,CACHE.parent,HOME,MARKER)),"reader-stage-is-one-shot")
    q.need(all(x.pw_uid!=UID and x.pw_name!=ROLE for x in pwd.getpwall()) and
           all(x.gr_gid!=UID and x.gr_name!=ROLE for x in grp.getgrall()),"reader-identity-already-used")
    command("/usr/sbin/groupadd","-g",str(UID),ROLE)
    command("/usr/sbin/useradd","-M","-u",str(UID),"-g",ROLE,"-d",str(HOME),"-s","/bin/sh",ROLE)
    ROOT.mkdir(mode=0o750);os.chown(ROOT,0,UID);ROOT.chmod(0o750)
    CACHE.parent.mkdir(mode=0o750);os.chown(CACHE.parent,0,UID);CACHE.parent.chmod(0o750)
    HOME.mkdir(mode=0o755);HOME.chmod(0o755);(HOME/".ssh").mkdir(mode=0o755);(HOME/".ssh").chmod(0o755)
    # This independent marker ensures the unchanged real production observer also refuses the VM.
    write(MARKER,q.canon({"kind":KIND,"scope":SCOPE,"vm_uuid":doc["vm_uuid"]}))
    line=f'restrict,pty,command="/usr/bin/python3 -I -S -B {SCRIPT} reader" '.encode("ascii")+key
    write(HOME/".ssh/authorized_keys",line)
    write(ROOT/"grant.json",raw,0o640,UID);write(ROOT/"grant.json.sig",sig,0o640,UID)
    return {"kind":"LAB_DASHBOARD_READER_ENROLLED","production_authorized":False}


def mount_inventory(work,data,name):
    # Docker's inspect formatter uses missingkey=error. A container without a healthcheck
    # omits State.Health; test nil from index, not a dot lookup or a general truthiness check.
    q.need((work.FMT.count(OLD_HEALTH),work.FMT.count(HEALTH)) in ((1,0),(0,1)),"unreviewed-lab-docker-template")
    reviewed=work.FMT.replace(OLD_HEALTH,HEALTH,1)
    value=work.run([*work.DOCKER,"--format",reviewed,"--",work.APP,work.NGINX],limit=2048)
    rows=value.splitlines();q.need(value.endswith("\n") and len(rows)==2,"unknown-lab-container-inventory")
    a=rows[0].split("|");q.need(len(a)==7 and a[6]==f"volume,{name},{data},true;","unexpected-incumbent-lab-volume")
    # The observed mount above is exact. Only adapt that value for the stock fixed parser's production spelling.
    a[6]=f"volume,gf3-data,{data},true;"
    try:return work.parse_container("|".join(a),work.APP),work.parse_container(rows[1],work.NGINX)
    except (ValueError,TypeError,AttributeError,RuntimeError) as fault:
        raise ValueError("unverified-lab-app-or-proxy-inventory") from fault


def docker_inode():
    # The standard /var/run alias is normally valid for Docker, but the verified fixture
    # talks only to the same canonical /run socket verified by the stock v1 observer.
    run=LIVE_DOCKER_SOCKET.parent.lstat();sock=LIVE_DOCKER_SOCKET.lstat()
    q.need(stat.S_ISDIR(run.st_mode) and run.st_uid==0 and not run.st_mode&0o022 and
           stat.S_ISSOCK(sock.st_mode) and sock.st_uid==0 and not sock.st_mode&0o002,
           "untrusted-canonical-lab-docker-socket")
    return sock.st_dev,sock.st_ino,sock.st_mode,sock.st_uid,sock.st_gid


def read_published_sample(work,w):
    try:
        raw=work.trusted_file(work.CACHE,limit=work.MAX_CACHE)
        d=json.loads(raw,object_pairs_hook=work.pairs)
    except work.FAIL as fault:raise ValueError("lab-publisher-cache-unreadable") from fault
    q.need(type(d) is dict,"lab-publisher-cache-not-an-object")
    q.need(d.get("machine")==w["machine"],"lab-publisher-cache-machine-mismatch")
    q.need(d.get("boot")==w["boot_id"],"lab-publisher-cache-boot-mismatch")
    try:return work.checked(raw,now=time.time(),mono_ns=time.monotonic_ns(),machine=w["machine"],boot=w["boot_id"])
    except work.FAIL as fault:raise ValueError("lab-publisher-cache-type-or-freshness-refused") from fault


def tls_health(ca,now,reading):
    name="gf3-v1-lab.invalid";cx=ssl.create_default_context(cadata=q.read(ca,8192).decode("ascii"))
    with socket.create_connection(("127.0.0.1",18443),timeout=2) as raw:
        with cx.wrap_socket(raw,server_hostname=name) as wire:
            wire.sendall(("GET /api/health HTTP/1.1\r\nHost: "+name+"\r\nAccept: application/json\r\nConnection: close\r\n\r\n").encode("ascii"))
            with contextlib.closing(http.client.HTTPResponse(wire)) as res:
                res.begin();b=res.read(4097);q.need(res.status==200 and len(b)<=4096,"lab-https-not-healthy")
                def pairs(xs):
                    o=dict(xs);q.need(len(o)==len(xs),"ambiguous-lab-health");return o
                d=json.loads(b,object_pairs_hook=pairs)
                q.need(type(d) is dict and set(d)=={"status","canConnect"} and d["status"]=="ok" and d["canConnect"] is True,"lab-gf3-db-not-healthy")
            expires=ssl.cert_time_to_seconds(wire.getpeercert()["notAfter"])
    q.need(expires>now,"expired-lab-cert")
    return {n:reading("ok",now) for n in ("https_reachable","private_health","gf3_db_health")}|{"tls_remaining_days":reading(round((expires-now)/86400,2),now)}


def signed_self(*,load=False):
    node=q.record(q.read(MARKER,2048));q.need(node=={"kind":KIND,"scope":SCOPE,"vm_uuid":node.get("vm_uuid")},"untrusted-lab-read-only-marker")
    return proof(q.read(ROOT/"grant.json",4096),q.read(ROOT/"grant.json.sig",128),identity(node["vm_uuid"]),load=load)[0]


def publish(w):
    from gfctl.adapters import single_host_observation as work
    q.need(q.query("/usr/bin/findmnt","-n","-T","/run","-o","FSTYPE")=="tmpfs","synthetic-observation-cache-must-be-tmpfs")
    name="gf3-analogue-"+w["hostname"][-8:]
    data=Path("/var/lib/docker/volumes")/name/"_data"
    ca=Path("/root")/("gf3-v1-qual-"+w["hostname"][-8:])/"tls/lab-ca.pem"
    # Only for the existing disposable fixture; all live product module files are unchanged.
    try:anchor=docker_inode()
    except OSError as fault:raise ValueError("canonical-lab-docker-socket-unavailable") from fault
    seen=[];fail=[];calls=[]
    reasons={"unreviewed-lab-docker-template","unknown-lab-container-inventory","unexpected-incumbent-lab-volume",
             "unverified-lab-app-or-proxy-inventory","canonical-lab-docker-socket-changed","lab-app-or-proxy-changed"}
    def checked_inventory():
        label="pre" if not calls else "post";calls.append(label)
        try:
            q.need(docker_inode()==anchor,"canonical-lab-docker-socket-changed")
            inv=mount_inventory(work,data,name)
            q.need(docker_inode()==anchor,"canonical-lab-docker-socket-changed")
            q.need(not seen or seen[0]==inv,"lab-app-or-proxy-changed")
            seen.append(inv);return inv
        except work.FAIL as fault:
            detail=str(fault) if str(fault) in reasons else "lab-docker-inspection-unavailable"
            fail.append(label+"-"+detail);raise
    work.CACHE=CACHE;work.DATA=data;work.inventory=checked_inventory
    work.DOCKER=("/usr/bin/docker","-H","unix://"+str(LIVE_DOCKER_SOCKET),"container","inspect")
    work.tls_health=lambda now:tls_health(ca,now,work.reading)
    work.publish()
    # The stock collector intentionally returns an empty receipt when an inventory check fails.
    # Give the LAB controller a fixed stage without exposing raw Docker stdout/stderr or mount paths.
    if fail:raise ValueError(fail[0])
    q.need(calls==["pre","post"],"missing-lab-publisher-inventory-check")
    s=read_published_sample(work,w)
    for k,v in MASK.items():
        label=k.replace("_","-")
        q.need(k in s,"lab-publisher-missing-"+label)
        q.need(s[k]["value"]==v,"lab-publisher-not-ready-"+label)
    return {"kind":"LAB_LIVE_DASHBOARD_SAMPLE","sampled_at":s["app_state"]["observed_at"],"production_authorized":False}


def reader():
    w=signed_self(load=True)
    q.need(os.getuid()==os.geteuid()==UID and os.getgid()==os.getegid()==UID and set(os.getgroups())<={UID} and
           not os.access(q.ROOT,os.X_OK) and not os.access("/run/docker.sock",os.W_OK),"lab-dashboard-reader-not-least-privilege")
    # Fixed synthetic reader only, after independently verified signed identity and least privilege.
    marker=reader_boundary.reader_marker(w["boot_id"])
    sys.stderr.buffer.write(marker);sys.stderr.buffer.flush()
    from gfctl.adapters import production_observer as observer, single_host_observation as workload
    from gfctl.core.lab import Blocked
    from gfctl.monitor_signals import sample, utc
    try:observer.observe()
    except Blocked as e:q.need(str(e)=="a disposable identity cannot use production observation","stock-view-denial-not-from-marker")
    else:raise ValueError("stock-read-admission-must-deny-disposable-vm")
    action=os.environ.get("SSH_ORIGINAL_COMMAND")
    if action=="stock-refusal":return {"kind":"STOCK_PRODUCTION_VIEW_DENIED","reason":"disposable-identity","production_authorized":False}
    q.need(action in ("status","dashboard"),"only-lab-status-and-dashboard")
    if action=="dashboard":q.need(sys.stdin.isatty() and sys.stdout.isatty(),"lab-dashboard-needs-a-foreground-tty")
    workload.CACHE=CACHE
    def snapshot():
        # Re-validate identity, the short grant, selected slot and marker for each sample.
        try:curr=signed_self()
        except (ValueError,OSError) as exc:raise Blocked("synthetic read grant no longer valid") from exc
        if curr!=w:raise Blocked("synthetic read grant changed")
        evidence=observer._capture();now=time.time()
        own=workload.read(now=now,machine=w["machine"],boot=w["boot_id"])
        keys=set(observer.FIELDS)|set(workload.FLAGS)
        return {"kind":"LAB_DASHBOARD_STATUS","scope":SCOPE,"host_id":w["hostname"],"timestamp":utc(now),
            "production_authorized":False,"mutation_authorized":False,"state":"partial",
            "signals":{k:sample(k,v,now) for k,v in {**evidence,**own}.items() if k in keys}}
    if action=="status":return snapshot()
    lab_console()(first=snapshot(),read=snapshot).run();return None


def lab_console():
    from rich.text import Text
    from textual.widgets import Static
    from gfctl.tui import single_host as tui
    class Lab(tui.SingleHostConsole):
        TITLE="GF3 · LAB лише читання"
        def _draw(self):
            panel=tui.AREAS[self.active][0];r=self.current
            rendered=tui.display(panel,None if r is None else {**r,"kind":"ProductionObservation","environment":"production","scope":tui.SCOPE})
            # Read back the frontend geometry in the actual remote PTY, not a local declaration.
            text=Text(f"LAB синтетичний · лише читання · TTY {self.size.width}×{self.size.height}\n",style="bold yellow")
            app={} if r is None else r["signals"].get("app_state",{})
            if app.get("quality")=="fresh":text.append("Зразок навантаження: "+app["observed_at"]+"\n")
            text.append_text(rendered)
            self.query_one("#live-body",Static).update(text)
    return Lab


def refused_managed_status():
    # This is intentionally a *negative* test. No production trust, policy, signers,
    # credentials or actionable arguments are imported and no management grant is issued.
    w=signed_self()
    q.need(w["production_authorized"] is w["mutation_authorized"] is False and
           not any(os.path.lexists(p) for p in MANAGED_ABSENT) and q.sha(q.read(MANAGED_CONTROL,2<<20))==MANAGED_CONTROL_SHA,
           "expected-uncommissioned-exact-control-in-marked-disposable")
    r=subprocess.run(["/usr/bin/python3","-I","-S","-B",str(MANAGED_CONTROL),"status"],stdin=subprocess.DEVNULL,
                     capture_output=True,timeout=8,check=False,env=q.ENV,cwd="/")
    q.need(r.returncode==3 and r.stdout==b"" and r.stderr==MANAGED_DENIED and
           not any(os.path.lexists(p) for p in MANAGED_ABSENT),"expected-marked-stock-managed-control-denial")
    return {"kind":"LAB_STOCK_MANAGED_STATUS_DENIED","source":q.SOURCE,"control_sha256":MANAGED_CONTROL_SHA,
            "reason":"disposable-identity","ownership_transferred":False,"mutation_authorized":False}

def main():
    q.need(Path(__file__)==SCRIPT and sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode,"wrong-lab-dashboard-launcher")
    if sys.argv[1:]==["reader"]:return reader()
    q.need(sys.argv[1:]==["admin"] and os.geteuid()==0,"wrong-lab-view-role")
    raw=sys.stdin.buffer.read(8193);q.need(0<len(raw)<=8192,"bounded-test-view-request-required")
    request=q.record(raw);q.need(q.shape(request,"action identity grant signature"),"bad-lab-view-request")
    fixture.host(request["identity"]);q.guest()
    if request["action"]=="enroll":
        return provision(base64.b64decode(request["grant"],validate=True),base64.b64decode(request["signature"],validate=True),identity(request["identity"]["vm_uuid"]))
    if request["action"]=="manage-refusal" and request["grant"] is request["signature"] is None:
        return refused_managed_status()
    q.need(request["action"]=="sample" and request["grant"] is request["signature"] is None,"unrecognized-lab-publisher-action")
    return publish(signed_self(load=True))


if __name__=="__main__":
    try:
        result=main()
        if result is not None:print(q.canon(result).decode("ascii"))
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError,ImportError,subprocess.SubprocessError) as fault:
        reason="strict-lab-tls-verification-refused" if isinstance(fault,ssl.SSLCertVerificationError) else "unavailable-lab-read-only-precondition"
        if type(fault) is ValueError and q.match(r"[a-z0-9-]{1,75}",str(fault)):reason=str(fault)
        print(q.canon({"kind":"LAB_DASHBOARD_BLOCKED","production_authorized":False,"reason":reason}).decode("ascii"));raise SystemExit(3)
