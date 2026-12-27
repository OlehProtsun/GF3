"""Explicit root [11] Deploy console; never imported by the read-only dashboard."""
from __future__ import annotations

import secrets
import sys
import time

from rich.text import Text
from textual.app import App, SuspendNotSupported
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.css.query import NoMatches
from textual.events import Key
from textual.screen import ModalScreen
from textual.widgets import Button, Footer, Input, Static

from gfctl.adapters import single_host_deploy as stock, operator_summary as summary
from gfctl.core.lab import Blocked
from gfctl.tui.release_choice import ReleaseChoice
from gfctl.tui.single_host_lifecycle import COMMANDS as LIFECYCLE, LifecycleMenu, stock_session


MESSAGES = {
    "release-completed": "Штатний контролер підтвердив завершення деплою.",
    "no-live-intent": "Деплой не починався: підтвердження відхилено або реліз уже активний.",
    "refused-before-live-intent": "Перевірка відмовила до зміни застосунку. Деплой не розпочато.",
    "running": "Результат ще не підтверджено. Не запускайте повторно.",
    "deploy-recovered": "Попередній реліз знову працює. HTTPS, БД та образ перевірено. Цей самий SHA не повторюється; можна підготувати виправлений реліз.",
    "live-intent": "Можлива зміна застосунку, результат не підтверджено. Не запускайте повторно.",
    "unknown": "Не вдалося підтвердити результат. Не запускайте повторно.",
}


class ConfirmRelease(ReleaseChoice):
    """Only stock.reviewed_plan yields the exact production plan used by this screen."""
    def __init__(self, review: stock.Review):
        if type(review) is not stock.Review:
            raise Blocked("Expected a verified stock release plan")
        plan = review.plan
        ci = plan["ci"]
        super().__init__(title="Розгортання PROD2", target=plan["target"], request=plan["request"],
                         evidence=f"Канонічний push CI: запуск {ci['run']}, спроба {ci['attempt']}"
                                  "\nВласник керування: gfctl v2",
                         instruction="Звірте реліз і CI. Штатний контролер окремо попросить дозвіл."
                                     "\nTab: перейти до підтвердження · Escape: скасувати",
                         continue_label="До штатного підтвердження")


DAILY_HOLD={
    "owner":"перевірте, що v2 має керування, а попередній запит завершено",
    "release":"перевірте GitHub, останній push CI у PROD2 і докази видавця",
    "registry":"перевірте доступ до приватного GHCR, вільне місце й відповідність digest",
    "site":"перевірте стан GF3, обраний том і первинну реєстрацію сервера",
    "writer":"не підтверджено, який процес пише в SQLite; перевірте Diagnostics",
    "first":"перевірте одноразовий дозвіл на перший перехід і точний склад релізу",
    "migration":"міграцію не допущено до автоматичного виконання; потрібна окрема перевірка",
    "capacity":"недостатньо підтвердженого запасу диска або RAM; відкрийте Storage",
    "backup":"не вдалося перевірити копію SQLite та GIF; відкрийте Backup",
    "restore":"відновлена копія не пройшла перевірку міграцій або запуск GF3",
    "unknown":"не вдалося звірити останній стан; відкрийте Diagnostics",
}


class ConfirmDaily(ReleaseChoice):
    """Single consent for the exact accepted OCI and the rehearsed EF delta; Cancel has initial focus."""
    def __init__(self, value):
        doc,details=value.plan,value.detail
        release=details["release"]
        pending=details["pending"]
        migrations=", ".join(pending[:6]) + (f" (+{len(pending)-6})" if len(pending)>6 else "") if pending else "немає"
        text=(f"Зараз: {details['before'][:12]} · CI №{release['ci_run_id']}, спроба {release['ci_attempt']}\n"
              f"Перевірений образ: {release['platform_digest']}\n"
              f"Міграції EF ({len(pending)}): {migrations}\n"
              "Копію SQLite і GIF перевірено. Нова версія пройшла запуск на відновленій копії.")
        text+="\nДля контрольованого переходу запити HTTPS і SignalR буде ненадовго призупинено."
        super().__init__(title="Встановити перевірений реліз GF3?",target=doc["target"],request=doc["request"],
                         evidence=text,instruction="Це єдине підтвердження. Escape: залишити чинну версію.",
                         continue_label="Встановити"+(" з міграцією" if pending else " реліз"))


