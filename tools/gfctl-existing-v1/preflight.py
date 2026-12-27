#!/usr/bin/python3 -ISB
"""Signed existing-v1 setup. Fixed installation phases only; never activate, reboot or start a service."""
import argparse
import base64
from contextlib import contextmanager, ExitStack
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
from types import ModuleType
import zipfile

INBOX = Path("/var/lib/gfctl-v2-existing-v1-kit/inbox")
RELEASE = Path("/etc/gfctl-v2-live-placement/trust/release")
HOOK_TRUST = Path("/etc/gfctl-v2-managed-hooks/trust")
OP_KIT = Path("/usr/local/libexec/gfctl-operator-kit/1")
TOOL_HOME = Path("/opt/gfctl-v2-live-tool")
OP_DEST = Path("/opt/gfctl-v2-operator")
SETUP = Path("/usr/local/libexec/gfctl-v2-setup")
LEGACY_ALIAS = Path("/usr/local/bin/gfctl")
MARKERS = tuple(Path(p) for p in ("/etc/gfctl-disposable.json","/etc/gfctl-v2/disposable-lab.json",
                                "/etc/gfctl-r4/disposable-v1.json"))
STARTUP = Path("/etc/gfctl-v2-managed-hooks/startup")
STARTUP_VOLUME = Path("/var/lib/docker/volumes/gf3-data/_data/.gfctl-volume-id")
STARTUP_NAMES = ("enrolled-generation","enrolled-volume","profile.json","profile.json.sig",
                 "qualification.json","qualification.json.sig")

# Tool-only updater code is part of the installed bootstrap trust boundary, not just inbox release material.
TOOL_PINS=("transactions","hooks-builder","hooks-stage","hooks-control","operator-entry","operator-installer")
TOOL_TX = "687a3958b5f1a356ca553806dd5bf978668ed09982f123bcded130417a71e404"
KIT_NS = "gfctl-existing-v1-kit-manifest-v1"
WHO = "gfctl-live-release"
RELEASE_NS = "gfctl-live-placement-release-v1"
PROFILE = "1a8d5da3f2a1e874bba2a8e59232fee01cec880f"
FIXED = {"kind":"gfctl-existing-v1-kit/4", "scope":"component-identity-only",
         "profile":PROFILE, "installation_authorized":False, "activation_authorized":False}
READ_ONLY = {"writes":False,"service_start":False,"installation_authorized":False,
             "activation_authorized":False,"handover_authorized":False}
