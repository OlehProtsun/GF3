#!/usr/bin/python3 -ISB
"""Place the signed console only, never take ownership of v1, install services or change SSH."""
import ctypes
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile

KIT = Path("/usr/local/libexec/gfctl-operator-kit/1")
INBOX = Path("/var/lib/gfctl-v2-managed-hooks/inbox/operator-console-v1")
TARGET = Path("/opt/gfctl-v2-operator")


def need(ok):
    if not ok:
        raise ValueError("unapproved operator placement")


def source(path):
    # This bootstrap pair is authenticated with the final deliverable by the
    # installing site before placement into KIT; never load code from INBOX.
    for p in (path.parent, *path.parent.parents):
        st = p.lstat()
        need(stat.S_ISDIR(st.st_mode) and st.st_uid == st.st_gid == 0 and not st.st_mode & 0o022)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd,"rb") as f:
        st = os.fstat(fd)
        need(stat.S_ISREG(st.st_mode) and st.st_uid == st.st_gid == 0 and st.st_nlink == 1
             and not st.st_mode & 0o022 and st.st_size <= 32768 and os.path.samestat(st,path.lstat()))
        raw = f.read(32769)
        end = os.fstat(fd)
        need(0 < len(raw) == st.st_size and st.st_ctime_ns == end.st_ctime_ns
             and os.path.samestat(st,path.lstat()))
        return raw


