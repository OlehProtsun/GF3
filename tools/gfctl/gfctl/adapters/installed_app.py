"""Read real independently observed guest containers. The runner has neither root nor a Docker socket."""
import json
import re
import subprocess
import time
from pathlib import Path
from datetime import datetime, timedelta, timezone
from gfctl.contracts import digest, record
from gfctl.core.lab import Blocked, Recovery, atomic_json, read_private
from gfctl.adapters.installed_identity import boot_id, guest, trusted_file
from gfctl.adapters.installed_image_receipt import evidence

OBSERVATION=Path("/run/gfctl-lab/observation.json")
UNIT="gfctl-lab-app.service"
OBSERVER="gfctl-lab-observe.service"
SYSTEMCTL="/usr/bin/systemctl"
VERBS={"app-start":"start","app-stop":"stop","app-restart":"restart"}
TARGETS={"app-start":"running","app-stop":"stopped","app-restart":"running","observe-health":"observed"}
# Long bounded, read-only qualification observation: 26 actual observations over 125 s, no forced OK.
SAMPLE_COUNT=26
SAMPLE_INTERVAL=5
MAX_AGE_NS=15_000_000_000

def observation(conf,boot,*,after=0):
    doc=json.loads(trusted_file(OBSERVATION)); current=time.monotonic_ns()
    if type(doc) is not dict or (type(doc.get("format")) is not int or doc["format"]!=2) or any(doc.get(k)!=conf[k] for k in ("host_id","run_id","instance","machine_id")) or doc.get("boot_id")!=boot:
        raise Blocked("external observation identity mismatch")
    stamp=doc.get("observed_monotonic_ns")
    if type(stamp) is not int or not after<stamp<=current or current-stamp>MAX_AGE_NS:
        raise Blocked("missing fresh independent container observation")
    app=doc.get("app")
    evidence(app)
    if (type(app) is not dict or type(app.get("state")) is not str or app["state"] not in {"running","stopped"}
        or not re.fullmatch("[0-9a-f]{64}",str(app.get("container_id")))
        or not isinstance(app.get("started_at"),str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]+Z",app["started_at"])
        or type(app.get("healthy")) is not bool or type(doc.get("proxy_healthy")) is not bool):
        raise Blocked("container image, lifecycle identity or health unavailable")
    return doc

def fixed_unit(verb,unit,timeout):
    if (unit,verb) not in {(UNIT,x) for x in VERBS.values()}|{(OBSERVER,"start")}:
        raise Blocked("no such allowed unit operation")
    subprocess.run([SYSTEMCTL,"--system","--no-ask-password",verb,unit],check=True,
        stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,stdin=subprocess.DEVNULL,
        timeout=timeout,env={"LANG":"C","PATH":"/usr/bin:/bin"})

