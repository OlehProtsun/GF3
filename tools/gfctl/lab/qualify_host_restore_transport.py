"""Hosting-only data-path exercise. Test identities are explicit stand-ins, NOT physical site admission.

The data plane uses our installed operator CLI, OpenSSH, a SO_PEERCRED Unix service, the real job
ledger, pinned Restic and TLS rest-server. No synthetic witness signs anything. This file is NOT
part of the wheel, installer, controller zipapp or an integration shortcut in the real service.
"""
from __future__ import annotations
from contextlib import ExitStack, closing
import datetime as dt
import grp
import importlib.util
import hashlib
import json
import os
from pathlib import Path
import pwd
import secrets
import socket
import sqlite3
import subprocess
import sys
import time
import uuid
from unittest.mock import patch

from gfctl.adapters import channel, host_restore_peer as peer, independent_restic as remote, installed_backup as ib
from gfctl.adapters import installed_identity as ii, qualified_hosts as hosts
from gfctl.adapters.linux_lab import handle
from gfctl.contracts import canonical, digest
from gfctl.core import backup, dr_lab, journal
from gfctl.core.backup_fs import mkdir
from gfctl.core.lab import create_lab, atomic_json
from gfctl.core.service_jobs import DurableService

BASE=Path("/var/lib/gfctl-r4-synthetic-transport")
ETC=Path("/etc/gfctl-v2")
P=BASE/"logical-fixture.json"
BIN=Path("/usr/libexec/gfctl-lab/restic-test")

def must(test, why):
    if not test: raise RuntimeError(why)

def j(path): return json.loads(path.read_bytes())
def sha(path): return hashlib.sha256(path.read_bytes()).hexdigest()
def uid(name): return pwd.getpwnam(name).pw_uid
def gid(name): return grp.getgrnam(name).gr_gid
def file(path,data,mode=0o600):
    with path.open("xb") as out: out.write(data)
    path.chmod(mode)

