import importlib.util
from pathlib import Path
import unittest

from textual.screen import ModalScreen
from textual.widgets import Button, Static


SPEC = importlib.util.spec_from_file_location(
    "tool_dashboard", Path(__file__).resolve().parents[1] / "tool-ui" / "dashboard.py"
)
dashboard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(dashboard)


class ToolDashboardTests(unittest.IsolatedAsyncioTestCase):
    async def test_smoke_and_compact_layout(self):
        snapshot = {
            "version": "2.1.0", "host": "\x1b[31mlab\u202e",
            "cpu": "20%", "offsite": None, "owner": "v2",
        }
        self.assertTrue(await dashboard.smoke(snapshot))
        app = dashboard.Dashboard(snapshot)
        async with app.run_test(size=(80, 24)) as pilot:
            for width, height in ((80, 24), (120, 30), (80, 24)):
                await pilot.resize_terminal(width, height)
                await pilot.pause()
                self.assertIn("20%", str(app.query_one("#metric-cpu", Static).content))
                unknown = str(app.query_one("#metric-ram", Static).content)
                self.assertIn("Немає даних", unknown)
                self.assertNotIn("%", unknown)
                overview = str(app.query_one("#overview", Static).content)
                self.assertIn("[31mlab", overview)
                self.assertNotIn("\x1b", overview)
                self.assertNotIn("\u202e", overview)
                self.assertLessEqual(app.query_one("#quit", Button).region.bottom, height)
                self.assertLessEqual(app.query_one("#app-rollback-status", Button).region.right, width)

    @staticmethod
    def rendered(app):
        return "\n".join(line.text for line in app.screen._compositor.render_strips())

    async def test_disk_occupancy_and_available_space_are_not_swapped(self):
        for raw, expected, warning in (("0%", "100% вільно", None), ("41%", "59% вільно", None),
                                       ("85%", "15% вільно", "мало"), ("95%", "5% вільно", "критично"),
                                       ("100%", "0% вільно", "критично")):
            with self.subTest(raw=raw):
                app = dashboard.Dashboard({"disk": raw, "cpu": "0%", "ram": "28%"})
                async with app.run_test(size=(80, 24)) as pilot:
                    view = self.rendered(app)
                    for text in (raw, expected, "72% доступно", "CPU", "0%"):
                        self.assertIn(text, view)
                    if warning:
                        self.assertIn(warning, view)
                    else:
                        self.assertNotIn("критично", view)
                        self.assertNotIn("мало", view)
                    await pilot.press("q")

    async def test_unknown_fields_do_not_turn_green_or_zero(self):
        for value in (None, {}, "", "0", "0.1%", "101%", "-1%", "٠%", "0%\n"):
            self.assertIsNone(dashboard.percent(value))
        app = dashboard.Dashboard({"health": "GF3 справ\x00ний", "guard": "co\x00mpleted",
                                   "offsite": "BX11: справ\x00не", "disk": "101%"})
        async with app.run_test(size=(80, 24)) as pilot:
            view = self.rendered(app)
            self.assertIn("Стан GF3 невідомий", view)
            self.assertNotIn("GF3 працює", view)
            self.assertNotIn("Цикл завершено", view)
            self.assertNotIn("Справне", view)
            self.assertNotIn("0%", view)
            self.assertNotIn("101%", view)
            self.assertNotIn("GiB", view)
            await pilot.press("q")

    async def test_statuses_and_groups_are_visible_and_accessible(self):
        snapshot = {"version": "2.1.3", "health": "несправність GF3", "disk": "96%",
                    "guard": "unverified · останній невідомо · наступний невідомо",
                    "offsite": "BX11: невідомо · вільно невідомо", "local_backup": "2026-12-28T10:12:40Z",
                    "allowed": ["monitor"], "active": "ab" * 16, "tool_summary": "Успішні переходи TOOL · 1"}
        app = dashboard.Dashboard(snapshot)
        async with app.run_test(size=(80, 24)) as pilot:
            for w,h in ((80,24),(148,36),(80,24)):
                await pilot.resize_terminal(w,h)
                await pilot.pause()
                view = self.rendered(app)
                for text in ("Несправність GF3", "4% вільно · критично", "Немає даних", "Не підтверджено",
                             "Реліз і застосунок", "Дані та сервер", "Інструмент gfctl",
                             "2026-12-28 10:12:40", "Запит потребує перевірки", "[R] × Звіт Deploy",
                             "[U] × Оновити gfctl", "[M] Моніторинг", "[Q] Вийти"):
                    self.assertIn(text, view)
            await pilot.press("t")
            self.assertIn("останній невідомо", str(app.query_one("#details").content))
            self.assertLessEqual(app.query_one("#quit").region.bottom, 24)
            await pilot.press("d", "1", "1", "u")
            self.assertIsNone(app.return_value)
            await pilot.click("#monitor")
        self.assertEqual(app.return_value, "monitor")

    async def test_narrow_terminal_stacks_and_scrolls_without_losing_keys(self):
        app = dashboard.Dashboard({"version": "2.1.3", "health": "стан GF3 неповний", "disk": "41%"})
        async with app.run_test(size=(40, 24)) as pilot:
            for w in (72,40):
                await pilot.resize_terminal(w,24)
                await pilot.pause()
                view = self.rendered(app)
                self.assertIn("GF3 Control · gfctl 2.1.3", view)
                self.assertIn("Дані GF3 неповні", view)
                self.assertIn("59% вільно", view)
                self.assertGreater(app.query_one("#metric-ram").region.y, app.query_one("#metric-disk").region.y)
                self.assertLessEqual(app.query_one("#group-app").region.right, w)
            app.query_one("#quit").focus()
            await pilot.pause()
            self.assertIn("[Q] Вийти", self.rendered(app))
            await pilot.press("enter")
        self.assertEqual(app.return_value, "quit")

    async def test_operator_keys_return_scoped_intents(self):
        for key, intent in (
            ("d", "deploy"), ("M", "monitor"), ("s", "storage"),
            ("A", "lifecycle"), ("b", "backup"), ("i", "backup-status"),
            ("R", "deploy-receipt"), ("V", "app-rollback-status"),
            ("x", "app-rollback"), ("U", "update"), ("Q", "quit"),
        ):
            with self.subTest(key=key):
                app = dashboard.Dashboard({"allowed": [intent]})
                async with app.run_test() as pilot:
                    await pilot.press(key)
                self.assertEqual(app.return_value, intent)

    async def test_literal_11_resets_on_other_input_and_modal(self):
        app = dashboard.Dashboard({})
        async with app.run_test() as pilot:
            for key in ("z", "escape", "tab"):
                await pilot.press("1", key, "1")
                self.assertIsNone(app.return_value)
                await pilot.press("escape")
            await pilot.press("1")
            await app.push_screen(ModalScreen())
            await pilot.press("1", "1", "u")
            self.assertIsNone(app.return_value)
            await app.pop_screen()
            await pilot.press("1")
            self.assertIsNone(app.return_value)
            await pilot.press("1")
        self.assertEqual(app.return_value, "deploy")

    async def test_unsupported_actions_are_disabled_and_quit_available(self):
        app = dashboard.Dashboard({"allowed": []})
        async with app.run_test() as pilot:
            await pilot.press("enter", "1", "1", "u", "R", "v", "d")
            self.assertIsNone(app.return_value)
            self.assertTrue(app.query_one("#deploy", Button).disabled)
            for name in ("deploy", "app-rollback", "update"):
                self.assertEqual(app.query_one("#" + name).styles.color.hex, "#8D9DAB")
            self.assertIn("×", app.query_one("#update", Button).label.plain)
            self.assertFalse(app.query_one("#quit", Button).disabled)
            await pilot.press("q")
        self.assertEqual(app.return_value, "quit")

    async def test_accented_actions_keep_their_keyboard_focus_contrast(self):
        app = dashboard.Dashboard({})
        async with app.run_test(size=(80,24)) as pilot:
            for name in ("deploy", "app-rollback", "update"):
                button = app.query_one("#" + name, Button)
                button.focus()
                await pilot.pause()
                self.assertEqual(app.focused, button)
                self.assertEqual(button.styles.color.hex, "#101923")
                self.assertEqual(button.styles.background.hex, "#BADFF4")
            await pilot.press("q")

    async def test_resources_expand_and_reset_pending_deploy(self):
        app = dashboard.Dashboard({"cpu": "12%", "ram": "47%", "disk": "39%"})
        async with app.run_test(size=(80, 24)) as pilot:
            self.assertLess(app.query_one("#metric-ram").region.x, app.query_one("#metric-cpu").region.x)
            details = app.query_one("#details", Static)
            self.assertFalse(details.display)
            await pilot.press("1", "T", "1")
            self.assertIsNone(app.return_value)
            self.assertTrue(details.display)
            self.assertIn("RAM 47%", str(details.content))
            self.assertLessEqual(app.query_one("#quit").region.bottom, 24)
            await pilot.click("#resources")
            self.assertFalse(details.display)
            await pilot.press("q")

    async def test_optional_tool_history_does_not_hide_the_menu(self):
        for history in (None, "Успішні переходи TOOL · 4 · з них повернень 1"):
            app = dashboard.Dashboard({"tool_summary": history})
            async with app.run_test(size=(80, 24)) as pilot:
                self.assertEqual(len(app.query("#tool-history")), int(history is not None))
                self.assertLessEqual(app.query_one("#quit").region.bottom, 24)
                await pilot.press("q")

    async def test_rounded_roomy_narrow_critical_status_and_monochrome_bars(self):
        app=dashboard.Dashboard({'disk':'96%','disk_free':'3.14 GiB','ram':'27%',
                                 'ram_used':'1.00 GiB','ram_total':'3.70 GiB','cpu':'0%',
                                 'health':'GF3 справний','guard':'unverified · останній завершений 2026-12-28T11:10:00Z'})
        async with app.run_test(size=(100,32)) as pilot:
            for w,h in ((100,32),(148,36),(80,24),(72,24),(40,24),(80,24)):
                await pilot.resize_terminal(w,h); await pilot.pause()
                self.assertIn('критично',self.rendered(app))
                self.assertLessEqual(app.query_one('#metric-disk').region.right,w)
                self.assertIn('░',str(app.query_one('#metric-cpu').content))
                self.assertNotIn('▌',str(app.query_one('#metric-cpu').content))
                self.assertIn('▌',str(app.query_one('#metric-disk').content))
                if w>=80:
                    self.assertLessEqual(app.query_one('#quit').region.bottom,h)
            await pilot.press('t')
            self.assertIn('3.14 GiB', str(app.query_one('#details').content))
            self.assertIn('1.00 GiB / 3.70 GiB', str(app.query_one('#details').content))
            await pilot.press('q')
