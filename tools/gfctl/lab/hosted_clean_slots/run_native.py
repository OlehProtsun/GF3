"""Run five independently booted pristine KVM disks serially, never in the installed VM. Only genuine native results are signed."""
import hashlib,json,os,re,shutil,subprocess,sys
from pathlib import Path
H=Path(__file__).resolve().parent
sys.path.insert(0,str(H))
import authority as a
sys.path.insert(0,str(H.parent/"hosted_guest_pilot"))
import controller as kvm

def clean_private_vm_files(d):
    # All guests are powered down by the fenced controller before this function is reached. The reviewed public proof is already copied.
    root=Path("/home/runner/work/_temp/gf3-slot-kvm")
    a.need(d.parent==root and d.name in a.SUBJECTS and d.resolve()==d and not d.is_symlink(),"unknown guest cleanup path")
    for n in ("os.qcow2","seed.iso","input.iso","id_ssh","host_ssh","user-data"):
        p=d/n
        if p.exists():
            a.need(p.resolve()==p and p.is_file() and not p.is_symlink(),"unmanaged VM file");p.unlink()

def run_one(d,sub,src,public,prep):
    subp=sub.copy()
    # Test data and throwaway operator credentials originate in the independent deterministic fixture preparation, not in the stock OCI.
    for n in ("seed","fixture.json","manager-name","manager-password"):
        p=prep/n
        if p.is_dir():shutil.copytree(p,src/n)
        else:shutil.copyfile(p,src/n)
    for n in ("distribution.py",):shutil.copyfile(H.parent/"hosted_clean_r3"/n,src/n)
    for n in ("guest_check.py","strict_import.py"):shutil.copyfile(H/n,src/n)
    app=a.R/"candidate"; rev=a.run("git","-C",app,"rev-parse","HEAD").decode().strip()
    a.need(rev==a.SUBJECTS["control"][0],"not the checked operational product fixture checkout")
    for repo_file,n in (("deploy/bootstrap/roles/gfctl_installed/files/installed_host.py","installed_host.py"),
                        ("tools/gfctl/pipeline/inspect_oci.py","inspect_oci.py")):
        a.put(src/n,a.run("git","-C",app,"show","864b7e52e410a47165103f9fb4256c3a7e7787ee:"+repo_file))
    for n in ("offhost-oci.json","offhost-oci.json.sig"):shutil.copyfile(public/d.name/n,src/n)
    shutil.copyfile(public/"issuer.gpg",src/"issuer.gpg") # independently bound real public ring also arrives on cloud-init disk
    orig=a.read(src/"subject.json");need_extra={"source_signer","source_ring_sha256"}
    a.need(set(subp)==set(orig)|need_extra and all(subp[k]==v for k,v in orig.items()) and
           a.sha(public/"issuer.gpg")==subp["source_ring_sha256"],"different independently signed source subject")
    status=a.run("/usr/bin/gpgv","--keyring",public/"issuer.gpg","--status-fd","1",src/"offhost-oci.json.sig",src/"offhost-oci.json").decode()
    sig=[l.split() for l in status.splitlines() if l.startswith("[GNUPG:] VALIDSIG ")]
    a.need(len(sig)==1 and subp["source_signer"] in (sig[0][2],sig[0][-1]),"unexpected source publisher")
    # A GitHub-hosted Ubuntu runner can recreate the KVM device between nested guests.
    # Check the documented device and current user every time. Never grant a group,
    # world, target VM, or remote endpoint permission and never fall back to emulation.
    import fcntl,pwd,stat
    dev=Path("/dev/kvm");st=dev.lstat()
    a.need(os.geteuid()!=0 and not Path("/opt/gf").exists() and os.environ.get("GITHUB_REF")=="refs/heads/codex/gf3-r4-lab-release-native-consumer" and
           os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and stat.S_ISCHR(st.st_mode) and dev.resolve()==dev and
           os.major(st.st_rdev)==10 and os.minor(st.st_rdev)==232,"unexpected KVM device or host")
    a.run("/usr/bin/sudo","-n","/usr/bin/setfacl","-m","u:"+pwd.getpwuid(os.getuid()).pw_name+":rw","--",dev)
    with os.fdopen(os.open(dev,os.O_RDWR|os.O_CLOEXEC),"rb",buffering=0) as kfd:
        a.need(fcntl.ioctl(kfd.fileno(),0xAE00)==12,"real KVM API was not accessible for this guest")
    kvm.start(d,"clean-slot",clean={"source":src,"ring":public/"issuer.gpg","expected":subp})

