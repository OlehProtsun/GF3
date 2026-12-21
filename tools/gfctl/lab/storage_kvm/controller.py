"""Actual SSH keyboard + physical ext4 component proof, never an installer or live host adapter."""
import concurrent.futures
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import uuid

HERE=Path(__file__).resolve().parent
REPO=HERE.parents[3]
BRANCH="refs/heads/codex/gf3-r4-lab-1221-a7"
SOURCE="https://cloud-images.ubuntu.com/releases/resolute/release-20261212/"
IMAGE="ubuntu-26.04-server-cloudimg-amd64.img"
IMAGE_SHA="3deac6366b7ab3a2f0c60e96292362ec707ea245c8a5d3cbdff02f5afaa6f1c0"
SIZE=512<<20
TOOL="/usr/local/bin/gfctl-v2"


def need(ok,message):
    if not ok:
        raise RuntimeError(message)


def cmd(*args,timeout=140,check=True,data=None):
    return subprocess.run(list(map(str,args)),stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                          input=data,stdin=subprocess.DEVNULL if data is None else None,
                          timeout=timeout,check=check)


def sha(path):
    with path.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()


def read(obj):
    return json.loads(obj.stdout)


def get(name,path,limit):
    url=SOURCE+name
    with urllib.request.urlopen(url,timeout=60) as response,path.open("xb") as out:
        need(response.geturl()==url,"Canonical asset redirect denied")
        size=0
        while piece:=response.read(1<<20):
            size+=len(piece);need(size<=limit,"oversized Canonical input")
            out.write(piece)
        need(size>0,"empty Canonical input")


def inputs(d,product):
    need(shutil.disk_usage(d).free>4500<<20,"insufficient isolated runner disk")
    def fetch(args):
        name,lim=args;get(name,d/name,lim)
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as executor:
        list(executor.map(fetch,[("SHA256SUMS",1<<20),("SHA256SUMS.gpg",1<<20),(IMAGE,1250<<20)]))
    g=cmd("gpgv","--keyring","/usr/share/keyrings/ubuntu-cloudimage-keyring.gpg","--status-fd","1",
          d/"SHA256SUMS.gpg",d/"SHA256SUMS").stdout
    need(b"[GNUPG:] VALIDSIG D2EB44626FDDC30B513D5BB71A5D6C4C7DB87C81 " in g,"official cloud image signature mismatch")
    rows=(d/"SHA256SUMS").read_text().splitlines()
    need([line for line in rows if line.endswith(" *"+IMAGE)]==[IMAGE_SHA+" *"+IMAGE] and sha(d/IMAGE)==IMAGE_SHA,
         "unexpected Ubuntu cloud image digest")
    media=d/"offline";media.mkdir()
    wheels=media/"wheels";wheels.mkdir()
    locked=d.parent/"gf3-storage-locked-wheels"
    lock=(product/"tools/gfctl/requirements-tui.lock").read_text()
    expected=set(re.findall(r"sha256:([a-f0-9]{64})",lock))
    paths=list(locked.glob("*.whl"))
    need(len(expected)==len(paths)==9 and {sha(p) for p in paths}==expected,"incorrect locked wheel input")
    for p in paths:shutil.copyfile(p,wheels/p.name)
    build="import importlib.util,sys; p=importlib.util.spec_from_file_location('verified_backend',sys.argv[1]);m=importlib.util.module_from_spec(p);p.loader.exec_module(m);print(m.build_wheel(sys.argv[2]))"
    result=cmd(sys.executable,"-IBc",build,product/"tools/gfctl/wheel_backend.py",wheels)
    wheel=wheels/result.stdout.decode().strip()
    need(wheel.is_file() and wheel.name.startswith("gfctl-") and len(list(wheels.glob("*.whl")))==10,"reproducible product wheel missing")
    (media/"wheels.json").write_text(json.dumps({p.name:sha(p) for p in wheels.glob("*.whl")},sort_keys=True))
    for name in ("guest.py","fixture_worker.py"):shutil.copyfile(HERE/name,media/name)
    roles=product/"deploy/bootstrap/roles"
    for name,parent in (("gfctl-installed","gfctl_installed"),("gfctl-lab.service","gfctl"),("gfctl-lab.socket","gfctl"),
                        ("gfctl-lab-monitor.service","gfctl_installed")):
        shutil.copyfile(roles/parent/"files"/name,media/name)
    cmd("genisoimage","-quiet","-R","-J","-uid","0","-gid","0","-file-mode","0400",
        "-dir-mode","0555","-V","GF3STORETEST","-o",d/"inputs.iso",media)
    return sha(wheel)


