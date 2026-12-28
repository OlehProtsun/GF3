"""Trusted APP intents for the isolated TOOL dashboard."""
from __future__ import annotations

import os
import secrets
import sys
import time

from textual.app import App

from gfctl.adapters import operator_summary as summary
from gfctl.adapters import single_host_deploy as stock
from gfctl.adapters import ssh_daily_deploy as daily
from gfctl.core.lab import Blocked
from gfctl.tui import _require_plain_terminal, single_host_lifecycle as lifecycle, single_host_ops as ops
from gfctl.tui.single_host_deploy import ConfirmDaily, DAILY_HOLD, MESSAGES, MonitorPanel, deploy_receipt_text


API = 1
IDLE_ONLY = frozenset({"deploy", "backup", "app-rollback"})
MONITOR = frozenset({"monitor", "diagnostics"})
DIALOGS = {
    "storage": ops.run_storage,
    "backup": ops.run_backup,
    "backup-status": ops.run_backup_status,
    "app-rollback": ops.run_rollback,
    "app-rollback-status": ops.run_rollback_status,
}
APP_INTENTS = IDLE_ONLY | MONITOR | DIALOGS.keys() | {"lifecycle", "deploy-receipt"}


def _observe():
    try:
        view = summary.snapshot()
        return view if summary.usable(view, time.time()) else None
    except summary.workload.FAIL:
        return None


def _safe(value):
    return "".join(ch for ch in value if ch.isprintable() or ch == "\n")


def tool_summary(rows):
    accepted = [row for row in rows if row["outcome"] == "accepted"]
    rollbacks = sum(row["action"] == "rollback" for row in accepted)
    return f"Успішні переходи TOOL · {len(accepted)} · з них повернень {rollbacks}"


def snapshot():
    """Only allowlisted display fields cross the UI boundary."""
    card = {"allowed": sorted(MONITOR)}
    try:
        from tool_update import history
        card["tool_summary"] = tool_summary(history())
    except (ImportError, OSError, ValueError, KeyError):
        pass
    try:
        state = stock.status()
        card["owner"] = state["owner"]
        if state["active"] is not None:
            card["active"] = state["active"]
        if state["owner"] == "v2":
            card["allowed"] = sorted(APP_INTENTS if state["active"] is None else APP_INTENTS - IDLE_ONLY)
    except (Blocked, OSError, ValueError, TypeError):
        pass
    view = _observe()
    if view is None:
        return card
    value = lambda key: summary.value(view, key)
    source = [value(key) for key in ("app_container_health", "nginx_container_state", "https_reachable", "gf3_db_health")]
    failed = any(state in ("fail", "unhealthy", "exited", "dead") for state in source)
    healthy = source == ["healthy", "running", "ok", "ok"]
    disk = value("disk_free_percent")
    cycle = value("guard_cycle")
    last = value("guard_last_completed_at")
    guard = ("очікує першого запуску" if cycle in ("first_scheduled", "first_dispatch") and last is None
             else cycle or summary.UNKNOWN)
    release = view.get("current")
    host = view.get("host")
    card.update(
        host=host if type(host) is str and summary.HOST.fullmatch(host) else summary.UNKNOWN,
        release=release[:12] if stock.exact(release, 40) else summary.UNKNOWN,
        health="несправність GF3" if failed else "GF3 справний" if healthy else "стан GF3 неповний",
        observed_at=summary.stamp(view["at"]),
        cpu=summary.number(value("cpu_percent"), "%"),
        ram=summary.number(value("ram_used_percent"), "%"),
        disk=summary.number(100 - disk if disk is not None else None, "%"),
        guard=_safe(f"{guard} · останній {summary.stamp(last)} · наступний {summary.stamp(value('guard_next_at'))}"),
        local_backup=summary.stamp(value("auto_backup_latest_at")),
        offsite=_safe(" · ".join(summary.site_lines(view.get("offsite"))[:2])),
    )
    return card


def _flush_input():
    import termios
    termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)


def _confirm(prompt):
    """Display and read one fresh line from the owned foreground terminal."""
    _flush_input()
    print(prompt, end="", flush=True)
    raw = os.read(sys.stdin.fileno(), 1024)
    if not raw.endswith(b"\n"):
        return ""
    return raw.decode("ascii", "replace").strip()


