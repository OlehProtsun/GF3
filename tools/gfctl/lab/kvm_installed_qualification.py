#!/usr/bin/env python3
"""Real QEMU-only baseline install and disconnected operation qualification. No production endpoint or credentials.
Call after mounting the separately published ISO in the living machine and importing the exact signed OCI.
Each stage is explicit; unexpected or partial effects are not rerun or marked successful.
"""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
import kvm_enrollment as m

HOST,need=m.HOST,m.need
EXPECTED_ACTION="bootstrap"
EXPECTED_USER="gfctl-lab"


def original(a):
    s=m.owned(a.state)
    proof=m.readj(a.qmp_proof);id_=m.readj(s/"identity.json");facts=m.readj(a.guest_facts)
    net=m.observed(proof,facts,id_)
    observed=m.readj(s/"media-receipt.json")
    need(observed["status"]=="MEDIA_CHECKED" and observed["vm_uuid"]==proof["vm_uuid"] and observed["boot_id"]==proof["boot_id"]
         and observed["iso_sha256"]==m.digest(s/"installed.iso"),"approved media or boot has changed")
    # The independent hypervisor has now inserted this exact assembled ISO. All other disks must be unchanged.
    proof={**proof,"disks":{**proof["disks"],str(s/"installed.iso"):True}}
    m.live_qmp(proof,net)
    c=m.readj(s/"console.json")
    need(c["uuid"]==proof["vm_uuid"] and c["operator_keys"]==id_["operator_keys"]
         and c["volume_id"]==facts["volume_id"] and c["run"]==id_["run"]
         and c["signer"]==id_["signer"],"incorrect authority or guest post-media-change")
    return s,proof,facts,c,observed


def skey(path):
    need(path.resolve()==path and path.is_relative_to(Path("/home/runner/work/_temp")) and stat.S_ISREG(path.lstat().st_mode)
         and path.stat().st_nlink==1 and path.stat().st_uid==os.getuid() and stat.S_IMODE(path.stat().st_mode)==0o600,
         "only privately held single-use runner SSH identity")
    return path


def ssh(proof,s,role,command,*,stdin=None,timeout=60):
    # A new ssh binary process, TCP connection and authentication per invocation. No agent, proxy, shell rc or forwarding.
    need(role in ("gfctl-lab","gfctl-operator","gfctl-viewer","gfctl-backup-operator"),"unsupported account")
    key=skey((Path(proof["qmp_path"]).parent/"id_ssh") if role==EXPECTED_USER else s/"operators"/role)
    known=s/"fixed-known-hosts"
    expected=f'[127.0.0.1]:{proof["port"]} {proof["host_key"]}\n'.encode()
    if not known.exists():m.put(known,expected)
    need(known.read_bytes()==expected,"host key changed")
    opt=["-F","/dev/null","-T","-o","ControlMaster=no","-o","ControlPath=none","-o","ControlPersist=no",
         "-o","StrictHostKeyChecking=yes","-o","IdentitiesOnly=yes","-o","IdentityAgent=none",
         "-o","ClearAllForwardings=yes","-o","ForwardAgent=no","-o","BatchMode=yes","-o","ProxyCommand=none",
         "-o","GlobalKnownHostsFile=/dev/null","-o","UserKnownHostsFile="+str(known),"-o","HostKeyAlgorithms=ssh-ed25519",
         "-o","LogLevel=ERROR","-o","ConnectTimeout=5","-i",str(key),"-p",str(proof["port"])]
    result=subprocess.run(["/usr/bin/ssh",*opt,role+"@127.0.0.1",command],input=stdin,stdin=None if stdin is not None else subprocess.DEVNULL,
                          stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=m.ENV,timeout=timeout)
    if result.returncode:
        # Only the local, fixed sentinel identifies failure, never dump data/passwords/keys.
        tag=re.findall(rb"^GFCTL_ENROLL_[A-Z_]{1,48}(?::[0-9]{1,3})?$",result.stderr,re.MULTILINE)
        source=[int(v) for v in re.findall(rb'File "<stdin>", line ([0-9]{1,4})',result.stderr)]
        classes=re.findall(rb"^(FileNotFoundError|PermissionError|OSError|ValueError|KeyError|IndexError|TimeoutError|subprocess[.]CalledProcessError|subprocess[.]TimeoutExpired):",result.stderr,re.MULTILINE)
        hint=tag[-1].decode() if tag else "no verified terminal receipt"
        if source:hint+=" at fixed guest script lines "+",".join(str(v) for v in source[-3:])
        if classes:hint+=" ("+classes[-1].decode()+")"
        raise ValueError(f"{role} fixed lab request failed (rc={result.returncode}): "+hint)
    need(len(result.stdout)<=65536,"unbounded guest response")
    return result.stdout


