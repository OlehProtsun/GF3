"""Trusted APP intents for the isolated TOOL dashboard."""
from __future__ import annotations

import os
import secrets
import sys
import time

from rich.console import Console, Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from textual.app import App
from textual.containers import Grid, VerticalScroll
from textual.css.query import NoMatches
from textual.events import Key, Resize
from textual.widgets import Button, Footer, Static
import gfctl_overview as overview
import gfctl_runtime_logs as runtime_logs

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

# Only established display strings cross these presentation helpers. No plan, gate,
# permission or confirmation token is interpreted here.
AQUA, BLUE, LILAC, GOLD, CORAL, DIM = "#6bdce8", "#93bbff", "#c5a5ff", "#ffd080", "#ff9b98", "#afbfcd"
DIALOG_HEADINGS = {
    "storage": ("ДИСК І СХОВИЩЕ", "Огляд використання диска · захищені дані · кеші gfctl", BLUE),
    "backup": ("ЛОКАЛЬНА РЕЗЕРВНА КОПІЯ", "SQLite · WAL · медіа · маніфест", BLUE),
    "backup-status": ("СТАН КОПІЇ ТА RESTORE", "Перевірка конкретного запиту · пробне відновлення, якщо доступно", BLUE),
    "app-rollback": ("ВІДКАТ GF3", "Попередній перевірений образ · без повернення бази даних у минуле", CORAL),
    "app-rollback-status": ("КВИТАНЦІЯ ВІДКАТУ", "Звірка конкретного запиту", LILAC),
}


def _observe():
    try:
        view = summary.snapshot()
        return view if summary.usable(view, time.time()) else None
    except summary.workload.FAIL:
        return None


def _safe(value):
    return "".join(ch for ch in value if ch.isprintable() or ch == "\n")


def terminal_card(title, body, accent=AQUA):
    """Use the real terminal's negotiated colours; keep complete literal text."""
    out = Console(file=sys.stdout, markup=False, highlight=False, emoji=False)
    out.print(Panel(Text(_safe(body)), title=Text(title, style="bold " + accent),
                    title_align="left", border_style=accent, padding=(0, 1)))


def deploy_summary(text):
    """Format the existing reviewed summary without hiding or changing a fact."""
    rows = _safe(text).splitlines()
    # Keep every original line, including full SHAs, EF list, and interruption warning.
    sections = []
    start = []
    for row in rows:
        if row.startswith("Міграції EF (") and start:
            sections.append(("01  РЕЛІЗ І ДОКАЗИ", start, AQUA)); start = []
        if row.startswith("Запит: ") and len(sections) == 1:
            sections.append(("02  БАЗА ДАНИХ І ЗАХИСТ", start, GOLD)); start = []
        start.append(row)
    if len(sections) != 2:
        terminal_card("GF3 · DEPLOY", text)
        return
    sections.append(("03  ПІДТВЕРДЖЕННЯ", start, LILAC))
    for title, lines, accent in sections:
        terminal_card(title, "\n".join(lines).strip("\n"), accent)