def flush_dir(p):
    fd = os.open(p, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try: os.fsync(fd)
    finally: os.close(fd)


def placement_directory(tool, path, *, private=False):
    tool["protected_dir"](path)
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        st=os.fstat(fd)
        need(stat.S_ISDIR(st.st_mode) and st.st_uid==st.st_gid==0 and not st.st_mode&0o022 and
             (not private or stat.S_IMODE(st.st_mode)==0o700) and os.path.samestat(st,path.lstat()))
        if {"system.posix_acl_access","system.posix_acl_default"}.intersection(os.listxattr(fd)):
            raise ValueError("unexpected-operator-placement-directory-acl" if private else "unexpected-operator-placement-parent-acl")
        end=os.fstat(fd)
        need(st.st_ctime_ns==end.st_ctime_ns and os.path.samestat(end,path.lstat()))
    finally:
        os.close(fd)


def checked_tree(tool, root, files):
    placement_directory(tool,root,private=True)
    placement_directory(tool,root/"bin",private=True)
    need({p.name for p in root.iterdir()}=={"admission.json","admission.json.sig","bin"}
         and {p.name for p in (root/"bin").iterdir()}=={"gfctl"})
    need(all(tool["read"](root/key,len(data),mode)==data for key,(data,mode) in files.items()))


def proposal(payload,tool):
    placement_directory(tool,TARGET.parent)
    live=tool["LIVE"]
    tool["protected_dir"](live)
    pointer=os.readlink(live/"current")
    need(pointer.startswith("gen-") and tool["exact"](pointer[4:],64))
    selected=json.loads(tool["read"](live/pointer/"state.json",4096),object_pairs_hook=tool["unique"])
    doc={**tool["FIXED"], **tool["stock_binding"](), "entry_sha256":tool["sha"](payload),
         "generation_sha256":pointer[4:], "source_sha":selected["source_sha"], "slot_sha256":selected["slot"],
         "slot_metadata_sha256":selected["slot_metadata_sha256"]}
    need(tool["exact"](doc["source_sha"],40) and all(tool["exact"](doc[k],64) for k in tool["DIGESTS"]))
    slot,meta=tool["selection"](doc)
    tool["verified_runtime"](slot,meta)
    need(not tool["checked_command"](allow_absent=True) or os.path.lexists(TARGET))
    need(os.readlink(live/"current")==pointer)
    return doc


def publish_command(tool):
    # Atomic no-replacement; a crash between directory publication and this link
    # is completed only by an exact signed retry. Never touch the stock v1 entry.
    if not tool["checked_command"](allow_absent=True):
        try:
            os.symlink(str(tool["ENTRY"]), tool["ALIAS"])
        except FileExistsError:
            pass
    flush_dir(tool["ALIAS"].parent)
    need(tool["checked_command"]())


def place(payload,tool,*,expected=None,confirm=None):
    read=tool["read"]
    raw = read(INBOX/"admission.json", 4096, 0o600)
    sig = read(INBOX/"admission.json.sig", 2048, 0o600)
    def validate():
        placement_directory(tool,TARGET.parent)
        doc = tool["admission"](raw, sig, payload)
        need(expected is None or doc==expected)
        need(confirm is None or tool["sha"](raw)==confirm)
        need(not tool["checked_command"](allow_absent=True) or os.path.lexists(TARGET))
        slot, meta = tool["selection"](doc)
        tool["verified_runtime"](slot, meta)
    validate()
    files = {"admission.json":(raw,0o600), "admission.json.sig":(sig,0o600), "bin/gfctl":(payload,0o700)}
    if os.path.lexists(TARGET):
        validate();checked_tree(tool,TARGET,files);publish_command(tool)
        return "OPERATOR_ENTRY_ALREADY_PLACED_NO_HANDOVER"
    temp = Path(tempfile.mkdtemp(prefix=".gfctl-operator-stage-", dir=TARGET.parent))
    try:
        (temp/"bin").mkdir(mode=0o700)
        for key,(data,mode) in files.items():
            fd = os.open(temp/key, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY, mode)
            with os.fdopen(fd,"wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
        flush_dir(temp/"bin")
        flush_dir(temp)
        validate()
        checked_tree(tool,temp,files)
        # One atomic appearance, with no possible replacement of a foreign path.
        rename = ctypes.CDLL(None,use_errno=True).renameat2
        rc = rename(-100,os.fsencode(temp),-100,os.fsencode(TARGET),1)  # RENAME_NOREPLACE
        if rc != 0:
            raise OSError(ctypes.get_errno(),"operator placement refused")
        flush_dir(TARGET.parent)
    finally:
        if temp.exists():
            shutil.rmtree(temp)  # exclusively our 0700 unpublished staging directory
    validate();checked_tree(tool,TARGET,files);publish_command(tool)
    return "OPERATOR_ENTRY_PLACED_NO_HANDOVER"


def main():
    need(os.geteuid()==os.getuid()==0 and sys.flags.isolated and sys.flags.no_site and
         sys.flags.dont_write_bytecode and sys.argv[1:] in ([],["--propose"]) and Path(__file__)==KIT/"install.py")
    os.umask(0o077)
    payload=source(KIT/"gfctl")
    tool={"__file__":str(KIT/"gfctl"), "__name__":"_trusted_release_kit"}
    exec(compile(payload,str(KIT/"gfctl"),"exec"),tool)
    if sys.argv[1:]==["--propose"]:
        print(json.dumps(proposal(payload,tool),sort_keys=True,separators=(",",":"),allow_nan=False))
    else:
        print(place(payload,tool))


if __name__ == "__main__":
    try:
        main()
    except Exception as fault:
        reason=str(fault)
        print(reason if reason in {"unexpected-operator-placement-parent-acl","unexpected-operator-placement-directory-acl"}
              else "GFCTL_OPERATOR_INSTALL_NOT_CONFIRMED", file=sys.stderr)
        sys.exit(3)


from contextlib import contextmanager, ExitStack
from time import monotonic as _monotonic, sleep as _sleep
import secrets


def _offer(row):
    # JSONL over the existing SSH session. No host files, grants or unattended signers are created.
    print(json.dumps(row,ensure_ascii=True,sort_keys=True,separators=(",",":")),flush=True)

@contextmanager
def _native_locks(k,c,ctrl):
    with ExitStack() as stack:
        # The stock "plan deploy"/backup plus native apply paths all require these exact files.
        paths=(ctrl.entry,ctrl.prepare,ctrl.deploy)
        fds=[stack.enter_context(c.locked(p,ctrl.uid)) for p in paths]
        def stable():
            for p,fd in zip(paths,fds):c.verify_held(p,fd,ctrl.uid)
        stable();yield stable

def _drain(k,stable,clock,max_age):
    k.need(max_age==300,"unknown-stock-plan-validity")
    m0,w0=_monotonic(),clock();last=[m0,w0]
    def elapsed():
        m,w=_monotonic(),clock()
        k.need(m>=last[0] and w>=last[1] and abs((m-m0)-(w-w0))<=2 and w>=w0,
               "tool-fence-clock-discontinuous")
        last[:]=m,w;stable()
        return min(m-m0,w-w0)
    while elapsed()<max_age+2:_sleep(1)
    return elapsed,{"kind":"gfctl-native-plans-drained/1","nonce":secrets.token_hex(16),
                   "wall_start":int(w0),"issued_after":int(clock()),"stock_plan_ttl_seconds":max_age}


def update_view(k,tx,a,old,new,pair,expanded,w,b,lp,slots,stage,c,op,keys,h,gen,st,history,pending,*,clock,checkpoint):
    """Same-owner presentation only. The original signed cold enrollment and founding operator record never change."""
    import base64
    key=lambda role: k.public(k.read(k.HOOK_TRUST/role,512),"gf3-hook-"+role,
            "gf3-same-host-managed-hooks-"+("stage-approval" if role=="approval" else role)+"-v1")
    roots={r:base64.b64decode(key(r),validate=True) for r in ("publisher","site","approval")}
    live={r:w.public(row,r) for r,row in keys.items()}
    k.need(len({k.sha(p) for p in roots.values()}|set(live.values()))==len(roots)+len(live),"managed-tool-role-keys-not-independent")
    k.need(pair["managed_title"] is not None,"active-tool-update-only-allows-reviewed-title-literal")
    ri=a.request;verb=a.action.removeprefix("managed-")
    now=lambda:int(clock())
    payload=old[2]["operator-entry"]
    k.need(op.checked_command() and op.read(op.ENTRY,32768,0o700)==payload,"current-managed-entry-differs")
    anchor=op.read(op.BASE/"admission.json",4096,0o600)
    founding=op.admission(anchor,op.read(op.BASE/"admission.json.sig",2048,0o600),payload)
    # Pin the founding cold review to its OWN source, not a future presentation commit.
    registered_raw=k.read(op.REVIEW,8192);registered=c.decode(registered_raw)
    k.need(registered.get("source")==founding["source_sha"],"original-cold-review-and-operator-source-differ")
    ctrl=c.Control()
    def state():
        k.need(w.authorities()[0]==keys and all(base64.b64decode(key(r),validate=True)==v for r,v in roots.items()),
               "tool-trust-roots-changed")
        ledger=ctrl.load();rev,files=ctrl.reviewed_tools()
        k.need(ledger["owner"]=="v2" and ledger["active"] is None and
               all(files[r]==old[2]["hooks-"+r] for r in ("control","prepare","engine")),"unknown-owner-operation-or-hook-generation")
        ctrl.maintenance_idle();ctrl.menu_idle();ingress=ctrl.current_v2_ingress();scheduler=c.scheduler_inventory()
        current,d,(path,meta)=op.active_binding(payload,read_only=True);op.verified_runtime(path,meta)
        k.need(op.checked_command() and k.hexval(ingress,64) and op.read(op.BASE/"admission.json",4096,0o600)==anchor and
               d["generation_sha256"]==gen[4:] and d["slot_sha256"]==st["slot"] and op.read(op.REVIEW,8192)==registered_raw,
               "signed-operator-or-registered-hook-state-changed")
        return {"founding_admission":k.sha(anchor),"predecessor_admission":k.sha(current),"ledger":c.digest(ledger),
                "owner":"v2","ownership_generation":ledger["generation"],"entry_sha256":k.sha(payload),
                "stock_review_sha256":k.sha(registered_raw),"operator_machine_sha256":d["machine_sha256"],"review":rev,"current_ingress":ingress,
                "boot":ctrl.boot_id(),"scheduler":scheduler,"role_pins":{**{r:k.sha(v) for r,v in roots.items()},**{"live_"+r:v for r,v in live.items()}}}
    if verb=="self-status":
        current,d,(path,meta)=op.active_binding(payload,read_only=True);op.verified_runtime(path,meta)
        return {"result":"PENDING_DO_NOT_REPEAT" if pending else "VERIFIED_MANAGED_PRESENTATION_SELECTION","source":d["source_sha"],
                "generation":gen,"request_state":"terminal" if ri in history else "unresolved" if ri and os.path.lexists(slots.HOME/("claim-"+ri+".json")) else "not-recorded",
                "writes":False,"owner_observed":False,"writer_authorized":False}
    up=verb.startswith("self-update");planning=verb.endswith("-plan")
    k.need(up or verb in ("self-rollback","self-rollback-plan"),"wrong-managed-tool-operation")
    start,end=([pair["from"],pair["to"]] if up else [pair["to"],pair["from"]])
    k.need(not pending and ri not in history and st["slot"]==start["bundle_sha256"] and
           (up or st["previous_slot"]==end["bundle_sha256"]),"managed-tool-predecessor-or-unresolved-operation")
    target=new if up else old;raw=target[2]["passive-package"]
    directory=k.INBOX if up else k.INBOX.parent/"tool-previous"
    sig=k.read(directory/"gfctl-live-r4.pyz.sig",2048);manifest,expected=slots.allowed_slot_bytes(raw,sig)
    expires=None;fence=None;check_clock=lambda:0
    k.need(k.hexval(ri,32) and ri!="0"*32,"managed-tool-request-invalid")
    intent=[None];action="upgrade" if up else "tool-rollback"
    with _native_locks(k,c,ctrl) as stable:
        base=state()
        preview={"kind":"gfctl-managed-title-drain-preview/1","scope":lp.MANAGED_VIEW,"request":ri,"action":action,
                 "host_id":st["host_id"],"host":h,"before":gen,"slot_metadata_sha256":k.sha(expected["package.json"][0]),"target":end,"package_pair":pair,"managed":base,"stock_plan_ttl_seconds":300}
        intent_hash=k.sha(k.canonical(preview))
        if planning:
            return {"result":"PREVIEW_ONLY_NO_SIGNING_YET","preview":preview,"preparation_sha256":intent_hash,"writes":False}
        k.need(intent_hash==a.confirm,"managed-tool-confirmation-not-exact")
        def proposal():
            check_clock();stable();k.need(now()<expires and state()==base and lp.host_facts()==h,"stale-managed-tool-plan")
            at,row,seen,dirty=tx._tool_history(k,w,lp,slots,keys,now(),ri,intent[0])
            k.need((at,row)==(gen,st) and not dirty and ri not in seen,"managed-tool-history-or-pending-changed")
            s=os.statvfs(slots.HOME)
            k.need(s.f_bavail*s.f_frsize>=(1<<30)+(len(raw)+expanded if up else 0) and s.f_favail>=6396,
                   "managed-tool-space-or-inodes-insufficient")
            w.verify(raw,sig,keys["release"],"release")
            plan={"kind":"gfctl-managed-presentation-plan/1","scope":lp.MANAGED_VIEW,"action":action,"request_id":ri,"host_id":st["host_id"],
                  **h,"before":gen,"installed_before":start["bundle_sha256"],"previous_slot":st["previous_slot"],
                  "target":end["bundle_sha256"],"source_sha":end["source"],"bundle_sha256":end["bundle_sha256"],"managed":base,
                  "package_pair":pair,"slot_metadata_sha256":k.sha(expected["package.json"][0]),"native_fence":fence,"expires":expires,"unchanged":False,"writer_authorized":False,"activation_authorized":False,"service_start":False}
            ph=k.sha(k.canonical(plan));cap={**op.FIXED,**op.stock_binding(),"entry_sha256":k.sha(payload),
                 "source_sha":end["source"],"slot_sha256":end["bundle_sha256"],"generation_sha256":ph,
                 "slot_metadata_sha256":k.sha(expected["package.json"][0])}
            return plan,cap,ph
        # Hold the view EX as well as native locks THROUGH pre-existing raw stock plan expiry, new signatures,
        # all rechecks and atomic publication. No native plan can be minted in the former TTL interval.
        with slots.exclusive_view() as viewfd:
            stable();_offer({"result":"DRAINING_NATIVE_PLANS","request_id":ri,"seconds":c.MAX_AGE+2,"application_stopped":False})
            check_clock,fence=_drain(k,stable,clock,c.MAX_AGE)
            expires=now()+115
            p,cap,ph=proposal();operation=tx.operation_proposal(k,p,now())
            _offer({"result":"SIGN_NEW_MANAGED_TITLE_PROPOSALS","plan":p,"plan_sha256":ph,"operation_proposal":operation,"operator_proposal":cap,"writes":False})
            # Two independent fixed inboxes. Accept only the exact newly offered bytes and proof; stale files cannot
            # activate the update. A missing/partial transfer or disconnect expires with the previous selection intact.
            def ready():
                stable();check_clock();k.need(now()<expires,"managed-tool-signing-window-expired")
                try:
                    return (w.read(lp.APPROVAL,4096)==k.canonical(operation) and k.read(INBOX/"admission.json",4096)==k.canonical(cap)
                       and os.path.lexists(str(lp.APPROVAL)+".sig") and os.path.lexists(INBOX/"admission.json.sig"))
                except FileNotFoundError:return False
            while not ready():_sleep(.5)
            def collect():
                q,cd,ph2=proposal();k.need(q==p and cd==cap and ph2==ph,"managed-tool-predecessor-changed")
                proof,osig=w.envelope(lp.APPROVAL,4096,keys["operation"],"operation");lp.approve_action(proof,q,now())
                auth=k.read(INBOX/"admission.json",4096);asig=k.read(INBOX/"admission.json.sig",2048)
                k.need(proof==k.canonical(operation) and auth==k.canonical(cd) and op.admission(auth,asig,payload)==cd,"wrong-managed-operator-admission")
                return q,{"package":raw,"package_signature":sig,"keys":keys,"operator_record":auth,"operator_signature":asig},proof,osig
            q,ctx,proof,osig=collect()
            def point(label):
                if label=="claimed":intent[0]=ph
                checkpoint(label)
            result=slots.apply((q,ctx),proof,osig,ph,collect,now,checkpoint=point,retained_view=viewfd)
            chosen,doc,(path,meta)=op.active_binding(payload);op.verified_runtime(path,meta)
            k.need(result["slot"]==end["bundle_sha256"] and doc==cap and k.document(chosen)==cap and
                   k.sha(anchor)==base["founding_admission"] and c.digest(ctrl.load())==base["ledger"],"unknown-tool-selection-read-status")
            return dict(result,version=end["version"],managed_console_updated=True,application_data_changed=False)

# The existing-v1 setup captures this file from its signed kit. These four
# explicit actions change neither the native stock command nor writer ownership.
SSH_PROFILE = Path("/etc/profile.d/gfctl-ssh-entry.sh")
SSH_ALIASES = b"""# gfctl: interactive root SSH login only. No PATH, SSH or service changes.
case $- in *i*)
 if [ -n "${SSH_CONNECTION-}" ] && [ -n "${SSH_TTY-}" ] && [ -t 0 ] && [ -t 1 ] && [ -t 2 ] && [ "$(/usr/bin/id -u)" = 0 ]; then
  alias gfctl='/usr/local/libexec/gfctl-v2-setup ssh-menu'
  alias gfctl-v1='/usr/local/libexec/gfctl-v2-setup ssh-v1'
 fi
;; esac
"""


def ssh_console_tty():
    # Environment only narrows eligibility. Root + one actual terminal are
    # required; SSH variables are never authorization or command arguments.
    tty = os.environ.get("SSH_TTY")
    return (os.getuid()==os.geteuid()==0 and bool(os.environ.get("SSH_CONNECTION"))
            and all(os.isatty(fd) for fd in (0,1,2)) and tty==os.ttyname(0)
            and all(os.path.samestat(os.fstat(0),os.fstat(fd)) for fd in (1,2)))


def ssh_profile(op, mode):
    """Fixed profile only. No overwrite of an existing different file or link."""
    import fcntl
    import secrets
    op.protected_dir(SSH_PROFILE.parent)
    directory=os.open(SSH_PROFILE.parent, os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    name=SSH_PROFILE.name
    try:
        # Coordination for enable/disable never takes GF3 operational locks.
        fcntl.flock(directory,(fcntl.LOCK_SH if mode=="check" else fcntl.LOCK_EX)|fcntl.LOCK_NB)
        parent=os.fstat(directory)
        need(parent.st_uid==parent.st_gid==0 and not parent.st_mode&0o022 and
             not {"system.posix_acl_access","system.posix_acl_default"}.intersection(os.listxattr(directory))
             and os.path.samestat(parent,SSH_PROFILE.parent.lstat()))
        exists=os.path.lexists(SSH_PROFILE)
        if exists:need(op.read(SSH_PROFILE,len(SSH_ALIASES),0o644)==SSH_ALIASES)
        if mode=="check":
            need(exists)
        elif mode=="disable":
            if exists:
                os.unlink(name,dir_fd=directory);os.fsync(directory)
        elif mode=="enable":
            if not exists:
                temp=".gfctl-ssh-entry-"+secrets.token_hex(16)
                fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=directory)
                try:
                    with os.fdopen(fd,"wb") as stream:
                        stream.write(SSH_ALIASES);stream.flush();os.fchmod(stream.fileno(),0o644);os.fsync(stream.fileno())
                    # Atomic appearance after durable write, never replace a stranger.
                    rename=ctypes.CDLL(None,use_errno=True).renameat2
                    if rename(directory,os.fsencode(temp),directory,os.fsencode(name),1)!=0:
                        raise OSError(ctypes.get_errno(),"SSH entry not published")
                    os.fsync(directory)
                    need(op.read(SSH_PROFILE,len(SSH_ALIASES),0o644)==SSH_ALIASES)
                finally:
                    try:os.unlink(temp,dir_fd=directory)
                    except FileNotFoundError:pass
        else:raise ValueError("foreign SSH entry operation")
    finally:os.close(directory)


def ssh_target(k,c,op,ctrl,parts,mode):
    state=ctrl.load()  # reviewed controller, complete durable history, current owner
    reviewed=ctrl.reviewed_tools()[1]
    k.need(all(reviewed[r]==parts["hooks-"+r] for r in ("control","prepare","engine"))
           and reviewed["menu"]==c.MENU_WRAPPER,"ssh-installed-stock-differs-from-kit")
    c.checked_alias(c.LEGACY_ALIAS,ctrl.files["menu"],ctrl.uid,(c.MENU_WRAPPER,))
    k.need(state["owner"] in {"v1","v2"} and (mode!="v1" or state["owner"]=="v1")
           and (mode!="enable" or state["owner"]=="v2"),"ssh-command-not-current-owner")
    if mode=="enable" or state["owner"]=="v1":
        k.need(state["active"] is None,"ssh-owner-busy-read-native-status")
    if state["owner"]=="v1":return "v1"
    k.need(op.checked_command() and op.read(op.ENTRY,32768,0o700)==parts["operator-entry"],
           "ssh-installed-v2-entry-differs")
    return "v2"


def ssh_release_enrollment(k,op,parts):
    # Enable only for this actual signed installed slot, not the old multi-step
    # tool. Local enrollment proof only: no registry/CI calls/changes.
    import importlib
    name="gfctl.adapters.ssh_release_consumer"
    with op.view_lease():
        _,_,(slot,meta)=op.active_binding(parts["operator-entry"],read_only=True)
        suffix="lib/gfctl/adapters/ssh_release_consumer.py"
        k.need(suffix in meta["library_hashes"],"ssh-release-consumer-not-in-signed-slot")
        lib=op.verified_runtime(slot,meta)
        k.need(not any(key=="gfctl" or key.startswith("gfctl.") for key in sys.modules),
               "ssh-unexpected-runtime-already-loaded")
        sys.path.append(str(lib))
        try:
            mod=importlib.import_module(name)
            k.need(Path(mod.__file__)==slot/suffix and mod.configured() is True,"ssh-release-trust-not-enrolled")
        finally:sys.path.remove(str(lib))


def ssh_entry(k,action,parts):
    k.need(ssh_console_tty(),"ssh-interactive-root-tty-required")
    k.need(action in {"ssh-menu","ssh-v1","ssh-enable","ssh-disable"},"unknown-ssh-entry-operation")
    mods=(("gfctl_ssh_control",parts["hooks-control"]),("gfctl_ssh_operator",parts["operator-entry"]))
    with k.captured_modules(mods) as (c,op):
        if action=="ssh-disable":
            ssh_profile(op,"disable")
            print("SSH-вхід вимкнено. Перепідключіться. Власник керування не змінився.")
            return 0
        ctrl=c.Control()
        if action=="ssh-enable":
            # Use native locks and require a completed existing-v1 cold handover.
            # Nothing here can establish/replace the approval, keys or owner.
            with ctrl.both_locks(switching=True):
                ssh_target(k,c,op,ctrl,parts,"enable")
                ctrl.maintenance_idle();ctrl.current_v2_ingress()
                ssh_release_enrollment(k,op,parts)
                ssh_profile(op,"enable")
            print("SSH-вхід увімкнено. У новому SSH-сеансі: gfctl. Стан релізу перевіряє пункт 11; застосунок не змінено.")
            return 0
        ssh_profile(op,"check")  # old login aliases cannot survive an explicit disable.
        target=ssh_target(k,c,op,ctrl,parts,"v1" if action=="ssh-v1" else "auto")
        if target=="v1":
            # Native menu takes its own nonblocking lease / boot / generation
            # fence AFTER this routing decision; no raw saved legacy executable.
            return ctrl.legacy_menu([])
        # Fixed argv only. Native v2 independently verifies site signatures,
        # slot, generation, owner and operation admission at the appropriate gates.
        # Its status screen remains available during an interrupted operation.
        python="/usr/bin/python3"
        os.execve(python,[python,"-I","-S","-B",str(op.ALIAS)],{**op.ENV,"TERM":os.environ.get("TERM","")})