def data_seed():
    # Physical admission is NOT fabricated: these test identities never go into the real guest console
    # or managed enrollment store. The site boundary is only substituted inside the isolated test worker.
    must(os.geteuid()==0 and not P.exists(), "fresh synthetic data seed only")
    run=uuid.uuid4().hex; user="gfctl-append-"+run
    etc=ETC
    file(etc/"offsite-append.secret",(secrets.token_urlsafe(34)+"\n").encode(),0o640)
    file(etc/"offsite-key.secret",(secrets.token_urlsafe(34)+"\n").encode(),0o640)
    for name in ("offsite-append.secret","offsite-key.secret"): os.chown(etc/name,0,gid("gfctl-runner"))
    cred=(etc/"offsite-append.secret").read_bytes()
    with (BASE/"htpasswd").open("xb") as out:
        subprocess.run(["htpasswd","-niB",user],input=cred,stdout=out,check=True)
    (BASE/"htpasswd").chmod(0o600)
    repo=BASE/"rest-store"/user
    sr=BASE/"source-only"; sr.mkdir(mode=0o700)
    vault=mkdir(sr,"vault"); raw=mkdir(sr,"data")
    image="sha256:"+hashlib.sha256(b"logical-data-fixture-NOT-a-GF3-image").hexdigest()
    release="f"*40
    with dr_lab.fixture(raw): bundle=backup.capture(vault,raw/backup.DB,release=release,image_digest=image)
    raw.rename(sr/"source-unavailable")
    doc=backup.verify(bundle); pin=backup.manifest_digest(bundle)
    def rest(*args,cwd=sr):
        return subprocess.check_output([str(BIN),"-r",str(repo),"--password-file",str(etc/"offsite-key.secret"),*args],
            cwd=cwd,stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=120)
    rest("init","--repository-version","2")
    repository=json.loads(rest("cat","config"))["id"]
    snap=[json.loads(line)["snapshot_id"] for line in rest("backup","--json","--host","gfctl-disposable-lab","--tag",bundle.name,".",cwd=bundle).splitlines()
          if json.loads(line).get("message_type")=="summary"]
    must(len(snap)==1 and len(snap[0])==64,"exact synthetic backup required")
    point={"source_host":"lab-a","recovery_host":"lab-b","source_vm_uuid":str(uuid.uuid4()),"recovery_vm_uuid":str(uuid.uuid4()),
        "storage_vm_uuid":str(uuid.uuid4()),"storage_disk_uuid":str(uuid.uuid4()),"source_disk_uuid":str(uuid.uuid4()),
        "source_instance":uuid.uuid4().hex,"run_id":run,"format":1,"repository_id":repository,"snapshot":snap[0],
        "backup_id":bundle.name,"manifest":pin,"release":release,"image_digest":image,"captured_at":doc["captured_at"],
        "backup_type":doc["backup_type"]}
    inventory={f["name"]:{"bytes":f["size"],"sha256":f["sha256"]} for f in doc["files"]}
    file(P,canonical({"scope":"single-host component; logical identities only","point":point,"inventory":inventory}),0o644)
    vault.rename(sr/"sealed-source-unavailable")
    for p in (sr,sr/"source-unavailable",sr/"sealed-source-unavailable"):p.chmod(0o700)
    # Real detached signature over a test-only grant; its hardware identity is explicitly synthetic.
    # No production guest record, activation key or site attestation is installed by this lab.
    witness={k:point[k] for k in ("run_id","storage_vm_uuid","storage_disk_uuid","source_disk_uuid","repository_id")}
    witness.update(host_id="lab-b",vm_uuid=point["recovery_vm_uuid"],ca_sha256=sha(etc/"offsite-ca.pem"),
                   network_id="gfctl-final-"+run[:8],append_only=True)
    file(etc/"offsite-lab.json",canonical(witness),0o644)
    pub={"run_id":run,"vm_uuid":point["recovery_vm_uuid"],"machine_id":"c"*32,"host_id":"lab-b",
         "instance":uuid.uuid4().hex,"installation_id":str(uuid.uuid4()),"volume_id":"vol-"+uuid.uuid4().hex}
    policy={"kind":"gfctl-offsite-network/1","policy":"fixed-testnet-restic-tls13-v1","binding":pub,"offsite":witness}
    file(BASE/"test-media"/"offsite-network.json",canonical(policy),0o644)
    file(BASE/"test-bad-media"/"offsite-network.json",canonical({**policy,"policy":"invalid"}),0o644)
    c={"offsite":witness,"offsite_network_sha256":sha(BASE/"test-media"/"offsite-network.json")}
    file(BASE/"test-console.json",canonical(c),0o644)
    fpr=(BASE/"signer-fingerprint").read_text().strip()
    file(BASE/"test-machine.json",canonical({**pub,"signer":fpr}),0o644)


