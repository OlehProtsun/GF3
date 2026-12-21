"""Exact, disposable-only diagnostic subjects (not canonical CI and never release authority).
Archives belong to two reviewed, read-only host workflows. A usable native result additionally requires a
distinct independently enrolled runtime signer, actual raw guest + external witness and source-specific compiled EF.
"""
import hashlib
import json
from gfctl.core.lab import Blocked

PILOT="252a41c029e4d0c72ef9a21bf9b3935e5d5d93d3"
SERIAL="a6c305e15cda04aa574b07ea434327a6712d62a0"
# Only the separately reviewed capture program may produce the enriched receipt. Add a new exact SHA after review, never a wildcard.
NATIVE_RUNS=frozenset({("bef0070c22598270747fba9e047da90a08d40b93",50837936791)})
BASE_SCHEMA="409025dbfc4154af603c0966cc9f5f390b5cf0ee4560695dab43deab6a002263"
ONE_SCHEMA="e7ee5687d83bb39bec77e1c2d8c5d4bcafb9c82b1a3ea29dc753331e5327574d"
TWO_SCHEMA="bde4830292ebd93813adfa191602ec59fedaa30a0e175511bfd888bda3cd03df"
# In order: reviewed workflow revision, exact product Git tree, hosted run, artifact ID, SHA-256 of GitHub ZIP, expected EF count/schema.
SUBJECTS={
  "3da3c9d10177e75ceeb9508dcecfe7fd06049492":(PILOT,"a0bf238fb368d59d23ad5334f275da8280f37902",50821646278,17447070793,"02804ec3fee9eeecd1b5ec2fd2b7cef2ba028e2a0eea9995174ec26c59b48bc8",90,BASE_SCHEMA),
  "864b7e52e410a47165103f9fb4256c3a7e7787ee":(SERIAL,"64c48421537cde2766366c90003cb731b78b6d9e",50832901780,17449959734,"2eea5f04c33aeac2d149f12b41a3fa8ed45b11e5117e6ec811beb0a00a8194c4",90,BASE_SCHEMA),
  "e65a767ad7c58d983484375073a958bd944f6a93":(SERIAL,"894924dfd9877b652edcb4d47a052d1c8d16f721",50832901780,17452655284,"8249be491890eddf6287a83b9c52d7a293ed7f70759b93f687df9c5591e94137",91,ONE_SCHEMA),
  "4967efe8d66d1e5d27022ff944c54cdd83cb47d1":(SERIAL,"d82520f07b2d977891ec9c4d3829b27cd952dfb2",50832901780,17451911723,"34660b468e50e9dbdb2737490e1846e69a8ee55dd5accda5b6442d3c6dc6382d",92,TWO_SCHEMA),
  "059cd0030a23e64272cb2af1235b8bfd46d2ab89":(SERIAL,"a9509b4bc8676d97af3702d6a70165866799a541",50832901780,17450299057,"bc08b73b59de7e2a89b760adcccec93351ccf95055bb13635b67446e10f2be86",92,TWO_SCHEMA),
}

def need(value, message):
    if not value: raise Blocked(message)

def subject(slot,c):
    identity=SUBJECTS.get(slot.get("release"))
    need(identity is not None,"no accepted disposable stock source for this release")
    control,tree,run,artifact,zip_hash,count,schema=identity
    need(c.get("controller_sha")==control and c.get("run")==slot.get("ci_run_id")==run and type(c.get("attempt")) is int and c["attempt"]==1 and
         c.get("artifact_id")==artifact and c.get("artifact_sha256")==zip_hash and slot.get("schema_sha256")==schema,
         "wrong stock source workflow, run, artifact or schema")
    return control,tree,count

