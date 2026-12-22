"""Read-only live TUI for one enrolled production host. No fixture and no command channel."""
from __future__ import annotations

from rich.text import Text
from textual.app import App
from textual.containers import VerticalScroll
from textual.widgets import Footer, Static

from gfctl.adapters.production_observer import observe
from gfctl.contracts.production_observation import LABEL, SCOPE
from gfctl.core.guard_telemetry import MAX_RUNS
from gfctl.core.lab import Blocked
from gfctl.monitor_signals import SPECS, epoch, sample
import time

AREAS = (
    ("Хост", (("host_uptime_s","Час роботи"),("cpu_percent","CPU"),
              ("ram_available_bytes","RAM доступно"),("swap_used_bytes","Swap"),
              ("disk_available_bytes","Вільний диск"),("disk_free_percent","Вільний диск %"),
              ("net_rx_bps","Мережа RX"),("net_tx_bps","Мережа TX"),("reboot_required","Потрібен reboot"))),
    ("GF3", (("app_state","Контейнер"),("app_container_health","Docker health"),
             ("nginx_container_state","Nginx"),("https_reachable","HTTPS"),
             ("private_health","GF3 health"),("gf3_db_health","З’єднання з БД"),
             ("app_restart_policy","Автозапуск"),("app_restart_count","Рестарти"))),
    ("Служби та Guard", (("systemd_state","systemd"),("systemd_failed_count","Failed units"),
                        ("docker_state","Docker"),("ssh_socket_state","SSH"),
                        ("kernel_active","Ядро"),("guard_cycle","Стан Guard"),
                        ("guard_last_completed_at","Останній Guard"),("guard_next_at","Наступний Guard"))),
    ("Локальні копії", (("auto_backup_inventory","Метадані"),("auto_backup_count","Кількість"),
                       ("auto_backup_latest_at","Остання копія"),("auto_backup_age_s","Давність"))),
)
BAD = {"fail","failed","unhealthy","missed","degraded","required","stopped"}
GOOD = {"ok","healthy","running","active"}
WAIT = "Немає підтверджених актуальних даних"


def clean(result, now):
    if (type(result) is not dict or result.get("kind")!="ProductionObservation" or
        result.get("environment")!="production" or result.get("scope")!=SCOPE or
        result.get("mutation_authorized") is not False or
        result.get("state")!="partial" or type(result.get("host_id")) is not str or
        LABEL.fullmatch(result["host_id"]) is None or type(result.get("signals")) is not dict):
        return None
    when=epoch(result.get("timestamp"))
    if when is None or not -1<=now-when<=20:
        return None
    return result


def backup_history(text, signals, now):
    rec=sample("auto_backup_history",signals.get("auto_backup_history"),now)
    text.append("\nІсторія копій v1 · UTC\n",style="bold cyan")
    if rec["quality"]!="fresh":
        text.append("Історія копій недоступна або застаріла.\n",style="yellow")
    else:
        h=rec["value"]
        rows=h["rows"]
        if h["state"]=="empty":
            text.append("Автоматичних копій немає.\n")
        elif h["state"]=="partial":
            text.append("Неповна інвентаризація: загальна кількість і найновіша копія невідомі.\n",style="yellow")
        else:
            text.append(f"Показано {len(rows)} із {h['retained_count']}.\n",style="dim")
        for r in rows:
            text.append(f"{r['created_at']}  ·  БД {r['db_bytes']/1048576:.2f} MiB  ·  "
                        f"GIF {r['gif_count']} ({r['gif_bytes']/1024:.1f} KiB)\n")
    text.append("Цілісність і відновлення не перевірялись. BX11 тут не перевіряється.\n",style="dim")
    text.append("Ручний Backup недоступний у режимі читання; штатний розклад v1 не змінено.\n",style="dim")


