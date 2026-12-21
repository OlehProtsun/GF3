"""Atomic tool-only slots. No systemd, Docker, GF3 files, SSH or DB mutations."""
import os
from pathlib import Path
import re
import stat
import tempfile
import uuid

from payload import compact,decode,need,sha,unpack

HEX=r"[a-f0-9]{64}"
GEN=r"gen-[a-f0-9]{64}"


def fsync_dir(d):
    fd=os.open(d,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:os.fsync(fd)
    finally:os.close(fd)


def trusted(d,*,directory=False):
    for p in (d,*d.parents):
        s=p.lstat()
        need(s.st_uid==0 and not s.st_mode&0o022 and
             (stat.S_ISDIR(s.st_mode) if directory or p!=d else stat.S_ISREG(s.st_mode) and s.st_nlink==1),
             "unexpected owner, mode or link at placement")


def write(path,b,mode=0o444):
    fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"wb") as file:
        file.write(b);file.flush();os.fchmod(file.fileno(),mode);os.fsync(file.fileno())


def current(home):
    try: trusted(home,directory=True)
    except FileNotFoundError:
        trusted(home.parent,directory=True);return (None,None)
    with os.scandir(home) as entries:
        for i,e in enumerate(entries):
            need(i<180 and re.fullmatch(r"current|gen-[0-9a-f]{64}|slot-[0-9a-f]{64}|\.stage-[A-Za-z0-9_-]+|\.switch-[0-9a-f]{32}",e.name),
                 "unknown placement or too many retained stages")
    ptr=home/"current"
    try: s=ptr.lstat()
    except FileNotFoundError:return (None,None)
    need(stat.S_ISLNK(s.st_mode) and s.st_uid==0,"invalid placement pointer")
    gen=os.readlink(ptr)
    need(re.fullmatch(GEN,gen),"invalid active generation")
    d=home/gen
    trusted(d,directory=True)
    f=d/"state.json";trusted(f)
    need(f.stat().st_size<=4096,"unexpected placement state")
    state=decode(f.read_bytes())
    need(set(state)=={"format","receipt","slot","previous","machine","source","action","v1_snapshot"}
         and state["format"]==1 and gen=="gen-"+state["receipt"] and re.fullmatch(HEX,state["machine"])
         and state["action"] in {"place","tool-rollback","uninstall"} and re.fullmatch(r"[a-f0-9]{40}",state["source"])
         and all(x is None or re.fullmatch(HEX,x) for x in (state["slot"],state["previous"])),
         "invalid immutable tool generation")
    return gen,state


def verify_tree(directory,files):
    trusted(directory,directory=True)
    actual=set();expect_dirs={p.as_posix() for n in files for p in Path(n).parents if p!=Path(".")}
    for d,subs,names in os.walk(directory,followlinks=False):
        for sub in subs:
            p=Path(d)/sub;trusted(p,directory=True)
            need(p.relative_to(directory).as_posix() in expect_dirs,"unexpected directory in tool slot")
        for name in names:
            p=Path(d)/name;key=p.relative_to(directory).as_posix();actual.add(key)
            need(key in files,"unexpected file in tool slot")
            trusted(p);need(p.stat().st_size==len(files[key]) and sha(p.read_bytes())==sha(files[key]),"tool slot bytes changed")
    need(actual==set(files),"incomplete tool slot")


def install_tree(directory,items):
    parent=directory.parent
    stage=Path(tempfile.mkdtemp(prefix=".stage-",dir=parent))
    dirs={stage}
    for path,b in sorted(items.items()):
        f=stage/path
        for d in reversed(f.parents):
            if d!=stage and stage in d.parents and d not in dirs:
                d.mkdir(mode=0o755);d.chmod(0o755);dirs.add(d)
        write(f,b,0o555 if path=="gfctl" else 0o444)
    for d in sorted(dirs,key=lambda p:len(p.parts),reverse=True): fsync_dir(d)
    stage.chmod(0o755);fsync_dir(stage)
    os.rename(stage,directory);fsync_dir(parent)
    verify_tree(directory,items)


def slot(home,package,sig,loader):
    ident=sha(package)
    directory=home/("slot-"+ident)
    manifest,items=unpack(package)
    items.update({"tool.pyz":package,"tool.pyz.sig":sig})
    if not os.path.lexists(directory):
        install_tree(directory,items)
    verify_tree(directory,items)
    need(sha(loader(directory/"tool.pyz"))==ident,"staged publisher verification failed")
    return manifest,items


def inspect_slot(home,ident,loader):
    need(re.fullmatch(HEX,ident),"invalid retained tool slot")
    d=home/("slot-"+ident);pkg=d/"tool.pyz";sig=d/"tool.pyz.sig"
    b=loader(pkg)
    need(sha(b)==ident,"retained tool package changed")
    manifest,files=unpack(b);trusted(sig);need(sig.stat().st_size<=4096,"bad tool signature")
    files.update({"tool.pyz":b,"tool.pyz.sig":sig.read_bytes()})
    verify_tree(d,files)
    return manifest,files


