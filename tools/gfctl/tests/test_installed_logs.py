"""Sanitized installed logs: native wire shapes, no Linux daemon or remote access."""
import importlib.util
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from gfctl.contracts import canonical, digest, record
from gfctl.core.lab import Blocked, Dependency

SECRET="private-Authorization-Bearer-test-token"
def z(d):
    return d.isoformat(timespec="seconds").replace("+00:00","Z")
def now_utc():
    return datetime.now(timezone.utc).replace(microsecond=0)
def guard_frame(now, *, collector="live", quality="fresh", checked=None, events=None):
    items=events if events is not None else [
        {"at":z(now-timedelta(seconds=4)),"outcome":"failed","error":"lock-contended","reloaded":None},
        {"at":z(now-timedelta(seconds=11)),"outcome":"completed","error":None,"reloaded":True}]
    d=record("StatusSnapshot",host_id="lab-a",environment="lab",signals={
        "guard_details":{"source":"guard.filtered_current_boot", "unit":"summary", "quality":quality,
            "observed_at":z(checked or now),"error":None,"value":{"journal":"available","runs":items,
                "scan":None,"systemd_result":"success"}}})
    d.update(timestamp=z(now),collector_state=collector,collector_age_s=0,collector_tick=1)
    return d
def checkpoint(now, *, phase="succeeded", seq=1):
    fields=record("OperationEvent",seq=seq,phase=phase,request_id=SECRET,
                  operation_id="a"*32,actor="uid-17",boot_id="unit-boot",checkpoint=SECRET,
                  writes="unchanged",result={"action":"backup","Authorization":SECRET},next_action=SECRET)
    return {**fields,"timestamp":z(now)}

class NativeShapes(unittest.TestCase):
    def test_wire_strips_all_original_text_and_refuses_malformed_ledger(self):
        from gfctl.core.log_evidence import checkpoint_document,checked_checkpoints
        now=now_utc(); d=checkpoint_document([checkpoint(now)],"lab-a",now=now)
        self.assertNotIn(SECRET.encode(),canonical(d))
        self.assertNotIn(b"request_id",canonical(d))
        self.assertEqual(d["events"],[{"seq":1,"at":z(now),"phase":"succeeded","action":"backup","code":None}])
        self.assertEqual(checked_checkpoints(d,"lab-a",now=now),d["events"])
        with self.assertRaises(Blocked):checkpoint_document([checkpoint(now)]*21,"lab-a",now=now)
        with self.assertRaises(Blocked):checkpoint_document([checkpoint(now),checkpoint(now)],"lab-a",now=now)
        with self.assertRaises(Blocked):checkpoint_document([{**checkpoint(now),"phase":SECRET}],"lab-a",now=now)
        invalid={**d,"events":[{**d["events"][0],"MESSAGE":SECRET}]}
        with self.assertRaises(Blocked):checked_checkpoints(invalid,"lab-a",now=now)
        with self.assertRaises(Blocked):checked_checkpoints(d,"lab-b",now=now)
        with self.assertRaises(Blocked):checked_checkpoints(d,"lab-a",now=now+timedelta(seconds=36))
        with self.assertRaises(Blocked):checked_checkpoints({**d,"kind":"gfctl-job-checkpoints/2"},"lab-a",now=now)

    def test_guard_classifies_source_staleness_and_malformed_structured_rows(self):
        from gfctl.tui.installed_logs import view
        now=now_utc()
        result=view(guard_frame(now),None,log_source="guard",now=now)
        self.assertEqual(len(result.rows),2)
        self.assertIn("lock-contended",str(result.rows))
        self.assertIn("Reload recorded",str(result.rows))
        self.assertEqual(len(view(guard_frame(now),None,log_source="guard",query="contended",now=now).rows),1)
        stale=view(guard_frame(now),None,log_source="guard",now=now+timedelta(seconds=20))
        self.assertFalse(stale.rows);self.assertIn("stale",stale.note.lower())
        stale=view(guard_frame(now,checked=now-timedelta(seconds=50)),None,log_source="guard",now=now)
        self.assertFalse(stale.rows);self.assertIn("stale",stale.note.lower())
        cases=[guard_frame(now,collector="unavailable"),guard_frame(now,events=[{
            "at":z(now),"outcome":"failed","error":SECRET,"reloaded":None}]),guard_frame(now,events=[{
            "at":z(now),"outcome":"completed","error":None,"reloaded":False,"MESSAGE":SECRET}]),guard_frame(now,events=[{
            "at":"2026-99-31T12:04:00Z","outcome":"completed","error":None,"reloaded":True}])]
        for snap in cases:
            with self.subTest(state=snap["collector_state"]):
                v=view(snap,None,log_source="guard",now=now)
                self.assertFalse(v.rows);self.assertNotIn(SECRET,str(v))
        for source,label in (("app","GF3"),("nginx","Nginx"),("../any","Unknown")):
            v=view(guard_frame(now),None,log_source=source,now=now)
            self.assertFalse(v.rows);self.assertIn(label,str(v));self.assertIn("unavailable",str(v).lower())
    def test_fixed_view_verb_empty_payload_view_only_and_shared_rate_limit(self):
        from concurrent.futures import ThreadPoolExecutor
        from gfctl.adapters.channel import dispatch
        from gfctl.core.lab import create_lab,open_lab
        from gfctl.core.engine import Engine,FixtureAdapter
        from gfctl.core.service_jobs import DurableService
        with tempfile.TemporaryDirectory() as tmp:
            root=create_lab(Path(tmp)); model=FixtureAdapter(root)
            roles=[]
            reads=[]
            def allowed(uid,role):
                roles.append((uid,role))
                return uid==17 and role in {"view","operate"} or uid==18 and role=="view"
            srv=DurableService(root,factory=lambda *args:model,identity=open_lab,boot_id="fixture-boot",
                               authorize=allowed,snapshot=Engine(root).snapshot)
            try:
                def query(payload=None,uid=18,protocol=2):
                    return dispatch(srv,{"protocol":protocol,"verb":"log-checkpoints","payload":payload or {}},uid,{17,18,19})
                plan=srv.plan(17,"app-start"); srv.submit(17,plan,SECRET,digest(plan)); srv.pool.shutdown(wait=True)
                def snapshot():
                    reads.append(1)
                    return Engine(root).snapshot()
                srv.snapshot_provider=snapshot
                roles.clear()
                with ThreadPoolExecutor(max_workers=4) as viewers:
                    first,*others=list(viewers.map(lambda i:query(),range(4)))
                self.assertTrue(all(first==entry for entry in others))
                self.assertEqual(len(reads),1)
                self.assertEqual(set(roles),{(18,"view")})
                self.assertTrue(first["events"]); self.assertNotIn(SECRET.encode(),canonical(first))
                self.assertEqual(model.observe()["generation"],1)
                for bad in [{"source":"guard"},{"query":SECRET},{"id":"a"*32},{"cursor":0},{"path":"arbitrary"}]:
                    with self.assertRaises(Blocked):query(bad)
                with self.assertRaises(Blocked):query(uid=19)
                with self.assertRaises(Blocked):query(protocol=1)
                self.assertEqual(len(reads),1)
            finally:srv.close()

