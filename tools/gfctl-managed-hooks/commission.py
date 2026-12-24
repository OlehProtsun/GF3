#!/usr/bin/env python3
"""Commission the staged *single-host* operator hooks in an attended, persistently closed rescue boot.

Fixed paths only. No service starts/stops, SSH changes, deploys or reboot. A stage-only signature is not
installation permission. The local site must independently approve this exact layout and scheduler review.
"""
import argparse
import ctypes
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import time
from types import ModuleType
import stage as s

ALIAS=Path("/usr/local/bin/gfctl")
REVIEW=Path("/etc/gfctl/same-host-release-review.json")
SYSTEMCTL="/usr/bin/systemctl"
BOOT_TARGET="/etc/systemd/system/default.target"
INACTIVE=("ssh.service","ssh.socket","sshd.service","systemd-user-sessions.service",
          "cron.service","atd.service","gf3-guard.timer","gfctl-offsite-backup.timer",
          "docker.socket","docker.service","containerd.service","multi-user.target","graphical.target")
SCOPE="full-v1-entry;interactive-operators-only;no-deferred-writers"
STOCK_COLD_KIND="gf3-same-host-cold-commission/3"
STOCK_SCHEDULER_PROFILE="gf3-same-host-scheduler/3"


def require_stock_scheduler_profile(c):
    # The standalone publisher may be handed a previously signed, older stage. Never issue or
    # acknowledge a grant using the old scanner, even on a rescue boot without transient scopes.
    s.need(getattr(c,"COLD_KIND",None)==STOCK_COLD_KIND and getattr(c,"SCHEDULER_PROFILE",None)==STOCK_SCHEDULER_PROFILE
           and callable(getattr(c,"scheduler_profile_digest",None)),
           "staged-control-lacks-current-scheduler-profile")


def rescue():
    # A rescue isolation request in a running normal boot is insufficient: old processes may survive isolate.
    # An isolated target on this boot alone is also insufficient: an interrupted disk publication must remain closed.
    target=Path(BOOT_TARGET)
    s.safe_dir(target.parent)
    s.need(target.is_symlink() and target.resolve(strict=True) in
           {Path("/usr/lib/systemd/system/rescue.target"),Path("/usr/lib/systemd/system/emergency.target")},
           "persistently-closed-rescue-default-required")
    s.need(Path("/proc/1/exe").resolve(strict=True)==Path("/usr/lib/systemd/systemd") and
           not os.environ.get("SSH_CONNECTION") and not os.environ.get("SSH_TTY"),"local-system-console-required")
    # The persistent default must govern the next boot; do not allow an override to make a partial install boot normal.
    cmdline=Path("/proc/cmdline").read_text("ascii").split()
    overrides=[v for v in cmdline if v.startswith("systemd.unit=")]
    s.need(len(overrides)==1 and overrides[0] in ("systemd.unit=rescue.target","systemd.unit=emergency.target") and not any(v in {"1","2","3","4","5","s","S","single"} for v in cmdline),
           "unrecognized-boot-target-override")
    def query(*args):
        r=subprocess.run((SYSTEMCTL,"--system","--plain","--no-pager",*args),stdin=subprocess.DEVNULL,
                  stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,cwd="/",env=s.ENV,timeout=8)
        return r.returncode,r.stdout.strip()
    s.need(any(query("is-active",x)==(0,b"active") for x in ("rescue.target","emergency.target")) and
           all(query("show","-p","ActiveState","--value",x)==(0,b"inactive") for x in INACTIVE),
           "other-operator-or-scheduler-ingress-is-open")
    # Only the local rescue console, not an already admitted remote login or user manager.
    sessions=Path("/run/systemd/sessions")
    s.need(not os.path.lexists(sessions) or (sessions.is_dir() and not sessions.is_symlink() and not any(sessions.iterdir())),
           "user-session-present-or-unobservable")
    s.need(os.isatty(0) and re.fullmatch(r"/dev/(?:console|tty[0-9]+|ttyS[0-9]+|hvc[0-9]+|ttyAMA[0-9]+)",os.ttyname(0)),
           "local-rescue-console-required")


