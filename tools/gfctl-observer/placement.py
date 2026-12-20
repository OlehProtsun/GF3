"""Place a verified observer only. No packages, services, Docker mutations, DB or v1 operations."""
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import time

from gfctl.contracts import canonical, digest
from observer import Blocked, HASH, HOME, TRUST, check_baseline, hashed, inventory, protected
from observer import public_id, require, signature, small, strict, witness

PKG = "gfctl-observer.pyz"
ACTIONS = ("place", "register-observer", "tool-rollback", "withdraw-observer")
GEN = r"gen-[a-f0-9]{64}"


def fsync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def state_at(generation):
    directory = HOME / strict(GEN, generation)
    data = json.loads(small(directory / "state.json", 16384))
    require(type(data) is dict and set(data) == {"format","active","previous","registered","machine",
            "plan","action"} and data["format"] == 1 and generation == "gen-" + strict(HASH,data["plan"])
            and data["action"] in ACTIONS, "invalid observer state")
    strict(HASH, data["machine"])
    if data["previous"] is not None:
        strict(GEN, data["previous"])
    if data["active"] is not None:
        strict(HASH, data["active"])
    if data["registered"] is not None:
        strict(HASH, data["registered"])
        require(data["registered"] == data["machine"] and data["active"], "invalid registration")
    return data


def current():
    try:
        protected(HOME, directory=True)
    except FileNotFoundError:
        protected(HOME.parent, directory=True)
        return None, None
    with os.scandir(HOME) as items:
        for i, item in enumerate(items):
            require(i < 240 and (item.name == "current" or re.fullmatch(GEN, item.name)
                    or re.fullmatch(r"\.stage-[a-zA-Z0-9_-]+|\.pointer-[a-f0-9]{32}", item.name)),
                    "unknown observer placement or local capacity limit")
    ptr = HOME / "current"
    try:
        s = ptr.lstat()
    except FileNotFoundError:
        return None, None
    require(stat.S_ISLNK(s.st_mode) and s.st_uid == 0, "invalid active observer pointer")
    generation = strict(GEN, os.readlink(ptr))
    return generation, state_at(generation)


def verified(path):
    sig = Path(str(path) + ".sig")
    signature(path, sig, TRUST / "release.pem")
    return hashed(small(path, 2 * 1024 * 1024))


def plan(action, package, attestation, expires, now=None):
    now = int(time.time()) if now is None else now
    require(type(expires) is int and now < expires <= now + 120,
            "approval expired or outside 120 s")
    require(action in ACTIONS, "no GF3 management operation exists in this package")
    # Verify both the portable program and the selected artifact each time.
    release_hash = verified(package)
    facts = inventory()
    check_baseline(facts)
    meta = witness(facts, attestation, now)
    require(expires <= meta["expires"], "approval would outlive independent observations")
    gen, state = current()
    machine = facts["host"]["machine"]
    require(not state or state["machine"] == machine, "observer registered to a different host")
    if state and state["active"]:
        require(verified(HOME / gen / PKG) == state["active"], "installed observer changed")
    target, candidate = release_hash, package
    prev = state and state["previous"]
    target_reg = None
    if action == "place":
        unchanged = bool(state and state["active"] == target)
        previous = gen if state and state["active"] else prev
    elif action == "register-observer":
        require(state and state["active"] == release_hash, "place this exact observer first")
        unchanged = state["registered"] == machine
        target_reg = machine
        previous = prev
    elif action == "tool-rollback":
        require(prev, "no independently verifiable previous observer")
        old = state_at(prev)
        require(old["machine"] == machine and old["active"], "invalid previous observer identity")
        candidate = HOME / prev / PKG
        target = verified(candidate)
        require(target == old["active"] and target != state["active"], "prior observer changed or identical")
        previous = gen if state["active"] else None
        unchanged = False
    else:
        target = None
        candidate = None
        previous = gen if state and state["active"] else prev
        unchanged = not bool(state and state["active"])
    release_key = public_id(TRUST / "release.pem")
    observation_key = public_id(TRUST / "observations.pem")
    require(release_key != observation_key, "separate release and observation trust roots required")
    binding = {"format": 1, "scope":"tool-only", "action":action,"before":gen,
               "machine":machine, "inventory":facts,"witness":meta,"authority":"no-app-writer",
               "release_key_sha256":release_key,
               "witness_key_sha256":observation_key,
               "observer_invoked":release_hash,"target":target,"registered":target_reg,
               "previous":previous,"not_after_utc_epoch":expires,"unchanged":unchanged}
    return binding, candidate


def write_once(path, body):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY, 0o600)
    with os.fdopen(fd,"wb") as stream:
        stream.write(body)
        stream.flush()
        os.fsync(stream.fileno())


def publish(p, receipt, candidate, recheck):
    """Caller owns the exclusive observer directory flock; v1 paths are never used as locks."""
    new = "gen-" + receipt
    final = HOME / new
    target = p["target"]
    new_state = {"format":1,"active":target,"previous":p["previous"],"registered":p["registered"],
                 "machine":p["machine"],"plan":receipt,"action":p["action"]}
    if not os.path.lexists(final):
        # Crash leaves a non-active stage for inspection; no delete or overwriting of old versions.
        stage = Path(tempfile.mkdtemp(prefix=".stage-", dir=HOME))
        if target:
            payload = small(candidate,2*1024*1024)
            require(hashed(payload)==target,"candidate changed before placement")
            write_once(stage / PKG, payload)
            write_once(stage / (PKG + ".sig"), small(Path(str(candidate)+".sig"),4096))
            require(verified(stage / PKG)==target,"staged package verification failed")
        write_once(stage/"state.json",canonical(new_state)+b"\n")
        fsync_dir(stage)
        os.rename(stage,final)
        fsync_dir(HOME)
    require(state_at(new)==new_state and (not target or verified(final/PKG)==target),
            "interrupted generation does not match approval")
    require(digest(recheck())==receipt, "state changed before pointer switch; prior observer remains")
    # This pointer publishes code AND metadata together; power loss cannot mix generations.
    import uuid
    tmp = HOME / (".pointer-" + uuid.uuid4().hex)
    os.symlink(new, tmp)
    os.replace(tmp, HOME / "current")
    fsync_dir(HOME)
    require(current() == (new, new_state), "pointer outcome unknown; inspect before retry")
    return new


def apply(action, package, attestation, expires, confirmation):
    import fcntl
    require(os.geteuid()==0, "tool placement needs a separate approved administrator action")
    strict(HASH,confirmation)
    def observe():
        return plan(action,package,attestation,expires)
    approved, candidate = observe()
    require(digest(approved)==confirmation, "current facts differ from reviewed plan")
    if approved["unchanged"]:
        return {"result":"NO_CHANGE","scope":"tool-only"}
    # Even first directory creation follows consent. Never overwrite an unexpected tree.
    try:
        HOME.mkdir(mode=0o700)
        fsync_dir(HOME.parent)
    except FileExistsError:
        pass
    protected(HOME,directory=True)
    fd = os.open(HOME,os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Blocked("another observer placement is active") from None
        actual, candidate = observe()
        require(digest(actual)==confirmation, "stale observer plan after acquiring placement lock")
        generation = publish(actual,confirmation,candidate,lambda: observe()[0])
        return {"result":"TOOL_ONLY_APPLIED","generation":generation,"app_changes":False,
                "writer_after":"v2 has no application writer"}
    finally:
        os.close(fd)
