"""Offline release evidence. An isolated OCI/export trial is never a canonical release pass."""
import re
from gfctl.contracts import digest
from gfctl.adapters import qualified_stock
from gfctl.core.lab import Blocked
from gfctl.core.release import JOBS,REPO,WORKFLOW,WORKFLOW_ID
LAB_JOB="export-stock"
LAB_WORKFLOW=".github/workflows/r4-lab-stock-oci.yml"
LAB_WORKFLOW_ID=462596404
LAB_CONTROL="252a41c029e4d0c72ef9a21bf9b3935e5d5d93d3"
LAB_LANE="isolated-qualification@1"
H=r"[0-9a-f]{64}"
def need(b,s):
    if not b:raise Blocked(s)
def matches(v,p):
    return type(v) is str and re.fullmatch(p,v) is not None
def pos(v):
    return type(v) is int and v>0
def read(h,p):
    import json
    h.trusted(p,bounded=2<<20)
    return json.loads(p.read_bytes(),object_pairs_hook=h.pairs)

def canonical(slot,c):
    need(c.get("format")=="gfctl-release-ci/1" and c.get("repository")==REPO and c.get("head_repository")==REPO
        and (c.get("ref")=="refs/heads/PROD2" or matches(c.get("ref"),r"refs/heads/codex/gf3-[a-zA-Z0-9._/-]{1,125}"))
        and c.get("workflow")==WORKFLOW and c.get("workflow_id")==WORKFLOW_ID and c.get("event")=="push"
        and c.get("latest") is True and c.get("status")=="completed" and c.get("conclusion")=="success"
        and c.get("sha")==slot["release"] and c.get("run")==slot["ci_run_id"] and pos(c.get("attempt")),"canonical CI release identity was not observed")
    jobs=c.get("jobs")
    need(type(jobs) is list and len(JOBS)<=len(jobs)<=100 and all(type(j) is dict and type(j.get("name")) is str for j in jobs),"invalid complete job inventory")
    by={j["name"]:j for j in jobs}
    need(len(by)==len(jobs) and JOBS<=by.keys(),"missing or duplicate required CI job")
    for n in JOBS:
        j=by[n]
        need(all(c[k]==j.get(k) for k in ("sha","run","attempt","status","conclusion")),"required exact-SHA check not green in this attempt")
    return "canonical-captured"

def isolated(h,base,slot,c,folder,console):
    # This alternative cannot be entered by an application or production-looking role, a lone
    # manifest signature, a publisher's self-assertion, an unimported archive, or the pilot alone.
    need(base["host_id"]=="lab-a" and base["scenario"]=="new" and base["isolation"]=="internal-only-no-shares"
         and console.get("kind")=="gfctl-disposable-vm" and console.get("independent_console") is True
         and console.get("block_external_egress") is True and console.get("delivery_sinks")=="loopback-only"
         and console.get("r4_release_lane")==LAB_LANE,"only independently enrolled isolated qualification guest may use test evidence")
    control,tree,_=qualified_stock.subject(slot,c)
    extra=console.get("r4_qualification_receipts",{}).get(slot["release"])
    need(type(extra) is dict and c.get("format")=="gfctl-release-lab-ci/1" and c.get("release_eligible") is False
         and c.get("repository")==REPO and c.get("workflow")==LAB_WORKFLOW and c.get("workflow_id")==LAB_WORKFLOW_ID and c.get("job")==LAB_JOB
         and c.get("controller_sha")==control and c.get("run")==slot["ci_run_id"] and pos(c.get("attempt")) and pos(c.get("artifact_id"))
         and all(matches(c.get(k),H) for k in ("artifact_sha256","producer_sha256","consumer_sha256")) and
         extra=={k:c[k] for k in ("artifact_id","artifact_sha256","producer_sha256","consumer_sha256")},"unbound qualification source")
    producer=read(h,folder/"producer.json");consumer=read(h,folder/"clean-consumer.json")
    need(c["producer_sha256"]==digest(producer) and c["consumer_sha256"]==digest(consumer),"qualified producer or consumer content differs")
    fingerprint=console.get("r4_lab_consumer_signer")
    need(h.match(fingerprint,h.FPR) and fingerprint!=base["signer"],"independent clean-guest attestor not enrolled")
    key=h.TRUST/"r4-consumer.gpg";sig=folder/"clean-consumer.json.sig"
    h.trusted(key,bounded=1<<20);h.trusted(sig)
    result=h.execute(["/usr/bin/gpgv","--homedir",str(h.TRUST),"--keyring",str(key),"--status-fd","1",str(sig),str(folder/"clean-consumer.json")])
    h.verified_signature(result.stdout.decode(),fingerprint)
    output=producer["output"]
    need(producer.get("product_sha")==slot["release"] and producer.get("product_tree")==tree and producer.get("run_id")==str(c["run"])
         and producer.get("attempt")==str(c["attempt"]) and producer.get("workflow_sha")==control
         and producer.get("registry_publication") is False and producer.get("release_eligible") is False
         and matches(producer.get("archive_sha256"),H) and pos(producer.get("archive_bytes")) and matches(producer.get("index_json_sha256"),H)
         and output.get("source_sha")==slot["release"] and output.get("platform")=="linux/amd64" and output.get("platform_digest")==slot["image_digest"]
         and output.get("config_digest")==slot["image_id"] and pos(output.get("verified_unpacked_bytes")) and pos(output.get("layers")),"invalid or different stock image producer output")
    expected={"format":"gfctl-clean-oci/1","scope":"disposable-lab-only","product_sha":slot["release"],"product_tree":producer["product_tree"],
              "producer_workflow_sha":control,"archive_sha256":producer["archive_sha256"],"platform_digest":slot["image_digest"],"config_digest":slot["image_id"]}
    need(all(consumer.get(k)==v for k,v in expected.items()) and str(consumer.get("producer_run_id"))==str(c["run"])
         and str(consumer.get("producer_attempt"))==str(c["attempt"]) and consumer.get("release_eligible") is False and
         all(consumer.get(k) is True for k in ("health_200","html_equals_archive","authenticated_gif_verified","integrity_ok","no_external_route","producer_signature_verified"))
         and pos(consumer.get("actual_js_bytes")) and pos(consumer.get("ef_entry_count")) and type(consumer.get("fk_violations")) is int and consumer["fk_violations"]==0
         and matches(consumer.get("rootfs_chain_sha256"),"sha256:"+H) and matches(consumer.get("container_id"),H)
         and matches(consumer.get("consumer_guest_result_sha256"),H) and h.match(consumer.get("consumer_vm_uuid"),h.UUID)
         and h.match(consumer.get("consumer_machine_id"),h.ID) and consumer["consumer_vm_uuid"]!=base["vm_uuid"] and consumer["consumer_machine_id"]!=base["machine_id"],
         "no independent clean runtime, static asset, application write and EF proof")
    modes={"config-id-match":slot["image_id"],"descriptor-platform-id":slot["image_digest"]}
    need(consumer.get("id_semantics") in modes and consumer.get("runtime_image_id")==modes[consumer["id_semantics"]],"consumer reported an unknown daemon image identity")
    qualified_stock.corroborate(h,base,slot,c,producer,consumer,folder)
    return LAB_LANE

def verify_slot(h,base,slot):
    folder=h.MEDIA/"r4-releases"/slot["release"];c=read(h,folder/"ci-proof.json")
    need(digest(c)==slot["ci_proof_sha256"],"CI proof differs from signed release set")
    if c.get("format")=="gfctl-release-lab-ci/1":return isolated(h,base,slot,c,folder,h.doc(h.CONSOLE))
    return canonical(slot,c)
