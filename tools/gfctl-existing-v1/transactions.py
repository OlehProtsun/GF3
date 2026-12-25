"""Finite installation phases. No generic apply, subprocess path, command, host or LAB override."""
import os
import re
import subprocess
import sys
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


# This is a *passive presentation* transaction, not a way to rotate a commissioned writer.
# Exact old/new signed kits are kept in two fixed root-owned inboxes. No command, helper,
# source URI, arbitrary input path or permission to replace a hook is accepted from a plan.
_TOOL_UI={"lib/gfctl/tui/single_host.py","lib/gfctl/tui/postboot.py","lib/gfctl/tui/installed_logs.py"}
_MANAGED_UI="lib/gfctl/tui/single_host_deploy.py"
_TOOL_BUILD="2.0.0"  # upstream wheel contract; full source SHA distinguishes compatible builds


def _tool_pair(k,old,new,bundle):
    from io import BytesIO
    from zipfile import ZipFile
    a,old_id,aa=old;b,new_id,bb=new
    k.need(all(aa[key]==bb[key] for key in k.PARTS if key not in {"passive-package","hooks-material"})
           and a["source"]!=b["source"] and a["tree"]!=b["tree"] and old_id!=new_id,
           "protected-setup-hooks-runtime-or-identical-version")
    descriptors=[];runtime=[];outer=[]
    for index,identity,parts in (old,new):
        body=parts["passive-package"];m,r=bundle.unpack(body);core=m["core_wheel"]
        k.need(m["source_sha"]==index["source"] and core=="gfctl-"+_TOOL_BUILD+"-py3-none-any.whl",
               "tool-version-or-source-mismatch")
        with ZipFile(BytesIO(body)) as z:
            outer.append({p:k.sha(z.read(p)) for p in z.namelist() if p not in {"bundle.json","wheels/"+core}})
        runtime.append(r)
        descriptors.append({"version":_TOOL_BUILD+"+g"+m["source_sha"],"source":index["source"],"tree":index["tree"],
            "kit_sha256":identity,"bundle_sha256":k.sha(body),"core_wheel_sha256":k.sha(r["wheels/"+core]),
            "config_schema_sha256":k.sha(r["lib/gfctl/package-info.json"])})
    k.need(outer[0]==outer[1] and runtime[0].keys()==runtime[1].keys(),"tool-dependencies-runtime-or-layout-differ")
    changed=sorted(p for p in runtime[0] if runtime[0][p]!=runtime[1][p])
    ignored={"package.json","wheels/"+core,"lib/gfctl-"+_TOOL_BUILD+".dist-info/RECORD"}
    changed=[p for p in changed if p not in ignored]
    managed_title=None
    if changed==[_MANAGED_UI]:
        # Only a single quoted title in the designated class. The *entire remaining UTF-8 bytes*
        # must match; no AST normalization, no code, controls, escapes or terminal markup.
        pattern=rb'(?m)(^class ManagedConsole[(]DeployConsole[)]:\n    """[^"\r\n]+"""\n    TITLE = ")([^"\r\n]+)("\n)'
        labels=[]
        for r in runtime:
            body=r[_MANAGED_UI];matches=list(re.finditer(pattern,body))
            k.need(len(matches)==1,"managed-title-not-unique")
            match=matches[0];value=match[2].decode("utf-8")
            k.need(re.fullmatch(r"GF3 Control(?: · [A-Za-zА-Яа-яІіЇїЄєҐґ0-9 -]{3,32})?",value) is not None,"unsafe-managed-presentation-title")
            labels.append((body[:match.start(2)]+b"<title>"+body[match.end(2):],value))
        k.need(labels[0][0]==labels[1][0] and labels[0][1]!=labels[1][1],"protected-managed-executable-differs")
        managed_title={"from":labels[0][1],"to":labels[1][1]}
    else:k.need(changed and set(changed)<=_TOOL_UI,"tool-change-needs-separate-qualification")
    return {"from":descriptors[0],"to":descriptors[1],"managed_title":managed_title,
            "files":[{"path":p,"type":"regular","mode":"0444","before":k.sha(runtime[0][p]),
                      "after":k.sha(runtime[1][p])} for p in changed]},sum(len(v) for v in runtime[1].values())