# role -> (fixed shipping name, Git source when not generated, byte bound).
PARTS = {
    "setup":("gfctl-v2-setup","tools/gfctl-existing-v1/preflight.py",32768),
    "transactions":("transactions.py","tools/gfctl-existing-v1/transactions.py",32768),
    "passive-bootstrap":("run-verified","tools/gfctl-live-placement/run-verified",32768),
    "passive-package":("gfctl-live-r4.pyz",None,20<<20),
    "hooks-builder":("manifest.py","tools/gfctl-managed-hooks/manifest.py",32768),
    "hooks-stage":("stage.py","tools/gfctl-managed-hooks/stage.py",65536),
    "hooks-commission":("commission.py","tools/gfctl-managed-hooks/commission.py",65536),
    "hooks-material":("hooks-manifest.json",None,8192),
    "hooks-prepare":("gf3_prepare_release.py","deploy/security/gf3_prepare_release.py",2<<20),
    "hooks-engine":("gf3_release.py","deploy/security/gf3_release.py",2<<20),
    "hooks-control":("gf3_same_host_control.py","deploy/security/gf3_same_host_control.py",2<<20),
    "startup-enrollment":("startup_enroll.py","tools/gfctl-existing-v1/startup_enroll.py",32768),
    "mirror-worker":("mirror.py","tools/gfctl-existing-v1/mirror.py",32768),
    "operator-entry":("gfctl","tools/gfctl-operator/gfctl",32768),
    "operator-installer":("install.py","tools/gfctl-operator/install.py",32768),
}
ENV = {"LC_ALL":"C","HOME":"/nonexistent","PATH":"/usr/bin:/bin"}
SAFE_SIG = (b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20",32)


class Stop(ValueError):
    pass


def need(yes, reason):
    if not yes:
        raise Stop(reason)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def hexval(value, length):
    return type(value) is str and re.fullmatch(r"[a-f0-9]{%d}" % length,value) is not None


def canonical(doc):
    return (json.dumps(doc,ensure_ascii=True,sort_keys=True,separators=(",",":"),allow_nan=False)+"\n").encode("ascii")


def document(raw):
    def pairs(xs):
        result=dict(xs)
        need(len(result)==len(xs),"duplicate-record-field")
        return result
    doc=json.loads(raw,object_pairs_hook=pairs)
    need(type(doc) is dict and canonical(doc)==raw,"noncanonical-record")
    return doc


def trusted_dir(path):
    need(path.is_absolute() and ".." not in path.parts,"foreign-local-path")
    for p in (*path.parents,path):
        v=p.lstat()
        need(v.st_uid==v.st_gid==0 and stat.S_ISDIR(v.st_mode) and not v.st_mode&0o022,"untrusted-kit-directory")


def read(path,maximum):
    trusted_dir(path.parent)
    fd=os.open(path,os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC|os.O_RDONLY)
    with os.fdopen(fd,"rb") as f:
        def identity(v):
            return (v.st_dev,v.st_ino,v.st_mode,v.st_uid,v.st_gid,v.st_nlink,v.st_size,v.st_mtime_ns,v.st_ctime_ns)
        a=os.fstat(fd)
        need(a.st_uid==a.st_gid==0 and not a.st_mode&0o7022 and stat.S_ISREG(a.st_mode) and a.st_nlink==1
             and 0<a.st_size<=maximum and identity(a)==identity(path.lstat())
             and not {"system.posix_acl_access","system.posix_acl_default"}.intersection(os.listxattr(fd)),
             "untrusted-kit-file")
        raw=f.read(maximum+1)
        need(len(raw)==a.st_size and identity(a)==identity(os.fstat(fd))==identity(path.lstat()),"changed-kit-file")
        return raw


def seal(raw):
    fd=os.memfd_create("gfctl-exact-kit-verification",os.MFD_CLOEXEC|os.MFD_ALLOW_SEALING)
    try:
        need(os.write(fd,raw)==len(raw),"short-sealed-write")
        os.lseek(fd,0,os.SEEK_SET)
        flags=fcntl.F_SEAL_WRITE|fcntl.F_SEAL_GROW|fcntl.F_SEAL_SHRINK|fcntl.F_SEAL_SEAL
        fcntl.fcntl(fd,fcntl.F_ADD_SEALS,flags)
        need(fcntl.fcntl(fd,fcntl.F_GET_SEALS)&flags==flags,"unsealed-verification-input")
        return fd
    except BaseException:
        os.close(fd)
        raise


def public(raw, who, ns):
    prefix=f'{who} namespaces="{ns}" ssh-ed25519 '.encode("ascii")
    need(raw.startswith(prefix) and re.fullmatch(rb"[A-Za-z0-9+/]{68}\n",raw[len(prefix):]),"wrong-signing-role")
    key=raw[len(prefix):-1]
    decoded=base64.b64decode(key,validate=True)
    tag,length=SAFE_SIG
    need(decoded.startswith(tag) and len(decoded)==len(tag)+length,"wrong-public-key-type")
    return key


def verify(raw,sig,key,who,ns):
    need(sig.startswith(b"-----BEGIN SSH SIGNATURE-----\n") and len(sig)<=2048,"invalid-signature-shape")
    with ExitStack() as stack:
        f=[]
        for data in (f'{who} namespaces="{ns}" ssh-ed25519 '.encode("ascii")+key+b"\n",sig):
            fd=seal(data);stack.callback(os.close,fd);f.append(fd)
        r=subprocess.run(("/usr/bin/ssh-keygen","-Y","verify","-I",who,"-n",ns,
                          "-f",f"/proc/self/fd/{f[0]}","-s",f"/proc/self/fd/{f[1]}"),
                         input=raw,pass_fds=tuple(f),cwd="/",env=ENV,stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL,timeout=10)
        need(r.returncode==0,"signature-refused")


def make_index(source,tree,parts):
    need(hexval(source,40) and hexval(tree,40) and parts.keys()==PARTS.keys(),"unknown-kit-source-or-shape")
    return {**FIXED,"source":source,"tree":tree,"members":{
        role:{"name":PARTS[role][0],"sha256":sha(raw),"bytes":len(raw)} for role,raw in parts.items()}}


def captured_kit(directory=None):
    inbox=INBOX if directory is None else directory
    key=public(read(RELEASE,512),WHO,RELEASE_NS)
    raw=read(inbox/"kit.json",8192)
    verify(raw,read(inbox/"kit.json.sig",2048),key,WHO,KIT_NS)
    kit=document(raw)
    need(kit.keys()==FIXED.keys()|{"source","tree","members"} and all(
        type(kit[k]) is type(v) and kit[k]==v for k,v in FIXED.items())
        and hexval(kit["source"],40) and hexval(kit["tree"],40)
        and type(kit["members"]) is dict and kit["members"].keys()==PARTS.keys(),"unknown-kit-manifest")
    allowed={v[0] for v in PARTS.values()}|{"kit.json","kit.json.sig","gfctl-live-r4.pyz.sig","hooks-manifest.json.sig"}
    with os.scandir(inbox) as entries:
        for i,e in enumerate(entries):
            need(i<len(allowed) and e.name in allowed,"foreign-kit-inbox-member")
    parts={}
    for role,(name,_,bound) in PARTS.items():
        row=kit["members"][role]
        need(type(row) is dict and row.keys()=={"name","sha256","bytes"} and row["name"]==name
             and hexval(row["sha256"],64) and type(row["bytes"]) is int and 0<row["bytes"]<=bound,"unknown-kit-member")
        body=read(inbox/name,bound)
        need(len(body)==row["bytes"] and sha(body)==row["sha256"],"kit-member-byte-mismatch")
        parts[role]=body
    need(make_index(kit["source"],kit["tree"],parts)==kit,"kit-index-differs")
    # Both original release boundaries still apply. The manifest signature cannot replace either detached signature.
    sig=read(inbox/(PARTS["passive-package"][0]+".sig"),2048)
    verify(parts["passive-package"],sig,key,WHO,RELEASE_NS)
    return kit,sha(raw),parts


@contextmanager
def captured_modules(items):
    # No loading from loose inbox paths. Only names requested by pre-existing verified components.
    with ExitStack() as stack:
        modules=[]
        for name,body in items:
            need(name not in sys.modules,"foreign-setup-import-state")
            m=ModuleType(name);m.__file__="<signed-kit:"+name+">";sys.modules[name]=m
            stack.callback(sys.modules.pop,name)
            exec(compile(body,m.__file__,"exec"),m.__dict__)
            modules.append(m)
        yield modules


def reason_of(fault):
    if isinstance(fault,FileNotFoundError):
        return "missing"
    reason=str(fault)
    recognized={"cold boot after closing old operator ingress not yet observed":"cold-boot-not-observed",
                "operator commissioning is incomplete; both writers are closed":"incomplete-cold-publication",
                "an interrupted v1 menu has an uncertain outcome; inspect without replay":"previous-v1-session-uncertain"}
    if reason in recognized:
        return recognized[reason]
    return reason if re.fullmatch(r"[a-z0-9-]{1,90}",reason) else "unverified"


def status(fn):
    try:
        return fn()
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError,zipfile.BadZipFile,subprocess.SubprocessError) as fault:
        return reason_of(fault)


