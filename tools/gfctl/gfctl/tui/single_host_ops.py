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


def run_backup(*, admit=None, confirm=None):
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
        print(f"Реліз: {proposal['identity']['release']}\nЗапит: {p['request']}")
        if (confirm or input)("Введіть BACKUP для підтвердження або Enter для скасування: ").strip() != "BACKUP":
            print("Скасовано. Копію не створено.")
            return 0
        if admit is not None:
            admit(idle=True)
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


def run_backup_status(*, admit=None, confirm=None):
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
                    if (confirm or input)("Підтвердіть RESTORE або натисніть Enter для скасування: ").strip() == "RESTORE":
                        if admit is not None:
                            admit(idle=True)
                        with _finish_on_hangup():
                            out = isolated.materialize(ctrl, v, "RESTORE " + req)
                        print("Відновлені й перевірені SQLite, медіа та маніфест:", ctrl.state.parent / out["location"])
                        print("GF3 не перемикався. Запуск із цієї копії та стан зовнішнього сховища не перевірялися.")
        if info["status"] in {"not-published-pending", "verified-pending"}:
            print("RECONCILE закриває тільки цей запит за перевіреним результатом. Копію не запускає й не видаляє.")
            if (confirm or input)("Введіть RECONCILE або Enter, щоб нічого не змінювати: ").strip() == "RECONCILE":
                if admit is not None:
                    admit()
                result = backup.inspect_request(ctrl, req, reconcile=True)
                print(messages[result["status"]])
        return 0
    except (Exception, KeyboardInterrupt):
        print("Стан невизначений або операція ще виконується. Не повторюйте Backup автоматично.", file=sys.stderr)
        return 3


def _storage_usage(report):
    labels={"sqlite":"SQLite","sidecars":"WAL / SHM / журнал SQLite","media":"Медіа GF3",
            "v1-auto":"Автоматичні копії GF3","v1-manual":"Ручні копії GF3","v2-backups":"Локальні копії v2",
            "v2-restore-checks":"Пробні відновлення v2 (захищені)",
            "journal":"Постійний журнал systemd (/var/log/journal)"}
    roles={"system":"система","data":"дані GF3","docker":"Docker","state":"контролер","logs":"журнали"}
    print("Локальні файлові системи (спільний розділ показано лише один раз):")
    for fs in report["filesystems"]:
        print(f"  {', '.join(roles[r] for r in fs['roles'])}: зайнято {fs['used_bytes']} Б; "
              f"доступно {fs['available_bytes']} Б із {fs['capacity_bytes']} Б.")
    if report["unavailable_roles"]:
        print("Недоступні для вимірювання:",", ".join(roles[r] for r in report["unavailable_roles"]))
    print("Захищені дані · виділені блоки звичайних файлів:")
    for key,row in report["categories"].items():
        amount=("невідомо" if row["allocated_bytes"] is None else
                ("неповний огляд: " if row["coverage"]=="partial" else "")+str(row["allocated_bytes"])+" Б")
        print(f"  {labels[key]}: {amount}")
    print("Це не оцінка місця для очищення. Образи, томи Docker і BX11 не скануються й не видаляються.")


def _storage_result(info):
    print(f"Кеш: {info['object']['id']}. Виділені йому блоки: {info['estimated_bytes']} Б.")
    print(f"За вимірами файлової системи: {info['available_bytes_before']} → "
          f"{info['available_bytes_before']+info['free_bytes_delta']} Б доступно; "
          f"різниця {info['free_bytes_delta']:+d} Б, inode {info['free_inodes_delta']:+d}.")
    print("Різниця включає запис квитанції та паралельну активність диска.")


def run_storage(*, admit=None, confirm=None):
    """Only this installed entry selects the backend. No argument, plugin, path or test flag."""
    from gfctl.tui import _require_plain_terminal
    from gfctl.adapters import single_host_storage as managed
    _require_plain_terminal()
    try:
        ctrl=backup.open_controller()
    except (Exception, KeyboardInterrupt):
        print("Не вдалося перевірити контролер. Змін не внесено.",file=sys.stderr)
        return 3
    return _storage_dialog(ctrl, managed, admit=admit, confirm=confirm)


