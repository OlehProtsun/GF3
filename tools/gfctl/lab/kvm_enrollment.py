#!/usr/bin/env python3
"""Private publisher for a *single* fresh native R4 LAB guest. No networking, deploy, bootstrap or production mode.
The disposable issuer and operator keys are created only under the GitHub-hosted owner's private temporary directory.
"""
import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sqlite3
import stat
import struct
import subprocess
import sys
import tarfile
import uuid

HERE=Path(__file__).resolve().parent
REPO=HERE.parents[2]
sys.path[:0]=[str(HERE.parent/"pipeline"),str(HERE.parent),str(HERE)]
import inspect_installed_media as media
from gfctl.core.host_inventory import validate_console_proof
from gfctl.core.migrations import schema_stamp

HOST=media.HOST
# The preceding authenticated OCI lane and synthetic-only recipe have these independent identities.
BASE_APP="3da3c9d10177e75ceeb9508dcecfe7fd06049492"
BASE_OCI="3a52204b22c8255d751ef3aaa95ce4a96a032ea957354c90638494632974b283"
GPG_RING="0335c682ab849a0f44baaddb063f93269c80ef2b2afeec88e378f5b8e7bb6015"
PRODUCER="78861604bf317a66eb79c64257e07fe0aae1a974ae44f4bd42c2f5ac1689047f"
ACCOUNTS=("gfctl-operator","gfctl-viewer","gfctl-backup-operator","gfctl-restore-operator")
POLICY=hashlib.sha256(b"#!/bin/sh\nexit 101\n").hexdigest()
ENV={"PATH":"/usr/bin:/bin","LC_ALL":"C","HOME":"/nonexistent","GNUPGHOME":"/nonexistent"}


def need(v, msg):
    if not v: raise ValueError(msg)


def cmd(*args, timeout=100, env=None):
    return subprocess.run(list(map(str,args)),check=True,stdin=subprocess.DEVNULL,timeout=timeout,
                          cwd=REPO,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env or ENV).stdout


def readj(p):
    z=json.loads(p.read_bytes(),object_pairs_hook=HOST.pairs)
    need(type(z) is dict,"JSON object needed")
    return z


def raw(j): return (json.dumps(j,sort_keys=True,separators=(",",":"),allow_nan=False)+"\n").encode()


def put(p,b):
    with p.open("xb") as f:
        f.write(b); f.flush();os.fsync(f.fileno())


def digest(path):
    with path.open("rb") as f: return hashlib.file_digest(f,"sha256").hexdigest()


def keytool(state,*args):
    return cmd("/usr/bin/gpg","--no-options","--homedir",state/"gnupg","--batch","--no-tty",
               "--pinentry-mode","loopback","--passphrase","",*args)


def owned(state,*,new=False):
    top=Path("/home/runner/work/_temp")
    need(sys.platform=="linux" and os.geteuid()!=0 and not Path("/opt/gf").exists() and
         os.environ.get("GITHUB_REPOSITORY")=="OlehProtsun/GF3" and os.environ.get("GITHUB_ACTIONS")=="true" and
         os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and os.environ.get("GITHUB_REF","").startswith("refs/heads/codex/gf3-r4-lab-") and
         Path(os.environ.get("RUNNER_TEMP","/"))==top,"only nonroot owner's ephemeral GitHub-hosted test branch")
    need(state.is_absolute() and state.parent==top and re.fullmatch(r"gf3-r4-issuer-[a-z0-9-]{1,48}",state.name) and
         state.parent.resolve()==state.parent,"unmanaged issuer directory")
    if new: state.mkdir(mode=0o700)
    st=state.lstat()
    need(stat.S_ISDIR(st.st_mode) and not st.st_mode & 0o077 and st.st_uid==os.getuid(),"private state required")
    return state


