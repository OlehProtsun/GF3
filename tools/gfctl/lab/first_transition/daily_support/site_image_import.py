#!/usr/bin/env python3
"""Explicit owner-approved local image placement, NOT Deploy.
Fixed production entry paths; isolated native test uses the same component with private stock fixture Control.
Never creates an authority, changes daemon settings, modifies a container/volume or removes an image."""
from __future__ import annotations
import argparse, base64, hashlib, importlib.util, json, os, re, stat, sys, tarfile, time
from pathlib import Path
SOURCE_SHA="0e771d21d30ba1b6807ce33b1e54b21fa46087872925482f889f0e9373504903"
helper=Path(__file__).resolve().with_name("publisher_image.py")
if hashlib.sha256(helper.read_bytes()).hexdigest()!=SOURCE_SHA:raise SystemExit("unreviewed publisher implementation")
spec=importlib.util.spec_from_file_location("publisher_image",helper);p=importlib.util.module_from_spec(spec);spec.loader.exec_module(p)
APPROVAL_PRINCIPAL="gf3-publisher-import-approval";APPROVAL_NAMESPACE="gf3-single-host-publisher-import-v1"
PUBLISHER_PRINCIPAL="gf3-managed-startup-publisher";PUBLISHER_NAMESPACE="gf3-daily-publisher-receipt-v1"
INBOX=Path("/var/lib/gf3-deploy/publisher-incoming")
TRUST=Path("/etc/gfctl-v2-managed-hooks/trust")
FIXED_TOOL=Path("/usr/local/libexec/gf3-publisher-import")
ARTIFACTS={"image.oci.tar","image.json","installed-oci-manifest.json","installed-oci-config.json","canonical-ci.json",
           "publisher-observation.json","compiled-catalog.json","qualification.json","qualification.json.sig",
           "publisher-signing-receipt.json","publisher-signing-receipt.json.sig"}
SIGNAMES={"import-approval.json","import-approval.json.sig"}
def need(v,m):p.need(v,m)
def exact_dict(x,keys):need(type(x) is dict and set(x)==set(keys),"unexpected approved document fields")
def canon(x):return p.canonical(x)
def h(x):return p.sha(x)
def typed_hex(x,n):return type(x) is str and re.fullmatch(r"[a-f0-9]{%s}"%n,x) is not None

def secure_dir(c,ctl,path):
    c.trusted_directory(path,ctl.uid);need(stat.S_IMODE(path.lstat().st_mode)==0o700,"publisher inbox must be private")
def verify_role(c,ctl,trust,raw,sig,role,principal,namespace):
    need(role in ("publisher","approval"),"unsupported new scope")
    roles={}
    for k in ("publisher","site","approval"):
        ns={"publisher":"gf3-same-host-managed-hooks-publisher-v1","site":"gf3-same-host-managed-hooks-site-v1","approval":"gf3-same-host-managed-hooks-stage-approval-v1"}[k]
        prefix=(f'gf3-hook-{k} namespaces="{ns}" ssh-ed25519 ').encode("ascii")
        data=c.sealed_read(trust/k,ctl.uid,512)
        need(data.startswith(prefix) and re.fullmatch(rb"[A-Za-z0-9+/]{68}\n",data[len(prefix):]),"unknown pre-enrolled role")
        roles[k]=data[len(prefix):]
    need(len(set(roles.values()))==3,"publisher/site/import approvals must remain different keys")
    authority=(principal+' namespaces="'+namespace+'" ssh-ed25519 ').encode("ascii")+roles[role]
    need(sig.startswith(b"-----BEGIN SSH SIGNATURE-----\n"),"not an SSHSIG")
    c._verify_purpose_signature(raw,sig,authority,principal,namespace)
    pub_blob=base64.b64decode(roles[role].strip(),validate=True)
    return "SHA256:"+base64.b64encode(hashlib.sha256(pub_blob).digest()).decode("ascii").rstrip("=")