def deploy_receipt_text(receipt):
    if not receipt.terminal:
        outcome = ("Нетермінальний стан: виконання або невизначений результат. "
                   "Не запускайте повторно.")
    else:
        final = {
            "release-completed": "завершено за журналом контролера",
            "deploy-recovered": "попередній реліз перевірено після відновлення",
            "no-live-intent": "зміни застосунку не розпочато",
            "refused-before-live-intent": "відмовлено до змін застосунку",
        }
        outcome = "Термінальний стан: " + final[receipt.phase] + "."
    return ("Тип: квитанція штатного контролера · Дія: Deploy PROD2\n"
            f"Запит: {receipt.request}\n"
            f"Цільовий SHA: {receipt.target}\n"
            f"{outcome} ({receipt.phase})\n"
            f"Покоління запиту: {receipt.generation} · boot {receipt.boot}\n"
            "Запис журналу не підтверджує поточний активний реліз.")


class DeployReceiptScreen(ModalScreen[None]):
    """Inspect one named Deploy, separately from the Backup receipt dialog."""
    BINDINGS = [("escape","close","Закрити")]
    CSS = """
    DeployReceiptScreen { align: center middle; }
    #deploy-receipt-box { width: 78; max-width: 100%; max-height: 100%; height: auto;
        padding: 1 2; border: solid cyan; background: $surface; }
    #deploy-receipt-buttons { height: auto; }
    """

    def __init__(self, hint, admit):
        super().__init__()
        self.hint = hint if stock.exact(hint,32) else ""
        self._admit = admit
        self.busy = False

    def compose(self):
        with Vertical(id="deploy-receipt-box"):
            note = ("Підставлено ID активного запиту зі знімка меню; тип ще не перевірено."
                    if self.hint else "Введіть збережений номер запиту. Без ID квитанцію не шукаємо.")
            yield Static("Квитанція Deploy · тільки читання\n"+note, markup=False)
            yield Input(value=self.hint, placeholder="32 малі шістнадцяткові символи",
                        id="deploy-receipt-request", max_length=128)
            yield Static("", id="deploy-receipt-result", markup=False)
            with Horizontal(id="deploy-receipt-buttons"):
                yield Button("Перевірити", id="deploy-receipt-read", variant="primary")
                yield Button("Закрити", id="deploy-receipt-close")

    def on_mount(self):
        self.query_one("#deploy-receipt-request", Input).focus()

    def action_close(self):
        self.dismiss(None)

    def on_input_submitted(self, event: Input.Submitted):
        if event.input.id == "deploy-receipt-request":
            self._read()

    def on_button_pressed(self, event: Button.Pressed):
        if event.button.id == "deploy-receipt-read":
            self._read()
        elif event.button.id == "deploy-receipt-close":
            self.action_close()

    def _read(self):
        if self.busy:
            return
        field = self.query_one("#deploy-receipt-request", Input)
        req = field.value
        result = self.query_one("#deploy-receipt-result", Static)
        if not stock.exact(req,32):
            result.update("Потрібен рівно 32-символьний ID: лише 0–9 та малі a–f.")
            return
        self.busy = True
        field.disabled = True
        self.query_one("#deploy-receipt-read", Button).disabled = True
        result.update("Перевіряю лише квитанцію: "+req)
        self.run_worker(lambda: self._inspect(req), thread=True, exit_on_error=False)

    def _inspect(self, req):
        receipt = None
        try:
            self._admit()
            verified = stock.inspect_receipt(req)
            self._admit()  # A withdrawn/operator selection cannot deliver stale evidence.
            if verified.request == req:
                receipt = verified
        except (Blocked,OSError,ValueError,TypeError):
            pass
        try:
            self.app.call_from_thread(self._ready, req, receipt)
        except RuntimeError:
            pass  # The root SSH session closed; a status query has no live effect.

    def _ready(self, req, receipt):
        if self.app.screen is not self:
            return
        body = (deploy_receipt_text(receipt) if receipt is not None else
                "Невідомо: квитанцію Deploy не підтверджено. Не запускайте повторно.\nЗапит: "+req)
        self.query_one("#deploy-receipt-result", Static).update(body)
        self.query_one("#deploy-receipt-request", Input).disabled = False
        self.query_one("#deploy-receipt-read", Button).disabled = False
        self.query_one("#deploy-receipt-close", Button).focus()
        self.busy = False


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
        yield Button(Text("[11] Deploy PROD2"),id="deploy-11",variant="primary")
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
        # Numeric menu entry, not a global shortcut: never consume modal input.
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
        if not self._eligible() or self.busy or isinstance(self.screen, ModalScreen):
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
            if isinstance(self,ManagedConsole):
                from gfctl.adapters import ssh_daily_deploy as daily
                if daily.enabled():
                    try:
                        value=daily.plan(secrets.token_hex(16))
                    except daily.DailyHold as e:
                        value=("daily-hold",e.step if e.step in DAILY_HOLD else "unknown")
                    except Exception:
                        # External error text and native command arguments must never enter a TUI or e-mail.
                        value=("daily-hold","unknown")
                else:
                    value=stock.plan(secrets.token_hex(16))
            else:
                value=stock.plan(secrets.token_hex(16))
        except (Blocked,OSError,ValueError,TypeError):
            pass
        try:
            self.call_from_thread(self._review_ready,value)
        except RuntimeError:
            pass  # The foreground console closed; a review has no live effect.

    def _review_ready(self,value):
        from gfctl.adapters.ssh_daily_deploy import DailyReview
        daily_hold=value[1] if type(value) is tuple and len(value)==2 and value[0]=="daily-hold" else None
        if type(value) not in (stock.Review,DailyReview) or value.plan["generation"] != self.ownership["generation"]:
            value = None  # An old SSH menu must not start a later owner's operation.
        self.pending = value
        if value is None:
            self.busy = False
            self.note = (f"HOLD: {DAILY_HOLD.get(daily_hold,DAILY_HOLD['unknown'])}. Чинний застосунок не перемикали." if daily_hold else
                         "Не підтверджено реліз, CI або право керування. Деплой не розпочато.")
            self._draw()
            return
        # The callback captures the immutable plan that was actually displayed.
        # A modal returns a choice, not a mutable target or a new candidate.
        self.push_screen(ConfirmDaily(value) if type(value) is DailyReview else ConfirmRelease(value),
                         lambda proceed: self._confirmed(value if proceed is True else None))

    def _deploy_notification(self,review,result,elapsed):
        return None  # The legacy console has no commissioned notification policy.

    def _confirmed(self,selected):
        review,self.pending = self.pending,None
        if selected is None or review is None or selected is not review:
            self.busy = False
            self.note = "Скасовано. Деплой не розпочато."
            self._draw()
            return
        result, refused = "unknown", False
        began = time.monotonic()
        try:
            with self.suspend():
                # Keep errors inside the suspend context so the Textual driver
                # resumes even when the exact stock handoff refuses.
                try:
                    self._admitted()
                    from gfctl.adapters import ssh_daily_deploy as daily
                    if type(review) is daily.DailyReview:
                        try:
                            result = daily.apply(review)
                        except Exception:
                            # Never imply "old app is healthy" from a caught exception after a possible effect.
                            try: result = stock.readback(review.native)
                            except Exception: result="unknown"
                    else:
                        result = stock.apply(review,selected.plan["target"])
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
            elapsed = max(0,int(time.monotonic()-began))
            self.note = MESSAGES[result] + "\nЗапит: " + review.plan["request"] + f" · {elapsed} с (не простій)"
            if self._deploy_notification(review,result,elapsed)=="notification-error":
                self.note += "\nНе записано сповіщення; результат операції не змінено."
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


