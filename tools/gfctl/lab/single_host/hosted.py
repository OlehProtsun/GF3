#!/usr/bin/env python3
"""One fixed disposable KVM: real v1 baseline and signed passive-only place/withdraw of 3af8731."""
import argparse
import ast
import base64
import concurrent.futures
import contextlib
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import stat
import subprocess
import sys
import tarfile
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from types import SimpleNamespace

from prepare import OLD, read_blob
from hosted_scope import require_hosted
import qualification as q
import qualification_witness as qw

LEGACY_NATIVE="e9673714f685f33d0729e2d9a32725a56c428a5a"
NATIVE_SECTION="8027f9768703a5d08f1e8027a373dc7fbcc515f88d9b830c38293b10e860c4d0"
PILOT="tools/gfctl/lab/hosted_guest_pilot/"
PINNED={"guest_install_debs.py":"a48cd2b61787b12507df4f4ece56363ea99a2afe495aeecb91e2530a208c163f",
        "verified-packages.json":"f8c01c93b4088031e1157cab6490fef71fadc5166d4ff787a42f270ba47bcb24"}
ROLES=("release","site","observation","operation")
STOCK_SCOPE="existing-v1-tool-placement-only"
V1_PROFILE="1a8d5da3f2a1e874bba2a8e59232fee01cec880f"
DIR=Path(__file__).resolve().parent


def stage_owner_login_record(source,media,name):
    # Both folders are fixed, one-run, runner-owned inputs. Preserve the actual fixture values;
    # Rock Ridge records source st_nlink, including host hardlinks *outside* the tree being imaged.
    need=q.need;need(name in ('manager-name','manager-password'),'not-a-managed-fixture-login-record')
    with contextlib.ExitStack() as stack:
        def directory(folder):
            fd=os.open(folder,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
            stack.callback(os.close,fd);s=os.fstat(fd)
            need(folder==folder.resolve(strict=True) and os.path.samestat(s,folder.lstat()) and s.st_uid==os.geteuid()
                 and stat.S_IMODE(s.st_mode)==0o700,'nonprivate-credential-media-directory')
            return fd
        sfd=directory(source);dfd=directory(media)
        f=stack.enter_context(os.fdopen(os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC,dir_fd=sfd),'rb'))
        a=os.fstat(f.fileno());need(stat.S_ISREG(a.st_mode) and a.st_uid==os.geteuid() and stat.S_IMODE(a.st_mode)==0o600 and a.st_nlink==1
            and a.st_size==(20 if name=='manager-name' else 6) and os.path.samestat(a,os.stat(name,dir_fd=sfd,follow_symlinks=False)),
            'foreign-synthetic-login-input')
        raw=f.read(65);need(re.fullmatch(rb'lab-[0-9a-f]{16}' if name=='manager-name' else rb'[0-9]{6}',raw) is not None
            and len(raw)==a.st_size and os.fstat(f.fileno()).st_ctime_ns==a.st_ctime_ns,'unexpected-synthetic-login-record')
        t=stack.enter_context(os.fdopen(os.open(name,os.O_RDWR|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=dfd),'w+b'))
        t.write(raw);t.flush();os.fsync(t.fileno());t.seek(0)
        b=os.fstat(t.fileno())
        need(t.read(65)==raw and a.st_dev==b.st_dev and a.st_ino!=b.st_ino and b.st_nlink==1 and
             os.path.samestat(b,os.stat(name,dir_fd=dfd,follow_symlinks=False)) and stat.S_IMODE(b.st_mode)==0o600 and b.st_uid==os.geteuid()
             and os.fstat(f.fileno()).st_nlink==1 and os.fstat(f.fileno()).st_ctime_ns==a.st_ctime_ns,
             'copied-login-media-not-private-or-byte-identical')
        os.fsync(dfd)

def login_media_stat(ssh):
    # Do not read or print either value here. Check the actual guest kernel's view before slow work.
    result=ssh("sudo -n /usr/bin/stat -c '%u:%g:%a:%h:%s' -- /run/gf3-evening-media/manager-name /run/gf3-evening-media/manager-password",
               limit=10,check=False)
    q.need(result.returncode==0 and not result.stderr and result.stdout==b'0:0:400:1:20\n0:0:400:1:6\n','private-login-media-not-one-kernel-link')
    return {'scope':'disposable-single-host-fixture','two_regular_fixed_inputs':True,'owner_root':True,
        'mode_0400':True,'kernel_link_count_one':True,'values_exported':False,'production_authorized':False}

