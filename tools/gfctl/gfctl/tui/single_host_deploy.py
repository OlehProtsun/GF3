"""Explicit root [11] Deploy console; never imported by the read-only dashboard."""
from __future__ import annotations

import secrets
import sys

from textual.app import App, SuspendNotSupported
from textual.containers import Horizontal, Vertical
from textual.events import Key
from textual.screen import ModalScreen
from textual.widgets import Button, Footer, Input, Static

from gfctl.adapters import single_host_deploy as stock
from gfctl.core.lab import Blocked


MESSAGES = {
    "release-completed": "Штатний контролер підтвердив завершення деплою.",
    "no-live-intent": "Деплой не починався: підтвердження відхилено або реліз уже активний.",
    "refused-before-live-intent": "Перевірка відмовила до зміни застосунку. Деплой не розпочато.",
    "running": "Результат ще не підтверджено. Не запускайте повторно.",
    "live-intent": "Можлива зміна застосунку, результат не підтверджено. Не запускайте повторно.",
    "unknown": "Не вдалося підтвердити результат. Не запускайте повторно.",
}


class ConfirmRelease(ModalScreen[str | None]):
    BINDINGS = [("escape","cancel","Скасувати")]
    CSS = "ConfirmRelease { align: center middle; } #release-box { width: 78; max-width: 100%; height: auto; padding: 1 2; border: solid cyan; background: $surface; } #release-buttons { height: auto; }"

    def __init__(self, review):
        super().__init__()
        self.plan = review.plan

    def compose(self):
        ci = self.plan["ci"]
        with Vertical(id="release-box"):
            yield Static("Розгортання PROD2\n\nПовний SHA: " + self.plan["target"]
                         + f"\nКанонічний push CI: запуск {ci['run']}, спроба {ci['attempt']}"
                         + "\nВласник керування: gfctl v2"
                         + "\nЗапит: " + self.plan["request"]
                         + "\n\nВведіть повний SHA. Потім штатний контролер покаже власне підтвердження.",
                         markup=False)
            yield Input(placeholder="Повний SHA релізу", id="release-sha", max_length=40)
            yield Static("", id="release-error", markup=False)
            with Horizontal(id="release-buttons"):
                yield Button("До штатного підтвердження", id="release-continue", variant="warning")
                yield Button("Скасувати", id="release-cancel")

    def on_mount(self):
        self.query_one("#release-sha",Input).focus()

    def action_cancel(self):
        self.dismiss(None)

    def _approve(self):
        value = self.query_one("#release-sha",Input).value
        if value == self.plan["target"]:
            self.dismiss(value)
        else:
            self.query_one("#release-error",Static).update("SHA має точно збігатися з показаним.")

    def on_input_submitted(self, event: Input.Submitted):
        if event.input.id == "release-sha":
            self._approve()

    def on_button_pressed(self, event: Button.Pressed):
        if event.button.id == "release-continue":
            self._approve()
        elif event.button.id == "release-cancel":
            self.action_cancel()


class DeployConsole(App):
    TITLE = "GF3 v2 · Штатний деплой"
    CSS = "#deploy-body { padding: 1 2; height: auto; } #deploy-11 { margin: 0 2; }"
    BINDINGS = [("d","review","[11] Deploy"),("q","quit","Вийти")]

    def __init__(self, first):
        super().__init__()
        self.ownership = first
        self.busy = False
        self.pending = None
        self.menu_prefix = False
        self.note = ""

    def compose(self):
        yield Static("", id="deploy-body",markup=False)
        yield Button("[11] Deploy PROD2",id="deploy-11",variant="primary")
        yield Footer()

    def on_mount(self):
        self._draw()
        self.query_one("#deploy-11",Button).focus()

    def _eligible(self):
        return self.ownership.get("owner") == "v2" and self.ownership.get("active") is None

    def _draw(self):
        owner = "gfctl " + self.ownership["owner"]
        active = self.ownership.get("active")
        text = f"Власник керування: {owner}\n"
        if active:
            text += f"Запит потребує перевірки: {active}\n"
        elif not self._eligible():
            text += "Спочатку окремо передайте керування v2. Штатний v1 залишається доступним.\n"
        if self.note:
            text += "\n" + self.note
        self.query_one("#deploy-body",Static).update(text)
        self.query_one("#deploy-11",Button).disabled = self.busy or not self._eligible()

    def on_button_pressed(self,event: Button.Pressed):
        if event.button.id == "deploy-11":
            self.action_review()

    def on_key(self, event: Key):
        # Numeric menu entry, not a global shortcut: never consume SHA input.
        if event.key != "1" or isinstance(self.screen, ModalScreen) or self.busy or not self._eligible():
            self.menu_prefix = False
            return
        event.stop()
        if self.menu_prefix:
            self.action_review()
        else:
            self.menu_prefix = True

    def action_review(self):
        self.menu_prefix = False
        if not self._eligible() or self.busy:
            return
        self.busy = True
        self.note = "Перевіряю точний реліз і канонічний CI. Зміни не починалися."
        self._draw()
        self.run_worker(self._review,thread=True,exit_on_error=False)

    def _admitted(self):
        pass  # The original direct stock console has no separate menu selection.

    def _review(self):
        value = None
        try:
            self._admitted()
            value = stock.plan(secrets.token_hex(16))
        except (Blocked,OSError,ValueError,TypeError):
            pass
        try:
            self.call_from_thread(self._review_ready,value)
        except RuntimeError:
            pass  # The foreground console closed; a review has no live effect.

    def _review_ready(self,value):
        if value is not None and value.plan["generation"] != self.ownership["generation"]:
            value = None  # An old SSH menu must not start a later owner's operation.
        self.pending = value
        if value is None:
            self.busy = False
            self.note = "Не підтверджено реліз, CI або право керування. Деплой не розпочато."
            self._draw()
            return
        self.push_screen(ConfirmRelease(value),self._confirmed)

    def _confirmed(self,sha):
        review,self.pending = self.pending,None
        if sha is None or review is None:
            self.busy = False
            self.note = "Скасовано. Деплой не розпочато."
            self._draw()
            return
        result, refused = "unknown", False
        try:
            with self.suspend():
                # Keep errors inside the suspend context so the Textual driver
                # resumes even when the exact stock handoff refuses.
                try:
                    self._admitted()
                    result = stock.apply(review,sha)
                except Blocked:
                    refused = True
                except (OSError,ValueError,TypeError):
                    result = "unknown"
        except SuspendNotSupported:
            refused = True
        if refused:
            self.note = "Допуск або термінал недоступні. Штатний деплой не викликано."
        else:
            result = result if result in MESSAGES else "unknown"
            self.note = MESSAGES[result] + "\nЗапит: " + review.plan["request"]
            if result in {"running","live-intent","unknown"}:
                self.ownership = {**self.ownership, "active":review.plan["request"]}
        self.busy = False
        self._draw()


