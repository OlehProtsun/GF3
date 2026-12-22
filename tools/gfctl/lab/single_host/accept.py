#!/usr/bin/env python3
"""Read-only validator for separately signed, disposable *single host* evidence; grants nothing."""
import argparse, json, os, re, stat, subprocess, tempfile
from pathlib import Path
from prepare import GUARD_PINS, MENU, GIF, canon, sha, need

SCOPE="isolated-existing-v1-single-host-lab"
PHASES=("baseline-v1","passive-v2","controlled-v2","returned-v1","withdrawn-v2","rebooted-v1")
H32=r"[0-9a-f]{32}";H40=r"[0-9a-f]{40}";H64=r"[0-9a-f]{64}"
UUID=r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
DIGEST=r"sha256:[0-9a-f]{64}"
OWNERS=("v1","v1","v2","v1","v1","v1")
MANDATORY_DENIES={
 "passive-v2":{"v2-operate-before-handoff","viewer-mutation","wrong-plan","wrong-source"},
 "controlled-v2":{"viewer-mutation","legacy-v1-conflict","wrong-boot"},
 "returned-v1":{"stale-v2-grant","return-with-unresolved-request"},
 "withdrawn-v2":{"retired-v2-command"},
}
ACTIONS=("observe-existing-v1","place-passive-tool","own-and-exercise-one","return-control","withdraw-tool","observe-normal-reboot")

def match(v,pat):
    return type(v) is str and re.fullmatch(pat,v) is not None
def integer(v,lo=0,hi=(1<<63)-1):
    return type(v) is int and lo<=v<=hi
def exact(d,names):
    return type(d) is dict and set(d)==set(names.split())
def distinct_strs(v,limit):
    return type(v) is list and len(v)<=limit and all(type(x) is str for x in v) and len(set(v))==len(v)
def parse(data):
    def pairs(xs):
        r=dict(xs);need(len(r)==len(xs),"duplicate lab evidence field");return r
    return json.loads(data,object_pairs_hook=pairs)

def bounded(path,limit):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    with os.fdopen(fd,"rb") as f:
        before=os.fstat(f.fileno())
        need(stat.S_ISREG(before.st_mode) and before.st_nlink==1 and 0<before.st_size<=limit,"bad local receipt file")
        data=f.read(limit+1);after=os.fstat(f.fileno())
        need(len(data)==before.st_size and after.st_ctime_ns==before.st_ctime_ns,"receipt file changed")
        return data

def verify_envelope(data,sig,key,key_pin):
    need(len(sig)==64 and match(key_pin,H64) and sha(key)==key_pin,"wrong independent synthetic test-issuer key pin")
    with tempfile.TemporaryDirectory(prefix="gfctl-signed-lab-evidence-") as directory:
        a,b,c=(Path(directory)/n for n in ("evidence","sig","issuer"))
        for path,raw in ((a,data),(b,sig),(c,key)):
            with path.open("xb") as f:f.write(raw)
        proc=subprocess.run(["/usr/bin/openssl","pkeyutl","-verify","-rawin","-pubin","-inkey",str(c),
                            "-in",str(a),"-sigfile",str(b)],stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=False,timeout=8,
                            env={"PATH":"/usr/bin:/bin","LC_ALL":"C","OPENSSL_CONF":"/dev/null"})
        need(proc.returncode==0,"synthetic test-issuer signature not verified")
    doc=parse(data)
    need(data==canon(doc),"noncanonical signed lab evidence")
    return doc

def stamps(d):
    need(type(d) is dict and set(d)==set(GUARD_PINS)|{"menu","active-manifest"},"missing protected legacy identities")
    for n,r in d.items():
        need(exact(r,"sha256 device inode mode uid gid") and match(r["sha256"],H64)
            and all(integer(r[k],1 if k=="inode" else 0) for k in ("device","inode","uid","gid"))
            and r["uid"]==0 and integer(r["mode"],0,0o777) and not r["mode"]&0o022,"untrusted protected legacy file")
        if n=="menu":need(r["sha256"]==MENU,"unrecognized exact v1 menu")
        elif n in GUARD_PINS:need(r["sha256"]==GUARD_PINS[n],"legacy helper or Guard unit changed")

def locks(d):
    need(exact(d,"prepare deploy order external_contention_test") and
         d["order"]==["prepare","deploy"] and type(d["external_contention_test"]) is bool,"legacy lock contract unresolved")
    for item in (d["prepare"],d["deploy"]):
        need(exact(item,"device inode") and integer(item["device"]) and integer(item["inode"],1),"unbound lock identity")
    need(d["prepare"]!=d["deploy"],"reused prepare and deploy lock")
    return d["prepare"],d["deploy"]

