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
    ("Діагностика після reboot", (
        ("kernel_active","Активне ядро"),("kernel_installed_count","Встановлено ядер"),
        ("kernel_installed","Встановлені версії"),("reboot_required","Потрібен reboot"),
        ("systemd_state","systemd"),("systemd_failed_count","Failed units"),
        ("systemd_failed_units","Служби у стані failed"),("docker_state","Docker зараз"),("docker_boot","Автозапуск Docker"),
        ("containerd_boot","Автозапуск containerd"),("ssh_socket_state","SSH socket зараз"),("ssh_socket_boot","Автозапуск SSH socket"),
        ("ssh_service_state","SSH service зараз"),("ssh_service_boot","Автозапуск SSH service"),
        ("app_state","GF3 зараз"),("app_restart_policy","Політика запуску GF3"),("nginx_container_state","Nginx зараз"),
        ("https_reachable","HTTPS"),("gf3_db_health","БД"),("guard_cycle","Стан Guard"),
        ("guard_last_completed_at","Останній Guard"),("guard_next_at","Наступний Guard"),
        ("auto_backup_latest_at","Остання локальна копія v1"),("cpu_percent","CPU"),
        ("ram_available_bytes","RAM доступно"),("swap_total_bytes","Swap усього"),("disk_available_bytes","Вільний диск /"))),
    ("Журнали", ()),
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


def current_guard(signals, now):
    rec=sample("guard_details",signals.get("guard_details"),now)
    if rec["quality"]=="fresh":
        value=rec["value"]
        stamps=[row["at"] for row in value["runs"]]
        if value["scan"] is not None: stamps.append(value["scan"]["at"])
        observed=epoch(rec["observed_at"])
        if any((t:=epoch(stamp)) is None or not 0<t<=observed+1 for stamp in stamps):
            return None
        return value
    return None


def guard_history(text, signals, now):
    value=current_guard(signals,now)
    text.append("\nGuard: перевірені сканування й запуски · UTC\n",style="bold cyan")
    if value is None:
        text.append("Історія запусків недоступна або застаріла.\n",style="yellow")
        return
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


# Restrict unit names in the display: a third-party transient unit can contain
# a path, address or credential in its instance name. Its count is still useful.
KNOWN_UNITS = frozenset(("docker.service","containerd.service","ssh.socket","ssh.service",
    "gf3-guard.timer","gf3-guard.service","gfctl-offsite-backup.timer","gfctl-offsite-backup.service",
    "cloud-init-hotplugd.service","cloud-init-hotplug.service","apt-daily.service","apt-daily-upgrade.service"))


def event_log(text, signals, now):
    """Two existing typed histories only, most recent first; never read native log messages."""
    rows=[]
    guard=current_guard(signals,now)
    backups=sample("auto_backup_history",signals.get("auto_backup_history"),now)
    text.append("Guard: це завантаження · Копії v1: локальна історія · UTC\n",style="dim")
    if guard is None or guard["journal"]!="available":
        text.append("Журнал Guard недоступний або застарілий.\n",style="yellow")
    else:
        events=guard["runs"]
        if not events:
            text.append("У доступній вибірці Guard немає підтверджених запусків.\n",style="dim")
        rows.extend((epoch(row["at"]),"Guard",row) for row in events)
    if backups["quality"]!="fresh":
        text.append("Історія копій v1 недоступна або застаріла.\n",style="yellow")
    else:
        h=backups["value"]
        if h["state"]=="partial":
            text.append("Історія копій v1 неповна; загальна кількість невідома.\n",style="yellow")
        elif h["state"]=="empty":
            text.append("У доступній локальній історії v1 немає копій.\n",style="dim")
        rows.extend((epoch(row["created_at"]),"Backup",row) for row in h["rows"])
    # Both typed schemas sort, cap and validate timestamps before projection.
    for _,kind,row in sorted(rows,key=lambda x:x[0],reverse=True):
        if kind=="Guard":
            text.append("Guard · ",style="bold")
            _guard_run(text,row)
        else:
            text.append("Backup v1 · ",style="bold")
            text.append(f"{row['created_at']} · {row['db_bytes']/1048576:.2f} MiB БД · GIF: {row['gif_count']}\n")
    text.append("Це не повний журнал ОС чи застосунку. Сирі логи й секрети не читаються цим екраном. "
                "Запис копії не підтверджує її цілісність, відновлення чи BX11.",style="dim")