def qmp(path,name,args=None):
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(8);s.connect(str(path))
        with s.makefile("rwb",buffering=0) as f:
            need("QMP" in json.loads(f.readline()),"wrong QMP greeting")
            for serial,method,values in ((1,"qmp_capabilities",{}),(2,name,args or {})):
                f.write((json.dumps({"execute":method,"arguments":values,"id":serial})+"\n").encode())
                while True:
                    line=f.readline()
                    need(line,"unexpected local QMP close")
                    msg=json.loads(line)
                    if msg.get("id")==serial:break
                need("return" in msg,"QMP readback refused")
            return msg["return"]


def wait(check,timeout,why):
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        result=check()
        if result:return result
        time.sleep(.25)
    raise RuntimeError(why)


class Lab:
    def __init__(self,d,product):
        self.d=d;self.product=product;self.ctrl=d/"qmp"
        self.host="gf3-store-"+secrets.token_hex(4)
        self.vm_uuid=str(uuid.uuid4())
        self.run_id=secrets.token_hex(16);self.instance=secrets.token_hex(16)
        self.mac="52:54:00:"+":".join(secrets.token_hex(1) for _ in range(3))
        self.serial="GF3STORE"+secrets.token_hex(6)
        self.keys={actor:d/actor for actor in ("labsetup","laboperator","labreader","server")}
        self.evidence={"format":"gfctl-storage-physical-component/1","product":product,"state":"started",
                       "proof_scope":"isolated nested guest; not a signed fully installed workload or production proof",
                       "protected_positive":"synthetic DB/media/backup/image-witness originals independently read back",
                       "production":False,"offsite":False,"checkpoint":"input"}
        self.save()
        self.osdisk=d/"os.qcow2";self.scratch=d/"scratch.raw"
        self.boot=None;self.machine=None

    def save(self,**change):
        self.evidence.update(change)
        p=self.d/"storage-evidence.json"
        tmp=p.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.evidence,sort_keys=True,indent=2)+"\n")
        tmp.replace(p)
        print("GF3_STORAGE",self.evidence["state"],self.evidence["checkpoint"],flush=True)

    def prepare(self):
        for key in self.keys.values():cmd("ssh-keygen","-q","-t","ed25519","-N","","-f",key)
        pub=lambda actor:self.keys[actor].with_suffix(".pub").read_text().strip()
        hostkey=" ".join(pub("server").split()[:2])
        with socket.socket() as test:
            test.bind(("127.0.0.1",0));self.port=test.getsockname()[1]
        (self.d/"known_hosts").write_text(f"[127.0.0.1]:{self.port} {hostkey}\n")
        users=[{"name":actor,"shell":"/bin/bash","lock_passwd":True,"ssh_authorized_keys":[pub(actor)]}
                for actor in ("labsetup","laboperator","labreader")]
        users[0]["sudo"]="ALL=(ALL) NOPASSWD:ALL"
        cfg={"hostname":self.host,"preserve_hostname":False,"prefer_fqdn_over_hostname":False,
             "fqdn":self.host+".invalid","manage_etc_hosts":True,"disable_root":True,"ssh_pwauth":False,
             "ssh_keys":{"ed25519_private":self.keys["server"].read_text(),"ed25519_public":hostkey},
             "package_update":False,"package_upgrade":False,"ssh_quiet_keygen":True,
             "ssh":{"emit_keys_to_console":False},"no_ssh_fingerprints":True,
             "users":users,"write_files":[{"path":"/etc/gf3-qemu-attached","owner":"root:root",
                 "permissions":"0444","content":self.vm_uuid+"\n"}]}
        net={"version":2,"ethernets":{"lab0":{"match":{"macaddress":self.mac},"optional":True,
              "dhcp4":False,"dhcp6":False,"accept-ra":False,"link-local":[],"addresses":["192.0.2.15/24"]}}}
        for name,value in (("user-data","#cloud-config\n"+json.dumps(cfg)+"\n"),
                           ("meta",json.dumps({"instance-id":self.vm_uuid,"local-hostname":self.host})),
                           ("net",json.dumps(net))):
            with (self.d/name).open("x") as f:f.write(value)
        cmd("cloud-localds","--network-config",self.d/"net",self.d/"seed.iso",self.d/"user-data",self.d/"meta")
        cmd("qemu-img","create","-f","qcow2","-F","qcow2","-b",self.d/IMAGE,self.osdisk,"5G")
        with self.scratch.open("xb") as f:f.truncate(SIZE)
        need(self.scratch.is_file() and not self.scratch.is_symlink() and self.scratch.stat().st_size==SIZE and
             self.scratch.stat().st_blocks==0,"scratch is not an exclusive unused raw image")

    def options(self):
        d=self.d
        self.netdev=("user,id=g0,restrict=on,ipv6=off,net=192.0.2.0/24,host=192.0.2.2,dhcpstart=192.0.2.15,"
                     f"hostfwd=tcp:127.0.0.1:{self.port}-192.0.2.15:22")
        args=["qemu-system-x86_64","-name",self.host,"-machine","q35,accel=kvm,smbios-entry-point-type=64",
              "-cpu","host","-uuid",self.vm_uuid,"-smp","2","-m","2048","-display","none","-nodefaults",
              "-no-user-config","-monitor","none","-serial",f"file:{d/'guest.serial'}",
              "-qmp",f"unix:{self.ctrl},server=on,wait=off",
              "-drive",f"file={self.osdisk},if=none,id=os,format=qcow2","-device","virtio-blk-pci,drive=os,addr=0x5",
              "-drive",f"file={self.scratch},if=none,id=scratch,format=raw",
              "-device",f"virtio-blk-pci,drive=scratch,serial={self.serial},addr=0x6",
              "-device","virtio-scsi-pci,id=scsi0,addr=0x7"]
        for k,name in (("seed","seed.iso"),("media","inputs.iso")):
            args+=["-drive",f"file={d/name},if=none,id={k},format=raw,media=cdrom,readonly=on",
                   "-device",f"scsi-cd,drive={k},bus=scsi0.0"]
        return args+["-netdev",self.netdev,"-device","virtio-net-pci,netdev=g0,mac="+self.mac+",addr=0x8",
                     "-sandbox","on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny"]

    def ssh_args(self,actor,pty=False):
        need(actor in ("labsetup","laboperator","labreader"),"no remote host override")
        return ["ssh","-tt" if pty else "-T","-F","/dev/null","-p",str(self.port),"-i",str(self.keys[actor]),
                "-oBatchMode=yes","-oStrictHostKeyChecking=yes","-oIdentitiesOnly=yes","-oIdentityAgent=none",
                "-oHostKeyAlgorithms=ssh-ed25519","-oGlobalKnownHostsFile=/dev/null",
                "-oUserKnownHostsFile="+str(self.d/"known_hosts"),"-oConnectTimeout=3","-oClearAllForwardings=yes",
                actor+"@127.0.0.1"]

    def ssh(self,actor,command,*,timeout=12,data=None,codes=(0,)):
        r=cmd(*self.ssh_args(actor),command,timeout=timeout,check=False,data=data)
        if r.returncode not in codes:
            # Only guest code errors are shown, never private files, console keys or arbitrary service logs.
            line=r.stderr.decode(errors="replace").strip().splitlines()
            raise RuntimeError(f"isolated SSH exit {r.returncode}: {(line[-1] if line else 'no stderr')[:220]}")
        return r

    def tool(self,*args,actor="laboperator",codes=(0,),data=None):
        value=self.ssh(actor,shlex.join([TOOL,*args,"--json"]),codes=codes,data=data)
        return read(value),value.returncode

    def worker_invocation(self):
        value=self.ssh("labsetup","systemctl show gfctl-lab.service -p InvocationID --value").stdout.decode().strip()
        need(re.fullmatch(r"[a-f0-9]{32}",value) and value!="0"*32,"missing installed worker invocation")
        return value

    def root(self,mode):
        need(mode in {"fixture","witness","verify-pty","synthetic-guard","restart-worker"},"unrecognized guest proof step")
        return self.ssh("labsetup","sudo -n /usr/bin/python3 -IB /opt/gfctl-storage-witness/guest.py "+mode,timeout=45)

    def enroll(self,vm):
        def boot():
            need(vm.poll() is None,"QEMU stopped before attestation")
            r=self.ssh("labsetup","cat /proc/sys/kernel/random/boot_id",codes=tuple(range(256)))
            s=r.stdout.decode().strip().lower()
            return s if r.returncode==0 and re.fullmatch("[a-f0-9-]{36}",s) else None
        self.boot=wait(boot,125,"pinned SSH did not appear")
        self.ssh("labsetup","sudo -n cloud-init status --wait",timeout=125,codes=(0,2))
        k=qmp(self.ctrl,"query-kvm")
        need(k.get("enabled") is True and k.get("present") is True,"real KVM acceleration missing")
        disks={str(x["inserted"]["file"]):x["inserted"]["ro"] for x in qmp(self.ctrl,"query-block") if x.get("inserted")}
        need(disks=={str(self.osdisk):False,str(self.scratch):False,str(self.d/"seed.iso"):True,str(self.d/"inputs.iso"):True},
             "QMP saw another mutable image or an unexpected attachment")
        network=qmp(self.ctrl,"human-monitor-command",{"command-line":"info network"})
        need("g0" in network and "type=user" in network and network.count("type=nic")==1,"QMP shows an unexpected NIC")
        self.machine=self.ssh("labsetup","cat /etc/machine-id").stdout.decode().strip()
        need(re.fullmatch("[a-f0-9]{32}",self.machine),"unexpected KVM machine identity")
        ctx={"vm":self.vm_uuid,"boot":self.boot,"machine":self.machine,"hostname":self.host,"mac":self.mac,
             "serial":self.serial,"run":self.run_id,"instance":self.instance,"os_disk":"vda","image":IMAGE_SHA,"product":self.product}
        self.save(checkpoint="qmp-verified-dedicated-blank-raw-scratch",kvm=True,qmp_disks=4,
                  readonly_iso_count=2,route_kind="loopback forwarded to isolated TEST-NET; restrict on; no shares",
                  image_sha256=IMAGE_SHA)
        setup="sudo -n install -m 0755 -d /run/gfctl-storage-test && sudo -n mount -t iso9660 -o ro,nosuid,nodev,noexec /dev/disk/by-label/GF3STORETEST /run/gfctl-storage-test && sudo -n /usr/bin/python3 -IB /run/gfctl-storage-test/guest.py prep"
        return read(self.ssh("labsetup",setup,timeout=130,data=json.dumps(ctx).encode()))

    def terminal(self,*args,check=True):
        return cmd("tmux","-S",self.d/"terminal",*args,timeout=8,check=check)

    def key(self,*keys,literal=False):
        self.terminal("send-keys","-t","store",*(("-l","--") if literal else ()),*keys)
        time.sleep(.25)

    def pane(self):
        ret=self.terminal("capture-pane","-p","-t","store",check=False)
        return ret.stdout.decode(errors="replace") if ret.returncode==0 else ""

    def screen(self,fn,why,seconds=14):
        latest=""
        def check():
            nonlocal latest
            latest=self.pane();return latest if fn(latest) else None
        try:return wait(check,seconds,why)
        except RuntimeError:
            lines=[re.sub("[a-f0-9]{24,64}","<id>",line.strip()) for line in latest.splitlines()
                   if any(x in line for x in ("Storage","storage","analysis","cleanup","Apply","Cancel","GFCTL","Error","blocked","Unknown","request"))]
            self.save(screen_context=lines[:18])
            raise

    def row(self,index,caption):
        self.key("Home")
        for _ in range(index):self.key("Down")
        self.screen(lambda x: caption in "\n".join(line[124:] for line in x.splitlines()),
                    "keyboard did not highlight the requested inspector row: "+caption, 6)
        self.key("Enter")

    def exercise(self):
        # The stock collector is independent of viewers: prove its real two-host-signal cache before
        # judging whether the installed TUI will permit even a read-only analysis.
        def live():
            snap,_=self.tool("status",actor="labreader",codes=(0,7))
            sig=snap.get("signals",{}).get("ram_total_bytes",{})
            key=snap.get("signals",{}).get("disk_available_bytes",{})
            return snap if snap.get("collector_state")=="live" and snap.get("collector_tick",0)>=2 and type(sig.get("value")) is int and type(key.get("value")) is int else None
        observed=wait(live,18,"stock systemd collector never provided a live independent measurement")
        self.save(checkpoint="real-stock-socket-and-live-collector",stock_collector_tick=observed["collector_tick"])
        # Service initially runs the exact unmodified daemon with no workload/guard activation.
        st,_=self.tool("storage","summary",actor="labreader")
        need(st["state"]=="not-scanned" and st.get("automatic_cleanup") is False,"unexpected stock analyzer service state")
        self.root("fixture")
        self.tool("storage","summary",actor="labreader")  # also confirms the seeded daemon now serves
        initial=read(self.root("witness"))
        need(len(initial["cache"])==2 and initial["receipts"]==0 and initial["hold"]==0,"wrong seeded cache set")
        self.save(checkpoint="stock-worker-read-only-and-real-seeded-allocated-cache",stock_read_only=True)
        cmdline=shlex.join(self.ssh_args("laboperator",True)+["env TERM=xterm-256color GFCTL_MOUSE=0 NO_COLOR=1 "+TOOL+" dashboard"])
        self.terminal("new-session","-d","-x","154","-y","50","-s","store",cmdline)
        self.screen(lambda x:"LAB SERVICE" in x and "Post-reboot" in x,"installed Textual dashboard did not render",22)
        pty=read(self.root("verify-pty"))
        self.key("s")
        self.screen(lambda x:"Analyze storage" in x and "Local Storage" in x and "Estimated cleanup" in x,
                    "S did not open the actual Storage TUI")
        untouched,_=self.tool("storage","summary",actor="labreader")
        need(untouched["state"]=="not-scanned" and untouched.get("scan_id") is None,"watcher unexpectedly started a scan")
        need(not self.tool("ops","list")[0]["operations"],"read-only navigation started a job")
        self.row(4,"Analyze storage")
        self.screen(lambda x:"Started one bounded analysis" in x or "partial" in x or "running" in x,
                    "analyze did not report a real request via the installed dashboard",10)
        def done():
            value,status=self.tool("storage","summary",actor="labreader",codes=(0,7))
            return (value,status) if value["state"] in ("partial","complete") else None
        summary,status=wait(done,14,"keyboard-driven bounded analysis never finished")
        need(summary["state"]=="partial" and status==7 and len(summary["categories"])>=16,"unknown sources were not kept distinct")
        sid=summary["scan_id"]
        targets=[x for x in summary["objects"] if x.get("selectable") is True]
        need(len(targets)==1 and targets[0]["source"]=="worker-provenance","did not observe exactly one eligible catalog object")
        obj=targets[0]["id"]
        need(re.fullmatch("gfart-[0-9a-f]{32}",obj) and initial["cache"][obj]["blocks"]>=16<<20 and obj!=initial["current"],
             "not the tracked, superseded large test object")
        self.screen(lambda x:"1 eligible" in x and re.search(r"Estimated cleanup\s+Unknown",x),
                    "partial TUI did not preserve unknown total and show the proven selection")
        plan_args=["cleanup","plan","--scan-id",sid,"--object-id",obj]
        self.save(checkpoint="real-ssh-keyboard-partial-analysis",pty=pty,partial_scan=True,
                  scan_elapsed_ms=summary["progress"]["elapsed_ms"],scan_objects=summary["progress"]["objects"])
        # A wholly absent stock GF3 observation can be reported as generic service unavailable, not
        # only a policy/dependency code. Require an unchanged cache, no job and a usable read channel too.
        _,stock_status=self.tool(*plan_args,codes=(3,4,5))
        need(not self.tool("ops","list")[0]["operations"],"missing stock guard accepted a mutation")
        pre_guard=read(self.root("witness"))
        need(pre_guard["receipts"]==0 and obj in pre_guard["cache"],"stock missing evidence did not fail closed")
        self.save(checkpoint="real-ssh-analysis-and-stock-missing-guard-refusal",pty=pty,partial_scan=True,
                  scan_elapsed_ms=summary["progress"]["elapsed_ms"],scan_objects=summary["progress"]["objects"],
                  advertised_blocks=targets[0]["allocated_bytes"],stock_guard_missing_refusal=stock_status,
                  enumerated_filesystems=sorted(f["id"] for f in summary["filesystems"]))
        self.root("synthetic-guard")
        _,reader_status=self.tool(*plan_args,actor="labreader",codes=(3,))
        _,fresh_status=self.tool("cleanup","plan","--scan-id",sid,"--object-id",initial["current"],codes=(3,))
        probe,_=self.tool(*plan_args)
        need(probe["plan"]["target"]["ids"]==[obj] and probe["plan"]["consent"]["actor"]==f"uid-{pty['operator_uid']}",
             "CLI plan was not exact and peer-bound")
        # No guessing of a different actor/target/request. Show that the independently granted reader
        # cannot use the exact legitimate operator plan, even when supplied that test plan.
        _,cross_status=self.tool("cleanup","apply","--confirm",probe["digest"],"--request-id",secrets.token_hex(16),
                                 actor="labreader",codes=(3,),data=json.dumps(probe["plan"]).encode())
        self.row(8,"Select recommended")
        self.screen(lambda x:"1 selected / 1 eligible" in x,"operator could not explicitly select the exact partial-scan object")
        self.row(9,"Review cleanup")
        phrase=re.compile(r"Exact confirmation:\s+(LAB lab-a/storage [a-f0-9]{32})")
        review=self.screen(lambda x:bool(phrase.search(x)) and "explicitly selected" in x,
                           "actual TUI failed to render risk/actor/exact selection before confirmation")
        original=phrase.search(review)[1]
        self.key("Escape")
        self.screen(lambda x:"Analyze storage" in x and "Review cleanup" in x,"Esc did not return to Storage")
        before=read(self.root("witness"))
        need(before["cache"]==pre_guard["cache"] and before["receipts"]==0 and not self.tool("ops","list")[0]["operations"],
             "cancelled exact review changed storage or submitted a job")
        self.row(9,"Review cleanup")
        review=self.screen(lambda x:bool(phrase.search(x)) and "explicitly selected" in x,
                           "second exact review was not available")
        confirm=phrase.search(review)[1]
        need(confirm!=original,"review reused a previously cancelled plan")
        # Reserve a separate, valid operator plan while the exact object still exists.
        invocation=self.worker_invocation()
        stale,_=self.tool(*plan_args)
        stale_plan=stale["plan"]
        need(stale_plan["id"] not in (original.split()[-1],confirm.split()[-1]) and
             stale_plan["action"]=="cleanup" and stale_plan["target"]["scan_id"]==sid and
             stale_plan["target"]["ids"]==[obj] and stale_plan["target"]["filesystem"]==before["filesystem"] and
             stale_plan["consent"]["actor"]==f"uid-{pty['operator_uid']}" and
             re.fullmatch(r"[a-f0-9]{64}",stale["digest"]),
             "separate CLI plan did not bind the same live operator and exact candidate")
        self.save(checkpoint="exact-review-cancelled-before-effect; ready-once",
                  negative={"readonly_plan":reader_status,"readonly_use_of_operator_plan":cross_status,
                            "unexpired_cache_plan":fresh_status,"review_cancelled_without_changes":True})
        self.key("BTab")
        self.key(confirm,literal=True)
        self.key("Enter")  # Focus Apply, not a submission.
        need(not self.tool("ops","list")[0]["operations"],"entering the phrase applied without explicit action")
        self.key("Enter")  # This is the one approved synthetic effect; never repeat on ambiguous results.
        def op_completed():
            all_=self.tool("ops","list")[0].get("operations")
            if not all_:return None
            need(len(all_)==1,"unexpected duplicate operations")
            p=all_[0]
            if p.get("phase") in ("failed-no-effect","recovery"):
                raise RuntimeError("cleanup was durably rejected; no retry")
            return p if p.get("phase")=="succeeded" else None
        head=wait(op_completed,22,"no unique terminal operation observed after one keyboard apply")
        op=head["operation_id"]
        result,_=self.tool("storage","result",op)
        _,result_denied=self.tool("storage","result",op,actor="labreader",codes=(3,))
        after=read(self.root("witness"))
        expected={k:v for k,v in before["cache"].items() if k!=obj}
        need(result["operation_id"]==op and result["kind"]=="StorageResult" and result["completed"] is True and
             result["state"]=="complete" and result["objects"]==[{"id":obj,"state":"deleted",
              "reason":"removed exact verified, superseded private cache"}] and result["actor"]==pty["operator_uid"] and
             result["checks_after"]==result["checks_before"],"invalid actual operator-owned deletion receipt")
        need(after["cache"]==expected and obj not in after["origins"] and after["receipts"]==1 and after["hold"]==0 and
             after["current"]==before["current"] and set(after["unchanged"])==set(before["unchanged"]) and all(after["unchanged"].values()),
             "unexpected protected cache or data effect")
        delta=after["free"]-before["free"]
        ids=[before["filesystem"],after["filesystem"],result["before"]["id"],result["after"]["id"]]
        need(len(set(ids))==1 and ids[0] in self.evidence["enumerated_filesystems"] and len(self.evidence["enumerated_filesystems"])>=2 and
             delta>=15<<20 and result["free_delta_bytes"]>=15<<20 and abs(delta-result["free_delta_bytes"])<=256<<10,
             "physical same-filesystem reclamation not verified")
        # Record the verified effect even if the TUI result rendering itself was defective.
        self.save(checkpoint="real-single-verified-cleanup",operator_tui_submitted_once=True,
                  storage_result={"operation":op,"scope_count":1,"after_state":result["state"],
                                  "service_free_delta_bytes":result["free_delta_bytes"],
                                  "independent_free_delta_bytes":delta,"free_inodes_delta":after["inodes"]-before["inodes"],
                                  "filesystem":ids[0],"retained_cache_objects":len(after["cache"]),
                                  "private_receipt_reader_denied":result_denied,"candidate_absent_and_provenance_removed":True,
                                  "protected_unchanged":after["unchanged"],"synthetic_guard":True})
        self.screen(lambda x:"Observed free-space" in x and "deleted" in x.lower(),
                    "the result of the keyboard action was not presented in the actual installed dashboard",18)
        self.save(checkpoint="terminal-verified",operator_tui_observed_verified_effect=True)
        # The keyboard effect invalidated the CLI plan's selection while the issuing worker and
        # its plan are still live. A distinct request exercises admission, not idempotent lookup.
        now=int(self.ssh("labsetup","date -u +%s").stdout)
        need(self.worker_invocation()==invocation and
             datetime.fromisoformat(stale_plan["timestamp"]).timestamp()<=now and
             now+15<datetime.fromisoformat(stale_plan["expires_at"]).timestamp() and
             result["plan_digest"]!=stale["digest"],
             "stale-plan probe lost its distinct, unexpired offer on the original worker")
        stale_request=secrets.token_hex(16)
        need(stale_request not in (head["request_id"],op),"stale-plan request must have a new identity")
        refusal,stale_status=self.tool("cleanup","apply","--confirm",stale["digest"],"--request-id",stale_request,
                                       codes=(3,),data=json.dumps(stale_plan).encode())
        need(refusal.get("code")==3 and refusal.get("error")=="Request blocked by lab policy; inspect identity, state and role.",
             "stale cleanup plan was not refused by the installed service")
        after_stale=read(self.root("witness"))
        stable_fields=("cache","origins","current","receipts","hold","unchanged","filesystem")
        need(self.worker_invocation()==invocation and
             self.tool("ops","list")[0].get("operations")==[head] and self.tool("storage","result",op)[0]==result and
             all(after_stale[k]==after[k] for k in stable_fields),
             "stale-plan refusal changed the operation ledger, deletion receipt or protected storage")
        self.save(checkpoint="stale-plan-refused-with-no-second-deletion",
                  stale_plan_refusal={"cli_exit":stale_status,"same_worker_unexpired_offer":True,
                                      "exact_candidate_removed_by_keyboard":True,"fresh_request":True,
                                      "unique_operation_and_receipt_unchanged":True,"protected_unchanged":True})
        self.root("restart-worker")
        found,_=self.tool("storage","result",op)
        after_restart=read(self.root("witness"))
        need(found==result and self.tool("ops","list")[0].get("operations")==[head] and
             after_restart["cache"]==after["cache"] and obj not in after_restart["origins"] and
             after_restart["receipts"]==1 and after_restart["hold"]==0 and
             after_restart["unchanged"]==after["unchanged"],"failed durable readback after independent worker restart")
        self.save(checkpoint="terminal-verified-after-worker-restart",state="passed",
                  operator_tui_observed_verified_effect=True,receipt_survives_worker_restart_without_replay=True)


