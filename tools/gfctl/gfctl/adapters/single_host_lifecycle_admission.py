"""One-host, fixed enrolled app policy and truthful running/stopped readback.

No enroll/repair/bootstrap; no alternate repository/endpoint, environment flag,
caller-supplied receipt or generic Docker action. The existing Control owns
the durable single-writer lease. Qualification and admission remain distinct.
"""
from __future__ import annotations

import ipaddress
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

from gfctl.adapters import single_host_lifecycle as native, single_host_lifecycle_workload as w
from gfctl.adapters import single_host_lifecycle_cold as cold, single_host_lifecycle_control as control
from gfctl.adapters import single_host_rollback as rollback
from gfctl.adapters.installed_identity import trusted_file

SPEC={"kind":w.NS+"/2","scope":"single-host-verified-app-state-observation-only","write_authorized":False}
SOURCE=w.ROOT/"managed"
STARTUP=Path("/etc/gfctl-v2-managed-hooks/startup")
STARTUP_KEY=w.PUBLISHER.parent/"startup-qualification"
STARTUP_PRINCIPAL="gf3-managed-startup-publisher"
STARTUP_NS="gf3-single-host-startup-qualification-v1"
STARTUP_FIELDS={"kind","before","target","before_schema","expected_schema","before_history","expected_history","normal",
                "release_image_id","release_tree","platform_digest","config_digest","id_semantics","rootfs_sha256"}


def need(v,why="managed GF3 lifecycle state was not verified"):
    w.need(v,why)


def startup_record(pub):
    """Only the committed, existing publisher key and startup namespace; no local-derived schema or rootfs."""
    key=trusted_file(STARTUP_KEY,512)
    w.images._match_existing_key(key,pub,STARTUP_PRINCIPAL,STARTUP_NS,
                                 "gf3-hook-publisher","gf3-same-host-managed-hooks-publisher-v1")
    raw=trusted_file(STARTUP/"qualification.json",16384)
    w.images._signed_bytes(raw,key,trusted_file(STARTUP/"qualification.json.sig",8192),STARTUP_NS,STARTUP_PRINCIPAL)
    d=w.json_bytes(raw)
    need(type(d) is dict and d.keys()==STARTUP_FIELDS and d["kind"]=="gf3-startup-observed-qualification/1"
         and d["normal"]=="observed-existing-enrolled-volume-verify-only"
         and all(w.stock.exact(d[k],40) for k in ("before","target","release_tree"))
         and all(w.stock.exact(d[k],64) for k in ("before_schema","expected_schema","before_history","expected_history","rootfs_sha256")))
    # Startup's installed producer emits bare 64-hex (gf3_same_host_control.read_startup_site),
    # whereas the OCI source requires an algorithm-qualified digest. Never accept another prefix/algorithm.
    image={"release":d["target"],"runtime_image_id":d["release_image_id"],"id_semantics":d["id_semantics"],
           "platform_digest":d["platform_digest"],"config_digest":d["config_digest"],
           "rootfs_chain_sha256":"sha256:"+d["rootfs_sha256"]}
    w.images.evidence(image)
    return d,image,w.sha(raw)


def startup_qualification(q,expected,pub):
    d,image,mark=startup_record(pub)
    need(q["image"]==image and (q["source_tree"],q["schema_sha256"],expected)==
         (d["release_tree"],d["expected_schema"],d["expected_history"]),
         "no exact independently qualified verify-only startup for this release")
    return mark


def _persisted_marker_mounts(host):
    """A stopped container has no mount namespace. Inspect the daemon's next-start spec, not just Mounts."""
    targets={"/run/gfctl/"+n:str(STARTUP/n) for n in rollback.ENROLLED}
    binds=host.get("Binds") or []
    need(type(binds) is list and all(type(b) is str and len(b.split(":")) in (2,3) and b.split(":")[1]=="/data" for b in binds))
    specs=host.get("Mounts")
    need(type(specs) is list and all(type(x) is dict and type(x.get("Target")) is str for x in specs))
    by={x["Target"]:x for x in specs}
    need(len(by)==len(specs) and set(targets)<=set(by)<=set(targets)|{"/data"})
    for target,source in targets.items():
        spec=by[target]; opts=spec.get("BindOptions") or {}
        need(spec.get("Type")=="bind" and spec.get("Source")==source and spec.get("ReadOnly") is True
             and type(opts) is dict and set(opts)<={"Propagation","CreateMountpoint"} and
             opts.get("Propagation","") in ("","rprivate") and opts.get("CreateMountpoint",False) is False)