def action_confirm(prompt):
    # The existing _confirm still flushes input, reads exactly one line and
    # interprets it exactly as before. There is no new confirmation path.
    Console(file=sys.stdout, markup=False, highlight=False, emoji=False).rule(
        Text("ПІДТВЕРДЖЕННЯ ДІЇ", style="bold " + GOLD), style=GOLD, align="left")
    return _confirm(prompt)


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
    total_ram, available_ram = value("ram_total_bytes"), value("ram_available_bytes")
    ram_sizes = (type(total_ram) is int and type(available_ram) is int
                 and 0 <= available_ram <= total_ram and total_ram > 0)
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
        observed_at=summary.utc(view["at"]),
        cpu=summary.number(value("cpu_percent"), "%"),
        ram=summary.number(value("ram_used_percent"), "%"),
        ram_used=summary.size(total_ram - available_ram if ram_sizes else None),
        ram_total=summary.size(total_ram if ram_sizes else None),
        disk=summary.number(100 - disk if disk is not None else None, "%"),
        disk_free=summary.size(value("disk_available_bytes")),
        guard=_safe(f"{guard} · останній завершений {summary.stamp(last)} · наступний {summary.stamp(value('guard_next_at'))}"),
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
            deploy_summary(screen._summary)
            if action_confirm("Введіть Y для встановлення або Enter для скасування: ").lower() != "y":
                print("Скасовано. Деплой не розпочато.")
                return 1
        else:
            terminal_card("GF3 · DEPLOY", f"Розгортання PROD2 · SHA {doc['target']}\nЗапит: {request}\n"
                          f"Канонічний push CI: запуск {doc['ci']['run']}, спроба {doc['ci']['attempt']}")
        check(idle=True)
        stock.reviewed_plan({"plan": doc, "confirmation": native.approval}, request, int(time.time()))
    except daily.DailyHold as error:
        terminal_card("HOLD · DEPLOY", f"HOLD: {DAILY_HOLD.get(error.step, DAILY_HOLD['unknown'])}. Деплой не розпочато.", GOLD)
        return 3
    except (Exception, KeyboardInterrupt):
        terminal_card("DEPLOY · НЕ ДОПУЩЕНО", "Не підтверджено реліз, CI або право керування. Деплой не розпочато.", CORAL)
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
    terminal_card("РЕЗУЛЬТАТ DEPLOY", f"{MESSAGES[result]}\nЗапит: {request} · {result} · {elapsed} с (не простій)",
                  "#78dfac" if result == "release-completed" else GOLD)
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
    terminal_card("КВИТАНЦІЯ DEPLOY", "Лише читання · перевірка конкретного запиту", LILAC)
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
    terminal_card("ЗВІРЕНИЙ ЗАПИС КОНТРОЛЕРА", deploy_receipt_text(receipt), LILAC)
    return 0


MONITOR_SECTIONS = (
    (("Час роботи", "CPU", "RAM доступно", "Swap", "Вільний диск", "Вільний диск %"), "01  РЕСУРСИ СЕРВЕРА"),
    (("Мережа RX", "Мережа TX"), "02  МЕРЕЖА"),
    (("Потрібен reboot",), "03  СТАН ОС"),
)
MONITOR_GROUPS = (
    MONITOR_SECTIONS,
    ((("Контейнер", "Docker health", "Nginx"), "01  КОНТЕЙНЕРИ"),
     (("HTTPS", "GF3 health", "З’єднання з БД"), "02  ДОСТУП І ДАНІ"),
     (("Автозапуск", "Рестарти"), "03  ПОЛІТИКА ЗАПУСКУ")),
    ((("systemd", "Failed units", "Docker", "SSH", "Ядро"), "01  СИСТЕМНІ СЛУЖБИ"),
     (("Стан Guard", "Останній Guard", "Наступний Guard"), "02  GUARD · ЦИКЛ І ОСТАННІЙ ЗАПИС")),
    ((("Метадані", "Кількість", "Остання копія", "Давність"), "01  ЛОКАЛЬНІ АВТОМАТИЧНІ КОПІЇ v1"),),
    ((("Активне ядро", "Встановлено ядер", "Встановлені версії", "Потрібен reboot"), "01  ЯДРО ОС"),
     (("systemd", "Failed units", "Служби у стані failed", "Docker зараз", "Автозапуск Docker", "Автозапуск containerd", "SSH socket зараз", "Автозапуск SSH socket", "SSH service зараз", "Автозапуск SSH service"), "02  СЛУЖБИ"),
     (("GF3 зараз", "Політика запуску GF3", "Nginx зараз", "HTTPS", "БД"), "03  GF3"),
     (("Стан Guard", "Останній Guard", "Наступний Guard", "Остання локальна копія v1"), "04  ЗАХИСТ І КОПІЇ"),
     (("CPU", "RAM доступно", "Swap усього", "Вільний диск /"), "05  РЕСУРСИ")),
    (),
)

DISPLAY_STATES = {
    "running": ("Працює", "#78dfac"), "active": ("Активний", "#78dfac"),
    "ok": ("Справно", "#78dfac"), "healthy": ("Справний", "#78dfac"),
    "fail": ("Помилка", CORAL), "failed": ("Помилка", CORAL), "unhealthy": ("Несправний", CORAL),
    "missed": ("Пропущено", CORAL), "degraded": ("Погіршено", CORAL), "required": ("Потрібно", GOLD),
    "stopped": ("Зупинено", CORAL), "unverified": ("Не підтверджено", GOLD),
    "not_requested": ("Не запитано", DIM), "present": ("Наявні", BLUE), "partial": ("Неповні", GOLD),
    "absent": ("Відсутній", GOLD), "enabled": ("Увімкнено", BLUE), "disabled": ("Вимкнено", DIM),
    "completed": ("Завершено", "#78dfac"), "first_scheduled": ("Заплановано", BLUE),
    "first_dispatch": ("Очікує", BLUE), "skipped": ("Пропущено", GOLD), "unknown": ("Невідомо", GOLD),
}