def as_state(fn):
    outcome=status(fn)
    return outcome if type(outcome) is dict else {"state":"blocked","reason":outcome}


def passive_trust(wire):
    def one(name):
        wire.public(read(wire.TRUST/name,512),name)
        return "verified-public-role"
    return {r:status(lambda r=r:one(r)) for r in wire.ROLES}


def hooks_trust(stage):
    def one(name):
        stage.pin(read(stage.TRUST/name,512),name)
        return "verified-public-role"
    return {r:status(lambda r=r:one(r)) for r in stage.ROLES}


def checked_stage(stage,kit,parts,request):
    if request is None:
        return "exact-stage-id-not-supplied"
    d=stage.status(request)  # independently verifies every saved detached signature and payload
    if d["result"]!=stage.STAGED:
        return "matching-signed-stage-not-found"
    need(d["source"]==kit["source"] and d["files"]["manifest.json"]==sha(parts["hooks-material"])
         and all(d["files"][stage.PAYLOAD[r][0]]==sha(parts["hooks-"+r]) for r in stage.PAYLOAD),
         "different-staged-generation")
    return "exact-signed-stage-found"


def checked_slot(wire,policy,slots,kit,parts,h,now):
    with wire.opened(slots.HOME.parent,directory=True):pass
    name,d=slots.inspect_current()
    if name is None or d["slot"] is None:
        return {"state":"absent" if name is None else "withdrawn"}
    need(d["machine_sha256"]==h["machine_sha256"] and d["firmware_sha256"]==h["firmware_sha256"],
         "foreign-selected-host")
    if d["source_sha"]!=kit["source"] or d["slot"]!=sha(parts["passive-package"]):
        return {"state":"different-selected-runtime"}
    keys,_=wire.authorities(include_observation=False)
    slotmeta,expected=slots.load_slot(d["slot"],keys["release"])
    want=expected["package.json"][0]
    need(slotmeta["source_sha"]==kit["source"] and sha(want)==d["slot_metadata_sha256"],"selected-manifest-differs")
    g=slots.HOME/name
    plan=wire.doc(wire.read(g/slots.PPLAN,slots.MAX_PLAN))
    saved,_=wire.envelope(g/slots.APROOF,4096,keys["operation"],"operation")
    policy.approve_action(saved,plan,now,reconcile=True)
    need(slots.inspect_current()==(name,d),"selected-generation-changed")
    return {"state":"exact-runtime-verified","generation":name,"slot_sha256":d["slot"],
            "slot_metadata_sha256":sha(want)}


