"""Opt-in controller for inactive readiness after an actual stock B private F restore."""
from __future__ import annotations

import json
import time
from pathlib import Path
from datetime import datetime, timezone

from gfctl.adapters import cold_selection_claim as claim, cutover_authority as ca
from gfctl.contracts import canonical,digest
import readiness as r

TAG="GFCTL_D05_NATIVE_INACTIVE_STEP"
ENROLL="gfctl-disposable-inactive-key-enrollment/1"


def now():
    return datetime.now(timezone.utc)


def before_fence(a):
    # This is the actual running synthetic source, never a caller-provided pid
    # or pathname. The prior stock KVM guard already restricted these handles.
    a.hardware()
    return int(a.pidfile.read_text()),[(p.stat().st_dev,p.stat().st_ino) for p in (a.root,a.data)]


# On the independent KVM host, only lstat original inodes in root custody.
# This helper never opens the disk and only operates under the fixed LAB temp root.
ROOT_CUSTODY=r"""
import json,pathlib,re,stat,sys
run=sys.argv[1]
if not re.fullmatch("[a-f0-9]{32}",run):raise SystemExit(3)
p=pathlib.Path("/home/runner/work/_temp")/("gfctl-dr-fenced-"+run)
s=p.lstat()
if not stat.S_ISDIR(s.st_mode) or s.st_uid!=0 or stat.S_IMODE(s.st_mode)!=0o700:raise SystemExit(3)
out=[]
for n in ("os.qcow2","data.raw"):
 x=(p/n).lstat()
 if not stat.S_ISREG(x.st_mode) or x.st_uid!=0 or x.st_nlink!=1 or stat.S_IMODE(x.st_mode)!=0o400:raise SystemExit(3)
 out.append([x.st_dev,x.st_ino])
print(json.dumps(out))
"""


def current_fence(k,a,b,c,custody,initial):
    pid,inodes=initial
    k.require(type(pid) is int and pid>1 and a.p is None and not Path("/proc",str(pid)).exists()
              and not a.root.exists() and not a.data.exists(),"original A still available")
    k.require(custody=={"source_power":"killed-by-hypervisor","old_endpoint_reachable":False,
                      "source_disks_in_root_custody":2,"source_can_reopen_original_disks":False,
                      "source_tap_disabled":True,"source_disk_uuid":a.disk},"unexpected earlier physical custody")
    res=k.sudo("/usr/bin/python3","-IB","-c",ROOT_CUSTODY,a.runid)
    k.require(json.loads(res.stdout)==[list(v) for v in inodes],"original A disk inodes not in protected custody")
    link=json.loads(k.sudo("ip","-n",k.NS,"-j","link","show",a.tap).stdout)
    k.require(len(link)==1 and link[0]["ifname"]==a.tap and "UP" not in link[0]["flags"]
              and b.guest("target-delivery-held")=={"delivery_denied":True}
              and c.guest("sink-result")=={"deliveries":[]},"a route or delivery hold changed")
    k.verify_net()


def guest(k,w,vm,verb,data=None,*,allow_policy=False):
    cmd=w.guest(vm.role,verb,vm.runid,vm.vm,vm.disk,inactive=True)
    raw=k.packed(data) if data is not None else None
    k.require(raw is None or len(raw)<=65536,"fixed inactive fixture frame too big")
    z=vm.ssh(cmd,blob=raw,check=False,timeout=185)
    if allow_policy:
        # This is an exact new-purpose refusal, not SSH disconnect or generic fixture failure.
        k.require(z.returncode==3 and not z.stdout and z.stderr==b"GFCTL_D05_INACTIVE_POLICY_REFUSED\n",
                  "missing exact inactive authorization refusal")
        return None
    k.require(z.returncode==0 and 0<len(z.stdout)<=16384,"no exact inactive fixture observation")
    y=ca.unique_json(z.stdout)
    k.require(type(y) is dict,"invalid inactive fixture observation")
    return y