GUARD_OUTCOMES = {"completed":"Завершено","failed":"Помилка","skipped":"Пропущено"}
GUARD_FEED_STATES = {"fresh":"актуальне","stale":"застаріле","unknown":"невідомо","inactive":"неактивне"}
GUARD_ERROR_LABELS = {
    "unclassified":"Невідома причина", "invalid-cache":"Некоректний кеш",
    "feed-refresh-failed":"Не оновлено список", "nginx-command":"Помилка команди Nginx",
    "nginx-reload":"Nginx не перечитав правила", "docker-unavailable":"Docker недоступний",
    "lock-contended":"Блокування зайняте", "guard-error":"Помилка Guard",
    "exit-code":"Неуспішний код виходу", "signal":"Зупинено сигналом",
    "timeout":"Час очікування вичерпано", "watchdog":"Тайм-аут watchdog",
    "start-limit-hit":"Досягнуто ліміту запусків", "resources":"Бракує ресурсів",
    "protocol":"Неочікуваний протокол служби", "oom-kill":"Зупинено через брак пам’яті",
    "core-dump":"Аварійне завершення", "exec-condition":"Умову запуску не виконано",
    "dependency":"Невдала залежність", "failure":"Невдала робота служби",
}


def _guard_error(code):
    # Static labels only. The independently bounded typed receipt rejects raw
    # errors, feed URLs, or unknown error codes before anything reaches here.
    return GUARD_ERROR_LABELS.get(code, "Причину не підтверджено")


def _guard_run(text, run):
    outcome = run["outcome"]
    color = {"completed":"green","failed":"red","skipped":"yellow"}[outcome]
    text.append(run["at"]+"  ·  ")
    text.append(GUARD_OUTCOMES[outcome],style=color)
    if run["error"] is not None:
        text.append("  ·  "+_guard_error(run["error"]),style=color)
    elif outcome == "completed":
        text.append("  ·  "+("правила перечитано" if run["reloaded"] else "правила без змін"),style="dim")
    else:
        text.append("  ·  Причину не підтверджено",style="dim")
    text.append("\n")


def guard_history(text, signals, now):
    details = sample("guard_details",signals.get("guard_details"),now)
    text.append("\nGuard: перевірені сканування й запуски · UTC\n",style="bold cyan")
    if details["quality"] != "fresh":
        text.append("Історія запусків недоступна або застаріла.\n",style="yellow")
        return
    value = details["value"]
    rows = value["runs"][:MAX_RUNS]
    if value["journal"] == "available" and rows:
        text.append("Останній запис\n",style="bold")
        _guard_run(text,rows[0])
    elif value["journal"] == "available":
        text.append("У доступній вибірці цього завантаження немає підтверджених запусків.\n",style="dim")
    else:
        text.append("Історія запусків цього завантаження недоступна.\n",style="yellow")
    status = value["systemd_result"]
    if status is not None:
        text.append("Результат unit: "+("успіх (не доказ сканування)" if status == "success"
                                        else _guard_error(status))+"\n",style="dim")
    if (scan:=value["scan"]) is not None:
        text.append("Останнє успішне сканування  ·  "+scan["at"]+"\n",style="dim")
        for key,caption in (("blocked","Заблоковано"),("auto","Автоматично"),("events","Події")):
            number=scan["totals"].get(key)
            text.append(caption+"  "+(str(number) if number is not None else "невідомо")+"\n")
        for name,feed in scan["feeds"].items():
            state=feed["state_at_scan"]
            color={"fresh":"green","stale":"yellow","unknown":"yellow","inactive":"dim"}[state]
            text.append(name+"  ",style="bold")
            text.append(GUARD_FEED_STATES[state],style=color)
            age=feed["age_at_scan_s"]
            rest=f"  ·  мереж: {feed['active_at_scan']}"
            rest+=f" · вік: {age//60} хв" if age is not None else " · вік невідомий"
            text.append(rest+"\n",style="dim")
            if feed["error"] is not None:
                text.append("  "+_guard_error(feed["error"])+"\n",style="yellow")
    if value["journal"] == "available" and len(rows)>1:
        text.append(f"\nІсторія цього завантаження: {len(rows)-1} попередніх (межа {MAX_RUNS}) · PgDn\n",
                    style="bold cyan")
        for run in rows[1:]:
            _guard_run(text,run)


