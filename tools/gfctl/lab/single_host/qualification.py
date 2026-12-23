#!/usr/bin/env python3
"""LAB-only signed admission outside stock placement. Never authorizes v1 mutations."""
import argparse
import base64
import contextlib
import fcntl
import hashlib
import importlib
import io
import json
import os
import platform
import re
import stat
import subprocess
import sys
import time
import zipimport
from pathlib import Path
from types import SimpleNamespace

SCOPE="single-host-v1-qualification"
SOURCE="3118387c43ea69e5d39e3c5beee9bbd81329d0a4"
BUNDLE="1604178ad6c3fa018ab0acf897a67d64fa3a1024620969c565c0b5ed0bea7e83"
BUNDLE_BYTES=2995851
# One shared exact immutable product Control pin for both read-only dashboard and owner media.
CONTROL_SHA="62d499bd21ff8c757f7979ddf54b08fd1de55a7351c080b22d6e7cc2a1b552da"
MEDIA=Path("/run/gfctl-v1-fixture")
FIRST=Path("/run/gf3-evening-media")
SELF=MEDIA/"qualification/qualification.py"
KEYS=MEDIA/"qualification/keys"
ROOT=Path("/etc/gfctl-v2-v1-qualification-lab")
TRUST=ROOT/"stock-trust"
SLOT=Path("/opt/gfctl-v2-v1-qualification-lab")
MARKER=Path("/etc/gfctl-r4/disposable-v1.json")
FORBIDDEN=tuple(Path(p) for p in ("/opt/gfctl-v2-live-tool","/etc/gfctl-v2-live-placement","/var/lib/gfctl-v2-live-placement"))
ENV={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C","HOME":"/nonexistent","OPENSSL_CONF":"/dev/null"}
H32=r"[a-f0-9]{32}";H64=r"[a-f0-9]{64}"
UUID=r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"
ED_DER=bytes.fromhex("302a300506032b6570032100")


def need(ok,reason):
    if not ok:raise ValueError(reason)


def match(rx,s):return type(s) is str and re.fullmatch(rx,s) is not None

def shape(d,fields):return type(d) is dict and set(d)==set(fields.split())
def sha(raw):return hashlib.sha256(raw).hexdigest()
def canon(d):return json.dumps(d,ensure_ascii=True,sort_keys=True,separators=(",",":"),allow_nan=False).encode("ascii")


def record(raw):
    def pairs(xs):
        d=dict(xs);need(len(d)==len(xs),"duplicate-lab-field");return d
    decoded=json.loads(raw,object_pairs_hook=pairs)
    need(type(decoded) is dict and raw==canon(decoded),"noncanonical-lab-authority")
    return decoded


def read(path,maximum):
    # Fixed root-owned input only; defend against symlink and mutable ancestor substitution.
    for par in path.parents:
        p=par.lstat();need(stat.S_ISDIR(p.st_mode) and p.st_uid==0 and not p.st_mode&0o022,"untrusted-lab-parent")
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK),"rb") as f:
        a=os.fstat(f.fileno())
        need(stat.S_ISREG(a.st_mode) and a.st_uid==0 and not a.st_mode&0o022 and a.st_nlink==1 and
            0<a.st_size<=maximum and os.path.samestat(path.lstat(),a) and
            not {"system.posix_acl_access","system.posix_acl_default"}.intersection(os.listxattr(f.fileno())),"untrusted-lab-input")
        raw=f.read(maximum+1);b=os.fstat(f.fileno())
        need(len(raw)==a.st_size==b.st_size and a.st_ctime_ns==b.st_ctime_ns and os.path.samestat(b,path.lstat()),"changed-lab-input")
        return raw


@contextlib.contextmanager
def sealed(*values):
    names=("F_ADD_SEALS","F_GET_SEALS","F_SEAL_WRITE","F_SEAL_GROW","F_SEAL_SHRINK","F_SEAL_SEAL")
    need(hasattr(os,"memfd_create") and all(hasattr(fcntl,k) for k in names),"native-lab-sealing-unavailable")
    flags=sum(getattr(fcntl,k) for k in names[2:]);fds=[]
    try:
        for raw in values:
            fd=os.memfd_create("gfctl-v1-qualification",os.MFD_CLOEXEC|os.MFD_ALLOW_SEALING);fds.append(fd)
            need(os.write(fd,raw)==len(raw),"failed-lab-seal-write");os.lseek(fd,0,os.SEEK_SET)
            fcntl.fcntl(fd,fcntl.F_ADD_SEALS,flags)
            need(fcntl.fcntl(fd,fcntl.F_GET_SEALS)&flags==flags,"failed-lab-seal-verify")
        yield fds
    finally:
        for fd in fds:os.close(fd)


