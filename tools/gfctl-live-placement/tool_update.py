"""One TOOL transaction for the trusted menu and emergency command."""
import os
import secrets
import subprocess
import time
from zipfile import BadZipFile

import live_slots as slots
import tool_delivery
from live_wire import GEN, HEX32, Refused, canonical, match, need, read, sha
from tool_delivery import local_candidate
from tool_host import COMPAT
from tool_release import MAX_ARCHIVE, admit_release, component_digest, version
from tool_session import run_ui
from tool_stage import STAGING, contents, stage_release
from tool_switch import HISTORY, ToolSwitch, current_generation, read_record, write_record
from tool_terminal import choice

CHANNEL = slots.HOME.with_name("gfctl-v2-live-tool-channel")
PENDING = HISTORY / "pending.json"
BAD = (OSError, ValueError, RuntimeError, BadZipFile, subprocess.SubprocessError)


def history():
    rows = []
    for path in HISTORY.glob("*.json"):
        if match(HEX32, path.stem):
            record = read_record(path)
            need(record and record["request"] == path.stem and match(GEN, record["before"])
                 and match(GEN, record["target"]), "invalid-tool-receipt")
            rows.append(record)
    return sorted(rows, key=lambda r: r["sequence"])


def slot(gen):
    need(match(GEN, gen), "invalid-generation")
    active = slots.HOME / gen
    return active if os.path.lexists(active) else slots.HOME / ("slot-" + gen[4:])