def boot_adapter(raw,pinned_home,*,rescue=False,owner_restore_auth=False):
    """Use only immutable, reviewed setup prefix and real QMP proof; omit every historical mode and main guard."""
    q.need(q.sha(raw)==NATIVE_SECTION,"wrong-tested-hosted-boot-source")
    text=raw.decode("utf8");body=ast.parse(raw).body
    wanted={"require","digest","run","safe_get","inputs","console"};funcs={};defs={}
    for node in body:
        if isinstance(node,ast.FunctionDef) and node.name in (wanted|{"start"}):funcs[node.name]=ast.get_source_segment(text,node)
        if isinstance(node,ast.Assign) and len(node.targets)==1 and isinstance(node.targets[0],ast.Name) and node.targets[0].id in {"PIN","IMG_SHA","UPSTREAM"}:
            defs[node.targets[0].id]=ast.literal_eval(node.value)
    q.need(funcs.keys()==wanted|{"start"} and defs.keys()=={"PIN","IMG_SHA","UPSTREAM"},"missing-pinned-boot-prefix")
    src=funcs.pop("start");start=src.index("    def protected(p,body):");stop=src.index("            if mode=='v1':",start)
    preserved=src[start:stop]
    q.need("qemu-system-x86_64" in preserved and "b1=waitssh();pr=proof(b1)" in preserved and
           "guest_install_debs.py" in preserved and "side_by_side.py" not in preserved and "kvm_installed_qualification.py" not in preserved,"wrong-boot-prefix-only")
    if owner_restore_auth:
        old="        if src.is_dir():shutil.copytree(src,i/n)\n        else:os.link(src,i/n)"
        q.need(preserved.count(old)==1 and preserved.count("before=Path(os.environ['RUNNER_TEMP'])/'gf3-r3-hosted-input'")==1
               and preserved.count("'manager-name','manager-password'")==1,'pinned-fixture-auth-projection-mismatch')
        new="        if n in ('manager-name','manager-password'):stage_owner_login_record(before,i,n)\n        elif src.is_dir():shutil.copytree(src,i/n)\n        else:os.link(src,i/n)"
        preserved=preserved.replace(old,new)
    if rescue:
        import hosted_rescue
        preserved=hosted_rescue.serial_args(preserved)
    extra='''            callback(ssh, proof, b1, nonce, name, q, d, waitssh)
        finally:
            if vm.poll() is None:
                vm.terminate()
                try:vm.wait(25)
                except subprocess.TimeoutExpired:vm.kill();vm.wait(10)
'''
    if owner_restore_auth:
        old_callback="            callback(ssh, proof, b1, nonce, name, q, d, waitssh)\n"
        q.need(extra.count(old_callback)==1,"unknown-owner-transport-callback")
        extra=extra.replace(old_callback,'''            from hosted_owner_transport import OwnerEpoch
            raw_ssh,raw_wait=ssh,waitssh
            def cold_wait_and_readback(old):
                nonlocal ssh
                previous=ssh;ssh=raw_ssh
                try:
                    new=raw_wait(old)
                    return new,proof(new)
                finally:ssh=previous
            with OwnerEpoch(d,pr,raw_ssh,cold_wait_and_readback) as epoch:
                # The historical nested proof/fields closure reads this same ssh cell.
                # All ordinary calls, including facts, now use the same validated master.
                ssh=epoch.command
                callback(ssh, proof, b1, nonce, name, q, d, epoch.waitssh, epoch)
''',1)
    code="\n\n".join(funcs.values())+"\n\ndef boot(d,second,callback):\n    mode='single-host-v1-qualification'\n    slots={'v1':second}\n    expected_extra={}\n"+preserved+extra
    env={**globals(),**defs,"H":pinned_home}
    exec(compile(code,"reviewed-e967-v1-boot-prefix","exec"),env)
    return env["inputs"],env["boot"]


def checked(*argv,body=None,timeout=60):
    return subprocess.run(list(map(str,argv)),input=body,capture_output=True,check=True,timeout=timeout,env=q.ENV).stdout


def save(p,data):
    with p.open("xb") as f:f.write(data);f.flush();os.fsync(f.fileno())
    return p


def stock_body(d):return q.canon(d)+b"\n"


def stock_sign(state,role,body):
    ns="gfctl-live-placement-"+role+"-v1"
    return checked("/usr/bin/ssh-keygen","-Y","sign","-f",state/role,"-n",ns,body=body)


def lab_sign(state,role,body):
    # pkeyutl's Ed25519 one-shot input must be seekable, use the same bytes sealed in memory.
    with q.sealed(body) as (fd,):
        return subprocess.run(["/usr/bin/openssl","pkeyutl","-sign","-rawin","-inkey",str(state/role),"-in",f"/proc/self/fd/{fd}"],
                              stdin=subprocess.DEVNULL,pass_fds=(fd,),capture_output=True,check=True,timeout=8,env=q.ENV).stdout