def operation_proposal(k,p,now):
    return {**{field:p[field] for field in ("scope","host_id","machine_sha256","boot_sha256","request_id","action","bundle_sha256","before","target","expires")},
            "kind":"gfctl-managed-presentation-approval/1" if p.get("kind")=="gfctl-managed-presentation-plan/1" else "gfctl-live-placement-approval/1",
            "plan_sha256":k.sha(k.canonical(p)),"issued":now,"writer_authorized":False,"activation_authorized":False}


def _tool_history(k,w,lp,slots,keys,now,request=None,progress=None):
    """Distinguish terminal ancestry from a claim/generation orphaned by an interrupted publish."""
    current,state=slots.inspect_current()
    if state is None or not state["slot"]:raise k.Stop("no-selected-passive-tool")
    node=current;history={};reachable=set();pending=False
    while node is not None:
        k.need(node not in reachable and len(history)<90,"cyclic-or-full-tool-history")
        item=slots.generation(node);rid=item["request_id"];target=slots.HOME/node
        plan=w.doc(w.read(target/slots.PPLAN,slots.MAX_PLAN))
        body,_=w.envelope(target/slots.APROOF,4096,keys["operation"],"operation")
        lp.approve_action(body,plan,now,reconcile=True)
        claim=slots.load_claim(rid)
        k.need(claim=={"kind":"gfctl-live-placement-claim/1","request_id":rid,
               "machine_sha256":item["machine_sha256"],"boot_sha256":item["boot_sha256"],"plan_sha256":node[4:],
               "approval_sha256":k.sha(body),"generation":node} and rid not in history,
               "tool-generation-and-claim-disagree")
        history[rid]=node;reachable.update((node,"claim-"+rid+".json"));node=plan["before"]
        k.need(node is None or w.match(w.GEN,node),"unknown-tool-predecessor")
    if progress is not None:reachable.update(("gen-"+progress,"claim-"+request+".json"))
    for p in slots.HOME.iterdir():
        if p.name.startswith(("gen-","claim-",".stage-",".switch-")) and p.name not in reachable:pending=True
    return current,state,history,pending


def _tool_idle(k,c,stage):
    from pathlib import Path
    ctl=c.Control()
    # A returned owner=v1 is still commissioned; even a surviving enrollment marker
    # or unconsumed signed stage transaction forbids a tool-only pointer change.
    blockers=(*k.MARKERS,ctl.entry,ctl.menu_journal,ctl.original_menu,ctl.incomplete,ctl.policy,ctl.state,
              ctl.files["control"],k.OP_DEST,k.OP_KIT,k.OP_DEST.parent/"gfctl-v2-operator.pending",
              Path("/usr/local/bin/gfctl-v2"),k.STARTUP_VOLUME,k.HOOK_TRUST.parent/"workload-mirror",
              *(k.STARTUP/n for n in k.STARTUP_NAMES),stage.INBOX/"approval.json",
              *(ctl.state.parent/n for n in ("gfctl-operator-enrollment.json","gfctl-operator-enrollment.json.sig",
                                            "gfctl-operator-publication.json","maintenance-active.json")))
    # lstat failures other than ENOENT, including unsafe/permission-denied paths, are not absence.
    for p in blockers:
        try:p.lstat()
        except FileNotFoundError:continue
        raise k.Stop("commissioned-enrolled-or-pending-no-passive-tool-switch")
    try:
        stage.safe_dir(stage.STAGING);k.need(not any(stage.STAGING.iterdir()),"pending-hook-stage-no-tool-switch")
    except FileNotFoundError:pass
    original=stage.stock();c.checked_alias(k.LEGACY_ALIAS,ctl.files["menu"],0,(stage.read(ctl.files["menu"],256<<10),))
    scheduler=c.scheduler_inventory()  # includes active systemd and queued at/batch transactions; unknown refuses
    k.need(k.hexval(scheduler,64),"tool-scheduler-unknown")
    return {"stock_sha256":k.sha(k.canonical(original)),"scheduler_sha256":scheduler}