def run():
    from gfctl.tui import _require_plain_terminal
    _require_plain_terminal()
    first = stock.status()
    DeployConsole(first).run()
    return 0


def _show_dialog_result():
    # The next Textual frame restores its alternate buffer. Keep the receipt on
    # the real terminal until the operator has had a chance to read/copy it.
    if sys.stdin.isatty() and sys.stdout.isatty():
        try:
            input("\nНатисніть Enter, щоб повернутися до меню: ")
        except (EOFError, OSError, KeyboardInterrupt):
            pass  # The operation has already returned. Never replay it here.


class ManagedConsole(DeployConsole):
    """Fixed root SSH menu; the observer and the legacy v1 shell never import it."""
    TITLE = "GF3 v2 · Односерверне керування"
    BINDINGS = [("b", "backup", "Backup"), ("i", "backup_status", "Стан копії")]

    def __init__(self, first, admit):
        super().__init__(first)
        self._admit = admit

    def _admitted(self):
        try:
            self._admit()
        except (OSError, ValueError, TypeError):
            raise Blocked("operator session withdrawn; no new operation admitted") from None

    def compose(self):
        yield Static("", id="deploy-body", markup=False)
        yield Button("[11] Deploy PROD2", id="deploy-11", variant="primary")
        yield Button("[B] Backup", id="operator-backup")
        yield Button("[I] Стан / квитанція Backup", id="operator-backup-status")
        yield Footer()

    def _draw(self):
        super()._draw()
        self.query_one("#operator-backup", Button).disabled = self.busy or not self._eligible()
        self.query_one("#operator-backup-status", Button).disabled = self.busy or self.ownership["owner"] != "v2"

    def on_button_pressed(self, event: Button.Pressed):
        if event.button.id == "operator-backup":
            self.action_backup()
        elif event.button.id == "operator-backup-status":
            self.action_backup_status()
        else:
            super().on_button_pressed(event)

    def action_backup(self):
        self._backup_dialog(inspect=False)

    def action_backup_status(self):
        self._backup_dialog(inspect=True)

    def _backup_dialog(self, *, inspect):
        self.menu_prefix = False
        if self.busy or isinstance(self.screen, ModalScreen) or self.ownership["owner"] != "v2" or (not inspect and not self._eligible()):
            return
        self.busy = True
        self._draw()
        try:
            self._admitted()
            current = stock.status()
            if current["owner"] != "v2" or (not inspect and current["active"] is not None) or current["generation"] != self.ownership["generation"]:
                raise Blocked("owner changed")
            # This fixed adapter performs its own confirmation, admission, and
            # readback. A return code is not evidence that a backup exists.
            if inspect:
                from gfctl.tui.single_host_ops import run_backup_status as dialog
            else:
                from gfctl.tui.single_host_ops import run_backup as dialog
        except (Blocked, ImportError, OSError, TypeError, ValueError):
            self.note = "Backup недоступний: право керування або адаптер не підтверджено."
        else:
            try:
                with self.suspend():
                    try:
                        dialog()
                    except (Blocked, OSError, ValueError, TypeError):
                        pass
                    _show_dialog_result()
                self.note = "Сеанс Backup закрито. Результат перевіряйте за квитанцією та в історії копій."
            except SuspendNotSupported:
                self.note = "Для Backup потрібен інтерактивний термінал."
        finally:
            # Unknown or changed ownership disables writes for this entire UI.
            try:
                state = stock.status()
                if state["generation"] != self.ownership["generation"]:
                    raise Blocked("owner changed")
                self.ownership = state
            except (Blocked, OSError, ValueError, TypeError):
                self.ownership = {**self.ownership, "owner": "невідомий"}
            self.busy = False
            self._draw()


def run_managed(admit):
    from gfctl.tui import _require_plain_terminal
    _require_plain_terminal()
    admit()
    first = stock.status()
    if first["owner"] != "v2":
        raise Blocked("v2 is not the active operator; leave this session to use the original v1")
    ManagedConsole(first, admit).run()
    return 0
