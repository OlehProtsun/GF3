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
                self.assertEqual(str(app.query_one("#metric-cpu", Static).content), "CPU 20%")
                self.assertEqual(str(app.query_one("#metric-ram", Static).content), "RAM невідомо")
                overview = str(app.query_one("#overview", Static).content)
                self.assertIn("[31mlab", overview)
                self.assertNotIn("\x1b", overview)
                self.assertNotIn("\u202e", overview)
                self.assertLessEqual(app.query_one("#quit", Button).region.bottom, height)
                self.assertLessEqual(app.query_one("#app-rollback-status", Button).region.right, width)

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
            self.assertIn("×", app.query_one("#update", Button).label.plain)
            self.assertFalse(app.query_one("#quit", Button).disabled)
            await pilot.press("q")
        self.assertEqual(app.return_value, "quit")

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