def slot(path, limit=s.MAX_SOURCE):
    return s.read(path,limit) if os.path.lexists(path) else None


def write_slot(path, body, mode, old):
    """Fixed root-owned inode only; no shell, traversal, symlink or partial published file."""
    s.safe_dir(path.parent)
    if os.path.lexists(path):
        present=s.read(path,max(len(body),s.MAX_SOURCE))
        if present==body and stat.S_IMODE(path.lstat().st_mode)==mode:return
        s.need(old is not None and present==old,"publication-slot-no-longer-matches")
    else:
        s.need(old is None,"publication-predecessor-disappeared")
    fd,name=tempfile.mkstemp(prefix=".gfctl-onehost-",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(body);f.flush();os.fchmod(f.fileno(),mode);os.fsync(f.fileno())
        if old is None:
            # Do not replace an existing unauthorized input when claiming an absent slot.
            libc=ctypes.CDLL(None,use_errno=True)
            rename=libc.renameat2
            rename.argtypes=(ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint)
            rename.restype=ctypes.c_int
            if rename(-100,os.fsencode(name),-100,os.fsencode(path),1)!=0:
                err=ctypes.get_errno();raise OSError(err,os.strerror(err))
        else:
            s.need(slot(path)==old,"publication-predecessor-drifted-before-rename");os.replace(name,path)
        s.syncdir(path.parent)
        s.need(s.read(path,max(len(body),1))==body and stat.S_IMODE(path.stat().st_mode)==mode,"publication-readback-differs")
    finally:
        if os.path.lexists(name):os.unlink(name)


def ensure_lock(path):
    s.safe_dir(path.parent,sticky=True)
    if not os.path.lexists(path):
        try:
            fd=os.open(path,os.O_NOFOLLOW|os.O_EXCL|os.O_CREAT|os.O_WRONLY|os.O_CLOEXEC,0o600)
        except FileExistsError:pass
        else:
            os.fsync(fd);os.close(fd);s.syncdir(path.parent,sticky=True)


def load_reviewed_control(raw,origin):
    c=ModuleType("commissioned_onehost_stock_control")
    c.__file__=str(origin);exec(compile(raw,c.__file__,"exec"),c.__dict__)
    return c


BINDINGS=("gfctl-operator-enrollment.json","gfctl-operator-enrollment.json.sig","gfctl-operator-publication.json")


def bound_files(raw,sig):
    d=s.decode(raw)
    return (raw,sig,s.canonical({"kind":"gf3-one-host-publication/1","cold_sha256":s.sha(raw),
                                 "publishing_boot":d["publishing_boot"],"request":d["request"]}))


def pending(c,ctl,intent):
    """Only acknowledge predecessor bytes from a *signed* grant saved BEFORE the first write.
    Up to three existing binding files may reflect an interrupted renewal on a later cold boot.
    Never classify an old signature/receipt by looking at an already-overwritten enrollment.
    """
    header=slot(ctl.incomplete,16384)
    retained=[];known=[]
    if header is not None:
        s.need(stat.S_IMODE(ctl.incomplete.lstat().st_mode)==0o600,"unsafe-incomplete-publication-mode")
        row=s.decode(header)
        s.need(row.keys()==intent.keys()|{"grants"} and all(row[k]==v for k,v in intent.items()) and
               type(row["grants"]) is list and 1<=len(row["grants"])<=4,"unknown-incomplete-publication")
        for grant in row["grants"]:
            s.need(type(grant) is dict and grant.keys()=={"cold","signature"} and type(grant["cold"]) is dict and
                   type(grant["signature"]) is str and grant["signature"].isascii(),"unknown-prior-cold-grant")
            d=grant["cold"];sig=grant["signature"].encode("ascii");raw=s.canonical(d)
            fixed={"kind":c.COLD_KIND,"scope":c.COLD_SCOPE,"request":intent["request"],"review":intent["review"],
                   "menu_sha256":intent["menu_sha256"]}
            s.need(d.keys()==fixed.keys()|{"issued","expires","publishing_boot","scheduler_sha256"}
                   and all(d[k]==v for k,v in fixed.items()) and s.pattern(s.UUID,d["publishing_boot"])
                   and s.pattern(s.HEX64,d["scheduler_sha256"]) and type(d["issued"]) is type(d["expires"]) is int
                   and d["issued"]>0 and d["expires"]==d["issued"]+300 and 1<=len(sig)<=2048,"unknown-prior-cold-grant")
            c.verify_cold_signature(raw,sig,c.COLD_KEY,uid=0)
            known.append((grant,bound_files(raw,sig)))
    before=tuple(slot(ctl.state.parent/name,8192) for name in BINDINGS)
    for position,value in enumerate(before):
        if value is not None:
            s.need(stat.S_IMODE((ctl.state.parent/BINDINGS[position]).lstat().st_mode)==0o600,
                   "unsafe-prior-publication-mode")
            grant=next((g for g,files in known if value==files[position]),None)
            s.need(grant is not None,"unknown-prior-publication-keep-rescue")
            if grant not in retained:retained.append(grant)
    return header,retained,before


def material(request,issued):
    host=s.site_facts();rescue()
    t=s.status(request);s.need(t.get("result")==s.STAGED,"no-signed-staged-material");d=s.STAGING/("request-"+request)
    m=s.material(s.read(d/"manifest.json",8192))
    approved_stage=s.decode(s.read(d/"approval.json",8192))
    s.need(approved_stage["firmware_sha256"]==host["firmware_sha256"],"foreign-staged-firmware")
    names={role:d/name for role,(name,pin) in s.PAYLOAD.items()}
    code={k:s.read(p,s.MAX_SOURCE) for k,p in names.items()}
    s.need(all(s.sha(v)==m["payload"][k]["sha256"] for k,v in code.items()) and t["source"]==m["source_commit"]
           and t["machine_sha256"]==host["machine_sha256"],"staged-identity-differs")
    # The exact Control bytes are already verified against the staged publisher/site signatures. No stage grant is used.
    c=load_reviewed_control(code["control"],names["control"]);require_stock_scheduler_profile(c)
    ctl=c.Control()
    original=s.decode(s.read(d/"review.json",8192))
    menu_hash=original["sha256"]["menu"]
    s.need(menu_hash in s.MENU and menu_hash in c.MENU_PINS,"unsupported-incumbent-menu")
    live_menu=s.read(s.LEGACY["menu"],s.MAX_SOURCE)
    saved=slot(ctl.original_menu)
    if saved is not None:
        s.need(s.sha(saved)==menu_hash and stat.S_IMODE(ctl.original_menu.lstat().st_mode)==0o600,
               "original-menu-custody-differs")
    source_menu=saved if live_menu==c.MENU_WRAPPER else live_menu
    s.need(source_menu is not None and s.sha(source_menu)==menu_hash and (saved is None or saved==source_menu),
           "unknown-live-menu-or-lost-original")
    a=c.checked_alias(ALIAS,s.LEGACY["menu"],0,(source_menu,c.MENU_WRAPPER))
    for role,(_,pin) in s.PRESERVED.items():
        s.need(s.sha(s.read(s.LEGACY[role],s.MAX_SOURCE))==pin,"protected-incumbent-component-changed")
    for role,(name,pin) in s.PAYLOAD.items():
        raw=slot(s.LEGACY[role])
        s.need(raw==code[role] or (raw is None if pin is None else raw is not None and s.sha(raw)==pin),
               "unknown-installed-stock-writer")
    s.need(not os.path.lexists(ctl.state.parent/"maintenance-active.json"),"stock-maintenance-not-idle")
    review={**original,"sha256":{**original["sha256"],"menu":s.sha(c.MENU_WRAPPER)}}
    review_id=c.digest(review)
    require_state={"kind":c.SCHEMA,"review":review_id,"owner":"v1","generation":0,"active":None,"requests":{}}
    intent={"kind":"gf3-one-host-publication-intent/2","request":request,"review":review_id,"menu_sha256":menu_hash}
    hold,_,_=pending(c,ctl,intent)
    s.need(not os.path.lexists(ctl.menu_journal) and (hold is not None or not os.path.lexists(ctl.entry)),
           "unclaimed-operator-state-keep-rescue")
    state_raw=slot(ctl.state)
    s.need((hold is None and state_raw is None and slot(ctl.policy) is None and saved is None
            and slot(s.LEGACY["control"]) is None and live_menu==source_menu
            and not os.path.lexists(ctl.state.parent/"gfctl-operator-publication.json")) or
           (hold is not None and state_raw in (None,s.canonical(require_state))
            and slot(ctl.policy) in (None,s.canonical(review))),"unknown-or-already-commissioned-operator")
    s.need(type(issued) is int and issued>0,"invalid-authorization-time")
    cold={"kind":c.COLD_KIND,"scope":c.COLD_SCOPE,"review":review_id,"menu_sha256":menu_hash,
          "scheduler_sha256":c.scheduler_inventory(rescue=True),"publishing_boot":ctl.boot_id(),
          "request":request,"issued":issued,"expires":issued+300}
    s.need(s.sha(("gf3-managed-hook-commissioning-boot-v1:"+cold["publishing_boot"]).encode())==host["boot_sha256"],
           "commissioning-boot-changed")
    return c,ctl,code,source_menu,a,review,require_state,intent,cold


def challenge(request,issued):
    return material(request,issued)[-1]


def apply(request,confirm,*,clock=time.time,checkpoint=lambda phase:None,first_publication_precondition=None):
    # The same site key used for marker enrollment signs a *different scope and namespace* permitting publication.
    raw=s.read(s.INBOX/"operator-cold.json",8192);sig=s.read(s.INBOX/"operator-cold.json.sig",2048)
    d=s.decode(raw);s.need(s.pattern(s.HEX64,confirm) and s.sha(raw)==confirm and d.get("request")==request
        and type(d.get("issued")) is int and type(d.get("expires")) is int and d["issued"]<=int(clock())<d["expires"],
        "explicit-fresh-cold-publication-confirmation-required")
    c,ctl,code,original,is_alias,review,initial,intent,cold=material(request,d["issued"])
    s.need(cold==d and s.canonical(cold)==raw,"exact-host-and-scheduler-review-required")
    c.verify_cold_signature(raw,sig,c.COLD_KEY,uid=0)
    # In rescue a tmpfs legacy deploy lock may not yet exist. Create only its documented lock inode, under exact consent.
    for p in s.LOCKS:ensure_lock(p)
    with s.both_stock_locks() as stable:
        c,ctl,code,original,is_alias,review,initial,intent,latest=material(request,d["issued"])
        s.need(latest==cold and int(clock())<d["expires"],"boot-or-pending-queue-changed")
        c.verify_cold_signature(raw,sig,c.COLD_KEY,uid=0)
        stable()
        if first_publication_precondition is not None and not os.path.lexists(ctl.incomplete):
            first_publication_precondition()  # additional unified daily-kit refusal only, never a granting path
            stable()
            s.need(int(clock())<d["expires"],"cold-grant-expired-during-first-publication-check")
        _publish_hooks_locked(c,ctl,code,original,is_alias,review,initial,intent,d,raw,sig,stable,clock,checkpoint,
                              legacy=s.LEGACY,alias=ALIAS)
    return {"result":"ONE_HOST_HOOKS_PUBLISHED_COLD_BOOT_REQUIRED","owner":"v1","generation":0,"request":request,
            "source":review["source"],"activation_authorized":False,"service_start":False}


def _publish_hooks_locked(c,ctl,code,original,is_alias,review,initial,intent,d,raw,sig,stable,clock,checkpoint,
                          *,legacy,alias):
    """Commit previously authenticated material while admitted locks are held. No authority is created here.
    The public publisher fixes all paths, signatures, rescue checks, stock pins and clocks before this call.
    """
    previous,grants,before=pending(c,ctl,intent)
    grant={"cold":d,"signature":sig.decode("ascii")}
    if grant not in grants:grants.append(grant)
    seal=s.canonical({**intent,"grants":grants})
    write_slot(ctl.incomplete,seal,0o600,previous)
    checkpoint("hold")
    write_slot(ctl.original_menu,original,0o600,None)
    write_slot(legacy["menu"],c.MENU_WRAPPER,0o755,original)
    if not is_alias:write_slot(alias,c.MENU_WRAPPER,0o755,original)
    checkpoint("menu")
    for role in ("control","engine","prepare"):
        dest=legacy[role];prior=slot(dest)
        s.need(prior==code[role] or (prior is None if s.PAYLOAD[role][1] is None else
               prior is not None and s.sha(prior)==s.PAYLOAD[role][1]),"stock-writer-changed-before-publication")
        write_slot(dest,code[role],0o644,prior)
    ensure_lock(ctl.entry)
    write_slot(ctl.policy,s.canonical(review),0o600,None)
    write_slot(ctl.state,s.canonical(initial),0o600,None)
    for name,value,prior,phase in zip(BINDINGS,bound_files(raw,sig),before,("cold-record","cold-signature","publication-receipt")):
        dest=ctl.state.parent/name
        s.need(slot(dest)==prior,"cold-publication-slot-changed-keep-rescue")
        write_slot(dest,value,0o600,prior)
        checkpoint(phase)
    checkpoint("bound")
    stable();rescue()
    s.need(slot(ctl.incomplete)==seal and all(slot(ctl.state.parent/n)==v for n,v in zip(BINDINGS,bound_files(raw,sig))) and s.sha(slot(ctl.state))==s.sha(s.canonical(initial))
       and all(slot(legacy[k])==v for k,v in code.items()) and slot(ctl.original_menu)==original
       and slot(legacy["menu"])==c.MENU_WRAPPER and c.checked_alias(alias,legacy["menu"],0,(c.MENU_WRAPPER,))==is_alias
       and c.scheduler_inventory(rescue=True)==d["scheduler_sha256"] and ctl.boot_id()==d["publishing_boot"]
       and d["issued"]<=int(clock())<d["expires"],"publication-readback-no-longer-stable")
    ctl.incomplete.unlink();s.syncdir(ctl.incomplete.parent)

def cold_status(request):
    """Read-only crash disposition from the physical slots, not from a last-line/exit code.

    This does NOT change the target, reboot, grant activation, or replay a write. A completed
    publication from a previous rescue boot can be acknowledged even after its consent expired.
    No uncompleted/expired consent can be used to finish publication.
    """
    s.need(s.pattern(s.HEX32,request) and request!="0"*32,"exact-stage-request-required")
    rescue()
    host=s.site_facts()
    record=s.status(request);d=s.STAGING/("request-"+request)
    s.need(record.get("result")==s.STAGED and record["machine_sha256"]==host["machine_sha256"],
           "no-local-signed-staged-material")
    op=s.decode(s.read(d/"approval.json",8192))
    s.need(op["firmware_sha256"]==host["firmware_sha256"],"foreign-staged-firmware")
    m=s.material(s.read(d/"manifest.json",8192));original=s.decode(s.read(d/"review.json",8192))
    s.need(m["source_commit"]==original["source"]==record["source"],"staged-identity-differs")
    code={r:s.read(d/n,s.MAX_SOURCE) for r,(n,_) in s.PAYLOAD.items()}
    s.need(all(s.sha(v)==m["payload"][r]["sha256"] for r,v in code.items()),"staged-identity-differs")
    c=load_reviewed_control(code["control"],d/s.PAYLOAD["control"][0]);require_stock_scheduler_profile(c)
    ctl=c.Control()
    enroll=ctl.state.parent/"gfctl-operator-enrollment.json"
    pub=ctl.state.parent/"gfctl-operator-publication.json"
    def observed():
        s.need(not os.path.lexists(ctl.incomplete),"incomplete-cold-publication-keep-rescue")
        ctl.maintenance_idle()
        for role,(_,pin) in s.PRESERVED.items():
            s.need(s.sha(s.read(s.LEGACY[role],s.MAX_SOURCE))==pin,"protected-incumbent-component-changed")
        if not any(os.path.lexists(p) for p in (pub,enroll,enroll.with_suffix(".json.sig"),ctl.state,ctl.policy,
                                                 ctl.original_menu,ctl.menu_journal,ctl.entry,s.LEGACY["control"])):
            before=s.stock()
            old=s.read(s.LEGACY["menu"],s.MAX_SOURCE)
            c.checked_alias(ALIAS,s.LEGACY["menu"],0,(old,))
            s.need(s.sha(s.canonical(before))==op["legacy_sha256"] and before["menu"] in c.MENU_PINS,
                   "stock-predecessor-changed")
            return "COLD_STOCK_V1_UNTOUCHED"
        review,files=ctl.reviewed_tools()
        old=c.sealed_read(ctl.original_menu,ctl.uid,256<<10,private=True)
        changed={**original,"sha256":{**original["sha256"],"menu":s.sha(c.MENU_WRAPPER)}}
        s.need(c.sealed_read(ctl.policy,ctl.uid,8192,private=True)==s.canonical(changed)
               and c.digest(changed)==review and s.sha(old)==original["sha256"]["menu"] in c.MENU_PINS
               and files["menu"]==c.MENU_WRAPPER and all(files[r]==v for r,v in code.items()),
               "complete-published-layout-not-observed")
        c.checked_alias(ALIAS,s.LEGACY["menu"],0,(c.MENU_WRAPPER,))
        ctl.menu_idle()
        s.need(ctl.load()=={"kind":c.SCHEMA,"review":review,"owner":"v1","generation":0,
                            "active":None,"requests":{}} and not os.path.lexists(ctl.menu_journal),
               "cold-disposition-only-before-first-handover")
        cold=c.sealed_read(enroll,ctl.uid,8192,private=True)
        sig=c.sealed_read(enroll.with_suffix(".json.sig"),ctl.uid,2048,private=True)
        proof=s.decode(cold)
        c.verify_cold_signature(cold,sig,c.COLD_KEY,uid=ctl.uid)
        fixed={"kind":c.COLD_KIND,"scope":c.COLD_SCOPE,"review":review,"menu_sha256":s.sha(old),
               "request":request,"scheduler_sha256":c.scheduler_inventory(rescue=True)}
        s.need(proof.keys()==fixed.keys()|{"issued","expires","publishing_boot"} and
               all(proof[k]==v for k,v in fixed.items()) and type(proof["issued"]) is type(proof["expires"]) is int
               and proof["issued"]>0 and proof["expires"]==proof["issued"]+300 and s.pattern(s.UUID,proof["publishing_boot"])
               and proof["publishing_boot"]!="00000000-0000-0000-0000-000000000000" and
               c.sealed_read(pub,ctl.uid,1024,private=True)==s.canonical({"kind":"gf3-one-host-publication/1",
               "request":request,"publishing_boot":proof["publishing_boot"],"cold_sha256":s.sha(cold)}),
               "missing-exact-completed-publication-receipt")
        return "COLD_PUBLICATION_COMPLETE_V1_ONLY"
    outcome=observed()
    rescue()
    s.need(s.site_facts()==host and s.status(request)==record and observed()==outcome,
           "cold-disposition-changed-keep-rescue")
    return {"result":outcome,"source":record["source"],"request":request,"owner":"v1","writes":False,
            "may_restore_previously_recorded_normal_target_manually":True,
            "partial_publication":False,"reboot_performed":False,"activation_authorized":False}


def main():
    parser=argparse.ArgumentParser(description=__doc__,allow_abbrev=False);subs=parser.add_subparsers(dest="action",required=True)
    ch=subs.add_parser("challenge",allow_abbrev=False);ch.add_argument("--request",required=True);ch.add_argument("--issued",type=int,required=True)
    ap=subs.add_parser("publish",allow_abbrev=False);ap.add_argument("--request",required=True);ap.add_argument("--confirm",required=True)
    a=parser.parse_args()
    try:
        row=challenge(a.request,a.issued) if a.action=="challenge" else apply(a.request,a.confirm)
        print(s.canonical(row).decode("ascii"),end="");return 0
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError,subprocess.SubprocessError) as fault:
        reason=str(fault) if isinstance(fault,s.Refused) and re.fullmatch(r"[a-z0-9-]{1,90}",str(fault)) else "commissioning-unavailable-or-unsafe"
        print(s.canonical({"result":"ONE_HOST_COMMISSIONING_REFUSED","reason":reason,"activation_authorized":False}).decode("ascii"),end="")
        return 3


if __name__=="__main__":
    raise SystemExit(main())