def checked_incumbent(stage,ctlmod,kit,parts):
    ctl=ctlmod.Control()
    if os.path.lexists(ctl.incomplete):
        return {"state":"incomplete-cold-publication"}
    if not any(os.path.lexists(p) for p in (ctl.state,ctl.policy,ctl.files["control"])):
        old=stage.stock()
        ctlmod.checked_alias(LEGACY_ALIAS,ctl.files["menu"],0,(stage.read(ctl.files["menu"],256<<10),))
        need(old["menu"] in ctlmod.MENU_PINS,"unknown-v1-incumbent")
        return {"state":"known-untouched-v1","owner":"v1","active":"unknown-not-commissioned"}
    review,files=ctl.reviewed_tools();d=ctl.load()
    raw=ctlmod.decode(ctlmod.sealed_read(ctl.policy,ctl.uid,8192,private=True))
    need(raw["source"]==kit["source"] and all(files[r]==parts["hooks-"+r] for r in stage.PAYLOAD),
         "different-installed-control-generation")
    if d["active"] is not None:
        return {"state":"same-controller-operation-unresolved","owner":d["owner"],"generation":d["generation"],"active":True}
    check=status(lambda: (ctl.maintenance_idle(),ctl.menu_idle(),ctl.ingress(),"verified")[3])
    return {"state":"same-controller-idle","owner":d["owner"],"generation":d["generation"],
            "active":False,"current_ingress":check,"review_sha256":review}


def checked_console(op,slot,inc,kit,parts):
    exact=slot.get("state")=="exact-runtime-verified" and inc.get("state")=="same-controller-idle"
    if not exact:
        return {"state":"blocked-by-stock-or-selected-runtime"}
    digest=sha(parts["operator-entry"])
    proposal={**op.FIXED,**op.stock_binding(),"entry_sha256":digest,"generation_sha256":slot["generation"][4:],
              "source_sha":kit["source"],"slot_sha256":slot["slot_sha256"],"slot_metadata_sha256":slot["slot_metadata_sha256"]}
    chosen,m=op.selection(proposal)
    op.verified_runtime(chosen,m)
    if os.path.lexists(OP_DEST):
        try:
            q=op.admission(op.read(OP_DEST/"admission.json",4096,0o600),
                           op.read(OP_DEST/"admission.json.sig",2048,0o600),op.read(OP_DEST/"bin/gfctl",32768,0o700))
            need(q==proposal,"operator-rebind-not-available")
            return {"state":"exact-operator-entry-verified" if op.checked_command(allow_absent=True)
                    else "interrupted-operator-short-command-publication"}
        except (OSError,ValueError,KeyError,TypeError):
            return {"state":"operator-existing-foreign-or-rebind-not-available"}
    need(not op.checked_command(allow_absent=True),"unexpected-dangling-operator-command")
    if os.path.lexists(OP_KIT):
        need(op.read(OP_KIT/"gfctl",32768)==parts["operator-entry"] and
             op.read(OP_KIT/"install.py",32768)==parts["operator-installer"],"installed-operator-kit-bytes-differ")
    return {"state":"separate-operator-placement-signature-required","unsigned_operator_proposal":proposal}