def main():
    need(os.environ.get("GITHUB_REPOSITORY")=="OlehProtsun/GF3" and os.environ.get("GITHUB_REF")==BRANCH and
         os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and os.geteuid()!=0,"this is only a disposable owner GitHub job")
    runner=Path(os.environ["RUNNER_TEMP"])
    need(runner==Path("/home/runner/work/_temp") and not Path("/opt/gf").exists() and
         stat_is_char(Path("/dev/kvm")),"wrong runner layout")
    product=REPO/"storage-product"
    pin=os.environ["GF3_STORAGE_PRODUCT"]
    need(re.fullmatch("[0-9a-f]{40}",pin) and cmd("git","-C",product,"rev-parse","HEAD").stdout.decode().strip()==pin and
         not cmd("git","-C",product,"status","--porcelain").stdout.strip(),"wrong immutable product input")
    os.umask(0o077)
    d=runner/"gf3-storage-kvm";d.mkdir(mode=0o700)
    lab=Lab(d,pin)
    vm=None
    try:
        wheel=inputs(d,product)
        lab.prepare()
        with (d/"qemu.log").open("xb") as log:
            vm=subprocess.Popen(lab.options(),stdin=subprocess.DEVNULL,stdout=log,stderr=log)
            volume=lab.enroll(vm)
            need(volume["serial"]==lab.serial and volume["ext4"] is True and volume["scratch_is_not_root"] is True and
                 volume["egress"] is False and volume["size"]==SIZE and volume["wheel_sha256"]==wheel,
                 "guest failed independent scratch ext4 and mounted input checks")
            lab.save(checkpoint="guest-ext4-and-stock-wheel-verified",guest="Ubuntu 26.04",wheel_sha256=wheel,
                     dedicated_ext4=True,dedicated_ext4_bytes=SIZE,guest_egress=False)
            lab.exercise()
    except Exception as exc:
        # Keep last independently completed checkpoint visible on every failure, no optimistic fallback.
        lab.save(state="failed",reason=str(exc)[:240])
        raise
    finally:
        lab.terminal("kill-server",check=False)
        if vm and vm.poll() is None:
            vm.terminate()
            try:vm.wait(timeout=8)
            except subprocess.TimeoutExpired:vm.kill();vm.wait(timeout=8)


def stat_is_char(p):
    import stat
    return p.exists() and stat.S_ISCHR(p.stat().st_mode)


if __name__=="__main__":
    main()
