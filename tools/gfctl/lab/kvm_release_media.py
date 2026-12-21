"""Publish TEST-only release slots for one positively identified new physical KVM guest.
No artifact can enter by URL, environment tag or generic success label. The release voter
requires a separately reviewed immutable native consumer result plus GitHub source archives.
"""
import hashlib, json, os, re, shutil, stat, zipfile
from pathlib import Path
from gfctl.adapters import qualified_stock
from gfctl.contracts import digest
from gfctl.core import migrations

NAMES=("r3","baseline","first","second","control")
REVISIONS=tuple(qualified_stock.SUBJECTS)
# Set only after reading completed five-guest run and both independent job artifact records.
# Until then the public path cannot qualify any inputs. (run, exact control SHA, artifact ID, SHA-256, bytes)
REVIEWED_ARTIFACT=(50837936791,"bef0070c22598270747fba9e047da90a08d40b93",17454503373,"36d5825813f0e42d7e7eb30315dbb9504e50e63aeff165f0528dd4f53ee85b71",189159)
FIXED_FILES=("host-witness.json","guest-observed.json","compiled-ef.json","producer.json","offhost-oci.json",
             "offhost-oci.json.sig","installed-oci-manifest.json","installed-oci-config.json","clean-consumer.json","clean-consumer.json.sig")
RINGS=("source-issuer.gpg","r4-consumer.gpg")
def need(ok,msg):
    if not ok:raise ValueError(msg)
def private_container(root):
    st=root.lstat()
    need(root.resolve()==root and stat.S_ISDIR(st.st_mode) and not st.st_mode&0o077 and st.st_uid==os.getuid(),
         "private unredirected runner workspace required")
def ordinary(p,cap):
    s=p.lstat()
    need(p.resolve()==p and stat.S_ISREG(s.st_mode) and s.st_uid==os.getuid() and 0<s.st_size<=cap,"unmanaged input")
    return p
def bytes_one(z,n,cap):
    e=z.getinfo(n);need(not e.is_dir() and e.flag_bits&1==0 and 0<e.file_size<=cap and
                         stat.S_IFMT(e.external_attr>>16) in (0,stat.S_IFREG),"unexpected or unsafe public artifact member")
    b=z.read(n);need(len(b)==e.file_size,"truncated public artifact member");return b
def public_inputs(m,stage,pack):
    need(REVIEWED_ARTIFACT is not None,"no completed native artifacts are admitted for this tool revision")
    run,control,aid,checksum,size=REVIEWED_ARTIFACT
    top=Path(os.environ["RUNNER_TEMP"]);need(pack==top/"gf3-r4-release-input"/"native.zip","unknown evidence archive")
    private_container(pack.parent);ordinary(pack,32<<20)
    need(type(aid) is int and aid>0 and pack.stat().st_size==size and m.digest(pack)==checksum and (control,run) in qualified_stock.NATIVE_RUNS,
         "wrong independent immutable native export")
    names={"summary.json",*RINGS}|{sha+"/"+n for sha in REVISIONS for n in FIXED_FILES}
    with zipfile.ZipFile(pack) as z:
        entries=[x for x in z.infolist() if not x.is_dir()]
        need(len(entries)==len(names) and set(x.filename for x in entries)==names,"unexpected slot count, evidence path or key")
        for n in sorted(names):
            p=stage/n;p.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
            m.put(p,bytes_one(z,n,8<<20 if n.endswith("/compiled-ef.json") else 1<<20))
    summ=m.readj(stage/"summary.json")
    need(summ.get("controller")==control and summ.get("completed")==list(NAMES) and summ.get("failed")=={} and summ.get("total_distinct_boot_disks")==5
         and summ.get("separate_source_issuer") is True,"independent aggregate is not all five distinct clean native successes")
    return run,control

