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


def rescue():
    # A rescue isolation request in a running normal boot is insufficient: old processes may survive isolate.
    # An isolated target on this boot alone is also insufficient: an interrupted disk publication must remain closed.
    target=Path(BOOT_TARGET)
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
    if not os.path.lexists(path):
        try:
            fd=os.open(path,os.O_NOFOLLOW|os.O_EXCL|os.O_CREAT|os.O_WRONLY|os.O_CLOEXEC,0o600)
        except FileExistsError:pass
        else:
            os.fsync(fd);os.close(fd);s.syncdir(path.parent)


def load_reviewed_control(raw,origin):
    c=ModuleType("commissioned_onehost_stock_control")
    c.__file__=str(origin);exec(compile(raw,c.__file__,"exec"),c.__dict__)
    return c


def material(request,issued):
    host=s.site_facts();rescue()
    t=s.status(request);s.need(t.get("result")==s.STAGED,"no-signed-staged-material");d=s.STAGING/("request-"+request)
    m=s.material(s.read(d/"manifest.json",8192))
    names={role:d/name for role,(name,pin) in s.PAYLOAD.items()}
    code={k:s.read(p,s.MAX_SOURCE) for k,p in names.items()}
    s.need(all(s.sha(v)==m["payload"][k]["sha256"] for k,v in code.items()) and t["source"]==m["source_commit"]
           and t["machine_sha256"]==host["machine_sha256"],"staged-identity-differs")
    # The exact Control bytes are already verified against the staged publisher/site signatures. No stage grant is used.
    c=load_reviewed_control(code["control"],names["control"])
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
    a=ALIAS.is_symlink()
    s.need((a and ALIAS.resolve(strict=True)==s.LEGACY["menu"].resolve(strict=True)) or
           (not a and slot(ALIAS) in (source_menu,c.MENU_WRAPPER)), "unknown-alternate-v1-command")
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
    intent={"kind":"gf3-one-host-publication-intent/1","request":request,"review":review_id,"menu_sha256":menu_hash}
    hold=slot(ctl.incomplete)
    state_raw=slot(ctl.state)
    s.need((hold is None and state_raw is None and slot(ctl.policy) is None and saved is None
            and slot(s.LEGACY["control"]) is None and live_menu==source_menu
            and not os.path.lexists(ctl.state.parent/"gfctl-operator-publication.json")) or
           (hold==s.canonical(intent) and state_raw in (None,s.canonical(require_state))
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


def apply(request,confirm,*,clock=time.time,checkpoint=lambda phase:None):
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
        write_slot(ctl.incomplete,s.canonical(intent),0o600,None)
        checkpoint("hold")
        write_slot(ctl.original_menu,original,0o600,None)
        write_slot(s.LEGACY["menu"],c.MENU_WRAPPER,0o755,original)
        if not is_alias:write_slot(ALIAS,c.MENU_WRAPPER,0o755,original)
        checkpoint("menu")
        for role in ("control","engine","prepare"):
            dest=s.LEGACY[role];prior=slot(dest)
            s.need(prior==code[role] or (prior is None if s.PAYLOAD[role][1] is None else
                   prior is not None and s.sha(prior)==s.PAYLOAD[role][1]),"stock-writer-changed-before-publication")
            write_slot(dest,code[role],0o644,prior)
        ensure_lock(ctl.entry)
        write_slot(ctl.policy,s.canonical(review),0o600,None)
        write_slot(ctl.state,s.canonical(initial),0o600,None)
        for name,value in (("gfctl-operator-enrollment.json",raw),("gfctl-operator-enrollment.json.sig",sig),
                            ("gfctl-operator-publication.json",s.canonical({"kind":"gf3-one-host-publication/1",
                             "cold_sha256":s.sha(raw),"publishing_boot":d["publishing_boot"],"request":request}))):
            dest=ctl.state.parent/name;prior=slot(dest)
            if prior is not None and prior!=value:
                # A partially published older boot/expired approval may be resealed only for the SAME immutable request.
                old=slot(ctl.state.parent/"gfctl-operator-enrollment.json")
                e=s.decode(old) if old else {}
                s.need(all(e.get(k)==d[k] for k in ("kind","scope","review","menu_sha256","request")),
                       "incomplete-enrollment-belongs-to-another-operation")
            write_slot(dest,value,0o600,prior)
        checkpoint("bound")
        stable();rescue()
        s.need(slot(ctl.incomplete)==s.canonical(intent) and s.sha(slot(ctl.state))==s.sha(s.canonical(initial))
           and all(slot(s.LEGACY[k])==v for k,v in code.items()) and slot(ctl.original_menu)==original
           and slot(s.LEGACY["menu"])==c.MENU_WRAPPER and (is_alias or slot(ALIAS)==c.MENU_WRAPPER)
           and c.scheduler_inventory(rescue=True)==d["scheduler_sha256"] and ctl.boot_id()==d["publishing_boot"]
           and d["issued"]<=int(clock())<d["expires"],"publication-readback-no-longer-stable")
        ctl.incomplete.unlink();s.syncdir(ctl.incomplete.parent)
    return {"result":"ONE_HOST_HOOKS_PUBLISHED_COLD_BOOT_REQUIRED","owner":"v1","generation":0,"request":request,
            "source":review["source"],"activation_authorized":False,"service_start":False}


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