def run(k,w,a,b,c,site,rid,custody,baseline,stock,prior_proof,role,wait_stage):
    k.require(w.matches(w.SHORT,stock.get("restore_operation_id")),"no stock F operation")
    op=stock["restore_operation_id"]
    # New branch, new empty B root latch. No reliance on a past Actions receipt.
    req={"request_id":rid}
    view=guest(k,w,b,"inactive-view",req)
    bind=view.get("binding")
    k.require(type(bind) is dict and set(bind)==r.NATIVE_BIND.keys()
              and all(w.matches(p,bind[q]) for q,p in r.NATIVE_BIND.items()) and view.get("files")==2
              and bind["status_sha256"]==digest(stock) and bind["request_id"]==rid
              and bind["source_vm_uuid"]==a.vm and bind["source_disk_uuid"]==a.disk
              and bind["destination_vm_uuid"]==b.vm and bind["restore_operation_id"]==op
              and bind["restore_receipt_sha256"]==stock["restore_receipt_sha256"]
              and bind["restore_event_sha256"]==stock["restore_event_sha256"]
              and stock["writer_authorized"] is False,"local installed B actor and pinned SSH disagree")
    k.require(role(b,"status",rid)==stock,"B stock restore role changed")
    pubdata=guest(k,w,c,"inactive-key")
    pub=w.decoded(pubdata["promotion_public"],4096)
    claim.der(pub)
    k.require(claim.der(pub)!=claim.der(site.pub),"site must not own the readiness signer")
    current_fence(k,a,b,c,custody,baseline)
    print(TAG,"stock-b-and-fence-reconfirmed",flush=True)
    enrollment=canonical({"kind":ENROLL,"scope":r.NATIVE_SCOPE,"binding_sha256":digest(bind),
                         "key_sha256":ca.sha(pub),"storage_vm_uuid":c.vm,"storage_disk_uuid":c.disk,
                         "issued_at":now().isoformat()})
    en=guest(k,w,b,"inactive-enroll",req|{"promotion_public":w.encode(pub),"enrollment":w.encode(enrollment),
                                       "signature":w.encode(site.sign(enrollment))})
    k.require(en=={"enrolled":True,"key_sha256":ca.sha(pub),"binding_sha256":digest(bind)},"promotion key not independently bound")
    current_fence(k,a,b,c,custody,baseline)
    # First requested effect is after a separate signed current fence. No old F
    # stage grant is reused. The promotion signer in C never exports its key.
    fence=canonical({"kind":r.FENCE,"scope":r.NATIVE_SCOPE,"binding_sha256":digest(bind),
                     "observations":r.OBSERVED,"observed_at":now().isoformat()})
    wire={"fence":w.encode(fence),"fence_sig":w.encode(site.sign(fence))}
    # Deliberately wrong signed purpose: blocked before the durable latch.
    # Run before asking C for its short-lived grant; never replay a real effect.
    refuse=canonical({"kind":r.GRANT,"scope":"no-readiness-permission","binding":bind,"fence_sha256":ca.sha(fence),
                      "issued_at":now().isoformat(),"expires_at":now().isoformat()})
    guest(k,w,b,"inactive-probe",req|wire|{"grant":w.encode(refuse),"grant_sig":w.encode(site.sign(refuse))},allow_policy=True)
    k.require(guest(k,w,b,"inactive-view",req)==view,"B boot or primary changed before independent grant")
    # Obtain fresh physical evidence AFTER all slower B status reads and the deliberate refusal.
    started=time.monotonic()
    current_fence(k,a,b,c,custody,baseline)
    k.require(time.monotonic()-started<=10,"physical custody observation did not finish within freshness budget")
    fence=canonical({"kind":r.FENCE,"scope":r.NATIVE_SCOPE,"binding_sha256":digest(bind),
                     "observations":r.OBSERVED,"observed_at":now().isoformat()})
    wire={"fence":w.encode(fence),"fence_sig":w.encode(site.sign(fence))}
    decision=guest(k,w,c,"inactive-authorize",wire|{"binding":bind})
    grant=w.decoded(decision["grant"],16384)
    ca.verify_bytes(grant,w.decoded(decision["grant_sig"],64),pub)
    parsed=r.fields(grant,{"kind","scope","binding","fence_sha256","issued_at","expires_at"})
    k.require(parsed["kind"]==r.GRANT and parsed["scope"]==r.NATIVE_SCOPE and r.exact(parsed["binding"],bind)
              and parsed["fence_sha256"]==ca.sha(fence),"C returned unrelated readiness authority")
    print(TAG,"independent-inactive-grant-observed",flush=True)
    terminal=guest(k,w,b,"inactive-probe",req|wire|decision)
    k.require(set(terminal)=={"inactive_receipt_sha256","binding_sha256","files"} and terminal.get("files")==2
              and terminal.get("binding_sha256")==digest(bind) and w.matches(w.HEX,terminal["inactive_receipt_sha256"]),
              "no intact private inactive mount proof")
    # Real worker restart only, not normal GF3 startup, no repeat mount.
    re=b.ssh("sudo -n systemctl restart gfctl-lab.service",check=False,timeout=24)
    k.require(re.returncode==0 and wait_stage(b,rid,op)==stock
              and guest(k,w,b,"inactive-history",req)==terminal and guest(k,w,b,"inactive-view",req)==view,
              "inactive receipt changed after worker restart")
    current_fence(k,a,b,c,custody,baseline)
    k.require(prior_proof["writer"] is prior_proof["delivery_runtime"] is False,"unexpected stock writer")
    print(TAG,"historical-inactive-proof-reconnected",flush=True)
    receipt={"status":"PASS","candidate":w.CANDIDATE,"wheel_sha256":w.WHEEL,
             "stock_private_f_sha256":stock["restore_receipt_sha256"],"inactive_receipt_sha256":terminal["inactive_receipt_sha256"],
             "physical_host_count":1,"physically_fenced_A":True,"promotion_key_separate":True,"stock_B_restore_actor":True,
             "readonly_mount_and_no_retained_view":True,"immutable_H":True,"business_primary_unchanged":True,
             "delivery_count":0,"files":terminal["files"],"root_baseline_descriptor_only":True,
             "historical_after_worker_restart":True,"wrong_grant_refused_before_latch":True,
             "application_activated":False,"writer_lease":False,"route_released":False,"stock_stage3":False,"complete_D05":False}
    print("GFCTL_D05_NATIVE_INACTIVE_RECEIPT "+json.dumps(receipt,sort_keys=True),flush=True)