def main():
    tmp=a.temp();a.need(not os.environ.get("GH_TOKEN") and not os.environ.get("GITHUB_TOKEN"),"native runtime must not inherit API credentials")
    root=tmp/"gf3-slot-kvm";root.mkdir(mode=0o700);pub=tmp/"gf3-consumer-public";pub.mkdir(mode=0o700)
    # This independent runtime key is created after the source-signer job ended; it never enters a guest or an artifact.
    priv=tmp/"gf3-clean-native-private-key";fp=a.issuer(priv,pub/"r4-consumer.gpg","independent-native-consumer")
    inputs=tmp/"gf3-clean-subjects";trust=tmp/"gf3-source-public";prep=tmp/"gf3-r3-hosted-input"
    kvm.inputs(root)
    machines=set();firmwares=set();done=[];failed={}
    for label,known in a.SUBJECTS.items():
        d=root/label;d.mkdir(mode=0o700)
        for n in ("ubuntu-26.04-server-cloudimg-amd64.img","ubuntu-debs.tar"):os.link(root/n,d/n)
        src=inputs/label;sub=a.read(trust/label/"offhost-oci.json")
        a.need(sub["source_signer"]!=fp,"runtime and source issuer are the same")
        print("Starting separate immutable Ubuntu/KVM native stock case:",label,known[0],flush=True)
        try:
            run_one(d,sub,src,trust,prep)
            proof=a.read(d/"guest-base-receipt.json");guest=a.read(d/"guest-observed.json")
            a.need(proof["kind"]=="gf3-ephemeral-qemu/1" and proof["accel"]=="KVM" and proof["serial_console"] is True and proof["firmware_console_independent"] is True
                   and proof["shared_mounts"]==0 and proof["egress_denied"] is True and proof["consumer_observed"] is True and
                   guest["consumer_vm_uuid"]==proof["vm_uuid"] and guest["consumer_machine_id"]==proof["machine_id"] and guest["boot_id"]==proof["boot_id"] and
                   proof["vm_uuid"] not in firmwares and proof["machine_id"] not in machines,"no independent physical guest witness")
            a.need(guest["format"]=="gfctl-native-stock-observed/1" and guest["scope"]=="disposable-lab-only" and guest["release_eligible"] is False
                   and all(guest.get(field) is True for field in ("health_200","html_equals_archive","authenticated_gif_verified","integrity_ok","no_external_route","producer_signature_verified",
                                                                 "real_authorized_gf_write_committed","actual_native_daemon_started_empty")) and guest["actual_js_bytes"]>100 and
                   guest["ef_entry_count"]==known[5] and guest["fk_violations"]==0 and
                   all(guest[k]==sub[j] for k,j in (("product_sha","product_sha"),("product_tree","product_tree"),("platform_digest","platform_digest"),
                                                   ("config_digest","config_digest"),("archive_sha256","archive_sha256"),("producer_workflow_sha","controller_sha"),
                                                   ("producer_run_id","run"),("producer_attempt","attempt"))),"runtime result does not bind source and complete API/EF behavior")
            a.need(a.sha(d/"compiled-ef.json")==guest["compiled_bytes_sha256"],"compiled catalog not the queried actual app")
            out=pub/known[0];out.mkdir(mode=0o700)
            safe_qmp={k:proof[k] for k in ("kind","accel","vm_uuid","machine_id","boot_id","serial_console","firmware_console_independent","guest_address","egress_denied","shared_mounts")}
            a.put(out/"host-witness.json",a.raw(safe_qmp));shutil.copyfile(d/"guest-observed.json",out/"guest-observed.json");shutil.copyfile(d/"compiled-ef.json",out/"compiled-ef.json")
            for n in ("producer.json","offhost-oci.json","offhost-oci.json.sig","installed-oci-manifest.json","installed-oci-config.json"):shutil.copyfile(src/n,out/n)
            c={**guest,"format":"gfctl-clean-oci/1","consumer_guest_result_sha256":a.sha(out/"guest-observed.json"),
               "independent_host_witness_sha256":a.sha(out/"host-witness.json"),"runtime_issuer":fp,"source_issuer":sub["source_signer"],
               "native_ubuntu_guest":True,"consumer_workflow_sha":os.environ["GITHUB_SHA"],"consumer_run":int(os.environ["GITHUB_RUN_ID"])}
            a.put(out/"clean-consumer.json",a.raw(c));a.sign(priv,fp,out/"clean-consumer.json")
            res=a.run("/usr/bin/gpgv","--keyring",pub/"r4-consumer.gpg","--status-fd","1",out/"clean-consumer.json.sig",out/"clean-consumer.json").decode()
            a.need(res.count("[GNUPG:] VALIDSIG "+fp+" ")==1,"native receipt signature readback failed")
            machines.add(proof["machine_id"]);firmwares.add(proof["vm_uuid"]);done.append(label)
            print("Passed real physical Ubuntu clean source:",label,guest["transport"],guest["id_semantics"],guest["ef_entry_count"],flush=True)
        except Exception as exc:
            # Intentional bounded diagnostics: no arbitrary process payload or authentication data.
            msg=str(exc) if isinstance(exc,(ValueError,RuntimeError,FileNotFoundError)) and len(str(exc))<240 else type(exc).__name__
            failed[label]=msg;print("Native case not qualified:",label,msg,flush=True)
        finally:clean_private_vm_files(d)
    shutil.copyfile(trust/"issuer.gpg",pub/"source-issuer.gpg")
    a.put(pub/"summary.json",a.raw({"scope":"ephemeral independent native Ubuntu only; not release CI or an installed controller job",
         "controller":os.environ["GITHUB_SHA"],"completed":done,"failed":failed,"total_distinct_boot_disks":len(firmwares),"separate_source_issuer":True}))
    a.run("/usr/bin/gpgconf","--homedir",priv,"--kill","gpg-agent")
    a.need(len(done)==len(a.SUBJECTS) and not failed,"one or more true native slots remain unqualified")

if __name__=="__main__":main()