def prepare_media(a,state):
    inv=q.record(qw.bounded(a.prepared/"inventory.json",16384))
    expected={"v1-menu","source.pack","baseline-only.py","linked_gif.py","verified_nginx.py","verify_restore.py","assemble_stack.py","lock_probe.py","nginx.oci.tar"}
    q.need(inv.get("status")=="MEDIA_CONTENTS_READY_NOT_BOOTED" and inv.get("candidate")==q.SOURCE and
        set(inv.get("files",{}))==expected and set(x.name for x in (a.prepared/"fixture").iterdir())==expected,
        "not-complete-exact-prepared-v1-fixture")
    copied={n:qw.bounded(a.prepared/"fixture"/n,60<<20) for n in expected}
    q.need(all(q.sha(x)==inv["files"][n] for n,x in copied.items()),"mismatched-readonly-media-inputs")
    state.mkdir(mode=0o700)
    a.tree.mkdir(mode=0o700)
    save(a.tree/"inventory.json",q.canon(inv));(a.tree/"fixture").mkdir()
    for n,raw in copied.items():save(a.tree/"fixture"/n,raw)
    x=a.tree/"qualification";x.mkdir();(x/"keys").mkdir();(x/"inputs").mkdir()
    for name in ("qualification.py","hosted_guest.py","managed_backup_witness.py"):shutil.copyfile(DIR/name,x/name)
    raw=qw.bounded(a.bundle,20<<20);q.need(len(raw)==q.BUNDLE_BYTES and q.sha(raw)==q.BUNDLE,"wrong-exact-native-placement-bytes")
    save(x/"inputs/gfctl-live-r4.pyz",raw)
    for role in ROLES:
        checked("/usr/bin/ssh-keygen","-q","-t","ed25519","-N","","-f",state/role)
        algorithm,key,*comment=(state/(role+".pub")).read_text().split();q.need(algorithm=="ssh-ed25519","wrong-stock-lab-signer")
        save(x/"inputs"/role,f'gfctl-live-{role} namespaces="gfctl-live-placement-{role}-v1" {algorithm} {key}\n'.encode("ascii"))
    for role in ("hypervisor","operator"):
        checked("/usr/bin/openssl","genpkey","-algorithm","ED25519","-out",state/role)
        save(x/"keys"/(role+".pem"),checked("/usr/bin/openssl","pkey","-in",state/role,"-pubout"))
    save(x/"inputs/gfctl-live-r4.pyz.sig",stock_sign(state,"release",raw))
    if getattr(a,"dashboard",False):
        import hosted_dashboard
        # Read the unchanged stock source from the separate checked-out, exact product
        # rather than granting the passive fixture a configurable executable or deploy verb.
        repo=Path.cwd()/"product"
        q.need(not repo.is_symlink() and repo.resolve()==repo and checked("/usr/bin/git","-C",repo,"rev-parse","HEAD").decode("ascii").strip()==q.SOURCE,
               "stock-managed-probe-product-source-mismatch")
        hosted_dashboard.media(a.tree,state,checked,save,read_blob(repo,q.SOURCE,"deploy/security/gf3_same_host_control.py",2<<20))
    if getattr(a,"same_vm_reboot",False):
        shutil.copyfile(DIR/"hosted_reboot_guest.py",x/"hosted_reboot_guest.py")
    if getattr(a,"managed_target_media",False) or getattr(a,"same_guest_data",False):
        # Optional immutable input preparation only; cannot activate a writer or alter the passive lane.
        import managed_target_stage
        managed_target_stage.stage(a,state,checked,save,all_slots=getattr(a,"managed_target_media",False))
    if getattr(a,"same_guest_data",False):
        import hosted_data_driver
        hosted_data_driver.media(a,state,checked,save)
    if getattr(a,"same_guest_owner",False):
        import hosted_owner_driver
        hosted_owner_driver.media(a,state,checked,save)
        if a.physical_rescue:
            import hosted_rescue
            hosted_rescue.media(a,checked,save)
    checked("/usr/bin/genisoimage","-quiet","-R","-J","-uid","0","-gid","0","-file-mode","0444","-dir-mode","0555","-V","GF3_R4_V1","-o",a.iso,a.tree)


GUEST_STAGES = frozenset({"mount", "enable-services", "baseline-setup", "baseline-final-observe",
    "baseline-locks", "guest-stage", "guest-row", "guest-backup-basis", "guest-records", "qualify-facts",
    "qualify-plan", "qualify-apply", "qualify-status"})
SAFE_BASELINE_PHASES = frozenset({"wrapper", "request", "identity", "media", "baseline-primary",
    "legacy-lock", "observation", "lock-contention", "baseline-freshness", "baseline-image",
    "baseline-seed", "baseline-git", "baseline-legacy-files", "baseline-stack", "baseline-restore",
    "baseline-incumbent-health"})