def read_doc(c,ctl,box,name,limit=1<<20):
    raw=c.sealed_read(box/name,ctl.uid,limit);doc=p.json_doc(raw);need(type(doc) is dict and canon(doc)==raw,"noncanonical delivery document")
    return doc,raw
def only_safe_names(out,row):
    """Docker load must never retag an unrelated existing image or import extra platform images."""
    allowable={"gf3-publisher-local:"+row["target"],"docker.io/library/gf3-publisher-local:"+row["target"]}
    arch=row["platform_digest"];cfg=row["config_digest"]
    with tarfile.open(out/"image.oci.tar","r:") as ar:
        def doc(path):
            seen=[t for t in ar.getmembers() if t.name.removeprefix("./")==path];need(len(seen)==1 and seen[0].isfile() and 0<seen[0].size<=4<<20,"unexpected OCI delivery descriptor roster")
            return p.json_doc(ar.extractfile(seen[0]).read())
        def ref(v):
            need(type(v) is dict,"invalid descriptor metadata")
            ann=v.get("annotations",{});need(type(ann) is dict,"invalid annotations")
            for key in ("org.opencontainers.image.ref.name","io.containerd.image.name"):
                if key in ann:
                    # Buildx OCI exporter may emit a short tag ref alongside the full containerd name.
                    short=(key=="org.opencontainers.image.ref.name" and ann[key]==row["target"] and ann.get("io.containerd.image.name") in allowable)
                    need(ann[key] in allowable or short,"archive would introduce a nonapproved tag")
        d=doc("index.json")
        for _ in range(3):
            ref(d);m=d["manifests"];need(type(m) is list and len(m)==1,"extra platform or attestation in delivery archive");item=m[0];ref(item)
            if item["digest"]==arch:
                need(item.get("mediaType")=="application/vnd.oci.image.manifest.v1+json","target is not a platform manifest");break
            need(item["mediaType"]=="application/vnd.oci.image.index.v1+json" and p.DIG.fullmatch(item["digest"]),"unexpected nested descriptor")
            d=doc("blobs/sha256/"+item["digest"][7:])
        else:raise ValueError("ambiguous nested OCI")
        man=doc("blobs/sha256/"+arch[7:]);ref(man);need(man["config"]["digest"]==cfg,"different runtime config")
        if any(t.name.removeprefix("./")=="manifest.json" for t in ar.getmembers()):
            docker=doc("manifest.json");need(type(docker) is list and len(docker)==1,"additional Docker image records")
            record=docker[0];need(record.get("Config")=="blobs/sha256/"+cfg[7:] and
                record.get("Layers")==["blobs/sha256/"+v["digest"][7:] for v in man["layers"]],"compatibility manifest differs from owned OCI")
            tags=record.get("RepoTags") or [];need(type(tags) is list and len(set(tags))==len(tags) and set(tags)<=allowable,"foreign Docker import tags")
    return sorted(allowable)

