"""Fixed SSH terminal dialogs for the managed operator. The passive observer never imports these writers."""
from contextlib import contextmanager
import signal
import sys

from gfctl.adapters import single_host_backup as backup


@contextmanager
def _finish_on_hangup():
    # A confirmed operation holds the same two stock locks through the last fsync.
    # Losing SSH output after confirmation does not mean "retry capture".
    old = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        yield
    finally:
        signal.signal(signal.SIGHUP, old)


def run_backup():
    from gfctl.tui import _require_plain_terminal
    _require_plain_terminal()
    proposal = None
    try:
        control = backup.open_controller()
        proposal = backup.plan(control)
        p = proposal["plan"]
        print("GF3 · Локальна резервна копія\nSQLite (з WAL), усі communication-gifs та backup-manifest.json.")
        print("Сховище: /var/lib/gf3-deploy/managed-local-backups/\n"
              "Погодинні копії v1 та зовнішнє сховище не змінюються.")
        print(f"Реліз: {proposal['identity']['release']}\nЗапит: {p['request']}\n"
              "Введіть BACKUP для підтвердження або Enter для скасування: ", end="", flush=True)
        if input().strip() != "BACKUP":
            print("Скасовано. Копію не створено.")
            return 0
        with _finish_on_hangup():
            result = backup.apply(control, proposal, "BACKUP " + p["request"])
        print(f"Готову копію повторно відкрито й перевірено: {result['point']}\n"
              f"SQLite: {result['database_bytes']} Б; GIF: {result['media_count']}; EF: {result['ef_count']}.\n"
              f"SHA-256 маніфесту: {result['manifest_sha256']}")
        return 0
    except (Exception, KeyboardInterrupt):
        # Do not expose subprocess stderr, SQL, paths/passwords from untrusted input or a false success.
        msg = "Операцію не підтверджено. Не повторюйте її автоматично."
        if proposal:
            msg += " Перегляньте стан запиту: " + proposal["plan"]["request"]
        try:
            print(msg, file=sys.stderr)
        except OSError:
            pass
        return 3


def run_backup_status():
    from gfctl.tui import _require_plain_terminal
    _require_plain_terminal()
    try:
        ctrl = backup.open_controller()
        req = input("Стан локальної копії · 32-символьний номер запиту: ").strip()
        info = backup.inspect_request(ctrl, req)
        messages = {
            "not-admitted": "Цей запит не прийнято: дані копії він не публікував.",
            "never-published": "Фінальна копія не опублікована. Дані в незавершеній підготовці не видалено.",
            "not-published-pending": "Точне захищене сховище перевірено: фінальної копії немає. Запит досі відкритий.",
            "verified": "Фінальну копію звірено із записом контролера.",
            "verified-pending": "Фінальну копію знайдено і повністю перевірено. Запис контролера ще відкритий."}
        print(messages[info["status"]])
        if "manifest_sha256" in info:
            print("SHA-256 маніфесту:", info["manifest_sha256"])
        if info["status"] == "verified":
            from gfctl.adapters import single_host_restore as isolated
            if ctrl.load()["owner"] == "v2" and ctrl.load()["active"] is None:
                if input("V: переглянути план пробного відновлення в окремий каталог; Enter завершує перегляд: ").strip().upper() == "V":
                    v = isolated.plan(ctrl, req)
                    print(f"Копія {req}, реліз {v['release']}, медіа {v['media_count']}. Робочі дані не замінюються.")
                    if input("Підтвердіть RESTORE або натисніть Enter для скасування: ").strip() == "RESTORE":
                        with _finish_on_hangup():
                            out = isolated.materialize(ctrl, v, "RESTORE " + req)
                        print("Відновлені й перевірені SQLite, медіа та маніфест:", ctrl.state.parent / out["location"])
                        print("GF3 не перемикався. Запуск із цієї копії та стан зовнішнього сховища не перевірялися.")
        if info["status"] in {"not-published-pending", "verified-pending"}:
            print("RECONCILE закриває тільки цей запит за перевіреним результатом. Копію не запускає й не видаляє.")
            if input("Введіть RECONCILE або Enter, щоб нічого не змінювати: ").strip() == "RECONCILE":
                result = backup.inspect_request(ctrl, req, reconcile=True)
                print(messages[result["status"]])
        return 0
    except (Exception, KeyboardInterrupt):
        print("Стан невизначений або операція ще виконується. Не повторюйте Backup автоматично.", file=sys.stderr)
        return 3