def runtime_policy(app,schema,volume,source,markers, *, compose):
    """Fixed typed data below either independently verified role. Never launches a container."""
    cfg=app["Config"];host=app["HostConfig"]
    need(cfg["Entrypoint"]==["dotnet","WebApi.dll"] and cfg.get("Cmd") in ([],None) and
         app["Path"]=="dotnet" and app["Args"]==["WebApi.dll"] and cfg["WorkingDir"]=="/app"
         and cfg["User"] not in ("","0","root") and cfg.get("StopSignal") in (None,"","SIGTERM","15")
         and host["AutoRemove"] is False and not host.get("VolumesFrom"))
    target={p["Destination"]:p for p in app["Mounts"]}
    need(target.get("/data",{}).get("Source")==str(source))
    for n in ("enrolled-generation","enrolled-volume"):
        row=target.get("/run/gfctl/"+n,{})
        need(row.get("Source")==str(markers/n) and row.get("RW") is False)
    need(markers==STARTUP)
    rollback._compose_mounts(compose,volume)
    _persisted_marker_mounts(host)
    if app["State"]["Running"] is True:
        return rollback._app_policy(app,schema,volume)  # real PID, cgroup, kernel RO mounts/inodes
    exit_stamp(app)  # no inference from a missing PID, restart, OOM or a killed process
    return rollback._recorded_app_policy(app,schema,volume)  # read_data must still physically seal the volume


def read_topology(app,nginx,bridge,baseline,network,running):
    expected={app["Id"],nginx["Id"]} if running else {nginx["Id"]}
    need(type(bridge["Containers"]) is dict and set(bridge["Containers"])==expected and
         bridge["Name"]==network and bridge["Id"]==baseline[0] and bridge["Driver"]=="bridge" and
         app["HostConfig"]["NetworkMode"]==network)
    ip=ipaddress.ip_network(baseline[1],strict=True)
    native_cidrs=[ipaddress.ip_network(x["Subnet"],strict=True) for x in bridge["IPAM"]["Config"] if "Subnet" in x]
    need([x for x in native_cidrs if x.version==4]==[ip] and ip.is_private)
    for item in (nginx,app):
        peers=item["NetworkSettings"]["Networks"]
        need(type(peers) is dict and set(peers)=={network})
        info=peers[network]
        if item is app and not running:
            # Docker detaches the live endpoint on a manual stop; the configured
            # network survives. Never reinterpret an absent nginx peer as this case.
            need(info.get("NetworkID") in ("",bridge["Id"]) and info.get("EndpointID") in (None,"")
                 and info.get("IPAddress") in (None,""))
        else:
            need(info["NetworkID"]==bridge["Id"] and w.stock.exact(info["EndpointID"],64) and
                 bridge["Containers"][item["Id"]]["EndpointID"]==info["EndpointID"] and
                 ipaddress.ip_address(info["IPAddress"]) in ip)


def exit_stamp(app):
    s=app["State"]
    need(s["Running"] is False and s["Status"]=="exited" and type(s["Pid"]) is int and s["Pid"]==0
         and type(s["ExitCode"]) is int and s["ExitCode"]==0 and s["OOMKilled"] is False
         and s["Error"]=="" and s["Dead"] is False and s["Restarting"] is False and s["Paused"] is False
         and type(s["FinishedAt"]) is str and native.STAMP.fullmatch(s["FinishedAt"])
         and not s["FinishedAt"].startswith("0001-") and s["StartedAt"]!=s["FinishedAt"],
         "GF3 did not record an unambiguous clean exit")
    return s["FinishedAt"]


