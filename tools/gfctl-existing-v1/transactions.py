"""Finite installation phases. No generic apply, subprocess path, command, host or LAB override."""
import os
import re
import subprocess
import time


def passive(k, a, parts):
    """Call the installed product's original isolated main with its *same* authenticated sealed zip."""
    apply=a.action=="passive-place"
    args=(["apply","place","--request-id",a.request,"--expires",str(a.expires),"--confirm",a.confirm]
          if apply else ["plan","place","--request-id",a.request]+(["--expires",str(a.expires)] if a.expires else []))
    sig=k.read(k.INBOX/"gfctl-live-r4.pyz.sig",2048)
    # This capture cannot write outside the native passive HOME; the original verifier uses
    # its own separate site enrollment, independent fresh witness, action signature and locks.
    from contextlib import ExitStack
    with ExitStack() as stack:
        f=[]
        for raw in (parts["passive-package"],sig):
            fd=k.seal(raw);stack.callback(os.close,fd);f.append(fd)
        r=subprocess.run(("/usr/bin/python3","-I","-S","-B",f"/proc/self/fd/{f[0]}",*args),
            cwd="/",env={**k.ENV,"GFCTL_LIVE_ARCHIVE_FD":str(f[0]),"GFCTL_LIVE_SIGNATURE_FD":str(f[1])},
            pass_fds=tuple(f),stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=120)
    k.need(0<len(r.stdout)<=16384,"unknown-passive-result-read-status")
    result=k.document(r.stdout)
    if r.returncode==3 and result.get("result")=="LIVE_TOOL_BLOCKED":
        reason=result.get("reason")
        # Forward only a validated stock diagnostic code, never stderr, paths, or credentials.
        k.need(False,reason if isinstance(reason,str) and re.fullmatch("[a-z0-9-]{1,90}",reason)
               else "native-passive-admission-refused-read-status")
    k.need(r.returncode==0 and result.get("result") in
           ({"ALREADY_APPLIED_READBACK_ONLY","LIVE_TOOL_PLACED","NO_CHANGE"} if apply else {"PLAN_ONLY"})
           and result.get("application_writer") is False and result.get("activation_authorized") is False
           and result.get("v1_replaced") is False,"native-passive-admission-refused-read-status")
    if apply:
        k.need(result.get("plan_sha256")==a.confirm and result.get("slot")==k.sha(parts["passive-package"])
               and (result["result"]=="NO_CHANGE" or result.get("request_id")==a.request),
               "native-passive-receipt-differs-read-status")
    else:
        p=result.get("plan")
        k.need(isinstance(p,dict) and p.get("request_id")==a.request and p.get("action")=="place"
               and p.get("target")==k.sha(parts["passive-package"]) and (a.expires is None or p.get("expires")==a.expires)
               and k.sha(k.canonical(p))==result.get("plan_sha256"),"native-passive-plan-differs")
    return result