def build(m,state,md,base,console,archive):
    """Bit-exact source, native signed output and independent console pins. Keys in the guest are public only."""
    temp=Path(os.environ["RUNNER_TEMP"]);stage=state/"native-release-evidence";stage.mkdir(mode=0o700)
    run,control=public_inputs(m,stage,archive)
    private_container(temp/"gf3-clean-subjects")
    target=md/"r4-releases";target.mkdir(mode=0o755)
    cons=dict(console);pins={};slots=[];vmids=set();machineids=set();signers=set();previous=None
    for label,revision in zip(NAMES,REVISIONS):
        path=stage/revision;src=m.readj(path/"offhost-oci.json");receipt=m.readj(path/"clean-consumer.json")
        p=m.readj(path/"producer.json");observed=m.readj(path/"guest-observed.json");witness=m.readj(path/"host-witness.json")
        source_fp=src.get("source_signer");runtime_fp=receipt.get("runtime_issuer");current=(source_fp,runtime_fp);signers.add(current)
        need(all(m.HOST.match(f,m.HOST.FPR) for f in current) and len({*current,base["signer"]})==3 and
             src["source_ring_sha256"]==m.digest(stage/"source-issuer.gpg") and receipt.get("source_issuer")==source_fp,
             "source, native observer and host issuer must be separately bound")
        for ring,fpr,proof in (("source-issuer.gpg",source_fp,"offhost-oci.json"),("r4-consumer.gpg",runtime_fp,"clean-consumer.json")):
            auth=m.cmd("/usr/bin/gpgv","--homedir",state/"source-trust","--status-fd","1","--keyring",stage/ring,path/(proof+".sig"),path/proof)
            m.HOST.verified_signature(auth.decode(),fpr)
        exported,tree,p_run,aid,p_zip,count,schema=qualified_stock.SUBJECTS[revision]
        cat=m.readj(path/"compiled-ef.json");oci=temp/"gf3-clean-subjects"/label/"application.oci.tar"
        ordinary(oci,650<<20);private_container(oci.parent)
        plat="sha256:"+m.digest(path/"installed-oci-manifest.json");cfg="sha256:"+m.digest(path/"installed-oci-config.json")
        need(receipt.get("scope")=="disposable-lab-only" and receipt.get("release_eligible") is False and receipt.get("consumer_workflow_sha")==control
             and receipt.get("consumer_run")==run and src["product_tree"]==receipt["product_tree"]==p["product_tree"]==tree and
             receipt["product_sha"]==p["product_sha"]==src["product_sha"]==revision and src["schema"]==schema and src["ef_count"]==count
             and src["run"]==p_run and src["artifact_id"]==aid and src["artifact_sha256"]==p_zip and src["controller_sha"]==exported
             and src["platform_digest"]==receipt["platform_digest"]==plat and src["config_digest"]==receipt["config_digest"]==cfg
             and src["producer_bytes_sha256"]==m.digest(path/"producer.json") and src["archive_sha256"]==receipt["archive_sha256"]==p["archive_sha256"]==m.digest(oci)
             and len(cat["migrations"])==count and receipt.get("compiled_bytes_sha256")==m.digest(path/"compiled-ef.json")
             and receipt.get("consumer_guest_result_sha256")==m.digest(path/"guest-observed.json")
             and receipt.get("independent_host_witness_sha256")==m.digest(path/"host-witness.json"),"signed release/guest bytes disagree")
        need(receipt["consumer_vm_uuid"]==observed["consumer_vm_uuid"]==witness["vm_uuid"] and receipt["consumer_machine_id"]==observed["consumer_machine_id"]==witness["machine_id"]
             and receipt["boot_id"]==observed["boot_id"]==witness["boot_id"] and witness["accel"]=="KVM" and witness["shared_mounts"]==0 and
             all(receipt.get(k) is True and observed.get(k) is True for k in ("actual_native_daemon_started_empty","real_authorized_gf_write_committed","health_200",
                 "html_equals_archive","authenticated_gif_verified","integrity_ok","no_external_route","producer_signature_verified"))
             and base["vm_uuid"]!=witness["vm_uuid"] and base["machine_id"]!=witness["machine_id"],"native execution or independent boot absent")
        vmids.add(witness["vm_uuid"]);machineids.add(witness["machine_id"])
        ci={"format":"gfctl-release-lab-ci/1","release_eligible":False,"repository":"OlehProtsun/GF3","workflow":".github/workflows/r4-lab-stock-oci.yml",
            "workflow_id":462596404,"job":"export-stock","controller_sha":exported,"run":p_run,"attempt":1,"artifact_id":aid,"artifact_sha256":p_zip,
            "producer_sha256":digest(p),"consumer_sha256":digest(receipt)}
        out=target/revision;out.mkdir(mode=0o755)
        for n in FIXED_FILES:shutil.copyfile(path/n,out/n)
        # Keep the huge OCI on the read-only per-VM ISO; only these exact paths may be imported.
        if revision!=base["release"]:shutil.copyfile(oci,out/"application.oci.tar")
        m.put(out/"ci-proof.json",m.raw(ci))
        change=None
        if previous:
            older,old_schema=previous
            verdict=migrations.plan(older,cat,[x["id"] for x in older["migrations"]],baseline_schema=old_schema,observed_schema=old_schema)
            need(verdict["eligible"] and verdict["risk"] in {"N","A","A*"} and len(verdict["pending"])==(0 if label in ("baseline","control") else 1),
                 "unreviewed or inconsistent compiled schema transition")
            change=verdict["risk"]=="N" and old_schema==schema and digest(older)==digest(cat)
        previous=cat,schema
        slot={"release":revision,"image_digest":plat,"image_id":cfg,"schema_sha256":schema,"catalog_sha256":digest(cat),
              "ci_run_id":p_run,"ci_proof_sha256":digest(ci),"rollback_compatible":change is True}
        need((label=="r3" and all(slot[k]==base[k] for k in ("release","image_digest","image_id","schema_sha256"))) or label!="r3",
             "bootstrap baseline differs from separately attested slot")
        pins[revision]={k:ci[k] for k in ("artifact_id","artifact_sha256","producer_sha256","consumer_sha256")};slots.append(slot)
    need(len(signers)==1 and len(machineids)==len(vmids)==5 and slots[-1]["rollback_compatible"] is True and
         not slots[2]["rollback_compatible"] and not slots[3]["rollback_compatible"],"not five distinct machines or wrong rollback controls")
    source_fp,runtime_fp=signers.pop();d={"format":"gfctl-release-set/1","binding":{k:base[k] for k in m.HOST.BIND_FIELDS},"slots":slots}
    m.put(md/m.HOST.RELEASE_SET,m.raw(d))
    m.keytool(state,"--local-user",base["signer"],"--digest-algo","SHA256","--detach-sign","--output",md/(m.HOST.RELEASE_SET+".sig"),md/m.HOST.RELEASE_SET)
    cons.update(r4_release_set_sha256=m.digest(md/m.HOST.RELEASE_SET),r4_release_lane="isolated-qualification@1",r4_qualification_receipts=pins,
                r4_lab_consumer_signer=runtime_fp,r4_lab_source_signer=source_fp)
    for n in RINGS:shutil.copyfile(stage/n,state/n)
    return cons