def _deploy(check, generation):
    request = secrets.token_hex(16)
    try:
        daily_enabled = daily.enabled()
        review = daily.plan(request) if daily_enabled else stock.plan(request)
        stock.need(type(review) is (daily.DailyReview if daily_enabled else stock.Review))
        native = review.native if type(review) is daily.DailyReview else review
        doc = native.plan
        stock.need(type(native) is stock.Review and doc["generation"] == generation)
        stock.reviewed_plan({"plan": doc, "confirmation": native.approval}, request, int(time.time()))
        check(idle=True)
        if type(review) is daily.DailyReview:
            screen = ConfirmDaily(review)
            print(_safe(screen._summary))
            if _confirm("Введіть Y для встановлення або Enter для скасування: ").lower() != "y":
                print("Скасовано. Деплой не розпочато.")
                return 1
        else:
            print(f"Розгортання PROD2 · SHA {doc['target']}\nЗапит: {request}\n"
                  f"Канонічний push CI: запуск {doc['ci']['run']}, спроба {doc['ci']['attempt']}")
        check(idle=True)
        stock.reviewed_plan({"plan": doc, "confirmation": native.approval}, request, int(time.time()))
    except daily.DailyHold as error:
        print(f"HOLD: {DAILY_HOLD.get(error.step, DAILY_HOLD['unknown'])}. Деплой не розпочато.")
        return 3
    except (Exception, KeyboardInterrupt):
        print("Не підтверджено реліз, CI або право керування. Деплой не розпочато.")
        return 3

    began = time.monotonic()
    try:
        if type(review) is daily.DailyReview:
            with ops._finish_on_hangup():
                result = daily.apply(review)
        else:
            _flush_input()
            result = stock.apply(review, doc["target"])
    except (Exception, KeyboardInterrupt):
        try:
            result = stock.readback(native)
        except Exception:
            result = "unknown"
    result = result if type(result) is str and result in MESSAGES else "unknown"
    elapsed = max(0, int(time.monotonic() - began))
    print(f"{MESSAGES[result]}\nЗапит: {request} · {result} · {elapsed} с (не простій)")
    try:
        from gfctl.adapters import operator_mail
        notice = operator_mail.deploy(request, doc["target"], result, elapsed)
    except Exception:
        notice = "notification-error"
    if notice == "notification-error":
        print("Не записано сповіщення; результат операції не змінено.")
    if result == "release-completed":
        return 0
    return 1 if result in {"no-live-intent", "deploy-recovered"} else 3


def _receipt(check, hint):
    if hint is not None:
        print("Активний запис із меню (тип ще не перевірено):", hint)
    request = _confirm("Номер запиту Deploy (Enter вибирає показаний ID): ") or hint
    if request is None:
        return 1
    try:
        stock.need(stock.exact(request, 32))
        check()
        receipt = stock.inspect_receipt(request)
        check()
        stock.need(receipt.request == request)
    except (Blocked, OSError, ValueError, TypeError):
        print("Квитанцію Deploy не підтверджено. Не запускайте повторно.")
        return 3
    print(deploy_receipt_text(receipt))
    return 0


class _Monitor(App):
    TITLE = "Моніторинг GF3"

    def __init__(self, check):
        super().__init__()
        self.check = check
        self.summary = None

    def on_mount(self):
        self.push_screen(MonitorPanel(), lambda _: self.exit())
        self.refresh_data()
        self.set_interval(30, self.refresh_data)

    def refresh_data(self):
        self.run_worker(self.observe, thread=True, exclusive=True, exit_on_error=False)

    def observe(self):
        self.check()
        view = _observe()
        self.check()
        self.call_from_thread(self.show_data, view)

    def show_data(self, view):
        self.summary = view
        if isinstance(self.screen, MonitorPanel):
            self.screen.show_data()


def dispatch(intent, admit, generation):
    """Handle a selected APP intent after the unprivileged UI has left the terminal."""
    if type(intent) is not str or intent not in APP_INTENTS:
        raise Blocked("Unsupported APP intent")
    _require_plain_terminal()
    stock.root_terminal()

    def check(*, idle=False):
        admit()
        state = stock.status()
        stock.need(type(generation) is int and state["generation"] == generation
                   and (intent in MONITOR or state["owner"] == "v2")
                   and (not idle or state["active"] is None))
        return state

    state = check(idle=intent in IDLE_ONLY)
    if intent == "deploy":
        return _deploy(check, generation)
    if intent == "deploy-receipt":
        return _receipt(check, state["active"])
    if intent in MONITOR:
        _Monitor(check).run(mouse=False)
        return 0
    if intent == "lifecycle":
        choice = _confirm("Застосунок GF3 · 1 Start · 2 Stop · 3 Restart · I Квитанція · Enter Назад: ").lower()
        if choice == "i":
            return lifecycle.run_receipt(generation, admit, state["active"])
        action = {"1": "app-start", "2": "app-stop", "3": "app-restart"}.get(choice)
        return lifecycle.run_review(action, generation, admit, confirm=_confirm) if action else 1
    return DIALOGS[intent](admit=check, confirm=_confirm)