def corroborate(h,base,slot,c,producer,native,folder):
    """Read positive raw evidence only after the normal clean consumer signature check, not an operator boolean."""
    control,tree,count=subject(slot,c)
    need(native.get("runtime_issuer") and native["runtime_issuer"]!=base["signer"] and
         native["runtime_issuer"]==h.doc(h.CONSOLE).get("r4_lab_consumer_signer") and
         h.match(native.get("source_issuer"),h.FPR) and native["source_issuer"] not in (base["signer"],native["runtime_issuer"]) and
         type(native.get("consumer_run")) is int and (native.get("consumer_workflow_sha"),native["consumer_run"]) in NATIVE_RUNS,
         "missing distinct source, native runtime and installed-host authority")
    need(native.get("native_ubuntu_guest") is True and native.get("real_authorized_gf_write_committed") is True and
         native.get("actual_native_daemon_started_empty") is True and native.get("ef_entry_count")==count and
         native.get("product_tree")==producer.get("product_tree")==tree and native.get("producer_workflow_sha")==control,
         "source tree, clean daemon, physical consumer or real app commit not witnessed")
    console=h.doc(h.CONSOLE)
    source=native["source_issuer"];ring=h.TRUST/"r4-source.gpg";src=folder/"offhost-oci.json";sig=folder/"offhost-oci.json.sig"
    need(console.get("r4_lab_source_signer")==source and source not in {base["signer"],native["runtime_issuer"]},
         "the independent immutable source signer is not enrolled")
    h.trusted(ring,bounded=1<<20);h.trusted(src);h.trusted(sig);subject_bytes=src.read_bytes()
    auth=h.execute(["/usr/bin/gpgv","--homedir",str(h.TRUST),"--keyring",str(ring),"--status-fd","1",str(sig),str(src)])
    h.verified_signature(auth.stdout.decode(),source)
    doc=json.loads(subject_bytes,object_pairs_hook=h.pairs)
    expected={"format":"gfctl-verified-export-subject/1","scope":"disposable-lab-only","release_eligible":False,
              "product_sha":slot["release"],"product_tree":tree,"controller_sha":control,"run":c["run"],"attempt":1,
              "artifact_id":c["artifact_id"],"artifact_sha256":c["artifact_sha256"],"archive_sha256":producer["archive_sha256"],
              "platform_digest":slot["image_digest"],"config_digest":slot["image_id"],"ef_count":count,"schema":slot["schema_sha256"],
              "producer_bytes_sha256":hashlib.sha256((folder/"producer.json").read_bytes()).hexdigest(),
              "source_signer":source,"source_ring_sha256":hashlib.sha256(ring.read_bytes()).hexdigest()}
    need(all(type(doc.get(k)) is type(v) and doc.get(k)==v for k,v in expected.items()),
         "independent signed source subject differs from actual native or exact exporter")
    def payload(name,checksum,limit=2<<20):
        p=folder/name;h.trusted(p,bounded=limit);raw=p.read_bytes()
        need(hashlib.sha256(raw).hexdigest()==checksum,"raw independent evidence not bound by attestor: "+name)
        return json.loads(raw,object_pairs_hook=h.pairs)
    body=payload("guest-observed.json",native.get("consumer_guest_result_sha256"))
    outer=payload("host-witness.json",native.get("independent_host_witness_sha256"))
    cat=payload("compiled-ef.json",native.get("compiled_bytes_sha256"),8<<20)
    need(body.get("format")=="gfctl-native-stock-observed/1" and all(body.get(k)==native.get(k) and type(body.get(k))==type(native.get(k))
         for k in ("consumer_vm_uuid","consumer_machine_id","boot_id","container_id","product_sha","product_tree","archive_sha256","platform_digest",
                   "config_digest","runtime_image_id","id_semantics","rootfs_chain_sha256","health_200","html_equals_archive","actual_js_bytes",
                   "authenticated_gif_verified","integrity_ok","no_external_route","producer_signature_verified","ef_entry_count","fk_violations",
                   "actual_native_daemon_started_empty","real_authorized_gf_write_committed","compiled_bytes_sha256")),
         "signed native summary differs from genuine observed guest output")
    need(outer.get("kind")=="gf3-ephemeral-qemu/1" and outer.get("accel")=="KVM" and outer.get("serial_console") is True and
         outer.get("firmware_console_independent") is True and outer.get("egress_denied") is True and type(outer.get("shared_mounts")) is int and
         outer["shared_mounts"]==0 and outer.get("vm_uuid")==body["consumer_vm_uuid"] and outer.get("machine_id")==body["consumer_machine_id"] and
         h.match(body.get("boot_id"),h.UUID) and outer.get("boot_id")==body["boot_id"],"no matching independently observed boot and sealed machine")
    need(type(cat.get("migrations")) is list and len(cat["migrations"])==count,"foreign compiled EF evidence")
