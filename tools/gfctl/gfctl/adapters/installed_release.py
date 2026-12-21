"""Unprivileged release adapter. The peer can request fixed plans, never a unit, command, argument or path."""
from concurrent.futures import ThreadPoolExecutor, TimeoutError as Pending
from pathlib import Path
import socket
import stat
import threading
import time
from gfctl.adapters.channel import read_frame, send_frame, peer_uid
from gfctl.core.lab import Blocked, Recovery
from gfctl.contracts import digest

SOCKET="/run/gfctl-lab-release.sock"
ACTIONS=("deploy","rollback","release-rehearse","maintenance-on","maintenance-off")
_cache_lock=threading.Lock()
_cap_cache=(0,{})

def exchange(request):
    import grp
    s=Path(SOCKET).lstat()
    if (not stat.S_ISSOCK(s.st_mode) or stat.S_IMODE(s.st_mode)!=0o660 or s.st_uid!=0
            or s.st_gid!=grp.getgrnam("gfctl-runner").gr_gid):
        raise Blocked("release socket does not belong to the independently enrolled runner")
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as conn:
        conn.settimeout(1800 if request["verb"]=="apply" else 1.65 if request["verb"]=="storage-docker-view" else 4 if request["verb"]=="storage-protected-images" else 15)
        conn.connect(SOCKET)
        if peer_uid(conn)!=0:raise Blocked("root-owned release broker required")
        send_frame(conn,request); reply=read_frame(conn)
    if set(reply)=={"value"}:return reply["value"]
    if reply.get("code")==6:raise Recovery("inspect the exact release job; no implicit replay")
    raise Blocked("verified release evidence or capability unavailable")

class InstalledRelease:
    supported=ACTIONS
    def __init__(self,action,call=None):
        if action not in ACTIONS:raise Blocked("unknown fixed release action")
        self.action=action;self.call=call or exchange;self.view=None

    def available(self,name):
        if self.action!=name:raise Blocked("wrong action")
        # Capability refresh may use one short common snapshot; plan/consent/apply NEVER reuse it.
        global _cap_cache
        if self.call is not exchange:self.observe();return
        with _cache_lock:
            if time.monotonic()>=_cap_cache[0]:
                try:offers=self.call({"verb":"offers"})
                except (Blocked,OSError):offers={}
                _cap_cache=(time.monotonic()+4,offers)
            if _cap_cache[1].get(name) is not True:raise Blocked("no fresh verified release capability")

    def observe(self):
        self.view=self.call({"verb":"peek","action":self.action})
        if set(self.view)!={"current","target","preconditions"}:raise Blocked("invalid release preflight")
        return self.view["current"]

    def target(self,action,marker):
        if action!=self.action or not self.view or self.view["target"].get("host_id")!=marker["host_id"] or self.view["target"].get("instance")!=marker["instance"]:
            raise Blocked("release plan belongs to another action or enrollment")
        return self.view["target"]

    def risks(self):
        return [{"deploy":"Stops the current GF writer, takes a fenced recovery point, verifies/migrates the same database, then starts the signed image.",
                 "rollback":"Stops GF and replaces only the image. Never restores the database. The previous image must prove it can serve the current schema.",
                 "release-rehearse":"Runs the candidate on a fresh isolated copy. The enrolled writer remains online.",
                 "maintenance-on":"Stops the enrolled GF writer and keeps it stopped until a newly approved exit.",
                 "maintenance-off":"Opens the enrolled writer only after verifying the same volume, schema, release and boot."}[self.action]]
    def preconditions(self):
        return dict(self.view["preconditions"])

    def execute_approved(self,plan,op,progress):
        request={"verb":"apply","action":self.action,"operation":op,"plan":plan,"approved":digest(plan)}
        # The socket handler is owned by systemd, not by SSH or this monitoring future.
        seen=None
        with ThreadPoolExecutor(max_workers=1) as worker:
            pending=worker.submit(self.call,request)
            while True:
                try:return pending.result(timeout=4)
                except Pending:
                    if pending.done():return pending.result()
                try:s=self.call({"verb":"status","operation":op})
                except (Blocked,OSError):continue
                if s and s.get("phase")!=seen:
                    seen=s["phase"];progress(seen,{"action":self.action,"root_checkpoint":seen,"writes":s.get("writes","unknown")})

    def writes_may_have_resumed(self,op):
        # This is a conservative boundary, not evidence that the container is healthy or even running.
        state=self.call({"verb":"status","operation":op})
        return (type(state) is dict and state.get("phase") in ("WRITES_MAY_RESUME","COMPLETED")
                and state.get("writes")=="may_resume")

    def failed_without_live_effect(self,op,target):
        return self.call({"verb":"no-live-effect","action":self.action,"operation":op,"target":target}) is True

    def review(self,op,target):
        outcome=self.call({"verb":"review","action":self.action,"operation":op,"target":target})
        if outcome not in ("completed","no-effect","unknown"):raise Blocked("unknown release review outcome")
        return outcome

    def reconcile(self,op,target):
        out=self.call({"verb":"reconcile","action":self.action,"operation":op,"target":target})
        return out is True