def runtime(ctrl,q,current,full):
    p=ctrl.stock_preparer();r=p.release
    path,manifest=p.active_release();head=p.check_checkout()
    base=manifest["baseline"];a=q["image"];running=current["state"]=="running"
    db=r.maintenance_database("gf3-data")
    app=r.container("gf3-app");nginx=r.container("nginx");s=app["State"]
    persisted=trusted_file(path/"compose.json",8<<20)
    need(type(base) is list and len(base)==3 and base[2]=="gf3-data" and base[0]==q["network_id"]
         and head==manifest["sha"]==current["revision"]==a["release"] and
         w.sha(persisted)==q["compose_sha256"] and
         r.git("rev-parse","--verify",head+"^{tree}").strip()==q["source_tree"] and db==w.obs.DATA/w.DB and
         db.stat().st_ino==current["db_ino"] and (path/"guard-enabled").is_file() and
         [current[k] for k in ("mount_dev","mount_ino","db_dev","db_ino")]==q["data_inodes"] and
         current["container"]==app["Id"]==q["container"] and current["image"]==app["Image"]==a["runtime_image_id"] and
         s["Running"] is running and s["Status"]==current["state"] and s["StartedAt"]==current["started_at"] and
         s["Dead"] is False and s["Restarting"] is False and s["Paused"] is False and
         app["Config"]["Labels"]["org.opencontainers.image.revision"]==head and
         nginx["State"]["Running"] is True and nginx["Id"]==q["nginx_id"] and nginx["Image"]==q["nginx_image"] and
         nginx["HostConfig"]["RestartPolicy"]["Name"]=="unless-stopped" and w._guard(r)==q["guard_sha256"])
    bridge,=r.docker_json("network","inspect",r.NETWORK)
    read_topology(app,nginx,bridge,base,r.NETWORK,running)
    policy=runtime_policy(app,q["schema_sha256"],base[2],db.parent,STARTUP,compose=w.json_bytes(persisted))
    pid=s["Pid"]; finished=None
    if running:
        need(type(pid) is int and 0<pid<2**31 and s.get("Health",{}).get("Status")=="healthy")
        if full: need(control.sha(ctrl.workload()))
    else:
        finished=exit_stamp(app)
    r.docker_data_users(db,base[2],{app["Id"]})
    # Nginx start timestamp must be unchanged during the operation, not across
    # a deliberate OS reboot. The clean-stop seal below represents GF3 only.
    runtime_sha=native.digest({"policy":policy,"nginx_started":nginx["State"]["StartedAt"],
                               "nginx_id":nginx["Id"],"nginx_image":nginx["Image"],"network":bridge["Id"]})
    return {"pid":pid,"finished":finished,"runtime":runtime_sha,"policy":policy}


def stopped_data(current,source,mirror,runtime,until):
    """Reusable observation, not an action plan: exact clean exit and independently sealed last committed bytes."""
    need(current["state"]=="exited" and runtime["pid"]==0 and type(runtime["finished"]) is str
         and native.STAMP.fullmatch(runtime["finished"]))
    nodes=w._data_nodes(source);need(nodes[w.DB]==(current["db_dev"],current["db_ino"]))
    hist,schema,volume=cold.inspect(source,mirror,until)
    need(w._data_nodes(source)==nodes)
    seal=native.digest({"kind":"gfctl-v2-clean-stopped-app/1","volume":volume,"container":current["container"],
                "image":current["image"],"revision":current["revision"],"started":current["started_at"],
                "finished":runtime["finished"],"policy":runtime["policy"]})
    return hist,schema,seal


def read_data(plan,current,phase, *, source,mirror,runtime,until):
    """Shared local physical proof below an already validated PROD or isolated LAB role.
    Caller cannot supply a writer, DB rows or a backup manifest in lieu of live readback."""
    nodes=w._data_nodes(source)
    need(nodes[w.DB]==(current["db_dev"],current["db_ino"]))
    if current["state"]=="exited":
        hist,schema,sealed=stopped_data(current,source,mirror,runtime,until)
        writers=[]
    else:
        need(runtime["finished"] is None)
        identities={(os.major(d),os.minor(d),ino) for d,ino in nodes.values()}
        writers=w._writer_probe(identities,runtime["pid"],current["container"],until)
        hist,schema=w._ro_schema(source,mirror,nodes,until)
        if plan["action"]=="stop" and phase=="before":
            # Never knowingly stop GF3 when the matching cold verification
            # couldn't even fit on this host. No data are copied in this check.
            files=cold.source_view(source,mirror)
            cold.scratch_budget(sum(f[2] for n,f in files.items() if n in w.DB_FILES),root=cold.SCRATCH)
        need(writers==w._writer_probe(identities,runtime["pid"],current["container"],until))
        sealed=None
    need(w._data_nodes(source)==nodes)
    return hist,schema,writers,sealed