class InstalledApp:
    supported=TARGETS
    def __init__(self,root):
        self.root=root
        self.receipt=root/"work"/"observed-gf-effect.json"

    def live(self,*,after=0):
        return observation(guest(),boot_id(),after=after)

    def fresh_after(self,after):
        # The narrow root observer reads the guest runtime; no fixture nor stored success can qualify.
        due=time.monotonic()+8
        while True:
            fixed_unit("start",OBSERVER,7)
            try:return self.live(after=after)
            except Blocked:
                if time.monotonic()>=due:raise
                time.sleep(.25)

    def available(self,name):
        self.live()

    def observe(self):
        d=self.live()
        return {"source":"independent guest container and loopback probes","app":d["app"]["state"],
                "container_id":d["app"]["container_id"],**evidence(d["app"]),
                "started_at":d["app"]["started_at"],"healthy":d["app"]["healthy"],"proxy_healthy":d["proxy_healthy"]}

    def preconditions(self):
        c=guest()
        return {"boot_id":boot_id(),"registry_digest":digest(c),"v1_shared_lock":"same guest deploy lock",
                "machine_id":c["machine_id"],"run_id":c["run_id"],"vm_uuid":c["vm_uuid"]}

    def target(self,action,marker):
        current=self.observe()
        if (action=="app-start" and current["app"]!="stopped" or action=="app-stop" and current["app"]!="running"
                or action=="app-restart" and current["app"]!="running"):
            raise Blocked("wrong initial container state; no effect requested")
        return {"host_id":marker["host_id"],"instance":marker["instance"],"component":"gf3-app",
                "state":TARGETS[action],"container_id":current["container_id"],**evidence(current),"identity_format":2,
                "previous_start":current["started_at"],"action":action}

    def execute_job(self,action,op,target,progress):
        if type(target) is not dict or target.get("identity_format")!=2:raise Blocked("unversioned installed operation target")
        approved=evidence(target)
        if action=="observe-health":
            start=time.monotonic()
            for n in range(SAMPLE_COUNT):
                remain=start+n*SAMPLE_INTERVAL-time.monotonic()
                if remain>0: time.sleep(remain)
                now=time.monotonic_ns()
                d=self.fresh_after(now)
                if d["app"]["container_id"]!=target["container_id"] or evidence(d["app"])!=approved:
                    raise Recovery("target changed during observation")
                progress("health-observation",{"sample":n+1,"observed_monotonic_ns":d["observed_monotonic_ns"],
                        "state":d["app"]["state"],"private_health":d["app"]["healthy"],"proxy_health":d["proxy_healthy"]})
            after=d
        else:
            if action not in VERBS or target.get("action")!=action:raise Blocked("no such approved fixed action")
            before=self.live()["app"]
            if (before["container_id"]!=target.get("container_id") or evidence(before)!=approved
                    or before["state"]!=("stopped" if action=="app-start" else "running")
                    or before["started_at"]!=target.get("previous_start")):
                raise Blocked("installed container or qualified image changed before effect")
            now=time.monotonic_ns()
            fixed_unit(VERBS[action],UNIT,90)
            due=time.monotonic()+35
            while True:
                after=self.fresh_after(now)
                if self.matches(after,target): break
                if time.monotonic()>=due: raise Recovery("new container incarnation or expected health not observed")
                time.sleep(1)
        if not self.matches(after,target): raise Recovery("qualified target readback unavailable")
        atomic_json(self.receipt,{"format":2,"operation":op,"target":target,"boot_id":boot_id(),"receipt":after})
        return {"format":2,"source":"guest container inspection and private/proxy health",
                "health":{"private":after["app"]["healthy"],"proxy":after["proxy_healthy"]},
                "observed_state":after["app"]["state"],**approved,
                "image_digest":approved["platform_digest"]}  # Common release summary always means the platform.

    @staticmethod
    def matches(d,t):
        if type(d) is not dict or type(t) is not dict or d.get("format")!=2 or t.get("identity_format")!=2:return False
        if type(t.get("action")) is not str or t["action"] not in TARGETS or t.get("state")!=TARGETS[t["action"]]:return False
        a=d.get("app")
        try:
            if evidence(a)!=evidence(t):return False
        except Blocked:return False
        if a.get("container_id")!=t.get("container_id"):return False
        if t["action"]=="observe-health": return True
        if a["state"]!=t["state"]: return False
        if t["state"]=="running":
            return a["healthy"] and d["proxy_healthy"] and a["started_at"]!=t["previous_start"]
        return not a["healthy"] and not d["proxy_healthy"]

    def reconcile(self,op,target):
        if not self.receipt.exists():return False
        receipt=read_private(self.receipt)
        if type(receipt) is not dict or receipt.get("format")!=2 or receipt.get("operation")!=op or receipt.get("target")!=target or receipt.get("boot_id")!=boot_id():
            return False
        # The runner's checkpoint is only a correlation hint; independently re-read actual target.
        d=self.live()
        old=receipt.get("receipt")
        return (type(old) is dict and old.get("format")==2 and type(old.get("app")) is dict
                and self.matches(old,target) and self.matches(d,target) and d["app"]["started_at"]==old["app"].get("started_at"))

def snapshot(root):
    c=guest(); stamp=None
    try:
        raw=InstalledApp(root).live(); app=raw["app"]
        age=(time.monotonic_ns()-raw["observed_monotonic_ns"])/1e9
        stamp=(datetime.now(timezone.utc)-timedelta(seconds=max(0,age))).isoformat()
        values={"app_state":app["state"],"private_health":app["healthy"],"proxy_health":raw["proxy_healthy"],
                "containers_running":int(app["state"]=="running")}
    except (Blocked,OSError,ValueError,TypeError):
        values=dict.fromkeys(("app_state","private_health","proxy_health","containers_running"))
    signals={k:{"source":"independent guest container observer","value":v,"unit":None,
                "observed_at":stamp if v is not None else None,"quality":"fresh" if v is not None else "unavailable",
                "error":None if v is not None else "fresh qualified guest receipt unavailable"} for k,v in values.items()}
    return record("StatusSnapshot",host_id=c["host_id"],environment="lab",signals=signals)
