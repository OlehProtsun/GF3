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
        if info["status"] in {"not-published-pending", "verified-pending"}:
            print("RECONCILE закриває тільки цей запит за перевіреним результатом. Копію не запускає й не видаляє.")
            if input("Введіть RECONCILE або Enter, щоб нічого не змінювати: ").strip() == "RECONCILE":
                result = backup.inspect_request(ctrl, req, reconcile=True)
                print(messages[result["status"]])
        return 0
    except (Exception, KeyboardInterrupt):
        print("Стан невизначений або операція ще виконується. Не повторюйте Backup автоматично.", file=sys.stderr)
        return 3