def run_storage():
    """SSH menu for the separately enrolled Storage role; no deletion by opening, inspecting or scanning."""
    from gfctl.tui import _require_plain_terminal
    from gfctl.adapters import single_host_storage as managed
    _require_plain_terminal()
    req=None
    try:
        ctrl=backup.open_controller()
        state=ctrl.load()
        print("GF3 · Local Storage\n"
              "Можна видалити лише один прострочений власний кеш аналізу gfctl. БД, GIF, логи, образи й бекапи не є кандидатами.")
        print("I · квитанція попереднього запиту")
        if state["owner"]=="v2" and state["active"] is None:
            print("V · список кешів    A · зберегти новий аналіз    C · переглянути очищення")
        choice=input("Дія або Enter для виходу: ").strip().upper()
        if not choice:return 0
        if choice=="I":
            req=input("32-символьний номер запиту: ").strip()
            out=managed.inspect_request(ctrl,req)
            print("Стан:",out["state"])
            if out.get("control_pending") and out["state"] in {"complete","refused-no-effect"}:
                if input("RECONCILE закриває квитанцію без повторного очищення; Enter нічого не змінює: ").strip()=="RECONCILE":
                    managed.inspect_request(ctrl,req,reconcile=True)
                    print("Квитанцію звірено й закрито.")
            return 0
        if state["owner"]!="v2" or state["active"] is not None:
            print("Доступний лише перегляд квитанції.")
            return 3
        if choice=="A":
            if input("SCAN збереже один локальний звіт; нічого не буде очищено: ").strip()!="SCAN":return 0
            info=managed.scan(ctrl)
            print("Збережено аналіз:",info["scan"])
            for fs in info["filesystems"]:
                print(f"{','.join(fs['roles'])}: доступно {fs['available_bytes']} Б із {fs['capacity_bytes']} Б.")
            return 0
        if choice not in {"V","C"}:return 0
        report=managed.view(ctrl); eligible=[]
        for item in report["items"]:
            armed=item.get("selectable") is True
            if armed:eligible.append(item["id"])
            print(f"{item['id']}  {item['allocated_bytes']} Б  "+("можна розглянути" if armed else "захищено/невідомо"))
        if choice=="V" or not eligible:
            if not eligible: print("Немає перевірених кандидатів на очищення.")
            return 0
        key=input("Повний ідентифікатор одного кандидата (Enter скасовує): ").strip()
        if key not in eligible:return 0
        review=managed.plan(ctrl,report["scan"],key)
        req=review["control"]["request"]
        print("Запит:",req)
        print(f"Об’єкт: {key}\nРозміщено: {review['native']['amount_allocated_bytes']} Б. "
              "Це оцінка, а не гарантований приріст вільного місця.")
        if input("Введіть CLEAN, щоб видалити тільки цей кеш; Enter скасовує: ").strip()!="CLEAN":return 0
        with _finish_on_hangup():
            result=managed.apply(ctrl,review,"CLEAN "+key)
        if result["state"]=="complete":
            print(f"Видалено один кеш. Зміна фактично доступного простору: {result['free_bytes_delta']:+d} Б.")
            return 0
        print("За квитанцією кеш не видалявся.")
        return 3
    except (Exception, KeyboardInterrupt):
        msg=("Стан квитанції або результат очищення не підтверджено. Не повторюйте очищення автоматично."
             if req else "Очищення не запускалося: немає всіх перевірених передумов.")
        if req and backup.stock.exact(req,32):msg+=" Запит: "+req
        print(msg,file=sys.stderr)
        return 3


