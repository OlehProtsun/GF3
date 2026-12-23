"""Read-only proof for one existing running GF3 container. No dispatcher or write authority."""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import sys
import time

from gfctl.adapters import installed_ci, single_host_deploy as stock, single_host_lifecycle as native
from gfctl.adapters import single_host_lifecycle_control as lifecycle, single_host_observation as obs
from gfctl.adapters import single_host_storage_images as images
from gfctl.adapters.installed_identity import trusted_file
from gfctl.contracts.production_observation import machine_binding
from gfctl.core import migrations as ef
from gfctl.core.backup_fs import reader
from gfctl.core.lab import Blocked

ROOT = Path("/etc/gfctl/same-host-lifecycle")
TRUST = Path("/etc/gfctl/lifecycle-release.allowed_signers")
PUBLISHER = Path("/etc/gfctl-v2-managed-hooks/trust/publisher")
NS = "gfctl-v2-same-host-lifecycle-workload-release"
PRINCIPAL = "gfctl-lifecycle-publisher"
SPEC = {"kind": NS + "/1", "scope": "exact-running-restart-workload-observation-only",
        "write_authorized": False}
CLAIM = {*SPEC, "machine", "control_review", "issued", "expires", "source_tree", "image",
         "ci_run", "ci_attempt", "ci_sha256", "compiled_ef_sha256", "schema_sha256", "compose_sha256",
         "guard_sha256", "container", "nginx_id", "nginx_image", "network_id", "data_inodes"}
PROC = Path("/proc")
CGROUP = Path("/sys/fs/cgroup")
RO_VOLUME = Path("/run/gfctl-v2-workload-mirror/data")
MACHINE = Path("/etc/machine-id")
DB = "SQLite.db"
DB_FILES = (DB, DB + "-wal", DB + "-shm", DB + "-journal")
MAX_PIDS, MAX_FDS, MAX_MAPS = 8192, 131072, 4 << 20
BUDGET = 18.0
PID = re.compile(r"[1-9][0-9]{0,9}")
FD = re.compile(r"0|[1-9][0-9]{0,9}")
NS_LINK = re.compile(r"(?:pid|mnt):\[[1-9][0-9]{0,21}\]")
MAP = re.compile(rb"[0-9a-f]+-[0-9a-f]+ [r-][w-][x-][ps] [0-9a-f]+ [0-9a-f]+:[0-9a-f]+ [0-9]+")


def need(test, message="independent running GF3 workload evidence missing or changed"):
    if not test:
        raise Blocked(message)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def json_bytes(raw):
    return json.loads(raw, object_pairs_hook=stock.pairs)


def _signed_source(review, *, blob, key, publisher, now, spec=None):
    """Read proof, not an operator grant; fixed installed input is supplied below."""
    spec = SPEC if spec is None else spec
    raw, sig = blob("source.json", 32768), blob("source.json.sig", 2048)
    images._match_existing_key(key, publisher, PRINCIPAL, NS,
                              "gf3-hook-publisher", "gf3-same-host-managed-hooks-publisher-v1")
    images._signed_bytes(raw, key, sig, NS, PRINCIPAL)
    doc = json_bytes(raw)
    hist,size,chain=source_inputs(doc,review,blob,now,spec)
    return doc,hist,size,chain,sha(raw),sha(sig)


