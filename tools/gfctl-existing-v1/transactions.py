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
            if a.action=="cold-challenge":
                return cm.challenge(a.request,int(clock()))
            k.need(a.action=="cold-publish","unknown-cold-step")
            return cm.apply(a.request,a.confirm,clock=clock)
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

def mirror_phase(k,a,index,kit_hash,parts,report,clock):
    """Dedicated, expiring, single-host site authorization; neither a passive nor a cold grant."""
    mscope="gfctl-v2-existing-v1-mirror-change-v1"
    who="gf3-hook-site"
    inc=report["hooks"]["installed"]
    k.need(inc.get("state")=="same-controller-idle" and inc.get("owner")=="v1" and inc.get("active") is False
           and inc.get("current_ingress")=="verified" and report["operator"].get("state")=="exact-operator-entry-verified",
           "commissioned-v1-and-signed-console-required")
    verb="withdraw" if "withdraw" in a.action else "place";planning=a.action.endswith("-plan")
    k.need(a.action in ("mirror-plan","mirror-place","mirror-withdraw-plan","mirror-withdraw") and k.hexval(a.request,32),
           "unknown-mirror-phase")
    with k.captured_modules((("gfctl_mirror_control",parts["hooks-control"]),("gfctl_fixed_mirror",parts["mirror-worker"]))) as (c,m):
        ctl=c.Control()
        with ctl.both_locks(switching=True):
            state=ctl.load();ctl.maintenance_idle();ctl.menu_idle();ingress=ctl.ingress()
            k.need(state["owner"]=="v1" and state["active"] is None and k.hexval(ingress,64),"idle-v1-required-for-mirror-setup")
            def facts(issued):
                d=m.enrollment("gf3-data",parts["mirror-worker"])
                return {"kind":"gfctl-existing-v1-signed-mirror-change/1","scope":"one-fixed-readonly-view-"+verb,
                        "request":a.request,"kit":kit_hash,"source":index["source"],"boot":ctl.boot_id(),
                        "control_review":state["review"],"control_generation":state["generation"],"ingress":ingress,
                        "issued":issued,"expires":issued+300,"enrollment":d}
            if planning:
                return facts(int(clock()))
            # Supplies signature only; cannot introduce a new public key, argv, path, source name, or service.
            inbox=k.HOOK_TRUST.parent/"inbox"/"workload-mirror"
            signed=k.read(inbox/"action.json",8192);sig=k.read(inbox/"action.json.sig",2048)
            grant=k.document(signed)
            key=k.public(k.read(k.HOOK_TRUST/"site",512),who,"gf3-same-host-managed-hooks-site-v1")
            k.verify(signed,sig,key,who,mscope)
            def authorize():
                now=int(clock())
                k.need(type(grant.get("issued")) is int and grant==facts(grant["issued"]) and 0<grant["issued"]<=now<grant["expires"]
                       and k.sha(signed)==a.confirm and ctl.ingress()==ingress and ctl.load()==state
                       and not any(os.path.lexists(p) for p in k.MARKERS),"expired-or-different-readonly-mirror-approval")
            authorize();doc=grant["enrollment"];helper=parts["mirror-worker"]
            if verb=="place":
                m._place_files(doc,helper);m.systemctl("daemon-reload");m.systemd_ready();authorize()
                m.systemctl("start",m.SERVICE)
                k.need(m.systemctl("is-active",m.SERVICE)==b"active","read-only-view-service-not-active")
                result=m.verify_view(doc)
            else:
                # An unknown independent mount is neither stopped nor unmounted.
                m._exact(doc,helper)
                if m.mounts_at(m.ROOT) or os.path.lexists(m.RECEIPT):m.verify_view(doc)
                m.systemd_ready();authorize();m.systemctl("stop",m.SERVICE);m._withdraw_files(doc,helper)
                m.systemctl("daemon-reload")
                k.need(not any(os.path.lexists(p) for p in (m.CONFIG,m.HELPER,m.UNITFILE,m.LINK,m.ROOT)),"mirror-withdraw-incomplete")
                result={"view_removed":True}
            k.need(ctl.load()==state,"unexpected-owner-state-read-status")
            return {"result":"FIXED_READONLY_MIRROR_"+verb.upper()+"_VERIFIED","writer_authorized":False,
                    "handover":False,"owner":"v1","evidence":result}