def monitor_cards(tab, body):
    """Group the exact typed renderer output; if its format changes, show it whole."""
    if not isinstance(body, Text):
        return body
    lines = body.split("\n", allow_blank=True)
    sections = MONITOR_GROUPS[tab]
    if len(lines) < 2 or not lines[0].plain.startswith("GF3 · "):
        return Panel(body, border_style=GOLD, title="Дані ще не підтверджено", title_align="left")
    cards = [lines[0], lines[1]]
    offset = 2
    for labels, title in sections:
        table = Table.grid(expand=True, padding=(0, 1))
        table.add_column(style="bold", ratio=2)
        table.add_column(ratio=3, overflow="fold")
        for label in labels:
            if offset >= len(lines) or not lines[offset].plain.startswith(label + "  "):
                return Panel(body, border_style=BLUE, title="Спостереження", title_align="left")
            value = lines[offset][len(label) + 2:]
            if value.plain in DISPLAY_STATES:
                caption, color = DISPLAY_STATES[value.plain]
                value = Text(f"{caption} ({value.plain})", style=color)
            table.add_row(Text(label), value)
            offset += 1
        cards.append(Panel(table, title=Text(title, style="bold " + AQUA), title_align="left", border_style=BLUE, padding=(0, 0)))
    extra = Text("\n").join(lines[offset:])
    if extra.plain.strip():
        # Preserve the existing history and separate v2 offsite report, without
        # implying that the latter validates the separate legacy job.
        divider = extra.plain.find("Окреме offsite-спостереження\n") if tab == 3 else -1
        if divider >= 0:
            cards.append(Panel(extra[:divider], title=Text("02  ІСТОРІЯ КОПІЙ v1", style="bold " + LILAC), title_align="left", border_style=LILAC, padding=(0, 1)))
            extra = extra[divider:]
        title = {2: "03  ІСТОРІЯ GUARD", 3: "03  ОКРЕМИЙ ЗВІТ BX11 v2" if divider >= 0 else "02  ІСТОРІЯ КОПІЙ І ОКРЕМИЙ ЗВІТ BX11", 5: "01  ЖУРНАЛИ І ПОШТА"}.get(tab, "ДЕТАЛІ ТА ОБМЕЖЕННЯ")
        cards.append(Panel(extra, title=Text(title, style="bold " + LILAC), title_align="left", border_style=LILAC, padding=(0, 1)))
    return Group(*cards)


