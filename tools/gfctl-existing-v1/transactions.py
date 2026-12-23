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