class MonitorGuide(ModalScreen[None]):
    """Navigation only. A privileged session cannot open or impersonate the signed reader."""
    BINDINGS = [("escape","close","Закрити")]
    CSS = """
    MonitorGuide { align: center middle; }
    #guide-box { width: 75; max-width: 100%; height: auto; padding: 1 2; border: solid cyan; background: $surface; }
    #guide-close { margin-top: 1; }
    """
    def compose(self):
        with Vertical(id="guide-box"):
            yield Static("Моніторинг і журнали · лише читання",markup=False)
            yield Static("В окремому SSH-сеансі увійдіть як уже зареєстрований читач "
                         "(не root) і виконайте:",markup=False)
            yield Static("/opt/gfctl-v2-live-tool/current/gfctl production dashboard",markup=False)
            yield Static("[1] Хост / CPU / RAM   [2] GF3 / HTTPS / БД   [3] Guard\n"
                         "[4] Копії   [5] Діагностика після reboot   [6] Журнали\n"
                         "Доступність читача тут не перевіряється. Його ролі не змінюються.",markup=False)
            yield Button("Назад",id="guide-close")
    def on_mount(self):
        self.query_one("#guide-close",Button).focus()
    def action_close(self):
        self.dismiss(None)
    def on_button_pressed(self,event:Button.Pressed):
        if event.button.id=="guide-close": self.action_close()