class Updates:
    def __init__(self, host):
        self.host = host
        self.switch = ToolSwitch(stock_locks=host.locks, verify_generation=self.verify,
                                 probe=self.probe, clock=time.time, publish=self.publish,
                                 details=self.details, fence=host.drain)

    def accepted(self):
        return [r for r in history() if r["outcome"] == "accepted"]

    def selected(self):
        rows = self.accepted()
        gen = current_generation()
        need(gen == (rows[-1]["target"] if rows else self.host.legacy), "tool-history-differs")
        if rows:
            need(rows[-1]["identity"] == self.host.identity, "installed-tool-policy-differs")
        return gen

    def previous(self):
        rows = self.accepted()
        return rows[-1]["before"] if rows else None

    def label(self, gen):
        if gen == self.host.legacy:
            return "2.0.0"
        for row in reversed(self.accepted()):
            if row["target"] == gen:
                return row["version"]
        return "—"

    def policy(self):
        return dict(release_key=self.host.keys["tool-release"], build_policy=self.host.policy["build"],
                    compatibility=COMPAT, active_core="0" * 64, accepted_version="0.0.0",
                    rejected=self.host.policy["revoked"], core_key=self.host.keys["tool-core"])

    def verify(self, gen, *, release_sha256=None):
        need(release_sha256 in (None, gen[4:]), "wrong-tool-digest")
        if gen == self.host.legacy:
            self.host.legacy_runtime()
            return None
        path = slot(gen)
        try:
            raw = read(path / "release.zip", MAX_ARCHIVE)
            need(sha(raw) == gen[4:], "installed-tool-digest-differs")
            sig = read(path / "release.zip.sig", 2048)
            proof = read(path / "core.sig", 2048)
            manifest, values = admit_release(raw, sig, **self.policy(), core_signature=proof)
            slots.full_tree(path, contents(raw, sig, manifest, values, proof))
            return manifest
        except (OSError, BadZipFile) as exc:
            raise Refused("installed-tool-damaged") from exc

    def smoke(self, gen, manifest):
        if gen != self.host.legacy:
            card = dict(version=manifest["version"], allowed=["quit", "update"])
            need(run_ui(slot(gen), card, gen, smoke=True) == "quit", "tool-smoke-failed")

    def probe(self, gen):
        try:
            self.host.check()
            need(current_generation() == gen, "tool-current-changed")
            if gen == self.host.legacy:
                self.retire()
                self.host.legacy_ready()
            else:
                self.smoke(gen, self.verify(gen))
            return "ready"
        except BAD:
            return "failed"

    def retire(self):
        # The old operator requires a complete native claim for every gen-*.
        # Park only known TOOL generations, never delete the signed return pair.
        pending = read_record(PENDING)
        known = {r["target"] for r in history()}
        if pending:
            known.add(pending["plan"]["target"])
        for gen in known - {self.host.legacy}:
            source = slots.HOME / gen
            target = slots.HOME / ("slot-" + gen[4:])
            if os.path.lexists(source):
                need(match(GEN, gen) and not os.path.lexists(target), "ambiguous-tool-slot")
                os.rename(source, target)
                slots.sync(slots.HOME)

    def publish(self, gen):
        if gen != self.host.legacy and not os.path.lexists(slots.HOME / gen):
            os.rename(slot(gen), slots.HOME / gen)
            slots.sync(slots.HOME)
        slots.publish_current(gen, request=read_record(PENDING)["plan"]["request"])

    def details(self, plan):
        if current_generation() == self.host.legacy:
            self.retire()
        rows = history()
        return dict(sequence=len(rows) + 1, identity=self.host.identity,
                    version=(self.label(plan["target"]) if plan["action"] == "rollback"
                             else plan["version"]))

    def candidate(self, before):
        need(time.time() < self.host.policy["expires"], "tool-access-expired")
        self.auth = None if before == self.host.legacy else tool_delivery.credential()
        if self.auth:
            self.remote, (raw, sig, proof) = tool_delivery.registry_candidate(self.auth)
        else:
            raw, sig, proof = local_candidate(CHANNEL)
        digest = sha(raw)
        if digest == before[4:]:
            self.verify(before)
            return None
        rule = self.policy()
        rule["accepted_version"] = max(["2.0.0"] + [r["version"] for r in self.accepted()], key=version)
        rule["rejected"] = set(rule["rejected"]) | {
            r["release_sha256"] for r in history() if r["outcome"] == "restored"}
        current = self.verify(before)
        if current and proof is None:
            # Reuse the installed proof. It can only authorize identical Core bytes.
            proof = read(slot(before) / "core.sig", 2048)
        if os.path.lexists(slot("gen-" + digest)):
            manifest, _ = admit_release(raw, sig, **rule, core_signature=proof)
        else:
            digest, manifest = stage_release(raw, sig, **rule, core_signature=proof)
        source = STAGING / ("slot-" + digest)
        target = slot("gen-" + digest)
        if not os.path.lexists(target):
            os.rename(source, target)
            slots.sync(slots.HOME)
            slots.sync(STAGING)
        self.verify("gen-" + digest)
        changed = not current or component_digest(current, "core") != component_digest(manifest, "core")
        return "gen-" + digest, manifest, "UI + Core" if changed else "UI"

    def preview(self, action):
        self.snapshot = history()
        before = self.selected()
        if action == "update":
            result = self.candidate(before)
            write_record(HISTORY / "checked.json", {"time": int(time.time())})
            if result is None:
                return None, "Оновлень немає."
            target, manifest, change = result
        else:
            target = self.previous()
            need(target is not None, "no-previous-tool")
            manifest = self.verify(target)
            change = "Локальне повернення UI + Core"
        self.smoke(target, manifest)
        label = manifest["version"] if manifest else "2.0.0"
        plan = dict(kind="gfctl-tool-switch/1", request=secrets.token_hex(16), action=action,
                    before=before, target=target, version=label, release_sha256=target[4:],
                    policy_sha256=self.host.digest, expires=int(time.time()) + 430)
        detail = "Збережений підписаний комплект 2.0"
        if manifest:
            size = (slot(target) / "release.zip").stat().st_size
            detail = (f"{manifest['summary']}\n{size} Б · {manifest['build']['repository']} "
                      f"· {manifest['source'][:12]}")
        return plan, (f"{self.label(before)} → {label} · {change}\n{detail}\n"
                      f"SHA256 {target[4:]}\nСумісно · повернення локальне · GF3 працює далі.\n"
                      "Записи керування блокуються на 302 с та час перевірки.")

    def apply(self, plan, ledger):
        # Refresh the tag after confirmation, before taking any host locks.
        if plan["action"] == "update" and self.auth:
            need(tool_delivery.stable(self.auth)[0] == self.remote, "tool-channel-changed")

        def recheck():
            need(self.host.idle() == ledger and self.snapshot == history() and self.selected() == plan["before"]
                 and self.host.digest == plan["policy_sha256"], "tool-preview-stale")
            self.host.stable()
            if plan["action"] == "update":
                need(time.time() < self.host.policy["expires"], "tool-access-expired")
                if plan["before"] != self.host.legacy:
                    need(tool_delivery.credential() == self.auth, "tool-channel-changed")
                if self.auth:
                    # ToolSwitch re-verifies the pinned slot and both signatures under lock.
                    return plan
                raw, sig, proof = local_candidate(CHANNEL)
                path = slot(plan["target"])
                need(sha(raw) == plan["release_sha256"] and sig == read(path / "release.zip.sig", 2048)
                     and (proof is None or proof == read(path / "core.sig", 2048)), "tool-channel-changed")
                if plan["before"] == self.host.legacy:
                    self.host.bridge(plan["release_sha256"])
            else:
                need(self.previous() == plan["target"], "previous-tool-changed")
            return plan

        return self.switch.apply(plan, sha(canonical(plan)), recheck)

    def status(self):
        gen = current_generation()
        print("gfctl", self.label(gen), gen)
        damaged = False
        try:
            self.verify(gen)
            self.selected()
            print("Встановлений комплект перевірено.")
        except BAD:
            damaged = True
            print("Активний комплект пошкоджений або стан не підтверджено. Перевірте gfctl self rollback.")
        print("Попередня версія:", self.label(self.previous()))
        checked = read_record(HISTORY / "checked.json")
        print("Остання перевірка UTC:", time.strftime("%F %T", time.gmtime(checked["time"])) if checked else "—")
        for r in history()[-6:]:
            print(r["request"], r["version"], r["outcome"], r["time"])
        pending = read_record(PENDING)
        if pending:
            print("Незавершений запит", pending["plan"]["request"], "· відкрийте gfctl для звірки.")
            return 3
        return 3 if damaged else 0

    def menu(self, action):
        try:
            plan, detail = self.preview("update" if action == "check" else action)
        except BAD as error:
            plan = None
            reason = ("доступ сплив" if str(error) == "tool-access-expired" else
                      "джерело недоступне" if isinstance(error, FileNotFoundError) or
                      str(error) == "tool-source-unavailable" else
                      str(error) if isinstance(error, Refused) else "перевірка не пройдена")
            detail = "Відмова: " + reason + ". Перевірте gfctl self status."
        last = read_record(HISTORY / "checked.json")
        stamp = time.strftime("%F %T", time.gmtime(last["time"])) if last else "—"
        prompt = (f"\ngfctl · встановлено {self.label(current_generation())}\n{detail}\n"
                  f"Попередня версія: {self.label(self.previous())} · перевірено UTC {stamp}\n")
        if action == "check":
            print(prompt)
            return 0 if plan or detail == "Оновлень немає." else 3
        ledger = self.host.idle() if plan else None
        prompt += ("Y застосувати · " if plan else "") + ("R відкат · V історія · " if action == "update" else "")
        key = choice(0, prompt + "N / Esc / Enter скасувати\n", time.monotonic() + 90)
        if action == "update" and key == b"r":
            return self.menu("rollback")
        if action == "update" and key == b"v":
            return self.status()
        if not plan or key != b"y":
            print("Змін немає.")
            return 1
        result = self.apply(plan, ledger)
        print(result["request"], result["outcome"], result["version"], flush=True)
        return 0 if result["outcome"] == "accepted" else 3