def _storage_dialog(ctrl, managed, *, admit=None, confirm=None):
    """Same foreground operator interaction for the installed broker and the separately isolated VM rehearsal."""
    req=None
    try:
        state=ctrl.load()
        print("GF3 · Local Storage\n"
              "Можна видалити лише один прострочений власний кеш аналізу gfctl. БД, GIF, логи, образи й бекапи не є кандидатами.")
        print("I · квитанція попереднього запиту    O · Offsite Storage / Backup History / Restore Verification")
        if state["owner"]=="v2" and state["active"] is None:
            print("V · використання диска й кеші (без запису)    A · зберегти новий аналіз    C · переглянути очищення")
        choice=input("Дія або Enter для виходу: ").strip().upper()
        if not choice:return 0
        if choice=="O":
            from gfctl.adapters.operator_summary import offsite_status,site_lines
            print("Лише читання локального звіту; перевірку на BX11 не запускаємо.")
            print("\n".join(site_lines(offsite_status(),True)))
            return 0
        if choice=="I":
            req=input("32-символьний номер запиту: ").strip()
            out=managed.inspect_request(ctrl,req)
            print("Стан:",out["state"])
            if out["state"]=="complete":_storage_result(out)
            if out.get("control_pending") and out["state"] in {"complete","refused-no-effect"}:
                if (confirm or input)("RECONCILE закриває квитанцію без повторного очищення; Enter нічого не змінює: ").strip()=="RECONCILE":
                    if admit is not None:
                        admit()
                    managed.inspect_request(ctrl,req,reconcile=True)
                    print("Квитанцію звірено й закрито.")
            return 0
        if state["owner"]!="v2" or state["active"] is not None:
            print("Доступний лише перегляд квитанції.")
            return 3
        if choice=="A":
            if (confirm or input)("SCAN збереже один локальний звіт; нічого не буде очищено: ").strip()!="SCAN":return 0
            if admit is not None:
                admit(idle=True)
            info=managed.scan(ctrl)
            print("Збережено аналіз:",info["scan"])
            for fs in info["filesystems"]:
                print(f"{','.join(fs['roles'])}: доступно {fs['available_bytes']} Б із {fs['capacity_bytes']} Б.")
            return 0
        if choice not in {"V","C"}:return 0
        measured=False
        if choice=="V":
            try:_storage_usage(managed.usage(ctrl));measured=True
            except Exception:
                print("Використання диска не підтверджено; невідомі значення не прирівняно до нуля.")
        try:report=managed.view(ctrl)
        except Exception:
            print("Каталог очищення недоступний. Обсяг кандидатів невідомий; перевірте окремий дозвіл Storage.")
            return 0 if measured else 3
        eligible=[]
        print("Кеші gfctl · виділені блоки:")
        for item in report["items"]:
            armed=item.get("selectable") is True
            if armed:eligible.append(item["id"])
            status=(str(len(eligible))+". кандидат" if armed else
                    "захищено" if item["status"]=="protected" else "не підтверджено")
            amount="невідомо" if item["allocated_bytes"] is None else str(item["allocated_bytes"])+" Б"
            print(f"  {status}: {item['id']}  {amount}")
        total=sum(v["allocated_bytes"] for v in report["items"] if v["selectable"] is True)
        print(f"Кандидатів: {len(eligible)}. Виділені блоки показаних кандидатів: {total} Б.")
        if choice=="V" or not eligible:
            if not eligible: print("Немає перевірених кандидатів на очищення.")
            return 0
        print("План окремо перевірить здоров’я GF3, свіжу повну автоматичну копію з GIF і два підписані образи.")
        key=input("Номер зі списку або повний ID одного кандидата (Enter скасовує): ").strip()
        numbered={str(i):k for i,k in enumerate(eligible,1)}
        key=numbered.get(key,key)
        if key not in eligible:return 0
        from gfctl.core.storage_objects import EvidenceUnavailable
        try:
            review=managed.plan(ctrl,report["scan"],key)
        except EvidenceUnavailable as fault:
            missing={"fresh-workload-health":"немає свіжого підтвердження стану GF3 та проксі",
                     "sealed-backup-members":"не підтверджено свіжу (до 3 год) автоматичну копію GF3: SQLite, пов’язані GIF та маніфест",
                     "signed-local-images":"не підтверджено погоджену пару поточного й попереднього локальних образів"}
            print("Очищення не запускалося: "+missing[fault.reason_code]+".",file=sys.stderr)
            return 3
        req=review["control"]["request"]
        print("Запит:",req)
        print(f"Об’єкт: {key}\nРозміщено: {review['native']['amount_allocated_bytes']} Б. "
              "Це оцінка, а не гарантований приріст вільного місця.")
        if (confirm or input)("Введіть CLEAN, щоб видалити тільки цей кеш; Enter скасовує: ").strip()!="CLEAN":return 0
        if admit is not None:
            admit(idle=True)
        with _finish_on_hangup():
            result=managed.apply(ctrl,review,"CLEAN "+key)
        if result["state"]=="complete":
            print("Видалено один кеш.")
            _storage_result(result)
            return 0
        print("За квитанцією кеш не видалявся.")
        return 3
    except (Exception, KeyboardInterrupt):
        msg=("Стан квитанції або результат очищення не підтверджено. Не повторюйте очищення автоматично."
             if req else "Очищення не запускалося: немає всіх перевірених передумов.")
        if req and backup.stock.exact(req,32):msg+=" Запит: "+req
        print(msg,file=sys.stderr)
        return 3