def run_rollback():
    """Fixed single-host managed image rollback, without any command or path input."""
    from gfctl.tui import _require_plain_terminal
    from gfctl.adapters import single_host_rollback as managed
    _require_plain_terminal()
    req=None
    try:
        ctrl=backup.open_controller()
        review=managed.plan(ctrl); n=review["native"]; req=n["request"]
        print("Rollback · попередній перевірений образ, без відновлення БД")
        print("Поточний Git:",n["source"],"\nЦільовий Git:",n["target"],"\nЦільовий образ:",n["target_id"])
        print("Погоджена схема EF:",n["data"]["schema"],"\nОстання перевірена копія:",n["backup"]["request"])
        print("Номер запиту:",req,"\nНа час переходу застосунок буде коротко недоступний. Nginx і Guard залишаються запущеними.")
        token=input("Введіть ROLLBACK і повний цільовий SHA через пробіл; Enter = скасувати: ").strip()
        if token!="ROLLBACK "+n["target"]:
            print("Скасовано. Перехід не розпочато."); return 1
        out=managed.apply(ctrl,review,token)
        print("Rollback перевірено: Git, маніфест, контейнер, HTTPS/БД, дані й медіа збігаються.")
        print("SHA-256 квитанції:",out["result_sha256"]); return 0
    except (Exception,KeyboardInterrupt):
        if req:
            print("Rollback не підтверджено. Не повторюйте операцію автоматично. Перевірте квитанцію:",req,file=sys.stderr)
        else:
            print("Rollback не розпочато: немає повного допуску. Перевірте власника v2, підписи саме цієї пари образів, збіг схеми та останню перевірену локальну копію.",file=sys.stderr)
        return 3


def run_rollback_status():
    from gfctl.tui import _require_plain_terminal
    from gfctl.adapters import single_host_rollback as managed
    _require_plain_terminal()
    try:
        ctrl=backup.open_controller()
        req=input("Квитанція Rollback · номер запиту: ").strip()
        result=managed.inspect_request(ctrl,req)
        if result["state"]=="not-admitted":
            print("Запит не було допущено до операції."); return 0
        if result["state"]=="unresolved-writer-boundary":
            print("Стан застосунку після дозволу на запис невизначений. Повторний запуск заборонено."); return 3
        if result["state"]=="no-live-effect":
            if not result["committed"]:
                if input("Запит скасовано до зупинки. Для запису квитанції введіть RECONCILE та номер запиту: ").strip()!="RECONCILE "+req:
                    return 1
                result=managed.inspect_request(ctrl,req,typed="RECONCILE "+req)
            print("Цей Rollback не запускав зупинку, заміну Git або контейнера. Квитанція:",result["result_sha256"]); return 0
        if result.get("committed") is True:
            print("Історичну квитанцію звірено. Цільовий Git:",result["target"])
            print("SHA-256 квитанції:",result["result_sha256"]); return 0
        if result["state"]=="manual-review":
            print("Операцію зупинено до запуску цільового образу. Етап:",result["phase"])
            if result.get("cancel_before_stop"):
                print("До зупинки можна звірити наявний здоровий застосунок і скасувати запит: CANCEL та номер запиту.")
            token=input("Для окремо погодженого продовження введіть RESUME та номер запиту; Enter = лише перегляд: ").strip()
            if token not in ({"RESUME "+req,"CANCEL "+req} if result.get("cancel_before_stop") else {"RESUME "+req}): return 1
        else:
            print("Цільовий стан перевірено, але квитанцію ще не закрито.")
            token=input("Введіть RECONCILE та номер запиту, щоб записати квитанцію без повторного запуску: ").strip()
            if token!="RECONCILE "+req: return 1
        final=managed.inspect_request(ctrl,req,typed=token)
        if final.get("committed") is not True: return 3
        if final["state"]=="no-live-effect": print("Скасовано до зупинки. Квитанція:",final["result_sha256"])
        else: print("Rollback перевірено. SHA-256 квитанції:",final["result_sha256"])
        return 0
    except (Exception,KeyboardInterrupt):
        print("Квитанція або стан невідомі. Автоматичного відновлення чи повтору не було.",file=sys.stderr)
        return 3