def steps(slot,inc,console,stage_state,passive_enrollment):
    state=inc.get("state");runtime=slot.get("state");owner=inc.get("owner")
    if state=="known-untouched-v1":
        if runtime in ("absent","withdrawn"):
            return {"next":"passive-placement-plan-separate-v1-observation-and-approval" if passive_enrollment=="verified"
                    else "separate-passive-site-enrollment-required",
                    "handover":"not-commissioned","withdrawal":"no-selected-runtime"}
        if runtime=="exact-runtime-verified":
            return {"next":"review-closed-cold-console-then-exact-commission-challenge" if stage_state=="exact-signed-stage-found"
                    else "separate-managed-hooks-stage-plan",
                    "handover":"not-commissioned","withdrawal":"separate-passive-withdrawal-only-before-commission"}
        return {"next":"inspect-foreign-or-unverified-passive-slot","handover":"blocked","withdrawal":"not-proposed"}
    if inc.get("reason")=="managed-publisher-proof-required":
        return {"next":"managed-publisher-proof-required-for-controller-separate-passive-scope-unchanged",
                "handover":"blocked","withdrawal":"not-proposed"}
    if state=="incomplete-cold-publication":
        return {"next":"resume-same-stage-request-in-closed-rescue-after-exact-review",
                "handover":"blocked","withdrawal":"blocked"}
    if state!="same-controller-idle":
        return {"next":"read-exact-existing-receipt-no-replay","handover":"blocked","withdrawal":"blocked"}
    if inc.get("current_ingress")!="verified":
        return {"next":"complete-approved-reboot-or-fix-current-ingress-without-bypass",
                "handover":"blocked","withdrawal":"blocked"}
    if owner=="v2":
        proposed="separate-return-v1-plan-first"
    elif console.get("state")=="exact-operator-entry-verified" and passive_enrollment=="verified":
        proposed="separate-exact-activate-v2-plan"
    elif runtime=="exact-runtime-verified":
        proposed="complete-separate-operator-authorization-or-restore-valid-passive-enrollment"
    else:
        proposed="matching-runtime-not-verified-no-automated-rebind"
    return {"next":proposed,"handover":"separate-assessed-exact-control-plan-only",
            "withdrawal":"not-proposed-for-managed-layout",
            "tool_rebind":"not-supported-by-this-transaction"}


def daily_cold_inputs(parts,index,kit_hash,stage,slot,now):
    """Physical prerequisites for the *first* managed cold transition; never open SQLite or authorize a release."""
    names=(("gfctl_onehost_startup_identity",parts["startup-enrollment"]),("gfctl_fixed_mirror",parts["mirror-worker"]))
    errors=(OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError,subprocess.SubprocessError)
    with captured_modules(names) as (e,m):
        try:
            box=HOOK_TRUST.parent/"inbox"/"startup-identity";raw=read(box/"initial.json",8192);initial=document(raw)
            key=public(read(HOOK_TRUST/"site",512),"gf3-hook-site","gf3-same-host-managed-hooks-site-v1")
            verify(raw,read(box/"initial.json.sig",2048),key,"gf3-hook-site",e.NS)
            need(initial.keys()=={"kind","scope","request","base","live","issued","expires","token","initial_sha256","already_present"}
                 and initial["kind"]==e.KIND and initial["scope"]==e.SCOPE and initial["initial_sha256"] is None
                 and initial["already_present"]==[None,None,None] and hexval(initial["request"],32) and initial["request"]!="0"*32
                 and type(initial["issued"]) is type(initial["expires"]) is int and 0<initial["issued"]<=now
                 and initial["expires"]==initial["issued"]+300 and type(initial["live"]) is dict and
                 initial["live"].keys()=={"boot","docker","scheduler"} and hexval(initial["live"]["boot"],64)
                 and hexval(initial["live"]["scheduler"],64),"original-site-volume-identity-required")
            # This is historical agreement on the disk/inodes, not reuse of an expired operation or normal-boot Docker.
            e.trusted(e.DATA.parent);d=e.DATA.lstat();db=(e.DATA/"SQLite.db").lstat()
            need(stat.S_ISDIR(d.st_mode) and not d.st_mode&0o022 and stat.S_ISREG(db.st_mode) and db.st_nlink==1
                 and db.st_dev==d.st_dev and db.st_size>=100 and db.st_uid in (0,d.st_uid) and not db.st_mode&0o7002
                 and not e.ACL.intersection(os.listxattr(e.DATA/"SQLite.db",follow_symlinks=False)),"unsafe-enrolled-data")
            local={"volume_inode":e.ids(d),"database_inode":e.ids(db),"volume_owner":[d.st_uid,d.st_gid],"database_owner":[db.st_uid,db.st_gid]}
            host=stage.site_facts();baseline=stage.stock()
            base={"kit":kit_hash,"source":index["source"],"machine":host["machine_sha256"],"firmware":host["firmware_sha256"],
                  "volume":"gf3-data","database":"SQLite.db","local":local,"stock":sha(canonical(baseline)),
                  "trusted_parent_inode":e.ids(e.START.parent.lstat()),"passive_generation":slot["generation"],"passive_slot":slot["slot_sha256"]}
            need(canonical(initial["base"])==canonical(base) and all(e.prefix(e.START,e.DATA,initial["token"])),
                 "original-startup-volume-identity-changed")
        except errors:
            raise Stop("verify-signed-startup-enrollment-before-first-cold") from None
        try:
            helper=parts["mirror-worker"];doc=m.enrollment("gf3-data",helper)
            need(not os.path.lexists(m.ROOT) and (doc["source_dev"],doc["source_ino"])==tuple(local["volume_inode"])
                 and doc["machine"]==base["machine"],"unexpected-new-commission-volume")
            m._exact(doc,helper)
        except errors:
            raise Stop("place-exact-private-mirror-in-rescue-before-first-cold") from None
        return {"state":"exact-precold-inputs-verified","normal_boot_mount_verified":False,"release_authorized":False}