def pub_id(pem):
    a,b,c,*rest=pem.split(b"\n")
    need(a==b"-----BEGIN PUBLIC KEY-----" and c==b"-----END PUBLIC KEY-----" and rest==[b""],"wrong-lab-key-format")
    trusted=base64.b64decode(b,validate=True)
    need(len(trusted)==len(ED_DER)+32 and trusted.startswith(ED_DER) and base64.b64encode(trusted)==b,"wrong-lab-key-type")
    return trusted[-32:]


def verify(payload,signature,public):
    need(len(signature)==64,"wrong-lab-signature-size");pub_id(public)
    with sealed(payload,signature,public) as fds:
        raw,sig,key=(f"/proc/self/fd/{i}" for i in fds)
        q=subprocess.run(["/usr/bin/openssl","pkeyutl","-verify","-rawin","-pubin","-inkey",key,"-in",raw,"-sigfile",sig],
           stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,pass_fds=fds,cwd="/",env=ENV,timeout=8)
    need(q.returncode==0,"independent-lab-signature-refused")
    return record(payload)


def bound(witness_raw,witness_sig,attestor,approval_raw,approval_sig,approver,observed,now):
    need(pub_id(attestor)!=pub_id(approver),"nonindependent-lab-authorities")
    need(shape(observed,"vm_uuid hostname machine_sha256 firmware_sha256 boot_sha256 inventory_sha256 runner_sha256"),
         "incomplete-independent-lab-projection")
    w=verify(witness_raw,witness_sig,attestor);a=verify(approval_raw,approval_sig,approver)
    need(shape(w,"kind scope test_issuer_only production_authorized issued expires vm_uuid machine_sha256 firmware_sha256 boot_sha256 hostname "
                 "source_sha bundle_sha256 inventory_sha256 runner_sha256 slot qmp_proof_sha256 serial_host_key_sha256 kvm restricted_network shared_mounts default_routes")
        and w["kind"]=="gfctl-v1-qualification-hypervisor/1" and w["scope"]==SCOPE and w["test_issuer_only"] is True
        and w["production_authorized"] is False and w["kvm"] is True and w["restricted_network"] is True and
        type(w["shared_mounts"]) is type(w["default_routes"]) is int and w["shared_mounts"]==w["default_routes"]==0
        and w["source_sha"]==SOURCE and w["bundle_sha256"]==BUNDLE and w["slot"]==str(SLOT)
        and match(H64,w["qmp_proof_sha256"]) and match(H64,w["serial_host_key_sha256"])
        and match(UUID,w["vm_uuid"]) and match(r"gf3ev-adoption-[a-f0-9]{8}",w["hostname"])
        and all(match(H64,w[k]) for k in ("machine_sha256","firmware_sha256","boot_sha256","inventory_sha256","runner_sha256"))
        and all(w[k]==v for k,v in observed.items()),"foreign-or-unattested-lab-host")
    need(shape(a,"kind scope test_issuer_only production_authorized writer_authorized activation_authorized issued expires "
                 "witness_sha256 verb action request_id placement_expires plan_sha256")
        and a["kind"]=="gfctl-v1-qualification-approval/1" and a["scope"]==SCOPE and a["test_issuer_only"] is True
        and a["production_authorized"] is a["writer_authorized"] is a["activation_authorized"] is False
        and a["witness_sha256"]==sha(witness_raw),"foreign-or-promoted-lab-approval")
    need(type(now) is type(w["issued"]) is type(w["expires"]) is type(a["issued"]) is type(a["expires"]) is int
        and 0<w["issued"]<=a["issued"]<a["expires"]<=w["expires"]<=w["issued"]+120,"invalid-lab-admission-window")
    need(a["issued"]<=now,"lab-admission-not-yet-valid")
    need(now<a["expires"],"expired-lab-admission")
    if a["verb"] in ("facts","status"):
        need(all(a[k] is None for k in ("action","request_id","placement_expires","plan_sha256")),"nonpassive-lab-observation")
    else:
        need(a["verb"] in ("plan","apply") and a["action"] in ("place","withdraw") and match(H32,a["request_id"])
            and a["request_id"]!="0"*32 and type(a["placement_expires"]) is int and now<a["placement_expires"]<=a["expires"]
            and (match(H64,a["plan_sha256"]) if a["verb"]=="apply" else a["plan_sha256"] is None),"unbound-lab-command")
    return w,a