# This trusted helper and public pins travel through independent administrative SSH, not through the candidate media.
ENROLL=r"""
import base64,hashlib,json,os,platform,stat,subprocess,time
from pathlib import Path
def ok(v,tag):
    if not v:raise SystemExit("GFCTL_ENROLL_"+tag)
def call(*args,check=True):
    return subprocess.run(args,capture_output=True,check=check,timeout=120,stdin=subprocess.DEVNULL,
                          env={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C","HOME":"/nonexistent","DOCKER_CONFIG":"/nonexistent"})
def sha(p):
    with p.open("rb") as f: return hashlib.file_digest(f,"sha256").hexdigest()
def save(p,b,mode):
    with p.open("xb") as f:
        f.write(b);os.fchmod(f.fileno(),mode);f.flush();os.fsync(f.fileno())
env=json.loads(base64.b64decode(ENVELOPE));c=env["console"];f=env["facts"]
os.umask(0o077)
ok(os.geteuid()==0 and platform.machine()=="x86_64" and platform.freedesktop_os_release().get("VERSION_ID")=="26.04" and
   call("/usr/bin/systemd-detect-virt","--vm").stdout.strip() in (b"kvm",b"qemu"),"NOT_NATIVE")
ok(Path("/etc/gf3-qemu-attached").read_text().strip()==c["uuid"]==Path("/sys/class/dmi/id/product_uuid").read_text().strip().lower() and
   Path("/proc/sys/kernel/random/boot_id").read_text().strip()==f["boot_id"] and Path("/etc/machine-id").read_text().strip()==f["machine_id"],"WRONG_GUEST")
ok(not any(os.path.lexists(p) for p in ("/opt/gf","/etc/gfctl-v2","/etc/gfctl-disposable.json","/etc/gfctl-lab-trust",
                                         "/usr/local/bin/gfctl","/var/lib/gfctl-lab")),"EXISTING_INSTALL")
for af in ("-4","-6"):
    ok(not any(x.get("dst")=="default" for x in json.loads(call("/usr/sbin/ip","-j",af,"route","show","table","all").stdout)),"GUEST_ROUTED")
mounts=Path("/proc/self/mountinfo").read_text().splitlines()
ok(not any(x.split(" - ",1)[1].split()[0] in {"cifs","nfs","nfs4","virtiofs","9p","vboxsf","fuse.sshfs"} for x in mounts),"SHARED_MOUNT")
src=Path("/mnt/gfctl-offline")
if not src.exists():src.mkdir(mode=0o755)
st=src.lstat()
ok(stat.S_ISDIR(st.st_mode) and st.st_uid==0 and not st.st_mode&0o022 and not src.is_symlink(),"MEDIA_DESTINATION")
if not any(x.split()[4]==str(src) for x in mounts):
    ok(not any(src.iterdir()),"NONEMPTY_MEDIA_DESTINATION")
    label=Path("/dev/disk/by-label/GF3CTL")
    for _ in range(50):
        if label.exists() and stat.S_ISBLK(label.stat().st_mode):break
        time.sleep(.2)
    else: raise SystemExit("GFCTL_ENROLL_MEDIA_LABEL_NOT_READY")
    z=call("/usr/bin/mount","-t","iso9660","-o","ro,nodev,nosuid,noexec",str(label),str(src),check=False)
    if z.returncode:raise SystemExit("GFCTL_ENROLL_MEDIA_MOUNT_FAILED:"+str(z.returncode))
rows=[x for x in Path("/proc/self/mountinfo").read_text().splitlines() if x.split()[4]==str(src)]
ok(len(rows)==1 and rows[0].split(" - ",1)[1].split()[0]=="iso9660" and "ro" in rows[0].split()[5].split(","),"MEDIA_READ_ONLY")
ok(sha(src/"installed-manifest.json")==env["manifest_sha256"],"MEDIA_PIN")
primary=Path("/var/lib/gfctl-lab-data")/c["run"]/"primary"
db=primary/"SQLite.db"
ok((primary.stat().st_dev,primary.stat().st_ino,db.stat().st_dev,db.stat().st_ino)==
   tuple(f[k] for k in ("volume_device","volume_inode","db_device","db_inode")) and sha(db)==f["database_sha256"]
   and (primary/".gfctl-volume-id").read_text()==c["volume_id"][4:]+"\n","VOLUME_CHANGED")
call("/usr/bin/systemctl","is-active","--quiet","docker.service")
docker=["/usr/bin/docker","--host","unix:///run/docker.sock"]
ok(not call(*docker,"ps","--all","--quiet").stdout.strip(),"EXISTING_WRITER")
pin="localhost:5000/gfctl-disposable@"+c["image_digest"]
z=call(*docker,"image","inspect",pin,check=False)
ok(z.returncode==0,"EXACT_OCI_NOT_IMPORTED")
info=json.loads(z.stdout)
ok(len(info)==1 and pin in info[0].get("RepoDigests",[]) and info[0].get("Os")=="linux" and info[0].get("Architecture")=="amd64","RUNTIME_IMAGE")
trust=Path("/etc/gfctl-lab-trust");trust.mkdir(mode=0o755);trust.chmod(0o755)
ring=base64.b64decode(env["public_ring"]);ok(hashlib.sha256(ring).hexdigest()==env["public_ring_sha256"],"PUBLIC_RING")
save(trust/"publisher.gpg",ring,0o444)
z=call("/usr/bin/gpgv","--homedir",str(trust),"--keyring",str(trust/"publisher.gpg"),"--status-fd","1",
       str(src/"installed-manifest.json.sig"),str(src/"installed-manifest.json"),check=False)
good=[l.split() for l in z.stdout.decode().splitlines() if l.startswith("[GNUPG:] VALIDSIG ")]
ok(z.returncode==0 and len(good)==1 and c["signer"] in (good[0][2],good[0][-1]),"SIGNER")
if c.get("r4_release_lane")=="isolated-qualification@1":
    rings=env.get("release_rings")
    ok(type(rings) is dict and set(rings)=={"r4-source.gpg","r4-consumer.gpg"} and len({c["signer"],c["r4_lab_source_signer"],c["r4_lab_consumer_signer"]})==3,"SLOT_RINGS")
    for n in ("r4-source.gpg","r4-consumer.gpg"):
        v=rings[n];raw=base64.b64decode(v["data"],validate=True)
        ok(0<len(raw)<=65536 and hashlib.sha256(raw).hexdigest()==v["sha256"],"SLOT_RING_PIN")
        save(trust/n,raw,0o444)
else:ok("release_rings" not in env,"UNEXPECTED_SLOTS")
save(Path("/etc/gfctl-disposable.json"),(json.dumps(c,sort_keys=True,separators=(",",":"))+"\n").encode(),0o444)
print(json.dumps({"enrolled":True,"vm_uuid":c["uuid"],"boot_id":f["boot_id"],"volume_id":c["volume_id"],"manifest_sha256":env["manifest_sha256"]}))
"""