def startup_dependencies():
    # A legitimate end-to-end admission is only defined inside the separately authorized exact native Deploy.
    # An idle preflight must not fabricate a request nor read the live SQLite / trust content to calculate readiness.
    present={name:os.path.lexists(STARTUP/name) for name in STARTUP_NAMES}
    present["root_volume_marker"]=os.path.lexists(STARTUP_VOLUME)
    return {"state":"requires-independent-startup-enrollment" if not all(present.values())
                    else "present-unverified-until-exact-native-deploy",
            "presence_only":present,"qualification_verified":False}


def inspect(request=None,*,now=time.time):
    need(not any(os.path.lexists(p) for p in MARKERS),"disposable-identity-refused")
    kit,manifest_sha,parts=captured_kit()
    need(read(SETUP,PARTS["setup"][2])==parts["setup"],"different-setup-bootstrap")
    with zipfile.ZipFile(io.BytesIO(parts["passive-package"])) as z:
        names=("live_wire","live_bundle","live_policy","live_slots")
        need(len(z.infolist())<=64 and all(z.namelist().count(n+".py")==1 and
             0<z.getinfo(n+".py").file_size<=65536 for n in names),"foreign-passive-inspectors")
        native=[(n,z.read(n+".py")) for n in names]
    native.extend((("manifest",parts["hooks-builder"]),("stage",parts["hooks-stage"])))
    with captured_modules(native) as (wire,bundle,policy,slots,hm,stage):
        meta,_=bundle.unpack(parts["passive-package"])
        need(meta["source_sha"]==kit["source"] and policy.V1_PROFILE==hm.PROFILE==PROFILE,
             "mixed-passive-source-or-profile")
        material=stage.material(parts["hooks-material"])
        need(material["source_commit"]==kit["source"] and material["source_tree"]==kit["tree"] and all(
             0<len(parts["hooks-"+r])==material["payload"][r]["bytes"]<=hm.MAX_BLOB and
             sha(parts["hooks-"+r])==material["payload"][r]["sha256"] for r in hm.PAYLOAD),
             "mixed-managed-hook-source")
        roles=passive_trust(wire);managed=hooks_trust(stage)
        def confirm_hooks():
            row=read(HOOK_TRUST/"publisher",512)
            stage.verify(parts["hooks-material"],read(INBOX/"hooks-manifest.json.sig",2048),row,"publisher")
            return "verified"
        native_hooks=status(confirm_hooks)
        h=policy.host_facts()  # fixed production discriminator, separate from installer fixtures
        timestamp=int(now())
        def enrolled():
            keys,_=wire.authorities()
            raw,_=wire.envelope(policy.ENROLLMENT,4096,keys["site"],"site")
            policy.identify_enrollment(raw,h,sha(parts["passive-package"]),kit["source"],timestamp)
            return "verified"
        enrol=status(enrolled)
        slot=as_state(lambda:checked_slot(wire,policy,slots,kit,parts,h,timestamp))
        stage_state="managed-publisher-proof-required"
        cold="not-proposed"
        first_daily={"state":"not-evaluated"}
        inc={"state":"blocked","reason":"managed-publisher-proof-required"}
        console={"state":"managed-publisher-proof-required"}
        if native_hooks=="verified":
            stage_state=status(lambda:checked_stage(stage,kit,parts,request))
            with captured_modules((("gfctl_inspected_control",parts["hooks-control"]),
                                  ("gfctl_inspected_operator",parts["operator-entry"]))) as (c,op):
                inc=as_state(lambda:checked_incumbent(stage,c,kit,parts))
                console=as_state(lambda:checked_console(op,slot,inc,kit,parts))
            if stage_state=="exact-signed-stage-found" and slot.get("state")=="exact-runtime-verified" and enrol=="verified" and (
                    inc.get("state") in {"known-untouched-v1","incomplete-cold-publication"}):
                if inc["state"]=="known-untouched-v1":
                    first_daily=as_state(lambda:daily_cold_inputs(parts,kit,manifest_sha,stage,slot,timestamp))
                # Incomplete recovery is still evaluated by the original native cold journal, not this new gate.
                with captured_modules((("gfctl_inspected_commission",parts["hooks-commission"]),)) as (cm,):
                    def cold_challenge():
                        d=cm.challenge(request,timestamp)
                        if inc["state"]=="known-untouched-v1":
                            need(first_daily["state"]=="exact-precold-inputs-verified",first_daily.get("reason","daily-prerequisites-missing"))
                        return {"state":"unsigned-native-cold-challenge","sha256":sha(stage.canonical(d)),
                                "request":request,"issued":d["issued"],"expires":d["expires"]}
                    cold=as_state(cold_challenge)
        need(h==policy.host_facts() and not any(os.path.lexists(p) for p in MARKERS),"host-or-scope-changed")
    sequence=steps(slot,inc,console,stage_state,enrol)
    if inc.get("state")=="known-untouched-v1" and first_daily.get("state")=="blocked":
        sequence["next"]=first_daily.get("reason","verify-daily-inputs-before-first-cold")
    return {**READ_ONLY,"result":"EXISTING_V1_READ_ONLY_PROPOSAL","source":kit["source"],"kit_sha256":manifest_sha,
            "passive":{"public_roles":roles,"enrollment":enrol,"runtime":slot,
                       "v1_restore_witness":"verify-separately-with-native-passive-plan"},
            "hooks":{"public_roles":managed,"publisher_signature":native_hooks,"stage":stage_state,"cold":cold,"installed":inc},
            "operator":console,"sequence":sequence,
            "daily_management":{"startup":startup_dependencies(),"first_cold_inputs":first_daily,
               "observation":"separate-signed-monitoring-reader-and-local-producer-required",
               "lifecycle_readonly_mirror":"separate-closed-rescue-mirror-place-before-first-cold-scheduler-approval",
               "rollback_storage":"exact-per-operation-witnesses-remain-separate",
               "first_deploy":"exact-native-prod2-ci-and-installed-tooling-compatibility-required"},
            "d04_d05":"not-in-scope",
            "end_to_end_qualification":"not-attested-by-this-read-only-proposal"}