SAFE_QUALIFY_PHASES = frozenset({
    "bad-live-generation-state","live-generation-receipt-differs","unexpected-live-generation-member",
    "foreign-or-full-live-tool-namespace","untrusted-live-tool-pointer","foreign-live-generation",
    "foreign-live-tool-machine","wrong-or-expired-live-host-enrollment","nonpassive-lab-observation",
    "expired-lab-admission","invalid-lab-admission-window","lab-admission-not-yet-valid","foreign-or-unattested-lab-host","changed-lab-authority-during-operation",
    "stock-and-lab-roles-not-independent","lab-postcondition-identity-changed","stock-denial-no-longer-proven",
    "foreign-live-slot-content-or-mode","foreign-live-slot-directory","foreign-live-slot-file",
    "unavailable-lab-precondition","wrong-test-input-shape","unexpected-qualifier-json",
})

def guest_result(step, result):
    q.need(step in GUEST_STAGES, "unknown-fixed-native-guest-step")
    if result.returncode:
        stage = "guest-" + step + ("-rc-" + str(result.returncode) if 0 < result.returncode <= 255 else "-interrupted")
        if step.startswith("baseline-") and len(result.stdout) <= 512:
            try:
                doc = json.loads(result.stdout)
                if (q.shape(doc, "result scope detail phase") and doc["result"] == "BLOCKED"
                    and doc["scope"] == "single-host-native-fixture" and doc["detail"] == "no admitted fixture outcome"
                    and type(doc["phase"]) is str and (doc["phase"] in SAFE_BASELINE_PHASES or
                         q.match(r"fixture-https-(?:http-[45][0-9]{2}|curl-[0-9]{1,2})",doc["phase"]) or
                         q.match(r"fixture-(?:stack|restore|mirror)-[1-9][0-9]{0,2}-(?:assert|missing|timeout|runtime|key|value|other)-(?:stack|restore|mirror)-[1-9][0-9]{0,2}-(?:bridge-overlap|address-in-use|unhealthy|isolated-route|no-space|permission|missing-image|prohibited-operation|unknown)",doc["phase"]))):
                    stage += "-" + doc["phase"]
            except (TypeError, ValueError):
                pass
        if step.startswith("qualify-") and len(result.stdout)<=512:
            try:
                doc=json.loads(result.stdout)
                if (q.shape(doc,"result production_authorized writer_authorized reason")
                    and doc["result"]=="LAB_QUALIFICATION_BLOCKED"
                    and doc["production_authorized"] is doc["writer_authorized"] is False
                    and type(doc["reason"]) is str and doc["reason"] in SAFE_QUALIFY_PHASES):
                    stage+="-"+doc["reason"]
            except (TypeError,ValueError):
                pass
        raise ValueError(stage)
    return result


def witness_clock_ready(ssh,issued,expires):
    # Read the authenticated guest clock rather than accepting a future or
    # expired signature. No clock change, backdating, added TTL or retry of apply.
    end=time.monotonic()+5
    while time.monotonic()<end:
        res=ssh("/usr/bin/date -u +%s",limit=2,check=False)
        raw=res.stdout.strip()
        q.need(res.returncode==0 and re.fullmatch(rb"[1-9][0-9]{0,11}",raw) is not None,"unavailable-lab-witness-clock")
        guest_now=int(raw); local_now=int(time.time())
        q.need(abs(guest_now-local_now)<=5,"lab-witness-clock-disagrees")
        q.need(max(guest_now,local_now)<expires-2,"insufficient-signed-lab-window")
        if guest_now>=issued:
            return
        time.sleep(.15)
    raise ValueError("lab-witness-clock-not-ready")

