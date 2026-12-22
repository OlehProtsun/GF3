#!/usr/bin/env python3
"""Root-only, opt-in ownership of the reviewed same-host GF3 release paths."""

import argparse
from contextlib import contextmanager, ExitStack
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import tempfile
import time
from types import ModuleType


POLICY = Path("/etc/gfctl/same-host-release-review.json")
STATE = Path("/var/lib/gf3-deploy/gfctl-same-host-control.json")
PREPARE = STATE.parent / "gfctl-prepare.lock"
DEPLOY = Path("/run/lock/gf3-prod-deploy.lock")
FILES = {
    "menu": Path("/opt/gf/ops/gfctl"),
    "prepare": Path("/usr/local/libexec/gf3/gf3_prepare_release.py"),
    "engine": Path("/usr/local/libexec/gf3/gf3_release.py"),
    "maintenance": Path("/usr/local/libexec/gf3/gf3_maintenance.py"),
    "control": Path("/usr/local/libexec/gf3/gf3_same_host_control.py"),
}
LABS = (Path("/etc/gfctl-disposable.json"), Path("/etc/gfctl-v2/disposable-lab.json"),
        Path("/etc/gfctl-r4/disposable-v1.json"))
MACHINE = Path("/etc/machine-id")
BOOT = Path("/proc/sys/kernel/random/boot_id")
ENGINE = "gf3-stock-same-host-release-v1"
SCHEMA = "gf3-same-host-control-v1"
SWITCH = {"activate-v2": ("v1", "v2"), "return-v1": ("v2", "v1")}
APPS = {"app-start": "start", "app-stop": "stop", "app-restart": "restart"}
BACKUP = "backup-local"
REQUESTS = {*SWITCH, *APPS, BACKUP, "deploy", "legacy-prepare", "legacy-engine"}
PHASES = {"running", "live-intent", "applied", "release-completed", "lifecycle-completed", "backup-completed", "backup-not-published",
          "no-live-intent", "refused-before-live-intent"}
RUNTIME = {"running", "live-intent"}
MUTATIONS = {"deploy", "maintenance-deploy", "rollback"}
MAX_RECEIPTS = 4096
MAX_LEDGER = 2 << 20
MAX_AGE = 300
FD_ENV = "GF3_HANDOFF_PREPARE_FD"
REQ_ENV = "GF3_HANDOFF_REQUEST"


