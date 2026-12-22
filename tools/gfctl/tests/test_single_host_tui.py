"""The production read-only UI never substitutes a DEMO or stale healthy value."""
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
import time
import unittest
from unittest.mock import patch

from textual.widgets import Static

from gfctl.adapters.monitor_sources import reading
from gfctl.cli import main
from gfctl.contracts.production_observation import SCOPE
from gfctl.core.lab import Blocked
from gfctl.monitor_signals import utc
from gfctl.tui import single_host as ui


def snapshot(now=None):
    now=time.time() if now is None else now
    return {"kind":"ProductionObservation","environment":"production","scope":SCOPE,"host_id":"single-01",
            "state":"partial","mutation_authorized":False,"timestamp":utc(now),
            "signals":{"app_state":reading("running",now),
                       "nginx_container_state":reading("running",now),
                       "gf3_db_health":reading("ok",now),
                       "auto_backup_count":reading(0,now)}}


class Projection(unittest.TestCase):
    def test_refuses_synthetic_foreign_or_unowned_payload(self):
        now=1_798_000_000
        for changes in ({"environment":"lab"},{"mutation_authorized":True},
                        {"host_id":"[markup]"},{"timestamp":utc(now-21)}):
            with self.subTest(changes=changes):
                d=snapshot(now);d.update(changes)
                txt=ui.display("GF3",d,now=now).plain
                self.assertIn(ui.WAIT,txt)
                self.assertNotIn("running",txt)

    def test_valid_zero_is_distinct_and_stale_health_never_green(self):
        now=1_798_000_000
        doc=snapshot(now)
        doc["signals"]["gf3_db_health"]=reading("ok",now-25)
        text=ui.display("GF3",doc,now=now).plain
        self.assertIn("Застарілі дані",text)
        self.assertNotIn("  ok",text)
        self.assertIn("Кількість  0",ui.display("Локальні копії",doc,now=now).plain)

    def test_command_is_exact_requires_terminal_and_permission(self):
        for argv in (["production","dashboard","--service"],["production","dashboard","--json"],
                     ["production","dashboard","--host","lab-a"],["production","dashboard","restart"]):
            with patch.object(ui,"run") as display,redirect_stdout(StringIO()),redirect_stderr(StringIO()):
                self.assertEqual(main(argv),2)
                display.assert_not_called()
        with patch("sys.stdin.isatty",return_value=True),patch("sys.stdout.isatty",return_value=True), \
             patch.object(ui,"observe",side_effect=Blocked("no signed lease")), \
             patch.object(ui.SingleHostConsole,"run") as display, \
             redirect_stderr(StringIO()) as err:
            self.assertEqual(main(["production","dashboard"]),3)
            display.assert_not_called()
            self.assertIn("no signed lease",err.getvalue())


class Pilot(unittest.IsolatedAsyncioTestCase):
    async def test_keyboard_refresh_and_no_stale_good_values_on_disconnect(self):
        seq=iter([snapshot()])
        app=ui.SingleHostConsole(first=snapshot(),read=lambda:next(seq,None),tick=3600)
        async with app.run_test(size=(80,24)) as pilot:
            await pilot.press("2")
            pane=app.query_one("#live-body",Static)
            self.assertIn("Контейнер  running",pane.content.plain)
            await pilot.press("4")
            self.assertIn("Кількість  0",pane.content.plain)
            await pilot.press("r")
            await pilot.pause(.15)
            self.assertIn("Кількість  0",pane.content.plain)
            await pilot.press("r")
            await pilot.pause(.15)
            self.assertIn(ui.WAIT,pane.content.plain)
            self.assertNotIn("Кількість  0",pane.content.plain)
            await pilot.resize_terminal(120,36)
            await pilot.press("3")
            self.assertIn("Служби та Guard",pane.content.plain)
            await pilot.press("q")


if __name__=="__main__":
    unittest.main()
