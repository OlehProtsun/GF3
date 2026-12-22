"""Installed Textual exact-selection regression with an inert wire (no guest/services)."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from datetime import datetime, timezone

from gfctl.contracts import record
from gfctl.core.lab import Dependency
from gfctl.tui.installed import InstalledConsoleAdapter

NEWEST="a"*32
OLDEST="b"*32
RESOLVED="c"*32
REQUEST="reviewed-job-with-lost-ack"
HOST="lab-a"

class Wire:
    def __init__(self):
        self.host=HOST
        self.online=True
        self.alias=REQUEST
        self.calls=[]
    def __call__(self,verb,body=None):
        self.calls.append((verb,body))
        if not self.online:raise Dependency("socket unavailable in test")
        if verb=="snapshot":
            now=datetime.now(timezone.utc).isoformat()
            return record("StatusSnapshot",host_id=self.host,environment="lab",signals={
                "cpu_percent":{"source":"test","value":2.0,"unit":"%","quality":"fresh","observed_at":now,"error":None}})
        if verb=="capabilities":return {"source":"installed-service","host_id":self.host,"actions":{}}
        if verb=="ops":
            # The stock SQL selects newest first, then reverses the bounded list.
            return [{"operation_id":key,"seq":seq,"phase":"progress","checkpoint":"observed"}
                    for key,seq in ((OLDEST,1),(NEWEST,2))]
        if verb=="page":
            op=RESOLVED if body["id"]==REQUEST else body["id"]
            event={"operation_id":op,"request_id":self.alias,"seq":3,"phase":"progress",
                   "checkpoint":"observed","timestamp":"2026-12-22T11:00:00Z"}
            return {"operation_id":op,"state":"RUNNING","events":[event] if body["cursor"]==0 else [],
                    "next_cursor":3,"gap":None,"terminal":False}
        raise AssertionError("an unexpected command was sent: "+verb)
    def pages(self):
        return [v["id"] for k,v in self.calls if k=="page"]

@unittest.skipUnless(importlib.util.find_spec("textual"),"Textual not available")
class ExactAttachment(unittest.IsolatedAsyncioTestCase):
    async def settled(self,pilot,app,predicate=lambda:True):
        for _ in range(60):
            if not app._service_busy and predicate():return
            await pilot.pause(.05)
        self.fail((app.page,app.adapter.state,app.adapter.attached,app.flash))
    async def test_detach_reattaches_same_lost_ack_request_that_is_not_in_recent_heads(self):
        from gfctl.tui.app import GFConsole
        wire=Wire();a=InstalledConsoleAdapter(wire);a.attached=REQUEST
        app=GFConsole(a,start="progress",ticking=False)
        async with app.run_test(size=(80,24)) as pilot:
            await self.settled(pilot,app,lambda:wire.pages()==[REQUEST])
            await pilot.press("t")
            await self.settled(pilot,app,lambda:a.attached is None)
            await pilot.resize_terminal(160,48)
            await pilot.press("t")
            await self.settled(pilot,app)
            self.assertEqual(a.attached,REQUEST)
            self.assertEqual(wire.pages(),[REQUEST,REQUEST])
            await pilot.press("t")
            await self.settled(pilot,app,lambda:a.attached is None)
            wire.online=False
            await pilot.press("r")
            await self.settled(pilot,app,lambda:a.state=="Disconnected")
            await pilot.resize_terminal(120,36)
            await pilot.press("t")
            await self.settled(pilot,app)
            self.assertEqual(a.attached,REQUEST)
            self.assertEqual(wire.pages(),[REQUEST,REQUEST])
            wire.online=True
            await pilot.press("r")
            await self.settled(pilot,app,lambda:a.latest is not None)
            self.assertEqual(wire.pages(),[REQUEST,REQUEST,REQUEST])
            self.assertEqual(a.latest["operation_id"],RESOLVED)
            self.assertNotIn(a.latest["operation_id"],{NEWEST,OLDEST})
            self.assertEqual({k for k,_ in wire.calls},{"snapshot","capabilities","ops","page"})
    async def test_attach_without_an_exact_selection_does_not_read_an_arbitrary_job(self):
        from gfctl.tui.app import GFConsole
        wire=Wire();a=InstalledConsoleAdapter(wire)
        app=GFConsole(a,start="progress",ticking=False)
        async with app.run_test(size=(120,36)) as pilot:
            await self.settled(pilot,app,lambda:len(a.records)==2)
            await pilot.press("t")
            await self.settled(pilot,app)
            self.assertIsNone(a.attached)
            self.assertEqual(wire.pages(),[])
            self.assertIn("History",app.flash)
            self.assertEqual({k for k,_ in wire.calls},{"snapshot","capabilities","ops"})
    async def test_unrelated_installed_source_fails_closed_until_explicit_history_selection(self):
        from textual.widgets import OptionList
        from gfctl.tui.app import GFConsole
        wire=Wire();a=InstalledConsoleAdapter(wire)
        app=GFConsole(a,start="history",ticking=False)
        async with app.run_test(size=(120,36)) as pilot:
            await self.settled(pilot,app,lambda:len(a.records)==2)
            def choose(key):
                options=app.query_one("#data",OptionList)
                options.highlighted=options.get_option_index(key)
                options.focus()
            choose(NEWEST)
            await pilot.press("enter","r")
            await self.settled(pilot,app,lambda:wire.pages()==[NEWEST])
            self.assertEqual(a.attachment_host,HOST)
            await pilot.press("t")
            await self.settled(pilot,app,lambda:a.attached is None)
            wire.host="lab-b"
            await pilot.press("r")
            await self.settled(pilot,app,lambda:a.host=="lab-b")
            await pilot.press("t")
            await self.settled(pilot,app)
            self.assertIsNone(a.attached)
            self.assertEqual(a.detached_operation,NEWEST)
            self.assertEqual(wire.pages(),[NEWEST])
            self.assertIn("different installed source",app.flash)
            await pilot.press("h","r")
            await self.settled(pilot,app,lambda:len(a.records)==2)
            choose(OLDEST)
            await pilot.press("enter","r")
            await self.settled(pilot,app,lambda:wire.pages()==[NEWEST,OLDEST])
            self.assertEqual(a.attached,OLDEST)
            self.assertIsNone(a.detached_operation)
            self.assertEqual(a.attachment_host,"lab-b")
            self.assertEqual({k for k,_ in wire.calls},{"snapshot","capabilities","ops","page"})
    async def test_unrelated_page_is_not_displayed_as_the_exact_request(self):
        from gfctl.tui.app import GFConsole
        wire=Wire();wire.alias="different-request"
        a=InstalledConsoleAdapter(wire);a.attached=REQUEST
        app=GFConsole(a,start="progress",ticking=False)
        async with app.run_test(size=(120,36)) as pilot:
            await self.settled(pilot,app,lambda:wire.pages()==[REQUEST])
            self.assertIsNone(a.latest)
            self.assertEqual(a.entries,[])
            self.assertIn("journal unavailable",a.error)
            self.assertEqual({k for k,_ in wire.calls},{"snapshot","capabilities","ops","page"})
    async def test_lost_submission_ack_opens_exact_progress_and_never_resubmits(self):
        from textual.widgets import Button, Input
        from gfctl.adapters.channel import dispatch
        from gfctl.core.engine import Engine, FixtureAdapter
        from gfctl.core.lab import create_lab,open_lab
        from gfctl.core.service_jobs import DurableService
        from gfctl.tui.app import GFConsole
        with tempfile.TemporaryDirectory() as tmp:
            root=create_lab(Path(tmp)); model=FixtureAdapter(root)
            def snapshot():
                x=Engine(root).snapshot()
                x["signals"]["health"].update(value="observed",quality="fresh",observed_at=x["timestamp"])
                return x
            service=DurableService(root,factory=lambda *args:model,identity=open_lab,boot_id="unit-boot",
                                  authorize=lambda uid,role:uid==17 and role in {"view","operate"},snapshot=snapshot)
            mutations=[]; reads=[]
            def call(verb,body=None):
                out=dispatch(service,{"protocol":2,"verb":verb,"payload":body or {}},17,{17})
                if verb=="apply":
                    mutations.append(body["request_id"])
                    raise Dependency("simulated lost acknowledgment after real local journal acceptance")
                if verb=="page":reads.append(body["id"])
                return out
            a=InstalledConsoleAdapter(call);app=GFConsole(a,start="server",ticking=False)
            try:
                async with app.run_test(size=(100,32)) as pilot:
                    await self.settled(pilot,app,lambda:a.can_plan("app-start"))
                    await pilot.press("p")
                    await self.settled(pilot,app,lambda:app.page=="confirm")
                    app.query_one("#phrase",Input).value=a.plan.phrase
                    await pilot.pause()
                    self.assertFalse(app.query_one("#apply",Button).disabled)
                    await pilot.click("#apply")
                    await self.settled(pilot,app,lambda:app.page=="progress")
                    self.assertEqual(a.attached,mutations[0])
                    self.assertIn("no automatic replay",app.flash)
                    self.assertIsNone(a.plan)
                    await pilot.press("r")
                    await self.settled(pilot,app,lambda:a.latest is not None)
                    await pilot.press("t")
                    await self.settled(pilot,app,lambda:a.attached is None)
                    await pilot.resize_terminal(160,48)
                    await pilot.press("t")
                    await self.settled(pilot,app,lambda:a.latest is not None)
                    self.assertEqual(reads,[mutations[0],mutations[0]])
                    self.assertEqual(len(mutations),1)
                    self.assertNotEqual(a.latest["operation_id"],mutations[0])
                service.close()
                self.assertEqual(model.observe()["generation"],1)
            finally:service.close()

if __name__=="__main__":unittest.main()
