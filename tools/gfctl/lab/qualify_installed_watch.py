"""Inside the attested guest only. Run send and verify in different operator SSH sessions.
No arbitrary endpoint, no SSH client, no fixture, no process termination, no host mutation.
"""
import argparse
import json
import socket
import time
from gfctl import PROTOCOL
from gfctl.adapters.channel import SOCKET,request,send_frame
from gfctl.adapters.installed_identity import PROFILE,WITNESS,trusted_file
from gfctl.contracts import digest
from gfctl.core.lab import Blocked
from gfctl.core.op_pages import valid_id
from gfctl.core.watch import pages

def call(v,p=None):
    raw=request(v,p)
    if raw.get("code")!=0:raise RuntimeError("local service did not return success: "+str(raw.get("code")))
    return raw["value"]

def proof(run):
    p=json.loads(trusted_file(PROFILE));w=json.loads(trusted_file(WITNESS))
    if (p.get("host_id") not in {"lab-a","lab-b"} or p.get("run_id")!=run or p.get("isolated") is not True
        or w.get("run")!=run or w.get("host")!=p["host_id"] or w.get("uuid")!=p.get("vm_uuid")
        or w.get("kind")!="gfctl-disposable-vm" or w.get("independent_console") is not True
        or w.get("block_external_egress") is not True):
        raise Blocked("independently enrolled disposable run required")

def send(run,rid):
    proof(run);valid_id(rid)
    doc=call("plan",{"action":"observe-health"})
    if doc.get("action")!="observe-health" or doc["target"]["action"]!="observe-health":
        raise Blocked("not the exact fixed read-only observation plan")
    body={"plan":doc,"request_id":rid,"confirm":digest(doc)}
    # Deliberately discard the first response as a disconnected operator, after transmitting the entire frame.
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as s:
        s.settimeout(8);s.connect(SOCKET);send_frame(s,{"protocol":PROTOCOL,"verb":"apply","payload":body})
    for _ in range(24):
        found=call("show",{"id":rid})
        if found.get("operation_id"):break
        time.sleep(.5)
    else: raise RuntimeError("no durable intent found; do not resubmit")
    again=call("apply",body)  # deliberate exact duplicate, must resolve to same operation.
    if found["operation_id"]!=again.get("operation_id"):raise RuntimeError("duplicate request changed operation identity")
    return {"request_id":rid,"operation_id":again["operation_id"],"duplicate":"same operation",
            "next":"close this SSH session; run verify from an independent operator connection"}

def verify(run,rid):
    proof(run);valid_id(rid)
    seq=[];samples=[];heads=[]
    def fetch(k,c,n):return call("page",{"id":k,"cursor":c,"limit":n})
    for page in pages(fetch,rid,limit=7,seconds=180,poll=2):
        if not page.get("operation_id") or page.get("gap"):raise RuntimeError("missing operation or event gap")
        if len(page["events"])>7:raise RuntimeError("unbounded page")
        for e in page["events"]:
            seq.append(e["seq"]);heads.append(e)
            if e["checkpoint"]=="health-observation":samples.append(e["result"])
    valid=(heads and heads[-1]["phase"]=="succeeded" and len({e["operation_id"] for e in heads})==1
           and all(e["request_id"]==rid for e in heads) and len({e["boot_id"] for e in heads})==1
           and seq==sorted(set(seq)) and len(seq)>20 and [x["sample"] for x in samples]==list(range(1,27)))
    if not valid:raise RuntimeError("unproven completion, cursor coverage or ordering")
    delta=(samples[-1]["observed_monotonic_ns"]-samples[0]["observed_monotonic_ns"])/1e9
    if delta<=120:raise RuntimeError("observed job duration was not longer than 120 seconds")
    return {"request_id":rid,"operation_id":heads[-1]["operation_id"],"boot_id":heads[-1]["boot_id"],
            "event_count":len(seq),"sample_count":len(samples),"first_seq":seq[0],"last_seq":seq[-1],
            "actual_observation_span_seconds":delta,"terminal":heads[-1]["phase"],"evidence":"installed service and guest observer"}

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("stage",choices=["send","verify"])
    p.add_argument("--expected-disposable-run",required=True)
    p.add_argument("--request-id",required=True)
    a=p.parse_args()
    print(json.dumps((send if a.stage=="send" else verify)(a.expected_disposable_run,a.request_id)))