class StyledMonitorPanel(MonitorPanel):
    """Same observer, refresh and keyboard handler, with the Dashboard visual system."""
    CSS = """
    StyledMonitorPanel { background: #101923; color: #e2ecf6; }
    #monitor-heading { background: #20394c; color: #a0edf1; text-style: bold; height: auto; padding: 0 1; }
    #summary-tabs { height: auto; grid-size: 8; grid-columns: 1fr; grid-rows: 2; grid-gutter: 0 1; background: #192734; padding: 0 1; }
    #summary-tabs Button { width:100%; min-width:0; height:2; border:none; color:#93bbff; background:#192734; content-align:center middle; text-style:bold; padding:0; }
    #summary-tabs Button:focus { background:#374a60; color:#e2ecf6; }
    #summary-tabs Button.selected, #summary-tabs Button.selected:focus { background:#badff4; color:#101923; }
    #summary-container { height: 1fr; padding: 0 1; scrollbar-size-vertical: 1; }
    #summary-details { height: auto; }
    """
    RUNTIME_TABS={7:'backend',8:'nginx'}

    def __init__(self):
        super().__init__()
        self.runtime_result=None
        self.runtime_busy=False
        self.runtime_fetching=None

    def compose(self):
        yield Static("GF3 CONTROL  /  МОНІТОРИНГ  ·  Лише читання  ·  Esc назад", id="monitor-heading", markup=False)
        with Grid(id="summary-tabs"):
            for index,label in enumerate(("Хост", "GF3", "Guard", "Копії", "Reboot", "Події gfctl", "GF3 Logs", "Nginx Logs"),1):
                yield Button(f"[{index}] {label}",id=f"monitor-tab-{index}")
        with VerticalScroll(id="summary-container"):
            yield Static(id="summary-details", markup=False)
        yield Footer()

    def resize_tabs(self,width):
        try:
            grid=self.query_one('#summary-tabs',Grid)
        except NoMatches:
            return
        grid.styles.grid_size_columns=2 if width<60 else 4 if width<150 else 8

    def on_mount(self):
        self.resize_tabs(self.app.size.width)
        super().on_mount()

    def on_resize(self,event:Resize):
        self.resize_tabs(event.size.width)

    def _select_tab(self,index):
        self.tab=index-1
        self.query_one('#summary-container',VerticalScroll).scroll_home(animate=False)
        self.runtime_result=None  # log bodies are not retained across navigation
        if index in self.RUNTIME_TABS:
            self._start_runtime(index)
        self.show_data()

    def on_key(self,event:Key):
        if event.key in ('1','2','3','4','5','6','7','8'):
            event.stop();event.prevent_default()
            self._select_tab(int(event.key))
        elif event.key=='r' and self.tab+1 in self.RUNTIME_TABS:
            event.stop();event.prevent_default()
            self._start_runtime(self.tab+1)
            self.show_data()

    def on_button_pressed(self,event:Button.Pressed):
        for index in range(1,9):
            if event.button.id == f'monitor-tab-{index}':
                self._select_tab(index)
                return

    def _start_runtime(self,index):
        if self.runtime_busy:
            return  # never spawn concurrent or queued raw-log requests
        self.runtime_result=None
        self.runtime_busy=True
        self.runtime_fetching=index
        self.run_worker(lambda:self._fetch_runtime(index),thread=True,exit_on_error=False,group='owner-local-runtime-logs')

    def _fetch_runtime(self,index):
        result=runtime_logs.capture(self.RUNTIME_TABS[index],self.app.check)
        try:
            self.app.call_from_thread(self._ready_runtime,index,result)
        except RuntimeError:
            pass

    def _ready_runtime(self,index,result):
        self.runtime_busy=False
        self.runtime_fetching=None
        if self.app.screen is self and self.tab+1 in self.RUNTIME_TABS:
            if self.tab+1==index:
                self.runtime_result=result
            self.show_data()

    def _runtime_cards(self,index):
        title='GF3 Backend · консоль контейнера' if index==7 else 'Nginx · access / error контейнера'
        head=Text.assemble(('Останні до 60 рядків · 30 хв · лише читання', 'bold '+AQUA),
              '\n[R] Оновити · Esc назад · тільки локальна консоль власника. Не надсилайте журнали в чат.\n',
              ('Частину чутливих полів та рядків приховуємо; абсолютну відсутність чутливого тексту не гарантуємо. ',DIM),
              ('Адреси, довільні URL-параметри та ідентифікатори приховано. ' if index==8 else '',DIM),
              ('Немає записів ≠ доказ справності.',GOLD))
        result=self.runtime_result
        if self.runtime_busy:
            message='Перевіряю локальний контейнер…' if self.runtime_fetching==index else 'Інший запит ще виконується. Натисніть [R] після завершення.'
        elif result is None:
            message='Натисніть [R] для перевірки локального журналу цього контейнера.'
        else:
            message={'ok':'Показано перевірену локальну вибірку.', 'empty':'У вибраному вікні немає записів.',
                     'hidden':'Є записи, але їхній тип або вміст не допущено до показу.',
                     'limit':'Обсяг перевищив безпечну межу; журнал не показано.',
                     'timeout':'Час локального зчитування вичерпано; журнал не підтверджено.',
                     'unavailable':'Журнал або поточну прив’язку контейнера не підтверджено.'}.get(result.state,'Журнал недоступний.')
        body=Text(message+'\n',style='bold '+(BLUE if result is not None and result.state=='ok' and not self.runtime_busy else GOLD))
        if result is not None and not self.runtime_busy:
            if result.observed_at:
                body.append('Зчитано UTC: '+result.observed_at+'\n',DIM)
            body.append(f'Рядків показано: {len(result.rows)} · приховано: {result.hidden} · скорочено: {result.clipped}\n',DIM)
            for row in result.rows:
                # All rows originate from the bounded sanitized Core reader.
                label='access' if index==8 and row.stream=='stdout' else 'error/stderr' if row.stream=='stderr' else 'stdout'
                body.append(row.at+'  ',DIM)
                body.append(label+'  ',CORAL if row.stream=='stderr' else BLUE)
                body.append(row.text+'\n')
        return Group(Panel(head,title=title,title_align='left',border_style=AQUA),
                     Panel(body,title='ЛОКАЛЬНИЙ ЖУРНАЛ',title_align='left',border_style=LILAC))

    def show_data(self):
        for index in range(1,9):
            self.query_one(f'#monitor-tab-{index}',Button).set_class(index==self.tab+1,'selected')
        detail = self.query_one("#summary-details", Static)
        if self.tab+1 in self.RUNTIME_TABS:
            detail.update(self._runtime_cards(self.tab+1))
        else:
            super().show_data()
            detail.update(monitor_cards(self.tab, detail.content))


