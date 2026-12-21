"""Controller -> installed restore-role CLI. No sudo, arbitrary host, user command or writer rights."""
from __future__ import annotations
import hashlib
import os
from pathlib import Path
import re
import selectors
import subprocess
import tempfile
import time

from gfctl.adapters import qualified_hosts as hosts
from gfctl.adapters.cutover_authority import unique_json
from gfctl.contracts import canonical, digest, validate
from gfctl.core.lab import Blocked, Recovery, private_path

HEX=r"[0-9a-f]{64}"
ID=r"[0-9a-f]{32}"
COPY=r"gf-[0-9a-f]{32}"


def require(ok, message):
    if not ok:
        raise Recovery(message)


def command(verb, *, copy=None, request=None, pin=None):
    """Only these immutable templates may traverse SSH's remote command channel."""
    if verb=="plan" and re.fullmatch(COPY,str(copy)) and request is pin is None:
        return ["/usr/local/bin/gfctl-v2","offsite","restore-plan","--backup-id",copy,"--json"]
    if verb=="submit" and re.fullmatch(COPY,str(copy)) and re.fullmatch(r"move-[a-f0-9]{32}",str(request)) and re.fullmatch(HEX,str(pin)):
        return ["/usr/local/bin/gfctl-v2","offsite","restore","--backup-id",copy,"--request-id",request,"--confirm",pin,"--json"]
    if verb=="show" and copy is pin is None and re.fullmatch(r"move-[a-f0-9]{32}",str(request)):
        return ["/usr/local/bin/gfctl-v2","ops","show",request,"--json"]
    raise Blocked("unknown fixed installed restore operation")


def bounded_cli(argv, payload, home):
    with tempfile.TemporaryFile(dir=home) as inp:
        inp.write(payload); inp.seek(0)
        with subprocess.Popen(argv,stdin=inp,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                  shell=False,cwd=home,env={"HOME":str(home),"LANG":"C","PATH":"/usr/bin:/bin"}) as p:
            deadline=time.monotonic()+18
            buf=bytearray()
            try:
                with selectors.DefaultSelector() as sel:
                    sel.register(p.stdout,selectors.EVENT_READ)
                    while True:
                        if not sel.select(max(0,deadline-time.monotonic())): raise TimeoutError("installed restore channel timeout")
                        data=os.read(p.stdout.fileno(), min(4096,32769-len(buf)))
                        if not data: break
                        buf.extend(data)
                        require(len(buf)<=32768,"installed service reply exceeds limit")
                require(p.wait(timeout=max(0,deadline-time.monotonic()))==0,"installed service declined or lost its reply; never replay")
                return unique_json(buf)
            finally:
                if p.poll() is None: p.kill()


class InstalledPeer:
    def __init__(self, root, row, home):
        self.root,self.row,self.home=root,row,home

    def call(self,verb, *, copy=None,request=None,pin=None,payload=None):
        remote=command(verb,copy=copy,request=request,pin=pin)
        mod=hosts.source_controller()
        proof=hosts.load_receipt(mod,self.root,self.row["host"],"planned-move")
        require(digest(proof)==self.row["receipt_sha256"],"destination SSH receipt changed")
        key=private_path(hosts.proof_path(self.root,self.row["host"]).parent/"id_gfctl_restore_operator")
        ssh=hosts.trusted_code(Path("/usr/bin/ssh"))
        with tempfile.TemporaryDirectory(dir=self.home) as scratch:
            known=Path(scratch)/"known_hosts"
            known.write_text(f"[127.0.0.1]:{proof['port']} {proof['host_key']}\n",encoding="ascii")
            known.chmod(0o600)
            opts=["BatchMode=yes","StrictHostKeyChecking=yes","IdentitiesOnly=yes","IdentityAgent=none",
                  "GlobalKnownHostsFile=/dev/null","UserKnownHostsFile="+str(known),"ProxyCommand=none",
                  "ProxyJump=none","ControlMaster=no","ControlPath=none","ClearAllForwardings=yes","ForwardAgent=no",
                  "PermitLocalCommand=no","ConnectionAttempts=1","ConnectTimeout=5","LogLevel=ERROR"]
            argv=[str(ssh),"-T","-F","/dev/null",*[arg for option in opts for arg in ("-o",option)],
                  "-i",str(key),"-p",str(proof["port"]),"gfctl-restore-operator@127.0.0.1",*remote]
            return bounded_cli(argv,canonical(payload) if payload is not None else b"",scratch)


