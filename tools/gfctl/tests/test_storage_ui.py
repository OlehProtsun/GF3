"""Actual CLI selection and Textual keyboard path with a strict wire-service fixture."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import os
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch

from gfctl.contracts import digest, record
from gfctl.cli import execute, parser
from gfctl.core.lab import Blocked
from gfctl.tui.installed import InstalledConsoleAdapter
from gfctl.tui.storage import StorageSession, quantity, storage_view

SCAN="c"*32
OBJ="gfart-"+"a"*32
PROTECTED="gfart-"+"e"*32
HOST="lab-a"
OP="b"*32


class Wire:
    def __init__(self):
        self.calls=[]
        self.started=False
        self.selection=[OBJ]
        self.apply=None
        self.request_id=None
        self.mismatch=False

    def plan(self,ids):
        return record("OperationPlan",id="d"*32,action="cleanup",host_id=HOST,environment="lab",
            current={"app":"healthy"},target={"component":"storage","state":"cleanup selected",
                "scan_id":SCAN,"ids":[PROTECTED] if self.mismatch else ids,"estimated_bytes":1024,
                "filesystem":"lab-data","objects":[{"id":OBJ,"label":"finished rehearsal","recoverable":True}]},
            preconditions={},risks=["Selected disposable files are permanently removed."],
            policy={"rollback":"No undelete"},consent={"actor":"uid-17","single_use":True},
            expires_at=(datetime.now(timezone.utc)+timedelta(minutes=4)).isoformat())

    def __call__(self,verb,data=None):
        data=data or {}
        self.calls.append((verb,data))
        common={"schema_version":1,"host_id":HOST,"environment":"lab"}
        objects=[{"id":OBJ,"status":"recommended","selectable":True,"label":"finished rehearsal","allocated_bytes":1024},
                 {"id":PROTECTED,"status":"protected","selectable":True,"label":"SQLite.db","allocated_bytes":8192},
                 {"id":"../../wrong","status":"recommended","selectable":True,"label":"unexpected"}]
        if verb=="snapshot":
            return record("StatusSnapshot",host_id=HOST,environment="lab",signals={})
        if verb=="capabilities":
            return {"source":"installed-service","host_id":HOST,"actions":{"cleanup":{"available":True}}}
        if verb=="storage-summary":
            return {**common,"state":"complete","scan_id":SCAN if self.started else None,"filesystems":[
                {"label":"data","capacity_bytes":2**31,"available_bytes":2**30,"free_inodes":100}]}
        if verb=="storage-start":
            self.started=True
            return {**common,"scan_id":SCAN,"state":"running"}
        if verb=="storage-show":
            return {**common,"state":"complete","scan_id":SCAN,"objects":objects,
                    "categories":[{"label":"SQLite","status":"protected","allocated_bytes":8192}]}
        if verb=="storage-history":
            return {**common,"history":[]}
        if verb=="storage-plan":
            if data!={"scan_id":SCAN,"ids":[OBJ]}: raise Blocked("unexpected scope")
            return self.plan(data["ids"])
        if verb=="apply":
            self.apply=data["plan"];self.request_id=data["request_id"]
            if data["confirm"]!=digest(self.apply): raise Blocked("incorrect digest")
            return {"operation_id":OP}
        if verb=="page":
            rows=[{"seq":1,"operation_id":OP,"result":{"action":"cleanup"},"phase":"succeeded","checkpoint":"observed-effect",
                   "timestamp":"2026-12-21T12:00:00Z"}]
            return {"events":rows if data.get("cursor")==0 else [],"next_cursor":1,
                    "operation_id":OP,"request_id":self.request_id,"state":"SUCCEEDED","terminal":True}
        if verb=="ops":return []
        if verb=="storage-result":
            return {**common,"operation_id":OP,"estimated_bytes":1024,"free_delta_bytes":1024,"inode_delta":1}
        raise Blocked("unexpected service message")


class StorageProjection(TestCase):
    def test_unknown_not_zero_and_selection_never_includes_protected(self):
        wire=Wire();s=StorageSession()
        s.refresh(wire,HOST)
        self.assertEqual([x[0] for x in wire.calls],["storage-summary"])
        self.assertTrue(any("1.00 GiB available" in row.value for row in s.page().rows))
        self.assertEqual(quantity(None),"Unknown")
        s.choose("scan-start",wire,HOST);s.refresh(wire,HOST)
        with self.assertRaises(Blocked):
            s.choose("object:"+PROTECTED,wire,HOST)
        self.assertEqual(s.selection,set())
        s.choose("storage-select",wire,HOST)
        self.assertEqual(s.selection,{OBJ})
        self.assertEqual(s.review(wire,HOST)["target"]["ids"],[OBJ])
        wire.mismatch=True
        with self.assertRaises(Blocked): s.review(wire,HOST)
        self.assertNotIn("apply",[x[0] for x in wire.calls])

    def test_cli_storage_and_exact_read_only_plan(self):
        wire=Wire()
        with patch("gfctl.cli.service_call",wire):
            args=parser()
            reply,code=execute(args.parse_args(["storage","--service","--json"]))
            self.assertEqual((reply["state"],code),("complete",0))
            reply,code=execute(args.parse_args(["cleanup","plan","--service","--scan-id",SCAN,"--object-id",OBJ]))
            self.assertEqual((reply["plan"]["target"]["ids"],code),([OBJ],0))
            with self.assertRaises(ValueError):
                execute(args.parse_args(["cleanup","plan","--service","--scan-id",SCAN,"--object-id","/etc/passwd"]))
            with self.assertRaises(Blocked):
                execute(args.parse_args(["storage","scan"]))
        self.assertNotIn("apply",[x[0] for x in wire.calls])


class StoragePilot(IsolatedAsyncioTestCase):
    async def test_keyboard_scan_selection_cancel_then_explicit_apply(self):
        from textual.widgets import Button, Input, OptionList
        from gfctl.tui.app import GFConsole
        wire=Wire();adapter=InstalledConsoleAdapter(wire)
        app=GFConsole(adapter,start="storage",ticking=False)
        async with app.run_test(size=(80,24)) as pilot:
            async def ready(cond):
                for _ in range(80):
                    if cond() and not app._service_busy:return
                    await pilot.pause(.05)
                cancel=app.query_one("#cancel",Button)
                self.fail((app.page,app.flash,adapter.error,app.focused.id,cancel.display,cancel.visible,
                           cancel.disabled,cancel.region,wire.calls))
            async def select(key):
                options=app.query_one("#data",OptionList)
                options.highlighted=options.get_option_index(key)
                options.focus()
                await pilot.press("enter")
            await ready(lambda:bool(adapter.storage.summary))
            self.assertFalse(wire.started)
            await select("scan-start")
            await ready(lambda:wire.started)
            await pilot.press("r")
            await ready(lambda:adapter.storage.scan.get("state")=="complete")
            await select("storage-select")
            await ready(lambda:adapter.storage.selection=={OBJ})
            render=os.environ.get("GFCTL_STORAGE_TEST_RENDERS")=="1"
            output=Path(".gf3-agent/r4-storage-ui-renders")
            if render:
                output.mkdir(parents=True,exist_ok=True)
                (output/"storage-overview-fixture-80x24.svg").write_text(app.export_screenshot(title="Storage / test fixture / 80x24"),encoding="utf-8")
            await select("cleanup-selected");await ready(lambda:app.page=="confirm" and app.focused.id=="cancel")
            if render:
                await pilot.resize_terminal(120,36)
                await pilot.pause()
                (output/"storage-review-fixture-120x36.svg").write_text(app.export_screenshot(title="Storage cleanup plan / test fixture / 120x36"),encoding="utf-8")
            self.assertEqual(app.focused.id,"cancel")
            self.assertTrue(app.query_one("#apply",Button).disabled)
            await pilot.press("escape");await ready(lambda:app.page=="storage")
            self.assertIsNone(wire.apply)
            await select("cleanup-selected");await ready(lambda:app.page=="confirm" and app.focused.id=="cancel")
            box=app.query_one("#phrase",Input);box.focus();box.value=adapter.plan.phrase
            await pilot.pause()
            await pilot.press("enter","enter")
            await ready(lambda:app.page=="progress")
            await pilot.press("r")
            await ready(lambda:adapter.storage.result is not None)
            self.assertIn("Observed free-space change",[row.caption for row in app.view.rows])
            self.assertEqual(len([v for v,_ in wire.calls if v=="apply"]),1)
            await pilot.resize_terminal(120,36)
            await pilot.pause()
            self.assertGreaterEqual(app.size.width,120)
