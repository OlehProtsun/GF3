"""Internal root lifecycle lease bridge, not an installed command or a source of workload proof."""
from __future__ import annotations

from dataclasses import dataclass
import re
import time

from gfctl.adapters import single_host_lifecycle as native
from gfctl.core.lab import Blocked, Recovery


PROOF_KIND = "gfctl-v2-qualified-same-host-release-workload/1"
PROOF_FIELDS = {"kind", "phase", "boot", "native_sha256", "state_sha256", "container", "image",
                "revision", "app_state", "nginx_id", "nginx_image", "network_id", "guard_contract_sha256",
                "writer_ids", "expected_ef", "actual_ef", "expected_schema", "actual_schema", "observed", "expires"}
STABLE = {"boot", "container", "image", "revision", "nginx_id", "nginx_image", "network_id",
          "guard_contract_sha256", "actual_ef", "actual_schema"}
ACTIONS = {"app-start": "start", "app-stop": "stop", "app-restart": "restart"}
MANAGED_KIND = "gfctl-v2-qualified-single-host-app-state/2"
MANAGED_FIELDS = PROOF_FIELDS | {"runtime_sha256", "stop_seal"}
ENVELOPE = {"plan", "native"}
RESULT = {"kind", "request_id", "action", "state", "native_readback_sha256",
          "image_unchanged", "database_inode_unchanged", "network_or_guard_changed_by_adapter"}

class RenewBeforeStop(Blocked):
    """Specific refusal before the fixed Stop effect; never a recovery/retry command."""


def require(ok, message):
    if not ok:
        raise Blocked(message)


def sha(value):
    return type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def checked_native(plan):
    require(type(plan) is dict and set(plan) == native.PLAN, "malformed native lifecycle plan")
    checked = native.review(plan["action"], plan["request_id"], plan["before"], now=plan["issued"])
    require(checked == plan, "native lifecycle plan differs from its fixed typed action")
    return checked


def observation(plan, current, phase, read_verified_workload, clock):
    # This provider is fixed by the future enrolled server, NOT by any request.
    # It must verify a separate purpose-bound signed workload receipt and fresh
    # local writer/SQLite/release readback. A tool placement or cache is not proof.
    require(callable(read_verified_workload), "no independently verified lifecycle workload provider")
    doc = read_verified_workload(plan, current, phase)
    now = int(clock())
    modern = type(doc) is dict and set(doc)==MANAGED_FIELDS and doc["kind"]==MANAGED_KIND
    require(type(doc) is dict and (modern or (set(doc)==PROOF_FIELDS and doc["kind"]==PROOF_KIND))
            and doc["phase"] == phase and doc["native_sha256"] == native.digest(plan)
            and doc["state_sha256"] == native.digest(current)
            and all(doc[key] == current[key] for key in ("boot", "container", "image", "revision"))
            and doc["app_state"] == current["state"]
            and sha(doc["nginx_id"]) and doc["nginx_id"] != current["container"] and sha(doc["network_id"])
            and type(doc["nginx_image"]) is str and doc["nginx_image"].startswith("sha256:")
            and sha(doc["nginx_image"][7:]) and sha(doc["guard_contract_sha256"])
            and type(doc["writer_ids"]) is list
            and doc["writer_ids"] == ([current["container"]] if current["state"] == "running" else [])
            and sha(doc["expected_ef"]) and doc["actual_ef"] == doc["expected_ef"]
            and sha(doc["expected_schema"]) and doc["actual_schema"] == doc["expected_schema"]
            and type(doc["observed"]) is type(doc["expires"]) is int
            and plan["issued"] <= doc["observed"] <= now < doc["expires"]
            and (phase == "after" or now < plan["expires"])
            and 0 < doc["expires"] - doc["observed"] <= 20,
            "no fresh exact same-host release, EF, Nginx/network or exclusive-writer proof")
    if modern:
        require(sha(doc["runtime_sha256"]) and (sha(doc["stop_seal"]) if current["state"]=="exited"
                    else doc["stop_seal"] is None),"incomplete stopped or running workload witness")
    stable = STABLE | ({"runtime_sha256"} if modern else set())
    return (native.digest({k: v for k, v in doc.items() if k not in {"observed", "expires"}}),
            native.digest({k: doc[k] for k in stable}),doc.get("stop_seal"))


def workload_hash(plan, current, phase, read_verified_workload, clock):
    return observation(plan,current,phase,read_verified_workload,clock)[:2]


def stop_receipt(request, approval, seal):
    require(type(request) is str and native.REQ.fullmatch(request) and sha(approval) and sha(seal),
            "invalid managed Stop data receipt")
    return native.digest({"kind":"gfctl-v2-completed-graceful-stop/1","request":request,
                          "approval":approval,"drained_data_and_runtime":seal})


def require_stop_origin(root,seal):
    # No guessing based on 'exited', a point-in-time backup, or an earlier
    # generation. Bind the latest clean exit and final committed files, even
    # across a reboot. Release/boot checks on the NEW action remain required.
    matching=[rid for rid,op in root["requests"].items() if op["action"]=="app-stop" and
              op["generation"]==root["generation"] and op["status"]=="lifecycle-completed" and
              op["result_sha256"]==stop_receipt(rid,op["approval"],seal)]
    require(len(matching)==1,"no unique completed v2 Stop matches these exact data and container")
    return matching[0]  # terminal request ID only; neither authority nor an instruction to replay


