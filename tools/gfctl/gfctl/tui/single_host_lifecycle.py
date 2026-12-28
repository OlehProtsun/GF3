"""Fixed SSH controls for the existing GF3 application container, never the observer."""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from rich.text import Text
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Static

from gfctl.adapters import single_host_deploy as stock
from gfctl.adapters import single_host_lifecycle_control as bridge

COMMANDS = {"app-start":"START", "app-stop":"STOP", "app-restart":"RESTART"}
IMPACT = {"app-start": "Запуститься наявний контейнер GF3.",
          "app-stop": "GF3 та HTTPS-функції застосунку стануть недоступними до окремого Start.",
          "app-restart": "GF3 короткочасно стане недоступним до перевірки готовності."}
PHASES = {"lifecycle-completed": "Штатна квитанція підтверджує виконання. Це не поточний стан застосунку.",
          "refused-before-live-intent": "Відмовлено до зміни контейнера.",
          "running": "Запит відкрито. Не повторюйте дію.",
          "live-intent": "Контейнер міг змінитися. Результат не підтверджено. Не повторюйте дію."}


def _backend():
    # Fixed import only; no supplied path, shell, action arguments or fallback to Docker.
    from gfctl.adapters import single_host_lifecycle_operator
    return single_host_lifecycle_operator


STOCK_CAPTION = "Застосунок GF3"
LAB_CAPTION = "Ізольований LAB · Застосунок GF3"


@dataclass(frozen=True)
class AppSession:
    """In-process presentation bindings, not a credential. Never decoded from user input.

    The stock menu creates only stock_session; a separately commissioned LAB
    process can reuse the presentation against its own narrower, verified authority.
    All authority and effect validation belong to the controller, not the caption.
    """
    generation: int
    admit: Callable
    owner: Callable
    backend: Callable
    caption: str

    def __post_init__(self):
        stock.need(self.caption in (STOCK_CAPTION,LAB_CAPTION) and type(self.generation) is int)

    def verify_owner(self, *, idle):
        self.admit()
        state = self.owner()
        stock.need(state["owner"] == "v2" and type(state["generation"]) is int and
                   state["generation"] == self.generation and (not idle or state["active"] is None))
        return state


def stock_session(generation, admit):
    return AppSession(generation, admit, stock.status, _backend, STOCK_CAPTION)


class LifecycleMenu(ModalScreen[str | None]):
    BINDINGS = [("escape","close","Закрити"), ("1","review('app-start')","Start"),
                ("2","review('app-stop')","Stop"), ("3","review('app-restart')","Restart"),
                ("i","receipt","Стан запиту")]
    CSS = """
    LifecycleMenu { align: center middle; }
    #app-box { width: 76; max-width: 100%; height: auto; padding: 1 2; border: solid cyan; background: $surface; }
    .app-actions { height: auto; }
    .app-actions Button { width: auto; min-width: 16; }
    #app-state { height: auto; margin: 1 0; }
    """

    def __init__(self, session):
        super().__init__()
        self.session = session
        self.available = frozenset()

    def compose(self):
        with Vertical(id="app-box"):
            yield Static(self.session.caption+" · Start / Stop / Restart", markup=False)
            yield Static("Перевіряю власника і стан контейнера. Змін немає.", id="app-state", markup=False)
            with Horizontal(classes="app-actions"):
                for key, action in enumerate(COMMANDS, 1):
                    yield Button(Text(f"[{key}] {COMMANDS[action].title()}"), id=action, disabled=True)
            with Horizontal(classes="app-actions"):
                yield Button(Text("[I] Стан запиту"), id="app-receipt")
                yield Button("Закрити", id="app-close")

    def on_mount(self):
        self.query_one("#app-close", Button).focus()
        self.run_worker(self._read, thread=True, exit_on_error=False)

    def _read(self):
        state, actions = "Керування заблоковано. Не підтверджено власника, стан контейнера або політику доступу.", ()
        try:
            before = self.session.verify_owner(idle=False)
            if before["active"] is not None:
                state = "Є незавершений запит. Доступна лише його квитанція."
            else:
                status = self.session.backend().status()
                # Operational facts only. None of these grants permission to apply.
                offered = status["can_review_actions"]
                stock.need(type(offered) in (list, tuple) and len(offered) <= 3
                           and len(offered) == len(set(offered)) and all(x in COMMANDS for x in offered)
                           and status["owner"] == "v2" and status["active"] is None
                           and type(status["generation"]) is int and status["generation"] == self.session.generation
                           and status["state"] in ("running","exited") and set(offered) <=
                           ({"app-stop","app-restart"} if status["state"]=="running" else {"app-start"}))
                stock.need(self.session.verify_owner(idle=True) == before)
                actions = tuple(offered)
                state = ("Контейнер працює. " if status["state"] == "running" else "Контейнер зупинено. ")
                state += ("Вибір дії відкриває перевірку; підтвердження окреме." if actions
                          else "Немає дій з перевіреними передумовами.")
        except Exception:
            pass  # No raw privileged error text or unverified action reaches the terminal.
        try:
            self.app.call_from_thread(self._ready, state, actions)
        except RuntimeError:
            pass

    def _ready(self, state, actions):
        if self.app.screen is not self:
            return
        self.available = frozenset(actions)
        self.query_one("#app-state", Static).update(state)
        for action in COMMANDS:
            self.query_one("#"+action, Button).disabled = action not in self.available

    def action_close(self):
        self.dismiss(None)

    def action_review(self, action):
        if action in self.available:
            self.dismiss(action)

    def action_receipt(self):
        self.dismiss("receipt")

    def on_button_pressed(self, event: Button.Pressed):
        key = event.button.id
        if key == "app-close":
            self.action_close()
        elif key == "app-receipt":
            self.action_receipt()
        elif key in COMMANDS:
            self.action_review(key)


