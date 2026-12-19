"""Explicit synthetic host controls. None of these methods runs a system command.

Concrete Linux service control is a separate, fixed-unit adapter. These fixtures
exist so dangerous transitions, expiry, method choice and client UX can be tested
without exposing a host firewall, physical power control, timers or container runtime.
"""
from gfctl.contracts import digest
from gfctl.core.lab import Blocked, Recovery, atomic_json, read_private


class ControlLab:
    supported={"maintenance-on":"enabled","maintenance-off":"disabled","container-restart":"restarted",
               "nginx-restart":"restarted","reboot":"rebooted","shutdown":"off","power-on":"on",
               "cleanup":"clear-listed-expired-surrogates"}
    initial={"kind":"SyntheticHostControl","power":"on","boot":1,"maintenance":False,
             "container_restarts":0,"nginx_restarts":0,"expired_entries":[],
             "protected_entries":["last-good","restore-proof"],"generation":0,"last_operation":None}
    def __init__(self,root):
        self.path=root/"work"/"host-control-fixture.json"
        self.root=root

    def observe(self):
        val=read_private(self.path) if self.path.is_file() else dict(self.initial)
        if (val.get("kind")!="SyntheticHostControl" or val.get("power") not in {"on","off"}
            or type(val.get("boot")) is not int or type(val.get("maintenance")) is not bool):
            raise Recovery("unknown fixture controller state")
        return val

    def _provider(self):
        # No autodetection. Explicit separate fixture represents the external management plane.
        p=self.root/"work"/"controller-fixture.json"
        return p.is_file() and read_private(p)=={"kind":"detached-fixture-controller","network":"none","capabilities":["power-on"]}

    def target(self,action,marker):
        s=self.observe()
        if action=="power-on":
            if not self._provider():
                raise Blocked("external power-on unavailable; no independent lab provider configured")
            if s["power"]!="off":raise Blocked("synthetic host already on")
        elif s["power"]!="on":
            raise Blocked("synthetic host is offline; requires an independent controller")
        if action=="shutdown" and not self._provider():
            raise Blocked("shutdown requires an independent synthetic recovery/power-on provider")
        return {"host_id":marker["host_id"],"instance":marker["instance"],"component":"fixture-control-only",
                "state":self.supported[action],"source":"no host, service or real data affected"}

    def execute(self,action,op,target):
        s=self.observe()
        if action=="maintenance-on":s["maintenance"]=True
        elif action=="maintenance-off":s["maintenance"]=False
        elif action=="container-restart":s["container_restarts"]+=1
        elif action=="nginx-restart":s["nginx_restarts"]+=1
        elif action=="reboot":s["boot"]+=1
        elif action=="shutdown":s["power"]="off"
        elif action=="power-on":s["power"]="on";s["boot"]+=1
        elif action=="cleanup":
            # Never removes files. A separate verified vault retention plan owns physical cleanup.
            if set(s["expired_entries"]) & set(s["protected_entries"]):raise Recovery("protected fixture in candidate list")
            s["expired_entries"]=[]
        else:raise Blocked("unknown fixed fixture action")
        s.update(generation=s["generation"]+1,last_operation=op,last_target=target)
        atomic_json(self.path,s)
        return {"source":"isolated control model; no host command executed","effect":self.supported[action]}

    def reconcile(self,op,target):
        s=self.observe()
        return s["last_operation"]==op and s.get("last_target")==target

    def view(self,key):
        s=self.observe()
        mapping={"server status":{"power":s["power"],"boot":s["boot"],"external_power_on":"available" if self._provider() else "unavailable"},
                 "maintenance status":{"active":s["maintenance"]},"nginx status":{"restarts":s["nginx_restarts"]},
                 "container list":{"containers":[{"id":"fixture-app","restarts":s["container_restarts"]}]},
                 "container show":{"id":"fixture-app","restarts":s["container_restarts"]}}
        return mapping.get(key)
