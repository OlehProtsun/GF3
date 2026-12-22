"""Hosted Ubuntu KVM controller-to-B fixture for one signed private F stage. No cutover."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import secrets
import shutil
import stat
import subprocess
import sys
import time
import uuid

H=Path(__file__).resolve().parent
LAB=H.parent
sys.path.insert(0,str(H))
import wire as w
sys.path.insert(0,str(LAB/"kvm_disk_loss"))
import controller as k
sys.path.insert(0,str(LAB/"kvm_withheld"))
from withheld import extra
from checks import distinct_points


def now():
    return datetime.now(timezone.utc)


def json_reply(result,label):
    k.require(result.returncode==0 and 0<len(result.stdout)<=65536,label+" failed")
    value=json.loads(result.stdout)
    k.require(type(value) is dict,label+" invalid reply")
    return value


class StageFailure(RuntimeError):
    """One typed failure after the signed gates, not permission to retry."""


@contextmanager
def stage_detail(step):
    i=w.DETAILS.index(step)
    try:
        yield
    except Exception as exc:
        reason=(exc.args[0] if isinstance(exc,StageFailure) and len(exc.args)==1 and type(exc.args[0]) is str
                else "ssh-timeout" if isinstance(exc,(TimeoutError,subprocess.TimeoutExpired)) else "unexpected")
        print("GFCTL_D05_NATIVE_DETAIL",step,reason if reason in w.DETAIL_REFUSALS[i] else "unexpected",flush=True)
        raise
    else:
        print("GFCTL_D05_NATIVE_DETAIL",step,w.DETAIL_OK[i],flush=True)


def guest(vm,verb,body=None):
    cmd=w.guest(vm.role,verb,vm.runid,vm.vm,vm.disk)
    blob=k.packed(body) if body is not None else None
    k.require(blob is None or len(blob)<=65536,"oversized typed guest stimulus")
    result=vm.ssh(cmd,blob=blob,check=False,timeout=185)
    if verb=="stage-data" and result.returncode:
        if result.returncode==3:
            fixed=w.GUEST_CODES | {24:"receipt-readback-refused",25:"verifier-unavailable"}
            reason=next((v for code,v in fixed.items() if result.stderr==f"GFCTL_D05_READBACK_REFUSED {code}\n".encode()),
                        "guest-readback-refused")
        else:reason=w.SSH_CODES.get(result.returncode,"guest-readback-refused")
        raise StageFailure(reason)
    return json_reply(result,verb)


def role(vm,verb,rid,pin=None,*,denied=False,diagnostic=False):
    k.require(vm.role=="b","operator may only address the pinned receiver")
    result=vm.ssh(w.operator(verb,rid,pin),role=True,check=False,timeout=22)
    if denied:
        k.require(result.returncode==3 and 0<len(result.stdout)<=8192,"missing precise role policy refusal")
        out=json.loads(result.stdout)
        k.require(out.get("code")==3 and out.get("error")=="Request blocked by lab policy; inspect identity, state and role."
                  and not out.get("restore_operation_id"),"connection or dependency failure is not policy proof")
        return out
    if diagnostic and result.returncode:
        raise StageFailure(w.SSH_CODES.get(result.returncode,"invalid-response"))
    return json_reply(result,"installed "+verb)


class Site:
    def __init__(self):
        self.home=k.T/"private-stage-site-ed25519"
        self.home.mkdir(mode=0o700)
        self.key=self.home/"site-key.pem"
        k.run("/usr/bin/openssl","genpkey","-algorithm","ED25519","-out",self.key)
        self.key.chmod(0o600)
        self.pub=k.run("/usr/bin/openssl","pkey","-in",self.key,"-pubout").stdout

    def sign(self,raw):
        p=self.home/(w.pin(raw)+".json")
        k.write(p,raw)
        signature=k.run("/usr/bin/openssl","pkeyutl","-sign","-rawin","-inkey",self.key,"-in",p).stdout
        k.require(len(signature)==64,"not a fixed site signature")
        return signature


def journal_failure(b,op,state):
    # One actor-bound, read-only view, only after an observed terminal failure.
    # Never echo event fields or infer more than the exact allowlisted outcome.
    fallback="failed-no-effect" if state=="FAILED_NO_EFFECT" else "recovery-required"
    try:
        result=b.ssh(w.stage_event(op),role=True,check=False,timeout=22)
        head=json_reply(result,"existing private-stage journal")
        if head.get("operation_id")!=op or head.get("terminal") is not True:return fallback
        if state=="RECOVERY_REQUIRED" and head.get("state") in {"SUCCEEDED","RECONCILED"}:
            return "independent-receipt-refused"
        event=head.get("event") or {};detail=event.get("result") or {}
        if (head.get("state")==state and event.get("phase")==("recovery" if state=="RECOVERY_REQUIRED" else "failed-no-effect")
                and detail.get("action")=="private-move-restore"):
            return w.JOURNAL_CODES.get(detail.get("reason"),fallback)
    except Exception:
        pass
    return fallback


def wait_stage(b,rid,expected_op,*,diagnostic=False):
    end=time.monotonic()+360
    while time.monotonic()<end:
        status=role(b,"status",rid,diagnostic=diagnostic)
        k.require(status.get("restore_operation_id")==expected_op and status.get("writer_authorized") is False,
                  "changed request id, run or writer scope")
        if status["state"]=="PRIVATE_STAGED":
            k.require(status.get("data_only") is True
                      and all(w.matches(w.HEX,status.get(key)) for key in ("restore_event_sha256","restore_receipt_sha256")),
                      "accepted acknowledgment is not sealed private readback")
            return status
        if diagnostic and status.get("state") in {"FAILED_NO_EFFECT","RECOVERY_REQUIRED"}:
            raise StageFailure(journal_failure(b,expected_op,status["state"]))
        k.require(status["state"] in {"ACCEPTED","RUNNING"},"private stage interrupted; never replay")
        time.sleep(1)
    raise StageFailure("status-deadline")


def main(*,inactive=False):
    phase="guard"
    k.require(w.admissible(os.environ,inactive=inactive) and os.geteuid()!=0 and not Path("/opt/gf").exists()
              and os.environ.get("GITHUB_WORKSPACE")==str(k.REPO) and k.PLANNED,"isolated headed Ubuntu KVM runner only")
    k.require(k.T.is_dir() and not k.T.is_symlink() and k.T.stat().st_uid==os.geteuid() and (k.T/"media").is_dir()
              and not (k.T/"a").exists() and shutil.disk_usage(k.T).free>5000<<20,"wrong or reused preparation")
    k.require(all((k.STOCK/name).is_file() for name in ("a-only.iso","b-only.iso")),"missing disjoint seed/runtime media")
    checkout=k.REPO/"candidate"
    k.require(k.run("git","-C",checkout,"rev-parse","HEAD").stdout.decode().strip()==w.CANDIDATE,"wrong exact candidate")
    wheel,=(k.T/"media").glob("gfctl-*-py3-none-any.whl")
    k.require(k.sha(wheel)==w.WHEEL,"wrong exact wheel")
    sys.path.insert(0,str(checkout/"tools/gfctl"))
    from gfctl.adapters import cold_selection_claim as claim, cutover_authority as ca, host_fence_channel as fc
    from gfctl.adapters import host_restore_peer as peer, private_move_restore as move
    from gfctl.contracts import canonical,digest,utc

    k.authenticated_image()
    k.network()
    sign_id,sign_pub=k.provision_signing()  # Stock installed software only; different from site and C Ed25519 authority.
    k.tls(k.T,"192.0.2.13");cert=(k.T/"tls.crt").read_text()
    run=uuid.uuid4().hex;inst=uuid.uuid4().hex
    user="gfctl-append-"+run;hp=secrets.token_urlsafe(34);rp=secrets.token_urlsafe(34)
    ht=k.run("htpasswd","-niB",user,bytes_=(hp+"\n").encode()).stdout.decode()
    operator_key=k.newkey(k.T/"restore")
    site=Site()
    seed=dict(native_private_stage=True,stage_wheel_sha256=w.WHEEL,stage_site_public=w.encode(site.pub),withheld=True)
    if inactive:
        seed["native_inactive_readiness"]=True
        sys.path.insert(0,str(LAB/"kvm_readiness"))
        import controller_readiness as ready
    env=dict(user=user,http_password=hp,repo_password=rp,ca=cert,planned=True,workload="stock-r3-three-guest",**seed)
    a=k.VM("a",run,dict(env,source_instance=inst))
    b=k.VM("b",run,dict(env,gpg_public=sign_pub,restore_ssh_pub=operator_key))
    c=k.VM("storage",run,dict(user=user,htpasswd=ht,repo_password=rp,ca=cert,tls_key=(k.T/"tls.key").read_text(),**seed))
    def mark(name):
        nonlocal phase
        phase=name
        print("GFCTL_D05_NATIVE_PHASE",phase,flush=True)
    def matches(source,own):
        k.require(all(own[x]==source[x] for x in ("backup","manifest","snapshot")) and own["backup_type"]=="full-dr"
                  and own["repository"]==store["repository"],"source and independently observed Restic point differ")
    def final_args(point):
        return dict(backup_id=point["backup"],backup_manifest_sha256=point["manifest"],repository_id=point["repository"],
                    snapshot=point["snapshot"],source_disk_uuid=a.disk,storage_vm_uuid=c.vm,storage_disk_uuid=c.disk,
                    source_instance=inst,captured_at=point["captured_at"])
    class HPeer:
        def call(self,verb,payload=None,**kw):
            return json_reply(b.ssh(" ".join(peer.command(verb,**kw)),role=True,blob=k.packed(payload) if payload else None,
                                    check=False,timeout=22),"stock H "+verb)

    try:
        mark("warm-H-separated-receiver")
        k.require(len({q.vm for q in (a,b,c)})==len({q.disk for q in (a,b,c)})==3,"distinct physical roles required")
        c.start();a.start();c_start=c.wait();store=c.guest("storage");c.guest("sink-start")
        storage_pub=guest(c,"storage-key")["storage_public"]
        storage_public=w.decoded(storage_pub,4096)
        k.require(storage_public!=site.pub,"site and storage signer must have separate custody")
        a_start=a.wait()
        k.delivery_fence(b,True)
        a.guest("source");first=extra(a,"warm");warm=c.guest("storage-read");matches(first,warm)
        b.start();b_first=b.wait();obs=b.guest("target-prepare");b.shutdown()
        console=k.signed_b(b,a,c,inst,obs,warm,sign_id,wheel)
        b.start(auth=True);b_start=b.wait()
        k.require(b_start["boot"]!=b_first["boot"] and b_start["machine"]==b_first["machine"],"not the same independent B")
        setup=json_reply(b.ssh("sudo -n python3 -IB /mnt/gfctl-dr-input/target.py",blob=k.packed(console),check=False,timeout=200),"installed B")
        k.require(setup.get("actual_b_worker") is True and setup.get("signed") is True,"worker not actually enrolled")
        warm_plan={"current":{"vms":[{"host":"lab-a","uuid":a.vm,"image_digest":warm["image"]},
                    {"host":"lab-b","uuid":b.vm,"backup_manifest_sha256":warm["manifest"]}]},
                    "consent":{"review_digest":digest(final_args(warm))}}
        peer.preflight(HPeer(),warm_plan,warm["backup"])
        rec=peer.restore(HPeer(),"warm-"+run,warm_plan,final_args(warm))
        before=extra(b,"held")
        k.require(before["staged"]["operation"]==rec["restore_operation_id"] and before["staged"]["marker_sha256"]==first["marker"]
                  and a.hardware()=={str(a.root),str(a.data)} and b.guest("target-delivery-held")=={"delivery_denied":True}
                  and c.guest("sink-result")=={"deliveries":[]},"H must verify before changing the source")
        rid="native-stage-"+run
        driver=k.sha(Path(__file__))
        authority="fence-"+uuid.uuid4().hex
        epoch=uuid.uuid4().hex
        ticket=console["restore_selection"]
        start=now();end=start+timedelta(seconds=270)
        # A is the enrolled KVM source fixture. B is the actual signed restore-only install.
        arow=dict(host="lab-a",uuid=a.vm,run=run,installation_id=str(uuid.UUID(a_start["machine"])),
                  volume_id="vol-"+a.disk.replace("-",""),image_digest=warm["image"],backup_manifest_sha256=warm["manifest"],
                  fence_authority=authority,receipt_sha256=digest({"source_qmp_enrollment":a_start,"disk":a.disk,"run":run}))
        brow=dict(host="lab-b",uuid=b.vm,run=run,installation_id=console["installation_id"],
                  volume_id=console["volume_id"],image_digest=console["image_digest"],backup_manifest_sha256=warm["manifest"],
                  fence_authority=authority,receipt_sha256=digest({"receiver_enrollment":b_start,"disk":b.disk,
                    "restore_receipt":rec["restore_event_sha256"],"signed_installation_id":console["installation_id"]}))
        issued={"kind":"gfctl-disposable-cutover-admission-v1","scope":"dispatch-only-no-writer-rights",
                "driver_sha256":driver,"authority":authority,"epoch":epoch,
                "source":{key:arow[key] for key in ca.ROW},"destination":{key:brow[key] for key in ca.ROW},
                "controls":list(ca.GATES),"issued_at":start.isoformat(),"expires_at":end.isoformat()}
        raw=canonical(issued);sig=site.sign(raw)
        ca.verify_bytes(raw,sig,site.pub);ca.check_binding(issued,[arow,brow],driver,now())
        # Read only one explicitly enrolled account in this disposable guest; do not dump permissions or credentials.
        uid_raw=b.ssh("id -u gfctl-restore-operator").stdout.strip()
        k.require(uid_raw.isdigit() and 0<int(uid_raw)<60000,"wrong isolated recovery operator")
        uid=int(uid_raw)
        approval=digest({"purpose":w.PLAN,"product":w.CANDIDATE,"request_id":rid,"authority_epoch":epoch,
                         "source":arow,"destination":brow,"rehearsal":digest(ticket)})
        reservation={"kind":"gfctl-disposable-private-reservation/1","scope":claim.SCOPE,"request_id":rid,
                    "plan_sha256":approval,"authority_epoch":epoch,"admission_sha256":w.pin(raw),"rehearsal_sha256":digest(ticket),
                    "restore_uid":uid,"destination_boot":b_start["boot"],"driver_sha256":driver,
                    "storage_key_sha256":w.pin(storage_public),"source":arow,"destination":brow,
                    "valid_from":start.isoformat(),"expires_at":end.isoformat()}
        enrolled=guest(b,"reserve",{"site":w.encode(site.pub),"storage":storage_pub,"admission":w.encode(raw),
                       "admission_sig":w.encode(sig),"reservation":w.encode(canonical(reservation))})
        k.require(enrolled=={"enrolled":True,"restore_uid":uid,"rehearsal_sha256":digest(ticket)},"wrong root-owned reservation")
        records=[];signatures=[];pins=[];clock=[]
        def evidence(i,facts,manifest=None):
            k.require(len(records)==i,"out-of-order site stage")
            stamp=now()
            entry={"request_id":rid,"plan_digest":approval,"source_uuid":a.vm,"destination_uuid":b.vm,
                   "source_volume":arow["volume_id"],"destination_volume":brow["volume_id"],"fence_authority":authority,
                   "authority_epoch":epoch,"previous_evidence_sha256":pins[-1] if pins else None,"stage":fc.STAGES[i],
                   "observed_at":stamp.isoformat(),"observations":fc.baseline_gates(manifest)[i]|facts}
            doc=canonical(entry);signed=site.sign(doc)
            ca.verify_bytes(doc,signed,site.pub)
            records.append(w.encode(doc));signatures.append(w.encode(signed));pins.append(w.pin(doc));clock.append(stamp)
        evidence(0,{"source_receipt_sha256":arow["receipt_sha256"],"destination_receipt_sha256":brow["receipt_sha256"],
                    "hardware_fence_ready":True,"restore_role_enrolled":True,"rehearsal_backup_id":warm["backup"],
                    "private_health_scope":"installed-recovery-receiver-and-verified-H-no-gf3-activation",
                    "rehearsal_restore_event":rec["restore_event_sha256"]})

        mark("physical-source-fence-then-distinct-cold-F")
        changed=extra(a,"advance")
        k.require(changed["before"]==first["marker"],"unexpected source before test fence")
        k.delivery_fence(a,True)
        a.shutdown();a.readonly=True;a.start();reboot=a.wait();a.hardware()
        k.require(reboot["machine"]==a_start["machine"] and reboot["boot"]!=a_start["boot"]
                  and guest(a,"cold-gate")=={"write_denied":True,"delivery_denied":True},
                  "did not actually re-probe protected source before final capture")
        evidence(1,{"storage_fence":fc.FENCE,"delivery_fence":fc.FENCE,"old_reboot_delivery":False,
                    "old_boot_id":a_start["boot"],"verified_reboot_id":reboot["boot"]})
        cold_source=a.guest("cold-final")
        k.require(cold_source["write_denied"] and cold_source["delivery_denied"] and cold_source["source_instance"]==inst
                  and cold_source["marker_sha256"]==changed["after"],"wrong actual protected source snapshot")
        final=extra(c,"final",warm["snapshot"],cold_source["snapshot"]);matches(cold_source,final)
        distinct_points(warm,final,first["marker"],cold_source["marker_sha256"])
        k.require(clock[1]<=utc(final["captured_at"])<=now(),"actual capture timestamp must follow observed fence")
        fence_baseline=ready.before_fence(a) if inactive else None
        custody=a.forced_off()
        point=final_args(final)
        evidence(2,{"source_disk_fenced":True,"capture_source":"physically-fenced-source","cold_snapshot_verified":True,
                    "physical_custody":custody,**point},final["manifest"])
        F=ticket | {"backup_id":final["backup"],"snapshot":final["snapshot"],"manifest":final["manifest"],
                    "captured_at":final["captured_at"],"backup_type":"full-dr"}
        draft={key:reservation[key] for key in claim.COMMON}
        draft.update(kind="gfctl-disposable-final-selection/1",scope=claim.SCOPE,
                     destination_volume=brow["volume_id"],destination_installation=brow["installation_id"],
                     source_fence_sha256=pins[1],cold_point_sha256=pins[2],final_selection=F)
        # C generates (and retains) its signer; it independently checks Restic before publishing the fresh F record.
        mark("independent-storage-signs-exact-F")
        storage=guest(c,"storage-review",{"review":w.encode(canonical(draft)),"physical":records,"signatures":signatures,
                                         "warm_snapshot":warm["snapshot"],"authority_deadline":end.isoformat()})
        k.require(storage.get("verified_manifest")==final["manifest"] and storage.get("local_repository_checked") is True
                  and storage.get("files")==len(final["files"]),"C did not independently verify every F member")
        review=w.decoded(storage["review"],16384)
        ca.verify_bytes(review,w.decoded(storage["signature"],64),storage_public)
        signed=claim.load(review,claim.FINAL_FIELDS)
        k.require({key:signed[key] for key in draft}==draft,"C signed different final identities")
        outcome=guest(b,"publish-review",{"review":storage["review"],"signature":storage["signature"],
                                           "physical":records,"signatures":signatures})
        k.require(outcome=={"published":True,"final_selection_sha256":w.pin(review)},"B received a different final authorization")

        mark("real-ssh-receiver-rejects-stage-until-two-separate-purposes")
        role(b,"stage",rid,approval,denied=True)
        picked=role(b,"claim",rid,approval)
        k.require(picked.get("state")=="CLAIM_RECORDED" and picked.get("writer_authorized") is False
                  and picked.get("restore_dispatched") is False and picked.get("final_selection_sha256")==digest(F),
                  "wrong installed signed claim or unexpected writer")
        role(b,"stage",rid,approval,denied=True)  # signed F claim does not itself permit staging
        doc={key:picked[key] for key in claim.RECORD-{"restore_uid"}} | {"restore_uid":uid}
        grant={key:doc[key] for key in move.GRANT_READBACK}
        grant_issued=max(now(),utc(doc["recorded_at"]))
        k.require(grant_issued < utc(signed["expires_at"]),"short authority window elapsed before stage; no activation")
        grant.update(kind=move.GRANT_KIND,scope=move.GRANT_SCOPE,claim_sha256=digest(doc),
                     issued_at=grant_issued.isoformat(),expires_at=signed["expires_at"])
        grant_raw=canonical(grant)
        gate=guest(b,"publish-grant",{"grant":w.encode(grant_raw),"sig":w.encode(site.sign(grant_raw))})
        k.require(gate=={"published":True,"stage_grant_sha256":w.pin(grant_raw)},"unexpected grant")
        mark("installed-worker-restores-F-without-a-writer")
        with stage_detail("stage-submit"):
            ack=role(b,"stage",rid,approval,diagnostic=True)
            op=ack.get("restore_operation_id")
            if not (ack.get("state")=="ACCEPTED" and w.matches(w.SHORT,op) and ack.get("writer_authorized") is False):
                raise StageFailure("invalid-response")
        with stage_detail("stage-status"):
            restored=wait_stage(b,rid,op,diagnostic=True)
        with stage_detail("private-readback"):
            proof=guest(b,"stage-data",{"operation":op,"expected_manifest":final["manifest"]})
            k.require(proof["old_H"]==before and proof["marker_sha256"]==cold_source["marker_sha256"]
                      and proof["private_volume_hashes"]==len(final["files"]) and proof["writer"] is proof["delivery_runtime"] is False,
                      "did not precisely stage final data or touched H/primary")
        # Reconnect after an actual guest worker restart; inspect, never submit a second stage.
        mark("reconnected-readback-no-writer-or-delivery")
        refresh=b.ssh("sudo -n systemctl restart gfctl-lab.service",check=False,timeout=24)
        k.require(refresh.returncode==0,"cannot restart the isolated receiver worker")
        readback=wait_stage(b,rid,op)
        k.require(restored["restore_receipt_sha256"]==readback["restore_receipt_sha256"]
                  and guest(b,"stage-data",{"operation":op,"expected_manifest":final["manifest"]})==proof,
                  "private readback changed over worker restart")
        k.require(not a.data.exists() and not a.root.exists() and a.ssh("true",check=False,timeout=6).returncode!=0
                  and c.guest("sink-result")=={"deliveries":[]} and b.guest("target-delivery-held")=={"delivery_denied":True},
                  "source fence or destination delivery hold did not persist")
        k.verify_net()
        if inactive:
            ready.run(k,w,a,b,c,site,rid,custody,fence_baseline,readback,proof,role,wait_stage)
        print("GFCTL_D05_NATIVE_PRIVATE_STAGE "+json.dumps(dict(status="PASS",candidate=w.CANDIDATE,wheel_sha256=w.WHEEL,
                  signed_physical_stages=pins,receipt_sha256=readback["restore_receipt_sha256"],two_signing_custodians=True,
                  stock_offsite_relay=True,restored_private_files=proof["private_volume_hashes"],physical_host_count=1,
                  immutable_H=True,business_primary_unchanged=True,source_physically_fenced=True,delivery_count=0,
                  installed_B_restore_role=True,reconnect_after_worker_restart=True,application_activated=False,
                  writer_lease=False,PROD2=False,complete_D05=False,full_installed_mover=False),sort_keys=True),flush=True)
    except Exception as exc:
        # Never print a guest body, password or key. Stop before any later authority.
        print("GFCTL_D05_NATIVE_BLOCKED",phase,type(exc).__name__,getattr(exc,"returncode",None),flush=True)
        raise SystemExit(3)
    finally:
        for vm in (a,b,c):
            if vm.p is not None and vm.p.poll() is None:
                try:vm.shutdown()
                except Exception:
                    try:k.qmp(vm.q,"quit")
                    except Exception:pass


if __name__=="__main__":
    os.umask(0o077)
    main(inactive=w.inactive_flag(sys.argv[1:]))