def list_value(key,values,signals,now):
    if key=="kernel_installed":
        shown=", ".join(values)
        total=sample("kernel_installed_count",signals.get("kernel_installed_count"),now)
    else:
        shown=", ".join(x for x in values if x in KNOWN_UNITS)
        total=sample("systemd_failed_count",signals.get("systemd_failed_count"),now)
    count=total["value"] if total["quality"]=="fresh" and type(total["value"]) is int else None
    if count is not None and count<len(values):
        return "Неузгоджені дані"
    if not values and count==0:
        return "Немає"
    if key=="systemd_failed_units":
        n=len([x for x in values if x in KNOWN_UNITS])
        if count is not None and count>n:
            shown+=("; " if shown else "")+f"інші служби: {count-n} (без назв)"
        elif len(values)>n:
            shown+=("; " if shown else "")+"інші служби (без назв)"
    elif count is not None and count>len(values):
        shown+=f" (ще {count-len(values)} не показано)"
    return shown or "Немає підтвердженого переліку"


def display(panel, result, *, now=None):
    now=time.time() if now is None else now
    result=clean(result,now)
    text=Text("GF3 · "+panel+"\n",style="bold cyan")
    if result is None:
        text.append(WAIT+"\n",style="yellow")
        text.append("Перевірте доступ або дочекайтеся свіжої квитанції.")
        return text
    return signal_panel(panel,result["signals"],now,header=result["host_id"]+" · Лише читання · "+result["timestamp"])


def signal_panel(panel, signals, now, *, header):
    """Display typed signals; caller owns admission. This function never produces a grant."""
    text=Text("GF3 · "+panel+"\n",style="bold cyan")
    text.append(header+"\n",style="dim")
    rows=dict(AREAS)[panel]
    for key,label in rows:
        rec=sample(key,signals.get(key),now)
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
            elif type(val) is list and key in ("kernel_installed","systemd_failed_units"):
                txt=list_value(key,val,signals,now)
                style="white" if txt!="Неузгоджені дані" else "yellow"
            elif type(val) is str:
                txt=val
                style="red" if val in BAD else "green" if val in GOOD else "white"
        elif key=="guard_last_completed_at" and rec["quality"] in ("unknown","unavailable"):
            cycle=sample("guard_cycle",signals.get("guard_cycle"),now)
            if cycle["quality"]=="fresh" and cycle["value"] in ("first_scheduled","first_dispatch"):
                txt="Перший запуск ще очікується (не помилка)"
                style="dim"
        text.append(label+"  ",style="bold")
        text.append(txt+"\n",style=style)
    if panel=="Служби та Guard":
        guard_history(text,signals,now)
    if panel=="Локальні копії":
        backup_history(text,signals,now)
    if panel=="Діагностика після reboot":
        text.append("Стан і автозапуск — різні дані. Наприклад, увімкнений ssh.socket може "
                    "приймати SSH без окремо увімкненого ssh.service. Відновлення з копії "
                    "і доступність BX11 цим екраном не перевіряються.",style="dim")
    if panel=="Журнали":
        event_log(text,signals,now)
    return text


class SingleHostConsole(App):
    TITLE = "GF3 v2 · Чинний сервер"
    CSS = "#live-body { padding: 1 2; } #live-nav { padding: 0 2; height: auto; }"
    BINDINGS = [
        ("1","panel_1","Хост"),("2","panel_2","GF3"),("3","panel_3","Guard"),
        ("4","panel_4","Копії"),("5","panel_5","Діагностика"),("6","panel_6","Журнали"),("r","refresh","Оновити"),("q","quit","Вийти"),
    ]

    def __init__(self, *, first=None, read=observe, tick=5):
        super().__init__()
        self.current=first
        self.read=read
        self.active=0
        self.busy=False
        self.tick=tick

    def compose(self):
        yield Static("[1] Хост  [2] GF3  [3] Guard  [4] Копії  [5] Діагностика  [6] Журнали",
                     id="live-nav",markup=False)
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
    def action_panel_5(self): self._choose(4)
    def action_panel_6(self): self._choose(5)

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