def observation(d,boot):
    need(exact(d,"legacy locks data app proxy https_db one_data_writer guard owner tool_sha worker_running")
         and d["https_db"] is True and d["one_data_writer"] is True and type(d["worker_running"]) is bool,"unhealthy or ambiguous writer")
    stamps(d["legacy"]);locks(d["locks"])
    app,proxy=d["app"],d["proxy"]
    for row in (app,proxy):
        need(exact(row,"id image restart") and match(row["id"],H64) and match(row["image"],DIGEST)
             and row["restart"]=="unless-stopped","wrong v1 container or restart identity")
    need(app["id"]!=proxy["id"],"container identity collision")
    data=d["data"]
    need(exact(data,"database_device database_inode restored_ef_history_sha256 recovery_manifest_sha256 original_gif_sha256 active_business_row_sha256")
         and integer(data["database_device"]) and integer(data["database_inode"],1)
         and all(match(data[k],H64) for k in ("restored_ef_history_sha256","recovery_manifest_sha256","active_business_row_sha256"))
         and data["original_gif_sha256"]==GIF,"unverified data/integrity witnesses")
    guard=d["guard"]
    need(exact(guard,"timer_active timer_enabled boot run_id age pending_next_s") and guard["boot"]==boot
         and guard["timer_active"] is True and guard["timer_enabled"] is True,"Guard unavailable or wrong boot")
    need((guard["run_id"] is None and guard["age"] is None and integer(guard["pending_next_s"],0,400)) or
         (match(guard["run_id"],H32) and integer(guard["age"],0,450) and guard["pending_next_s"] is None),
         "unproven Guard completion or pending deadline")
    need(d["tool_sha"] is None or match(d["tool_sha"],H64),"invalid bundle identity")
    return d

def operation(d,index,candidate,boot,seen):
    need(exact(d,"action source request_id plan_sha256 receipt_sha256 boot same_request_readback denials disposable_only engine_sha256 ownership_receipt_sha256 exact_operation_verified")
         and d["action"]==ACTIONS[index] and d["source"]==candidate and d["boot"]==boot
         and d["disposable_only"] is True and distinct_strs(d["denials"],12),"unbound action receipt")
    need(MANDATORY_DENIES.get(PHASES[index],set())<=set(d["denials"]),"missing role or authority refusal")
    if index in (0,5):
        need(all(d[k] is None for k in ("request_id","plan_sha256","receipt_sha256","same_request_readback")),"observer invented an action")
    else:
        need(match(d["request_id"],H32) and d["request_id"] not in seen and match(d["plan_sha256"],H64)
             and match(d["receipt_sha256"],H64) and d["same_request_readback"] is True,"missing same-request terminal readback or replay")
        seen.add(d["request_id"])
    if index in (2,3):
        need(d["engine_sha256"]==GUARD_PINS["gf3_release.py"] and match(d["ownership_receipt_sha256"],H64)
             and d["exact_operation_verified"] is True,"no independent terminal proof bound to the reviewed engine")
    else:
        need(d["engine_sha256"] is None and d["ownership_receipt_sha256"] is None and d["exact_operation_verified"] is False,
             "authority asserted without a control transition")