def state_binding(ctrl,plan,current,phase,fds):
    ctrl._app_locks_held(fds)
    native_plan=control.checked_native(plan)
    a=native_plan["action"];req=native_plan["request_id"];now=int(time.time())
    need(a in native.ACTIONS and phase in ("before","after") and native.checked_state(current) and
         native_plan["issued"]<=now and (phase=="after" or now<native_plan["expires"]) and
         (native_plan["before"]==current if phase=="before" else native.result_matches(a,native_plan["before"],current))
         and current["boot"]==ctrl.boot_id())
    root=ctrl.load()
    need(root["owner"]=="v2")
    if root["active"] is None:
        need(phase=="before" and req not in root["requests"])
    else:
        row=root["requests"].get(req,{})
        need(root["active"]==req and row["action"]=="app-"+a and row["target"]==native.digest(plan)
             and row["boot"]==current["boot"] and row["generation"]==root["generation"]
             and row["status"]==("running" if phase=="before" else "live-intent"))
    return root


def from_inputs(plan,current,phase, *, facts,hist,schema,writers,seal,runtime,expires):
    observed=int(time.time())
    need(observed<expires and hist==facts["history"] and schema==facts["schema"])
    return {"kind":control.MANAGED_KIND,"phase":phase,"boot":current["boot"],"native_sha256":native.digest(plan),
            "state_sha256":native.digest(current),"container":current["container"],"image":current["image"],
            "revision":current["revision"],"app_state":current["state"],"nginx_id":facts["nginx_id"],
            "nginx_image":facts["nginx_image"],"network_id":facts["network_id"],"guard_contract_sha256":facts["guard"],
            "writer_ids":writers,"expected_ef":facts["history"],"actual_ef":hist,"expected_schema":facts["schema"],
            "actual_schema":schema,"runtime_sha256":runtime["runtime"],"stop_seal":seal,
            "observed":observed,"expires":min(observed+20,expires)}


STOP_RESERVE=30*60  # Keep time for a separately reviewed Start, not a promise about the duration of a stop.


def check_stop_window(plan,phase,source_expires,now):
    if phase=="before" and plan["action"]=="stop" and source_expires-now<STOP_RESERVE:
        raise control.RenewBeforeStop("less than 30 minutes remain on the lifecycle endorsement; renew before stopping GF3")


def read_managed_workload(ctrl,plan,current,phase,*,fds):
    """Fixed stock reader; no test identities, cloud contacts, or alternate trust authority."""
    need(sys.platform=="linux" and os.geteuid()==os.getuid()==0)
    try:
        until=time.monotonic()+w.BUDGET
        root=state_binding(ctrl,plan,current,phase,fds)
        ingress=ctrl.current_v2_ingress()
        need(control.sha(ingress))
        key,pub=trusted_file(w.TRUST,512),trusted_file(w.PUBLISHER,512)
        now=int(time.time())
        blob=lambda n,cap:trusted_file(SOURCE/n,cap)
        q,expected,size,chain,src,sig=w._signed_source(root["review"],blob=blob,key=key,publisher=pub,now=now,spec=SPEC)
        check_stop_window(plan,phase,q["expires"],now)
        need(q["machine"]==w.machine_binding(trusted_file(w.MACHINE,64)) and native.read_current()==current)
        qual=startup_qualification(q,expected,pub)
        w.images._local(q["image"],size,chain,w.images._projection(current["image"]))
        initial=runtime(ctrl,q,current,True)
        hist,schema,writers,seal=read_data(plan,current,phase,source=w.obs.DATA,mirror=w.RO_VOLUME,runtime=initial,until=until)
        need(runtime(ctrl,q,current,False)==initial and current==native.read_current()
             and ctrl.current_v2_ingress()==ingress and state_binding(ctrl,plan,current,phase,fds)==root and
             key==trusted_file(w.TRUST,512) and pub==trusted_file(w.PUBLISHER,512) and
             q["machine"]==w.machine_binding(trusted_file(w.MACHINE,64)) and qual==startup_qualification(q,expected,pub) and
             src==w.sha(blob("source.json",32768)) and sig==w.sha(blob("source.json.sig",2048)) and time.monotonic()<until)
        check_stop_window(plan,phase,q["expires"],int(time.time()))
        return from_inputs(plan,current,phase,facts={"history":expected,"schema":q["schema_sha256"],
            "nginx_id":q["nginx_id"],"nginx_image":q["nginx_image"],"network_id":q["network_id"],
            "guard":q["guard_sha256"]},hist=hist,schema=schema,writers=writers,seal=seal,runtime=initial,expires=q["expires"])
    except w.Blocked:
        raise
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError,sqlite3.Error,subprocess.SubprocessError) as exc:
        raise w.Blocked("no verified fixed single-host application lifecycle evidence") from exc