def verified_delivery(c,ctl,trust,box,tool,scope):
    secure_dir(c,ctl,box)
    names={f.name for f in box.iterdir()}
    need(ARTIFACTS<=names and names<=ARTIFACTS|SIGNAMES|{"baseline-compiled-catalog.json"} and
         bool("import-approval.json" in names)==bool("import-approval.json.sig" in names),"incomplete or unexpected publisher inbox contents")
    for f in box.iterdir():
        s=p.distinct(f);need(s.st_uid==ctl.uid and not s.st_mode&0o022,"untrusted incoming publisher artifact")
    row,ih,ci,ch=p.verify_archive(box,tool);need(row["scope"]==scope,"publisher delivery scope mismatch")
    obs,ob=p.canonical_file(box/"publisher-observation.json");q,qb=read_doc(c,ctl,box,"qualification.json",16384)
    c.verify_site_signature(qb,c.sealed_read(box/"qualification.json.sig",ctl.uid,8192),trust/"startup-qualification",
        uid=ctl.uid,principal="gf3-managed-startup-publisher",namespace="gf3-single-host-startup-qualification-v1",role="publisher")
    receipt,rb=read_doc(c,ctl,box,"publisher-signing-receipt.json",16384)
    fingerprint=verify_role(c,ctl,trust,rb,c.sealed_read(box/"publisher-signing-receipt.json.sig",ctl.uid,8192),"publisher",PUBLISHER_PRINCIPAL,PUBLISHER_NAMESPACE)
    machine=c.sealed_read(ctl.machine,ctl.uid,64).decode("ascii").strip()
    need(typed_hex(machine,32),"site machine unavailable")
    expected={"kind":"gf3-daily-publisher-signing-receipt/1","scope":("owner-local-qualification-only;not-install-or-deploy" if scope=="publisher-canonical" else "isolated-lab;not-production"),
        "archive_sha256":row["archive_sha256"],"image_json_sha256":ih,"observation_sha256":ob,
        "canonical_ci_sha256":ch,"qualification_sha256":h(qb),"role_fingerprint":fingerprint,
        "site_machine_sha256":h(("gf3-same-host-release-v1:"+machine).encode("ascii")),
        "ci":{"run":ci.get("run_id"),"attempt":ci.get("attempt")}}
    need(receipt==expected,"signed publisher delivery differs from exact archive/observations")
    fixed={"kind":"gf3-startup-observed-qualification/1","normal":"observed-existing-enrolled-volume-verify-only",
           "before":obs["before"],"target":row["target"],"release_tree":row["release_tree"],
           **{k:obs[k] for k in ("before_schema","before_history","expected_schema","expected_history")},**obs["image"]}
    need(q==fixed and set(obs["image"])==p.IDENTITY_FIELDS and obs.get("kind")=="gf3-publisher-observation/1" and obs.get("scope")==scope and
         obs.get("image_json_sha256")==ih and obs.get("archive_sha256")==row["archive_sha256"] and obs.get("canonical_ci_sha256")==ch and
         obs.get("target")==q["target"] and obs.get("release_tree")==q["release_tree"] and
         obs.get("canonical_push_verified") is (scope=="publisher-canonical") and q["before_schema"]==q["expected_schema"] and q["before_history"]==q["expected_history"]
         and all(q[k]==row[k] for k in ("platform_digest","config_digest","rootfs_sha256")) and
         q["id_semantics"]=="descriptor-platform-id" and q["release_image_id"]==row["platform_digest"],"publisher qualification not exact same-schema OCI descriptor")
    need(obs["normal"]=={"argv_count":0,"network":"none","actual_exit_code":0,"http_status":200,"can_connect":True,
         "integrity_ok":True,"foreign_key_errors":0,"source_unchanged":True,"db_inode_unchanged":True,"media_unchanged":True},"no complete normal verify-only witness")
    raw=p.read_bounded(box/"compiled-catalog.json",16<<20);target_catalog,ids=p.compiled_ids(raw)
    need(h(raw)==obs["compiled_sha256"] and ids==obs["compiled_ids"],"compiled catalog differs from signed receipt")
    if "baseline-compiled-catalog.json" in names:
        old=p.read_bounded(box/"baseline-compiled-catalog.json",16<<20)
        need(h(old)==obs["baseline_catalog_sha256"] and p.compiled_ids(old)==(target_catalog,ids),"baseline compiled identity changed")
    else:need(q["before"]=="1a8d5da3f2a1e874bba2a8e59232fee01cec880f" and row["release_tree"]=="7ac0982e4c1369a6f57ecd8e51f4e83401fc3d09" and obs["baseline_catalog_sha256"] is None,"prior actual EF catalog needed")
    refs=only_safe_names(box,row)
    return row,q,ci,{"publisher_receipt_sha256":h(rb),"qualification_sha256":h(qb),"observation_sha256":ob,"image_json_sha256":ih,
                    "canonical_ci_sha256":ch,"archive_sha256":row["archive_sha256"],"archive_bytes":row["archive_bytes"],"possible_local_refs":refs}
