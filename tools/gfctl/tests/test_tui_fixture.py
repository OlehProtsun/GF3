import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gfctl.core.engine import Engine, FixtureAdapter
from gfctl.core.lab import create_lab
from gfctl.tui.fixture import FixtureConsoleAdapter


class NativeFixturePlans(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=create_lab(Path(self.temp.name),host="lab-a")
        self.engine=Engine(self.root)
        self.adapter=FixtureConsoleAdapter(self.engine.snapshot,self.engine)
        self.adapter.refresh()

    def test_write_limited_to_validated_pure_fixture_and_never_implicit(self):
        a=self.adapter
        self.assertIsNone(a.request_plan("deploy"))
        for screen in ("server","history","confirm","rollback","progress"):
            a.select(screen)
            a.page(screen)
        self.assertEqual(self.engine.history(),[])
        self.assertEqual(self.engine.adapter.observe()["generation"],0)
        class Unqualified(FixtureAdapter):
            pass
        with self.assertRaises(ValueError):
            FixtureConsoleAdapter(self.engine.snapshot,Engine(self.root,adapter=Unqualified(self.root)))

    def test_wrong_phrase_and_stale_state_rejected_by_real_core(self):
        a=self.adapter
        p=a.request_plan("app-start")
        self.assertIsNone(a.apply(p.phrase.replace("LAB","DEMO")))
        other=FixtureConsoleAdapter(self.engine.snapshot,self.engine)
        other.refresh()
        second=other.request_plan("app-start")
        self.assertTrue(other.apply(second.phrase))
        self.assertTrue(a.reason(p.phrase))
        self.assertIsNone(a.apply(p.phrase))
        self.assertEqual(len(self.engine.history()),1)

    def test_real_effect_observed_by_second_instance_and_old_request_not_replayed(self):
        a=self.adapter
        p=a.request_plan("app-start")
        self.assertIn(self.engine.marker["instance"],p.phrase)
        ident=a.apply(p.phrase)
        self.assertTrue(ident)
        self.assertIsNone(a.apply(p.phrase))
        self.assertEqual(Engine(self.root).adapter.observe()["app"],"running")
        restored=FixtureConsoleAdapter(self.engine.snapshot,Engine(self.root))
        restored.refresh()
        restored.select("history")
        self.assertEqual(restored.page("history").rows[0].key,ident)
        restored.attached=ident
        restored.select("progress")
        self.assertEqual([r.value for r in restored.page("progress").rows],["intent","succeeded"])
        self.assertIn(ident,restored.page("success").subtitle)

    def test_unknown_effect_includes_request_id_not_raw_exception(self):
        a=self.adapter
        p=a.request_plan("app-start")
        with patch.object(self.engine.adapter,"execute",side_effect=RuntimeError("secret-test-placeholder")):
            self.assertIsNone(a.apply(p.phrase))
        self.assertIn("Recovery required",a.error)
        self.assertIn(a.last_request,a.error)
        self.assertNotIn("secret-test-placeholder",a.error)
        self.assertIsNone(a.plan)
        self.assertEqual(self.engine.history()[0]["phase"],"recovery")


@unittest.skipUnless(importlib.util.find_spec("textual"),"Optional Textual 8.2.8 is not installed")
class NativePilot(unittest.IsolatedAsyncioTestCase):
    async def test_real_fixture_through_same_textual_confirm_dialog(self):
        from textual.widgets import Button, Input
        from gfctl.tui.app import GFConsole
        with tempfile.TemporaryDirectory() as tmp:
            root=create_lab(Path(tmp),host="lab-b")
            engine=Engine(root)
            a=FixtureConsoleAdapter(engine.snapshot,engine)
            app=GFConsole(a,start="server",ticking=False)
            async with app.run_test(size=(80,24)) as pilot:
                await pilot.press("p")
                self.assertEqual(app.page,"confirm")
                self.assertEqual(app.focused.id,"cancel")
                self.assertEqual(engine.history(),[])
                box=app.query_one("#phrase",Input)
                box.focus()
                box.value=a.plan.phrase
                await pilot.pause()
                self.assertFalse(app.query_one("#apply",Button).disabled)
                await pilot.press("enter","enter","enter")
                self.assertEqual(app.page,"progress")
                self.assertEqual(len(engine.history()),1)
                self.assertEqual(engine.adapter.observe()["app"],"running")
                await pilot.press("h")
                self.assertEqual(app.page,"history")
                await pilot.press("enter")
                self.assertEqual(app.page,"progress")
                self.assertEqual(app.view.rows[-1].value,"succeeded")