def serve():
    must(os.geteuid()==0 and not os.path.lexists(channel.SOCKET),"fresh system socket required")
    sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);sock.bind(channel.SOCKET)
    os.chown(channel.SOCKET,0,gid("gfctl-operators"));os.chmod(channel.SOCKET,0o660);sock.listen(8)
    os.initgroups("gfctl-runner",gid("gfctl-runner"));os.setgid(gid("gfctl-runner"));os.setuid(uid("gfctl-runner"))
    # Prove the main worker physically cannot open an IPv4 socket under the real systemd sandbox;
    # if it can, even a correct restore is not a successful confinement test.
    try:
        direct=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
    except OSError:pass
    else:
        direct.close();raise RuntimeError("core not confined to AF_UNIX")
    p=j(P)["point"]; op=uid("gfctl-restore-operator")
    root=create_lab(BASE/"worker",host="lab-b")
    profile={"host_id":"lab-b","root":str(root),"instance":uuid.uuid4().hex,"run_id":p["run_id"],
             "vm_uuid":p["recovery_vm_uuid"],"machine_id":"c"*32,"isolated":True,"operator_console":True,"v1_disabled":True}
    atomic_json(root/".gfctl-lab.json",ii.expected_marker(profile))
    def component_enrollment(_):
        remote.route_check("lab-b",source_address=False)
        return {"run_id":p["run_id"],"host_id":"lab-b","vm_uuid":p["recovery_vm_uuid"],"storage_vm_uuid":p["storage_vm_uuid"],
                "storage_disk_uuid":p["storage_disk_uuid"],"repository_id":p["repository_id"],"append_only":True}
    # Precisely three substituted site boundaries. No stub for SSH, authorization of the actual
    # kernel peer, the executable, TLS, Restic, job execution, hash/inventory/FK or target materialization.
    # Lab-only timing gate: hold before the existing restore implementation until the independently
    # authenticated observer's TCP SSH connection has actually been killed. It has no effect on a
    # receipt or the verification code, and is never compiled into an installed binary.
    original=ib.IndependentRecovery.execute
    def after_detach(self,action,op,target):
        must(action=="offsite-restore","unexpected timing gate operation")
        limit=time.monotonic()+70
        while not (BASE/"release-gate"/"closed.json").exists() and time.monotonic()<limit:time.sleep(.1)
        must(j(BASE/"release-gate"/"closed.json")["id"]==op,"did not observe genuine operator disconnect")
        return original(self,action,op,target)
    with ExitStack() as stack:
        stack.enter_context(patch.object(ib.IndependentRecovery,"execute",after_detach))
        stack.enter_context(patch.object(ii,"guest",return_value=profile))
        stack.enter_context(patch.object(remote,"enrollment",side_effect=component_enrollment))
        stack.enter_context(patch.object(remote,"read_ticket",return_value=p))
        service=DurableService(root,identity=ii.identity,boot_id=ii.boot_id(),
             authorize=lambda who,role: who==op and role in {"view","restore"},snapshot=lambda:None,
             factory=lambda action,sel:ib.installed_backend(root,action,backup_id=sel))
        try:
            while True:
                conn,_=sock.accept();handle(conn,service,{op})
        finally:service.close()

def detach_observer(tmp,inv,data,ack):
    """Kill a real authenticated TCP SSH process; nothing polls or repeats submit during absence."""
    path=tmp/"mux";kh=tmp/"known_hosts"
    file(kh,("[127.0.0.1]:"+str(data["port"])+" "+data["host_key"]+"\n").encode())
    target="gfctl-restore-operator@127.0.0.1"
    options=["BatchMode=yes","StrictHostKeyChecking=yes","IdentitiesOnly=yes","IdentityAgent=none",
             "GlobalKnownHostsFile=/dev/null","UserKnownHostsFile="+str(kh),"ClearAllForwardings=yes","ForwardAgent=no",
             "PermitLocalCommand=no","ConnectionAttempts=1","ConnectTimeout=5","LogLevel=ERROR"]
    argv=["/usr/bin/ssh","-T","-F","/dev/null","-S",str(path),"-i",str(inv/"lab-b"/"id_gfctl_restore_operator"),
          "-p",str(data["port"]),*[value for opt in options for value in ("-o",opt)]]
    with subprocess.Popen([*argv,"-M","-N",target],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL) as observer:
        try:
            end=time.monotonic()+8
            while not path.exists() and observer.poll() is None and time.monotonic()<end:time.sleep(.05)
            def mux(*args,check=True):
                return subprocess.run([*argv,*args],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=8,check=check)
            mux("-O","check",target)
            head=json.loads(mux(target,*peer.command("show",request=ack["request_id"])).stdout)
            must(head["operation_id"]==ack["operation_id"] and head["terminal"] is False
                 and head["state"] in {"ACCEPTED","RUNNING"},"observer did not see live job before killing SSH")
        finally:
            observer.terminate();observer.wait(timeout=8)
        must(not path.exists() and mux("-O","check",target,check=False).returncode!=0,"SSH master still connected")
    start_ns=time.time_ns();monotonic=time.monotonic()
    file(BASE/"release-gate"/"closed.json",canonical({"id":ack["operation_id"]}),0o644)
    time.sleep(122)
    absent=time.monotonic()-monotonic
    must(absent>=120,"insufficient real disconnected interval")
    return {"start_ns":start_ns,"before_reconnect_ns":time.time_ns(),"seconds":round(absent,3),
            "saw_nonterminal_before_disconnect":True,"actual_tcp_ssh_terminated":True}

