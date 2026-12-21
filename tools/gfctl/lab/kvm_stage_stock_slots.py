#!/usr/bin/env python3
"""Stage five independently signed stock OCI identities only into a fresh sealed LAB guest before installation.
No registry/network fallback. No application start, volume creation, terminal install claim, replay, or production endpoints.
"""
import hashlib,json,os,re,stat,subprocess,sys
from pathlib import Path
TRUST=Path("/etc/gfctl-lab-trust")
MEDIA=Path("/mnt/gfctl-offline")
DOCKER=["/usr/bin/docker","--host","unix:///run/docker.sock","--config","/nonexistent"]
def check(v,tag):
    if not v:raise SystemExit("GFCTL_ENROLL_"+tag)
def proc(*args,t=60,ok=True):
    z=subprocess.run(args,capture_output=True,stdin=subprocess.DEVNULL,timeout=t,env={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C","HOME":"/nonexistent"})
    if ok and z.returncode:raise SystemExit("GFCTL_ENROLL_STAGE_TOOL_FAILED:"+str(z.returncode))
    return z
def j(p):
    def pairs(xs):
        check(len(dict(xs))==len(xs),"DUPLICATE_FIELDS");return dict(xs)
    data=p.read_bytes();check(0<len(data)<=2<<20,"OVERSIZE_INPUT");return json.loads(data,object_pairs_hook=pairs)
def sha(f):
    with f.open("rb") as stream:return hashlib.file_digest(stream,"sha256").hexdigest()
def signature(ring,fp,p):
    z=proc("/usr/bin/gpgv","--homedir",str(TRUST),"--keyring",str(TRUST/ring),"--status-fd","1",str(p)+".sig",str(p))
    seen=[l.split() for l in z.stdout.decode().splitlines() if l.startswith("[GNUPG:] VALIDSIG ")]
    check(len(seen)==1 and len(seen[0])>=12 and seen[0][9] in {"8","9","10"} and fp in (seen[0][2],seen[0][-1]),"SLOT_SIGNER")
def main(vm,boot):
    os.umask(0o077);c=j(Path("/etc/gfctl-disposable.json"))
    check(os.geteuid()==0 and c.get("kind")=="gfctl-disposable-vm" and c.get("host")=="lab-a" and c.get("independent_console") is True
          and c.get("block_external_egress") is True and c.get("v1_disabled") is True and c.get("r4_release_lane")=="isolated-qualification@1"
          and c["uuid"]==vm==Path("/sys/class/dmi/id/product_uuid").read_text().strip().lower()==Path("/etc/gf3-qemu-attached").read_text().strip()
          and boot==Path("/proc/sys/kernel/random/boot_id").read_text().strip() and not Path("/etc/gfctl-v2").exists()
          and not Path("/opt/gf").exists() and proc("/usr/bin/systemd-detect-virt","--vm").stdout.strip()==b"kvm","NOT_FRESH_GUEST")
    for af in ("-4","-6"):
        check(not any(x.get("dst")=="default" for x in json.loads(proc("/usr/sbin/ip","-j",af,"route","show","table","all").stdout)),"GUEST_ROUTED")
    mounts=Path("/proc/self/mountinfo").read_text().splitlines()
    found=[x for x in mounts if x.split()[4]==str(MEDIA)]
    check(len(found)==1 and found[0].split(" - ",1)[1].split()[0]=="iso9660" and "ro" in found[0].split()[5].split(",") and
          not any(x.split(" - ",1)[1].split()[0] in {"cifs","nfs","nfs4","virtiofs","9p","vboxsf","fuse.sshfs"} for x in mounts),"SLOT_MEDIA")
    m=j(MEDIA/"installed-manifest.json");db=Path("/var/lib/gfctl-lab-data")/c["run"]/"primary"/"SQLite.db"
    check((db.parent.stat().st_dev,db.parent.stat().st_ino,db.stat().st_dev,db.stat().st_ino)==
          tuple(m[k] for k in ("volume_device","volume_inode","db_device","db_inode")),"VOLUME_CHANGED")
    release=MEDIA/"r4-release-set.json";check(sha(release)==c.get("r4_release_set_sha256"),"SLOT_SET_PIN")
    signature("publisher.gpg",c["signer"],release);series=j(release)
    check(series["format"]=="gfctl-release-set/1" and series["binding"]=={k:m[k] for k in (
          "host_id","vm_uuid","machine_id","run_id","instance","installation_id","volume_id")} and len(series["slots"])==5
          and m["release"]==series["slots"][0]["release"],"SLOT_IDENTITY")
    proc("/usr/bin/systemctl","is-active","--quiet","docker.service")
    ctx=json.loads(proc(*DOCKER,"system","info","--format","{{json .}}").stdout)
    check(any("io.containerd.snapshotter.v1" in str(v) for v in ctx.get("DriverStatus") or []) and
          not proc(*DOCKER,"ps","--all","--quiet").stdout.strip() and not proc(*DOCKER,"volume","ls","--quiet").stdout.strip(),"SLOT_ENGINE")
    refs=set();observed=[];expected=[]
    for n,slot in enumerate(series["slots"]):
        rev=slot["release"];check(re.fullmatch(r"[a-f0-9]{40}",rev) and rev in c["r4_qualification_receipts"],"SLOT_REVISION")
        f=MEDIA/"r4-releases"/rev;src=f/"offhost-oci.json";native=f/"clean-consumer.json"
        signature("r4-source.gpg",c["r4_lab_source_signer"],src);signature("r4-consumer.gpg",c["r4_lab_consumer_signer"],native)
        a=j(src);b=j(native);check(a["source_signer"]==c["r4_lab_source_signer"] and b["runtime_issuer"]==c["r4_lab_consumer_signer"] and
            len({a["source_signer"],b["runtime_issuer"],c["signer"]})==3 and a["product_sha"]==b["product_sha"]==rev and a["release_eligible"] is b["release_eligible"] is False
            and b["actual_native_daemon_started_empty"] is True and b["real_authorized_gf_write_committed"] is True and b["native_ubuntu_guest"] is True
            and a["platform_digest"]==slot["image_digest"]=="sha256:"+sha(f/"installed-oci-manifest.json") and
            a["config_digest"]==slot["image_id"]=="sha256:"+sha(f/"installed-oci-config.json") and
            a["archive_sha256"]==b["archive_sha256"] and a["schema"]==slot["schema_sha256"],"SLOT_CHAIN")
        tar=f/"application.oci.tar";ref="localhost:5000/gfctl-disposable@"+slot["image_digest"]
        if n:check(tar.is_file() and sha(tar)==a["archive_sha256"] and ref not in refs and not tar.is_symlink(),"SLOT_ARCHIVE")
        refs.add(ref);expected.append((a,f,tar,ref))
    start=proc(*DOCKER,"image","ls","--all","--quiet","--no-trunc").stdout.decode().split()
    check(len(set(start))==1 and len(refs)==5,"SLOT_PREVIOUS_IMAGES")
    # Physical write boundary; an interrupted image-import run must never silently resume or touch a prior host.
    latch=Path("/run/gfctl-first-stock-import.json")
    with latch.open("x") as z:
        json.dump({"vm":vm,"boot":boot,"set":c["r4_release_set_sha256"],"state":"import-may-have-started"},z);z.flush();os.fsync(z.fileno())
    for i,(a,f,tar,ref) in enumerate(expected):
        if i:proc(*DOCKER,"load","--input",str(tar),t=420)
        result=json.loads(proc(*DOCKER,"image","inspect",ref).stdout)
        cfg=j(f/"installed-oci-config.json")
        check(len(result)==1 and result[0]["Id"]==a["platform_digest"] and ref in result[0]["RepoDigests"] and result[0]["RootFS"]["Layers"]==cfg["rootfs"]["diff_ids"] and
              result[0]["Os"]=="linux" and result[0]["Architecture"]=="amd64" and
              all(result[0]["Config"][k]==cfg["config"][k] for k in ("Entrypoint","WorkingDir","User","Healthcheck","Labels")),
              "SLOT_RUNTIME_IDENTITY")
        observed.append({"release":a["product_sha"],"platform_digest":a["platform_digest"],"config_digest":a["config_digest"],"layer_count":len(cfg["rootfs"]["diff_ids"])})
    check(not proc(*DOCKER,"ps","--all","--quiet").stdout.strip() and len({r["platform_digest"] for r in observed})==5,"SLOT_FINAL_IDENTITY")
    print(json.dumps({"format":"gfctl-native-imported-five/1","scope":"isolated preinstall only","boot_id":boot,"vm_uuid":vm,"container_count":0,"slots":observed}))
if __name__=="__main__":main(*sys.argv[1:])
