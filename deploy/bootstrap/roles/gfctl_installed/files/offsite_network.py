"""Admit an optional laboratory-only TLS relay without granting IP access to the gfctl worker.

Run only by the installed disposable-host role. Mandatory independent gates: read-only signed ISO,
same out-of-band console hash, exact CA/repository/storage/host/installation and effective kernel
IP filtering. No URL/command from a grant, web service setup, production path or secret output.
"""
from __future__ import annotations
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import stat
import subprocess
import sys

ROOT=Path("/usr/libexec/gfctl-lab")
CACHE=Path("/etc/gfctl-v2/offsite-relay-public.json")
POLICY="fixed-testnet-restic-tls13-v1"
BASE_FIELDS=("run_id","host_id","vm_uuid","machine_id","instance","installation_id","volume_id")

def need(ok,message):
    if not ok:raise ValueError(message)

def public(m,c,grant,witness,rawsha):
    bind={k:m[k] for k in BASE_FIELDS}
    need(set(grant)=={"kind","policy","binding","offsite"} and grant["kind"]=="gfctl-offsite-network/1"
         and grant["policy"]==POLICY and grant["binding"]==bind,"network grant is not for this exact installed host")
    need(isinstance(rawsha,str) and re.fullmatch(r"[a-f0-9]{64}",rawsha) and c.get("offsite_network_sha256")==rawsha
        and witness==c.get("offsite")==grant.get("offsite"),"network grant is not independently pinned to storage")
    uid=r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"
    need(isinstance(witness,dict) and set(witness)=={"run_id","host_id","vm_uuid","source_disk_uuid","storage_vm_uuid",
         "storage_disk_uuid","repository_id","ca_sha256","network_id","append_only"} and witness["append_only"] is True
         and m["host_id"] in ("lab-a","lab-b") and all(witness[k]==m[k] for k in ("host_id","vm_uuid","run_id"))
         and witness["network_id"]=="gfctl-final-"+m["run_id"][:8]
         and all(isinstance(witness[k],str) and re.fullmatch(uid,witness[k]) for k in
                 ("vm_uuid","storage_vm_uuid","source_disk_uuid","storage_disk_uuid"))
         and witness["vm_uuid"]!=witness["storage_vm_uuid"] and witness["source_disk_uuid"]!=witness["storage_disk_uuid"]
         and all(isinstance(witness[k],str) and re.fullmatch(r"[a-f0-9]{64}",witness[k]) for k in ("repository_id","ca_sha256")),
         "unrecognized or non-independent storage identity")
    return {"policy":POLICY,"host_id":m["host_id"],"ca_sha256":witness["ca_sha256"],"grant_sha256":rawsha}

def load_host():
    path=ROOT/"installed_host.py"
    for parent in path.parents:
        s=parent.lstat();need(s.st_uid==0 and stat.S_ISDIR(s.st_mode) and not s.st_mode&0o022,"untrusted program directory")
    s=path.lstat();need(s.st_uid==0 and stat.S_ISREG(s.st_mode) and s.st_nlink==1 and not s.st_mode&0o022,"untrusted program")
    spec=importlib.util.spec_from_file_location("gfctl_fixed_disposable_host",path)
    mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);return mod

def grant(h,requested=None):
    m=h.guest();c=h.doc(h.CONSOLE);p=h.MEDIA/"offsite-network.json";sig=h.MEDIA/"offsite-network.json.sig"
    h.trusted(p,bounded=8192);h.trusted(sig,bounded=16384)
    pin=hashlib.sha256(p.read_bytes()).hexdigest()
    need(requested is None or requested==pin,"media grant does not match the reviewed bootstrap")
    verified=h.execute(["/usr/bin/gpgv","--homedir",str(h.TRUST),"--keyring",str(h.TRUST/"publisher.gpg"),
                        "--status-fd","1",str(sig),str(p)])
    h.verified_signature(verified.stdout.decode("ascii"),m["signer"])
    doc=h.doc(p)
    out=public(m,c,doc,doc["offsite"],pin)
    return out,doc["offsite"]

