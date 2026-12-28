"""Render a read-only operator snapshot and return one menu intent."""
from __future__ import annotations

from rich.text import Text
from textual.app import App
from textual.containers import Horizontal, VerticalScroll
from textual.events import Key
from textual.screen import ModalScreen
from textual.widgets import Button, Static


TITLE = "GF3 Control"
UNKNOWN = "невідомо"
MENU = (
    (("11", "deploy", "Deploy PROD2"), ("x", "app-rollback", "Rollback GF3"),
     ("a", "lifecycle", "Застосунок")),
    (("b", "backup", "Backup"), ("s", "storage", "Storage / очищення"),
     ("m", "monitor", "Моніторинг")),
    (("r", "deploy-receipt", "Квитанція Deploy"), ("i", "backup-status", "Стан Backup"),
     ("v", "app-rollback-status", "Стан Rollback GF3")),
    (("u", "update", "Оновлення gfctl"), ("q", "quit", "Вийти")),
)
KEYS = {key: intent for row in MENU for key, intent, _ in row}
KEYS["d"] = "deploy"
MENU_INTENTS = frozenset(KEYS.values())


def display(value, limit=96):
    if type(value) is not str:
        return UNKNOWN
    return "".join(char for char in value[:limit] if char.isprintable()).strip() or UNKNOWN


class Dashboard(App[str]):
    TITLE = TITLE
    AUTO_FOCUS = None
    CSS = """
    #dashboard { padding: 0 2; }
    #heading { text-style: bold; }
    #metrics, .menu-row { height: auto; }
    .metric { width: 1fr; height: auto; padding: 0 1; border: solid $primary; }
    .menu-row Button { width: 1fr; min-width: 0; height: 1; border: none; }
    #resources { width: 100%; height: 1; border: none; text-align: left; }
    #menu { margin-top: 1; }
    """

    def __init__(self, snapshot):
        super().__init__()
        self.snapshot = snapshot
        allowed = snapshot.get("allowed", list(MENU_INTENTS))
        self.allowed = {"quit"}
        if type(allowed) is list:
            self.allowed.update(intent for intent in allowed
                                if type(intent) is str and intent in MENU_INTENTS)
        self.menu_prefix = False

    def _value(self, field, limit=96):
        return display(self.snapshot.get(field), limit)

    def compose(self):
        with VerticalScroll(id="dashboard"):
            yield Static(f"{TITLE} · gfctl {self._value('version', 24)}", id="heading", markup=False)
            yield Static(
                f"Сервер {self._value('host', 63)} · {self._value('health')}"
                f"\nРеліз {self._value('release', 40)} · знімок {self._value('observed_at', 40)}",
                id="overview", markup=False,
            )
            with Horizontal(id="metrics"):
                for field, label in (("ram", "RAM"), ("cpu", "CPU"), ("disk", "Диск /")):
                    yield Static(f"{label} {self._value(field, 16)}", id=f"metric-{field}",
                                 classes="metric", markup=False)
            yield Button(Text("[T] Ресурси · показати подробиці"), id="resources")
            details = Static(
                f"Докладно · знімок {self._value('observed_at', 40)}\n"
                f"Зайнято: процесор {self._value('cpu', 16)} · RAM {self._value('ram', 16)}"
                f" · диск {self._value('disk', 16)}", id="details", markup=False,
            )
            details.display = False
            yield details
            yield Static(
                f"Guard · {self._value('guard')}\nЛокальна копія · {self._value('local_backup')}"
                f"\nOffsite · {self._value('offsite')}",
                id="protection", markup=False,
            )
            active = self.snapshot.get("active")
            owner = f"Власник керування · {self._value('owner', 32)}"
            if type(active) is str and active:
                owner += f"\nЗапит потребує перевірки · {display(active, 32)}"
            yield Static(owner, id="ownership", markup=False)
            if self.snapshot.get("tool_summary"):
                yield Static(self._value("tool_summary"), id="tool-history", markup=False)
            yield Static("Дії · Tab або клавіша в дужках · D відкриває [11]", id="menu", markup=False)
            for row in MENU:
                with Horizontal(classes="menu-row"):
                    for key, intent, label in row:
                        disabled = intent not in self.allowed
                        yield Button(Text(f"[{key.upper()}] {label}" + (" ×" if disabled else "")),
                                     id=intent, disabled=disabled)
            if MENU_INTENTS - self.allowed:
                yield Static("× Дія недоступна в поточному стані.", markup=False)

    def _choose(self, intent):
        self.menu_prefix = False
        if not isinstance(self.screen, ModalScreen) and intent in self.allowed:
            self.exit(intent)

    def on_key(self, event: Key):
        second = self.menu_prefix
        self.menu_prefix = False
        if isinstance(self.screen, ModalScreen):
            return
        key = (event.character or event.key).lower()
        if key == "t":
            self.toggle_resources()
        elif key == "1":
            if second:
                self._choose("deploy")
            else:
                self.menu_prefix = "deploy" in self.allowed
        elif key in KEYS and key != "11":
            self._choose(KEYS[key])
        else:
            return
        event.stop()
        event.prevent_default()

    def on_descendant_focus(self):
        # Tab may be consumed by the focused widget before App.on_key.
        self.menu_prefix = False

    def toggle_resources(self):
        self.menu_prefix = False
        details = self.query_one("#details", Static)
        details.display = not details.display
        label = "сховати" if details.display else "показати"
        self.query_one("#resources", Button).label = Text(f"[T] Ресурси · {label} подробиці")

    def on_button_pressed(self, event: Button.Pressed):
        if event.button.id == "resources":
            self.toggle_resources()
        else:
            self._choose(event.button.id)

    def action_quit(self):
        self._choose("quit")


def run(snapshot):
    return Dashboard(snapshot).run() or "quit"


async def smoke(snapshot):
    app = Dashboard(snapshot)
    async with app.run_test(size=(80, 24)) as pilot:
        heading = app.query_one("#heading", Static)
        button = app.query_one("#quit", Button)
        if (str(heading.content) != f"{TITLE} · gfctl {display(snapshot.get('version'), 24)}"
                or heading.region.height == 0 or not button.visible):
            return False
        await pilot.press("q")
    return app.return_value == "quit"
