"""Measured local half of Daily [11]. No enrolled signing key or production container start."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import tempfile
import time

from gfctl.adapters import single_host_lifecycle_workload as writers
from gfctl.core.lab import Blocked


def need(ok, reason):
    if not ok:
        raise Blocked(reason)


def sha(value):
    return hashlib.sha256(value).hexdigest()


def node(path):
    s = path.lstat()
    return [s.st_dev, s.st_ino]


def anchor(ctrl, gate, prep, db):
    """Reuse the commissioned physical identity, NEVER its expired authorization for a new target."""
    gate.require(db == gate.STARTUP_DB and ctrl.uid == 0, "fixed enrolled local GF3 database required")
    root, uid = gate.STARTUP_ROOT, ctrl.uid
    # This original signed installer record is an IDENTITY enrollment, not authorization
    # to install anything. Its five-minute write permission is never reused as a release grant.
    box = root.parent/"inbox"/"startup-identity"
    raw = gate.sealed_read(box/"initial.json", uid, 8192)
    sig = gate.sealed_read(box/"initial.json.sig", uid, 8192)
    namespace = "gf3-existing-v1-startup-volume-identity-v1"
    who = "gf3-hook-site"
    old = gate.sealed_read(gate.STARTUP_KEY.parent/"site",uid,512)
    prefix = b'gf3-hook-site namespaces="gf3-same-host-managed-hooks-site-v1" ssh-ed25519 '
    need(old.startswith(prefix) and re.fullmatch(rb"[A-Za-z0-9+/]{68}\n",old[len(prefix):]), "untrusted-enrollment-authority")
    authority = (who+' namespaces="'+namespace+'" ssh-ed25519 ').encode()+old[len(prefix):]
    gate._verify_purpose_signature(raw,sig,authority,who,namespace)
    d = gate.decode(raw); base=d["base"]; local=base["local"]
    machine = gate.sealed_read(ctrl.machine,uid,64).decode("ascii").strip()
    with open("/sys/devices/virtual/dmi/id/product_uuid","rb") as f: firmware=f.read(65).strip().lower()
    need(bool(re.fullmatch(rb"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}",firmware))
         and d["kind"]=="gf3-existing-v1-startup-identity/1"
         and d["scope"]=="record-existing-gf3-data-only;no-deploy-no-migration-no-control"
         and d["initial_sha256"] is None and d["already_present"]==[None,None,None]
         and base["machine"]==sha(("gf3-same-host-release-v1:"+machine).encode("ascii"))
         and base["firmware"]==sha(b"gf3-managed-hook-commissioning-firmware-v1:"+firmware)
         and base["volume"]=="gf3-data" and base["database"]=="SQLite.db"
         and base["trusted_parent_inode"]==node(root.parent)
         and type(d["token"]) is str and re.fullmatch("[a-f0-9]{32}",d["token"]) and d["token"]!="0"*32,
         "unrecognized-signed-physical-enrollment")
    gate.trusted_directory(db.parent.parent, uid)
    vol, fi = db.parent.lstat(), db.lstat()
    need(stat.S_ISDIR(vol.st_mode) and not vol.st_mode & 0o022 and [vol.st_uid,vol.st_gid] == local["volume_owner"]
         and stat.S_ISREG(fi.st_mode) and fi.st_nlink == 1 and node(db.parent) == local["volume_inode"]
         and node(db) == local["database_inode"] and [fi.st_uid,fi.st_gid]==local["database_owner"], "commissioned-db-identity-changed")
    v = gate.sealed_read(root/"enrolled-volume", uid, 64)
    g = gate.sealed_read(root/"enrolled-generation", uid, 64)
    marker = db.parent/".gfctl-volume-id"
    # This application-owned parent is authenticated by its signed dev/inode, not by root ownership.
    fd = os.open(marker, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd,"rb") as f:
        m=os.fstat(f.fileno())
        need(stat.S_ISREG(m.st_mode) and m.st_nlink == 1 and m.st_uid == uid and stat.S_IMODE(m.st_mode) in (0o444,0o644)
             and f.read(65).rstrip(b"\n") == v.rstrip(b"\n") and gate.stamp(m)==gate.stamp(marker.lstat()),
             "commissioned-volume-marker-changed")
    need(g in (b"v2",b"v2\n") and v==d["token"].encode("ascii")+b"\n"
         and all(stat.S_IMODE((root/n).lstat().st_mode) in (0o444,0o644) for n in ("enrolled-volume","enrolled-generation")),
         "unrecognized-physical-enrollment")
    return sha(raw + gate.canonical([node(marker),node(root/"enrolled-volume"),node(root/"enrolled-generation")]))



def writer(r, db):
    item = r.container("gf3-app")
    r.docker_data_users(db, "gf3-data", {item["Id"]})
    nodes = writers._data_nodes(db.parent)
    writers._writer_probe({(os.major(d),os.minor(d),i) for d,i in nodes.values()}, item["State"]["Pid"], item["Id"], time.monotonic()+25)
    need(nodes == writers._data_nodes(db.parent), "writer-observation-changed")


def reserve(r, db, tool):
    # Measured actual local files only. No unbounded recursive scan/deletion, no claim of a quota reservation.
    paths = [p for p in tool.sqlite_files(db) if p.exists()]
    media=db.parent/tool.MEDIA_DIRECTORY
    sizes=0
    if media.exists():
        need(stat.S_ISDIR(media.lstat().st_mode), "unexpected-media-directory")
        for i,p in enumerate(media.iterdir()):
            s=p.lstat()
            need(i < 10000 and stat.S_ISREG(s.st_mode) and s.st_nlink==1, "unexpected-media-member")
            sizes += s.st_size
    total=sizes+sum(p.lstat().st_size for p in paths)
    budget = 1024**3 + 5*total  # backup, restored copy, migration WAL/checkpoint, retained rollback + margin
    need(all(shutil.disk_usage(p).free >= budget for p in (db.parent,r.STATE)), "insufficient-backup-and-rehearsal-space")
    with open("/proc/meminfo",encoding="ascii") as f:
        free=dict(x.split(":",1) for x in f if ":" in x)["MemAvailable"].split()
    need(len(free)==2 and free[1]=="kB" and int(free[0])>=1152*1024,"insufficient-clone-memory")


def image_profile(r, evidence):
    image,=r.docker_json("image","inspect",evidence["image_ref"])
    conf=image["Config"]
    need(conf.get("Entrypoint")==["dotnet","WebApi.dll"] and conf.get("Cmd") in (None,[]) and not conf.get("Volumes"),
         "unexpected-release-entry-or-volume")
    layers=image["RootFS"]["Layers"]
    p={"target":evidence["target_sha"],"release_image_id":image["Id"],"platform_digest":evidence["platform_digest"],
       "config_digest":evidence["config_digest"],"id_semantics":"descriptor-platform-id" if image.get("Descriptor") else "config-id-match",
       "rootfs_sha256":sha(json.dumps(layers,separators=(",",":")).encode("ascii"))}
    r.verify_profile_image(p)
    return p


def catalog(r, image, expected, request):
    need(bool(re.fullmatch(r"[a-f0-9]{32}",request)),"invalid-private-rehearsal-request")
    out=r.command("docker","run","--label","gf3.daily-proof="+request,"--rm","--pull","never","--network","none","--read-only","--user","1654:1654",
                  "--cap-drop","ALL","--security-opt","no-new-privileges","--memory","768m","--memory-swap","768m",
                  "--cpus","1","--pids-limit","192","--log-driver","none","--tmpfs","/tmp:rw,noexec,nosuid,nodev,size=32m",
                  "-e","ASPNETCORE_ENVIRONMENT=GfctlEvidenceLab","-e","DOTNET_ENVIRONMENT=GfctlEvidenceLab",
                  image,"--gfctl-v2-inspect-ef",timeout=120)
    need(len(out.encode())<=16<<20,"unbounded-compiled-catalog")
    d=json.loads(out)
    need(type(d) is dict and d.get("hasRuntimeSeed") is False and type(d.get("migrations")) is list
         and 0<len(expected)<=4096 and tuple(x["id"] for x in d["migrations"])==tuple(expected),
         "compiled-ef-history-does-not-match")
    return d


def clone_run(r, root, image, data, p, request, *, migrate=False, enrolled_migration=False):
    """Only a throw-away directory is writable. No sockets, production credentials or network."""
    need(data.parent==root and data.name=="data" and root.parent.parent==r.STATE,"unexpected-private-restore-root")
    need(bool(re.fullmatch(r"[a-f0-9]{32}",request)) and root.parent.name=="daily-preview-"+request,"unknown-private-rehearsal")
    token=secrets.token_hex(16)+"\n"
    for path,text in ((root/"enrolled-volume",token),(root/"enrolled-generation","v2\n"),(data/".gfctl-volume-id",token)):
        with path.open("x",encoding="ascii") as f: f.write(text)
        path.chmod(0o444)
    # The caller created this tree with stock snapshot helpers. Never traverse the live volume here.
    for f in (data,*data.rglob("*")):
        need(not f.is_symlink() and (f.is_dir() or stat.S_ISREG(f.lstat().st_mode) and f.stat().st_nlink==1),
             "unexpected-private-restore-file")
        if f.name!=".gfctl-volume-id": os.chown(f,1654,1654)
    env={"ASPNETCORE_ENVIRONMENT":"Production","DOTNET_ENVIRONMENT":"Production","ASPNETCORE_URLS":"http://+:8080",
         "AllowedHosts":"localhost;127.0.0.1","GF3_TRUSTED_PROXY_CIDR":"172.28.0.0/16","Push__Enabled":"false",
         "GF3_ADMIN_DEVELOPER_PASSWORD":"Aa1!"+secrets.token_hex(24),"GF3_BOOTSTRAP_MANAGER_PASSWORD":"Aa1!"+secrets.token_hex(24),
         "Jwt__SigningKey":secrets.token_hex(48),"ConnectionStrings__Default":"Data Source=/data/SQLite.db",
         "DatabaseStartup__RequireExistingDatabase":"true","DatabaseStartup__BackupBeforeMigrate":"true"}
    # First measure the resulting schema on a throw-away copy; full verification with v2 follows.
    bound=not migrate or enrolled_migration
    if bound:
        env.update(DatabaseStartup__Generation="v2",DatabaseStartup__ExpectedSchemaSha256=p["schema"],
                   DatabaseStartup__BeforeSchemaSha256=p["before_schema"] if migrate else p["schema"],
                   DatabaseStartup__BeforeHistorySha256=p["before_history"] if migrate else p["expected_history"])
    m=[x for f in ("enrolled-volume","enrolled-generation") for x in ("--mount",f"type=bind,src={root/f},dst=/run/gfctl/{f},readonly")] if bound else []
    mounts=[("--mount",f"type=bind,src={data},dst=/data"),*zip(m[::2],m[1::2])]
    ident=r.command("docker","create","--label","gf3.daily-proof="+request,"--pull","never","--network","none","--read-only","--cap-drop","ALL",
                    "--security-opt","no-new-privileges","--no-healthcheck","--user","1654:1654","--log-driver","none",
                    "--memory","768m","--memory-swap","768m","--cpus","1","--pids-limit","192",
                    "--tmpfs","/tmp:rw,noexec,nosuid,nodev,size=64m",*(x for pair in mounts for x in pair),
                    *(x for k,v in env.items() for x in ("--env",k+"="+v)), image,
                    *(["--gf3-maintenance-migrate"] if migrate else [])).strip()
    need(re.fullmatch(r"[a-f0-9]{64}",ident),"unidentified-private-clone")
    try:
        box,=r.docker_json("container","inspect",ident)
        expected_mounts={(str(data),"/data",True)}|{(str(root/f),"/run/gfctl/"+f,False) for f in ("enrolled-volume","enrolled-generation") if bound}
        need(box["Id"]==ident and box["Image"]==image and box["Path"]=="dotnet" and box["Args"]==
             (["WebApi.dll","--gf3-maintenance-migrate"] if migrate else ["WebApi.dll"]) and
             box["HostConfig"]["NetworkMode"]=="none" and not box["HostConfig"]["PortBindings"] and
             not box["HostConfig"]["Privileged"] and box["HostConfig"]["ReadonlyRootfs"] and
             box["Config"]["User"]=="1654:1654" and all(x["Type"]=="bind" for x in box["Mounts"]) and
             {(x["Source"],x["Destination"],x["RW"]) for x in box["Mounts"]}==expected_mounts,
             "candidate-clone-is-not-isolated")
        r.command("docker","start",ident)
        if migrate:
            need(r.command("docker","wait",ident,timeout=120).strip()=="0","clone-migration-failed")
        else:
            deadline=time.monotonic()+95
            while time.monotonic()<deadline:
                s=r.command("docker","exec",ident,"curl","--noproxy","*","-fsS","--max-time","3",
                            "http://127.0.0.1:8080/api/health",timeout=8,check=False)
                if s and len(s)<65536:
                    try:
                        h=json.loads(s)
                        if h.get("status")=="ok" and h.get("canConnect") is True: break
                    except (ValueError,AttributeError): pass
                box,=r.docker_json("container","inspect",ident)
                need(box["State"]["Running"],"clone-stopped-before-health")
                time.sleep(1)
            else: raise Blocked("clone-health-timeout")
            r.command("docker","stop","--time","15",ident,timeout=25)
        box,=r.docker_json("container","inspect",ident)
        need(box["State"]["ExitCode"]==0 and box["State"]["OOMKilled"] is False,"clone-stopped-abnormally")
        if not migrate: return {"container":ident,"image":image,"http_health":True,"db_can_connect":True}
    finally:
        r.command("docker","rm","-f",ident)
