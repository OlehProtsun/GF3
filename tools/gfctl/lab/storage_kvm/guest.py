"""One guest-only provisioner. Never call it on the workflow host or an existing guest."""
import hashlib
import json
import os
from pathlib import Path
import platform
import pwd
import re
import socket
import sqlite3
import stat
import subprocess
import sys
import zipfile

MEDIA = Path("/run/gfctl-storage-test")
CONTROL = Path("/opt/gfctl-storage-witness")
VENV = Path("/opt/gfctl-lab/verified")
UNIT = Path("/etc/systemd/system")
STATE = Path("/var/lib/gfctl-lab")
SIZE = 512 << 20


def need(test, message):
    if not test:
        raise RuntimeError(message)


def cmd(*args, capture=True, **opts):
    return subprocess.run(list(map(str, args)), stdin=subprocess.DEVNULL,
                          capture_output=capture, text=True, timeout=90, check=True, **opts).stdout


def write(path, value, mode=0o644):
    with path.open("xb") as file:
        file.write(value if isinstance(value, bytes) else (json.dumps(value, sort_keys=True)+"\n").encode())
    path.chmod(mode)


def sha(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def proof(ctx):
    required = {"vm","boot","machine","hostname","mac","serial","run","instance","os_disk","image","product"}
    need(os.geteuid()==0 and set(ctx)==required and not Path("/opt/gf").exists(), "unexpected guest enrollment")
    need(ctx["os_disk"]=="vda" and re.fullmatch("GF3STORE[0-9a-f]{12}",ctx["serial"]), "bad independent disk admission")
    for key in ("run","instance","machine"):
        need(re.fullmatch("[0-9a-f]{32}",ctx[key]), "bad independent nonce")
    need(socket.gethostname()==ctx["hostname"] and Path("/etc/gf3-qemu-attached").read_text().strip()==ctx["vm"]
         and Path("/sys/class/dmi/id/product_uuid").read_text().strip().lower()==ctx["vm"]
         and Path("/proc/sys/kernel/random/boot_id").read_text().strip()==ctx["boot"]
         and Path("/etc/machine-id").read_text().strip()==ctx["machine"], "not the same attested guest/boot")
    need(platform.freedesktop_os_release()["VERSION_ID"]=="26.04" and cmd("systemd-detect-virt","--vm").strip()=="kvm",
         "Ubuntu 26.04 KVM is required")
    net=json.loads(cmd("ip","-j","address","show"))
    links=[x for x in net if x["ifname"]!="lo"]
    need(len(links)==1 and links[0].get("address","").lower()==ctx["mac"] and
         [(x.get("family"),x.get("local"),x.get("prefixlen")) for x in links[0].get("addr_info",[])]==[("inet","192.0.2.15",24)],
         "unexpected guest network")
    need(not cmd("ip","-4","route","show","default").strip() and not cmd("ip","-6","route","show","default").strip(),
         "no IPv4 or IPv6 default route permitted")
    result=subprocess.run(["findmnt","-rn","-t","9p,virtiofs,vboxsf,cifs,nfs,nfs4","-o","TARGET"],
                          capture_output=True,check=False,text=True,timeout=10)
    need(result.returncode in (0,1) and not result.stdout.strip(),"shared mounts are forbidden")


def mount_fresh(ctx):
    need(not STATE.exists() and not STATE.is_symlink() and not CONTROL.exists(), "existing operational state refused")
    p=Path("/dev/disk/by-id")/("virtio-"+ctx["serial"])
    dev=p.resolve(strict=True)
    need(p.is_symlink() and re.fullmatch(r"/dev/vd[b-z]",str(dev)) and
         stat.S_ISBLK(dev.stat().st_mode),"missing unique dedicated block device")
    inv=json.loads(cmd("lsblk", "--json","--bytes","--output","NAME,SERIAL,TYPE,SIZE,MOUNTPOINTS","--",dev))["blockdevices"]
    root=cmd("findmnt","-n","-o","SOURCE","/").strip()
    need(len(inv)==1 and root.startswith("/dev/"+ctx["os_disk"]) and str(dev)!=root and
         inv[0]["serial"]==ctx["serial"] and inv[0]["name"]==dev.name and inv[0]["size"]==SIZE and
         inv[0]["type"]=="disk" and not any(inv[0]["mountpoints"]) and not inv[0].get("children"),
         "device identity, geometry or mount evidence differed")
    need(not cmd("wipefs","-n","--",dev).strip(), "nonblank device signatures")
    with dev.open("rb",buffering=0) as source:
        for pos in (0,1<<20,SIZE//2,SIZE-65536):
            source.seek(pos)
            need(source.read(65536)==b"\x00"*65536,"nonblank device")
    # Only this new serial-pinned, QMP-proven, unmounted data drive can reach mkfs.
    cmd("mkfs.ext4","-q","-m","0","-L","GF3STORE","-E","lazy_itable_init=0,lazy_journal_init=0",dev)
    STATE.mkdir(mode=0o755)
    cmd("mount","-t","ext4","-o","nosuid,nodev,noexec",dev,STATE)
    need(cmd("findmnt","-n","-o","SOURCE,FSTYPE","-T",STATE).split()==[str(dev),"ext4"] and
         STATE.stat().st_dev!=Path("/").stat().st_dev,"not a dedicated ext4 filesystem")
    return dev


def install_wheels():
    need(not VENV.exists() and not Path("/usr/local/bin/gfctl-v2").exists(), "existing gfctl tooling")
    cmd(sys.executable,"-m","venv","--without-pip",VENV)
    pure=Path(cmd(VENV/"bin/python","-IBc","import sysconfig;print(sysconfig.get_path('purelib'))").strip())
    need(pure.is_relative_to(VENV) and pure.is_dir(),"unexpected interpreter install path")
    manifest=json.loads((MEDIA/"wheels.json").read_bytes())
    wheels=list((MEDIA/"wheels").glob("*.whl"))
    need(len(wheels)==10 and {p.name for p in wheels}==set(manifest) and
         all(sha(p)==manifest[p.name] for p in wheels),"wheel inventory mismatch")
    used=set()
    for path in sorted(wheels):
        with zipfile.ZipFile(path) as archive:
            for info in archive.infolist():
                key=Path(info.filename)
                mode=(info.external_attr>>16)&0o170000
                need(not key.is_absolute() and ".." not in key.parts and mode in (0,stat.S_IFREG,stat.S_IFDIR)
                     and key.parts and ".data" not in key.parts[0],"unsafe wheel path")
                if info.is_dir():continue
                need(key not in used and info.file_size < 32<<20,"overlapping or unbounded wheel input")
                used.add(key)
                out=pure/key;out.parent.mkdir(parents=True,exist_ok=True)
                write(out,archive.read(info))
    need(cmd(VENV/"bin/python","-IBc","from importlib.metadata import version;print(version('textual'))").strip()=="8.2.8",
         "Textual distribution not installed")


def prep(ctx):
    proof(ctx)
    dev=mount_fresh(ctx)
    install_wheels()
    cmd("groupadd", "-r", "gfctl-operators")
    cmd("useradd","-r","-U","--no-create-home","-s","/usr/sbin/nologin","gfctl-runner")
    for actor in ("laboperator","labreader"):
        cmd("usermod","-a","-G","gfctl-operators",actor)
    runner=pwd.getpwnam("gfctl-runner")
    root=STATE/("gfctl-lab-"+ctx["instance"])
    root.mkdir(mode=0o700)
    os.chown(root,runner.pw_uid,runner.pw_gid)
    (Path("/etc")/"gfctl-v2").mkdir(mode=0o755)
    write(Path("/etc/gfctl-disposable.json"),{"kind":"gfctl-disposable-vm","host":"lab-a","run":ctx["run"],
          "uuid":ctx["vm"],"block_external_egress":True,"independent_console":True,"delivery_sinks":"loopback-only"})
    op=pwd.getpwnam("laboperator").pw_uid
    reader=pwd.getpwnam("labreader").pw_uid
    write(Path("/etc/gfctl-v2/disposable-lab.json"),{
        "host_id":"lab-a","machine_id":ctx["machine"],"root":str(root),"instance":ctx["instance"],
        "operator_console":True,"isolated":True,"v1_disabled":True,"vm_uuid":ctx["vm"],"run_id":ctx["run"],
        "roles":{str(op):["view","storage-cleanup"],str(reader):["view"]}})
    lock=Path("/run/lock/gf3-prod-deploy.lock")
    write(lock,b"",0o640)
    os.chown(lock,0,runner.pw_gid)
    cmd("runuser","-u","gfctl-runner","--",VENV/"bin/python","-IB","-m","gfctl.adapters.linux_lab","init-state")
    shim=Path("/usr/local/bin/gfctl-v2")
    write(shim,(MEDIA/"gfctl-installed").read_bytes(),0o755)
    for name in ("gfctl-lab.service","gfctl-lab.socket","gfctl-lab-monitor.service"):
        write(UNIT/name,(MEDIA/name).read_bytes())
    controlled=CONTROL/"control.json"
    CONTROL.mkdir(mode=0o755)
    write(CONTROL/"guest.py",Path(__file__).read_bytes())
    write(CONTROL/"fixture_worker.py",(MEDIA/"fixture_worker.py").read_bytes())

    # Original protected fixtures are independent of gfctl's private allocation object.
    primary=Path("/var/lib/gfctl-lab-data")/ctx["run"]/"primary"
    media=primary/"communication-gifs";media.mkdir(parents=True,mode=0o755)
    db=primary/"SQLite.db"
    with sqlite3.connect(db) as con:
        con.execute("create table sentinel (id integer primary key, v text)")
        con.execute("insert into sentinel values (1,'synthetic-only-preserve')")
    db.chmod(0o644)
    gif=media/"synthetic.gif"
    write(gif,bytes.fromhex("47494638396101000100800000000000ffffff21f90401000000002c00000000010001000002024401003b"))
    vault=root/"work/installed-vault"
    vault.mkdir(mode=0o755)
    backup=vault/"sealed-synthetic";backup.mkdir(mode=0o755)
    backup_db=backup/"SQLite.db"
    write(backup_db,db.read_bytes())
    backup_gif=backup/"synthetic.gif"
    write(backup_gif,gif.read_bytes())
    bmanifest=backup/"manifest.json"
    write(bmanifest,{"sqlite_sha256":sha(backup_db),"gif_sha256":sha(backup_gif),"test":"not-a-stock-sealed-backup"})
    releases=Path("/var/lib/gfctl-lab-release")
    releases.mkdir(mode=0o755)
    active=releases/"active.synthetic"
    previous=releases/"prior.synthetic"
    write(active,b"synthetic active-image exact preservation sentinel\n")
    write(previous,b"synthetic prior-image exact preservation sentinel\n")
    unknown=root/"never-registered-object"
    write(unknown,b"synthetic unknown path, not in provenance\n")
    fixture={"database":db,"media":gif,"backup_db":backup_db,"backup_media":backup_gif,
             "backup_manifest":bmanifest,"active_release_fixture":active,"prior_release_fixture":previous,
             "unregistered_cache":unknown}
    files={label:{"path":str(path),"sha256":sha(path),"size":path.stat().st_size,"inode":path.stat().st_ino,
                  "device":path.stat().st_dev} for label,path in fixture.items()}
    for p in (vault,backup,*fixture.values()):
        os.chown(p,runner.pw_uid,runner.pw_gid)
    write(controlled,{"ctx":ctx,"device":str(dev),"root":str(root),"files":files,
          "operator_uid":op,"reader_uid":reader,"runner_uid":runner.pw_uid,"launcher_sha256":sha(shim)})
    cmd("systemctl","daemon-reload")
    cmd("systemctl","start","gfctl-lab.socket","gfctl-lab-monitor.service")
    print(json.dumps({"kind":"sole-test-device","dev":str(dev),"serial":ctx["serial"],
                      "ext4":True,"size":SIZE,"scratch_is_not_root":True,"egress":False,
                      "wheel_sha256":next(v for k,v in json.loads((MEDIA/"wheels.json").read_bytes()).items() if k.startswith("gfctl-"))},
                     sort_keys=True))


def state(config):
    proof(config["ctx"])
    dev=Path(config["device"])
    need(cmd("findmnt","-n","-o","SOURCE,FSTYPE","-T",STATE).split()==[str(dev),"ext4"] and
         STATE.stat().st_dev!=Path("/").stat().st_dev,"unexpected scratch mount")
    need(sha(Path("/usr/local/bin/gfctl-v2"))==config["launcher_sha256"],"unexpected install change")
    return Path(config["root"])


def witness():
    config=json.loads((CONTROL/"control.json").read_bytes())
    root=state(config)
    unchanged={}
    for label,record in config["files"].items():
        p=Path(record["path"]);s=p.lstat()
        unchanged[label]=(stat.S_ISREG(s.st_mode) and not p.is_symlink() and
                          sha(p)==record["sha256"] and s.st_size==record["size"] and
                          s.st_ino==record["inode"] and s.st_dev==record["device"])
    need(all(unchanged.values()),"at least one protected object changed")
    db=Path(config["files"]["database"]["path"])
    with sqlite3.connect(db.as_uri()+"?mode=ro&immutable=1",uri=True) as con:
        need(con.execute("PRAGMA quick_check").fetchall()==[("ok",)] and
             con.execute("select v from sentinel").fetchall()==[("synthetic-only-preserve",)],
             "independent synthetic DB no longer opens cleanly")
    fs=os.statvfs(root)
    cat=root/"storage-v1"
    files={}
    if cat.exists():
        for p in (cat/"objects").glob("gfart-*"):
            s=p.lstat()
            need(re.fullmatch("gfart-[0-9a-f]{32}",p.name) and stat.S_ISREG(s.st_mode) and
                 not p.is_symlink() and s.st_dev==root.stat().st_dev and s.st_nlink==1,
                 "unexpected cache entry")
            files[p.name]={"sha256":sha(p),"blocks":s.st_blocks*512,"inode":s.st_ino}
    p=cat/"provenance.json"
    led=json.loads(p.read_bytes()) if p.is_file() else {}
    return {"unchanged":unchanged,"free":fs.f_bavail*fs.f_frsize,"inodes":fs.f_favail,
            "cache":files,"origins":sorted(led.get("items",{})),"current":led.get("current"),
            "receipts":len(list((cat/"receipts").glob("*.op"))),"hold":len(list((cat/"hold").glob("*"))),
            "filesystem":f"fs-{os.major(root.stat().st_dev)}-{os.minor(root.stat().st_dev)}"}


def mode(which):
    config=json.loads((CONTROL/"control.json").read_bytes())
    state(config)
    if which=="fixture":
        # Stop only this disposable worker. Install a harness wrapper which seeds provenance
        # inside its real systemd mount namespace. The active guard is initially still stock.
        cmd("systemctl","stop","gfctl-lab.service")
        drop=UNIT/"gfctl-lab.service.d";drop.mkdir(mode=0o755)
        write(drop/"90-gfctl-storage-lab-evidence.conf",b"[Service]\nExecStart=\nExecStart=/opt/gfctl-lab/verified/bin/python -IB /opt/gfctl-storage-witness/fixture_worker.py\n")
        cmd("systemctl","daemon-reload")
        cmd("systemctl","start","gfctl-lab.service")
    elif which=="synthetic-guard":
        witness()
        write(CONTROL/"enable-synthetic-guard",{"kind":"synthetic-protected-inventory","run":config["ctx"]["run"]})
    elif which=="restart-worker":
        stable=witness()
        need(stable["receipts"]==1 and stable["hold"]==0 and
             (CONTROL/"enable-synthetic-guard").is_file(),"no known terminal disposable cleanup proof")
        cmd("systemctl","restart","gfctl-lab.service")
    elif which=="verify-pty":
        statline=cmd("systemctl","show","gfctl-lab.service","-p","MainPID","--value").strip()
        need(statline.isdigit() and int(statline)>1,"stock service execution unavailable")
        uid=config["operator_uid"]
        runner=config["runner_uid"]
        need(Path("/proc",statline).stat().st_uid==runner,"worker unexpectedly privileged")
        matches=0
        for p in Path("/proc").iterdir():
            if not p.name.isdigit():continue
            try:
                if p.stat().st_uid!=uid:continue
                args=p.joinpath("cmdline").read_bytes().rstrip(b"\0").split(b"\0")
                if args!=[b"/opt/gfctl-lab/verified/bin/python",b"-I",b"-B",b"-m",b"gfctl",b"--service",b"dashboard"]:continue
                need(os.readlink(p/"fd/0").startswith("/dev/pts/"),"not a real foreground PTY")
                found=False
                for _ in range(7):
                    parent=re.search(r"^PPid:\s*([0-9]+)",(p/"status").read_text(),re.M)
                    if not parent or parent[1] in ("0","1"):break
                    p=Path("/proc",parent[1])
                    if os.path.basename(os.readlink(p/"exe")) in ("sshd","sshd-session","sshd-auth"):
                        found=True;break
                need(found,"actual SSH ancestry absent")
                matches+=1
            except FileNotFoundError:continue
        need(matches==1,"did not see exactly one installed real operator session")
        print(json.dumps({"pinned_launcher":True,"actual_fg_pty":True,"openssh_ancestor":True,
                          "independent_worker_uid":True,"operator_uid":uid,"reader_uid":config["reader_uid"]}))
    elif which=="witness":print(json.dumps(witness(),sort_keys=True))
    else:raise RuntimeError("unsupported operation")


if __name__=="__main__":
    if len(sys.argv)==2 and sys.argv[1]=="prep":
        prep(json.load(sys.stdin))
    else:
        need(len(sys.argv)==2,"one exact witness command required")
        mode(sys.argv[1])