@dataclass(frozen=True)
class WithHeldLocks:
    """Internal LAB trust lane can bind its fixed reader to the real held flocks."""
    read: object


def fixed_reader(control,fds,reader):
    if type(reader) is WithHeldLocks:
        return lambda p,c,phase:reader.read(control,p,c,phase,fds=fds)
    if reader is not None:
        return reader
    from gfctl.adapters.single_host_lifecycle_admission import read_managed_workload
    return lambda p,c,phase:read_managed_workload(control,p,c,phase,fds=fds)


def plan_operation(control, action, request, read_verified_workload=None, *, now=time.time, current=None):
    require(action in ACTIONS, "unsupported same-host lifecycle action")
    with control.app_locks() as fds:
        read_verified_workload = fixed_reader(control,fds,read_verified_workload)
        root = control.load()
        require(root["owner"] == "v2" and root["active"] is None,
                "v2 does not have idle lifecycle authority")
        before = (current or native.read_current)()
        native_plan = native.review(ACTIONS[action], request, before, now=int(now()))
        require(before["boot"] == control.boot_id(), "native lifecycle state is not from this boot")
        witness, _, seal = observation(native_plan, before, "before", read_verified_workload, now)
        if seal is not None: require_stop_origin(root,seal)
        plan = control.app_plan(root, action, request, native.digest(native_plan), witness,
                                native_plan["issued"], native_plan["expires"], fds=fds)
        return {"plan": plan, "native": native_plan}


def apply_operation(control, envelope, approval, read_verified_workload=None, *, now=time.time,
                    current=None, health=None):
    require(type(envelope) is dict and set(envelope) == ENVELOPE and type(envelope["plan"]) is dict,
            "missing exact lifecycle approval envelope")
    native_plan = checked_native(envelope["native"])
    native_sha = native.digest(native_plan)
    plan = envelope["plan"]
    action = "app-" + native_plan["action"]
    request = native_plan["request_id"]
    issued, expires = native_plan["issued"], native_plan["expires"]
    require(plan.get("action") == action and plan.get("target") == native_sha and
            plan.get("request") == request and plan.get("issued") == issued and plan.get("expires") == expires
            and sha(approval) and native.digest(plan) == approval, "mismatched lifecycle consent or stock target")
    with control.app_locks() as fds:
        read_verified_workload = fixed_reader(control,fds,read_verified_workload)
        read = current or native.read_current
        receipt = control.app_receipt(request, action, native_sha, issued, approval, fds=fds)
        if receipt is not None:
            return {"replayed_readback": True, "receipt": receipt}
        root = control.load()
        require(root["owner"] == "v2" and root["active"] is None,
                "v2 does not have idle lifecycle authority")
        before = read()
        require(before == native_plan["before"] and before["boot"] == control.boot_id(),
                "existing app state or boot changed since review")
        witness, stable, seal = observation(native_plan, before, "before", read_verified_workload, now)
        if seal is not None: require_stop_origin(root,seal)
        checked = control.app_plan(root, action, request, native_sha, witness, issued, expires, fds=fds)
        require(checked == plan, "live lifecycle proof changed after review")
        control.app_begin(checked, approval, fds=fds)
        result_sha = None

        def durable_effect(bound_request, bound_native_sha):
            require(bound_request == request and bound_native_sha == native_sha
                    and native.digest(native_plan) == native_sha and int(now()) < expires,
                    "lifecycle effect not bound to the exact approved request")
            require(workload_hash(native_plan, before, "before", read_verified_workload, now) == (witness, stable)
                    and int(now()) < expires,
                    "verified lifecycle workload changed before its effect")
            control.app_effect(request, action, native_sha, approval, fds=fds)

        try:
            # LAB may supply only its validated reader/health; the fixed native
            # mutator is never supplied by a caller, CLI, environment or ticket.
            opts = {}
            if current is not None: opts["current"]=current
            if health is not None: opts["health"]=health
            result = native.apply(native_plan,native_sha,durable_effect,**opts)
            if not (type(result) is dict and set(result) == RESULT
                    and result["kind"] == "gfctl-v2-same-host-lifecycle-result/1"
                    and result["request_id"] == request and result["action"] == native_plan["action"]
                    and result["state"] == native.ACTIONS[result["action"]][1]
                    and sha(result["native_readback_sha256"]) and result["image_unchanged"] is True and result["database_inode_unchanged"] is True
                    and result["network_or_guard_changed_by_adapter"] is False):
                raise Recovery("lifecycle terminal readback is not verified")
            after = read()
            if (not native.result_matches(native_plan["action"], before, after)
                    or native.digest(after) != result["native_readback_sha256"]):
                raise Recovery("existing app no longer matches the admitted lifecycle result")
            after_full, after_stable, closed = observation(native_plan,after,"after",read_verified_workload,now)
            if after_stable != stable:
                raise Recovery("Nginx, Guard, network, EF history or schema changed across lifecycle")
            result_sha = (stop_receipt(request,approval,closed) if closed is not None
                          else native.digest({"result": result, "workload_sha256": after_full}))
        finally:
            receipt = control.app_finish(request, result_sha, fds=fds)
        return {"replayed_readback": False, "receipt": receipt, "result": result}