def query(*args):
    return subprocess.check_output(args,stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=ENV,cwd="/",timeout=8).decode("ascii").strip()


def local_binding(kind,value):return sha(f"gfctl-live-placement-{kind}-v1:{value}".encode("ascii"))


def guest():
    need(sys.platform=="linux" and os.geteuid()==0 and os.uname().machine=="x86_64" and
        sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode and Path(__file__)==SELF and
        platform.freedesktop_os_release().get("ID")=="ubuntu" and platform.freedesktop_os_release().get("VERSION_ID")=="26.04"
        and query("/usr/bin/systemd-detect-virt","--vm") in ("kvm","qemu") and not any(os.path.lexists(p) for p in FORBIDDEN),"not-isolated-lab-guest")
    need(os.sysconf("SC_NPROCESSORS_ONLN")==2 and
        3500000<=int(Path("/proc/meminfo").read_text().splitlines()[0].split()[1])<=4250000,"wrong-lab-machine-capacity")
    for fam in ("-4","-6"):
        need(not query("/usr/sbin/ip",fam,"route","show","table","all","default"),"lab-egress-route-present")
    need(not re.search(rb" - (?:vboxsf|9p|virtiofs|nfs4?|cifs|fuse\.sshfs) ",Path("/proc/self/mountinfo").read_bytes()),"lab-host-share-present")
    for p in (MEDIA,FIRST):
        line=query("/usr/bin/findmnt","-n","-T",str(p),"-o","TARGET,FSTYPE,OPTIONS").split()
        need(len(line)==3 and line[:2]==[str(p),"iso9660"] and "ro" in line[2].split(","),"not-fixed-readonly-lab-media")
    vm=Path("/sys/devices/virtual/dmi/id/product_uuid").read_text().strip().lower()
    mid=read(Path("/etc/machine-id"),64).strip().decode("ascii")
    boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    host=query("/usr/bin/hostname")
    need(match(UUID,vm) and match(UUID,boot) and match(H32,mid) and mid!="0"*32 and match(r"gf3ev-adoption-[a-f0-9]{8}",host),"unknown-lab-identity")
    marker=record(read(MARKER,2048))
    need(marker=={"kind":"gfctl-v1-qualification-disposable-marker/1","scope":SCOPE,"vm_uuid":vm,"hostname":host},"missing-exact-disposable-marker")
    return {"vm_uuid":vm,"hostname":host,"machine_sha256":local_binding("machine",mid),"firmware_sha256":local_binding("firmware",vm),
            "boot_sha256":local_binding("boot",boot),"inventory_sha256":sha(read(MEDIA/"inventory.json",16384)),"runner_sha256":sha(read(SELF,65536))}


def admission():
    observed=guest();where=ROOT/"lab-authority"
    keys=[read(KEYS/n,512) for n in ("hypervisor.pem","operator.pem")]
    records=[read(where/(n+s),4096 if not s else 128) for n in ("topology.json","approval.json") for s in ("",".sig")]
    w,a=bound(*records[:2],keys[0],*records[2:],keys[1],observed,int(time.time()))
    return observed,w,a,keys


