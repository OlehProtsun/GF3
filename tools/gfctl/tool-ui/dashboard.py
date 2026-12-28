"""Read-only, single-host console. Only an existing menu intent leaves this UI."""
from __future__ import annotations

import re

from rich.text import Text
from textual.app import App
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.events import Key, Resize
from textual.screen import ModalScreen
from textual.widgets import Button, Static


TITLE = "GF3 Control"
UNKNOWN = "невідомо"
# Groups are visual only: the Core still owns every permission and action.
GROUPS = (
    ("app", "Реліз і застосунок", (
        ("11", "deploy", "Розгорнути GF3"), ("a", "lifecycle", "Керування GF3"),
        ("x", "app-rollback", "Відкотити GF3"), ("r", "deploy-receipt", "Звіт Deploy"),
        ("v", "app-rollback-status", "Стан відкату"))),
    ("data", "Дані та сервер", (
        ("m", "monitor", "Моніторинг"), ("s", "storage", "Диск і очищення"),
        ("b", "backup", "Створити копію"), ("i", "backup-status", "Стан копії"))),
    ("tool", "Інструмент gfctl", (
        ("u", "update", "Оновити gfctl"), ("t", "resources", "Деталі стану"),
        ("q", "quit", "Вийти"))),
)
KEYS = {key: intent for _, _, rows in GROUPS for key, intent, _ in rows if key != "t"}
KEYS["d"] = "deploy"
MENU_INTENTS = frozenset(KEYS.values())

AQUA, LILAC, BLUE = "#6bdce8", "#c5a5ff", "#93bbff"
MINT, GOLD, CORAL, DIM = "#78dfac", "#ffd080", "#ff9b98", "#afbfcd"
TRACK = "#54677d"
UTC = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
HEALTH = {"GF3 справний": ("● GF3 працює", MINT), "несправність GF3": ("! Несправність GF3", CORAL),
          "стан GF3 неповний": ("? Дані GF3 неповні", GOLD)}
GUARD = {"completed": ("Цикл завершено", MINT), "running": ("Перевіряє", BLUE),
         "failed": ("Помилка", CORAL), "missed": ("Цикл пропущено", CORAL),
         "skipped": ("Перевірку пропущено", GOLD), "not_installed": ("Не встановлено", GOLD),
         "not_scheduled": ("Не заплановано", GOLD), "unverified": ("Не підтверджено", GOLD),
         "очікує першого запуску": ("Очікує запуску", BLUE),
         "first_scheduled": ("Заплановано", BLUE), "first_dispatch": ("Очікує запуску", BLUE)}
OFFSITE = {"BX11: справне": ("Справне", MINT), "BX11: увага": ("Потребує уваги", GOLD),
           "BX11: зупинено": ("Зупинено", CORAL)}
MISSING = ("Немає даних", DIM)


def display(value, limit=96):
    if type(value) is not str:
        return UNKNOWN
    return "".join(char for char in value[:limit] if char.isprintable()).strip() or UNKNOWN


def timestamp(value):
    return value.replace("T", " ").replace("Z", " UTC") if UTC.fullmatch(value) else "Немає даних"


def action_label(key, label, disabled=False):
    return Text.assemble((f"[{key.upper()}] ", "bold"), "× " if disabled else "", label)


def percent(raw):
    return (int(raw[:-1]) if type(raw) is str and
            re.fullmatch(r"(?:100|[1-9]?[0-9])%", raw) else None)


def gib(raw):
    return raw.removesuffix(" GiB") if type(raw) is str and re.fullmatch(r"[0-9]{1,8}\.[0-9]{2} GiB", raw) else None


class Metric(Static):
    """Render the already-observed integer percentage, never probe the host."""
    def __init__(self, field, title, raw, accent, *, details=None):
        super().__init__(id=f"metric-{field}", classes="metric", markup=False)
        self.field, self.caption, self.accent = field, title, accent
        self.percent = percent(raw)
        self.details = details or {}
        self.draw(12)

    def draw(self, width):
        n = self.percent
        tone = self.accent
        if n is None:
            value, hint = "—", "Немає даних"
        elif self.field == "disk":
            free = 100 - n
            value, hint = f"{n}%", f"{free}% вільно"
            # Same display thresholds as the existing disk doctor (not a gate).
            if free <= 5:
                tone, hint = CORAL, hint + " · критично"
            elif free <= 15:
                tone, hint = GOLD, hint + " · мало"
            elif (size := gib(self.details.get("disk_free"))) is not None:
                full = f"{free}% · {size} GiB вільно"
                if len(full) <= width:
                    hint = full
        else:
            value = f"{n}%"
            hint = f"{100-n}% доступно" if self.field == "ram" else "завантаження"
            if self.field == "ram":
                used, total = gib(self.details.get("ram_used")), gib(self.details.get("ram_total"))
                if used is not None and total is not None and float(used) <= float(total):
                    full = f"{used}/{total} GiB зайнято"
                    if len(full) <= width:
                        hint = full
        width = max(1, min(64, width))
        row = Text.assemble((self.caption + "  ", "bold"), (value, "bold " + (tone if n is not None else DIM)), "\n")
        if n is None:
            row.append("┄" * width, TRACK)
        else:
            filled = round(n * width / 100)
            row.append("▌" * filled, tone)
            row.append("░" * (width - filled), TRACK)
        row.append("\n" + hint, tone if tone in {GOLD, CORAL} else DIM)
        self.update(row)

    def on_resize(self, event: Resize):
        self.draw(min(self.content_size.width, max(1, self.app.size.width - 6)))


