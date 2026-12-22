"""Fixed terminal-only same-host operator. No sudo, shell, command discovery or generic argv."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
from dataclasses import dataclass

from gfctl.adapters.installed_identity import trusted_file
from gfctl.core.lab import Blocked


REVIEW = Path("/etc/gfctl/same-host-release-review.json")
GATE = Path("/usr/local/libexec/gf3/gf3_same_host_control.py")
PREPARER = Path("/usr/local/libexec/gf3/gf3_prepare_release.py")
PYTHON = "/usr/bin/python3"
KIND = "gf3-same-host-control-v1"
ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "HOME": "/root"}
HEX = {n: re.compile(r"[a-f0-9]{%d}" % n) for n in (32, 40, 64)}
UUID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")
PLAN = {"kind", "request", "action", "owner", "generation", "review", "ledger_sha256",
        "boot", "workload_sha256", "target", "issued", "expires", "ci"}
RECEIPT = {"action", "target", "generation", "boot", "issued", "approval", "status"}
RESULT = {"release-completed", "no-live-intent", "refused-before-live-intent", "running", "live-intent"}


def need(ok):
    if not ok:
        raise Blocked("No verified current same-host Deploy admission")


def exact(value, n):
    return type(value) is str and HEX[n].fullmatch(value) is not None


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def pairs(rows):
    out = {}
    for key, value in rows:
        need(key not in out)
        out[key] = value
    return out


def root_terminal():
    need(sys.platform == "linux" and os.geteuid() == os.getuid() == 0
         and sys.stdin.isatty() and sys.stdout.isatty())


def verify_tools():
    root_terminal()
    try:
        # Match the separately reviewed stock engine's exact tooling. The
        # launched helper subsequently revalidates the full profile and lease.
        need(stat.S_IMODE(REVIEW.lstat().st_mode) == 0o600)
        reviewed = json.loads(trusted_file(REVIEW,8192), object_pairs_hook=pairs)
        need(type(reviewed) is dict and reviewed.get("engine") == "gf3-stock-same-host-release-v1"
             and type(reviewed.get("sha256")) is dict)
        for key, path in (("control", GATE), ("prepare", PREPARER)):
            actual = hashlib.sha256(trusted_file(path, 2 << 20)).hexdigest()
            need(actual == reviewed["sha256"].get(key))
    except (OSError,ValueError,TypeError):
        raise Blocked("No verified current same-host Deploy admission") from None


def verified_status(value):
    need(type(value) is dict and {"kind","owner","generation","active","operation_state"} <= set(value)
         and value.get("kind") == KIND and value.get("owner") in ("v1","v2")
         and type(value.get("generation")) is int and 0 <= value["generation"] <= 4096
         and (value.get("active") is None or exact(value.get("active"),32))
         and value.get("operation_state") == ("idle" if value["active"] is None else "running-or-unresolved"))
    return value


@dataclass(frozen=True)
class Review:
    body: bytes
    approval: str

    @property
    def plan(self):
        return json.loads(self.body, object_pairs_hook=pairs)


def reviewed_plan(value, request, now):
    need(type(value) is dict and set(value) == {"plan","confirmation"} and exact(request,32))
    doc, proof = value["plan"], value["confirmation"]
    need(type(doc) is dict and set(doc) == PLAN and doc["kind"] == KIND + "-plan"
         and doc["request"] == request and doc["action"] == "deploy" and doc["owner"] == "v2"
         and exact(doc["target"],40) and type(doc["boot"]) is str and UUID.fullmatch(doc["boot"])
         and all(exact(doc[k],64) for k in ("review","ledger_sha256","workload_sha256"))
         and type(doc["generation"]) is int and 1 <= doc["generation"] <= 4096
         and type(doc["issued"]) is type(doc["expires"]) is int
         and 0 <= doc["issued"] <= now < doc["expires"] and doc["expires"] - doc["issued"] == 300
         and type(doc["ci"]) is dict and set(doc["ci"]) == {"run","attempt"}
         and all(type(n) is int and 0 < n < 2**63 for n in doc["ci"].values()))
    data = canonical(doc)
    need(exact(proof,64) and hashlib.sha256(data).hexdigest() == proof)
    return Review(data,proof)


def _json_gate(verb, request=None):
    verify_tools()
    if verb == "status":
        command = ["status"] if request is None else ["status","--request",request]
    elif verb == "plan":
        need(exact(request,32))
        command = ["plan","deploy","--request",request]
    else:
        raise Blocked("Only fixed stock Deploy review and readback are available")
    if request is not None:
        need(exact(request,32))
    try:
        run = subprocess.run([PYTHON,"-I","-S","-B",str(GATE),*command], env=ENV, cwd="/",
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, timeout=110 if verb=="plan" else 10, check=False)
        need(run.returncode == 0 and 1 <= len(run.stdout) <= 8192)
        return json.loads(run.stdout, object_pairs_hook=pairs)
    except (OSError,ValueError,TypeError,subprocess.SubprocessError):
        raise Blocked("Stock Deploy review or readback is not verified") from None


def status():
    value = _json_gate("status")
    need(type(value) is dict and set(value) == {"kind","owner","generation","active","operation_state"})
    return verified_status(value)


def plan(request):
    current = status()
    need(current["owner"] == "v2" and current["active"] is None)
    return reviewed_plan(_json_gate("plan",request),request,int(time.time()))


def readback(review):
    doc = review.plan
    value = verified_status(_json_gate("status",doc["request"]))
    need(set(value) == {"kind","owner","generation","active","operation_state","request"})
    receipt = value.get("request")
    need(type(receipt) is dict and set(receipt) == RECEIPT and receipt["status"] in RESULT
         and receipt["action"] == "deploy" and receipt["target"] == doc["target"]
         and type(receipt["generation"]) is int and receipt["generation"] == doc["generation"]
         and receipt["boot"] == doc["boot"] and receipt["issued"] == doc["issued"]
         and receipt["approval"] == review.approval
         and (value["active"] == doc["request"]) == (receipt["status"] in {"running","live-intent"}))
    return receipt["status"]


def _terminal_prepare(doc, approval):
    # A real foreground terminal runs the already installed stock confirmation.
    # No piping a yes/approve, subprocess kill timeout, or detached shell.
    process = subprocess.Popen([PYTHON,"-I","-S","-B",str(PREPARER),"--same-host-deploy",doc["target"],
                                "--request",doc["request"],"--issued",str(doc["issued"]),"--confirm",approval],
                               env=ENV,cwd="/")
    while True:
        try:
            return process.wait()
        except KeyboardInterrupt:
            # The terminal also interrupts the foreground stock preparer; let
            # that program handle its own child and wait for durable readback.
            continue


def apply(review, typed_sha):
    need(type(review) is Review)
    doc = review.plan
    reviewed_plan({"plan":doc,"confirmation":review.approval},doc.get("request"),int(time.time()))
    need(type(typed_sha) is str and typed_sha == doc["target"])
    current = status()
    need(current["owner"] == "v2" and current["generation"] == doc["generation"] and current["active"] is None)
    verify_tools()
    try:
        _terminal_prepare(doc,review.approval)
    except (OSError,subprocess.SubprocessError):
        return "unknown"
    try:
        return readback(review)
    except (Blocked,OSError,ValueError,TypeError):
        return "unknown"  # A child exit code is never proof of a release outcome.