def exercise(a,keys,ssh,proof,boot,nonce,name,sock,d,waitssh=None,epoch=None):
    q.need(not getattr(a,"same_guest_owner",False) or (epoch is not None and ssh==epoch.command and waitssh==epoch.waitssh),"lab-owner-mux-required")
    pf=proof(boot);slot=a.tree/"qualification";inv=a.tree/"inventory.json"
    digest=q.sha(inv.read_bytes());identity={"vm_uuid":pf["vm_uuid"],"hostname":name,"boot_id":boot,"inventory_sha256":digest}
    qmp=read_blob(a.history,OLD,"tools/gfctl-install/lab/side_by_side.py",512<<10)
    try:qw.attest_hypervisor(qmp,pf,pf["port"])
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError) as fault:
        raise ValueError("native-qmp-transcript-refused") from fault
    guest_result("mount", ssh("sudo -n /usr/bin/install -m 0755 -d /run/gfctl-v1-fixture && sudo -n /usr/bin/mount -t iso9660 -o ro,nosuid,nodev,noexec /dev/disk/by-label/GF3_R4_V1 /run/gfctl-v1-fixture",limit=30,check=False))
    if getattr(a,'same_guest_owner',False):
        save(a.out/'lab-owner-step-auth-media-metadata.json',q.canon(login_media_stat(ssh)))
    guest_result("enable-services", ssh("sudo -n /usr/bin/systemctl enable docker.service containerd.service",limit=30,check=False))

    def baseline(verb,check=True):
        args=q.canon({"scope":"isolated-existing-v1-single-host-lab","phase":verb,"nonce":nonce,"uuid":pf["vm_uuid"],
            "machine_id":pf["machine_id"],"boot_id":boot,"inventory_sha256":digest})
        result=ssh("sudo -n /usr/bin/python3 -I -B /run/gfctl-v1-fixture/fixture/baseline-only.py "+verb,limit=1100 if verb=="setup" else 90,check=False,stdin=args)
        return guest_result("baseline-"+("final-observe" if verb=="observe" else verb),result) if check else result
    initialized=json.loads(baseline("setup").stdout)
    q.need(initialized["restore_preboot_health"] is True and initialized["sole_live_consumer"] is True,"actual-v1-baseline-not-proven")
    end=time.monotonic()+455;first=None
    while time.monotonic()<end:
        current=baseline("observe",False)
        if current.returncode==0:
            before=json.loads(current.stdout)
            if before["guard_current_boot"]["completed"]:
                first=before;break
        time.sleep(8)
    q.need(first is not None,"v1-guard-did-not-complete-naturally")
    prelock=json.loads(baseline("locks").stdout)["locks"]

    def guest(action,items=None,*,post_view=False):
        req=q.canon({"action":action,"identity":identity,"records":None if items is None else {k:base64.b64encode(v).decode("ascii") for k,v in items.items()}})
        if post_view:
            from hosted_pty_boundary import post_view_transport
            return post_view_transport(ssh,req,q.record)
        return json.loads(guest_result("guest-"+action,ssh("sudo -n /usr/bin/python3 -I -S -B /run/gfctl-v1-fixture/qualification/hosted_guest.py",stdin=req,limit=45,check=False)).stdout)
    staged=guest("stage")["identity"]
    base_row=guest("row");q.need(base_row["db_inode"]==first["database"]["inode"],"active-row-not-active-v1-db")
    data_basis=guest("backup-basis")
    q.need(data_basis["kind"]=="LAB_NATIVE_EXISTING_V1_DATA_BASIS/1" and data_basis["db_inode"]==[base_row["db_device"],base_row["db_inode"]]
           and data_basis["ef_ids_sha256"]==base_row["ef_sha256"] and data_basis["integrity_ok"] is True
           and data_basis["created_backup"] is data_basis["verified_restore"] is data_basis["production_authorized"] is False,
           "lab-backup-basis-does-not-match-independent-incumbent")
    # Keep only counts and hashes; live SQLite rows, media names and host identity are not exported.
    save(a.out/"lab-existing-v1-data-basis.json",q.canon({k:v for k,v in data_basis.items() if k!="db_inode"}))
    site={"kind":"gfctl-live-placement-enrollment/1","scope":STOCK_SCOPE,"host_id":name,
        "machine_sha256":staged["machine_sha256"],"firmware_sha256":staged["firmware_sha256"],"bundle_sha256":q.BUNDLE,"source_sha":q.SOURCE,
        "v1_profile":V1_PROFILE,"issued":int(time.time()),"expires":int(time.time())+1200}

    def stock_record(name,role,data):
        b=stock_body(data);return {name:b,name+".sig":stock_sign(keys,role,b)}
    guest("records",stock_record("enrollment.json","site",site))
    seq=0
    fresh_lab={}
    def write_facts(verb,action=None,request=None,expires=None,plan=None,*,post_view=False):
        nonlocal seq
        q.need(not post_view or (verb=='facts' and action is request is expires is plan is None),'post-view-needs-existing-read-only-witness')
        seq+=1;stamp=d/f"witness-input-{seq:02}.json";save(stamp,q.canon(proof(boot)))
        t=qw.prepare(SimpleNamespace(proof=stamp,inventory=inv,runner=slot/"qualification.py",bundle=a.bundle,
                         history=a.history,hostname=name,port=pf["port"]))
        raw=q.canon(t);ns=int(time.time())
        approval=q.canon({"kind":"gfctl-v1-qualification-approval/1","scope":q.SCOPE,"test_issuer_only":True,
            "production_authorized":False,"writer_authorized":False,"activation_authorized":False,"issued":ns,
            "expires":t["expires"],"witness_sha256":q.sha(raw),"verb":verb,"action":action,"request_id":request,
            "placement_expires":expires,"plan_sha256":plan})
        witness_clock_ready(ssh,ns,expires if expires is not None else t["expires"])
        fresh_lab.update(topology=t,passive=q.record(approval))
        checked=guest("records",{"topology.json":raw,"topology.json.sig":lab_sign(keys,"hypervisor",raw),
              "approval.json":approval,"approval.json.sig":lab_sign(keys,"operator",approval)},post_view=post_view)
        if post_view:return t,fresh_lab["passive"],checked
        return fresh_lab["topology"],fresh_lab["passive"]

    def native(verb,action=None,request=None,expires=None,plan=None):
        write_facts(verb,action,request,expires,plan)
        out=json.loads(guest_result("qualify-"+verb,ssh("sudo -n /usr/bin/python3 -I -S -B /run/gfctl-v1-fixture/qualification/qualification.py",limit=100,check=False)).stdout)
        q.need(out["result"]=="LAB_QUALIFICATION_ONLY" and out["stock_production_admission"]=="DENIED_DISPOSABLE_IDENTITY"
               and out["production_authorized"] is out["writer_authorized"] is False,"missing-stock-denial-and-lab-isolation")
        return out["stock_result"]

    facts=native("facts")
    q.need(facts["result"]=="READ_ONLY_V1_FACTS" and facts["v1"]["app"]["container"]==first["app"] and
        facts["v1"]["sqlite_file_identity"][:2]==[first["database"]["device"],first["database"]["inode"]] and
        facts["v1"]["active"]["sha"]==first["release"] and first["https"] is True and first["restore_preboot_health"] is True,
        "stock-v1-inventory-disagrees-with-separate-actual-observation")
    now=int(time.time());point=first["local_fixture_restore_witness_sha256"]
    proof_row={"kind":"gfctl-live-v1-observation/1","scope":STOCK_SCOPE,"host_id":name,"machine_sha256":staged["machine_sha256"],
        "boot_sha256":staged["boot_sha256"],"baseline_sha256":facts["baseline_sha256"],"v1_writer":"v1-only","issued":now,
        "expires":now+270,"backup_created":first["restore_time"],"schema":first["schema"],"backup_id":"labcopy-"+nonce+"-"+point[:16],
        "backup_manifest_sha256":point,"restore_verified":True,"https_db_verified":True}
    guest("records",stock_record("observation.json","observation",proof_row))
    receipt=[];dashboard_error=None;reboot_done=False;reader_sessions=None
    for action,term in (("place","LIVE_TOOL_PLACED"),("withdraw","LIVE_TOOL_WITHDRAWN")):
        rid=secrets.token_hex(16);expires=int(time.time())+88
        p=native("plan",action,rid,expires);plan=p["plan"];digest_p=p["plan_sha256"]
        q.need(p["result"]=="PLAN_ONLY" and q.sha(stock_body(plan))==digest_p and plan["request_id"]==rid and
            plan["action"]==action and plan["source_sha"]==q.SOURCE and plan["target"]==(q.BUNDLE if action=="place" else None)
            and plan["expires"]==expires and not plan["unchanged"] and all(plan[k] is False for k in ("writer_authorized","activation_authorized","service_start","v1_replacement")),"wrong-independent-signed-lab-plan")
        approval={k:plan[k] for k in ("scope","host_id","machine_sha256","boot_sha256","request_id","action","bundle_sha256","before","target","expires","writer_authorized","activation_authorized")}
        approval.update(kind="gfctl-live-placement-approval/1",plan_sha256=digest_p,issued=int(time.time()))
        guest("records",stock_record("operation.json","operation",approval))
        r=native("apply",action,rid,expires,digest_p)
        q.need(r["result"]==term and r["request_id"]==rid and r["plan_sha256"]==digest_p and r["slot"]==plan["target"] and
               all(r[k] is False for k in ("v1_changed","application_data_changed","service_started","activation_authorized")) ,
               "unexpected-applied-passive-result")
        save(a.out/("lab-"+action+"-apply-only.json"),q.canon({"action":action,"apply_result":term,"source_sha":q.SOURCE,
             "production_authorized":False,"writer_authorized":False,"independent_status_confirmed":False}))
        after=native("status");actual=json.loads(baseline("observe").stdout);active=guest("row")
        q.need(after["state"]["request_id"]==rid and after["state"]["slot"]==plan["target"] and active==base_row and
           all(actual[k]==first[k] for k in ("app","app_image","nginx","nginx_image","database","legacy","gif_sha","release","local_fixture_restore_witness_sha256")) and
           actual["https"] is actual["sole_live_consumer"] is True,"changed-v1-or-unverified-passive-readback")
        lock=json.loads(baseline("locks").stdout)["locks"]
        q.need(lock==prelock and lock["external_contention_test"] is True,"changed-legacy-stock-locks")
        receipt.append({"action":action,"request_id":rid,"plan_sha256":digest_p,"terminal":term,"same_id_readback":True,
            "original_v1_unchanged":True,"active_row_verified":True,"guard_timer_original":True,"stock_disposable_denied":True})
        save(a.out/"completed-passive-steps.json.new",q.canon(receipt));os.replace(a.out/"completed-passive-steps.json.new",a.out/"completed-passive-steps.json")
        if action=="place" and getattr(a,"dashboard",False):
            try:
                import hosted_dashboard
                if getattr(a,"same_guest_owner",False):
                    reader_sessions=hosted_dashboard.ReaderSessions(proof(boot)["boot_id"])
                view=hosted_dashboard.exercise(a,keys,d,proof(boot),identity,after["generation"],ssh,lab_sign,reader_sessions=reader_sessions)
                stable=json.loads(baseline("observe").stdout)
                q.need(all(stable[k]==first[k] for k in ("app","app_image","nginx","nginx_image","database","legacy","gif_sha","release"))
                      and stable["https"] is stable["sole_live_consumer"] is True and guest("row")==base_row,
                      "reader-changed-existing-v1")
                save(a.out/"lab-dashboard-terminal.json",q.canon({**view,"existing_v1_unchanged":True}))
            except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError,ImportError,subprocess.SubprocessError) as fault:
                # Withdraw the passive tool even if this separate viewer exercise refuses.
                dashboard_error=str(fault) if q.match(r"[a-z0-9-]{1,90}",str(fault)) else "unavailable-read-only-lab-dashboard"
                save(a.out/"lab-dashboard-blocked.json",q.canon({"kind":"LAB_DASHBOARD_BLOCKED","stage":dashboard_error,"production_authorized":False}))
        if action=="place" and getattr(a,"same_guest_data",False):
            import hosted_data_driver
            def refresh_data():
                native("facts");return fresh_lab["topology"],fresh_lab["passive"]
            data=hosted_data_driver.exercise(a,keys,ssh,refresh_data,lambda:proof(boot),first,data_basis,a.out,lab_sign)
            checked_live=json.loads(baseline("observe").stdout)
            q.need(all(checked_live[k]==first[k] for k in ("app","app_image","nginx","nginx_image","database","legacy","gif_sha","release"))
                   and checked_live["https"] is checked_live["sole_live_consumer"] is True and guest("row")==base_row,
                   "isolated-copy-cache-altered-the-incumbent")
            save(a.out/"lab-existing-v1-physical-data.json",q.canon(data))
        if action=="place" and getattr(a,"same_vm_reboot",False):
            import hosted_reboot
            q.need(callable(waitssh),"missing-pinned-same-vm-ssh-wait")
            def rebind(identity_proof):
                nonlocal boot,pf,identity
                pf=identity_proof;boot=pf["boot_id"]
                identity={**identity,"boot_id":boot}
            def postboot_observe(verb,required):
                result=baseline(verb,required)
                if result.returncode:return None
                q.need(len(result.stdout)<=65536,"unbounded-postboot-incumbent-evidence")
                return json.loads(result.stdout)
            result,prelock=hosted_reboot.cycle(ssh=ssh,waitssh=waitssh,proof=proof,pf=pf,
                attest=lambda p:qw.attest_hypervisor(qmp,p,p["port"]),rebind=rebind,status=lambda:native("status"),
                placed=after,baseline=postboot_observe,row=lambda:guest("row"),prelock=prelock,incumbent=first,
                incumbent_row=base_row,probe_sha=q.sha(qw.bounded(slot/"hosted_reboot_guest.py",65536)))
            save(a.out/"lab-passive-reboot-terminal.json",q.canon(result));reboot_done=True
        if action=="place" and getattr(a,"same_guest_owner",False):
            import hosted_owner_driver
            q.need(dashboard_error is None and callable(waitssh) and reader_sessions is not None,"owner-LAB-requires-real-SSH-dashboard-and-reboot")
            # Bound and observe only the twelve actual closed direct reader sessions and their dedicated UID teardown.
            # No stock queue observation to wait out, no service mutation, no repeated owner operation.
            def observe_dashboard_closure(request):
                write_facts("facts")
                result=ssh("sudo -n /usr/bin/python3 -I -S -B /run/gfctl-v1-fixture/qualification/hosted_owner_guest.py dashboard-closed",
                           stdin=request,limit=35,check=False)
                q.need(result.returncode==0 and 0<len(result.stdout)<=4096,"lab-dashboard-own-closure-refused")
                return q.record(result.stdout.strip())
            # Exactly one bounded guest observation of our own sessions/UID teardown.
            reader_closed=reader_sessions.verify(observe_dashboard_closure(reader_sessions.request()))
            from hosted_owner_contract import DENIAL as owner_denial
            save(a.out/"lab-owner-step-dashboard-reader-closed.json",q.canon({"kind":"LAB_OWNER_STEP/1","stage":"dashboard-reader-closed",
                "product":q.SOURCE,"vm_uuid":pf["vm_uuid"],"closure":reader_closed,**owner_denial}))
            def rebind_owner(identity_proof):
                nonlocal boot,pf,identity
                pf=identity_proof;boot=pf["boot_id"];identity={**identity,"boot_id":boot}
            owner=hosted_owner_driver.run(a,keys,d,ssh=ssh,waitssh=waitssh,proof=proof,pf=pf,
                 attest=lambda p:qw.attest_hypervisor(qmp,p,p["port"]),refresh=lambda:write_facts("facts"),
                 post_view_facts=lambda:write_facts("facts",post_view=True),reboot_once=epoch.reboot_once,
                 rebind=rebind_owner,first=first,data_basis=data_basis,sign=lab_sign,save=save)
            save(a.out/"lab-existing-v1-owner-terminal.json",q.canon(owner))
            if a.physical_rescue:
                import hosted_rescue
                post,report=hosted_rescue.run(a,d,ssh=ssh,waitssh=waitssh,proof=proof,pf=pf,attest=lambda p:qw.attest_hypervisor(qmp,p,p["port"]),save=save,
                    reboot_once=epoch.reboot_once,rescue_probe=epoch.rescue_probe)
                rebind_owner(post);save(a.out/"lab-physical-rescue-terminal.json",q.canon(report))
            break  # Keeps the installed passive runtime selected; its old withdrawal review no longer applies.
    save(a.out/"passive-terminal.json",q.canon({"kind":"gfctl-synthetic-passive-existing-v1/1","source":q.SOURCE,
         "passive_operations":receipt,"real_v1_health":True,"guard_normal_completion":True,"stock_prod_placement_denied":True,
         "backup_scope":"local-distinct-volume-only","virtual_reboot":reboot_done,"actual_tui":False,"ownership_transferred":False,
         "production_authorized":False,"writer_authorized":False,"worker_activated":False}))
    if dashboard_error is not None:raise ValueError(dashboard_error)