class MonitorPanel(ModalScreen[None]):
    """The manager's own observations; no borrowing the separately enrolled passive reader."""
    BINDINGS = [("escape","close","Назад"),("m","close","Назад")]
    CSS = "#summary-container { height: 1fr; padding: 0 1; } #summary-tabs { height: auto; } #summary-details { height: auto; }"
    def __init__(self):
        super().__init__(); self.tab = 0
    def compose(self):
        yield Static("[1] Хост  [2] GF3  [3] Guard  [4] Копії  [5] Після reboot  [6] Журнали · Esc назад",
                     id="summary-tabs",markup=False)
        with VerticalScroll(id="summary-container"):
            yield Static(id="summary-details",markup=False)
        yield Footer()
    def on_mount(self):
        self.query_one("#summary-container",VerticalScroll).focus(); self.show_data()
    def action_close(self): self.dismiss(None)
    def on_key(self,event):
        if event.key in ("1","2","3","4","5","6"):
            self.tab = int(event.key)-1; event.stop()
            self.query_one("#summary-container",VerticalScroll).scroll_home(animate=False); self.show_data()
    def show_data(self):
        from gfctl.tui.single_host import AREAS,signal_panel
        d=self.app.summary; panel=AREAS[self.tab][0]
        if not summary.usable(d,time.time()):
            body=Text("Немає свіжого спостереження. Дочекайтеся оновлення; доступ до керування не змінено.")
        else:
            body=signal_panel(panel,d["signals"],d["at"],header="Лише читання · знімок "+summary.utc(d["at"]))
            if self.tab==5:
                from gfctl.adapters.operator_mail import status as mail_status
                mail=mail_status(); ms=mail['state']
                status={'unknown':'невідомо','enabled':'увімкнено','disabled':'не активовано'}[ms]
                body.append('\n\nПошта: '+status)
                if ms=='enabled':
                    body.append(f" · у черзі {mail['pending']}, невизначена передача {mail['unknown']}")
                    if mail['unknown']:
                        body.append('\nЗвірте чергу MTA. Невизначену передачу автоматично не повторюємо.')
                    if mail.get('last_mta_accepted_utc'):
                        body.append('\nОстання передача MTA: '+mail['last_mta_accepted_utc']+' (не доказ доставки).')
            if self.tab==3:
                body.append("\nОкреме offsite-спостереження\n"+"\n".join(summary.site_lines(d["offsite"],True)))
        self.query_one("#summary-details",Static).update(body)


