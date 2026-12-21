"""Independent, bounded admission to a disposable v1 analogue. No live profile."""
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import time

import observer
from payload import compact,decode,need,sha

TRUST=Path("/etc/gfctl-r4/trust")
ENROLL=Path("/etc/gfctl-r4/disposable-v1.json")
OBS=Path("/etc/gfctl-r4/v1-observations.json")
HOME=Path("/opt/gfctl-v2-tool")
RELEASE=TRUST/"publisher.pem"
WITNESS=TRUST/"observations.pem"
LAB=TRUST/"lab-authority.pem"
UUID=r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"


def verifier():
    return ["/usr/bin/openssl","pkeyutl","-verify","-rawin","-pubin"]


def release(path):
    body=observer.small(path,24*1024**2)
    sig=Path(str(path)+".sig")
    observer.small(sig,4096);observer.small(RELEASE,8192)
    result=subprocess.run([*verifier(),"-inkey",str(RELEASE),"-in",str(path),"-sigfile",str(sig)],
                          stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                          timeout=5,cwd="/",env=observer.SAFEENV)
    need(result.returncode==0 and sha(body)==sha(observer.small(path,24*1024**2)),"publisher signature check failed")
    return body


def enrollment(package_hash):
    need(sys.platform=="linux" and platform.machine()=="x86_64","requires a disposable Ubuntu amd64 VM")
    osrel=observer.small(Path("/usr/lib/os-release"),8192).decode()
    attrs=dict(l.split("=",1) for l in osrel.splitlines() if "=" in l)
    need(attrs.get("ID","").strip('"')=="ubuntu" and attrs.get("VERSION_ID","").strip('"')=="26.04",
         "Ubuntu 26.04 required")
    # Never initiate a network connection. Even an observer refuses a guest
    # with a default route or a shared host filesystem on this narrow profile.
    v=observer.fixed(["/usr/bin/systemd-detect-virt","--vm"])
    need(v in {"oracle","kvm","qemu","vmware","microsoft"},"unqualified virtualization")
    ip=Path("/usr/sbin/ip")
    for args in (["-4","route","show","table","all","default"],["-6","route","show","table","all","default"]):
        need(observer.fixed([str(ip),*args])=="","guest has an external/default route")
    mounts=Path("/proc/self/mountinfo").read_bytes()
    need(len(mounts)<=1024**2 and not re.search(rb" - (?:vboxsf|9p|virtiofs|nfs4?|cifs|fuse\.sshfs) ",mounts),
         "guest shares or unknown mount inventory")
    uuid=Path("/sys/class/dmi/id/product_uuid").read_text(encoding="ascii").strip().lower()
    need(re.fullmatch(UUID,uuid),"invalid VM UUID")
    keys=[observer.public_id(p) for p in (RELEASE,WITNESS,LAB)]
    need(len(set(keys))==3,"publisher, evidence and LAB admission keys must differ")
    observer.signature(ENROLL,Path(str(ENROLL)+".sig"),LAB)
    d=decode(observer.small(ENROLL,16384))
    need(type(d) is dict and set(d)=={"format","kind","target","host","run","dmi_uuid","machine",
         "package_sha256","independent_console","internal_only","synthetic_nonempty","no_shared_folders",
         "purpose","not_after","production"} and d["format"]==1 and d["kind"]=="gfctl-r4-disposable-enrollment"
         and d["target"]=="v1-analogue" and d["purpose"]=="place-tool-only" and d["host"] in {"lab-a","lab-b"}
         and d["dmi_uuid"]==uuid and d["machine"]==observer.machine()["machine"] and d["package_sha256"]==package_hash
         and re.fullmatch(r"[a-f0-9]{32}",d["run"]) and d["production"] is False
         and all(d[a] is True for a in ("independent_console","internal_only","synthetic_nonempty","no_shared_folders"))
         and type(d["not_after"]) is int and int(time.time())<d["not_after"],
         "no independent admission for this disposable VM and exact package")
    return {"machine":d["machine"],"vm_uuid":uuid,"run":d["run"],"host":d["host"],
            "enrollment":sha(compact(d)),"not_after":d["not_after"],"authorities":keys}


def inspect_v1(package_hash):
    enrolled=enrollment(package_hash)
    facts=observer.inventory()
    observer.check_baseline(facts)
    # Unlike a passive observer, tool placement requires an actual independently
    # signed read-only v1 snapshot and no installed worker capable of mutations.
    observer.TRUST=TRUST
    # observer.witness uses the independent observations.pem, not the package key.
    now=int(time.time())
    observed=observer.witness(facts,OBS,now)
    observed["issued"]=decode(observer.small(OBS,16384))["issued"]
    for unit in ("gfctl-lab.service","gfctl-lab.socket","gfctl-lab-release.socket"):
        q=subprocess.run(["/usr/bin/systemctl","show",unit,"-p","LoadState","-p","ActiveState","--no-pager"],
                         cwd="/",env=observer.SAFEENV,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL,timeout=5)
        fields=dict(line.split("=",1) for line in q.stdout.decode("ascii").splitlines() if "=" in line)
        need(q.returncode in (0,4) and fields.get("LoadState") in {"loaded","masked","not-found"}
             and fields.get("ActiveState")=="inactive","an existing management worker/socket is active or unknown")
    fields=observer.fixed([*observer.DOCKER,"container","inspect","--format",
                          "{{.HostConfig.RestartPolicy.Name}}","gf3-gf3-app-1","gf3-nginx-1"])
    need(fields.splitlines()==["unless-stopped","unless-stopped"],"unexpected v1 restart policy")
    return {"vm":enrolled,"v1":facts,"witness":observed,"restart_policies":fields.splitlines()}