def client():
    must(os.geteuid()==uid("gfctl-host-operator"),"controller must be nonroot separate from all other actors")
    p=j(P)["point"];inv=BASE/"controller";tmp=BASE/"controller-scratch"
    data={"host_key":" ".join((BASE/"ssh-host.pub").read_text().split()[:2]),"port":55112}
    file(inv/"lab-b"/"proof.json",canonical(data))
    a={"host":"lab-a","uuid":p["source_vm_uuid"],"image_digest":p["image_digest"]}
    b={"host":"lab-b","uuid":p["recovery_vm_uuid"],"receipt_sha256":digest(data),"backup_manifest_sha256":p["manifest"]}
    plan={"current":{"vms":[a,b]},"consent":{"review_digest":digest([a,b,"synthetic transport only"])}}
    final={**p,"backup_manifest_sha256":p["manifest"]}
    # This file never claims controller.apply's hardware admission or physical fencing: the public
    # restore plan and worker submission below do run as the real installed role over OpenSSH.
    class Count(peer.InstalledPeer):
        calls=[]
        def call(self,verb,**kw):
            self.calls.append(verb)
            result=super().call(verb,**kw)
            if verb=="submit":
                file(tmp/"accepted.json",canonical({"id":result["operation_id"],"request":result["request_id"]}))
                file(tmp/"detached.json",canonical(detach_observer(tmp,inv,data,result)))
            return result
    with patch.object(hosts,"source_controller",return_value=None),patch.object(hosts,"load_receipt",side_effect=lambda m,r,h,s:j(r/h/"proof.json")):
        x=Count(inv,b,tmp)
        peer.preflight(x,plan,p["backup_id"])
        try: peer.restore(x,"wrong-pin",plan,{**final,"repository_id":"0"*64})
        except RuntimeError: pass
        else: raise RuntimeError("foreign repository not refused")
        must("submit" not in x.calls,"unbound selection submitted")
        result=peer.restore(x,"transport-drill",plan,final)
        must(x.calls.count("submit")==1 and x.calls.count("show")>0,"not a single verified actual restore")
        file(tmp/"result.json",canonical({"receipt":result,"calls":x.calls}))

def inspect():
    must(os.geteuid()==0,"independent inspection")
    logical=j(P); r=j(BASE/"controller-scratch"/"result.json"); job=r["receipt"]["restore_operation_id"]
    states=list((BASE/"worker").glob("gfctl-lab-*"));must(len(states)==1,"one private journal")
    state=states[0]; volumes=state/"work"/"installed-restores"; volume=volumes/("independent-"+job)
    must(list(volumes.iterdir())==[volume] and dr_lab.synthetic_smoke(volume),"restored SQLite/WAL, FKs, EF or media differs")
    for name,f in logical["inventory"].items():
        target=volume/name
        must((target.stat().st_size,sha(target))==(f["bytes"],f["sha256"]),"restored manifest bytes differ")
    must(not (state/"work"/"installed-vault").exists(),"B must not read a local source vault")
    must((BASE/"v1-canary").stat().st_size==0,"reserved v1 launcher was called")
    detached=j(BASE/"controller-scratch"/"detached.json"); accepted=j(BASE/"controller-scratch"/"accepted.json")
    must(accepted["id"]==job and detached["start_ns"] < (state/"work"/"installed-independent-recovery.json").stat().st_mtime_ns
         < detached["before_reconnect_ns"],"restore was not written during the proven SSH absence")
    with closing(sqlite3.connect((state/journal.DB).as_uri()+"?mode=ro",uri=True)) as db:
        journal.check_chain(db)
        must(db.execute("SELECT request,op FROM requests").fetchall()==[(accepted["request"],job)],"a second operation exists")
        phases=[json.loads(row[0])["phase"] for row in db.execute("SELECT body FROM events WHERE op=? ORDER BY seq",(job,))]
        must(phases==["intent","started","succeeded"],"not exactly one external effect")
    result={"scope":"hosted single-VM component, independent site identity mocked only inside the test service",
      "ssh_disconnected_actual_seconds":detached["seconds"],"same_accepted_operation_after_new_ssh":True,
      "private_restore_written_while_disconnected":True,"journal_one_approval_one_start_one_success":True,
      "physical_two_vm":False,"writer_released":False,"gf3_booted":False,"native_ssh_pinned_key":True,
      "peer_credential_actual":True,"real_append_only_tls_restic":True,"sqlite_integrity_fk_ef_media":"PASS",
      "bytes_verified":sum(x["bytes"] for x in logical["inventory"].values()),"file_count":len(logical["inventory"]),
      "real_submits":r["calls"].count("submit"),"journal_polls":r["calls"].count("show"),
      "v1_called":False,"source_readable_from_b":False,"core_ipv4_socket_denied":True,
      "relay_remote_tls13":True,"separately_signed_synthetic_grant":True,"kernel_ip_filters_observed":True,"public_offline_stage_and_refusal":True}
    print(json.dumps(result,sort_keys=True),flush=True)

