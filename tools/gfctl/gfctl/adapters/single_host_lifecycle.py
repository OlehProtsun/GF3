"""Fixed same-container lifecycle adapter. Only a managed worker may call it.

There is deliberately no command-line entrypoint and no startup integration.
A separately admitted same-host controller must hold its live operation lock,
verify the signed persisted intent, single writer, and current EF/release
agreement before supplying the independently bound operation here.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import time

from gfctl.adapters.installed_identity import boot_id
from gfctl.adapters.postboot_sources import run
from gfctl.adapters.single_host_observation import APP, DATA, inventory, tls_health, volume
from gfctl.core.lab import Blocked, Recovery

SELECT = ("/usr/bin/docker","-H","unix:///var/run/docker.sock","container")
FMT = ('{{.Id}}|{{.Image}}|{{index .Config.Labels "org.opencontainers.image.revision"}}'
       '|{{.State.Status}}|{{.State.StartedAt}}|{{.HostConfig.RestartPolicy.Name}}|'
       '{{range .Mounts}}{{if eq .Destination "/data"}}'
       '{{.Type}},{{.Name}},{{.Source}},{{.RW}};{{end}}{{end}}')
ACTIONS = {"start":("exited","running"),"stop":("running","exited"),"restart":("running","running")}
ID = re.compile(r"[0-9a-f]{64}")
REV = re.compile(r"[0-9a-f]{40}")
REQ = re.compile(r"[0-9a-f]{32}")
STAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]{8,18}Z")
IDENTITY = ("boot","container","image","revision","mount_dev","mount_ino","db_dev","db_ino","restart_policy")
STATE = {*IDENTITY,"state","started_at"}
PLAN = {"kind","action","request_id","issued","expires","before"}
HEALTH_FIELDS = ("https_reachable","gf3_db_health","private_health")
HEALTH_WINDOW = 75.0
HEALTH_INTERVAL = 2.5
HEALTH_ATTEMPTS = 30


def need(ok):
    if not ok:
        raise Blocked("same-host application identity, effect or consent is not verified")


def checked_state(doc):
    need(type(doc) is dict and doc.keys()==STATE)
    need(type(doc["container"]) is str and ID.fullmatch(doc["container"]) and
         type(doc["image"]) is str and doc["image"].startswith("sha256:") and ID.fullmatch(doc["image"][7:]) and
         type(doc["revision"]) is str and REV.fullmatch(doc["revision"]) and
         type(doc["boot"]) is str and re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}",doc["boot"]) and
         all(type(doc[k]) is int and doc[k]>0 for k in ("mount_dev","mount_ino","db_dev","db_ino")) and
         doc["restart_policy"]=="unless-stopped" and doc["state"] in {"running","exited"} and
         type(doc["started_at"]) is str and STAMP.fullmatch(doc["started_at"]) is not None)
    return doc


def read_current():
    value=run([*SELECT,"inspect","--format",FMT,"--",APP],limit=1024)
    parts=value.rstrip("\n").split("|")
    need(value.count("\n")==1 and value.endswith("\n") and len(parts)==7 and
         parts[6]==f"volume,gf3-data,{DATA},true;")
    v=volume()
    db=(v.path/"SQLite.db").lstat()
    need(stat.S_ISREG(db.st_mode) and db.st_nlink==1 and db.st_dev==v.identity["mount_device"])
    return checked_state(
        {"boot":boot_id(),"container":parts[0],"image":parts[1],"revision":parts[2],
         "state":parts[3],"started_at":parts[4],"restart_policy":parts[5],
         "mount_dev":v.identity["mount_device"],"mount_ino":v.identity["mount_inode"],
         "db_dev":db.st_dev,"db_ino":db.st_ino})


def review(action, request_id, before, *, now):
    need(type(action) is str and action in ACTIONS and type(request_id) is str and REQ.fullmatch(request_id))
    need(type(now) is int and 0<now<2**53-91 and checked_state(before)["state"]==ACTIONS[action][0])
    return {"kind":"gfctl-v2-same-host-lifecycle/1","action":action,"request_id":request_id,
            "issued":now,"expires":now+90,"before":dict(before)}


def digest(plan):
    return hashlib.sha256(json.dumps(plan,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()


def fixed_argv(action, container):
    need(type(action) is str and action in ACTIONS and type(container) is str and ID.fullmatch(container))
    # Never let Docker's default grace period silently turn a normal stop
    # into SIGKILL. A timed-out client is unresolved, never an excuse to retry.
    grace = ["--signal=SIGTERM","--timeout=-1"] if action in ("stop","restart") else []
    return [*SELECT,action,*grace,"--",container]


def docker_effect(argv):
    need(type(argv) is list and len(argv) in (len(SELECT)+3,len(SELECT)+5) and
         argv==fixed_argv(argv[len(SELECT)],argv[-1]))
    res=subprocess.run(argv,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                       env={"PATH":"/usr/bin:/bin","HOME":"/nonexistent","LC_ALL":"C"},
                       cwd="/",timeout=75,check=False)
    if res.returncode:
        raise Recovery("same-host lifecycle result must be reconciled; do not retry")

def result_matches(action,before,after):
    checked_state(after)
    if any(before[k]!=after[k] for k in IDENTITY) or after["state"]!=ACTIONS[action][1]:
        return False
    if action=="stop":
        return after["started_at"]==before["started_at"]
    return after["started_at"]!=before["started_at"]


def stock_health(now):
    # The HTTP listener may answer before Docker publishes its next HEALTHCHECK.
    # Do not terminate an irreversible Start/Restart as failed during that gap.
    app, nginx = inventory()
    if not (app[2]=="running" and app[5]=="healthy" and nginx[2]=="running"):
        return {k: {"value":"pending"} for k in HEALTH_FIELDS}
    return tls_health(now)


def verify_readiness(after, current, health, clock):
    # docker start/restart acknowledges the daemon before GF3 is ready.
    # Retry only bounded observations while the controller retains its lease.
    deadline = time.monotonic() + HEALTH_WINDOW
    for attempt in range(HEALTH_ATTEMPTS):
        if time.monotonic() >= deadline:
            break
        signals = health(clock())
        need(type(signals) is dict and type(signals.get("https_reachable")) is dict
             and all(type(signals.get(k,{})) is dict for k in HEALTH_FIELDS))
        if current()!=after:
            raise Recovery("application identity changed during health readback; never replay")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        if all(signals.get(k,{}).get("value")=="ok" for k in HEALTH_FIELDS):
            return
        if attempt + 1 < HEALTH_ATTEMPTS:
            time.sleep(min(HEALTH_INTERVAL,remaining))
    raise Recovery("application health was not confirmed after the effect; never replay")


def apply(plan, approved, lock_and_record_effect, *, clock=time.time,
          current=read_current, invoke=docker_effect, health=stock_health):
    """Call only from the fixed enrolled worker; not a public operation surface.

    lock_and_record_effect must independently recover its signed plan and auth,
    verify exclusive same-host admission, and persist the one-shot effect boundary.
    It returns nothing. This adapter does not take generic argv, arbitrary paths,
    optional execution flags, or an instruction to replay an ambiguous action.
    """
    need(sys.platform=="linux" and os.geteuid()==0)
    need(type(plan) is dict and plan.keys()==PLAN and
         plan==review(plan["action"],plan["request_id"],plan["before"],now=plan["issued"]) and
         type(approved) is str and ID.fullmatch(approved) and approved==digest(plan))
    now=clock()
    need(plan["issued"]<=now<plan["expires"] and current()==plan["before"])
    action,request_id,deadline=plan["action"],plan["request_id"],plan["expires"]
    before=dict(checked_state(plan["before"]))
    # The controller owns error/ambiguous state after its durable boundary.
    lock_and_record_effect(request_id,approved)
    try:
        # Even with a valid locked receipt, bind again immediately before effect.
        if current()!=before or not clock()<deadline or digest(plan)!=approved:
            raise Recovery("application identity changed after the effect boundary")
        invoke(fixed_argv(action,before["container"]))
        after=current()
        if not result_matches(action,before,after):
            raise Recovery("application lifecycle readback ambiguous; never replay")
        if action!="stop":
            verify_readiness(after,current,health,clock)
    except Recovery:
        raise
    except (OSError,ValueError,TypeError,KeyError,Blocked,subprocess.SubprocessError) as exc:
        raise Recovery("same-host lifecycle readback ambiguous; never replay") from exc
    return {"kind":"gfctl-v2-same-host-lifecycle-result/1","request_id":request_id,
            "action":action,"state":after["state"],"native_readback_sha256":digest(after),"image_unchanged":True,
            "database_inode_unchanged":True,"network_or_guard_changed_by_adapter":False}