class ManagedConsole(DeployConsole):
    """Fixed root SSH menu; the observer and the legacy v1 shell never import it."""
    TITLE = "GF3 Control"
    CSS = """
    #operator-overview { margin: 0 2; height: auto; }
    #operator-lifecycle-status { margin: 0 2; height: auto; }
    .operator-actions { height: auto; }
    .operator-actions Button { width: auto; min-width: 18; }
    """
    BINDINGS = [("m", "monitoring", "Моніторинг"), ("a", "application", "Застосунок"), ("b", "backup", "Backup"), ("i", "backup_status", "Стан копії"),
                ("r", "deploy_receipt", "Квитанція Deploy"), ("s", "storage", "Storage"),
                ("x", "rollback", "Rollback"), ("v", "rollback_status", "Стан Rollback")]

    def __init__(self, first, admit, *, summary_read=None):
        super().__init__(first)
        self._admit = admit
        self.summary_read = summary_read
        self.summary = None
        self.summary_busy = False

    def on_mount(self):
        super().on_mount()
        if self.summary_read is not None:
            self._refresh_summary()
            self.set_interval(30, self._refresh_summary)
            self.set_interval(5, self._expire_summary)

    def _expire_summary(self):
        if self.summary is not None and not summary.usable(self.summary,time.time()):
            self._summary_ready(None,finished=False)

    def _refresh_summary(self):
        if self.summary_busy or self.busy or self.summary_read is None:
            return
        self.summary_busy = True
        self.run_worker(self._sample_summary,thread=True,exit_on_error=False)

    def _deploy_notification(self,review,result,elapsed):
        from gfctl.adapters import operator_mail
        return operator_mail.deploy(review.plan['request'],review.plan['target'],result,elapsed)

    def _sample_summary(self):
        result=None
        try:
            self._admitted()
            result=self.summary_read()
            self._admitted()
        except (Blocked,*summary.workload.FAIL):
            result=None
        finally:
            try: self.call_from_thread(self._summary_ready,result)
            except RuntimeError: pass

    def _summary_ready(self,result,*,finished=True):
        if finished: self.summary_busy=False
        self.summary=result if summary.usable(result,time.time()) else None
        view=self.screen
        if isinstance(view,MonitorPanel): view.show_data()
        # The app's current query root is the active screen, not the underlying one.
        try: self.screen_stack[0].query_one("#operator-overview",Static).update(summary.compact(self.summary,time.time(),title=self.TITLE))
        except NoMatches: pass


    def _admitted(self):
        try:
            self._admit()
        except (OSError, ValueError, TypeError):
            raise Blocked("operator session withdrawn; no new operation admitted") from None

    def compose(self):
        if self.summary_read is not None:
            yield Static(summary.compact(None,time.time(),title=self.TITLE), id="operator-overview", markup=False)
        yield Static("", id="deploy-body", markup=False)
        with Horizontal(classes="operator-actions"):
            yield Button(Text("[11] Deploy PROD2"), id="deploy-11", variant="primary")
            yield Button(Text("[X] Rollback"), id="operator-rollback")
            yield Button(Text("[A] Застосунок"), id="operator-application")
        with Horizontal(classes="operator-actions"):
            yield Button(Text("[B] Backup"), id="operator-backup")
            yield Button(Text("[S] Storage / очищення"), id="operator-storage")
            yield Button(Text("[M] Моніторинг"), id="operator-monitor")
        with Horizontal(classes="operator-actions"):
            yield Button(Text("[R] Квитанція Deploy"), id="operator-deploy-receipt")
            yield Button(Text("[I] Стан Backup"), id="operator-backup-status")
            yield Button(Text("[V] Стан Rollback"), id="operator-rollback-status")
        yield Static("Start / Stop / Restart: [A] відкриває перевірку, без зміни контейнера.",
                     id="operator-lifecycle-status", markup=False)
        yield Footer()

    def _draw(self):
        super()._draw()
        self.query_one("#operator-application", Button).disabled = self.busy or self.ownership["owner"] != "v2"
        self.query_one("#operator-backup", Button).disabled = self.busy or not self._eligible()
        self.query_one("#operator-backup-status", Button).disabled = self.busy or self.ownership["owner"] != "v2"
        self.query_one("#operator-deploy-receipt", Button).disabled = self.busy or self.ownership["owner"] != "v2"
        self.query_one("#operator-storage", Button).disabled = self.busy or self.ownership["owner"] != "v2"
        self.query_one("#operator-rollback", Button).disabled = self.busy or not self._eligible()
        self.query_one("#operator-rollback-status", Button).disabled = self.busy or self.ownership["owner"] != "v2"

    def on_button_pressed(self, event: Button.Pressed):
        if event.button.id == "operator-monitor":
            self.action_monitoring()
        elif event.button.id == "operator-application":
            self.action_application()
        elif event.button.id == "operator-backup":
            self.action_backup()
        elif event.button.id == "operator-backup-status":
            self.action_backup_status()
        elif event.button.id == "operator-deploy-receipt":
            self.action_deploy_receipt()
        elif event.button.id == "operator-storage":
            self.action_storage()
        elif event.button.id == "operator-rollback":
            self.action_rollback()
        elif event.button.id == "operator-rollback-status":
            self.action_rollback_status()
        else:
            super().on_button_pressed(event)

    def action_monitoring(self):
        self.menu_prefix = False
        if not self.busy and not isinstance(self.screen,ModalScreen):
            self.push_screen(MonitorPanel() if self.summary_read is not None else MonitorGuide())

    def action_application(self):
        self.menu_prefix = False
        if (self.busy or isinstance(self.screen, ModalScreen) or self.ownership["owner"] != "v2"
                or self.query_one("#operator-application",Button).disabled):
            return
        self.push_screen(LifecycleMenu(stock_session(self.ownership["generation"], self._admitted)),
                         self._application_selected)

    def _application_selected(self, action):
        if action in LIFECYCLE or action == "receipt":
            self._operator_dialog("Application", inspect=(action == "receipt"), action=action)

    def action_deploy_receipt(self):
        self.menu_prefix = False
        if self.busy or isinstance(self.screen, ModalScreen) or self.ownership["owner"] != "v2":
            return
        self.push_screen(DeployReceiptScreen(self.ownership["active"], self._admitted))

    def action_backup(self):
        self._operator_dialog("Backup", inspect=False)

    def action_backup_status(self):
        self._operator_dialog("Backup", inspect=True)

    def action_storage(self):
        # An outstanding request leaves only readback in the fixed Storage dialog.
        self._operator_dialog("Storage", inspect=True)

    def action_rollback(self):
        self._operator_dialog("Rollback", inspect=False)

    def action_rollback_status(self):
        self._operator_dialog("Rollback", inspect=True)

    def _operator_dialog(self, kind, *, inspect, action=None):
        self.menu_prefix = False
        title = "Застосунок" if kind == "Application" else kind
        if kind not in ("Backup", "Storage", "Rollback", "Application"):
            return  # Only the fixed, separately admitted operations below.
        if kind == "Application" and not ((action in LIFECYCLE and not inspect) or (action == "receipt" and inspect)):
            return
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
            if kind == "Application":
                from gfctl.tui.single_host_lifecycle import run_review, run_receipt
                if inspect:
                    dialog = lambda: run_receipt(current["generation"], self._admitted, current["active"])
                else:
                    dialog = lambda: run_review(action, current["generation"], self._admitted)
            elif kind == "Storage":
                from gfctl.tui.single_host_ops import run_storage as dialog
            elif kind == "Rollback":
                if inspect:
                    from gfctl.tui.single_host_ops import run_rollback_status as dialog
                else:
                    from gfctl.tui.single_host_ops import run_rollback as dialog
            elif inspect:
                from gfctl.tui.single_host_ops import run_backup_status as dialog
            else:
                from gfctl.tui.single_host_ops import run_backup as dialog
        except (Blocked, ImportError, OSError, TypeError, ValueError):
            self.note = f"{title} недоступний: право керування або адаптер не підтверджено."
        else:
            try:
                with self.suspend():
                    try:
                        dialog()
                    except (Blocked, OSError, ValueError, TypeError):
                        pass
                    _show_dialog_result()
                self.note = f"Сеанс {title} закрито. Результат перевіряйте за квитанцією."
            except SuspendNotSupported:
                self.note = f"Для {title} потрібен інтерактивний термінал."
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
    ManagedConsole(first, admit, summary_read=summary.snapshot).run()
    return 0