class Dashboard(App[str]):
    TITLE = TITLE
    AUTO_FOCUS = None
    CSS = """
    Screen { background: #10151d; color: #e2ecf6; align-horizontal: center; }
    #dashboard { width: 100%; max-width: 122; height: 100%; padding: 0 1;
                 scrollbar-size-vertical: 1; }
    #top { height: 1; background: #20394c; }
    #heading { width: 1fr; padding: 0 1; color: #a0edf1; text-style: bold; }
    #top-spacer { display: none; width: 1fr; }
    #health { width: auto; padding: 0 1; background: #1b2a34; }
    #health.healthy-status { color: #78dfac; }
    #health.warning-status { color: #ffd080; }
    #health.error-status { color: #ff9b98; }
    #health.unknown-status { color: #afbfcd; }
    #overview, #ownership { color: #b6c8d8; height: auto; }
    .section { margin-top: 1; height: 1; color: #c9dbea; text-style: bold; }
    #metrics, #protection, #menu { height: auto; }
    .metric, .signal, .action-group { width: 1fr; min-width: 0; margin-right: 1; padding: 0 1; }
    .metric { height: auto; min-height: 3; background: #1a2c39; border-left: thick #395868; }
    #metric-disk { width: 1.15fr; border-left: thick #6bdce8; }
    #metric-ram { border-left: thick #ad95dc; }
    #metric-cpu { border-left: thick #769bd0; }
    .signal { height: 2; background: #18252f; }
    #details { height: auto; color: #c4d2df; background: #1a2633; padding: 0 1; }
    .action-group { height: 6; background: #192734; }
    .group-title { height: 1; text-style: bold; }
    #group-app .group-title { color: #89dfe6; }
    #group-data .group-title { color: #90b8ff; }
    #group-tool .group-title { color: #c5a5ff; }
    .action-group Button { width: 100%; min-width: 0; height: 1; border: none;
                           content-align: left middle; text-align: left; text-style: none; padding: 0;
                           background: #192734; color: #e2ecf6; }
    Button.deploy { color: #8fe6eb; }
    Button.app-rollback { color: #ffb6a8; }
    Button.update { color: #dcc2ff; }
    .action-group Button:hover { background: #2a4256; }
    .action-group Button:focus { background: #badff4; color: #101923; text-style: bold; }
    .action-group Button:disabled { background: #192734; color: #8d9dab; text-style: dim; }
    #tool-history { color: #bba8da; height: auto; }
    #help { color: #acbdcc; height: auto; }
    .short .section { margin-top: 0; }
    .roomy #dashboard { padding: 1 2; }
    .roomy #top { background: #10151d; }
    .roomy #heading { width: auto; background: #6bdce8; color: #101923; }
    .roomy #top-spacer { display: block; }
    .roomy #health.healthy-status { background: #78dfac; color: #101923; }
    .roomy #health.error-status { background: #ff9b98; color: #101923; }
    .roomy #health.warning-status { background: #ffd080; color: #101923; }
    .roomy .action-group { height: 8; padding: 0 1; border: round #6985ad; background: #18212c; }
    .roomy #group-app { border: round #6bdce8; background: #172a35; }
    .roomy #group-app Button { background: #172a35; }
    .roomy #group-app Button:focus { background: #badff4; color: #101923; }
    .roomy #group-app Button:disabled { background: #172a35; color: #8d9dab; }
    .roomy .metric { height: 5; padding: 0 1; border: round #495565; background: #18212c; }
    .roomy #metric-disk { border: round #6bdce8; background: #172a35; }
    .roomy #metric-ram { border: round #495565; }
    .roomy #metric-cpu { border: round #495565; }
    .roomy .signal { height: 4; padding: 0 1; border: round #495565; background: #18212c; }
    .roomy #details { border: round #ad95dc; padding: 0 1; background: #18212c; }
    .narrow #top { layout: vertical; height: auto; }
    .narrow #heading, .narrow #health { width: 100%; height: auto; }
    .narrow #top-spacer { display: none; }
    .narrow #metrics, .narrow #protection, .narrow #menu { layout: vertical; }
    .narrow .metric, .narrow .signal, .narrow .action-group { width: 100%; margin-right: 0; }
    .narrow #metric-disk { width: 100%; }
    .narrow .action-group { height: auto; margin-bottom: 1; }
    /* A neutral fallback for shells that cannot render the full RGB palette. */
    .limited #top { background: #393939; }
    .limited #health, .limited .metric, .limited .signal, .limited .action-group, .limited #details { background: #252525; }
    .limited .action-group Button { background: #252525; }
    .limited .action-group Button:disabled { background: #252525; }
    .limited .action-group Button:focus { background: #badff4; color: #101923; }
    .limited #group-app, .limited #metric-disk { background: #252525; }
    .limited #group-app Button { background: #252525; }
    .limited #group-app Button:disabled { background: #252525; }
    .limited #group-app Button:focus { background: #badff4; color: #101923; }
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

    def query_metric(self, field):
        raw = self.snapshot.get(field)
        return raw if percent(raw) is not None else UNKNOWN

    def on_resize(self, event: Resize):
        w, h = event.size
        self.screen.set_class(w < 80, "narrow")
        self.screen.set_class(h < 27, "short")
        self.screen.set_class(w >= 100 and h >= 32, "roomy")
        self.screen.set_class(self.console.color_system != "truecolor", "limited")

    def compose(self):
        host, release, owner = self._value("host", 63), self._value("release", 40), self._value("owner", 32)
        health_state = self.snapshot.get("health")
        health, tone = HEALTH.get(health_state if type(health_state) is str else "", ("? Стан GF3 невідомий", DIM))
        health_class = {MINT: "healthy-status", GOLD: "warning-status", CORAL: "error-status"}.get(tone, "unknown-status")
        guard, offsite = self._value("guard", 160), self._value("offsite", 200)
        guard_state = guard.partition(" · ")[0] if self.snapshot.get("guard") == guard else None
        site_state = offsite.partition(" · ")[0] if self.snapshot.get("offsite") == offsite else None
        saved, observed = timestamp(self._value("local_backup")), timestamp(self._value("observed_at"))
        with VerticalScroll(id="dashboard"):
            with Horizontal(id="top"):
                yield Static(f"{TITLE} · gfctl {self._value('version', 24)}", id="heading", markup=False)
                yield Static("", id="top-spacer", markup=False)
                yield Static(Text(health, style="bold"), id="health", classes=health_class)
            yield Static(Text.assemble(("Сервер  ", DIM), (host, "bold"), "   ·   Реліз GF3  ", release), id="overview")
            who = Text.assemble(("Керує  ", DIM), owner, "   ·   Знімок  ", observed)
            if type(self.snapshot.get("active")) is str and self.snapshot["active"]:
                who.append("   ! Запит потребує перевірки: " + self._value("active", 32), GOLD)
            yield Static(who, id="ownership")
            yield Static("01  РЕСУРСИ СЕРВЕРА  /  використання", classes="section", markup=False)
            with Horizontal(id="metrics"):
                for field, title, accent in (("disk", "Диск /", AQUA), ("ram", "RAM сервера", LILAC), ("cpu", "CPU", BLUE)):
                    yield Metric(field, title, self.snapshot.get(field), accent, details=self.snapshot)
            yield Static("02  ЗАХИСТ І КОПІЇ", classes="section")
            with Horizontal(id="protection"):
                for label, (value, color) in (
                    ("Локальна копія · UTC", (saved.removesuffix(" UTC"), BLUE if saved != "Немає даних" else DIM)),
                    ("BX11 · звіт v2", OFFSITE.get(site_state, ("Немає даних v2", DIM))),
                    ("Guard · цикл", GUARD.get(guard_state, MISSING)),
                ):
                    yield Static(Text.assemble((label, "bold"), "\n", (value, color)), classes="signal")
            details = Static(Text.assemble(("Показники: ", "bold"),
                                           " · ".join(f"{label} {self.query_metric(field)}" for field, label in
                                                     (("disk", "Диск /"), ("ram", "RAM"), ("cpu", "CPU"))),
                                           "\n", ("Диск доступно: ", "bold"), self._value("disk_free"),
                                           " · RAM зайнято / усього: ", self._value("ram_used"), " / ", self._value("ram_total"),
                                           "\n", ("Guard: ", "bold"), guard,
                                           "\n", ("Сховище: ", "bold"), offsite,
                                           "\n", ("BX11: ", "bold"), "Окремі legacy-копії цим звітом не перевіряються."), id="details")
            details.display = False
            yield details
            yield Static("03  ДІЇ  /  обери за призначенням", classes="section", markup=False)
            with Horizontal(id="menu"):
                for slug, title, rows in GROUPS:
                    with Vertical(id="group-" + slug, classes="action-group"):
                        yield Static(title, classes="group-title", markup=False)
                        for key, intent, label in rows:
                            disabled = intent != "resources" and intent not in self.allowed
                            yield Button(action_label(key, label, disabled), id=intent, classes=intent, disabled=disabled)
            if self.snapshot.get("tool_summary"):
                yield Static(self._value("tool_summary"), id="tool-history", markup=False)
            help_line = "Tab / Enter · клавіша в дужках · D = 11 · Q вихід"
            if MENU_INTENTS - self.allowed:
                help_line += " · × недоступно"
            yield Static(help_line, id="help", markup=False)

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
        label = "Менше деталей" if details.display else "Деталі стану"
        self.query_one("#resources", Button).label = action_label("t", label)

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