def tool_phase(k,a,old,new,*,clock=time.time,checkpoint=lambda _:None):
    from io import BytesIO
    from zipfile import ZipFile
    oi,_,op=old;ni,_,np=new
    k.need(not any(os.path.lexists(p) for p in k.MARKERS)
           and k.read(k.SETUP,k.PARTS["setup"][2])==op["setup"]==np["setup"]
           and all(op[key]==np[key] for key in k.PARTS if key not in {"passive-package","hooks-material"}),
           "tool-bootstrap-or-protected-hook-differs")
    # Role separation and the fixed stock bootstrap precede executing any candidate module.
    pub=k.public(k.read(k.HOOK_TRUST/"publisher",512),"gf3-hook-publisher","gf3-same-host-managed-hooks-publisher-v1")
    rel=k.public(k.read(k.RELEASE,512),k.WHO,k.RELEASE_NS)
    k.need(pub!=rel,"release-and-hook-publisher-must-differ")
    for item,directory in ((old,k.INBOX.parent/"tool-previous"),(new,k.INBOX)):
        index,_,pt=item;body=pt["hooks-material"]
        k.verify(body,k.read(directory/"hooks-manifest.json.sig",2048),pub,"gf3-hook-publisher","gf3-same-host-managed-hooks-publisher-v1")
        m=k.document(body)
        k.need((m.get("source_commit"),m.get("source_tree"))==(index["source"],index["tree"]),"tool-hook-source-differs")
    om,nm=(k.document(pt["hooks-material"]) for pt in (op,np))
    k.need({p:v for p,v in om.items() if p not in {"source_commit","source_tree"}}==
           {p:v for p,v in nm.items() if p not in {"source_commit","source_tree"}},"protected-hooks-have-changed")
    # Never import candidate wheel code: use exact known bootstrap modules shared by the two packages.
    names=("live_wire","live_bundle","live_policy","live_slots","gfctl","gfctl.contracts","compatibility","observer","gfctl_tool_native")
    paths=("live_wire.py","live_bundle.py","live_policy.py","live_slots.py","gfctl/__init__.py","gfctl/contracts/__init__.py",
           "compatibility.py","observer.py","__main__.py")
    with ZipFile(BytesIO(op["passive-package"])) as oz,ZipFile(BytesIO(np["passive-package"])) as nz:
        native=[]
        for n,p in zip(names,paths):
            k.need(oz.namelist().count(p)==nz.namelist().count(p)==1 and
                   0<oz.getinfo(p).file_size==nz.getinfo(p).file_size<=65536,"tool-bootstrap-surface-differs")
            raw=oz.read(p);k.need(raw==nz.read(p),"tool-placement-engine-differs");native.append((n,raw))
    native.extend((("manifest",op["hooks-builder"]),("stage",op["hooks-stage"]),("gfctl_inspected_control",op["hooks-control"])))
    with k.captured_modules(native) as (w,b,lp,slots,_,__,___,____,entry,hm,stage,c):
        pair,expanded=_tool_pair(k,old,new,b)
        for manifest,pt in ((om,op),(nm,np)):
            mat=stage.material(pt["hooks-material"])
            k.need(mat==manifest and all(k.sha(pt["hooks-"+r])==mat["payload"][r]["sha256"] for r in hm.PAYLOAD),"tool-hooks-material-differs")
        keys,_=w.authorities();h=lp.host_facts();rid=getattr(a,"request",None)
        gen,st,history,pending=_tool_history(k,w,lp,slots,keys,int(clock()),rid)
        checked=(old if st["slot"]==pair["from"]["bundle_sha256"] else new)
        verified=k.checked_slot(w,lp,slots,checked[0],checked[2],h,int(clock()))
        k.need(verified.get("state")=="exact-runtime-verified","current-tool-is-neither-signed-kit")
        if a.action.startswith("managed-self-"):
            with k.captured_modules((("gfctl_inspected_operator",op["operator-entry"]),
                                     ("gfctl_inspected_entry_install",op["operator-installer"]))) as (launcher,installer):
                return installer.update_view(k,sys.modules[__name__],a,old,new,pair,expanded,w,b,lp,slots,stage,c,
                    launcher,keys,h,gen,st,history,pending,clock=clock,checkpoint=checkpoint)
        if a.action=="self-status":
            return {"result":"PENDING_DO_NOT_REPEAT" if pending else "VERIFIED_PASSIVE_TOOL_STATUS","scope":"passive-only",
                    "release":pair["from" if checked is old else "to"],"generation":gen,
                    "request_state":"terminal" if rid in history else "unresolved" if rid and os.path.lexists(slots.HOME/("claim-"+rid+".json")) else "not-recorded",
                    "writer_authorized":False,"activation_authorized":False,"writes":False}
        upgrade=a.action in ("self-update-plan","self-update")
        k.need(upgrade or a.action in ("self-rollback-plan","self-rollback"),"unknown-self-operation")
        action="upgrade" if upgrade else "tool-rollback";planning=a.action.endswith("-plan")
        start=pair["from" if upgrade else "to"];end=pair["to" if upgrade else "from"]
        k.need(not pending and rid not in history and checked is (old if upgrade else new)
               and (upgrade or st["previous_slot"]==end["bundle_sha256"]),"wrong-predecessor-or-unresolved-tool-operation")
        expires=a.expires if a.expires is not None else int(clock())+90
        sig=k.read(k.INBOX/"gfctl-live-r4.pyz.sig",2048);pkg=np["passive-package"];m,_=b.unpack(pkg)
        in_progress=[None]
        # Fixed ordered substrate locks + native persistent placement namespace flock in slots.apply.
        with stage.both_stock_locks() as held:
            baseline=_tool_idle(k,c,stage)
            def plan():
                held();k.need(_tool_idle(k,c,stage)==baseline,"host-or-scheduler-changed-before-tool-publish")
                at,row,terminal,dirty=_tool_history(k,w,lp,slots,keys,int(clock()),rid,in_progress[0])
                k.need(at==gen and row==st and not dirty and rid not in terminal,"unresolved-or-changed-passive-tool")
                fs=os.statvfs(slots.HOME)
                k.need(fs.f_bavail*fs.f_frsize>=(1<<30)+(expanded+len(pkg) if upgrade else 0)
                       and fs.f_favail>=4096+2300,"passive-tool-space-or-inodes-insufficient")
                ctx=entry.context(pkg,sig,m,action,observe=upgrade)
                p=slots.plan(ctx,action,rid,expires,int(clock()))
                k.need(p["target"]==end["bundle_sha256"] and p["installed_before"]==start["bundle_sha256"] and p["before"]==gen,
                       "different-native-tool-target")
                p["compatible_presentation"]={"scope":"uncommissioned-v1-passive-tool-only","package_pair":pair,
                    "effective_from":start["version"],"effective_to":end["version"],**baseline}
                held();return p,ctx
            p,ctx=plan();digest=k.sha(k.canonical(p))
            if planning:return {"result":"PASSIVE_TOOL_PLAN_ONLY","plan":p,"plan_sha256":digest,"operation_proposal":operation_proposal(k,p,int(clock())),"writes":False,"writer_authorized":False}
            k.need(a.confirm==digest,"operator-digest-not-exact")
            def recheck():
                q,ctx=plan();raw,sg=w.envelope(lp.APPROVAL,4096,ctx["keys"]["operation"],"operation")
                lp.approve_action(raw,q,int(clock()));return q,ctx,raw,sg
            q,ctx,raw,sg=recheck()
            def step(label):
                if label=="claimed":in_progress[0]=digest
                checkpoint(label)
            out=slots.apply((q,ctx),raw,sg,digest,recheck,lambda:int(clock()),checkpoint=step)
            held()
            k.need(out["slot"]==end["bundle_sha256"] and out["request_id"]==rid
                   and slots.inspect_current()[0]=="gen-"+digest,"unknown-tool-outcome-use-self-status")
            return dict(out,version=end["version"],managed_console_updated=False)