def selected(m,c,w,body,sha):
    """The B ticket must name the same independent A disk and repository as its network grant."""
    from gfctl.adapters.independent_restic import ticket
    need(m["host_id"]=="lab-b" and m["scenario"] in ("disk-loss","planned-move") and
         set(body)=={"kind","binding","network_grant_sha256","selection"} and body["kind"]=="gfctl-offsite-selection/1"
         and body["binding"]=={k:m[k] for k in BASE_FIELDS} and re.fullmatch(r"[a-f0-9]{64}",sha)
         and c.get("offsite_selection_sha256")==sha and re.fullmatch(r"[a-f0-9]{64}",str(body["network_grant_sha256"]))
         and body["network_grant_sha256"]==c.get("offsite_network_sha256") and w==c.get("offsite"),
         "recovery selection is not bound to this separately admitted target and network")
    d=ticket(body["selection"],c,w)
    need(d["source_host"]=="lab-a" and d["source_disk_uuid"]==w["source_disk_uuid"] and d["manifest"]==m["backup_manifest_sha256"]
         and d["release"]==m["release"] and d["image_digest"]==m["image_digest"],"initial recovery selection differs from the enrolled source, backup or release")
    return d

def stage_selection(h,pin):
    m=h.guest();c=h.doc(h.CONSOLE);p=h.MEDIA/"offsite-selection.json";s=h.MEDIA/"offsite-selection.json.sig"
    h.trusted(p,bounded=8192);h.trusted(s,bounded=16384)
    need(hashlib.sha256(p.read_bytes()).hexdigest()==pin and c.get("offsite_selection_sha256")==pin,"reviewed recovery selection changed")
    result=h.execute(["/usr/bin/gpgv","--homedir",str(h.TRUST),"--keyring",str(h.TRUST/"publisher.gpg"),
                      "--status-fd","1",str(s),str(p)])
    h.verified_signature(result.stdout.decode("ascii"),m["signer"])
    # The public network grant is separately authenticated; do not adopt any endpoint or credential from this selection.
    _,w=grant(h,c.get("offsite_network_sha256"));need(h.doc(h.ETC/"offsite-lab.json")==w,"storage grant is not installed")
    d=selected(m,c,w,h.doc(p),pin)
    dest=h.ETC/"offsite-recovery.json"
    if dest.exists() or dest.is_symlink():
        st=h.trusted(dest,bounded=8192)
        need(h.doc(dest)==d and stat.S_IMODE(st.st_mode)==0o644,"refuse to overwrite a different enrolled recovery ticket")
    else:seal_public(h,dest,(json.dumps(d,sort_keys=True,separators=(",",":"))+"\n").encode(),0o644)
    return {"status":"initial-private-recovery-selection-staged","backup_id":d["backup_id"],"restore_started":False,"writer_enabled":False}

def stage_hourly(h,pin):
    from datetime import datetime,timezone
    from gfctl.adapters.hourly_offsite import schedule_policy,legacy_boundary
    m=h.guest();c=h.doc(h.CONSOLE);p=h.MEDIA/"offsite-hourly.json";s=h.MEDIA/"offsite-hourly.json.sig"
    h.trusted(p,bounded=8192);h.trusted(s,bounded=16384)
    body=p.read_bytes()
    need(hashlib.sha256(body).hexdigest()==pin and c.get("offsite_hourly_sha256")==pin,"reviewed hourly policy changed")
    result=h.execute(["/usr/bin/gpgv","--homedir",str(h.TRUST),"--keyring",str(h.TRUST/"publisher.gpg"),
                      "--status-fd","1",str(s),str(p)])
    h.verified_signature(result.stdout.decode("ascii"),m["signer"])
    _,w=grant(h,c.get("offsite_network_sha256"))
    need(h.doc(h.ETC/"offsite-lab.json")==w,"storage grant is not installed")
    policy=schedule_policy(h.doc(p),m,c,w)
    scope=h.MEDIA/"offsite-legacy-scope.json";ss=h.MEDIA/"offsite-legacy-scope.json.sig";pub=h.TRUST/"storage-observer.gpg"
    h.trusted(scope,bounded=8192);h.trusted(ss,bounded=16384);h.trusted(pub,bounded=131072)
    old=scope.read_bytes();observer=c.get("offsite_observer_fingerprint")
    need(hashlib.sha256(old).hexdigest()==policy["legacy_scope_sha256"] and re.fullmatch(r"[A-F0-9]{40,64}",str(observer))
         and observer!=m["signer"] and hashlib.sha256(pub.read_bytes()).hexdigest()==c.get("offsite_observer_key_sha256"),
         "no independent storage observer or pinned legacy credential scope")
    checked=h.execute(["/usr/bin/gpgv","--homedir",str(h.TRUST),"--keyring",str(pub),"--status-fd","1",str(ss),str(scope)])
    h.verified_signature(checked.stdout.decode("ascii"),observer)
    legacy_boundary(h.doc(scope),c,policy["binding"],policy["repository_id"],datetime.now(timezone.utc))
    seal_public(h,h.ETC/"offsite-legacy-scope.json",old,0o644)
    seal_public(h,h.ETC/"offsite-hourly.json",body,0o644)
    return {"status":"hourly-policy-staged","automatic_deletion":False,"timer_started":False}

