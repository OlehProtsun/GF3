import importlib.util
import os
import unittest
from unittest.mock import patch

TEXTUAL=importlib.util.find_spec("textual") is not None
if TEXTUAL:
    from textual.widgets import Button, Input, OptionList
    from gfctl.tui.app import GFConsole
    from gfctl.tui.lab import LabAdapter
    from gfctl.tui.model import DemoAdapter, PAGES
    from gfctl.tui.review import visible


@unittest.skipUnless(TEXTUAL,"Optional Textual 8.2.8 is not installed")
class RenderAndControl(unittest.IsolatedAsyncioTestCase):
    async def test_real_compositor_all_required_screens_and_narrow(self):
        for width,height,screens in ((120,36,tuple(PAGES)),(80,24,("dashboard","progress","confirm"))):
            model=DemoAdapter()
            app=GFConsole(model,ticking=False)
            async with app.run_test(size=(width,height)) as pilot:
                for screen in screens:
                    with self.subTest(screen=screen,size=(width,height)):
                        app.activate(screen)
                        await pilot.pause()
                        display=visible(app)
                        self.assertIn("DEMO",display)
                        self.assertIn(PAGES[screen],display)
                        self.assertEqual(len(display.splitlines()),height)
                        self.assertTrue(all(len(line)<=width for line in display.splitlines()))
                self.assertIsNone(model.plan)
                self.assertEqual(model.jobs,[])

    async def test_keyboard_plan_cancel_default_then_resize_edit_and_double_enter(self):
        model=DemoAdapter()
        app=GFConsole(model,ticking=False,start="deploy")
        async with app.run_test(size=(120,36)) as pilot:
            await pilot.press("p")
            self.assertEqual(app.page,"confirm")
            self.assertEqual(app.focused.id,"cancel")
            await pilot.press("enter")
            self.assertEqual(model.jobs,[])
            self.assertIsNone(model.plan)
            await pilot.press("p")
            p=model.plan
            box=app.query_one("#phrase",Input)
            box.focus()
            await pilot.press("D","E","M","O")
            self.assertEqual(box.value,"DEMO")
            await pilot.resize_terminal(80,24)
            app.pulse()
            await pilot.pause()
            self.assertEqual(app.focused,box)
            self.assertEqual(box.value,"DEMO")
            self.assertIn(p.phrase,visible(app))
            self.assertTrue(app.query_one("#apply",Button).disabled)
            box.value=p.phrase
            await pilot.pause()
            await pilot.press("enter","enter","enter")
            self.assertEqual(len(model.jobs),1)
            self.assertEqual(app.page,"progress")
            await pilot.press("t")
            self.assertIsNone(model.attached)
            self.assertIsNotNone(model.job)
            await pilot.press("t")
            self.assertEqual(model.attached,model.job.key)

    async def test_reconnect_expired_and_closed_observer(self):
        model=DemoAdapter()
        app=GFConsole(model,ticking=False,start="deploy")
        async with app.run_test() as pilot:
            await pilot.press("p")
            box=app.query_one("#phrase",Input)
            box.value=model.plan.phrase
            await pilot.pause()
            model.tick(120)
            app.pulse()
            self.assertTrue(app.query_one("#apply",Button).disabled)
            await pilot.press("escape")
            model.state="Disconnected"
            app.redraw()
            self.assertIn("Disconnected",visible(app))
            await pilot.press("r","p")
            box.value=model.plan.phrase
            await pilot.pause()
            app.query_one("#apply",Button).focus()
            await pilot.press("enter","q")
        j=model.job
        self.assertIsNotNone(j)
        model.until(j,"completed")
        self.assertEqual(j.outcome,"Succeeded")

    async def test_keyboard_menu_arrows_search_pause_anchors_help(self):
        model=DemoAdapter()
        model.tick(600)
        app=GFConsole(model,ticking=False)
        async with app.run_test(size=(80,24)) as pilot:
            await pilot.press("n","down","enter")
            self.assertEqual(app.page,"server")
            await pilot.press("l","slash")
            search=app.query_one("#search",Input)
            await pilot.press("g","u","a","r","d")
            self.assertEqual(search.value,"guard")
            self.assertTrue(all("guard" in r.caption for r in app.view.rows))
            await pilot.press("escape")
            data=app.query_one("#data",OptionList)
            data.highlighted=44
            data.scroll_to(y=34,animate=False,immediate=True)
            selected=data.highlighted_option.id
            anchor=data.scroll_y
            app.pulse()
            await pilot.pause()
            self.assertEqual(selected,data.highlighted_option.id)
            self.assertEqual(anchor,data.scroll_y)
            await pilot.press("space")
            frozen=app.view
            model.tick(60)
            app.redraw()
            self.assertEqual(app.view,frozen)
            await pilot.press("question_mark")
            self.assertIn("SHORTCUTS",visible(app))
            await pilot.press("escape")
            self.assertEqual(app.page,"logs")

    async def test_ascii_no_color_no_mouse_and_lab_truthfulness(self):
        with patch.dict(os.environ,{"NO_COLOR":"1","GFCTL_ASCII":"1","GFCTL_MOUSE":"0"}):
            app=GFConsole(DemoAdapter(),start="monitor",ticking=False)
            async with app.run_test() as pilot:
                display=visible(app)
                self.assertTrue(app.monochrome)
                self.assertFalse(app.mouse_enabled)
                self.assertTrue(display.isascii(), repr([ch for ch in display if not ch.isascii()]))
                await pilot.press("w")
                self.assertIn("15 min",visible(app))
        app=GFConsole(LabAdapter(),ticking=False)
        async with app.run_test() as pilot:
            self.assertIn("LAB READ-ONLY",visible(app))
            self.assertNotIn("demo-01",visible(app))
            app.activate("deploy")
            await pilot.press("p")
            self.assertTrue(app.query_one("#primary").disabled)
            self.assertEqual(app.page,"deploy")
