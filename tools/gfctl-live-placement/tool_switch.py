"""Durable TOOL pointer operations for the stable launcher."""
from contextlib import contextmanager
import os
import stat
import time
import uuid

import live_slots as slots
from tool_terminal import confirm
from tool_release import VERSION
from live_wire import GEN, HEX32, HEX64, Refused, canonical, doc, match, need, opened, read, sha

HISTORY = slots.HOME.with_name("gfctl-v2-live-tool-history")
PLAN = {"kind", "request", "action", "before", "target", "release_sha256", "policy_sha256", "expires"}


def validate(plan):
    need(plan.keys() in (PLAN, PLAN | {"version"}) and plan["kind"] == "gfctl-tool-switch/1"
         and ("version" not in plan or match(VERSION, plan["version"]))
         and match(HEX32, plan["request"]) and plan["request"] != "0" * 32
         and plan["action"] in ("update", "rollback")
         and all(match(GEN, plan[field]) for field in ("before", "target"))
         and plan["before"] != plan["target"]
         and all(match(HEX64, plan[field]) for field in ("release_sha256", "policy_sha256"))
         and type(plan["expires"]) is int, "invalid-tool-switch-plan")


def current_generation():
    path = slots.HOME / "current"
    info = path.lstat()
    need(stat.S_ISLNK(info.st_mode) and info.st_uid == info.st_gid == 0,
         "untrusted-tool-current")
    target = os.readlink(path)
    need(match(GEN, target) and os.path.samestat(info, path.lstat()), "invalid-tool-current")
    return target


def read_record(path):
    try:
        return doc(read(path, 8192))
    except FileNotFoundError:
        return None


def write_record(path, value):
    temporary = path.with_name(".record-" + uuid.uuid4().hex)
    try:
        slots.write(temporary, canonical(value), 0o400)
        os.replace(temporary, path)
        slots.sync(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


class ToolSwitch:
    def __init__(self, *, stock_locks, verify_generation, probe, clock, publish=None, details=None, fence=None):
        self.stock_locks = stock_locks
        self.verify_generation = verify_generation
        self.probe = probe
        self.clock = clock
        self.publish = publish or slots.publish_current
        self.details = details
        self.fence = fence

    @contextmanager
    def locked(self):
        # The installed caller supplies the existing ordered GF3 locks.
        with self.stock_locks(), slots.exclusive_view(), opened(HISTORY, directory=True) as (_, info):
            need(info.st_gid == 0 and stat.S_IMODE(info.st_mode) == 0o700, "untrusted-tool-history")
            yield

    def receipt(self, request):
        need(match(HEX32, request), "wrong-tool-request")
        return read_record(HISTORY / (request + ".json"))

    def finish(self, pending, plan, outcome, expected, checkpoint):
        slots.sync(slots.HOME)
        need(current_generation() == expected, "tool-outcome-uncertain")
        result = {"before": plan["before"], "target": plan["target"], "request": plan["request"], "action": plan["action"],
                  "plan_sha256": sha(canonical(plan)), "release_sha256": plan["release_sha256"],
                  "current": expected, "outcome": outcome, "time": int(self.clock())}
        if self.details:
            result.update(self.details(plan))
        checkpoint("before-receipt")
        write_record(HISTORY / (plan["request"] + ".json"), result)
        checkpoint("after-receipt")
        pending.unlink()
        slots.sync(HISTORY)
        return result

    def reconcile(self, pending, intent, checkpoint, *, recovering=False):
        need(intent.keys() == {"plan", "restore"} and type(intent["restore"]) is bool,
             "invalid-tool-intent")
        plan = intent["plan"]
        validate(plan)
        if recovering:
            link = slots.HOME / (".switch-" + plan["request"])
            if os.path.lexists(link):
                need(link.lstat().st_uid == 0 and link.is_symlink() and
                     os.readlink(link) == plan["before" if intent["restore"] else "target"],
                     "foreign-tool-switch-link")
                link.unlink()
                slots.sync(slots.HOME)
        saved = self.receipt(plan["request"])
        if saved is not None:
            need(saved["plan_sha256"] == sha(canonical(plan))
                 and saved["current"] == current_generation(), "tool-outcome-uncertain")
            pending.unlink()
            slots.sync(HISTORY)
            return saved
        before, target = plan["before"], plan["target"]
        selected = current_generation()
        need(selected in (before, target), "tool-outcome-uncertain")
        if not intent["restore"]:
            if selected == before:
                return self.finish(pending, plan, "interrupted-before-switch", before, checkpoint)
            try:
                self.verify_generation(target, release_sha256=plan["release_sha256"])
            except Refused:
                outcome = "failed"
            else:
                outcome = self.probe(target)
            if outcome == "ready":
                return self.finish(pending, plan, "accepted", target, checkpoint)
            need(outcome == "failed", "tool-readiness-uncertain")
            write_record(pending, {**intent, "restore": True})
            checkpoint("restore-intent")
        self.verify_generation(before, release_sha256=None)
        if selected == target:
            if recovering and self.fence:
                self.fence(lambda: need(current_generation() == target, "tool-recovery-pointer-changed"))
                self.verify_generation(before, release_sha256=None)
            self.publish(before)
            checkpoint("after-restore")
        need(self.probe(before) == "ready", "restored-tool-readiness-uncertain")
        return self.finish(pending, plan, "restored", before, checkpoint)

    def recover(self, *, checkpoint=lambda _label: None):
        with self.locked():
            path = HISTORY / "pending.json"
            intent = read_record(path)
            return self.reconcile(path, intent, checkpoint, recovering=True) if intent is not None else None

    def confirm_and_apply(self, terminal_fd, plan, describe, recheck):
        """Show the trusted plan after the UI has exited and returned its view lease."""
        validate(plan)
        digest = sha(canonical(plan))
        remaining = plan["expires"] - self.clock()
        need(0 < remaining <= 120, "tool-preview-stale")
        if not confirm(terminal_fd, describe(plan), time.monotonic() + remaining):
            return None
        return self.apply(plan, digest, recheck)

    def apply(self, plan, confirmed_digest, recheck, *, checkpoint=lambda _label: None):
        validate(plan)
        digest = sha(canonical(plan))
        need(confirmed_digest == digest, "tool-confirmation-differs")
        with self.locked():
            saved = self.receipt(plan["request"])
            if saved is not None:
                need(saved["plan_sha256"] == digest, "tool-request-id-reused")
                return saved
            pending = HISTORY / "pending.json"
            need(read_record(pending) is None, "tool-recovery-required")
            def check_preview():
                need(sha(canonical(recheck())) == digest and current_generation() == plan["before"]
                     and self.clock() < plan["expires"], "tool-preview-stale")

            check_preview()
            if plan["action"] == "update":
                self.verify_generation(plan["before"], release_sha256=None)
            self.verify_generation(plan["target"], release_sha256=plan["release_sha256"])
            if self.fence:
                self.fence(check_preview)
                self.verify_generation(plan["target"], release_sha256=plan["release_sha256"])
            intent = {"plan": plan, "restore": False}
            write_record(pending, intent)
            checkpoint("before-switch")
            check_preview()
            self.publish(plan["target"])
            checkpoint("after-switch")
            return self.reconcile(pending, intent, checkpoint)