def _exact_preview(envelope, action, generation):
    stock.need(type(envelope) is dict and envelope.keys() == {"plan","native"})
    native = bridge.checked_native(envelope["native"])
    doc = envelope["plan"]
    stock.need(type(doc) is dict and doc.get("kind") == stock.KIND+"-app-plan" and
               doc.get("owner") == "v2" and type(doc.get("generation")) is int and
               doc["generation"] == generation and doc.get("action") == action and
               native["action"] == COMMANDS[action].lower() and native["request_id"] == doc.get("request") and
               doc.get("boot") == native["before"]["boot"] and doc.get("target") == bridge.native.digest(native) and
               doc.get("issued") == native["issued"] and doc.get("expires") == native["expires"] and
               native["issued"] <= time.time() < native["expires"])
    return doc, native["before"]


def run_review(action, generation, admit, *, confirm=None):
    return review_at_terminal(stock_session(generation, admit), action, confirm=confirm)


def review_at_terminal(session, action, *, confirm=None):
    from gfctl.tui import _require_plain_terminal
    from gfctl.tui.single_host_ops import _finish_on_hangup
    _require_plain_terminal()
    stock.root_terminal()
    request = None
    apply_called = False
    try:
        stock.need(action in COMMANDS)
        session.verify_owner(idle=True)
        ctl = session.backend()
        envelope = ctl.plan(action)
        doc,before = _exact_preview(envelope, action, session.generation)
        displayed = stock.canonical(envelope)
        request = doc["request"]
        word = COMMANDS[action]
        print(f"{session.caption} · {word}\n{IMPACT[action]}\nРеліз: {before['revision']}\n"
              f"Контейнер: {before['container']}\nОбраз: {before['image']}\nЗапит: {request}")
        if (confirm or input)(f"Введіть {word}, щоб виконати цю дію один раз; Enter скасовує: ").strip() != word:
            print("Скасовано. Контейнер не змінено.")
            return 0
        session.verify_owner(idle=True)
        stock.need(stock.canonical(envelope) == displayed)
        _exact_preview(envelope, action, session.generation)
        with _finish_on_hangup():
            apply_called = True
            outcome = ctl.apply(envelope, word)
        session.admit()
        found = ctl.inspect_request(request)
        row = outcome["receipt"]
        stock.need(type(row) is dict and row.get("status") == "lifecycle-completed" and
                   row.get("action") == action and row.get("target") == doc["target"] and
                   row.get("boot") == doc["boot"] and row.get("generation") == session.generation and
                   row.get("issued") == doc["issued"] and row.get("approval") == bridge.native.digest(doc) and
                   stock.exact(row.get("result_sha256"),64) and
                   found.get("request") == request and found.get("action") == action and
                   found.get("status") == row["status"])
        session.admit()
        print(f"{word}: виконання підтверджено квитанцією. Запит: {request}")
        return 0
    except bridge.RenewBeforeStop:
        print("До завершення підписаного еталона лишилося менш ніж 30 хвилин. Перш ніж зупиняти GF3, "
              "підготуйте gfctl-v2 --lifecycle-proposal для незалежного поновлення підпису.")
        if apply_called: print(f"Перевірте квитанцію [A] → [I], запит: {request}. Автоматичного повтору немає.")
        else: print("Stop не запускали.")
        return 3
    except (Exception, KeyboardInterrupt):
        if apply_called:
            print(f"Результат не підтверджено. Не повторюйте дію. Перевірте [A] → [I], запит: {request}")
        else:
            print("Дію не запускали: перевірте власника v2, стан контейнера та підписаний доказ схеми і процесів запису.")
        return 3


def run_receipt(generation, admit, hint=None):
    return receipt_at_terminal(stock_session(generation, admit), hint)


def receipt_at_terminal(session, hint=None):
    """Inspect one lifecycle request. No plan, apply, reconcile or retry exists in this path."""
    from gfctl.tui import _require_plain_terminal
    _require_plain_terminal()
    stock.root_terminal()
    try:
        session.verify_owner(idle=False)
        print(session.caption+" · Квитанція Start / Stop / Restart")
        if stock.exact(hint,32):
            print("Активний запис із меню (тип ще не перевірено):",hint)
            request=input("Enter: перевірити саме його; або введіть інший ID: ").strip() or hint
        else:
            request=input("Номер запиту Start / Stop / Restart (32 символи; Enter скасовує): ").strip()
            if not request:
                return 0
        stock.need(stock.exact(request,32))
        out=session.backend().inspect_request(request)
        session.verify_owner(idle=False)
        stock.need(out.get("request")==request)
        if out.get("status")=="not-admitted":
            print("У перевіреному журналі цього запиту немає. Нову дію не запускали.")
            return 0
        stock.need(out.get("action") in COMMANDS and out.get("status") in PHASES)
        print(f"{COMMANDS[out['action']]} · {request}\n{PHASES[out['status']]}")
        return 0
    except (Exception, KeyboardInterrupt):
        print("Квитанцію цієї дії не підтверджено. Не повторюйте дію автоматично.")
        return 3