def source_inputs(doc,review,blob,now,spec):
    """Pure corroboration of inputs. This function does not check or replace the necessary source signature."""
    need(type(doc) is dict and doc.keys() == CLAIM and all(type(doc[k]) is type(v) and doc[k] == v for k,v in spec.items())
         and doc["write_authorized"] is False and doc["control_review"] == review
         and stock.exact(review,64) and stock.exact(doc["machine"],64)
         and type(doc["issued"]) is type(doc["expires"]) is int
         and 0 < doc["issued"] <= now < doc["expires"] <= doc["issued"]+30*86400
         and stock.exact(doc["source_tree"],40)
         and all(stock.exact(doc[k],64) for k in ("ci_sha256","compiled_ef_sha256","schema_sha256",
                 "compose_sha256","guard_sha256","container","nginx_id","network_id"))
         and doc["container"] != doc["nginx_id"] and images.match(images.DIG,doc["nginx_image"])
         and type(doc["data_inodes"]) is list and len(doc["data_inodes"]) == 4
         and all(type(n) is int and n>0 for n in doc["data_inodes"])
         and type(doc["ci_run"]) is type(doc["ci_attempt"]) is int
         and 0 < doc["ci_run"] < 2**63 and 0 < doc["ci_attempt"] < 2**63)
    platform = blob("platform.json",images.MAX)
    chain = images._source(doc["image"],platform,blob("configuration.json",images.MAX))
    ci, compiled = blob("ci-proof.json",1<<20), blob("compiled-ef.json",8<<20)
    need(sha(ci)==doc["ci_sha256"] and sha(compiled)==doc["compiled_ef_sha256"])
    ci = json_bytes(ci)
    need(type(ci) is dict and ci.get("ref") == "refs/heads/PROD2"
         and type(ci.get("run")) is type(ci.get("attempt")) is int and ci.get("attempt") == doc["ci_attempt"])
    installed_ci.canonical({"release":doc["image"]["release"],"ci_run_id":doc["ci_run"]},ci)
    cat = json_bytes(compiled)
    ids = ef._catalog(cat)
    need(cat["hasRuntimeSeed"] is False, "compiled release enables an unreviewed runtime seed")
    return ef.history_stamp(ids), len(platform), chain


def _at(path, cap):
    # Bounded pseudo-files, whose stat size is ordinarily 0. No argv/environ/logs.
    fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:
        need(stat.S_ISREG(os.fstat(f.fileno()).st_mode))
        raw=f.read(cap+1)
        need(len(raw)<=cap,"kernel evidence exceeds safety bounds")
        return raw


def _bounded(directory, cap, match):
    out=[]
    with os.scandir(directory) as entries:
        for e in entries:
            if match.fullmatch(e.name):
                need(len(out)<cap,"kernel evidence exceeds safety bounds")
                out.append(e.name)
    return out


def _proc_start(proc):
    val=_at(proc/"stat",4096)
    head, sep, tail=val.rpartition(b") ")
    fields=tail.split()
    need(bool(sep) and head.startswith(proc.name.encode("ascii")+b" (")
         and len(fields)>19 and re.fullmatch(rb"[0-9]{1,20}",fields[19]))
    return fields[19]


def _proc_identity(proc):
    start=_proc_start(proc)
    cgroup=_at(proc/"cgroup",4096)
    links=tuple(os.readlink(proc/"ns"/k) for k in ("pid","mnt"))
    need(all(NS_LINK.fullmatch(v) and v.startswith(k+":") for k,v in zip(("pid","mnt"),links)))
    need(_proc_start(proc)==start,"PID was replaced during observation")
    return (start,cgroup,*links)


def _map_nodes(raw,nodes):
    seen=False; writable=False
    for line in raw.splitlines():
        # Consume only mapping metadata, never a pathname, memory contents or argv.
        cols=line.split(None,5)
        need(len(cols)>=5 and MAP.fullmatch(b" ".join(cols[:5])) is not None)
        maj,mn=cols[3].split(b":")
        if (int(maj,16),int(mn,16),int(cols[4])) in nodes:
            seen=True
            writable |= cols[1][1:2]==b"w" and cols[1][3:4]==b"s"
    return seen,writable