def image_list(daemon):
    # Inventory all old IDs, tags and immutable repository digests; preserve old image metadata after import.
    rows=daemon.command("image","ls","--no-trunc","--digests","--format","{{json .}}").stdout.splitlines()
    result=[]
    for b in rows:
        doc=p.json_doc(b);line={k:doc[k] for k in ("ID","Repository","Tag","Digest")};need(p.DIG.fullmatch(line["ID"]),"unexpected image inventory ID");result.append(line)
    return sorted(result,key=lambda d:canon(d))
def site_inventory(daemon,row,refs):
    info=daemon.doc("info","--format","{{json .}}",timeout=30)
    need(info.get("ServerVersion") and any(isinstance(v,list) and "io.containerd.snapshotter.v1" in v for v in info.get("DriverStatus",())),"site daemon cannot receive verified descriptor images; no daemon switch")
    before=image_list(daemon)
    rows=[r for r in before if r["Repository"]+":"+r["Tag"] in refs or ("docker.io/library/"+r["Repository"]+":"+r["Tag"]) in refs]
    if rows:need(all(r["ID"]==row["platform_digest"] for r in rows),"local publisher tag collision; do not overwrite")
    return {"images":before,"containers":sorted(daemon.command("container","ls","-aq","--no-trunc").stdout.decode("ascii").split()),
            "volumes":sorted(daemon.command("volume","ls","-q").stdout.decode("ascii").split()),"networks":sorted(daemon.command("network","ls","-q","--no-trunc").stdout.decode("ascii").split())}
def local_owned(c,ctl,daemon,box,row,q,ci,material,*,tool,before_checkout,scope):
    data=ctl.load();need(data["owner"]=="v2" and data["active"] is None,"site has no idle v2 authority")
    ctl.maintenance_idle()
    ingress=ctl.current_v2_ingress();workload=ctl.workload();machine=c.sealed_read(ctl.machine,ctl.uid,64).decode("ascii").strip()
    need(typed_hex(machine,32) and typed_hex(ingress,64) and typed_hex(workload,64),"site machine/workload unavailable")
    before=before_checkout();need(before==q["before"] and before!=row["target"],"incumbent checkout changed or same target")
    # Canonical current push is independently checked by the real installed controller in production.
    if scope=="publisher-canonical":
        need(ctl.stock_candidate(row["target"])==(row["target"],ci["run_id"],ci["attempt"]),"latest canonical CI changed")
    else:
        need(scope=="isolated-lab" and ci["canonical_push_verified"] is False,"LAB-only scope mismatch")
    inventory=site_inventory(daemon,row,material["possible_local_refs"])
    existing=daemon.inspect(row["platform_digest"]);c_id=daemon.inspect(row["config_digest"])
    need((existing is None)==(c_id is None) or c_id is None,"ambiguous pre-existing config/platform identity")
    if existing is not None:need(p.identity_for(box,daemon,tool=tool,row=row)=={k:q[k] for k in p.IDENTITY_FIELDS},"pre-existing image differs from publisher")
    return {"machine_sha256":h(("gf3-same-host-release-v1:"+machine).encode("ascii")),"boot":ctl.boot_id(),
      "generation":data["generation"],"review":data["review"],"ledger_sha256":c.digest(data),"ingress_sha256":ingress,
      "workload_sha256":workload,"before":before,"target":row["target"],"release_tree":row["release_tree"],
      "docker_inventory_sha256":h(canon(inventory)),"docker_socket_inode":[daemon.socket.stat().st_dev,daemon.socket.stat().st_ino],"image_present":existing is not None,
      "canonical_ci":{"run":ci.get("run_id"),"attempt":ci.get("attempt")},"publisher":material},inventory

