"""One-shot LAB owner gate for optional PUBLIC synthetic ciphertext only.

Running a LAB source proof does not authorize either optional output. No
credential or provider input is accepted by this launcher.
"""
from __future__ import annotations

import argparse
import bz2
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

TOOL = "94176a04a8a8fa785c90e4ad8591cbc44bf850d3"
REPO = "OlehProtsun/GF3"
REPO_ID = 1086715477
BRANCH = "refs/heads/codex/gf3-r4-lab-1221-a7"
WORKFLOW = ".github/workflows/r4-d04-native-app-backup.yml"
LOCATION = "tools/gfctl/lab/hosted_d04_app/portable-owner-intent/"
FILENAMES = ("intent.json", "recipient.json", "recipient.pem")
OWNER = "olehprotsun"
RUNNER_ROOT = Path("/home/runner/work/_temp")
ARM = "gfctl-r4-d04-hosted-arm/1"
READY = "gfctl-r4-d04-hosted-arm-receipt/1"
APPROVAL = "public-synthetic-ciphertext-and-separate-b-wrapped-escrow-1day"
TITLE = "Authorize one public synthetic D04 ciphertext handoff: "
LANDING_TITLE = "Validate disabled native D04 portable handoff"
D04 = "tools/gfctl/lab/hosted_d04_app/"
LANDING_FILES = {("M",WORKFLOW), *(("M",D04+n) for n in ("README.md","guest_checks.py","run_native.py","test_native_lane.py")),
                 *(("A",D04+n) for n in ("hosted_delivery.py","portable_handoff.py","rehearse_portable_component.py","test_hosted_delivery.py"))}
CORRECTION_TITLE = "Validate native D04 Git change direction"
CORRECTION_PARENT = "39a428a2fa53f432f4e959ccbe3058f16e7507a6"
CORRECTION_FILES = {("M",D04+n) for n in ("hosted_delivery.py","test_hosted_delivery.py")}
RESTIC = "https://github.com/restic/restic/releases/download/v0.18.1/restic_0.18.1_linux_amd64.bz2"
ARCHIVE_SIZE = 10138120
BINARY_SIZE = 30871736
HEX32 = r"[a-f0-9]{32}"
HEX40 = r"[a-f0-9]{40}"
HEX64 = r"[a-f0-9]{64}"


def need(v, msg):
    if not v:
        raise ValueError(msg)


def valid(pattern, value):
    return type(value) is str and re.fullmatch(pattern, value) is not None


def always_read_unique(entries):
    data = dict(entries)
    need(len(data) == len(entries), "duplicate public approval field")
    return data