@unittest.skipUnless(importlib.util.find_spec("textual"),"Textual not available")
class InstalledLogsKeyboard(unittest.IsolatedAsyncioTestCase):
    async def test_source_search_and_unknown_worker_are_read_only(self):
        from textual.widgets import Input
        from gfctl.tui.app import GFConsole
        from gfctl.tui.installed import InstalledConsoleAdapter
        now=now_utc()
        wire_calls=[]
        old_worker=False
        online=True
        def call(verb,body=None):
            wire_calls.append((verb,body))
            if not online:raise Dependency(SECRET)
            if verb=="snapshot":return guard_frame(now_utc())
            if verb=="log-checkpoints":
                if old_worker:raise Blocked(SECRET)
                return {"kind":"gfctl-job-checkpoints/1","host_id":"lab-a","observed_at":z(now),
                        "events":[{"seq":1,"at":z(now),"phase":"succeeded","action":"backup","code":"observed-effect"}]}
            # Let this reproduce the old behavior without granting mutation authority.
            if verb=="capabilities":return {"source":"installed-service","host_id":"lab-a","actions":{}}
            if verb=="ops":return [checkpoint(now)]
            raise AssertionError("unexpected wire command "+verb)
        a=InstalledConsoleAdapter(call);a.select("logs")
        app=GFConsole(a,start="logs",ticking=False)
        async def idle(pilot):
            for _ in range(60):
                if not app._service_busy:return
                await pilot.pause(.05)
            self.fail("installed view had not settled")
        async with app.run_test(size=(80,24)) as pilot:
            await idle(pilot)
            self.assertEqual([x[0] for x in wire_calls],["snapshot","log-checkpoints"])
            self.assertEqual(len(app.view.rows),3)
            await pilot.press("c","c","c")
            self.assertEqual(app.log_source,"guard")
            self.assertEqual(len(app.view.rows),2)
            await pilot.press("slash")
            app.query_one("#search",Input).value="lock-contended"
            await pilot.pause()
            self.assertEqual(len(app.view.rows),1)
            self.assertIn("lock-contended",str(app.view.rows))
            self.assertNotIn("Backup",str(app.view.rows))
            await pilot.resize_terminal(160,48)
            await pilot.press("escape","c")
            self.assertEqual(app.log_source,"jobs")
            self.assertEqual(len(app.view.rows),1)
            self.assertEqual(len(wire_calls),2)
            await pilot.press("r")
            await idle(pilot)
            self.assertEqual([x[0] for x in wire_calls],["snapshot","log-checkpoints","snapshot"])
            online=False
            await pilot.press("r")
            await idle(pilot)
            self.assertFalse(app.view.rows)
            old_worker=True;online=True
            await pilot.press("r")
            await idle(pilot)
            self.assertIn("unavailable",app.view.note.lower())
            self.assertFalse(app.view.rows)
            self.assertNotIn(SECRET,str(app.view))
            await pilot.press("c")
            self.assertEqual(app.log_source,"All")
            self.assertEqual(len(app.view.rows),2) # Guard still available through stock snapshot.
            self.assertNotIn("ops",[x[0] for x in wire_calls])
            self.assertTrue(all(payload is None for _,payload in wire_calls))

if __name__=="__main__":unittest.main()