def eligible(plan,c,receipt):
    need(plan["action"]==EXPECTED_ACTION and plan["target"]["destination"]=="lab-a" and plan["target"]["scenario"]=="new"
         and plan["target"]["controller"]["mode"]=="installed-disposable" and plan["policy"]["apply_blocks"]==[] and
         plan["current"]["vms"][0]["uuid"]==c["uuid"] and plan["current"]["vms"][0]["volume_id"]==c["volume_id"] and
         plan["current"]["vms"][0]["image_digest"]==receipt["oci_platform_digest"] and
         plan["current"]["vms"][0]["run"]==c["run"] and len(plan["current"]["vms"])==1,"public CLI refuses unbound first-writer request")
    from gfctl.cli.host_flow import review_digest
    need(review_digest(plan)==plan["consent"]["review_digest"],"review digest differs")


def bootstrap(a):
    s,q,f,c,r=original(a)
    once=s/"bootstrap-started.json"
    need(not once.exists(),"Do not replay an incomplete first install")
    inv=s/"inventory/lab-a"
    key=skey(Path(q["qmp_path"]).parent/"id_ssh");shutil.copyfile(key,inv/"id_gfctl_lab");(inv/"id_gfctl_lab").chmod(0o600)
    env={"console":c,"facts":f,"manifest_sha256":r["manifest_sha256"],"public_ring":base64.b64encode((s/"publisher.gpg").read_bytes()).decode(),
         "public_ring_sha256":m.digest(s/"publisher.gpg")}
    if c.get("r4_release_lane")=="isolated-qualification@1":
        env["release_rings"]={}
        for visible,source in (("r4-source.gpg","source-issuer.gpg"),("r4-consumer.gpg","r4-consumer.gpg")):
            ring=s/source
            raw=ring.read_bytes();need(0<len(raw)<=65536,"unbounded public release ring")
            env["release_rings"][visible]={"data":base64.b64encode(raw).decode(),"sha256":m.digest(ring)}
    need(m.cmd("git","rev-parse","HEAD").decode().strip()==r["tool_sha"],"different controller source")
    m.put(once,m.raw({"phase":"enroll-and-install-possibly-dispatched","run":c["run"]}))
    stage=ssh(q,s,EXPECTED_USER,"sudo -n /usr/bin/python3 -IB -",stdin=("ENVELOPE="+repr(base64.b64encode(m.raw(env)).decode())+"\n"+ENROLL).encode())
    seen=json.loads(stage);need(seen["enrolled"] is True and seen["boot_id"]==f["boot_id"] and seen["manifest_sha256"]==r["manifest_sha256"],"missing independent enrollment")
    # Isolated Python entry point with the *exact existing* public command and stock Ansible controller.
    if "release_rings" in env:
        need(m.HOST.match(q["vm_uuid"],m.HOST.UUID) and m.HOST.match(f["boot_id"],m.HOST.UUID),"bad fresh guest or boot identity")
        cmd="sudo -n /usr/bin/python3 -IB - "+q["vm_uuid"]+" "+f["boot_id"]
        code=m.cmd("git","show",r["tool_sha"]+":tools/gfctl/lab/kvm_stage_stock_slots.py")
        imported=json.loads(ssh(q,s,EXPECTED_USER,cmd,stdin=code,timeout=1400))
        need(imported["format"]=="gfctl-native-imported-five/1" and imported["boot_id"]==f["boot_id"] and imported["vm_uuid"]==q["vm_uuid"]
             and imported["container_count"]==0 and set(x["release"] for x in imported["slots"])==set(c["r4_qualification_receipts"]),
             "no native preinstall image proof")
        m.put(s/"native-slots.json",m.raw(imported))
    cli=["/usr/bin/python3","-IB","-c","import sys;sys.path.insert(0,"+repr(str(m.HERE.parent))+");from gfctl.cli import main;raise SystemExit(main())",
         "--json","bootstrap","--host","lab-a","--scenario","new","--controller-dir",str(s/"inventory")]
    def run(argv,inp=None,timeout=120):
        res=subprocess.run(argv,env=m.ENV,input=inp,stdin=None if inp is not None else subprocess.DEVNULL,timeout=timeout,
                           capture_output=True,cwd=m.REPO)
        need(len(res.stdout)<=65536,"oversize CLI response")
        doc=json.loads(res.stdout)
        if res.returncode:
            # The stock CLI contains public fixed error labels, not raw Ansible stdout/host details.
            raise ValueError("fixed public bootstrap returned "+str(res.returncode)+": "+str(doc.get("error","missing result"))[:240])
        return doc
    plan=run(cli);eligible(plan,c,r);m.put(s/"bootstrap-plan.json",m.raw(plan))
    rid="first-"+c["run"]
    applied=run([*cli,"--apply","--request-id",rid,"--confirm",plan["consent"]["review_digest"]],m.raw(plan),timeout=1900)
    need(applied.get("status")=="installed" and applied.get("private_healthy") is True and applied.get("proxy_healthy") is True and
         applied.get("run_id")==c["run"] and applied.get("volume_id")==c["volume_id"] and applied.get("image_digest")==r["oci_platform_digest"] and
         applied.get("approved_plan_sha256")==plan["consent"]["review_digest"] and re.fullmatch(r"[a-f0-9]{64}",applied.get("container_id","")),
         "no real stock terminal first-writer result")
    attached=run([*cli,"--request-id",rid])
    need(attached["state"]=="VERIFIED_COMPLETED" and attached["request_id"]==rid and attached["receipt"]=={k:v for k,v in applied.items() if k not in ("schema_version","timestamp")}
         and attached["locked_hosts"]==[],"read-only bootstrap reattachment differs from terminal receipt")
    m.put(s/"bootstrap-terminal.json",m.raw(applied))
    return {"scope":"first-writer installed in synthetic guest; no reboot or release operation asserted",
            "status":"INSTALLED_PRIVATE_BASELINE","vm_uuid":q["vm_uuid"],"boot_id":f["boot_id"],
            "tool_sha":r["tool_sha"],"app_sha":r["app_sha"],"manifest_sha256":r["manifest_sha256"],"receipt":applied}