def validate_current(home,gen,state,loader):
    if gen is None:return
    d=home/gen
    if state["slot"]:
        m,f=inspect_slot(home,state["slot"],loader)
        need(m["source"]==state["source"],"generation and installed source differ")
        verify_tree(d,{"gfctl":f["gfctl"],"client.py":f["client.py"],"state.json":compact(state)+b"\n"})
    elif state["action"]=="uninstall":
        need(state["previous"],"uninstall missing prior signed slot")
        m,_=inspect_slot(home,state["previous"],loader)
        need(m["source"]==state["source"],"uninstall receipt and retained source differ")
        verify_tree(d,{"state.json":compact(state)+b"\n"})
    else:
        # Withdrawal's launcher belongs to the previously active, independently signed tool.
        need(state["previous"],"withdrawal missing prior slot")
        m,f=inspect_slot(home,state["previous"],loader)
        verify_tree(d,{"gfctl":f["gfctl"],"client.py":f["client.py"],"state.json":compact(state)+b"\n"})


def plan(home,package,admission,action,expires,now,loader):
    need(action in {"place","tool-rollback","uninstall"} and type(expires) is int and now<expires<=now+120
         and expires<=min(admission["vm"]["not_after"],admission["witness"]["expires"]),
         "plan exceeds time bound")
    gen,s=current(home);ident=sha(package);m,files=unpack(package)
    if s:
        need(s["machine"]==admission["vm"]["machine"],"tool is registered to another host")
        validate_current(home,gen,s,loader)
    before=s and s["slot"]
    if action=="place":
        target=ident
    elif action=="uninstall":
        # The rollback target is the preceding generation and can oscillate
        # between two versions after an upgrade. Uninstall always means no
        # runnable v2 program; it never deletes a retained signed artifact.
        target=None
    else:
        need(before is not None,"no active tool to roll back")
        target=s["previous"]
        if target:inspect_slot(home,target,loader)
    unchanged=before==target and (action!="uninstall" or s is None or s["action"]=="uninstall")
    return {"format":1,"scope":"disposable-v1-coexist-tool-only","action":action,"before":gen,
            "installed_before":before,"target":target,"invoked":ident,"source":m["source"],
            "host":admission["vm"],"witness":admission["witness"],"baseline_sha256":sha(compact(admission["v1"])),
            "v1_snapshot":{"source":"independent-v1-witness-at-placement","at":admission["witness"]["issued"],
               "release":admission["v1"]["active"]["sha"],"app_health":admission["v1"]["app"]["health"],
               "proxy_runtime_id":admission["v1"]["proxy"]["image"],"guard_timer_active":
               admission["v1"]["guard"]["gf3-guard.timer"]["active"],"last_verified_ef":admission["witness"]["schema"]},
            "expires":expires,"unchanged":unchanged,"service_start":False,"writer_activation":False,
            "application_restart":False,"database_restore":False,"v1_replacement":False}


def apply(home,package,sig,action,expires,receipt,now,admit,loader):
    import fcntl
    need(os.geteuid()==0 and re.fullmatch(HEX,receipt),"separate administrator approval is required")
    def observe():
        return plan(home,package,admit(sha(package)),action,expires,int(now()),loader)
    # An exact recently-applied request is observable, never replay its effect.
    gen,s=current(home)
    if gen=="gen-"+receipt and s["action"]==action:
        a=admit(sha(package))
        need(s["machine"]==a["vm"]["machine"],"applied tool belongs to a different host")
        validate_current(home,gen,s,loader)
        return {"result":"ALREADY_APPLIED","receipt":receipt,"slot":s["slot"]}
    p=observe()
    need(sha(compact(p))==receipt,"consent does not match the current plan")
    if p["unchanged"]:return {"result":"NO_CHANGE","receipt":receipt,"slot":p["target"]}
    try:
        home.mkdir(mode=0o755);home.chmod(0o755);fsync_dir(home.parent)
    except FileExistsError: pass
    trusted(home,directory=True)
    fd=os.open(home,os.O_DIRECTORY|os.O_NOFOLLOW|os.O_RDONLY)
    try:
        try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            need(False,"another tool transaction is running")
        p=observe()
        need(sha(compact(p))==receipt,"host or pointer changed before placement")
        before=p["installed_before"];target=p["target"]
        # An older first-install rollback selected a launcher stub. A later explicit
        # uninstall removes it while preserving provenance of its original signed slot.
        origin=before if before is not None else (current(home)[1] or {}).get("previous")
        if action=="place":
            m,files=slot(home,package,sig,loader)
        else:
            m,files=inspect_slot(home,target or origin,loader)
        state={"format":1,"receipt":receipt,"slot":target,"previous":origin if action=="uninstall" else before,"machine":p["host"]["machine"],
               "source":m["source"],"action":action,"v1_snapshot":p["v1_snapshot"]}
        gen="gen-"+receipt;dest=home/gen
        members={"gfctl":files["gfctl"],"client.py":files["client.py"],"state.json":compact(state)+b"\n"}
        if action=="uninstall":members={"state.json":members["state.json"]}
        if not os.path.lexists(dest):install_tree(dest,members)
        verify_tree(dest,members)
        need(sha(compact(observe()))==receipt,"baseline changed during staging; old selection kept")
        tmp=home/(".switch-"+uuid.uuid4().hex)
        os.symlink(gen,tmp);os.replace(tmp,home/"current");fsync_dir(home)
        g,s=current(home);need(g==gen and s==state,"unknown atomic switch outcome")
        validate_current(home,g,s,loader)
        return {"result":"TOOL_PLACED" if target else ("TOOL_UNINSTALLED" if action=="uninstall" else "TOOL_WITHDRAWN_USE_UNCHANGED_V1"),
                "receipt":receipt,"slot":target,"v1_replaced":False,"app_restarted":False,
                "services_changed":False,"writer_activated":False,"data_changed":False}
    finally:os.close(fd)