def main():
    parser=argparse.ArgumentParser(description=__doc__,allow_abbrev=False);subs=parser.add_subparsers(dest="action",required=True)
    p=subs.add_parser("inspect",allow_abbrev=False);p.add_argument("--stage-request")
    for verb in ("passive-plan","passive-place","stage","cold-challenge","cold-publish","cold-status",
                 "operator-plan","operator-place"):
        x=subs.add_parser(verb,allow_abbrev=False)
        if not verb.startswith("operator-"): x.add_argument("--request",required=True)
        if verb in ("passive-plan","passive-place"): x.add_argument("--expires",type=int,required=verb=="passive-place")
        if verb in ("passive-place","stage","cold-publish","operator-place"): x.add_argument("--confirm",required=True)
    for verb in ("ssh-menu","ssh-v1","ssh-enable","ssh-disable"):subs.add_parser(verb,allow_abbrev=False)
    for verb in ("startup-enroll-plan","startup-enroll"):
        x=subs.add_parser(verb,allow_abbrev=False);x.add_argument("--request",required=True)
        if verb=="startup-enroll":x.add_argument("--confirm",required=True)
    for verb in ("mirror-plan","mirror-place","mirror-withdraw-plan","mirror-withdraw"):
        x=subs.add_parser(verb,allow_abbrev=False);x.add_argument("--request",required=True)
        if verb in ("mirror-place","mirror-withdraw"):x.add_argument("--confirm",required=True)
    for verb in ("self-status","self-update-plan","self-update","self-rollback-plan","self-rollback",
                 "managed-self-status","managed-self-update-plan","managed-self-update","managed-self-rollback-plan","managed-self-rollback"):
        x=subs.add_parser(verb,allow_abbrev=False);x.add_argument("--request",required=not verb.endswith("self-status"))
        if not verb.startswith("managed-") and not verb.endswith("self-status"): x.add_argument("--expires",type=int,required=not verb.endswith("-plan"))
        if verb.endswith(("self-update","self-rollback")):x.add_argument("--confirm",required=True)
    a=parser.parse_args()
    try:
        need(sys.platform=="linux" and os.getuid()==os.geteuid()==0 and Path(__file__)==SETUP and
             sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode,"trusted-root-preflight-required")
        request=getattr(a,"stage_request",None) if a.action=="inspect" else getattr(a,"request",None)
        need(request is None or (hexval(request,32) and request!="0"*32),"exact-stage-request-required")
        need(not hasattr(a,"confirm") or hexval(a.confirm,64),"exact-confirmation-required")
        if a.action=="inspect":
            row=inspect(request)
        else:
            need(not any(os.path.lexists(p) for p in MARKERS),"disposable-identity-refused")
            index,subject,parts=captured_kit()
            need(read(SETUP,PARTS["setup"][2])==parts["setup"],"different-setup-bootstrap")
            if a.action.startswith("ssh-"):
                with captured_modules((("ssh_entry",parts["operator-installer"]),)) as (s,):
                    return s.ssh_entry(sys.modules[__name__],a.action,parts)
            if a.action.startswith(("self-","managed-self-")):
                current=captured_kit(INBOX.parent/"tool-previous")
                need(sha(canonical({r:sha(parts[r]) for r in TOOL_PINS}))==TOOL_TX and current[2]["setup"]==parts["setup"] and current[2]["transactions"]==parts["transactions"],
                     "setup-update-is-not-a-compatible-tool-update")
                trusted_dir(TOOL_HOME);ptr=TOOL_HOME/"current";st=ptr.lstat();gen=os.readlink(ptr)
                need(stat.S_ISLNK(st.st_mode) and st.st_uid==st.st_gid==0 and re.fullmatch("gen-[0-9a-f]{64}",gen),"untrusted-tool-generation")
                slot=document(read(TOOL_HOME/gen/"state.json",4096)).get("slot")
                need(hexval(slot,64),"tool-missing-selected-subject")
                installed=read(TOOL_HOME/("slot-"+slot)/"bundle.pyz",20<<20)
                need(sha(installed)==slot and installed in (parts["passive-package"],current[2]["passive-package"]),
                     "neither-signed-kit-is-currently-installed")
                with captured_modules((("gfctl_setup_transactions",parts["transactions"]),)) as (tx,):
                    row=tx.tool_phase(sys.modules[__name__],a,current,(index,subject,parts))
            else:
                with captured_modules((("gfctl_setup_transactions",parts["transactions"]),)) as (tx,):
                    row=tx.perform(sys.modules[__name__],a,subject)
        rc=0
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError,zipfile.BadZipFile,subprocess.SubprocessError) as fault:
        reason=reason_of(fault)
        row=({**READ_ONLY,"result":"EXISTING_V1_PREFLIGHT_BLOCKED","reason":reason} if a.action=="inspect"
             else {"result":"EXISTING_V1_PHASE_NOT_CONFIRMED","phase":a.action,"reason":reason,
                   "activation_authorized":False,"receipt_required_before_retry":True,
                   "may_restore_previously_recorded_normal_target_manually":False})
        rc=3
    sys.stdout.buffer.write(canonical(row))
    return rc


if __name__=="__main__":
    raise SystemExit(main())