def already_public(h,dest,source,mode):
    h.trusted(dest.parent,directory=True)
    if not dest.exists() and not dest.is_symlink():return False
    s=h.trusted(dest,bounded=len(source))
    with dest.open("rb") as stream: existing=hashlib.file_digest(stream,"sha256").digest()
    need(stat.S_IMODE(s.st_mode)==mode and s.st_size==len(source) and existing==hashlib.sha256(source).digest(),
         "refuse to overwrite foreign public storage material")
    return True

def seal_public(h,dest,source,mode):
    """No overwrites, secret material or caller paths. Only previously pinned public bytes."""
    import tempfile
    if already_public(h,dest,source,mode):return
    fd,tmp=tempfile.mkstemp(prefix=".offsite-public-",dir=dest.parent)
    try:
        with os.fdopen(fd,"wb") as stream:
            stream.write(source);os.fchmod(stream.fileno(),mode);stream.flush();os.fsync(stream.fileno())
        os.link(tmp,dest,follow_symlinks=False)  # created only while the target remains absent
    finally:
        os.unlink(tmp)
        d=os.open(dest.parent,os.O_DIRECTORY)
        try:os.fsync(d)
        finally:os.close(d)

def stage_public(h,pin):
    out,w=grant(h,pin)
    # Copy no passwords or keys. Their independent, group-scoped delivery is a separate prerequisite.
    src=h.MEDIA/"offsite-restic-linux-amd64";ca=h.MEDIA/"offsite-ca.pem"
    h.trusted(src,bounded=64<<20);h.trusted(ca,bounded=8192)
    raw,cert=src.read_bytes(),ca.read_bytes()
    need(hashlib.sha256(raw).hexdigest()=="01143daba61a1dc8afb0cb3d03ba83e6b118f55b6b146b27473a09efc3df13d6"
         and hashlib.sha256(cert).hexdigest()==out["ca_sha256"],"public storage payload or CA does not match approval")
    # Refuse foreign state before attempting any member of this optional installation.
    witness=h.ETC/"offsite-lab.json"
    if witness.exists() or witness.is_symlink():need(h.doc(witness)==w,"refuse foreign storage registration")
    members=((ROOT/"restic-test",raw,0o555),(h.ETC/"offsite-ca.pem",cert,0o644))
    for member in members:already_public(h,*member)
    for member in members:seal_public(h,*member)
    if not witness.exists():seal_public(h,witness,(json.dumps(w,sort_keys=True,separators=(",",":"))+"\n").encode(),0o644)
    return {"status":"public-storage-material-staged","credentials_created":False,"network_enabled":False}

def check_grant(h,requested=None):
    out,w=grant(h,requested)
    need(h.doc(h.ETC/"offsite-lab.json")==w,"installed registration and signed storage grant disagree")
    ca=h.ETC/"offsite-ca.pem";h.trusted(ca,bounded=8192)
    need(hashlib.sha256(ca.read_bytes()).hexdigest()==out["ca_sha256"],"installed CA differs from the grant")
    import grp
    group=grp.getgrnam("gfctl-runner").gr_gid
    for name in ("offsite-append.secret","offsite-key.secret"):
        st=h.trusted(h.ETC/name,bounded=8192)
        need(st.st_gid==group and stat.S_IMODE(st.st_mode) in (0o440,0o640) and st.st_size>=16,
             "missing private preprovisioned role-scoped credential")
    binary=ROOT/"restic-test";h.trusted(binary,bounded=64<<20)
    with binary.open("rb") as stream: binary_pin=hashlib.file_digest(stream,"sha256").hexdigest()
    need(os.access(binary,os.X_OK) and binary_pin=="01143daba61a1dc8afb0cb3d03ba83e6b118f55b6b146b27473a09efc3df13d6",
         "wrong fixed Restic binary")
    return out