class _Monitor(App):
    TITLE = "Моніторинг GF3"

    def __init__(self, check):
        super().__init__()
        self.check = check
        self.summary = None

    def on_mount(self):
        self.push_screen(StyledMonitorPanel(), lambda _: self.exit())
        self.refresh_data()
        self.set_interval(30, self.refresh_data)

    def on_resize(self,event:Resize):
        if isinstance(self.screen,StyledMonitorPanel):
            self.screen.resize_tabs(event.size.width)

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


def _storage_report(check, managed):
    # This is the existing bounded metadata-only V operation. Never invoke it
    # on the Dashboard or while a writer is active; a report is not a grant.
    try:
        check(idle=True)
        report = managed.usage(ops.backup.open_controller())
        check(idle=True)
        return report
    except Exception:
        return None


def _storage_home(check):
    from gfctl.adapters import single_host_storage as managed

    initial = check()
    report = _storage_report(check, managed) if initial['active'] is None else None
    while True:
        state = check()
        idle = state['owner']=='v2' and state['active'] is None
        cards = overview.storage_cards(report)
        cards.append(overview.card('Межі очищення',
            'Можна видалити лише один прострочений власний кеш аналізу gfctl. БД, GIF, логи, образи й бекапи не є кандидатами.\n'
            'Перегляд нічого не очищає. Штатна перевірка та підтвердження залишаються окремими.', overview.BLUE))
        stamp = summary.utc(report['sampled_utc']) if report is not None else 'невідомо'
        actions = (
            ('i','Квитанція попереднього запиту','Відкрити штатну звірку конкретного ID',True),
            ('o','Offsite / історія / Restore','Лише локальний звіт; не контакт із BX11',True),
            ('v','Використання диска й кеші','Докладний read-only огляд, без запису',idle),
            ('a','Зберегти новий аналіз','Штатне меню · окреме підтвердження SCAN',idle),
            ('c','Переглянути очищення','Штатне меню · один допустимий кеш · CLEAN',idle),
        )
        choice = overview.page('ДИСК І СХОВИЩЕ', 'Лише читання · знімок '+stamp, cards, actions)
        if choice == 'back':
            return None
        if choice == 'o':
            check()
            rows = summary.site_lines(summary.offsite_status(),True)
            check()
            overview.page('ЗОВНІШНІ КОПІЇ · BX11', 'Локальний звіт v2 · доступ до BX11 не перевіряємо',
                [overview.card('Окреме offsite-спостереження', '\n'.join(rows),overview.LILAC),
                 overview.card('Обмеження', 'Розклад і результат legacy-копій цим звітом не перевіряються. Невідомий стан не є доказом збою чи успіху.',overview.GOLD)],stack=True)
            continue
        if choice == 'v':
            check(idle=True)
            if report is None or not 0 <= time.time()-report['sampled_utc'] <= 30:
                report = _storage_report(check, managed)
            try:
                catalog = managed.view(ops.backup.open_controller())
                check(idle=True)
            except Exception:
                catalog = None
            stamp = summary.utc(report['sampled_utc']) if report is not None else 'невідомо'
            overview.page('ВИКОРИСТАННЯ ДИСКА', 'Знімок '+stamp+' · без запису · спільний розділ лише один раз',
                          overview.storage_cards(report,detailed=True,catalog=catalog),stack=True)
            continue
        if choice in ('i','a','c'):
            check(idle=choice in ('a','c'))
            return choice
        return None