def _open_users(proc,nodes,budget,until):
    seen=False; writable=False
    for fd in _bounded(proc/"fd",budget,FD):
        budget-=1
        need(time.monotonic()<until,"exclusive writer observation timed out")
        f=proc/"fd"/fd
        try:
            a=f.stat()                       # target inode only, never descriptor data
        except FileNotFoundError:
            continue
        node=(os.major(a.st_dev),os.minor(a.st_dev),a.st_ino)
        if node in nodes:
            try:
                n=re.search(rb"(?m)^flags:\t([0-7]{1,16})$",_at(proc/"fdinfo"/fd,4096))
                need(n is not None and os.path.samestat(a,f.stat()),"SQLite descriptor changed")
            except FileNotFoundError as exc:
                raise Blocked("a SQLite descriptor disappeared while proving exclusivity") from exc
            seen=True
            writable |= (int(n[1],8)&os.O_ACCMODE) in (os.O_WRONLY,os.O_RDWR)
    return seen,writable,budget


def _exclusive_users(nodes, init, identity, until):
    """Require a positive writable FD/shared-map, and no SQLite accesses outside this cgroup."""
    holders=set(); remaining=MAX_FDS
    for p in _bounded(PROC,MAX_PIDS,PID):
        need(time.monotonic()<until,"exclusive writer observation timed out")
        proc=PROC/p
        fd=mapped=False
        try:
            start=_proc_start(proc)
            fd,writable,remaining=_open_users(proc,nodes,remaining,until)
            mapped,shared=_map_nodes(_at(proc/"maps",MAX_MAPS),nodes)
            if fd or mapped:
                proof=_proc_identity(proc)
                need(proof[0]==start and proof[1:]==identity[1:],
                     "foreign host process can access SQLite")
                if writable or shared:
                    holders.add(int(p))
        except (FileNotFoundError,ProcessLookupError):
            # A vanished PID without observed evidence can disappear harmlessly.
            # A changing filesystem view of a live PID is not evidence.
            need(not fd and not mapped and not proc.exists(),"process evidence changed while sampling")
    need(holders and _proc_identity(PROC/str(init))==identity,"no exact positive SQLite writer")
    return holders


def _host_kernel_views():
    views={}
    for line in _at(PROC/"self/mountinfo",4<<20).splitlines():
        details,sep,kind=line.partition(b" - ")
        cols=details.split()
        if sep and len(cols)>=6 and cols[4] in (b"/proc",b"/sys/fs/cgroup"):
            need(cols[4] not in views)
            views[cols[4]]=kind.split()[0]
    need(views=={b"/proc":b"proc",b"/sys/fs/cgroup":b"cgroup2"},"no independent kernel process and cgroup views")


def _writer_probe(nodes, pid, container, until):
    _host_kernel_views()
    need(type(pid) is int and 0 < pid < 2**31 and stock.exact(container,64))
    # Ubuntu systemd cgroup v2 Docker service. No substring, names of app
    # processes, Docker list alone, standalone namespace or cgroupfs fallback.
    cg="/system.slice/docker-"+container+".scope"
    view=_proc_identity(PROC/str(pid))
    need(view[1]==("0::"+cg+"\n").encode() and os.stat(PROC).st_uid==0)
    def members():
        rows=_at(CGROUP/cg.lstrip("/")/"cgroup.procs",131072).decode("ascii").splitlines()
        need(0<len(rows)<=MAX_PIDS and all(PID.fullmatch(x) for x in rows) and len(rows)==len(set(rows)))
        return set(map(int,rows))
    original=members()
    need(pid in original,"container init PID not enrolled in the exact cgroup")
    users=_exclusive_users(nodes,pid,view,until)
    need(users <= (original & members()) and _proc_identity(PROC/str(pid))==view,
         "SQLite owner or cgroup membership changed")
    return [container]


def _data_nodes(path):
    out={}
    for name in DB_FILES:
        p=path/name
        try:
            s=p.lstat()
        except FileNotFoundError:
            continue
        need(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and s.st_dev==path.stat().st_dev)
        out[name]=(s.st_dev,s.st_ino)
    need(DB in out and DB+"-journal" not in out,"database or rollback journal is not stable")
    return out