def bpf_types(rows):
    need(isinstance(rows,list) and 0<len(rows)<=128,"unknown cgroup filter inventory")
    names={x.get("attach_type") for x in rows if isinstance(x,dict) and type(x.get("id")) is int and x["id"]>0}
    need(bool(names & {"cgroup_inet_ingress","ingress"}) and bool(names & {"cgroup_inet_egress","egress"}),
         "effective ingress and egress kernel filters not proved")

def kernel_filters():
    raw=Path("/proc/self/cgroup").read_text()
    groups=[l.partition("0::")[2] for l in raw.splitlines() if l.startswith("0::")]
    need(len(groups)==1 and groups[0].startswith("/") and ".." not in Path(groups[0]).parts,"not a unified hosted system cgroup")
    folder=Path("/sys/fs/cgroup")/groups[0][1:]
    need(folder.is_dir() and folder!=Path("/sys/fs/cgroup"),"cannot attest the restrictive unit scope")
    # Use distro bpftool from a fixed system path, never a caller-controlled action or script.
    found=next((x for x in (Path("/usr/sbin/bpftool"),Path("/usr/bin/bpftool")) if x.is_file()),None)
    need(found is not None,"bpftool unavailable; leave offsite disabled")
    p=subprocess.run([str(found),"-j","cgroup","show",str(folder),"effective"],stdin=subprocess.DEVNULL,
       stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,cwd="/",timeout=8,env={"PATH":"/usr/sbin:/usr/bin","LANG":"C"})
    need(p.returncode==0 and 0<len(p.stdout)<1<<18,"cannot inspect attached kernel filters")
    bpf_types(json.loads(p.stdout))

def main(args):
    need(sys.platform=="linux" and os.geteuid()==0,"scoped disposable guest root check only")
    if args==["preflight-bpf"]:
        kernel_filters();return {"cgroup_policy":"effective-ingress-and-egress"}
    h=load_host()
    if len(args)==2 and args[0]=="stage-public" and re.fullmatch(r"[a-f0-9]{64}",args[1]):
        return stage_public(h,args[1])
    if len(args)==2 and args[0]=="stage-hourly" and re.fullmatch(r"[a-f0-9]{64}",args[1]):
        return stage_hourly(h,args[1])
    if len(args)==2 and args[0]=="stage-selection" and re.fullmatch(r"[a-f0-9]{64}",args[1]):
        return stage_selection(h,args[1])
    if len(args)==2 and args[0]=="record" and re.fullmatch(r"[a-f0-9]{64}",args[1]):
        d=check_grant(h,args[1])
        # Do not place the public relay record until a transient unit positively observes the exact
        # named IP policy in the kernel. No change to the existing gfctl service or its network access.
        q=h.execute(["/usr/bin/systemd-run","--quiet","--pipe","--wait","--collect",
             "--property=IPAddressDeny=any","--property=IPAddressAllow=192.0.2.13/32","--",
             "/usr/bin/python3","-I","-B",str(ROOT/"offsite_network.py"),"preflight-bpf"],timeout=20)
        need(json.loads(q.stdout)=={"cgroup_policy":"effective-ingress-and-egress"},"offsite kernel policy not active")
        if CACHE.exists() or CACHE.is_symlink():need(h.doc(CACHE)==d,"previous relay is for a different enrollment")
        else:h.publish(CACHE,d,0o644)
        return {"status":"eligible-private-unix-socket","gfctl_ip_access":False}
    need(args==["armed"],"unknown offsite operation")
    d=check_grant(h);need(h.doc(CACHE)==d,"a current independently approved enrollment is required")
    kernel_filters()  # actual per-connection unit, not only the preflight probe
    return {"status":"allow-fixed-enrolled-relay"}

if __name__=="__main__":
    try: print(json.dumps(main(sys.argv[1:]),sort_keys=True,separators=(",",":")))
    except (AttributeError,KeyError,OSError,RuntimeError,ValueError,TypeError,subprocess.SubprocessError) as e:
        print("Offsite relay refused: "+(str(e) if type(e) is ValueError else type(e).__name__),file=sys.stderr)
        raise SystemExit(3)