ACTION_OVERVIEWS = {
    'backup': ('ЛОКАЛЬНА РЕЗЕРВНА КОПІЯ', 'SQLite (з WAL), усі communication-gifs та backup-manifest.json.\nПогодинні копії v1 і зовнішнє сховище не змінюються.',
               'b','Підготувати Backup','Штатна перевірка та окреме підтвердження BACKUP'),
    'backup-status': ('СТАН КОПІЇ І RESTORE', 'Перевірка конкретного ID. Пробне відновлення виконується лише в окремий каталог після окремого підтвердження; робочі дані не замінюються.',
                      'i','Перевірити запис','Штатний ввід номера запиту; RESTORE / RECONCILE лише як дозволено'),
    'app-rollback': ('ВІДКАТ GF3', 'Штатний контролер перевірить попередній образ, сумісність схеми EF та копію. База не повертається в минуле. На час переходу можливий короткий простій.',
                     'x','Підготувати Rollback','Штатна перевірка цілі; повний SHA та точний ROLLBACK'),
    'app-rollback-status': ('КВИТАНЦІЯ ВІДКАТУ','Перевірка конкретного запиту; жодного повтору чи відновлення без окремого штатного підтвердження.',
                            'v','Перевірити запис','Штатний ввід ID; окреме погодження, якщо воно потрібне'),
}


def _action_home(intent, check):
    # Opening an overview is not a plan. The native operation alone creates a
    # proposal, validates all prerequisites and obtains the exact token.
    title, safety, key, label, description = ACTION_OVERVIEWS[intent]
    state = check(idle=intent in IDLE_ONLY)
    view = _observe() if intent in ('backup','app-rollback') and state['active'] is None else None
    check(idle=intent in IDLE_ONLY)
    useful = []
    if intent in ('backup','app-rollback'):
        if view is not None:
            sha = view.get('current')
            release = sha if stock.exact(sha,40) else summary.UNKNOWN
            stamp = summary.stamp(summary.value(view,'auto_backup_latest_at'))
            count = summary.number(summary.value(view,'auto_backup_count'))
        else:
            release=stamp=count=summary.UNKNOWN
        useful.append(overview.card('Поточний реліз · знімок',release,overview.AQUA))
        useful.append(overview.card('Автоматичні копії v1 · метадані',
            'Остання UTC: '+stamp+'\nКількість: '+count+'\nНе є доказом цілісності або відновлення копії.',overview.BLUE))
    else:
        useful.append(overview.card('Активний запис із меню · тип ще не перевірено',state['active'] or 'Немає активного запиту',overview.LILAC))
    useful.append(overview.card('Що буде виконано',safety, overview.GOLD if intent=='app-rollback' else overview.BLUE))
    pick=overview.page(title,'Огляд · право виконання й точний план перевіряє штатний контролер',useful,
                       ((key,label,description,True),),enter=key)
    return pick==key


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
        _Monitor(check).run(mouse=True)
        return 0
    if intent == "lifecycle":
        terminal_card("КЕРУВАННЯ GF3", "[1] Start   · Запустити\n[2] Stop    · Зупинити\n[3] Restart · Перезапустити\n[I] Квитанція · Перевірити запис\n[Enter] Назад", AQUA)
        choice = _confirm("Застосунок GF3 · 1 Start · 2 Stop · 3 Restart · I Квитанція · Enter Назад: ").lower()
        if choice == "i":
            return lifecycle.run_receipt(generation, admit, state["active"])
        action = {"1": "app-start", "2": "app-stop", "3": "app-restart"}.get(choice)
        return lifecycle.run_review(action, generation, admit, confirm=action_confirm) if action else 1
    if intent == 'storage':
        selected = _storage_home(check)
        if selected is None:
            return 0
        terminal_card('ПЕРЕХІД ДО ШТАТНОГО МЕНЮ', f'Обрано [{selected.upper()}]. Натисніть [{selected.upper()}] у штатному меню нижче. Усі перевірки й підтвердження залишаються без змін.', BLUE)
    elif not _action_home(intent, check):
        return 0
    # A card may have been open indefinitely. Fail closed if its owning
    # session/ledger was superseded before entering any native handler.
    try:
        check(idle=intent in IDLE_ONLY)
    except (Blocked, OSError, ValueError, TypeError):
        terminal_card('ДІЮ НЕ РОЗПОЧАТО', 'Поточне право керування або стан запиту не підтверджено. Відкрийте gfctl повторно.', GOLD)
        return 3
    terminal_card(*DIALOG_HEADINGS[intent])
    return DIALOGS[intent](admit=check, confirm=action_confirm)