def init(s):
    (s/"gnupg").mkdir(mode=0o700)
    (s/"operators").mkdir(mode=0o700)
    run=secrets.token_hex(16)
    keytool(s,"--quick-generate-key","GF3 disposable "+run+" <r4@lab.invalid>","ed25519","sign","1d")
    fprs=[l.split(":")[9] for l in keytool(s,"--with-colons","--list-secret-keys").decode().splitlines() if l.startswith("fpr:")]
    need(len(fprs)==1 and HOST.match(fprs[0],HOST.FPR),"ambiguous dedicated issuer")
    signer=fprs[0]
    put(s/"publisher.gpg",keytool(s,"--export",signer))
    keys={}
    for user in ACCOUNTS:
        key=s/"operators"/user
        cmd("/usr/bin/ssh-keygen","-q","-t","ed25519","-N","","-C",user,"-f",key)
        keys[user]=" ".join(Path(str(key)+".pub").read_text().split()[:2])
    HOST.operator_keys({"operator_keys":keys})
    public={"run":run,"volume_id":"vol-"+secrets.token_hex(16),"installation_id":str(uuid.uuid4()),
            "instance":secrets.token_hex(16),"signer":signer,"operator_keys":keys}
    put(s/"identity.json",raw(public))
    return {"state":"LAB_ISSUER_CREATED","run":run,"public_identity":"identity.json"}


def observed(q,f,ident):
    need(q.get("kind")=="gf3-ephemeral-qemu/1" and q.get("egress_denied") is True and q.get("serial_console") is True and
         q.get("firmware_console_independent") is True and q.get("shared_mounts")==0 and q.get("accel")=="KVM" and
         q.get("guest_address")=="192.0.2.15","no identified external QEMU/console witness")
    p=q.get("port");need(type(p) is int and 49152<=p<=65535,"not an approved high private SSH forward")
    net=f"user,id=g0,restrict=on,ipv6=off,net=192.0.2.0/24,host=192.0.2.2,dhcpstart=192.0.2.15,hostfwd=tcp:127.0.0.1:{p}-192.0.2.15:22"
    need(q.get("host_netdev")==net,"network does not match the one-loopback high-port profile")
    need(f.get("kind")=="gfctl-native-fresh-volume/1" and f.get("v1_disabled") is True and f.get("empty_docker") is True
         and f.get("delivery_sinks")=="loopback-only" and f.get("policy_rc_sha256")==POLICY,"not an exclusive fresh writer disk")
    for k in ("vm_uuid","machine_id","boot_id"):
        need(f.get(k)==q.get(k) and HOST.match(q[k],HOST.ID if k=="machine_id" else HOST.UUID),"independent guest identity disagreement")
    need(f.get("run")==ident["run"] and f.get("volume_id")==ident["volume_id"],"wrong authority for volume")
    return net