def json_data(data):
    return json.loads(data, object_pairs_hook=always_read_unique)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def stamp(value):
    need(valid(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z",value), "UTC approval timestamp required")
    return datetime.fromisoformat(value.replace("Z","+00:00"))


def audit_intent(data, enrollment, pem, now):
    doc=json_data(data)
    expected={"format","public_synthetic_approval","product_sha","parent_sha","nonce","approved_utc","expires_utc",
              "recipient_json_sha256","recipient_pem_sha256","b_custody_receipt_sha256"}
    need(type(doc) is dict and set(doc)==expected and doc["format"]==ARM
         and doc["public_synthetic_approval"]==APPROVAL and doc["product_sha"]==TOOL
         and valid(HEX40,doc["parent_sha"]) and valid(HEX32,doc["nonce"])
         and valid(HEX64,doc["b_custody_receipt_sha256"])
         and doc["recipient_json_sha256"]==sha(enrollment) and doc["recipient_pem_sha256"]==sha(pem),
         "unapproved synthetic-only publication or wrong public material")
    start,end=stamp(doc["approved_utc"]),stamp(doc["expires_utc"])
    need(start<=now<end and end-start<=timedelta(hours=1),"owner approval not fresh")
    return doc


def audit_owner_push(env,event,head,parent,*,first_only):
    commits=event.get("commits")
    owner=(event.get("repository") or {}).get("owner") or {}
    sender=event.get("sender") or {}
    need(env.get("GITHUB_ACTIONS")=="true" and env.get("RUNNER_ENVIRONMENT")=="github-hosted"
         and env.get("GITHUB_REPOSITORY")==REPO and env.get("GITHUB_REF")==BRANCH
         and env.get("GITHUB_WORKFLOW_REF")==REPO+"/"+WORKFLOW+"@"+BRANCH
         and env.get("GITHUB_EVENT_NAME")=="push" and valid(r"[1-9][0-9]{0,20}",env.get("GITHUB_RUN_ATTEMPT"))
         and (not first_only or env["GITHUB_RUN_ATTEMPT"]=="1")
         and valid(r"[1-9][0-9]{0,20}",env.get("GITHUB_RUN_ID")) and env.get("GITHUB_SHA")==head
         and env.get("GITHUB_ACTOR","").lower()==OWNER and env.get("GITHUB_TRIGGERING_ACTOR","").lower()==OWNER
         and valid(r"[1-9][0-9]{0,20}",env.get("GITHUB_ACTOR_ID"))
         and owner.get("login","").lower()==sender.get("login","").lower()==OWNER
         and sender.get("id")==owner.get("id")==int(env["GITHUB_ACTOR_ID"])
         and event["repository"].get("id")==REPO_ID and event["repository"].get("private") is False
         and event.get("ref")==BRANCH and event.get("created") is False and event.get("deleted") is False
         and event.get("forced") is False and event.get("before")==parent
         and event.get("after")==head and (event.get("head_commit") or {}).get("id")==head
         and type(commits) is list and len(commits)==1 and commits[0].get("id")==head,
         "not an exact owner LAB push")


def audit_event(env, event, doc, head, parent, subject, changed):
    audit_owner_push(env,event,head,parent,first_only=True)
    need(parent==doc["parent_sha"] and subject==TITLE+doc["nonce"] and len(changed)==3
         and set(changed)=={("A",LOCATION+n) for n in FILENAMES},
         "not one current owner-approved public synthetic LAB push")


def git(cwd,*args):
    return subprocess.check_output(["git","-C",str(cwd),*args],stderr=subprocess.DEVNULL,timeout=30)


def head_diff(cwd):
    parts=git(cwd,"rev-list","--parents","-n","1","HEAD").decode("ascii").split()
    if len(parts)!=2:
        return None
    head,parent=parts
    # rev-list emits child first; the push inventory is old tree -> new tree.
    changed=git(cwd,"diff","--name-status","--no-renames","-z",parent,head,"--").decode("utf-8").split("\0")
    need(changed[-1]=="" and (len(changed)-1)%2==0,"unexpected owner commit file inventory")
    return head,parent,list(zip(changed[:-1:2],changed[1:-1:2]))


def fresh_intent(cwd):
    path = LOCATION+"intent.json"
    if not (cwd/path).is_file():
        return None
    diff=head_diff(cwd)
    return diff if diff is not None and ("A",path) in diff[2] else None


def push_event():
    epath=Path(os.environ["GITHUB_EVENT_PATH"])
    need(epath.is_file() and epath.stat().st_size<=1<<20,"unbounded push event")
    return json_data(epath.read_bytes())


def code_landing(lane):
    subject=git(lane,"show","-s","--format=%s","HEAD").decode().strip()
    if subject not in (LANDING_TITLE,CORRECTION_TITLE):
        return False
    diff=head_diff(lane)
    if diff is None:
        return False
    head,parent,items=diff
    if subject==CORRECTION_TITLE and parent!=CORRECTION_PARENT:
        return False
    expected=LANDING_FILES if subject==LANDING_TITLE else CORRECTION_FILES
    if len(items)!=len(expected) or set(items)!=expected:
        return False
    audit_owner_push(os.environ,push_event(),head,parent,first_only=False)
    return True


def authorizing_checkout(lane, product):
    require_env = (sys.platform=="linux" and os.geteuid()!=0 and not os.path.lexists("/opt/gf")
                   and Path(os.environ["RUNNER_TEMP"])==RUNNER_ROOT and RUNNER_ROOT.resolve()==RUNNER_ROOT)
    here=Path(os.environ["GITHUB_WORKSPACE"])
    need(require_env and here.resolve()==here and lane==here/"lane" and lane.resolve()==lane
         and product==here/"harness"/"product" and product.resolve()==product,"foreign LAB runner checkout")
    maybe=fresh_intent(lane)
    if maybe is None:
        return None
    head,parent,items=maybe
    need(git(product,"rev-parse","HEAD").decode().strip()==TOOL
         and not git(lane,"status","--porcelain","--untracked-files=all","--",LOCATION)
         and all(valid(HEX40,x) for x in (head,parent)), "LAB arming worktree drift")
    data={}
    for name in FILENAMES:
        rel=LOCATION+name
        mode=git(lane,"ls-tree","HEAD","--",rel).split()
        need(len(mode)==4 and mode[:2]==[b"100644",b"blob"],"unexpected public arming entry")
        raw=git(lane,"show","HEAD:"+rel)
        need(0<len(raw)<=(16384 if name.endswith(".pem") else 4096),"oversized public arming entry")
        data[name]=raw
    doc=audit_intent(data["intent.json"],data["recipient.json"],data["recipient.pem"],datetime.now(timezone.utc))
    audit_event(os.environ,push_event(),doc,head,parent,git(lane,"show","-s","--format=%s","HEAD").decode().strip(),items)
    return data,doc


def modules(lane, product):
    sys.path[:0]=[str(lane/"tools/gfctl/lab/hosted_d04_app"),str(product/"tools/gfctl")]
    import portable_handoff as handoff
    return handoff


def fetch_stock_restic(handoff, product, dest):
    from gfctl.adapters.restic_pins import platform_pin
    arc, pin, leaf=platform_pin()
    need(leaf=="restic-test","unsupported Restic package")
    # Only the reviewed official release URL and expected byte counts. Limited
    # redirect protocol, size and time; check both pinned digests before use.
    cmd=["/usr/bin/curl","-q","--fail","--silent","--show-error","--location","--max-redirs","3",
         "--proto","=https","--proto-redir","=https","--max-time","60","--max-filesize",str(ARCHIVE_SIZE),RESTIC]
    result=subprocess.run(cmd,stdout=subprocess.PIPE,stderr=subprocess.PIPE,stdin=subprocess.DEVNULL,
                          cwd=product,timeout=65,check=False, env={"PATH":"/usr/bin:/bin","HOME":"/nonexistent","LC_ALL":"C"})
    compressed=result.stdout
    need(result.returncode==0 and len(compressed)==ARCHIVE_SIZE and sha(compressed)==arc,"official Restic archive differs")
    unzip=bz2.BZ2Decompressor()
    binary=unzip.decompress(compressed,max_length=BINARY_SIZE+1)
    need(unzip.eof and not unzip.unused_data and len(binary)==BINARY_SIZE and sha(binary)==pin,
         "unqualified exact Restic executable")
    handoff.durable(dest,binary)
    dest.chmod(0o500)
    need(handoff.binary_pin(dest)==pin,"installed disposable package verification changed")


def prepare(lane,product):
    decision=authorizing_checkout(lane,product)
    if decision is None:
        print("D04_LAB_PROOF_ONLY: no portable artifacts authorized",flush=True)
        return False
    data,intent=decision
    handoff=modules(lane,product)
    binding=json_data(data["recipient.json"])
    handoff.recipient(data["recipient.pem"],binding)
    require_key_usage = handoff.openssl(["x509","-noout","-ext","keyUsage"],data["recipient.pem"])
    need(b"Key Encipherment" in require_key_usage,"B cert not approved for key encipherment")
    base=RUNNER_ROOT/"gf3-r4-d04-portable-input"
    base.mkdir(mode=0o700)
    for name in ("recipient.json","recipient.pem"):
        handoff.durable(base/name,data[name])
    fetch_stock_restic(handoff,product,base/"restic-test")
    receipt={"format":READY,"product_sha":TOOL,"head_sha":os.environ["GITHUB_SHA"],"run_id":os.environ["GITHUB_RUN_ID"],
             "attempt":1,"approval":APPROVAL,"intent_sha256":sha(data["intent.json"]),
             "public_sha256":binding["public_sha256"],"b_custody_receipt_sha256":intent["b_custody_receipt_sha256"],
             "expires_utc":intent["expires_utc"]}
    handoff.durable(base/"arm-receipt.json",handoff.canonical(receipt))
    print("D04_LAB_ARMED: one approved synthetic-only public transport attempt",flush=True)
    return True


def publish_check(lane,product):
    selection=authorizing_checkout(lane,product)
    need(selection is not None,"no current approval for publication check")
    data,intent=selection
    handoff=modules(lane,product)
    from gfctl.core.backup_fs import private
    source=RUNNER_ROOT/"gf3-r4-d04-data"
    source_receipt=json_data(handoff.read_limited(private(source/"native-data-receipt.json"),65536))
    portable=json_data(handoff.read_limited(private(source/"portable-handoff-proof.json"),65536))
    staging=RUNNER_ROOT/"gf3-r4-d04-portable-input"
    receipt=json_data(handoff.read_limited(private(staging/"arm-receipt.json"),4096))
    binding=json_data(data["recipient.json"])
    need(receipt["format"]==READY and receipt["run_id"]==os.environ["GITHUB_RUN_ID"]
         and receipt["head_sha"]==os.environ["GITHUB_SHA"] and receipt["intent_sha256"]==sha(data["intent.json"])
         and receipt["product_sha"]==TOOL and receipt["expires_utc"]==intent["expires_utc"]
         and receipt["public_sha256"]==binding["public_sha256"],"arm receipt drift")
    need(source_receipt["format"]=="gfctl-r4-native-d04-source/1" and source_receipt["tool_sha"]==TOOL
         and source_receipt["app_sha"]==handoff.APP and source_receipt["oci_platform_digest"]==handoff.OCI
         and source_receipt["lane_signature_verified"] is True and source_receipt["app_post_count"]==1
         and source_receipt["files_in_sealed_copy"]==3 and source_receipt["local_full_dr_backup"] is True
         and source_receipt["independent_sqlite_and_gif_readback"] is True and source_receipt["restore"] is False
         and portable["scope"]==handoff.FORMAT and portable["source_vm_uuid"]==source_receipt["vm_uuid"]
         and portable["manifest_sha256"]==source_receipt["backup_manifest_sha256"]
         and portable["restic_read_data_verified"] is True and portable["d04_qualified"] is False,
         "no exact completed synthetic source plus portable evidence")
    transport=RUNNER_ROOT/"gf3-r4-d04-portable-transport"
    escrow=RUNNER_ROOT/"gf3-r4-d04-portable-escrow"
    archive=private(transport/"portable-restic.zip")
    wrapped=private(escrow/"recovery-key.cms")
    with tempfile.TemporaryDirectory(prefix="publish-check-",dir=private(RUNNER_ROOT/"gf3-r4-d04-portable-work",True)) as td:
        meta=handoff.admit_archive(archive,portable["capsule_sha256"],Path(td))
    envelope=handoff.read_limited(wrapped,65536)
    info=handoff.openssl(["cms","-cmsout","-print","-inform","DER"],envelope)
    need(all(tag in info for tag in (b"id-smime-ct-authEnvelopedData",b"aes-256-gcm",b"rsaesOaep",b"sha256"))
         and sha(envelope)==meta["escrow_sha256"]==portable["escrow_sha256"]
         and meta["recipient_public_sha256"]==binding["public_sha256"]
         and meta["recipient_spki_sha256"]==binding["spki_sha256"] and meta["recovery_vm_uuid"]==binding["vm_uuid"]
         and meta["source"]["boot_id"]==source_receipt["boot_id"]
         and meta["source"]["synthetic_run_id"]==source_receipt["synthetic_run_id"]
         and meta["source"]["enrollment_manifest_sha256"]==source_receipt["enrollment_manifest_sha256"]
         and handoff.evidence(meta,portable["capsule_sha256"])==portable,
         "portable ciphertext or B custody differs")
    proof={"product_sha":TOOL,"app_sha":handoff.APP,"oci_platform_digest":handoff.OCI,
           "run_id":receipt["run_id"],"lab_sha":receipt["head_sha"],"source_manifest_sha256":portable["manifest_sha256"],
           "source_enrollment_manifest_sha256":source_receipt["enrollment_manifest_sha256"],
           "wheel_sha256":source_receipt["wheel_sha256"],"capsule_sha256":portable["capsule_sha256"],
           "escrow_sha256":portable["escrow_sha256"],"repository_id":portable["repository_id"],"snapshot":portable["snapshot"],
           "backup_id":portable["backup_id"],"b_public_pem_sha256":binding["public_sha256"],
           "b_public_spki_sha256":binding["spki_sha256"],"b_custody_receipt_sha256":intent["b_custody_receipt_sha256"],
           "app_post_count":1,"sealed_file_count":3,"stock_restic_read_data_verified":True,
           "external_offsite":False,"physical_B_restore":False,"d04_qualified":False}
    need(all(valid(HEX64,proof[k]) for k in ("source_enrollment_manifest_sha256","wheel_sha256",
              "source_manifest_sha256","capsule_sha256","escrow_sha256","repository_id","snapshot",
              "b_public_pem_sha256","b_public_spki_sha256","b_custody_receipt_sha256"))
         and valid(HEX40,proof["lab_sha"]) and valid(r"[1-9][0-9]{0,20}",proof["run_id"])
         and valid(r"gf-[a-f0-9]{32}",proof["backup_id"]), "unrecognized sanitized publication proof")
    print("D04_LAB_PUBLICATION_READY "+json.dumps(proof,sort_keys=True,separators=(",",":")),flush=True)


def append_output(k,v):
    need(k in ("armed","ready","skip_a") and type(v) is bool,"invalid fixed Actions result")
    out=Path(os.environ["GITHUB_OUTPUT"])
    need(out.is_file() and not out.is_symlink() and out.resolve().is_relative_to(RUNNER_ROOT),
         "untrusted Actions output file")
    with out.open("a",encoding="ascii") as stream:
        stream.write(k+"="+("true" if v else "false")+"\n")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("step",choices=("prepare","publish-check"))
    p.add_argument("--lane",type=Path,required=True)
    p.add_argument("--product",type=Path,required=True)
    args=p.parse_args()
    try:
        if args.step=="prepare":
            armed=prepare(args.lane,args.product)
            skip=not armed and code_landing(args.lane)
            append_output("armed",armed)
            append_output("skip_a",skip)
            if skip:
                print("D04_LAB_CODE_LANDING: preflight only; no KVM or artifacts",flush=True)
        else:
            publish_check(args.lane,args.product)
            append_output("ready",True)
    except Exception as fault:
        # Keep raw paths, command arguments, B cert contents and subprocess stderr out.
        print("D04_LAB_DELIVERY_REFUSED",type(fault).__name__,file=sys.stderr)
        raise SystemExit(3)