def display(panel, result, *, now=None):
    now=time.time() if now is None else now
    result=clean(result,now)
    text=Text("GF3 · "+panel+"\n",style="bold cyan")
    if result is None:
        text.append(WAIT+"\n",style="yellow")
        text.append("Перевірте доступ або дочекайтеся свіжої квитанції.")
        return text
    text.append(result["host_id"]+" · Лише читання · "+result["timestamp"]+"\n",style="dim")
    rows=dict(AREAS)[panel]
    for key,label in rows:
        rec=sample(key,result["signals"].get(key),now)
        val=rec["value"]
        txt="Невідомо"
        style="yellow"
        if val is not None and rec["quality"]=="stale":
            txt="Застарілі дані"
        elif val is not None and rec["quality"]=="fresh":
            unit=SPECS[key].unit
            if type(val) in (float,int):
                if unit=="B":
                    txt=f"{val/1048576:.1f} MiB"
                elif unit=="s":
                    txt=f"{val/60:.1f} хв"
                else:
                    txt=f"{val} {unit}" if unit not in ("state","copies","restarts","migrations","containers") else str(val)
                style="white"
            elif type(val) is str:
                txt=val
                style="red" if val in BAD else "green" if val in GOOD else "white"
        text.append(label+"  ",style="bold")
        text.append(txt+"\n",style=style)
    if panel=="Служби та Guard":
        guard_history(text,result["signals"],now)
    if panel=="Локальні копії":
        backup_history(text,result["signals"],now)
    return text


class SingleHostConsole(App):
    TITLE = "GF3 v2 · Чинний сервер"
    CSS = "#live-body { padding: 1 2; }"
    BINDINGS = [
        ("1","panel_1","Хост"),("2","panel_2","GF3"),("3","panel_3","Guard"),
        ("4","panel_4","Копії"),("r","refresh","Оновити"),("q","quit","Вийти"),
    ]

    def __init__(self, *, first=None, read=observe, tick=5):
        super().__init__()
        self.current=first
        self.read=read
        self.active=0
        self.busy=False
        self.tick=tick

    def compose(self):
        with VerticalScroll(id="live-scroll"):
            yield Static(id="live-body",markup=False)
        yield Footer()

    def on_mount(self):
        self.query_one("#live-scroll",VerticalScroll).focus()
        self._draw()
        self.set_interval(self.tick,self.action_refresh)

    def _draw(self):
        self.query_one("#live-body",Static).update(display(AREAS[self.active][0],self.current))

    def _choose(self, which):
        self.active=which
        self.query_one("#live-scroll",VerticalScroll).scroll_home(animate=False)
        self._draw()

    def action_panel_1(self): self._choose(0)
    def action_panel_2(self): self._choose(1)
    def action_panel_3(self): self._choose(2)
    def action_panel_4(self): self._choose(3)

    def action_refresh(self):
        self._draw()
        if self.busy:
            return
        self.busy=True
        self.run_worker(self._read_once,thread=True,exit_on_error=False)

    def _read_once(self):
        result=None
        try:
            result=self.read()
        except (Blocked,OSError,ValueError):
            result=None
        finally:
            # Result is never retained on a failed lease/transport. Index is read on main thread.
            try:
                self.call_from_thread(self._finished,result)
            except RuntimeError:
                pass  # The foreground UI may already have closed.

    def _finished(self, result):
        self.current=result
        self.busy=False
        self._draw()


def run():
    # Refuse before any terminal UI when the unprivileged signed profile is missing.
    first=observe()
    SingleHostConsole(first=first).run()
    return 7