def make_plan(subject,now):
    need(type(now) is int and now>0,"invalid approval issue time")
    return {"kind":"gf3-publisher-image-import-plan/1","scope":"owner-approved-immutable-image-placement-only;no-deploy",
            "subject":subject,"issued":now,"expires":now+300}
def check_plan(approved,subject,now):
    exact_dict(approved,{"kind","scope","subject","issued","expires"})
    need(type(approved["issued"]) is int and type(approved["expires"]) is int and
         approved==make_plan(subject,approved["issued"]) and approved["issued"]<=now<approved["expires"],
         "import approval expired or host/CI/image/inventory changed")
def preserved(before,after,row):
    for k in ("containers","volumes","networks"):need(before[k]==after[k],"Docker runtime inventory changed during image placement")
    old={canon(v) for v in before["images"]};new={canon(v) for v in after["images"]}
    need(old<=new,"old image inventory changed after attempted import")
    need(all(p.json_doc(v)["ID"]==row["platform_digest"] for v in new-old),"unexpected extra OCI image introduced")

def site_step(action,*,c,ctl,trust,box,daemon,tool,target,before_checkout,scope,confirmation=None):
    """Same exact implementation for default root CLI and isolated synthetic fixture.
    Fixture contexts are Python-only; production CLI has no socket/root/scope/trust overrides."""
    need(action in ("plan","apply") and typed_hex(target,40),"exact site import action/target required")
    need(scope in ("publisher-canonical","isolated-lab"),"unknown private context")
    need(os.geteuid()==ctl.uid,"site owner identity differs")
    with ctl.both_locks(switching=True):
        row,q,ci,material=verified_delivery(c,ctl,trust,box,tool,scope)
        need(target==row["target"],"publisher inbox target mismatch")
        if scope=="publisher-canonical":
            need(target==ci["target"] and ci["canonical_push_verified"] is True,"site requires actual canonical push")
        current,invent=local_owned(c,ctl,daemon,box,row,q,ci,material,tool=tool,before_checkout=before_checkout,scope=scope)
        now=int(ctl.now())
        if action=="plan":return make_plan(current,now)
        approved,raw=read_doc(c,ctl,box,"import-approval.json",65536)
        need(typed_hex(confirmation,64) and h(raw)==confirmation,"explicit exact owner import approval hash required")
        verify_role(c,ctl,trust,raw,c.sealed_read(box/"import-approval.json.sig",ctl.uid,8192),"approval",APPROVAL_PRINCIPAL,APPROVAL_NAMESPACE)
        check_plan(approved,current,int(ctl.now()))
        # Re-read trusted inbox and site state at final decision; no relying on a plan after lengthy OCI hashing.
        fresh,q2,ci2,m2=verified_delivery(c,ctl,trust,box,tool,scope)
        need((fresh,q2,ci2,m2)==(row,q,ci,material),"publisher delivery changed during approval review")
        last,before=local_owned(c,ctl,daemon,box,row,q,ci,material,tool=tool,before_checkout=before_checkout,scope=scope)
        need(last==current and before==invent and p.file_sha(box/"image.oci.tar")== (row["archive_sha256"],row["archive_bytes"]),"archive or site state changed")
        if scope=="publisher-canonical":
            need(ctl.stock_candidate(target)==(target,ci["run_id"],ci["attempt"]),"canonical CI changed at import boundary")
        check_plan(approved,last,int(ctl.now()))
        if not last["image_present"]:
            # Unlike publisher clean qualification, this is the explicitly authorized installed site import.
            # Execution is one local digest-pinned load, never a build, push, tag, prune, compose or container action.
            daemon.command("load","--input",box/"image.oci.tar",timeout=240)
            need(p.file_sha(box/"image.oci.tar")== (row["archive_sha256"],row["archive_bytes"]),"incoming archive changed during import")
        actual=p.identity_for(box,daemon,tool,row)
        need(actual=={k:q[k] for k in p.IDENTITY_FIELDS},"imported exact stock identity differs from independently tested image")
        end=site_inventory(daemon,row,material["possible_local_refs"]);preserved(before,end,row)
        # Recheck original host, ownership, real stock workload and topology before acknowledging success.
        again=ctl.load();need(again["owner"]=="v2" and again["active"] is None and c.digest(again)==last["ledger_sha256"] and
            ctl.current_v2_ingress()==last["ingress_sha256"] and ctl.workload()==last["workload_sha256"] and
            ctl.boot_id()==last["boot"] and before_checkout()==last["before"] and [daemon.socket.stat().st_dev,daemon.socket.stat().st_ino]==last["docker_socket_inode"],"site state changed during import; inspect before proceeding")
        ctl.maintenance_idle()
        if scope=="publisher-canonical":need(ctl.stock_candidate(target)==(target,ci["run_id"],ci["attempt"]),"canonical CI changed after local import; do not deploy")
        return {"kind":"gf3-publisher-image-placement/1","result":"already-exact" if last["image_present"] else "imported-exact",
            "scope":scope,"target":target,"archive_sha256":row["archive_sha256"],"approval_sha256":confirmation,
            "image":actual,"old_images_preserved":True,"runtime_inventory_unchanged":True,"owner":"v2",
            "boot":last["boot"],"generation":last["generation"],"site_profile_required_after_import":True,
            "deploy_authorized":False,"production_mutation_by_this_lab":False if scope=="isolated-lab" else True}