def perform(k, a, expected_kit, *, clock=time.time):
    is_cold=a.action.startswith("cold-")
    report=k.inspect(getattr(a,"request",None) if is_cold else None,now=clock)
    index,kit_hash,parts=k.captured_kit()
    k.need(not any(os.path.lexists(p) for p in k.MARKERS) and kit_hash==report["kit_sha256"]==expected_kit
           and report["source"]==index["source"] and k.read(k.SETUP,k.PARTS["setup"][2])==parts["setup"],
           "scope-or-kit-changed")
    p=report["passive"];h=report["hooks"];inc=h["installed"];slot=p["runtime"]
    k.need(h["publisher_signature"]=="verified","managed-signer-required")
    if a.action.startswith("passive-"):
        k.need(p["enrollment"]=="verified" and inc["state"]=="known-untouched-v1" and slot["state"]
               in {"absent","withdrawn","exact-runtime-verified"},"passive-phase-not-admitted")
        return passive(k,a,parts)
    if a.action=="cold-status":
        # Read-only recovery is allowed with an expired passive grant; never mistake that
        # for authorization to perform a subsequent cold or normal-boot write.
        k.need(h["stage"]=="exact-signed-stage-found","matching-signed-stage-required")
    else:
        k.need(p["enrollment"]=="verified" and slot["state"]=="exact-runtime-verified",
               "separately-enrolled-exact-runtime-required")

    modules=(("manifest",parts["hooks-builder"]),("stage",parts["hooks-stage"]),
             ("gfctl_inspected_commission",parts["hooks-commission"]))
    with k.captured_modules(modules) as (_,s,cm):
        if a.action=="stage":
            k.need(inc["state"]=="known-untouched-v1","stage-requires-reviewed-v1")
            prior=s.status(a.request)
            if prior["result"]==s.STAGED:
                k.need(prior["approval_sha256"]==a.confirm and
                       k.checked_stage(s,index,parts,a.request)=="exact-signed-stage-found","stage-readback-mismatch")
                return prior
            pkg={"manifest.json":parts["hooks-material"],
                 "manifest.json.sig":k.read(k.INBOX/"hooks-manifest.json.sig",2048),
                 **{n:parts["hooks-"+key] for key,(n,_) in s.PAYLOAD.items()}}
            return s.stage(a.confirm,clock=clock,request=a.request,publisher_material=pkg)
        if is_cold:
            k.need(k.checked_stage(s,index,parts,a.request)=="exact-signed-stage-found","matching-signed-stage-required")
            if a.action=="cold-status":
                return cm.cold_status(a.request)
            k.need(inc["state"] in {"known-untouched-v1","incomplete-cold-publication"},
                   "publication-not-pending-check-cold-status")
            def first_daily():
                return k.daily_cold_inputs(parts,index,kit_hash,s,slot,int(clock()))
            if a.action=="cold-challenge":
                native=cm.challenge(a.request,int(clock()))
                if inc["state"]=="known-untouched-v1":first_daily()
                return native
            k.need(a.action=="cold-publish","unknown-cold-step")
            if inc["state"]=="known-untouched-v1":first_daily()
            return cm.apply(a.request,a.confirm,clock=clock,first_publication_precondition=first_daily)
    if a.action in ("startup-enroll-plan","startup-enroll"):
        with k.captured_modules((("gfctl_onehost_startup_identity",parts["startup-enrollment"]),)) as (enroll,):
            return enroll.phase(k,a,index,kit_hash,parts,report,clock)
    if a.action.startswith("mirror-"):
        return mirror_phase(k,a,index,kit_hash,parts,report,clock)
    k.need(a.action in {"operator-plan","operator-place"} and inc["state"]=="same-controller-idle"
           and inc["owner"]=="v1" and inc["active"] is False and inc["current_ingress"]=="verified",
           "post-reboot-idle-reviewed-v1-required")
    mods=(("gfctl_inspected_control",parts["hooks-control"]),("gfctl_inspected_operator",parts["operator-entry"]),
          ("gfctl_inspected_entry_install",parts["operator-installer"]))
    with k.captured_modules(mods) as (c,op,installer):
        ctl=c.Control()
        with ctl.both_locks(switching=True):
            state=ctl.load();ctl.maintenance_idle();ctl.menu_idle()
            ingress=ctl.ingress();k.need(k.hexval(ingress,64) and state["owner"]=="v1" and state["active"] is None,
                                         "post-reboot-operator-not-idle")
            data=installer.proposal(parts["operator-entry"],vars(op))
            k.need(data["source_sha"]==index["source"] and data["slot_sha256"]==slot["slot_sha256"]
                   and data["generation_sha256"]==slot["generation"][4:]
                   and data["slot_metadata_sha256"]==slot["slot_metadata_sha256"] and
                   data["entry_sha256"]==k.sha(parts["operator-entry"]),"operator-proposal-is-not-this-kit")
            if a.action=="operator-plan":
                return data
            k.need(ctl.ingress()==ingress and ctl.load()==state,"operator-ingress-changed")
            message=installer.place(parts["operator-entry"],vars(op),expected=data,confirm=a.confirm)
            k.need(ctl.load()==state,"unexpected-owner-state-read-status")
            return {"result":message,"source":index["source"],"short_command":data["operator_command"],
                    "owner":"v1","handover":False,"activation_authorized":False}

def mirror_scheduler_after(rows,unit_path,link_path,unit_bytes,verb):
    """Pure projection of the two exact filesystem entries into the unmodified stock depth-first order."""
    import hashlib
    from pathlib import Path
    if verb not in ("place","withdraw"): raise ValueError("unknown-mirror-operation")
    out=list(rows);finger=hashlib.sha256(unit_bytes).hexdigest()
    for path,row in ((unit_path,[str(unit_path),"file",0o644,finger]),
                     (link_path,[str(link_path),"link",str(unit_path),finger])):
        ancestors=[i for i,r in enumerate(out) if r[0]==str(path.parent) and r[1]=="directory"]
        match=[i for i,r in enumerate(out) if r[0]==str(path)]
        if len(ancestors)!=1 or len(match)>1 or (match and out[match[0]]!=row):
            raise ValueError("not-the-exact-scheduler-delta")
        if verb=="withdraw":
            if not match: raise ValueError("mirror-scheduler-entry-not-enrolled")
            out.pop(match[0]);continue
        if not match:
            # Visit each root followed by its children, sorted by name at each level, not sorted whole path strings.
            i=ancestors[0]+1
            while i<len(out):
                q=Path(out[i][0])
                if path.parent not in q.parents:break
                if q.parent==path.parent and q.name>path.name:break
                i+=1
            out.insert(i,row)
    return out