def conn(line):
    need(line[:5]=="CONN ","missing authenticated session tuple")
    t=line[5:].split();need(len(t)==4 and t[0:3:2]==["192.0.2.2","192.0.2.15"] and t[3]=="22" and t[1].isdigit(),"unexpected guest connection")
    return t


def watch(a):
    s,q,_,c,r=original(a)
    installed=m.readj(s/"bootstrap-terminal.json");need(installed.get("status")=="installed" and installed["run_id"]==c["run"],
                                                        "stock installer evidence missing")
    rid="disconnect-"+c["run"];run=c["run"]
    need(re.fullmatch(r"[a-f0-9]{32}",run),"synthetic run required")
    # Delay is on the independent OUTER CONTROLLER after the actual sending ssh process has exited.
    def step(stage):
        command="printf 'CONN %s\\n' \"$SSH_CONNECTION\"; exec /opt/gfctl-lab/verified/bin/python -IB /mnt/gfctl-offline/qualify_installed_watch.py "+stage+" --request-id "+rid+" --expected-disposable-run "+run
        lines=ssh(q,s,"gfctl-operator",command,timeout=210).decode().splitlines()
        need(len(lines)==2,"unexpected operation response")
        return conn(lines[0]),json.loads(lines[1])
    once=s/"watch-started.json";m.put(once,m.raw({"run":run,"request_id":rid}))
    cc1,accepted=step("send");need(accepted["request_id"]==rid and accepted.get("operation_id"),"durable intent not accepted")
    t=time.monotonic();time.sleep(127)
    cc2,terminal=step("verify");span=time.monotonic()-t
    need(cc1!=cc2 and span>=125 and terminal["request_id"]==rid and terminal["operation_id"]==accepted["operation_id"] and
         terminal["boot_id"]==q["boot_id"] and terminal["terminal"]=="succeeded" and terminal["sample_count"]==26 and
         terminal["actual_observation_span_seconds"]>120,"not a completed independently reattached operation")
    out={"status":"INSTALLED_SSH_DISCONNECT_PROVEN","run":run,"vm_uuid":q["vm_uuid"],"tool_sha":r["tool_sha"],
         "actual_ssh_processes":2,"separate_tcp_sessions":True,"disconnected_before_wait_seconds":127,
         "elapsed_after_disconnect_seconds":round(span,3),"stock_evidence":terminal}
    m.put(s/"watch-terminal.json",m.raw(out));return out


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("stage",choices=("bootstrap-fresh-a","watch-over-two-ssh"))
    for v in ("state","qmp-proof","guest-facts"):p.add_argument("--"+v,required=True,type=Path)
    args=p.parse_args();os.umask(0o077);print(json.dumps((bootstrap if args.stage=="bootstrap-fresh-a" else watch)(args),sort_keys=True))