def preflight(peer,plan,backup_id):
    """Read the real installed role and its independently enrolled rehearsal point BEFORE taking down A."""
    a,b=plan["current"]["vms"]
    require(re.fullmatch(COPY,str(backup_id)),"no rehearsal recovery ID")
    review=peer.call("plan",copy=backup_id)
    p=validate(review["plan"]); t=p["target"]; selection=t.get("selection") or {}
    require(p["environment"]=="lab" and p["action"]=="offsite-restore" and p["host_id"]==b["host"]
            and t.get("host_id")==b["host"] and t.get("backup_id")==backup_id and review.get("digest")==digest(p)
            and t.get("state")=="restore-selected-to-fresh-volume" and t.get("manifest")==b["backup_manifest_sha256"]
            and selection.get("source_vm_uuid")==a["uuid"] and selection.get("recovery_vm_uuid")==b["uuid"],
            "destination's installed restore role or rehearsal enrollment is not ready; leave source untouched")


def restore(peer,rid,plan,point,*,wait=time.sleep,timer=time.monotonic):
    """Submit exactly once, then follow read-only journal to verified bytes, not just ACCEPTED."""
    a,b=plan["current"]["vms"]
    require(isinstance(point,dict) and re.fullmatch(COPY,str(point.get("backup_id"))) and
            all(re.fullmatch(HEX,str(point.get(k))) for k in ("snapshot","repository_id","backup_manifest_sha256")),
            "independent final source point lacks a stable snapshot, inventory or manifest")
    copy=point["backup_id"]
    review=peer.call("plan",copy=copy)
    p=validate(review["plan"]); pin=digest(p); t=p["target"]; select=t.get("selection",{})
    require(p["action"]=="offsite-restore" and p["environment"]=="lab" and p["host_id"]==b["host"] and
            t.get("host_id")==b["host"] and t.get("state")=="restore-selected-to-fresh-volume" and
            t.get("component")=="independent-storage-recovery" and pin==review.get("digest") and
            t.get("manifest")==point["backup_manifest_sha256"] and t.get("backup_id")==copy and
            t.get("repository")==point["repository_id"] and
            all(select.get(k)==v for k,v in {"source_host":a["host"],"source_vm_uuid":a["uuid"],
                "recovery_host":b["host"],"recovery_vm_uuid":b["uuid"],"snapshot":point["snapshot"],
                "manifest":point["backup_manifest_sha256"],"backup_id":copy,"repository_id":point["repository_id"],
                "image_digest":a["image_digest"],**{k:point[k] for k in ("source_disk_uuid","storage_disk_uuid",
                    "storage_vm_uuid","source_instance","captured_at")}}.items()),"installed target selection is not the final independently captured source point")
    request="move-"+hashlib.sha256(canonical([rid,plan["consent"]["review_digest"],"private-offsite-restore"])).hexdigest()[:32]
    ack=peer.call("submit",copy=copy,request=request,pin=pin,payload=p)
    op=ack.get("operation_id")
    require(re.fullmatch(ID,str(op)) and ack.get("request_id")==request,"installed submission was not acknowledged; never replay")
    end=timer()+600
    while timer()<end:
        show=peer.call("show",request=request)
        require(show.get("operation_id")==op and show.get("request_id")==request,"installed journal returned a different operation")
        if show.get("terminal") is not True:
            require(show.get("state") in {"ACCEPTED","RUNNING"},"unrecognized installed job state")
            wait(1); continue
        ev=show.get("event") or {}; result=ev.get("result") or {}
        require(show.get("state")=="SUCCEEDED" and not ev.get("detail_omitted") and
                ev.get("phase")=="succeeded" and ev.get("checkpoint")=="observed-effect" and
                ev.get("operation_id")==op and ev.get("request_id")==request and
                all(type(result.get(k)) is type(v) and result[k]==v for k,v in
                    {"action":"offsite-restore","backup":copy,"snapshot":point["snapshot"],"stage":"VERIFIED",
                     "manifest":point["backup_manifest_sha256"],"private_volume":"independent-"+op,
                     "application_started":False,"independent_lab_disk":True}.items()) and
                all(type(result.get(k)) is int and result[k]>0 for k in ("bytes","files")),
                "readback did not prove a separate, verified private restore; no writer release")
        return {"restore_operation_id":op,"restored_private_volume":result["private_volume"],
                "restore_event_sha256":digest(ev),"restore_plan_sha256":pin}
    raise Recovery("installed restore still active or unknown; inspect by stable request ID, never resubmit")