def mirror_phase(k,a,index,kit_hash,parts,report,clock):
    """Only before the first cold scheduler grant, in the already required persistently closed rescue boot."""
    ns="gfctl-v2-existing-v1-precommission-mirror-v1";who="gf3-hook-site"
    inc=report["hooks"]["installed"]
    k.need(inc.get("state")=="known-untouched-v1" and inc.get("owner")=="v1" and
           report["passive"]["enrollment"]=="verified" and report["passive"]["runtime"]["state"]=="exact-runtime-verified",
           "mirror-change-only-before-first-cold-commission-keep-on-handback")
    verb="withdraw" if "withdraw" in a.action else "place";planning=a.action.endswith("-plan")
    k.need(a.action in ("mirror-plan","mirror-place","mirror-withdraw-plan","mirror-withdraw") and k.hexval(a.request,32),
           "unknown-mirror-phase")
    mods=(("manifest",parts["hooks-builder"]),("stage",parts["hooks-stage"]),("gfctl_inspected_commission",parts["hooks-commission"]),
          ("gfctl_inspected_control",parts["hooks-control"]),("gfctl_fixed_mirror",parts["mirror-worker"]))
    with k.captured_modules(mods) as (_,s,cm,c,m):
        cm.require_stock_scheduler_profile(c)
        ctl=c.Control();helper=parts["mirror-worker"]
        def authority():
            cm.rescue()  # authentic same dedicated rescue boot; no previously queued menu or surviving normal session
            host=s.site_facts();baseline=s.stock()
            k.need(not any(os.path.lexists(p) for p in (ctl.state,ctl.policy,ctl.files["control"],ctl.entry,ctl.incomplete,
                   ctl.original_menu,ctl.menu_journal,*(ctl.state.parent/n for n in cm.BINDINGS),
                   ctl.state.parent/"maintenance-active.json",m.ROOT,*k.MARKERS)),
                   "commissioning-state-or-foreign-runtime-present")
            menu=s.read(s.LEGACY["menu"],s.MAX_SOURCE)
            alias=c.checked_alias(cm.ALIAS,s.LEGACY["menu"],0,(menu,))
            k.need(os.path.lexists(s.LOCKS[0]),"existing-persistent-stock-prepare-lock-required")
            return {"kind":"gfctl-existing-v1-precold-mirror-change/3","scope":"closed-rescue-files-only-"+verb,
                    "request":a.request,"kit":kit_hash,"source":index["source"],"host":host,"legacy_sha256":s.sha(s.canonical(baseline)),
                    "v1_alias_is_symlink":alias,"enrollment":m.enrollment("gf3-data",helper)}
        def measure():
            rows=c._scheduler_inventory_rows(rescue=True)
            k.need(c.scheduler_profile_digest(rows)==c.scheduler_inventory(rescue=True),"full-scheduler-inventory-not-stable")
            return rows
        def facts(issued):
            b=authority();before=measure();after=mirror_scheduler_after(before,m.UNITFILE,m.LINK,m.UNIT,verb)
            k.need(authority()==b,"legacy-or-volume-drifted-before-scheduler-review")
            return {**b,"issued":issued,"expires":issued+300,"scheduler_before":c.scheduler_profile_digest(before),
                    "scheduler_after":c.scheduler_profile_digest(after)},after
        if planning: return facts(int(clock()))[0]  # never create even the missing ephemeral rescue lock for a proposal
        inbox=k.HOOK_TRUST.parent/"inbox"/"workload-mirror"
        signed=k.read(inbox/"action.json",8192);sig=k.read(inbox/"action.json.sig",2048);grant=k.document(signed)
        key=k.public(k.read(k.HOOK_TRUST/"site",512),who,"gf3-same-host-managed-hooks-site-v1")
        k.verify(signed,sig,key,who,ns);issued=grant.get("issued")
        def window():
            k.need(type(issued) is int and 0<issued<=int(clock())<issued+300 and k.sha(signed)==a.confirm,
                   "expired-or-different-readonly-mirror-approval")
        window();k.need(facts(issued)[0]==grant,"foreign-precold-mirror-grant")
        # A fresh closed rescue boot can lack only the fixed volatile stock lock; no new entry/control/owner ledger.
        cm.ensure_lock(s.LOCKS[1])
        with s.both_stock_locks() as stable:
            window();actual,expected=facts(issued)
            k.need(actual==grant,"scheduler-or-host-changed-under-stock-locks");stable()
            before_identity=authority();doc=grant["enrollment"]
            if verb=="place":
                m._place_files(doc,helper);m._exact(doc,helper)
                files="FIXED_READONLY_MIRROR_FILES_PLACED"
            else:
                m._withdraw_files(doc,helper)
                k.need(not any(os.path.lexists(p) for p in (m.CONFIG,m.HELPER,m.UNITFILE,m.LINK,m.ROOT)),"mirror-withdraw-incomplete")
                files="FIXED_READONLY_MIRROR_FILES_WITHDRAWN"
            # No reload, start, stop, cold signature, owner switch or blanket "ignore these files" here.
            stable();k.need(authority()==before_identity and measure()==expected and
                           c.scheduler_inventory(rescue=True)==grant["scheduler_after"],"unexpected-full-scheduler-or-host-after-mirror")
            return {"result":files,"source":index["source"],"owner":"untouched-v1","scheduler_sha256":grant["scheduler_after"],
                    "requires_new_cold_scheduler_approval":True,"normal_boot_mount_verified":False,
                    "writer_authorized":False,"service_started":False,"handover":False}
