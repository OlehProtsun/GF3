"""Fixed terminal-only same-host operator. No sudo, shell, command discovery or generic argv."""
from __future__ import annotations

import fcntl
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
STATUS = {"kind", "owner", "generation", "active", "operation_state"}
PENDING = {"running", "live-intent"}
TERMINAL = {"deploy-recovered","release-completed", "no-live-intent", "refused-before-live-intent"}
RESULT = TERMINAL | PENDING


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
    need(type(value) is dict and STATUS <= value.keys()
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
    need(type(value) is dict and value.keys() == STATUS)
    return verified_status(value)


def plan(request):
    current = status()
    need(current["owner"] == "v2" and current["active"] is None)
    return reviewed_plan(_json_gate("plan",request),request,int(time.time()))


@dataclass(frozen=True)
class DeployReceipt:
    """One typed historical ledger record, not proof of the current deployment."""
    request: str
    target: str
    generation: int
    boot: str
    issued: int
    approval: str
    phase: str

    @property
    def terminal(self):
        return self.phase in TERMINAL


def reviewed_receipt(value, request):
    need(exact(request,32))
    value = verified_status(value)
    need(value.keys() == STATUS | {"request"})
    row = value["request"]
    need(type(row) is dict and row.keys() == RECEIPT and row["action"] == "deploy"
         and exact(row["target"],40)
         and type(row["generation"]) is int and 1 <= row["generation"] <= value["generation"]
         and type(row["boot"]) is str and UUID.fullmatch(row["boot"])
         and row["boot"] != "00000000-0000-0000-0000-000000000000"
         and type(row["issued"]) is int and 0 < row["issued"] < 2**53
         and exact(row["approval"],64) and type(row["status"]) is str and row["status"] in RESULT)
    active = value["active"] == request
    needs_v2 = row["generation"] == value["generation"]
    need(active == (row["status"] in PENDING)
         and (not active or needs_v2) and (not needs_v2 or value["owner"] == "v2"))
    # Control resolves the exact argv request key and validates the whole
    # installed ledger. No latest-success inference, status cache or file probe.
    return DeployReceipt(request, row["target"], row["generation"], row["boot"],
                         row["issued"], row["approval"], row["status"])


def inspect_receipt(request):
    """Fixed root terminal, one exact status query, no plan/apply and no replay."""
    need(exact(request,32))
    return reviewed_receipt(_json_gate("status",request), request)


def readback(review):
    doc = review.plan
    row = inspect_receipt(doc["request"])
    need((row.target, row.generation, row.boot, row.issued, row.approval) ==
         (doc["target"], doc["generation"], doc["boot"], doc["issued"], review.approval))
    return row.phase


VIEW_HOME=Path("/opt/gfctl-v2-live-tool")
_tool_lease=None

def _verify_view_fd(fd):
    need(type(fd) is int and fd>=3 and fcntl.fcntl(fd,fcntl.F_GETFD)&fcntl.FD_CLOEXEC)
    st=os.fstat(fd)
    need(stat.S_ISDIR(st.st_mode) and st.st_uid==st.st_gid==0 and not st.st_mode&0o022 and os.path.samestat(st,VIEW_HOME.lstat()))
    # Linux fdinfo identifies the lock on THIS open file description, not another opener of the same inode.
    with open(f"/proc/self/fdinfo/{fd}","rb",buffering=0) as f:
        rows=f.read(4097)
    need(len(rows)<=4096)
    locks=[line.split() for line in rows.splitlines() if line.startswith(b"lock:")]
    need(len(locks)==1 and len(locks[0])==9 and locks[0][2:5]==[b"FLOCK",b"ADVISORY",b"READ"]
         and locks[0][5]==str(os.getpid()).encode() and locks[0][7:]==[b"0",b"EOF"])
    device=locks[0][6].split(b":")
    need(len(device)==3 and (int(device[0],16),int(device[1],16),int(device[2]))==(os.major(st.st_dev),os.minor(st.st_dev),st.st_ino))

def bind_tool_lease(fd,recheck):
    """Only the fixed verified launcher supplies its already-held shared file description, never an argv/env fd."""
    global _tool_lease
    need(_tool_lease is None and callable(recheck))
    recheck();_verify_view_fd(fd);_tool_lease=(fd,recheck)

def _retained_view():
    need(_tool_lease is not None)
    fd,recheck=_tool_lease
    recheck();_verify_view_fd(fd)
    return fd

def _terminal_prepare(doc, approval):
    # A real foreground terminal runs the already installed stock confirmation.
    # No piping a yes/approve, subprocess kill timeout, or detached shell.
    process = subprocess.Popen([PYTHON,"-I","-S","-B",str(PREPARER),"--same-host-deploy",doc["target"],
                                "--request",doc["request"],"--issued",str(doc["issued"]),"--confirm",approval],
                               env=ENV,cwd="/",pass_fds=(_retained_view(),))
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