def live_qmp(q,net):
    """Check the actual controller socket and QEMU process, not merely a caller-supplied boolean."""
    sock=Path(q["qmp_path"]); temp=Path("/home/runner/work/_temp")
    need(sock.is_relative_to(temp) and sock.resolve()==sock and stat.S_ISSOCK(sock.lstat().st_mode) and
         sock.lstat().st_uid==os.getuid(),"foreign hypervisor socket")
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(8);s.connect(str(sock));pid,uid,_=struct.unpack("3i",s.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
        need(uid==os.getuid(),"hypervisor is not the private runner process")
        proc=Path("/proc")/str(pid)
        need((proc/"exe").resolve().name=="qemu-system-x86_64","not the expected QEMU process")
        av=(proc/"cmdline").read_bytes().decode().rstrip("\0").split("\0")
        def opts(k):return [av[i+1] for i,v in enumerate(av[:-1]) if v==k]
        devices=opts("-device")
        need(opts("-netdev")==[net] and opts("-uuid")==[q["vm_uuid"]] and opts("-monitor")==["none"]
             and len(opts("-serial"))==1 and opts("-serial")[0].startswith("file:"+str(temp)+"/")
             and "-nodefaults" in av and "-no-user-config" in av and
             not set(av).intersection({"-nic","-net","-fsdev","-virtfs","-chardev","-add-fd","-readconfig","-incoming"}) and
             all(x.split(",",1)[0] in {"virtio-scsi-pci","scsi-cd","virtio-net-pci"} for x in devices)
             and sum(x.startswith("virtio-net-pci,") for x in devices)==1,"additional network, share, control or foreign VM")
        with s.makefile("rwb",buffering=0) as stream:
            def recv():
                b=stream.readline(262145);need(0<len(b)<=262144,"overlong/closed QMP response");return json.loads(b)
            need("QMP" in recv(),"no QMP greeting")
            def request(op,ii):
                stream.write(raw({"execute":op,"id":ii}))
                for _ in range(32):
                    reply=recv()
                    if reply.get("id")==ii:
                        need("return" in reply,"hypervisor request denied");return reply["return"]
                raise ValueError("unmatched hypervisor response")
            request("qmp_capabilities",1)
            need(request("query-uuid",2)["UUID"].lower()==q["vm_uuid"] and request("query-kvm",3)["enabled"] is True,
                 "firmware or accelerator differs")
            blocks=request("query-block",4)
            disks={z["inserted"]["file"]:z["inserted"]["ro"] for z in blocks if "inserted" in z}
            need(disks==q.get("disks") and sum(v is False for v in disks.values())==1 and len(disks)>=3 and
                 all(Path(k).is_absolute() and Path(k).is_relative_to(temp) and Path(k).resolve()==Path(k)
                     and Path(k).suffix==(".iso" if v else ".qcow2") for k,v in disks.items()),
                 "wrong backing devices or unsealed input media")


def checked_wheel(s,media_dir,rev):
    need(HOST.match(rev,r"[a-f0-9]{40}") and cmd("git","rev-parse","HEAD").decode().strip()==rev,"pin exact checked-out integration source")
    paths=["tools/gfctl/gfctl","tools/gfctl/pyproject.toml","tools/gfctl/wheel_backend.py",
           "tools/gfctl/requirements-tui.lock","deploy/bootstrap","deploy/security/gf3_guard.py"]
    need(not cmd("git","status","--porcelain","--untracked-files=all","--",*paths),"controller, role, lock or wheel source differs")
    source=s/"wheel-input";source.mkdir()
    archive=cmd("git","archive","--format=tar",rev,"tools/gfctl/gfctl","tools/gfctl/wheel_backend.py","tools/gfctl/pyproject.toml")
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        seen=set()
        for m in tar:
            if m.isdir(): continue
            parts=Path(m.name).parts
            need(m.isfile() and parts[:2]==("tools","gfctl") and ".." not in parts and m.name not in seen and m.size<=8<<20,
                 "unsafe source payload")
            seen.add(m.name);target=source.joinpath(*parts[2:]);target.parent.mkdir(exist_ok=True,parents=True)
            with tar.extractfile(m) as inp:put(target,inp.read())
    spec=importlib.util.spec_from_file_location("exact_gfctl_wheel_builder",source/"wheel_backend.py")
    backend=importlib.util.module_from_spec(spec);spec.loader.exec_module(backend)
    need(backend.build_wheel(str(media_dir))==HOST.WHEEL,"wrong wheel identity")
    HOST.core_wheel(media_dir/HOST.WHEEL)


def build(a):
    s=a.state;ident=readj(s/"identity.json");q=readj(a.qmp_proof);f=readj(a.guest_facts)
    net=observed(q,f,ident);live_qmp(q,net)
    need(a.release==BASE_APP and a.code_archive_sha256==BASE_OCI,"only independently qualified exact R3 baseline input is available")
    need(not (s/"installed.iso").exists() and not (s/"media").exists(),"new one-shot media destination required")
    src=a.oci.parent;fixture=readj(a.fixture)
    need(a.oci.name=="application.oci.tar" and a.fixture==src/"fixture.json" and
         f["fixture_sha256"]==digest(a.fixture) and
         f["gif_sha256"]==fixture.get("original_gif_sha256")==digest(src/"seed/communication-gifs/aabbccddeeff00112233445566778899.gif") and
         f["database_sha256"]==fixture.get("database_sha256")==digest(src/"seed/SQLite.db"),
         "independent synthetic DB or media projection differs")
    need(digest(src/"issuer.gpg")==GPG_RING and digest(src/"producer.json")==PRODUCER,"original signed source provenance changed")
    tr=s/"source-trust";tr.mkdir(mode=0o700)
    b=cmd("/usr/bin/gpgv","--homedir",tr,"--keyring",src/"issuer.gpg","--status-fd","1",
          src/"offhost-oci.json.sig",src/"offhost-oci.json").decode()
    HOST.verified_signature(b,"412EA2E2E81A93751012DDAB7FEA9C42D00820B7")
    binding=readj(src/"offhost-oci.json");producer=readj(src/"producer.json")
    need(binding.get("format")=="gfctl-stock-oci-input/1" and binding.get("scope")=="disposable-lab-only" and
         binding.get("release_eligible") is False and binding.get("release")==producer.get("source_sha")==BASE_APP and
         producer.get("producer_passed") is True and producer.get("clean_runtime_import")=="PENDING separate VM" and
         binding.get("archive_sha256")==producer.get("sha256")==BASE_OCI and binding.get("clean_witness_sha256")==PRODUCER and
         binding.get("image_digest")==producer.get("platform_digest") and binding.get("image_id")==producer.get("config_digest"),
         "source is not the bound, diagnostic-only R3 stock OCI producer")
    with closing(sqlite3.connect((src/"seed/SQLite.db").as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
        schema=schema_stamp(db)
    mdir=s/"media";mdir.mkdir(mode=0o700)
    checked_wheel(s,mdir,a.tool_sha)
    report,wheels=media.wheel_set(a.wheels,media.pins())
    need(report["verified"]==report["required"] and not report["missing"] and not report["invalid"],"incomplete pinned wheel cache")
    for name in sorted(wheels):shutil.copyfile(a.wheels/name,mdir/name)
    cmd("/usr/bin/openssl","req","-new","-newkey","rsa:2048","-nodes","-x509","-sha256","-days","2",
        "-subj","/CN=localhost","-addext","subjectAltName=DNS:localhost,IP:127.0.0.1",
        "-keyout",mdir/"lab-tls.key","-out",mdir/"lab-tls.crt")
    files={p.name:digest(p) for p in mdir.iterdir()}
    # The source media may already be linked to the native pilot ISO staging; verifier takes a fresh ordinary file.
    oci=s/"inspected-application.oci.tar";shutil.copyfile(a.oci,oci)
    need(digest(oci)==BASE_OCI,"wrong independently pinned archive")
    for n,key in ((HOST.OCI_PLATFORM_FILE,"image_digest"),(HOST.OCI_CONFIG_FILE,"image_id")):
        need("sha256:"+digest(src/n)==binding[key],"raw OCI descriptor differs from original signed source")
        shutil.copyfile(src/n,mdir/n)
    m=dict(format=1,host_id="lab-a",run_id=ident["run"],scenario="new",backup_manifest_sha256=None,generation="v2",
           volume_type="preexisting-synthetic",isolation="internal-only-no-shares",release=BASE_APP,
           image_digest=binding["image_digest"],image_id=binding["image_id"],schema_sha256=schema,files=files,
           **{k:ident[k] for k in ("signer","instance","installation_id","volume_id")},
           **{k:f[k] for k in ("vm_uuid","machine_id","volume_device","volume_inode","db_device","db_inode")})
    c={**ident,"kind":"gfctl-disposable-vm","host":"lab-a","uuid":q["vm_uuid"],"block_external_egress":True,
       "independent_console":True,"delivery_sinks":"loopback-only","v1_disabled":True,"image_digest":m["image_digest"],
       "backup_manifest_sha256":None,"qualified_guest":{"distribution":"Ubuntu","version":"26.04","architecture":"amd64","qualification":"candidate-only"}}
    release_bundle=getattr(a,"release_bundle",None)
    if release_bundle is not None:
        import kvm_release_media
        c=kvm_release_media.build(sys.modules[__name__],s,mdir,m,c,release_bundle)
    HOST.validate(m,c);HOST.operator_keys(c)
    put(s/"console.json",raw(c));put(mdir/HOST.MANIFEST,raw(m))
    keytool(s,"--local-user",m["signer"],"--digest-algo","SHA256","--detach-sign","--output",mdir/(HOST.MANIFEST+".sig"),mdir/HOST.MANIFEST)
    pin=digest(mdir/HOST.MANIFEST)
    audit=media.inspect(argparse.Namespace(media=mdir,wheel_cache=None,host="lab-a",release=BASE_APP,manifest_sha256=pin,
                       console=s/"console.json",keyring=s/"publisher.gpg",oci=oci,debs_sha256=None,policy=None,preinstalled_packages=True))
    put(s/"media-preflight.json",raw(audit));need(audit["status"]=="MEDIA_CHECKED","canonical media preflight blocked: "+",".join(audit["blockers"]))
    # These are actual reviewed, materialized and independently hashable inputs to the stock bootstrap.
    with tarfile.open(mdir/"gfctl-wheelhouse.tar","x:",format=tarfile.USTAR_FORMAT) as t:
        for name in sorted([HOST.WHEEL,*wheels]):
            data=(mdir/name).read_bytes();ti=tarfile.TarInfo(name);ti.size=len(data);ti.mode=0o444
            t.addfile(ti,io.BytesIO(data))
    put(mdir/"gfctl-guard.py",cmd("git","show",a.tool_sha+":deploy/security/gf3_guard.py"))
    put(mdir/"qualify_installed_watch.py",cmd("git","show",a.tool_sha+":tools/gfctl/lab/qualify_installed_watch.py"))
    # Rock Ridge must materialize root ownership and preserve 0400 for the disposable TLS key.
    for p in mdir.rglob("*"):
        need(not p.is_symlink() and (p.is_dir() or p.is_file()),"foreign media member")
        p.chmod(0o555 if p.is_dir() else 0o400 if p.name=="lab-tls.key" else 0o444)
    cmd("/usr/bin/genisoimage","-quiet","-R","-J","-uid","0","-gid","0","-dir-mode","0555","-V","GF3CTL","-o",s/"installed.iso",mdir)
    listing=cmd("/usr/bin/isoinfo","-R","-i",s/"installed.iso","-f").decode().splitlines()
    files_by_name={"/"+p.relative_to(mdir).as_posix():p for p in mdir.rglob("*")}
    need(len(listing)==len(files_by_name) and set(listing)==set(files_by_name),"generated ISO directory differs")
    for n,p in files_by_name.items():
        if p.is_dir():continue
        # The independent media readback is streaming, including four complete large OCI archives.
        with subprocess.Popen(["/usr/bin/isoinfo","-R","-i",str(s/"installed.iso"),"-x",n],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                              stdin=subprocess.DEVNULL,cwd=REPO,env=ENV) as reader:
            measured=hashlib.file_digest(reader.stdout,"sha256").hexdigest()
            need(reader.wait(timeout=45)==0 and measured==digest(p),"reread of emitted ISO differs")
    ans=Path("/usr/bin/ansible-playbook");need(a.ansible==ans and ans.resolve()==ans and ans.stat().st_uid==0,"stock controller not installed")
    inventory=s/"inventory/lab-a";inventory.mkdir(mode=0o700,parents=True)
    tz=datetime.now(timezone.utc)
    controller={**c,"port":q["port"],"ssh_user":"gfctl-lab","host_key":q["host_key"],
                "artifacts":[{"name":p.name,"sha256":digest(p)} for p in sorted(mdir.iterdir()) if p.is_file()],"packages":[],
                "controller_sha256":digest(ans),"policy_rc_sha256":f["policy_rc_sha256"],"expires_at":(tz+timedelta(minutes=55)).isoformat()}
    validate_console_proof("lab-a","new",controller)
    live_qmp(q,net) # signing, source decompression and ISO generation must not outlive this exact guest.
    put(inventory/"proof.json",raw(controller))
    out={"status":"MEDIA_CHECKED","scope":"fresh synthetic A; signed per-host sealed release data, not an installed release" if release_bundle is not None else "fresh synthetic A; no release set, clean-consumer attestation or applied installation",
         "tool_sha":a.tool_sha,"app_sha":BASE_APP,"schema_sha256":schema,"oci_platform_digest":m["image_digest"],
         "oci_config_digest":m["image_id"],"manifest_sha256":pin,"iso_sha256":digest(s/"installed.iso"),
         "source_oci_sha256":BASE_OCI,"wheel_sha256":files[HOST.WHEEL],"vm_uuid":q["vm_uuid"],"boot_id":q["boot_id"],
         "verified_iso_members":len(listing),"preinstalled_packages_proved_by_this_helper":False}
    put(s/"media-receipt.json",raw(out));return out


def main():
    parser=argparse.ArgumentParser(description=__doc__);sub=parser.add_subparsers(dest="action",required=True)
    ini=sub.add_parser("init");buildp=sub.add_parser("assemble")
    for p in (ini,buildp): p.add_argument("--state",required=True,type=Path)
    for k in ("qmp-proof","guest-facts","fixture","oci","wheels","ansible"):
        buildp.add_argument("--"+k,required=True,type=Path)
    buildp.add_argument("--release-bundle",type=Path,help="independently verified five-guest public evidence, lab only")
    for k in ("tool-sha","release","code-archive-sha256"):
        buildp.add_argument("--"+k,required=True)
    a=parser.parse_args();os.umask(0o077);owned(a.state,new=a.action=="init")
    try: print(json.dumps(init(a.state) if a.action=="init" else build(a),sort_keys=True))
    finally:
        if (a.state/"gnupg").exists():
            subprocess.run(["/usr/bin/gpgconf","--homedir",str(a.state/"gnupg"),"--kill","gpg-agent"],
                           stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10,check=False)


if __name__=="__main__": main()