def run_rollback(*, admit=None, confirm=None):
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
        token=(confirm or input)("Введіть ROLLBACK і повний цільовий SHA через пробіл; Enter = скасувати: ").strip()
        if token!="ROLLBACK "+n["target"]:
            print("Скасовано. Перехід не розпочато."); return 1
        if admit is not None:
            admit(idle=True)
        out=managed.apply(ctrl,review,token)
        print("Rollback перевірено: Git, маніфест, контейнер, HTTPS/БД, дані й медіа збігаються.")
        print("SHA-256 квитанції:",out["result_sha256"]); return 0
    except (Exception,KeyboardInterrupt):
        if req:
            print("Rollback не підтверджено. Не повторюйте операцію автоматично. Перевірте квитанцію:",req,file=sys.stderr)
        else:
            print("Rollback не розпочато: немає повного допуску. Перевірте власника v2, підписи саме цієї пари образів, збіг схеми та останню перевірену локальну копію.",file=sys.stderr)
        return 3


def run_rollback_status(*, admit=None, confirm=None):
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
                if (confirm or input)("Запит скасовано до зупинки. Для запису квитанції введіть RECONCILE та номер запиту: ").strip()!="RECONCILE "+req:
                    return 1
                if admit is not None:
                    admit()
                result=managed.inspect_request(ctrl,req,typed="RECONCILE "+req)
            print("Цей Rollback не запускав зупинку, заміну Git або контейнера. Квитанція:",result["result_sha256"]); return 0
        if result.get("committed") is True:
            print("Історичну квитанцію звірено. Цільовий Git:",result["target"])
            print("SHA-256 квитанції:",result["result_sha256"]); return 0
        if result["state"]=="manual-review":
            print("Операцію зупинено до запуску цільового образу. Етап:",result["phase"])
            if result.get("cancel_before_stop"):
                print("До зупинки можна звірити наявний здоровий застосунок і скасувати запит: CANCEL та номер запиту.")
            token=(confirm or input)("Для окремо погодженого продовження введіть RESUME та номер запиту; Enter = лише перегляд: ").strip()
            if token not in ({"RESUME "+req,"CANCEL "+req} if result.get("cancel_before_stop") else {"RESUME "+req}): return 1
        else:
            print("Цільовий стан перевірено, але квитанцію ще не закрито.")
            token=(confirm or input)("Введіть RECONCILE та номер запиту, щоб записати квитанцію без повторного запуску: ").strip()
            if token!="RECONCILE "+req: return 1
        if admit is not None:
            admit()
        final=managed.inspect_request(ctrl,req,typed=token)
        if final.get("committed") is not True: return 3
        if final["state"]=="no-live-effect": print("Скасовано до зупинки. Квитанція:",final["result_sha256"])
        else: print("Rollback перевірено. SHA-256 квитанції:",final["result_sha256"])
        return 0
    except (Exception,KeyboardInterrupt):
        print("Квитанція або стан невідомі. Автоматичного відновлення чи повтору не було.",file=sys.stderr)
        return 3