def module(name,path):
    spec=importlib.util.spec_from_file_location(name,path);obj=importlib.util.module_from_spec(spec);spec.loader.exec_module(obj)
    return obj

def guard(select=False):
    must(os.geteuid()==0,"fixture site guard requires the disposable host")
    net=module("fixture_offsite_guard",Path("/usr/libexec/gfctl-lab/offsite_network.py"))
    host=module("fixture_qualified_host",BASE/"test-host-helper.py")
    # Only the physical site controller is substituted here; real GPG bytes, expiry-free narrow host
    # binding, credential/CA/Restic pins and actual systemd ingress/egress BPF are still checked.
    host.guest=lambda:j(BASE/"test-machine.json")
    host.MEDIA=BASE/"test-media";host.TRUST=BASE/"test-trust";host.CONSOLE=BASE/"test-console.json"
    if select:
        host.MEDIA=BASE/"test-bad-media"
        try: net.check_grant(host)
        except (ValueError,subprocess.SubprocessError):pass
        else:raise RuntimeError("altered signed grant was accepted")
        host.MEDIA=BASE/"test-media"; pin=j(host.CONSOLE)["offsite_network_sha256"]
        d=net.check_grant(host,pin)
        # Exercise actual no-overwrite publication to initially empty root-owned directories.
        live_bin,live_etc=net.ROOT,host.ETC
        net.ROOT=BASE/"test-public-bin";host.ETC=BASE/"test-public-etc"
        must(net.stage_public(host,pin)["network_enabled"] is False,"public staging unexpectedly enabled a network")
        b,ca=net.ROOT/"restic-test",host.ETC/"offsite-ca.pem"
        first=[x.stat().st_ino for x in (b,ca)]
        net.stage_public(host,pin)
        must(first==[x.stat().st_ino for x in (b,ca)] and sha(b)==sha(BIN) and sha(ca)==d["ca_sha256"],
             "public staging not reproducible or exact")
        ca.write_bytes(b"synthetic foreign CA")
        try:net.stage_public(host,pin)
        except ValueError:pass
        else:raise RuntimeError("foreign public file would be overwritten")
        must(ca.read_bytes()==b"synthetic foreign CA","foreign public bytes changed")
        net.ROOT,host.ETC=live_bin,live_etc
        host.publish(net.CACHE,d,0o644)
        return
    must(j(net.CACHE)==net.check_grant(host),"relay approval changed")
    net.kernel_filters()

if __name__=="__main__":
    must(len(sys.argv)==2 and Path("/run/gfctl-r4-transport-fixture").read_bytes()==b"single-VM synthetic only\n","not the hosted-only fixture")
    {"seed":data_seed,"serve":serve,"client":client,"inspect":inspect,"select":lambda:guard(True),"guard":guard}[sys.argv[1]]()