def main():
    a=argparse.ArgumentParser(description=__doc__);a.add_argument("action",choices=("plan","apply"));a.add_argument("--target",required=True);a.add_argument("--confirm")
    v=a.parse_args();need(typed_hex(v.target,40),"exact requested target")
    need(v.action=="apply" or v.confirm is None,"plan has no effect approval")
    # Future installer must put this independently reviewed standalone helper and pinned stock source in a protected,
    # exact owner-approved root-only location. No writable owner-home import, PATH injection or caller-provided trust.
    need(Path(__file__).resolve().parent==FIXED_TOOL and os.geteuid()==0,"uninstalled protected site importer")
    c=p.stock(FIXED_TOOL,"deploy/security/gf3_same_host_control.py");rest=p.rest_transport();ctl=rest.use_control(c.Control())
    c.trusted_directory(FIXED_TOOL,ctl.uid);c.trusted_directory(INBOX,ctl.uid)
    for artifact in (Path(__file__).resolve(),helper,FIXED_TOOL/"daily_rest.py",*(FIXED_TOOL/x for x in p.PIN)):
        s=p.distinct(artifact);need(s.st_uid==0 and not s.st_mode&0o022,"untrusted installed publisher component")
        c.trusted_directory(artifact.parent,ctl.uid)
    need(not any(os.path.lexists(x) for x in ctl.labs),"LAB cannot invoke real site importer")
    rest.stock_headroom(v.target)
    d=p.Daemon(Path("/var/run/docker.sock"),Path("/var/lib/docker"))
    def before():return ctl.stock_preparer().check_checkout()
    out=site_step(v.action,c=c,ctl=ctl,trust=TRUST,box=INBOX/v.target,daemon=d,tool=FIXED_TOOL,target=v.target,
                  before_checkout=before,scope="publisher-canonical",confirmation=v.confirm)
    print(canon(out).decode("ascii").strip())
if __name__=="__main__":
    try:main()
    except Exception as exc:
        # Never dump raw Docker/config/signature output. Preserve terminal refusal and inert imported state if any.
        safe=p.rest_transport().describe(exc);print(safe or ("IMPORT_REFUSED: "+(str(exc) if isinstance(exc,ValueError) else type(exc).__name__)),file=sys.stdout if safe else sys.stderr)
        raise SystemExit(3)