def _fixed_ro_receipt(data, ro):
    """For the fixed installed reader only; actual per-boot kernel state, never a self-asserted receipt."""
    if ro!=RO_VOLUME:return  # test-only low-level functions also exercise unrelated private read-only filesystems
    parent=ro.parent;s=parent.lstat()
    need(stat.S_ISDIR(s.st_mode) and s.st_uid==s.st_gid==0 and stat.S_IMODE(s.st_mode)==0o700
         and not {"system.posix_acl_access","system.posix_acl_default"}.intersection(os.listxattr(parent,follow_symlinks=False)))
    pin=trusted_file(Path("/etc/gfctl-v2-managed-hooks/workload-mirror/approved.json"),4096);grant=json_bytes(pin)
    actual=data.lstat()
    need(type(grant) is dict and grant.get("kind")=="gfctl-fixed-readonly-mirror/1"
         and grant.get("scope")=="local-read-only-no-writer-no-app-control" and grant.get("target")==str(ro)
         and grant.get("volume")==data.parent.name and (grant.get("source_dev"),grant.get("source_ino"))==(actual.st_dev,actual.st_ino)
         and os.path.samestat(actual,ro.lstat()) and os.statvfs(ro).f_flag&15==15)
    found=[]
    for line in _at(PROC/"self/mountinfo",4<<20).splitlines():
        p=line.split();need(len(p)>=10)
        if p[4]==os.fsencode(parent) or p[4].startswith(os.fsencode(parent)+b"/"):
            need(p[4]==os.fsencode(ro) and {b"ro",b"nosuid",b"nodev",b"noexec"}<=set(p[5].split(b",")) and p[0].isdigit())
            found.append(int(p[0]))
    boot=_at(PROC/"sys/kernel/random/boot_id",64).decode("ascii").strip()
    need(len(found)==1 and re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}",boot))
    expect={"kind":"gfctl-fixed-readonly-boot/1","boot":boot,"source_dev":actual.st_dev,"source_ino":actual.st_ino,
            "mount_id":found[0],"enrollment_sha256":sha(pin),"kernel_readonly":True}
    need(stock.canonical(json_bytes(trusted_file(parent/"boot.json",4096)))==stock.canonical(expect),
         "fixed workload mount has no exact receipt on this boot")


def _ro_schema(data, ro, nodes, until):
    # Require the *same* directory and file inodes through a kernel read-only
    # mount. SQLite with mode=ro on a root-writable mount is not this guarantee.
    def same_view():
        _fixed_ro_receipt(data,ro)
        for path in (data,ro):
            for d in (path,*path.parents):
                s=d.lstat()
                need(stat.S_ISDIR(s.st_mode) and not s.st_mode&0o022 and (d==path or s.st_uid==0))
        need(os.statvfs(ro).f_flag & os.ST_RDONLY and os.path.samestat(data.stat(),ro.stat())
             and _data_nodes(data)==_data_nodes(ro)==nodes
             and all(os.statvfs(ro/name).f_flag & os.ST_RDONLY for name in nodes),
             "fixed SQLite view is not read-only or exact")
    same_view()
    # SQLite can reuse a VFS SHM mapping owned by another connection in this
    # very process. Kernel ro on a new path alone does not revoke that mapping.
    names={(os.major(d),os.minor(d),i) for d,i in nodes.values()}
    self_proc=PROC/str(os.getpid())
    shared,_,_=_open_users(self_proc,names,MAX_FDS,until)
    mapped,_=_map_nodes(_at(self_proc/"maps",MAX_MAPS),names)
    need(not shared and not mapped,"the observer already holds SQLite descriptors or maps")
    with reader(ro/DB) as f:
        head=f.read(20)
    need(head[:16]==b"SQLite format 3\0" and head[18:20] in (b"\1\1",b"\2\2"))
    if head[18:20]==b"\2\2":
        need({DB+"-wal",DB+"-shm"} <= nodes.keys() and (ro/(DB+"-shm")).stat().st_size>0,
             "live WAL/SHM evidence is incomplete")
    with closing(ef._open(ro/DB)) as db:
        db.set_progress_handler(lambda: int(time.monotonic()>=until),1000)
        need(not ef.doctor_lock(db)["blocking"],"EF lock state is not safe")
        t=db.execute("SELECT type FROM main.sqlite_schema WHERE name='__EFMigrationsHistory'").fetchall()
        need(t==[("table",)])
        sizes=db.execute("SELECT count(*),coalesce(sum(length(CAST(sql AS BLOB))),0) FROM main.sqlite_schema").fetchone()
        need(0<sizes[0]<=8192 and 0<=sizes[1]<=8<<20)
        ids=[r[0] for r in db.execute('SELECT MigrationId FROM main."__EFMigrationsHistory" ORDER BY MigrationId COLLATE BINARY LIMIT 4097')]
        need(0<len(ids)<=4096 and all(type(v) is str and ef.ID.fullmatch(v) for v in ids)
             and ids==sorted(set(ids)), "EF migration history is not exact")
        out=(ef.history_stamp(ids),ef.schema_stamp(db))
    same_view()
    return out