def evaluate(d,candidate):
    need(exact(d,"kind scope candidate trial vm machine_sha256 topology stages test_issuer_only")
         and d["kind"]=="gfctl-single-host-acceptance/1" and d["scope"]==SCOPE and d["test_issuer_only"] is True
         and match(candidate,H40) and d["candidate"]==candidate and match(d["trial"],H32) and match(d["vm"],UUID)
         and match(d["machine_sha256"],H64),"foreign candidate or scope")
    t=d["topology"]
    need(exact(t,"vm_uuid phase offsite vcpus guest_ram_mib shared_mounts default_routes qmp_attested private_loopback_only")
         and t["vm_uuid"]==d["vm"] and t["phase"]=="single-host-v1-adoption" and t["offsite"] is False
         and integer(t["vcpus"],2,2) and integer(t["guest_ram_mib"],3500,4096)
         and integer(t["shared_mounts"],0,0) and integer(t["default_routes"],0,0)
         and t["qmp_attested"] is True and t["private_loopback_only"] is True,"unproven topology")
    need(type(d["stages"]) is list and 0<len(d["stages"])<=len(PHASES),"missing or duplicate phase series")
    prior=None;first=None;seen=set();proofs=set();bundle=None;names=[];guard_pending=False
    for i,stage in enumerate(d["stages"]):
        need(exact(stage,"phase boot observed evidence_sha256 active_row_evidence action observation") and stage["phase"]==PHASES[i]
             and match(stage["boot"],UUID) and integer(stage["observed"],1700000000,5000000000)
             and match(stage["evidence_sha256"],H64) and stage["evidence_sha256"] not in proofs,"out-of-order, repeated or unbound phase")
        proofs.add(stage["evidence_sha256"])
        boot=stage["boot"]
        sample=observation(stage["observation"],boot)
        row=stage["active_row_evidence"]
        # A fixed restored clone from setup is not a current active-row observation.
        need(exact(row,"source observed sha256") and row["source"] in ("fresh-online-capture","application-readback")
             and integer(row["observed"],stage["observed"]-60,stage["observed"])
             and match(row["sha256"],H64) and row["sha256"] not in proofs,
             "missing fresh independent active business row readback")
        proofs.add(row["sha256"])
        operation(stage["action"],i,candidate,boot,seen)
        need(sample["owner"]==OWNERS[i],"writer ownership not uniquely observed")
        if i!=2:need(not sample["worker_running"],"v1-owned mode exposed a v2 worker")
        if i in (0,4,5):need(sample["tool_sha"] is None,"old v1-only state still has selected v2")
        if i==1:
            bundle=sample["tool_sha"];need(bundle is not None,"no actual passive tool receipt")
        if i in (2,3):need(sample["tool_sha"]==bundle,"tool generation changed without evidence")
        if i==2:need(sample["locks"]["external_contention_test"],"same-boot lock contention unproved")
        if first is None:first=sample
        if prior is not None:
            need(stage["observed"]>=prior["observed"] and (boot!=prior["boot"])==(i==5),"unexpected reboot or nonmonotone stage")
            prev=prior["observation"]
            need(sample["legacy"]==first["legacy"] and sample["data"]==first["data"],"protected legacy or data identity drift")
            need(sample["app"]["image"]==first["app"]["image"] and sample["proxy"]["image"]==first["proxy"]["image"],"single-host fixture changed deployed images")
            if i in (1,4):
                need(sample["app"]==prev["app"] and sample["proxy"]==prev["proxy"],"tool-only event changed application containers")
            if i!=5:need(locks(sample["locks"])==locks(first["locks"]),"legacy lock identities changed in one boot")
            if i==5:
                current=sample["guard"]["run_id"]
                guard_pending=current is None
                if current is not None:
                    need(all(current!=x["observation"]["guard"]["run_id"] for x in d["stages"][:i]),
                         "old Guard run replayed after reboot")
        prior=stage;names.append(stage["phase"])
    status=("PARTIAL_NO_NATIVE_ACCEPTANCE" if len(names)!=len(PHASES) else
            "PARTIAL_WAITING_FOR_GUARD" if guard_pending else "SIGNED_LAB_TRANSCRIPT_REVIEW_ONLY")
    return {"scope":SCOPE,"result":status,
            "candidate":candidate,"stages":names,"next":PHASES[len(names)] if len(names)<len(PHASES) else None,
            "production_authority":False,"writer_grant_issued":False,"native_acceptance_asserted_by_this_tool":False,"independent_external_dr_qualified":False}

def match_evidence_files(evidence_dir,doc):
    for i,stage in enumerate(doc["stages"]):
        prefix=f"{i:02d}-{PHASES[i]}"
        for suffix,pin in (("observation",stage["evidence_sha256"]),("active-row",stage["active_row_evidence"]["sha256"])):
            need(sha(bounded(evidence_dir/(prefix+"."+suffix+".json"),65536))==pin,
                 "review receipt differs from signed evidence digest")

def main():
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument("--receipt",type=Path,required=True)
    p.add_argument("--signature",type=Path,required=True)
    p.add_argument("--issuer",type=Path,required=True)
    p.add_argument("--issuer-sha256",required=True)
    p.add_argument("--evidence-dir",type=Path,required=True)
    p.add_argument("--candidate",required=True)
    a=p.parse_args()
    try:
        doc=verify_envelope(bounded(a.receipt,65536),bounded(a.signature,128),bounded(a.issuer,4096),a.issuer_sha256)
        result=evaluate(doc,a.candidate)
        match_evidence_files(a.evidence_dir,doc)
        print(json.dumps({**result,"raw_evidence_hashes_checked":True},sort_keys=True))
    except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError) as e:
        print(json.dumps({"result":"BLOCKED","scope":SCOPE,"production_authority":False,
            "error":str(e) if type(e) is ValueError else "unavailable bounded fixture evidence"},sort_keys=True))
        raise SystemExit(3)

if __name__=="__main__":main()