class Refused(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise Refused(message)


def matches(value, length):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{%d}" % length, value) is not None


def canonical(doc):
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def digest(doc):
    return hashlib.sha256(canonical(doc)).hexdigest()


def pairs(rows):
    out = {}
    for key, value in rows:
        require(key not in out, "duplicate control record field")
        out[key] = value
    return out


def decode(raw):
    return json.loads(raw, object_pairs_hook=pairs)


def trusted_directory(path, uid, *, sticky_lock=False):
    require(path.is_absolute() and ".." not in path.parts, "fixed control directory required")
    for p in (path, *path.parents):
        info = p.lstat()
        sticky = sticky_lock and p in {path, Path("/tmp")} and bool(info.st_mode & stat.S_ISVTX)
        require(stat.S_ISDIR(info.st_mode) and info.st_uid in {0, uid}
                and (not info.st_mode & 0o022 or sticky), "untrusted same-host control directory")


def stamp(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid, info.st_nlink,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def sealed_read(path, uid, limit, *, private=False):
    trusted_directory(path.parent, uid)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as stream:
        s = os.fstat(fd)
        require(stat.S_ISREG(s.st_mode) and s.st_uid == uid and s.st_nlink == 1
                and not s.st_mode & 0o022 and (not private or stat.S_IMODE(s.st_mode) == 0o600)
                and 0 < s.st_size <= limit, "unsafe same-host control input")
        raw = stream.read(limit + 1)
        require(len(raw) == s.st_size and stamp(os.fstat(fd)) == stamp(s) == stamp(path.lstat()),
                "same-host control input changed during read")
        return raw


def protected_lock(path, uid):
    trusted_directory(path.parent, uid, sticky_lock=True)
    fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        verify_lock(path, fd, uid)
    except BaseException:
        os.close(fd)
        raise
    return fd


def verify_lock(path, fd, uid):
    info, named = os.fstat(fd), path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == uid and info.st_nlink == 1
            and not info.st_mode & 0o022 and stamp(info) == stamp(named),
            "legacy lock inode differs from the verified root-owned file")


def take_lock(fd):
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        raise Refused("legacy prepare/deploy or Guard is busy; no change") from exc


@contextmanager
def locked(path, uid):
    fd = protected_lock(path, uid)
    try:
        take_lock(fd)
        verify_lock(path, fd, uid)
        yield fd
    finally:
        os.close(fd)


def verify_held(path, fd, uid):
    # A reopened descriptor is not equivalent to the locked open file description.
    probe = protected_lock(path, uid)
    try:
        verify_lock(path, fd, uid)
        try:
            fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            take_lock(fd)
            verify_lock(path, fd, uid)
            return
        raise Refused("expected an inherited, held legacy lock")
    finally:
        os.close(probe)


def write_state(path, value):
    data = canonical(value) + b"\n"
    require(len(data) <= MAX_LEDGER, "same-host control ledger is full")
    fd, pending = tempfile.mkstemp(dir=path.parent, prefix=".gfctl-handoff-")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(pending, path)
        directory = os.open(path.parent, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(pending).unlink(missing_ok=True)


class Control:
    # Production callers use the fixed defaults. Tests supply a private fixture via Python, not argv/env.
    def __init__(self, *, uid=0, policy=POLICY, state=STATE, prepare=PREPARE, deploy=DEPLOY,
                 files=None, labs=LABS, machine=MACHINE, boot=BOOT, now=time.time, workload=None, candidate=None):
        self.uid, self.policy, self.state = uid, policy, state
        self.prepare, self.deploy = prepare, deploy
        self.files, self.labs = FILES if files is None else files, labs
        self.machine, self.boot, self.now = machine, boot, now
        self.workload = self.stock_workload if workload is None else workload
        self.candidate = self.stock_candidate if candidate is None else candidate

    def reviewed_tools(self):
        require(os.geteuid() == self.uid, "same-host root authority required")
        require(not any(os.path.lexists(p) for p in self.labs), "disposable LAB cannot enroll the same-host adapter")
        expected = decode(sealed_read(self.policy, self.uid, 8192, private=True))
        machine = sealed_read(self.machine, self.uid, 64).decode("ascii").strip()
        require(matches(machine, 32), "unknown same-host machine identity")
        machine_hash = hashlib.sha256(("gf3-same-host-release-v1:" + machine).encode("ascii")).hexdigest()
        require(type(expected) is dict and set(expected) == {"schema", "engine", "machine_sha256", "source", "sha256"}
                and expected["schema"] == 1 and type(expected["schema"]) is int and expected["engine"] == ENGINE
                and expected["machine_sha256"] == machine_hash and matches(expected["source"], 40)
                and type(expected["sha256"]) is dict and set(expected["sha256"]) == set(FILES),
                "missing or unsupported separately reviewed same-host engine")
        raw = {}
        for key, path in self.files.items():
            raw[key] = sealed_read(path, self.uid, 2 << 20)
            require(hashlib.sha256(raw[key]).hexdigest() == expected["sha256"][key],
                    "installed stock control path differs from review")
        return digest(expected), raw

    def stock_preparer(self):
        # Only the pinned stock source is executed; callers choose fixed reader functions below.
        _, raw = self.reviewed_tools()
        preparer = ModuleType("_gfctl_stock_workload_reader")
        preparer.__file__ = str(self.files["prepare"])
        exec(compile(raw["prepare"], preparer.__file__, "exec"), preparer.__dict__)
        release = preparer.release
        release.ENV = {"PATH": preparer.SYSTEM_PATH, "HOME": "/root", "LC_ALL": "C",
                       "DOCKER_HOST": "unix:///var/run/docker.sock", "GIT_TERMINAL_PROMPT": "0"}
        return preparer

    def stock_candidate(self, target):
        preparer = self.stock_preparer()
        try:
            current_tip = preparer.public_tip()
            require(target is None or target == current_tip, "canonical PROD2 tip differs from the reviewed request")
            run, attempt = preparer.verify_ci(current_tip)
            return current_tip, run, attempt
        except preparer.release.ReleaseError as exc:
            raise Refused("no confirmed latest canonical PROD2 push CI for the exact target") from exc

    def stock_workload(self):
        preparer = self.stock_preparer()
        release = preparer.release
        try:
            head = preparer.check_checkout()
            bundle, manifest = preparer.active_release()
            baseline = release.topology()
            app, nginx = release.container("gf3-app"), release.container("nginx")
            preparer.verify_health(head, baseline, preparer.read_approval()[2])
            require(preparer.active_release() == (bundle, manifest) and preparer.check_checkout() == head
                    and release.topology() == baseline
                    and app["Config"]["Labels"].get("org.opencontainers.image.revision") == head
                    and all(matches(current["Id"], 64) and current["Id"] == old["Id"]
                            and current["Image"] == old["Image"] and
                            type(current["Image"]) is str and current["Image"].startswith("sha256:")
                            and matches(current["Image"][7:], 64)
                            for current, old in ((release.container("gf3-app"), app),
                                                 (release.container("nginx"), nginx))),
                    "existing GF3 release, topology or container identity changed during review")
            return digest({"head": head, "topology": baseline, "app": [app["Id"], app["Image"]],
                           "nginx": [nginx["Id"], nginx["Image"]]})
        except (release.ReleaseError, OSError, ValueError, KeyError, TypeError, AttributeError,
                subprocess.TimeoutExpired) as exc:
            if isinstance(exc, Refused):
                raise
            raise Refused("existing stock GF3 checkout, topology, HTTPS/DB or Guard is not healthy") from exc

    def boot_id(self):
        value = self.boot.read_text(encoding="ascii").strip()
        require(re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", value) is not None,
                "same-host boot identity unavailable")
        return value

    def load(self):
        review, _ = self.reviewed_tools()
        data = decode(sealed_read(self.state, self.uid, MAX_LEDGER, private=True))
        require(type(data) is dict and set(data) == {"kind", "review", "generation", "owner", "active", "requests"}
                and data["kind"] == SCHEMA and data["review"] == review and data["owner"] in {"v1", "v2"}
                and type(data["generation"]) is int and 0 <= data["generation"] <= MAX_RECEIPTS
                and type(data["requests"]) is dict and len(data["requests"]) <= MAX_RECEIPTS,
                "invalid or missing durable same-host control state")
        ongoing = []
        owner, generation = "v1", 0
        # The state is written atomically, each owner change carries exactly the preceding generation.
        changes = {}
        for request, row in data["requests"].items():
            require(matches(request, 32) and type(row) is dict and row.get("action") in REQUESTS,
                    "invalid same-host request type")
            action = row["action"]
            fields = {"action", "target", "generation", "boot", "issued", "approval", "status"}
            if action in {*APPS, BACKUP}:
                fields.add("result_sha256")
            if action == BACKUP:
                fields.add("backup_site")
                site = row.get("backup_site")
                require(type(site) is list and len(site) == 4 and
                        all(type(n) is int and 0 <= n < 2**64 for n in site)
                        and site[1] > 0 and site[3] > 0 and site[0] == site[2],
                        "unknown local backup destination identity")
            require(set(row) == fields and row["status"] in PHASES
                    and type(row["generation"]) is int and 0 <= row["generation"] <= data["generation"]
                    and type(row["boot"]) is str and re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", row["boot"]),
                    "invalid same-host request receipt")
            require((action == "deploy" and matches(row["target"], 40)) or
                    (action in {*APPS, BACKUP} and matches(row["target"], 64)) or
                    (action not in {*APPS, BACKUP, "deploy"} and row["target"] is None), "invalid same-host operation target")
            if action in {*APPS, BACKUP}:
                completed = "backup-completed" if action == BACKUP else "lifecycle-completed"
                allowed = {*RUNTIME, "refused-before-live-intent", completed}
                if action == BACKUP:
                    allowed.add("backup-not-published")
                require(row["status"] in allowed
                        and (matches(row["result_sha256"], 64) if row["status"] == completed
                             else row["result_sha256"] is None), "invalid typed mutation receipt")
            else:
                require(row["status"] not in {"backup-completed", "backup-not-published", "lifecycle-completed"},
                        "typed result does not belong to this operation")
            require((action.startswith("legacy-") and row["issued"] is row["approval"] is None) or
                    (not action.startswith("legacy-") and type(row["issued"]) is int
                     and row["issued"] >= 0 and matches(row["approval"], 64)), "invalid same-host receipt approval")
            if action in SWITCH:
                require(row["status"] == "applied" and row["generation"] not in changes,
                        "duplicate or incomplete same-host ownership generation")
                changes[row["generation"]] = SWITCH[action]
            else:
                require(row["status"] != "applied", "incorrect same-host operation receipt")
                if row["status"] in RUNTIME:
                    ongoing.append(request)
                    require(row["generation"] == data["generation"] and
                            (action in {*APPS, BACKUP, "deploy"}) == (data["owner"] == "v2"), "active request has wrong owner")
        for idx in sorted(changes):
            require(idx == generation and owner == changes[idx][0], "same-host ownership history is discontinuous")
            owner, generation = changes[idx][1], generation + 1
        require(data["owner"] == owner and data["generation"] == generation and
                ongoing == ([] if data["active"] is None else [data["active"]]),
                "same-host owner and operation receipts disagree")
        return data

    def maintenance_idle(self):
        require(not os.path.lexists(self.state.parent / "maintenance-active.json"),
                "existing stock maintenance is unresolved; no ownership change")

    def both_locks(self):
        stack = ExitStack()
        try:
            stack.enter_context(locked(self.prepare, self.uid))
            stack.enter_context(locked(self.deploy, self.uid))
        except BaseException:
            stack.close()
            raise
        return stack

    def plan(self, data, action, request, target=None, issued=None):
        require(action in {*SWITCH, "deploy"} and matches(request, 32), "invalid same-host request")
        expected = SWITCH[action][0] if action in SWITCH else "v2"
        require(data["owner"] == expected and data["active"] is None,
                "unexpected owner or running/unresolved request; no ownership change")
        self.maintenance_idle()
        require(len(data["requests"]) < MAX_RECEIPTS and request not in data["requests"],
                "same-host receipt limit or reused request")
        require((action == "deploy" and (target is None or matches(target, 40))) or
                (action in SWITCH and target is None), "invalid stock release target")
        now = int(self.now())
        issued = now if issued is None else issued
        require(type(issued) is int and 0 <= issued <= now < issued + MAX_AGE, "expired or future same-host plan")
        current = self.workload()
        require(matches(current, 64), "no verified same-host workload")
        plan = {"kind": SCHEMA + "-plan", "request": request, "action": action, "owner": expected,
                "generation": data["generation"], "review": data["review"], "ledger_sha256": digest(data),
                "boot": self.boot_id(), "workload_sha256": current,
                "target": target, "issued": issued, "expires": issued + MAX_AGE}
        if action == "deploy":
            sha, run, attempt = self.candidate(target)
            require(matches(sha, 40) and (target is None or sha == target)
                    and all(type(i) is int and 0 < i < 2**63 for i in (run, attempt)),
                    "canonical PROD2 and exact CI attestation unavailable")
            plan.update(target=sha, ci={"run": run, "attempt": attempt})
        return plan

    def apply(self, action, request, issued, approval, *, target=None, prepare_fd=None, deploy_fd=None):
        # Both durable writer entry points share exactly the locks used by the stock v1 menu and Guard.
        if action in SWITCH:
            with self.both_locks():
                return self._apply(action, request, issued, approval, target)
        require(action == "deploy" and matches(target, 40) and prepare_fd is not None and deploy_fd is not None,
                "deploy admission must come from the locked stock prepare entry point with its exact SHA")
        verify_held(self.prepare, prepare_fd, self.uid)
        verify_held(self.deploy, deploy_fd, self.uid)
        return self._apply(action, request, issued, approval, target)

    def _apply(self, action, request, issued, approval, target):
        require(matches(request, 32) and type(issued) is int and matches(approval, 64), "invalid request confirmation")
        state = self.load()
        previous = state["requests"].get(request)
        if previous is not None:
            require((previous["action"], previous["target"], previous["issued"], previous["approval"]) ==
                    (action, target, issued, approval), "request ID was used for a different plan")
            return False, previous
        plan = self.plan(state, action, request, target=target, issued=issued)
        require(digest(plan) == approval, "exact same-host plan approval required")
        require(int(self.now()) < plan["expires"] and self.boot_id() == plan["boot"],
                "same-host plan expired during final workload verification")
        row = {key: plan[key] for key in ("action", "target", "generation", "boot", "issued")}
        row.update(approval=approval, status="applied" if action in SWITCH else "running")
        state["requests"][request] = row
        if action in SWITCH:
            state["owner"] = SWITCH[action][1]
            state["generation"] += 1
        else:
            state["active"] = request
        write_state(self.state, state)
        # Its identity is committed by the persisted approval digest. The stock
        # preparer rechecks this same pair again before its interactive approval.
        return True, ({**row, "approved_ci": [plan["ci"]["run"], plan["ci"]["attempt"]]}
                      if action == "deploy" else row)

    def legacy(self, action, deploy_fd, prepare_fd=None):
        verify_held(self.deploy, deploy_fd, self.uid)
        if prepare_fd is not None:
            verify_held(self.prepare, prepare_fd, self.uid)
        state = self.load()
        require(action in {"legacy-engine", "legacy-prepare"} and state["owner"] == "v1"
                and state["active"] is None and len(state["requests"]) < MAX_RECEIPTS,
                "legacy executor does not own control or prior work is unresolved")
        self.maintenance_idle()
        request = secrets.token_hex(16)
        require(request not in state["requests"], "same-host request collision")
        state["active"] = request
        state["requests"][request] = {"action": action, "target": None, "generation": state["generation"],
                                      "boot": self.boot_id(), "issued": None, "approval": None,
                                      "status": "live-intent" if action == "legacy-engine" else "running"}
        write_state(self.state, state)
        return request

    def _owned(self, request):
        state = self.load()
        require(matches(request, 32) and state["active"] == request, "another request owns stock release admission")
        row = state["requests"][request]
        require(row["boot"] == self.boot_id(), "request belongs to another boot; inspect without replay")
        return state, row

    def effect(self, request, deploy_fd, target):
        verify_held(self.deploy, deploy_fd, self.uid)
        state, row = self._owned(request)
        require(row["action"] in {"deploy", "legacy-prepare", "legacy-engine"} and
                (row["action"] != "deploy" or row["target"] == target),
                "stock target or action differs from the reviewed release request")
        if row["status"] == "running":
            row["status"] = "live-intent"
            write_state(self.state, state)

    def finish(self, request, deploy_fd, *, success):
        verify_held(self.deploy, deploy_fd, self.uid)
        state, row = self._owned(request)
        require(row["action"] in {"deploy", "legacy-prepare", "legacy-engine"},
                "a stock release result cannot finish a separate managed operation")
        if not success and row["status"] == "live-intent":
            return row   # Fail closed. A released kernel lock is not evidence that the effect was rolled back.
        row["status"] = ("release-completed" if row["status"] == "live-intent" else "no-live-intent") if success \
            else "refused-before-live-intent"
        state["active"] = None
        write_state(self.state, state)
        return row

    @contextmanager
    def app_locks(self):
        with locked(self.prepare, self.uid) as prepare_fd, locked(self.deploy, self.uid) as deploy_fd:
            yield prepare_fd, deploy_fd

    def _app_locks_held(self, fds):
        verify_held(self.prepare, fds[0], self.uid)
        verify_held(self.deploy, fds[1], self.uid)

    def backup_plan(self, request, identity, *, fds, issued=None):
        """One local data snapshot only. The installed typed adapter supplies the verified identity digest."""
        self._app_locks_held(fds)
        data = self.load()
        self.maintenance_idle()
        now = int(self.now())
        issued = now if issued is None else issued
        require(data["owner"] == "v2" and data["active"] is None, "v2 backup authority is not idle")
        require(matches(request, 32) and matches(identity, 64) and request not in data["requests"]
                and len(data["requests"]) < MAX_RECEIPTS, "invalid or reused backup request")
        require(type(issued) is int and 0 < issued <= now < issued + MAX_AGE, "expired or future backup review")
        return {"kind": SCHEMA + "-local-backup-plan", "owner": "v2", "action": BACKUP,
                "generation": data["generation"], "review": data["review"], "boot": self.boot_id(),
                "ledger_sha256": digest(data), "request": request, "target": identity,
                "issued": issued, "expires": issued + MAX_AGE}

    def backup_site(self):
        parent = self.state.parent
        vault = parent / "managed-local-backups"
        trusted_directory(vault, self.uid)
        p, v = parent.lstat(), vault.lstat()
        require(v.st_uid == self.uid and stat.S_IMODE(v.st_mode) == 0o700 and p.st_dev == v.st_dev,
                "same-host backup shelf is not a private local directory")
        return [p.st_dev, p.st_ino, v.st_dev, v.st_ino]

    def backup_begin(self, plan, approval, identity, *, fds):
        current = self.backup_plan(plan["request"], identity, issued=plan["issued"], fds=fds)
        require(current == plan and digest(plan) == approval, "backup authority or workload changed")
        state = self.load()
        require(digest(state) == plan["ledger_sha256"], "backup ledger changed before capture")
        row = {key: plan[key] for key in ("action", "target", "generation", "boot", "issued")}
        row.update(approval=approval, status="live-intent", result_sha256=None, backup_site=self.backup_site())
        state["active"] = plan["request"]
        state["requests"][plan["request"]] = row
        write_state(self.state, state)

    def backup_finish(self, request, approval, result_sha, *, fds):
        self._app_locks_held(fds)
        state, row = self._owned(request)
        require((row["action"], row["approval"], row["status"]) == (BACKUP, approval, "live-intent")
                and matches(result_sha, 64), "no matching verified backup and lease")
        row.update(status="backup-completed", result_sha256=result_sha)
        state["active"] = None
        write_state(self.state, state)
        return row

    def backup_reconcile(self, request, approval, *, result_sha, fds):
        # No worker is launched. Only the typed local reader calls this after physical readback.
        # Another boot may reconcile an old receipt, but only on the same enrolled host, generation
        # and protected destination inode with BOTH stock locks held. No release/lifecycle exception.
        self._app_locks_held(fds)
        state = self.load()
        require(state["owner"] == "v2" and state["active"] == request, "no matching active backup")
        row = state["requests"][request]
        require((row["action"], row["approval"], row["generation"], row["status"]) ==
                (BACKUP, approval, state["generation"], "live-intent") and self.backup_site() == row["backup_site"],
                "local backup request or destination changed")
        if result_sha is None:
            require(not os.path.lexists(self.state.parent / "managed-local-backups" / ("local-" + request)),
                    "a visible but unverified point must not be dismissed")
            row["status"] = "backup-not-published"
        else:
            require(matches(result_sha, 64), "verified local manifest required")
            row.update(status="backup-completed", result_sha256=result_sha)
        state["active"] = None
        write_state(self.state, state)
        return row

    def app_plan(self, data, action, request, native_sha, workload_sha, issued, expires, *, fds):
        # No CLI or wire route calls this. The enrolled application bridge validates both typed inputs.
        self._app_locks_held(fds)
        now = int(self.now())
        self.maintenance_idle()
        require(action in APPS and matches(request, 32) and matches(native_sha, 64) and matches(workload_sha, 64),
                "invalid same-host lifecycle plan")
        require(data["owner"] == "v2" and data["active"] is None and request not in data["requests"]
                and len(data["requests"]) < MAX_RECEIPTS, "v2 does not have idle lifecycle authority")
        require(type(issued) is type(expires) is int and 0 < issued <= now < expires
                and expires - issued == 90, "expired or invalid application lifecycle approval")
        return {"kind": SCHEMA + "-app-plan", "owner": "v2", "action": action, "request": request,
                "generation": data["generation"], "review": data["review"], "boot": self.boot_id(),
                "ledger_sha256": digest(data), "target": native_sha, "workload_sha256": workload_sha,
                "issued": issued, "expires": expires}

    def app_receipt(self, request, action, native_sha, issued, approval, *, fds):
        self._app_locks_held(fds)
        state = self.load()
        previous = state["requests"].get(request)
        if previous is not None:
            require((previous["action"], previous["target"], previous["issued"], previous["approval"]) ==
                    (action, native_sha, issued, approval), "request ID was used for a different operation")
        return previous

    def app_begin(self, plan, approval, *, fds):
        self._app_locks_held(fds)
        state = self.load()
        current = self.app_plan(state, plan["action"], plan["request"], plan["target"], plan["workload_sha256"],
                                plan["issued"], plan["expires"], fds=fds)
        require(current == plan and digest(plan) == approval, "exact signed lifecycle admission changed")
        row = {key: plan[key] for key in ("action", "target", "generation", "boot", "issued")}
        row.update(approval=approval, status="running", result_sha256=None)
        state["active"] = plan["request"]
        state["requests"][plan["request"]] = row
        write_state(self.state, state)

    def app_effect(self, request, action, native_sha, approval, *, fds):
        self._app_locks_held(fds)
        self.maintenance_idle()
        state, row = self._owned(request)
        require(action in APPS and (row["action"], row["target"], row["approval"], row["status"]) ==
                (action, native_sha, approval, "running"), "lifecycle lease or one-shot effect differs from review")
        row["status"] = "live-intent"
        write_state(self.state, state)

    def app_finish(self, request, result_sha, *, fds):
        self._app_locks_held(fds)
        state, row = self._owned(request)
        require(row["action"] in APPS, "lifecycle result cannot finish a stock release request")
        if result_sha is None and row["status"] == "live-intent":
            return row
        require(result_sha is None or (matches(result_sha, 64) and row["status"] == "live-intent"),
                "lifecycle result has no durable effect")
        row["status"] = "refused-before-live-intent" if result_sha is None else "lifecycle-completed"
        row["result_sha256"] = result_sha
        state["active"] = None
        write_state(self.state, state)
        return row

    @contextmanager
    def engine(self, action, target, deploy_fd, environ):
        verify_held(self.deploy, deploy_fd, self.uid)
        request, raw_fd = environ.get(REQ_ENV), environ.get(FD_ENV)
        if request is not None or raw_fd is not None:
            require(matches(request, 32) and type(raw_fd) is str and re.fullmatch(r"[3-9]|[1-9][0-9]{1,5}", raw_fd),
                    "malformed stock prepare lease")
            fd = int(raw_fd)
            verify_held(self.prepare, fd, self.uid)
            os.set_inheritable(fd, False)
            _, row = self._owned(request)
            require(row["action"] in {"deploy", "legacy-prepare"} and
                    (row["action"] != "deploy" or (action != "rollback" and row["target"] == target)),
                    "wrong stock child operation for this lease")
            if action in MUTATIONS:
                self.effect(request, deploy_fd, target)
            yield
        elif action == "preflight":
            state = self.load()
            require(state["owner"] == "v1" and state["active"] is None, "legacy preflight has no control")
            yield
        else:
            require(action in MUTATIONS, "unknown stock engine operation")
            request = self.legacy("legacy-engine", deploy_fd)
            yield
            self.finish(request, deploy_fd, success=True)


def cli():
    p = argparse.ArgumentParser(description=__doc__)
    subs = p.add_subparsers(dest="verb", required=True)
    status = subs.add_parser("status")
    status.add_argument("--request")
    for verb in ("plan", "apply"):
        cmd = subs.add_parser(verb)
        cmd.add_argument("action", choices=(*SWITCH, "deploy") if verb == "plan" else tuple(SWITCH))
        cmd.add_argument("--request", required=True)
        if verb == "plan":
            cmd.add_argument("--target")
        else:
            cmd.add_argument("--issued", type=int, required=True)
            cmd.add_argument("--confirm", required=True)
    args = p.parse_args()
    control = Control()
    try:
        if args.verb == "status":
            state = control.load()
            if args.request is not None:
                require(matches(args.request, 32) and args.request in state["requests"], "unknown same-host request")
            result = {k: state[k] for k in ("kind", "owner", "generation", "active")}
            result["operation_state"] = "running-or-unresolved" if state["active"] is not None else "idle"
            if args.request is not None:
                result["request"] = state["requests"][args.request]
        elif args.verb == "plan":
            with control.both_locks():
                result = control.plan(control.load(), args.action, args.request, args.target)
            result = {"plan": result, "confirmation": digest(result)}
        else:
            created, result = control.apply(args.action, args.request, args.issued, args.confirm)
            result = {"request": args.request, "receipt": result, "replayed_readback": not created}
        print(canonical(result).decode("ascii"))
        return 0
    except (Refused, OSError, ValueError, TypeError) as exc:
        detail = str(exc) if isinstance(exc, Refused) else "unavailable reviewed control, lock or journal"
        print(f"GF3 same-host control: {detail}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(cli())