def _guard(r):
    # Source-bound executable and both units; live enable/health and scheduler
    # drift are independently enforced by stock Workload and Control ingress.
    items=(r.GUARD_TIMER_UNIT,r.GUARD_SERVICE_UNIT,Path("/usr/local/libexec/gf3/gf3_guard.py"))
    for unit in items[:2]:
        seen=r.command("systemctl","show",unit.name,"--property=NeedDaemonReload,FragmentPath,DropInPaths")
        fields=[line.split("=",1) for line in seen.splitlines()]
        need(len(fields)==3 and all(len(row)==2 for row in fields)
             and dict(fields)=={"NeedDaemonReload":"no","FragmentPath":str(unit),"DropInPaths":""},
             "effective Guard unit differs from installed authority")
    need(r.timer_state()==(True,True))
    return native.digest([sha(trusted_file(p,2<<20)) for p in items])


def _installed_runtime(ctrl, q, current, *, full):
    p=ctrl.stock_preparer(); r=p.release
    want=q["image"]
    head=p.check_checkout()
    path,manifest=p.active_release()
    app=r.container("gf3-app"); nginx=r.container("nginx"); baseline=r.topology()
    need(head==manifest["sha"]==current["revision"]==want["release"]
         and type(manifest["baseline"]) is list and tuple(manifest["baseline"])==baseline
         and (baseline[0],baseline[2])==(q["network_id"],"gf3-data")
         and (app["Id"],app["Image"],app["State"]["StartedAt"],app["State"]["Running"])==
             (q["container"],want["runtime_image_id"],current["started_at"],True)
         and app["State"]["Running"] is True and app["State"]["Status"]=="running"
         and app["Config"]["Labels"]["org.opencontainers.image.revision"]==head
         and (nginx["Id"],nginx["Image"],nginx["State"]["Running"])==(q["nginx_id"],q["nginx_image"],True)
         and nginx["State"]["Running"] is True and current["container"]==app["Id"] and current["image"]==app["Image"]
         and [current[k] for k in ("mount_dev","mount_ino","db_dev","db_ino")]==q["data_inodes"]
         and sha(trusted_file(path/"compose.json",8<<20))==q["compose_sha256"]
         and r.git("rev-parse","--verify",head+"^{tree}").strip()==q["source_tree"] and _guard(r)==q["guard_sha256"])
    host=app["HostConfig"]
    need(host["Privileged"] is False and not host.get("CapAdd") and not host.get("PortBindings")
         and host.get("PidMode") in ("",None) and host.get("IpcMode") not in {"host"})
    db=r.maintenance_database("gf3-data")
    need(db==obs.DATA/DB)
    if full:
        need(lifecycle.sha(ctrl.workload()))
    r.docker_data_users(db,"gf3-data",{app["Id"]})
    return app["State"]["Pid"], nginx["State"]["StartedAt"], path