def main():
    ap=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    for v in ("history","prepared","bundle","out"):ap.add_argument("--"+v,type=Path,required=True)
    ap.add_argument("--dashboard",action="store_true",help="separately qualify the synthetic read-only SSH dashboard")
    ap.add_argument("--same-vm-reboot",action="store_true",help="qualify one reboot of the admitted LAB VM after passive place")
    ap.add_argument("--managed-target-media",action="store_true",help="stage five signed, test-only OCI inputs for read-only exact-target previews; never grants an operator")
    ap.add_argument("--same-guest-data",action="store_true",help="qualify separate QMP-signed copy/cache effects in their own test shelf; does not transfer v1 control")
    ap.add_argument("--same-guest-owner",action="store_true",help="separate disposable owner-transfer rehearsal; no canonical release authority")
    ap.add_argument("--physical-rescue",action="store_true",help="original COM1 with private local transport for the isolated physical qualification shelf; not stock enrollment")
    a=ap.parse_args();os.umask(0o077)
    q.need(not a.physical_rescue or a.same_guest_owner,"rescue-only-with-isolated-owner-test")
    if a.same_guest_owner:
        from hosted_scope import require_owner_hosted
        temp=require_owner_hosted()
        q.need(a.dashboard and not (a.same_vm_reboot or a.same_guest_data or a.managed_target_media),
               "managed-owner-requires-only-the-independent-dashboard-and-owner-lane")
    else:
        temp=require_hosted()
    q.need(a.out.parent==temp and
         a.prepared.is_relative_to(temp) and a.bundle.is_relative_to(temp) and a.prepared.resolve()==a.prepared and a.bundle.resolve()==a.bundle,
         "wrong-private-runner-root")
    d=temp/"gf3-r4-v1-qualification-kvm";d.mkdir(mode=0o700);a.out.mkdir(mode=0o700)
    a.tree=d/"second-media";a.iso=d/"v1-fixture.iso";state=d/"test-authority";old=d/"old-reviewed-inputs";old.mkdir(mode=0o700)
    for n,h in PINNED.items():
        raw=read_blob(a.history,LEGACY_NATIVE,PILOT+n,1<<20);q.need(q.sha(raw)==h,"old-VM-input-provenance-mismatch");save(old/n,raw)
    inputs,launch=boot_adapter(read_blob(a.history,LEGACY_NATIVE,PILOT+"controller.py",512<<10),old,rescue=a.physical_rescue,owner_restore_auth=a.same_guest_owner)
    inputs(d);prepare_media(a,state)
    launch(d,a.iso,lambda *args:exercise(a,state,*args))


if __name__=="__main__":
    try:main()
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError,subprocess.SubprocessError) as fault:
        reason=str(fault)
        # New owner stages emit fixed LAB labels, not arbitrary terminal or SSH output.
        if reason.startswith(("lab-owner-","fixed-LAB-","owner-LAB-")):
            reason=reason.lower()
        print(q.canon({"result":"HOSTED_V1_QUALIFICATION_BLOCKED","production_authorized":False,
            "stage":reason if q.match(r"[a-z0-9-]{1,90}",reason) else "unavailable-native-preparation"}).decode("ascii"),flush=True)
        raise SystemExit(3)