def run():
    identity,witness,a,lab_keys=admission()
    raw=read(ROOT/"inbox/gfctl-live-r4.pyz",20<<20);sig=read(ROOT/"inbox/gfctl-live-r4.pyz.sig",2048)
    need(len(raw)==BUNDLE_BYTES and sha(raw)==BUNDLE,"different-exact-placement-artifact")
    # Import the exact bound bytes from memory only. Restore sys.path after the process-local exercise.
    with sealed(raw,sig) as (bundle_fd,sig_fd):
        p=f"/proc/self/fd/{bundle_fd}";sys.path.insert(0,p)
        try:
            wire=importlib.import_module("live_wire");policy=importlib.import_module("live_policy");slots=importlib.import_module("live_slots")
            need(all(m.__file__.startswith(p+"/") for m in (wire,policy,slots)),"foreign-qualification-module")
            # This is the real unchanged stock production admission, against the actual LAB VM.
            production_gate=policy.host_facts
            try:production_gate()
            except wire.Refused as e:need(str(e)=="disposable-identity-refused","stock-denied-for-unrelated-reason")
            else:raise ValueError("stock-live-admission-did-not-deny-lab")
            wire.verify(raw,sig,read(TRUST/"release",512),"release")
            bundle=importlib.import_module("live_bundle");m,_=bundle.unpack(raw)
            need(bundle.__file__.startswith(p+"/") and m["source_sha"]==SOURCE,"foreign-signed-placement-source")
            main={"__name__":"_gfctl_lab_bound_stock"};exec(zipimport.zipimporter(p).get_code("__main__"),main)
            # Only process-local host admission and fixed storage/trust path constants differ.
            # Compatibility, approvals, signatures, lock, claim/receipt and atomic slot code are unchanged.
            def lab_host_facts():
                current,again,b,keys=admission()
                need((current,again,b,keys)==(identity,witness,a,lab_keys),"changed-lab-authority-during-operation")
                return {k:current[k] for k in ("machine_sha256","firmware_sha256","boot_sha256")}
            ws=ROOT/"stock-records"
            overrides=((policy,"host_facts",lab_host_facts),(wire,"ROOT",ws),(wire,"TRUST",TRUST),(wire,"HOME",SLOT),
                (policy,"ENROLLMENT",ws/"enrollment.json"),(policy,"OBSERVATION",ws/"observation.json"),
                (policy,"APPROVAL",ws/"approval.json"),(slots,"HOME",SLOT))
            with contextlib.ExitStack() as scoped:
                for module,key,value in overrides:
                    scoped.callback(setattr,module,key,getattr(module,key));setattr(module,key,value)
                main["HOME"]=SLOT;main["TRUST"]=TRUST
                keys,_=wire.authorities(include_observation=True)
                existing={base64.b64decode(k.split()[-1],validate=True)[-32:] for k in keys.values()}
                need(not any(pub_id(k) in existing for k in lab_keys),"stock-and-lab-roles-not-independent")
                args=SimpleNamespace(verb=a["verb"],action=a["action"],request_id=a["request_id"],expires=a["placement_expires"],confirm=a["plan_sha256"])
                fd_env={"GFCTL_LIVE_ARCHIVE_FD":str(bundle_fd),"GFCTL_LIVE_SIGNATURE_FD":str(sig_fd)}
                need(not set(fd_env)&os.environ.keys(),"inherited-placement-descriptors")
                old0=sys.argv[0];sys.argv[0]=p;os.environ.update(fd_env)
                try:
                    with contextlib.redirect_stdout(io.StringIO()) as out:main["run"](args)
                    result=json.loads(out.getvalue())
                finally:
                    for name in fd_env:os.environ.pop(name,None)
                    sys.argv[0]=old0
            # Recheck stable kernel identity and untouched stock guard, but do not replay if an acknowledgement is lost.
            need(guest()==identity and not any(os.path.lexists(x) for x in FORBIDDEN),"lab-postcondition-identity-changed")
            try:production_gate()
            except wire.Refused as e:need(str(e)=="disposable-identity-refused","stock-denial-no-longer-proven")
            else:raise ValueError("stock-live-admission-no-longer-refuses")
            return {"result":"LAB_QUALIFICATION_ONLY","scope":SCOPE,"stock_production_admission":"DENIED_DISPOSABLE_IDENTITY",
                    "stock_result":result,"source_sha":SOURCE,"slot":str(SLOT),"writer_authorized":False,
                    "production_authorized":False,"activation_authorized":False,"native_run_requires_independent_review":True}
        finally:sys.path.remove(p)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False);p.parse_args()
    try:print(canon(run()).decode("ascii"))
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError,ImportError,subprocess.SubprocessError) as fault:
        label=str(fault) if isinstance(fault,ValueError) and match(r"[a-z0-9-]{1,90}",str(fault)) else "unavailable-lab-precondition"
        print(canon({"production_authorized":False,"result":"LAB_QUALIFICATION_BLOCKED","writer_authorized":False,"reason":label}).decode("ascii"))
        raise SystemExit(3)
