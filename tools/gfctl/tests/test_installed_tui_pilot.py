"""Actual Textual widget integration with local coordinator. NOT proof of a Linux VM or real container."""
import asyncio
import importlib.util
import tempfile
import unittest
from pathlib import Path
from gfctl.adapters.channel import dispatch
from gfctl.core.engine import Engine,FixtureAdapter
from gfctl.core.lab import create_lab,open_lab,Dependency
from gfctl.core.service_jobs import DurableService
from gfctl.tui.installed import InstalledConsoleAdapter

@unittest.skipUnless(importlib.util.find_spec("textual"),"Textual not available")
class InstalledConsolePilot(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_default_exact_phrase_and_job_complete_outside_tui(self):
        from textual.widgets import Button, Input
        from gfctl.tui.app import GFConsole
        with tempfile.TemporaryDirectory() as tmp:
            root=create_lab(Path(tmp)); model=FixtureAdapter(root)
            def factory(a,_):
                if a not in model.supported:raise Dependency("not installed in unit rig")
                return model
            def snapshot():
                x=Engine(root).snapshot()
                x["signals"]["health"].update(value="observed",quality="fresh",observed_at=x["timestamp"])
                return x
            service=DurableService(root,factory=factory,identity=open_lab,boot_id="unit-boot",
                authorize=lambda u,r:u==17 and r in {"view","operate"},snapshot=snapshot)
            def call(verb,data=None):
                return dispatch(service,{"protocol":2,"verb":verb,"payload":data or {}},17,{17})
            async def until(pilot,cond):
                for _ in range(80):
                    if cond():return
                    await pilot.pause(.05)
                self.fail(str((app.page,app.flash,a.error,app._service_busy,app.focused.id,call("ops"))))
            a=InstalledConsoleAdapter(call);app=GFConsole(a,start="server",ticking=False)
            try:
                async with app.run_test(size=(80,24)) as pilot:
                    await until(pilot,lambda:a.can_plan("app-start") and not app._service_busy)
                    await pilot.press("p");await until(pilot,lambda:app.page=="confirm")
                    self.assertEqual(app.focused.id,"cancel")
                    self.assertTrue(app.query_one("#apply",Button).disabled)
                    box=app.query_one("#phrase",Input);box.focus();box.value="wrong"
                    await pilot.pause();self.assertTrue(app.query_one("#apply",Button).disabled)
                    box.value=a.plan.phrase;await pilot.pause();self.assertFalse(app.query_one("#apply",Button).disabled)
                    await pilot.press("enter","enter","enter");await until(pilot,lambda:app.page=="progress")
                await asyncio.to_thread(service.close)
                records=call("ops");self.assertEqual(len(records),1);self.assertEqual(records[0]["phase"],"succeeded")
                self.assertEqual(model.observe()["generation"],1)
            finally:service.close()