def read_restart_workload(ctrl, plan, current, phase, *, fds):
    """A fixed future Control callback. No mutation, mount creation, CLI or activation."""
    need(sys.platform=="linux" and os.geteuid()==os.getuid()==0)
    try:
        until=time.monotonic()+BUDGET
        ctrl._app_locks_held(fds)
        checked=lifecycle.checked_native(plan)
        req, now=checked["request_id"],int(time.time())
        need(checked["action"]=="restart" and phase in ("before","after")
             and native.checked_state(current)["state"]=="running"
             and checked["issued"]<=now
             and (phase=="after" or now<checked["expires"])
             and ((current==checked["before"]) if phase=="before" else
                  native.result_matches("restart",checked["before"],current))
             and current["boot"]==ctrl.boot_id())
        root=ctrl.load()
        need(root["owner"]=="v2")
        if root["active"] is not None:
            op=root["requests"].get(req,{})
            need(root["active"]==req and op["action"]=="app-restart" and op["target"]==native.digest(checked)
                 and op["generation"]==root["generation"] and op["boot"]==current["boot"]
                 and op["status"]==("running" if phase=="before" else "live-intent"))
        else:
            need(phase=="before" and req not in root["requests"])
        ingress=ctrl.current_v2_ingress()
        need(lifecycle.sha(ingress))
        key,pub=trusted_file(TRUST,512),trusted_file(PUBLISHER,512)
        q, expected, size, chain, src_hash, sig_hash = _signed_source(root["review"],
            blob=lambda filename, cap:trusted_file(ROOT/filename,cap), key=key,publisher=pub,now=now)
        need(q["machine"]==machine_binding(trusted_file(MACHINE,64)) and current==native.read_current())
        images._local(q["image"],size,chain,images._projection(q["image"]["runtime_image_id"]))
        running=_installed_runtime(ctrl,q,current,full=True)
        nodes=_data_nodes(obs.DATA)
        need(nodes[DB]==(current["db_dev"],current["db_ino"]))
        ef_history,schema=_ro_schema(obs.DATA,RO_VOLUME,nodes,until)
        need((ef_history,schema)==(expected,q["schema_sha256"]))
        identities={(os.major(d),os.minor(d),i) for d,i in nodes.values()}
        writers=_writer_probe(identities,running[0],current["container"],until)
        ctrl._app_locks_held(fds)
        need(_data_nodes(obs.DATA)==nodes and _installed_runtime(ctrl,q,current,full=False)==running
             and _ro_schema(obs.DATA,RO_VOLUME,nodes,until)==(ef_history,schema)
             and _writer_probe(identities,running[0],current["container"],until)==writers
             and current==native.read_current() and ctrl.load()==root and ctrl.boot_id()==current["boot"]
             and ctrl.current_v2_ingress()==ingress
             and q["machine"]==machine_binding(trusted_file(MACHINE,64))
             and key==trusted_file(TRUST,512) and pub==trusted_file(PUBLISHER,512)
             and src_hash==sha(trusted_file(ROOT/"source.json",32768))
             and sig_hash==sha(trusted_file(ROOT/"source.json.sig",2048)))
        observed=int(time.time())
        need(time.monotonic()<until and now<=observed<q["expires"])
        return {"kind":lifecycle.PROOF_KIND,"phase":phase,"boot":current["boot"],
                "native_sha256":native.digest(checked),"state_sha256":native.digest(current),
                "container":current["container"],"image":current["image"],"revision":current["revision"],
                "app_state":"running","nginx_id":q["nginx_id"],"nginx_image":q["nginx_image"],
                "network_id":q["network_id"],"guard_contract_sha256":q["guard_sha256"],
                "writer_ids":writers,"expected_ef":expected,"actual_ef":ef_history,
                "expected_schema":q["schema_sha256"],"actual_schema":schema,
                "observed":observed,"expires":min(observed+20,q["expires"])}
    except Blocked:
        raise
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError,sqlite3.Error,
            subprocess.SubprocessError) as exc:
        raise Blocked("no verified read-only production-type Restart workload") from exc
