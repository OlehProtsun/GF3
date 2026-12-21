"""Coordinator/unit tests: fixtures here never claim installed-host, root, socket or container qualification."""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from gfctl.adapters.channel import dispatch
from gfctl.adapters.installed_app import InstalledApp, observation
from gfctl.contracts import digest
from gfctl.core import journal,op_pages
from gfctl.core.engine import Engine,FixtureAdapter
from gfctl.core.lab import Blocked,Dependency,Recovery,create_lab,open_lab
from gfctl.core.service_jobs import DurableService
from gfctl.core.watch import pages
from gfctl.tui.installed import InstalledConsoleAdapter

class Controlled(FixtureAdapter):
    def __init__(self,root):
        super().__init__(root)
        self.ready=threading.Event(); self.release=threading.Event()
        self.calls=0; self.fault=False; self.initial=None
    def execute_job(self,action,op,target,progress):
        self.calls+=1;self.initial=self.observe()
        for i in range(27): progress("unit-sample",{"index":i})
        self.ready.set()
        if not self.release.wait(10):raise RuntimeError("test timed out")
        if self.fault:raise RuntimeError("uncertain unit observation")
        return self.execute(action,op,target)

class Coordinator(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=create_lab(Path(self.tmp.name));self.fake=Controlled(self.root);self.roles={42:{"view","operate"},60:{"view"}}
        def factory(action,selection):
            if action not in self.fake.supported:raise Dependency("unit backend unavailable")
            return self.fake
        self.service=DurableService(self.root,factory=factory,identity=open_lab,boot_id="boot-a",snapshot=Engine(self.root).snapshot,
            authorize=lambda uid,role:role in self.roles.get(uid,set()))
        self.addCleanup(self.service.close);self.addCleanup(self.fake.release.set)
    def call(self,verb,p=None,uid=42):
        return dispatch(self.service,{"protocol":2,"verb":verb,"payload":p or {}},uid,self.roles)
    def plan(self):
        return self.call("plan",{"action":"app-start"})
    def submit(self,doc,rid="stable"):
        return self.call("apply",{"plan":doc,"request_id":rid,"confirm":digest(doc)})
    def finish(self):
        self.fake.release.set()
        end=time.monotonic()+5
        while self.service.active and time.monotonic()<end:time.sleep(.01)
        self.assertFalse(self.service.active)
    def test_disconnect_double_enter_cursor_paging_and_second_client(self):
        p=self.plan(); accepted=self.submit(p)  # discard actual submission response, then recover by request ID
        self.assertTrue(self.fake.ready.wait(5))
        snapshot=self.call("show",{"id":"stable"},uid=60)
        self.assertEqual((snapshot["operation_id"],snapshot["state"]),(accepted["operation_id"],"RUNNING"))
        self.assertEqual(self.submit(p)["operation_id"],accepted["operation_id"])
        self.assertEqual(0,self.fake.initial["generation"])
        with self.assertRaises(Blocked):self.submit({**p,"id":"another"})
        with self.assertRaises(Blocked):self.submit(p,"other-id")
        self.finish()
        after=0; seq=[]
        while True:
            result=self.call("page",{"id":accepted["operation_id"],"cursor":after,"limit":7},uid=60)
            seq.extend(x["seq"] for x in result["events"])
            self.assertLessEqual(len(result["events"]),7)
            if not result["has_more"]:break
            after=result["next_cursor"]
        self.assertEqual(len(seq),30);self.assertEqual(seq,sorted(set(seq)))
        self.assertEqual(result["state"],"SUCCEEDED")
        self.assertEqual(self.submit(p)["state"],"SUCCEEDED")
        self.assertEqual((self.fake.calls,self.fake.observe()["generation"]),(1,1))
        gap=self.call("page",{"id":"stable","cursor":999999,"limit":5})
        self.assertTrue(gap["gap"]);self.assertEqual(gap["next_cursor"],0)
        self.assertFalse(self.call("page",{"id":"stable","cursor":seq[-1],"limit":5})["events"])
    def test_uid_capabilities_no_implicit_authority_or_commands(self):
        self.assertFalse(self.call("capabilities",uid=60)["actions"]["app-start"]["available"])
        with self.assertRaises(Blocked):self.call("plan",{"action":"app-start"},uid=60)
        for verb,data in (("plan",{"action":"app-start","unit":"other"}),("plan",{"action":"arbitrary"}),
            ("plan",{"action":"app-start","backup_id":"gf-"+"a"*32}),("page",{"id":"q","cursor":True,"limit":1}),
            ("page",{"id":"q","cursor":0,"limit":21}),("show",{"id":"../x"})):
            with self.subTest(verb=verb,data=data),self.assertRaises(Blocked):self.call(verb,data)
        with self.assertRaises(Blocked):self.call("snapshot",uid=99)
        with self.assertRaises(Blocked):self.call("snapshot",uid=0)
        p=self.plan();p["id"]="invented"
        with self.assertRaises(Blocked):self.submit(p)
    def test_changed_basis_expiry_or_revocation_no_dispatch(self):
        p=self.plan(); self.fake.execute("app-start","different",{"state":"running"})
        with self.assertRaises(Blocked):self.submit(p)
        p=self.plan()
        with patch("gfctl.core.service_jobs.time.monotonic",return_value=time.monotonic()+1000):
            with self.assertRaises(Blocked):self.submit(p)
        self.roles[42]={"view"}
        with self.assertRaises(Blocked):self.submit(p)
        self.assertEqual(self.call("ops"),[]);self.assertEqual(self.fake.calls,0)
    def test_ambiguity_after_effect_blocks_replay_and_new_conflicting_action(self):
        p=self.plan();self.fake.fault=True;self.submit(p);self.assertTrue(self.fake.ready.wait(5));self.finish()
        self.assertEqual(self.submit(p)["state"],"RECOVERY_REQUIRED")
        self.service.inspect_interrupted()
        with self.assertRaises(Recovery):self.submit(self.plan(),"new")
        self.assertEqual(self.fake.calls,1)
    def test_process_restart_reads_back_durable_intent_and_never_reruns(self):
        e=Engine(self.root,adapter=self.fake,boot_id="old-boot")
        p=e.make_plan("app-restart",actor="uid-42");op="durableop"
        with journal.connect(self.root,write=True) as db:
            db.execute("INSERT INTO requests VALUES(?,?,?,?)",("lost",digest({"plan_digest":digest(p),"actor":"uid-42"}),op,p["id"]))
            e._event(db,op,"lost","uid-42","intent",checkpoint="before-effect",
                result={"action":p["action"],"target":p["target"],"plan_id":p["id"],"plan_digest":digest(p)})
        self.service.inspect_interrupted();head=self.call("show",{"id":"lost"})
        self.assertEqual((head["state"],head["event"]["boot_id"]),("RECOVERY_REQUIRED","boot-a"))
        self.assertEqual(self.fake.calls,0)
        with self.assertRaises(Recovery):self.submit(self.plan())
    def test_console_never_synthesizes_or_replays_on_failure(self):
        def call(verb,data=None):
            if verb=="snapshot":
                x=self.call("snapshot")
                x["signals"]["health"].update(value="observed",quality="fresh",observed_at=x["timestamp"])
                return x
            return self.call(verb,data)
        ui=InstalledConsoleAdapter(call);ui.refresh()
        self.assertTrue(ui.can_plan("app-start"))
        p=ui.request_plan("app-start");self.assertIsNotNone(p)
        self.assertTrue(ui.reason("typo"))
        original=ui.call
        def drop(verb,data=None):
            result=original(verb,data)
            if verb=="apply":raise Dependency("response dropped")
            return result
        ui.call=drop;self.assertIsNone(ui.apply(p.phrase));self.assertIsNone(ui.plan)
        self.assertTrue(self.fake.ready.wait(5));self.finish()
        ui.select("progress");ui.refresh();ui.refresh()
        self.assertEqual(ui.latest["state"],"SUCCEEDED");self.assertEqual(len(ui.entries),30)
        ui.call=lambda *args:(_ for _ in ()).throw(Dependency("offline"))
        ui.refresh();self.assertFalse(ui.can_plan("app-start"));self.assertFalse(ui.actions)
    def test_page_payload_oversize_explicit_omission_without_losing_checkpoint(self):
        p=self.plan();self.submit(p);self.assertTrue(self.fake.ready.wait(5));self.finish()
        head=self.call("show",{"id":"stable"})["event"]
        with self.service.db(write=True) as db:
            e=Engine(self.root,boot_id="boot-a")
            e._event(db,head["operation_id"],"stable","uid-42","progress",checkpoint="large",
                result={"local_evidence":"a"*40000})
        page=self.call("page",{"id":"stable","cursor":head["seq"],"limit":20})
        self.assertTrue(page["events"][0]["detail_omitted"]);self.assertLess(len(json.dumps(page)),2000)

class CliInstalledContracts(unittest.TestCase):
    def test_selected_restore_and_remote_verify_pass_only_enrolled_copy_and_exact_command(self):
        from gfctl.cli import execute,parser
        bid="gf-"+"a"*32
        for args,action in ((("backup","restore-plan"),"restore"),(("offsite","restore-plan"),"offsite-restore"),(("offsite","verify"),"offsite-verify")):
            calls=[]
            def call(v,p):
                calls.append((v,p)); return {"action":p["action"],"target":{"backup_id":p["backup_id"]}}
            with patch("gfctl.cli.service_call",side_effect=call):
                out,code=execute(parser().parse_args(["--service","--json",*args,"--backup-id",bid]))
                self.assertEqual((code,calls),(0,[("plan",{"action":action,"backup_id":bid})]))
                self.assertEqual(out["mode"],"plan-only")
        from gfctl.contracts import Invalid
        with self.assertRaises(Invalid):
            execute(parser().parse_args(["--service","offsite","restore-plan"]))
        doc={"action":"offsite-restore","target":{"backup_id":"gf-"+"b"*32}}
        with patch("gfctl.cli.small_stdin",return_value=doc),self.assertRaises(Blocked):
            execute(parser().parse_args(["--service","offsite","restore","--backup-id",bid,"--confirm","digest","--request-id","r"]))

    def test_partial_or_recovery_snapshot_does_not_report_success(self):
        from gfctl.cli import execute,parser
        with patch("gfctl.cli.service_call",return_value={"operation_id":"op","state":"RECOVERY_REQUIRED"}):
            self.assertEqual(execute(parser().parse_args(["--service","ops","show","op"]))[1],6)
        gap={"operation_id":"op","gap":{"reason":"cursor-not-in-this-operation"}}
        with patch("gfctl.cli.service_call",return_value=gap):
            self.assertEqual(execute(parser().parse_args(["--service","ops","attach","op","--after","77"]))[1],7)

class WatchAndObservation(unittest.TestCase):
    def test_reconnect_resumes_last_acknowledged_sequence_no_resubmission(self):
        read=[]
        def fetch(key,after,limit):
            read.append(after)
            if len(read)==2:raise Dependency("client disconnected")
            nxt=after+1
            return {"operation_id":"x","next_cursor":nxt,"events":[nxt],"gap":None,"has_more":nxt==1,"terminal":nxt==2}
        out=list(pages(fetch,"r",seconds=5,poll=0))
        self.assertEqual(read,[0,1,1]);self.assertEqual([x["events"] for x in out],[[1],[2]])
    def test_receipt_requires_independent_fresh_identity_state_new_incarnation_and_health(self):
        c={"host_id":"lab-a","instance":"a"*32,"machine_id":"b"*32,"run_id":"c"*32}
        now=time.monotonic_ns();ids={"platform_digest":"sha256:"+"c"*64,"config_digest":"sha256:"+"b"*64,"runtime_image_id":"sha256:"+"b"*64,"rootfs_chain_sha256":"sha256:"+"d"*64,"id_semantics":"config-id-match"}
        a={"state":"running","container_id":"a"*64,**ids,
                                   "started_at":"2026-12-19T13:00:00.0Z","healthy":True}
        d={"format":2,**c,"boot_id":"boot","observed_monotonic_ns":now,"app":a,"proxy_healthy":True}
        t={"action":"app-restart","state":"running","container_id":a["container_id"],**ids,"identity_format":2,"previous_start":"old"}
        with patch("gfctl.adapters.installed_app.trusted_file",return_value=json.dumps(d).encode()):
            self.assertEqual(observation(c,"boot")["app"],a)
            for identity,boot,floor in ((c,"new",0),({**c,"instance":"wrong"},"boot",0),(c,"boot",now)):
                with self.assertRaises(Blocked):observation(identity,boot,after=floor)
        self.assertTrue(InstalledApp.matches(d,t))
        for bad in ({**d,"proxy_healthy":False},{**d,"app":{**a,"started_at":"old"}},
                    {**d,"app":{**a,"container_id":"other"}}):
            self.assertFalse(InstalledApp.matches(bad,t))

    def test_effect_never_calls_runtime_id_the_platform_for_config_form_and_rejects_stale_receipt(self):
        import gfctl.adapters.installed_app as mod
        from pathlib import Path
        import tempfile
        plat="sha256:"+"1"*64;cfg="sha256:"+"2"*64;chain="sha256:"+"3"*64
        for mode,run in (("config-id-match",cfg),("descriptor-platform-id",plat)):
            ids={"platform_digest":plat,"config_digest":cfg,"runtime_image_id":run,"id_semantics":mode,"rootfs_chain_sha256":chain}
            a={"state":"running","container_id":"a"*64,**ids,"started_at":"2026-12-19T13:00:00.0Z","healthy":True}
            doc={"format":2,"app":a,"proxy_healthy":True,"observed_monotonic_ns":time.monotonic_ns()}
            with self.subTest(mode=mode),tempfile.TemporaryDirectory() as td,patch.object(mod,"SAMPLE_COUNT",1),patch.object(mod,"boot_id",return_value="boot"):
                r=Path(td);(r/"work").mkdir(mode=0o700);op=InstalledApp(r)
                with patch.object(op,"live",return_value=doc),patch.object(op,"fresh_after",return_value=doc):
                    target=op.target("observe-health",{"host_id":"lab-a","instance":"x"})
                    result=op.execute_job("observe-health","op",target,lambda *a:None)
                    self.assertEqual(result["image_digest"],plat)
                    self.assertEqual({k:result[k] for k in ids},ids)
                    self.assertEqual(result["format"],2);self.assertEqual(json.loads(op.receipt.read_text())["format"],2)
                    self.assertTrue(op.reconcile("op",target))
                    self.assertFalse(op.matches({**doc,"app":{**a,"rootfs_chain_sha256":"sha256:"+"9"*64}},target))
                    op.receipt.write_text(json.dumps({"format":1,"operation":"op","target":target,"boot_id":"boot","receipt":doc}))
                    self.assertFalse(op.reconcile("op",target))
                    with self.assertRaises(Blocked):op.execute_job("observe-health","op",{k:v for k,v in target.items() if k!="identity_format"},lambda *a:None)

    def test_identity_change_precedes_any_service_effect(self):
        import gfctl.adapters.installed_app as mod
        from pathlib import Path
        ids={"platform_digest":"sha256:"+"1"*64,"config_digest":"sha256:"+"2"*64,"runtime_image_id":"sha256:"+"1"*64,
             "id_semantics":"descriptor-platform-id","rootfs_chain_sha256":"sha256:"+"3"*64}
        live={"format":2,"app":{"state":"running","container_id":"a"*64,**ids,"started_at":"2026-12-19T13:00:00.0Z","healthy":True},"proxy_healthy":True}
        op=InstalledApp(Path("not-used"))
        with patch.object(op,"live",return_value=live):
            t=op.target("app-stop",{"host_id":"lab-a","instance":"x"})
        changed={**live,"app":{**live["app"],"config_digest":"sha256:"+"4"*64}}
        with patch.object(op,"live",return_value=changed),patch.object(mod,"fixed_unit") as effect,self.assertRaises(Blocked):
            op.execute_job("app-stop","op",t,lambda *a:None)
        effect.assert_not_called()

    def test_v1_or_mixed_root_observation_is_not_upgraded(self):
        c={"host_id":"lab-a","instance":"a"*32,"machine_id":"b"*32,"run_id":"c"*32};ids={"platform_digest":"sha256:"+"1"*64,
          "config_digest":"sha256:"+"2"*64,"runtime_image_id":"sha256:"+"1"*64,"id_semantics":"config-id-match","rootfs_chain_sha256":"sha256:"+"3"*64}
        d={"format":2,**c,"boot_id":"boot","observed_monotonic_ns":time.monotonic_ns(),
           "app":{"state":"running","container_id":"a"*64,**ids,"started_at":"2026-12-19T13:00:00.0Z","healthy":True},"proxy_healthy":True}
        for change in ({"format":1},{},{"app":None},{"app":{**d["app"],"id_semantics":"unknown"}}):
            with patch("gfctl.adapters.installed_app.trusted_file",return_value=json.dumps({**d,**change}).encode()),self.assertRaises(Blocked):
                observation(c,"boot")

if __name__=="__main__":unittest.main()
