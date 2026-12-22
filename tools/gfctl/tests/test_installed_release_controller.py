"""Installed command and worker interfaces with a deterministic OS boundary; not a Docker/VM receipt."""
from contextlib import redirect_stdout,nullcontext
from copy import deepcopy
from datetime import datetime,timezone
import io
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch,Mock
from gfctl.adapters import channel,installed_ci
from gfctl.adapters.installed_release import ACTIONS,InstalledRelease
from gfctl.adapters.release_broker import Controller,dispatch as broker_dispatch
from gfctl.adapters.release_runtime import Runtime
from gfctl.cli import main
from gfctl.contracts import digest
from gfctl.core.engine import Engine
from gfctl.core.lab import Blocked,create_lab,open_lab
from gfctl.core.migrations import history_stamp
from gfctl.core.release import JOBS
from gfctl.core.service_jobs import DurableService
from gfctl.tui.installed import InstalledConsoleAdapter

class Boundary:
    def __init__(self,instance):
        self.instance=instance;self.baseline="1"*40;self.next="2"*40
        self.sha=self.baseline;self.runs=[];self.enter=threading.Event();self.leave=threading.Event();self.receipts={}
    def call(self,q):
        a=q["action"]
        if q["verb"]=="peek":
            prior=self.sha
            if (a=="rollback" and prior!=self.next) or (a in ("deploy","release-rehearse") and prior!=self.baseline):raise Blocked("no signed neighbor")
            new=self.baseline if a=="rollback" else self.next if a in ("deploy","release-rehearse") else self.sha
            return {"current":{"app":"running","release":self.sha},
                    "target":{"action":a,"host_id":"lab-a","instance":self.instance,"component":"gf3-release","from_release":prior,"release":new,
                        "state":"serving","platform_digest":"sha256:"+"d"*64,"risk":"N","pending":[],"ci_run_id":21,"qualification_lane":"isolated-qualification@1"},
                    "preconditions":{"release_set":"a"*64,"boot_id":"observed-unit-boot"}}
        if q["verb"]=="apply":
            assert q["approved"]==digest(q["plan"]) and q["plan"]["target"]["from_release"]==self.sha
            self.runs.append(a);self.enter.set()
            if not self.leave.wait(20):raise RuntimeError("unit test wait expired")
            target=q["plan"]["target"];self.sha=target["release"];self.receipts[q["operation"]]=target
            return {"writes_may_resume_recorded":True}
        if q["verb"]=="reconcile":return q["target"]==self.receipts.get(q["operation"])
        raise Blocked("unknown fixed verb")

class InstalledEntry(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);r=create_lab(Path(self.tmp.name))
        self.os=Boundary(open_lab(r)["instance"]);self.roles={42:{"view","release"},84:{"view","operate"}}
        def factory(a,s):
            if a not in ACTIONS or s is not None:raise Blocked("unsupported unit adapter")
            return InstalledRelease(a,self.os.call)
        self.s=DurableService(r,factory=factory,identity=open_lab,boot_id="test",authorize=lambda u,v:v in self.roles.get(u,set()),snapshot=Engine(r).snapshot)
        self.addCleanup(self.s.close);self.addCleanup(self.os.leave.set)
    def call(self,verb,p=None,uid=42):
        return channel.dispatch(self.s,{"protocol":2,"verb":verb,"payload":p or {}},uid,self.roles)
    def cmd(self,words,obj=None):
        out=io.StringIO()
        with patch("gfctl.adapters.channel.request",lambda v,p=None,**kw:{"code":0,"value":self.call(v,p)}),patch("sys.stdin",io.StringIO(json.dumps(obj))),redirect_stdout(out):
            rc=main(["--service","--json",*words])
        return rc,json.loads(out.getvalue())
    def done(self):
        until=time.monotonic()+15
        while self.s.active and time.monotonic()<until:time.sleep(.02)
        self.assertFalse(self.s.active)
    def test_operator_cli_deploy_plan_confirm_disconnect_reattach_then_image_only_rollback(self):
        rc,p=self.cmd(["deploy","plan"])
        self.assertEqual(rc,0,p);self.assertEqual(p["plan"]["target"]["release"],self.os.next);self.assertIn("Stops",p["plan"]["risks"][0]);self.assertEqual(self.os.runs,[])
        c=p["digest"];self.assertEqual(self.cmd(["deploy","plan","--confirm",c,"--request-id","opx"],p)[0],2)
        rc,a=self.cmd(["deploy","apply","--confirm",c,"--request-id","installed-deploy"],p)
        self.assertEqual(rc,0,a);self.assertTrue(self.os.enter.wait(10))
        self.assertEqual(self.call("show",{"id":"installed-deploy"},84)["operation_id"],a["operation_id"])
        self.os.leave.set();self.done()
        self.assertEqual(self.cmd(["deploy","apply","--confirm",c,"--request-id","installed-deploy"],p)[1]["state"],"SUCCEEDED")
        self.assertEqual(self.os.runs,["deploy"])
        ev=self.call("page",{"id":a["operation_id"],"cursor":0,"limit":20})["events"];self.assertEqual(ev[-1]["writes"],"may_resume")
        rc,r=self.cmd(["rollback","plan"]);self.assertEqual(rc,0,r);self.assertEqual(r["plan"]["target"]["release"],self.os.baseline)
        rc,b=self.cmd(["rollback","apply","--confirm",r["digest"],"--request-id","installed-rollback"],r)
        self.assertEqual(rc,0,b);self.done();self.assertEqual(self.os.runs,["deploy","rollback"])
        self.assertEqual(self.call("show",{"id":b["operation_id"]})["state"],"SUCCEEDED")
    def test_installed_tui_target_review_roles_and_no_implicit_rehearsal(self):
        u=InstalledConsoleAdapter(self.call);u.select("deploy");u.refresh()
        self.assertTrue(u.can_plan("release-rehearse"));self.assertFalse(u.can_plan("rollback"))
        rows=u.page("deploy").rows;self.assertEqual({r.key for r in rows},set(ACTIONS))
        planned=u.request_plan("deploy");self.assertIsNotNone(planned);details={r.key:r for r in u.page("confirm").rows}
        self.assertEqual(details["release"].value,self.os.next);self.assertEqual(details["pending"].value,"None")
        self.assertTrue(u.reason("YES"));self.assertFalse(u.reason(planned.phrase))
        self.assertEqual(self.cmd(["deploy","rehearse"])[0],0);self.assertEqual(self.os.runs,[])
        self.assertNotIn("release",self.roles[84])
        self.assertFalse(self.call("capabilities",uid=84)["actions"]["deploy"]["available"])
        with self.assertRaises(Blocked):self.call("plan",{"action":"deploy"},84)
    def test_wrong_action_stale_target_and_no_generic_privilege(self):
        rc,p=self.cmd(["deploy","plan"]);self.assertEqual(rc,0)
        self.assertNotEqual(self.cmd(["rollback","apply","--confirm",p["digest"],"--request-id","wrong"],p)[0],0)
        self.os.sha=self.os.next
        with self.assertRaises(Blocked):self.call("apply",{"plan":p["plan"],"request_id":"stale","confirm":p["digest"]})
        for payload in ({"verb":"peek","action":"deploy","path":"unexpected"},{"verb":"start","action":"deploy"},{"verb":"peek","action":"custom"}):
            with self.assertRaises(Blocked):broker_dispatch(Mock(),payload)
        self.assertFalse(self.os.runs)


    def recovery(self,post_boundary=True):
        # The boundary performed a single operation, then independent health readback was
        # unavailable. The issued request ID survives a client that lost the reply.
        saved=self.os.call
        flags={"outcome":"unknown","reviews":0}
        def wrapped(q):
            if q["verb"]=="status":return ({"phase":"WRITES_MAY_RESUME","writes":"may_resume"} if post_boundary else
                                           {"phase":"REHEARSING_PRIVATE_COPY","writes":"unchanged"})
            if q["verb"]=="reconcile":return False
            if q["verb"]=="no-live-effect":return False
            if q["verb"]=="review":flags["reviews"]+=1;return flags["outcome"]
            return saved(q)
        self.os.call=wrapped;self.os.leave.set()
        rc,p=self.cmd(["deploy","plan"]);self.assertEqual(rc,0)
        rc,a=self.cmd(["deploy","apply","--confirm",p["digest"],"--request-id","missing-reply"],p)
        self.assertEqual(rc,0);self.done()
        self.assertEqual(self.call("show",{"id":"missing-reply"})["state"],"RECOVERY_REQUIRED")
        return flags,a,p

    def test_operator_recheck_is_role_checked_fixed_target_and_does_not_repeat(self):
        f,a,p=self.recovery()
        self.roles[98]={"view","release"}
        for ident in ("missing-reply",a["operation_id"]):
            with self.assertRaises(Blocked):self.call("recheck-release",{"id":ident},98)
        self.assertEqual(f["reviews"],0)
        self.assertEqual(self.call("show",{"id":"missing-reply"})["state"],"RECOVERY_REQUIRED")
        for uid in (0,84,177):
            with self.assertRaises(Blocked):self.call("recheck-release",{"id":"missing-reply"},uid)
        for payload in ({"id":"missing-reply","confirm":p["digest"]},{"id":"missing-reply","ignore_health":True},{}):
            with self.assertRaises(Blocked):self.call("recheck-release",payload)
        self.assertEqual(self.cmd(["ops","recheck","missing-reply","--request-id",a["operation_id"]])[0],2)
        rc,h=self.cmd(["ops","recheck","missing-reply"]);self.assertEqual((rc,h["state"]),(6,"RECOVERY_REQUIRED"));self.assertEqual(f["reviews"],1)
        self.assertEqual(h["event"]["writes"],"may_resume")
        with self.assertRaises(Blocked):self.call("apply",{"request_id":"new-conflicting-request","confirm":p["digest"],"plan":p["plan"]})
        f["outcome"]="no-effect"
        self.assertEqual(self.cmd(["ops","recheck",a["operation_id"]])[0],6)  # Cannot downgrade a known writer boundary.
        f["outcome"]="completed"
        rc,h=self.cmd(["ops","recheck","--request-id","missing-reply"])
        self.assertEqual((rc,h["state"]),(0,"RECONCILED"));self.assertEqual(h["event"]["writes"],"may_resume")
        self.assertEqual(self.cmd(["ops","recheck",a["operation_id"]])[1]["cursor"],h["cursor"])
        self.assertEqual(f["reviews"],3);self.assertEqual(self.os.runs,["deploy"])
        self.assertEqual(self.cmd(["deploy","apply","--confirm",p["digest"],"--request-id","missing-reply"],p)[1]["state"],"RECONCILED")
        self.assertEqual(self.os.runs,["deploy"])

    def test_prewrite_resolution_and_quarantine(self):
        f,a,_=self.recovery(post_boundary=False)
        self.s.quarantined=True
        with self.assertRaises(Blocked):self.call("recheck-release",{"id":a["operation_id"]})
        self.assertEqual(f["reviews"],0);self.s.quarantined=False;f["outcome"]="no-effect"
        rc,h=self.cmd(["ops","recheck",a["operation_id"]])
        self.assertEqual((rc,h["state"]),(3,"FAILED_NO_EFFECT"));self.assertEqual(h["event"]["writes"],"unchanged")

    def test_installed_textual_recheck_by_lost_request_id(self):
        import asyncio,importlib.util
        if not importlib.util.find_spec("textual"):self.skipTest("Textual not available")
        from textual.widgets import Button
        from gfctl.tui.app import GFConsole
        f,_,_=self.recovery()
        # Even if the operation is not in the last 20 job heads, its own attached
        # verified event page must offer recheck using the lost reply's request ID.
        def old_op(v,p=None):return [] if v=="ops" else self.call(v,p)
        u=InstalledConsoleAdapter(old_op);u.attached="missing-reply";u.select("progress")
        app=GFConsole(u,start="progress",ticking=False)
        async def interact():
            async with app.run_test(size=(100,32)) as pilot:
                async def wait(until):
                    for _ in range(100):
                        if until() and not app._service_busy:return
                        await pilot.pause(.03)
                    self.fail((app.page,app.flash,u.error,u.latest,f))
                await wait(u.recovery_release)
                self.assertEqual(str(app.query_one("#primary",Button).label),"Recheck evidence")
                await pilot.click("#primary");await wait(lambda:f["reviews"]==1)
                self.assertTrue(u.recovery_release());self.assertIn("still unverified",u.error)
                self.assertIn("may have resumed",next(r.value for r in u.page("progress").rows if r.key=="writes"))
                f["outcome"]="completed"
                await pilot.pause(.4)  # Textual suppresses a second click during its active animation.
                await pilot.click("#primary");await wait(lambda:u.latest and u.latest["state"]=="RECONCILED")
                self.assertFalse(u.recovery_release())
                self.assertEqual(self.os.runs,["deploy"])
        asyncio.run(interact())


class CIEvidence(unittest.TestCase):
    def setUp(self):
        self.slot={"release":"b"*40,"ci_run_id":123}
        self.c={"format":"gfctl-release-ci/1","repository":"OlehProtsun/GF3","head_repository":"OlehProtsun/GF3","ref":"refs/heads/codex/gf3-r4-lab",
                "event":"push","workflow":installed_ci.WORKFLOW,"workflow_id":installed_ci.WORKFLOW_ID,"latest":True,"status":"completed","conclusion":"success",
                "sha":self.slot["release"],"run":123,"attempt":2}
        self.c["jobs"]=[{"name":n,**{k:self.c[k] for k in ("status","conclusion","sha","run","attempt")}} for n in sorted(JOBS)]
    def test_exact_canonical_jobs_attempt_and_sha_are_nonoptional(self):
        self.assertEqual(installed_ci.canonical(self.slot,self.c),"canonical-captured")
        for change in (lambda c:c.update(event="pull_request"),lambda c:c.update(latest=False),lambda c:c["jobs"].pop(),
                       lambda c:c["jobs"].append(c["jobs"][0]),lambda c:c["jobs"][0].update(attempt=1),
                       lambda c:c["jobs"][4].update(conclusion="skipped"),lambda c:c.update(sha="c"*40),lambda c:c.update(run=124)):
            d=deepcopy(self.c);change(d)
            with self.assertRaises(Blocked):installed_ci.canonical(self.slot,d)
    def test_test_only_cannot_enter_production_or_unenrolled_test_host(self):
        for host,scenario,iso in (("production","new","internal-only-no-shares"),("lab-a","recovery","internal-only-no-shares"),("lab-a","new","routed"),("lab-a","new","internal-only-no-shares")):
            with self.assertRaises(Blocked):installed_ci.isolated(Mock(),{"host_id":host,"scenario":scenario,"isolation":iso},self.slot,self.c,Path("unused"),{})

class RootFence(unittest.TestCase):
    def test_denied_early_peer_preflight_preserves_live_writer_and_can_prove_no_effect(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);coord=root/"coord";coord.mkdir();coord=create_lab(coord)
            edge=Boundary(open_lab(coord)["instance"])
            def observed(q):
                state=edge.call(q)
                if q["verb"]=="peek":state["target"]["from_container"]="8"*64
                return state
            srv=DurableService(coord,factory=lambda action,_:InstalledRelease(action,observed),identity=open_lab,
                               boot_id="lab-boot",authorize=lambda uid,role:True,snapshot=lambda:None)
            self.addCleanup(srv.close)
            plan=srv.plan(17,"deploy");t=plan["target"]
            old={"release":edge.baseline};new={"release":edge.next};op="d"*32
            jobs=root/"jobs";jobs.mkdir();folder=root/"primary";folder.mkdir()
            from gfctl.core import backup
            (folder/backup.DB).write_bytes(b"synthetic-size-only");(folder/backup.MEDIA).mkdir()
            h=Mock(ETC=root,RUN=root);h.datadir.return_value=folder
            h.doc.side_effect=lambda p:json.loads(p.read_bytes())
            def create(p,obj):
                with p.open("x",encoding="utf-8") as f:json.dump(obj,f)
            h.creation.side_effect=create
            h.publish.side_effect=lambda p,obj,_:p.write_text(json.dumps(obj),encoding="utf-8")
            rt=Mock(h=h,root=jobs,slots=[old,new],inflight=root/"inflight.json")
            rt.active.return_value=old;rt.signed.side_effect=lambda slot:slot
            rt.peek.side_effect=lambda action:observed({"verb":"peek","action":action})
            rt.capture.side_effect=AssertionError("private copy began before peer-policy denial")
            peer=self.enterContext(patch("gfctl.adapters.release_broker.prove_peer_policy",side_effect=Blocked("peer grant cannot be proved")))
            ctrl=Controller(rt)
            with patch("gfctl.adapters.release_broker.role"),patch("gfctl.adapters.release_broker.shared_lock",return_value=nullcontext()), \
                 patch("gfctl.adapters.release_broker.shutil.disk_usage",return_value=Mock(free=2**40)), \
                 patch("gfctl.adapters.release_broker.os.statvfs",create=True,return_value=Mock(f_favail=200000)):
                with self.assertRaisesRegex(Blocked,"peer grant cannot be proved"):
                    ctrl.apply("deploy",op,plan,digest(plan))
            peer.assert_called_once_with(op,digest(plan),rt.boot,"preflight")
            self.assertEqual(ctrl.status(op)["phase"],"APPROVED")
            self.assertTrue(ctrl.failed_without_live_effect("deploy",op,t))
            self.assertFalse(rt.inflight.exists())
            rt.capture.assert_not_called();rt.rehearsal.assert_not_called()
            h.dock.assert_not_called();h.enrolled_writer.assert_not_called()

    def maintenance_exit(self,start_writer=True):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        root=Path(tmp.name);op="a"*32;work=root/op;work.mkdir()
        h=Mock(ETC=root,RUN=root)
        h.doc.side_effect=lambda p:json.loads(p.read_bytes())
        def create(p,obj):
            with p.open("x",encoding="utf-8") as f:json.dump(obj,f)
        h.creation.side_effect=create
        h.publish.side_effect=lambda p,obj,_:p.write_text(json.dumps(obj),encoding="utf-8")
        h.observed_row.return_value={"State":{"Running":False}}
        rt=Mock(h=h,root=root,boot="current-boot",checksum="c"*64,
                inflight=root/"inflight.json",maintenance=root/"maintenance.json")
        ctrl=Controller(rt)
        schema="d"*64;ids=["migration"]
        identity={"runtime_image_id":"runtime","platform_digest":"platform"}
        manifest={"release":"b"*40,"schema_sha256":schema,"host_id":"lab-a","instance":"instance",
                  "vm_uuid":"vm","installation_id":"installed","volume_id":"vol-lab","db_inode":1,
                  "db_device":2,"volume_inode":3,"volume_device":4}
        marker={"operation":"f"*32,"boot_id":rt.boot,"set_sha256":rt.checksum,"release":manifest["release"]}
        t={**manifest,**identity,"action":"maintenance-off","from_release":manifest["release"],
           "from_container":"exact-container","boot_id":rt.boot,"set_sha256":rt.checksum,
           "before_schema":schema,"before_history":history_stamp(ids),"maintenance_sha256":digest(marker)}
        rt.active.return_value=manifest;rt.signed.return_value=manifest
        rt.live.return_value=(t["from_container"],identity,True,True)
        rt.schema.return_value=(schema,ids)
        h.image.return_value=identity;h.c_id.return_value=t["from_container"]
        approved="e"*64
        approved_at=datetime.now(timezone.utc).isoformat()
        # The operation has already opened the exact writer. Model interruption before writing terminal metadata.
        self.enterContext(patch.object(ctrl,"approval",return_value={"approval_digest":approved,"plan":{"timestamp":approved_at}}))
        self.enterContext(patch("gfctl.adapters.release_broker.profile_catalog",return_value={"migrations":[{"id":ids[0]}]}))
        self.enterContext(patch("gfctl.adapters.release_broker.synced_remove",side_effect=lambda _,p:p.unlink()))
        create(rt.maintenance,marker)
        grants=(root/"writer-boundary.json",root/"writer-permit.json")
        for grant in grants:create(grant,{"approved_plan_sha256":"prior"})
        if not start_writer:return ctrl,op,t
        create(rt.inflight,{"operation":op,"approved":approved,"boot_id":rt.boot,"release":t["from_release"],"target":t["release"]})
        expected={"approved_plan_sha256":approved,"volume_id":t["volume_id"]}
        h.writer_identity.return_value=expected
        def enroll(*_,approve):
            for grant in grants:create(grant,expected)
        h.enrolled_writer.side_effect=enroll
        ctrl.changed(op,"APPROVED")
        with patch("gfctl.adapters.release_broker.prove_peer_policy"):
            ctrl.start(t,op,approved,manifest,manifest,None,None)
        h.reset_mock()
        return ctrl,op,t

    def test_maintenance_exit_rejects_stale_consent_after_marker_episode_changes(self):
        ctrl,op,t=self.maintenance_exit(start_writer=False);rt=ctrl.rt;h=rt.h
        slot={**rt.active.return_value,"ci_run_id":123,"ci_proof_sha256":"1"*64,"catalog_sha256":"2"*64}
        rt.active.return_value=slot;rt.slots=[slot];rt.base=slot
        rt.live.return_value=(*rt.live.return_value[:2],False,False)
        rt.base_state.side_effect=lambda:Runtime.base_state(rt)
        rt.peek.side_effect=lambda action:Runtime.peek(rt,action)
        coord=rt.root/"coord";coord.mkdir();root=create_lab(coord)
        slot["instance"]=open_lab(root)["instance"]
        def entry(request):return rt.peek(request["action"])
        service=DurableService(root,factory=lambda action,_:InstalledRelease(action,entry),identity=open_lab,
                               boot_id=rt.boot,authorize=lambda uid,role:True,snapshot=lambda:None)
        self.addCleanup(service.close)
        with patch("gfctl.adapters.installed_ci.verify_slot",return_value="canonical-captured"), \
             patch("gfctl.adapters.release_runtime.profile",return_value={}), \
             patch("gfctl.adapters.release_runtime.migrations.plan",return_value={"eligible":True,"risk":"N","pending":[]}), \
             patch("gfctl.adapters.release_broker.shared_lock",return_value=nullcontext()), \
             patch("gfctl.adapters.release_broker.role"):
            state=rt.peek("maintenance-off")
            plan=service.plan(17,"maintenance-off")
            self.assertEqual(plan["target"]["maintenance_sha256"],t["maintenance_sha256"])
            marker={**h.doc(rt.maintenance),"operation":"9"*32}
            rt.maintenance.write_text(json.dumps(marker),encoding="utf-8")
            self.assertEqual(rt.peek("maintenance-off"),{**state,"target":{**state["target"],"maintenance_sha256":digest(marker)}})
            h.reset_mock()
            with self.assertRaisesRegex(Blocked,"live target differs"):
                ctrl.apply("maintenance-off",op,plan,digest(plan))
            self.assertFalse(rt.inflight.exists())
            h.creation.assert_not_called();h.dock.assert_not_called();rt.app_run.assert_not_called()

    def test_maintenance_exit_review_recovers_missing_receipt_without_starting_writer(self):
        for marker_removed in (False,True):
            with self.subTest(marker_removed=marker_removed):
                ctrl,op,t=self.maintenance_exit();rt=ctrl.rt;work=ctrl.job(op)
                if marker_removed:rt.maintenance.unlink()
                self.assertFalse(ctrl.reconcile("maintenance-off",op,t))
                self.assertEqual(ctrl.review("maintenance-off",op,t),"completed")
                self.assertTrue(ctrl.reconcile("maintenance-off",op,t))
                receipt=rt.h.doc(work/"complete.json")
                self.assertEqual(receipt["target"],t)
                self.assertEqual(receipt["result"]["container_id"],t["from_container"])
                self.assertTrue(receipt["result"]["writes_may_resume_recorded"])
                self.assertFalse(rt.inflight.exists());self.assertFalse(rt.maintenance.exists())
                rt.h.dock.assert_not_called();rt.h.enrolled_writer.assert_not_called();rt.app_run.assert_not_called()

    def test_maintenance_exit_review_rejects_mismatched_evidence(self):
        for evidence,key in (("start-intent.json","approved"),("start-intent.json","boot_id"),("start-intent.json",None),
                             ("inflight.json","operation"),("writer-permit.json","approved_plan_sha256"),
                             ("maintenance.json","operation"),("signed-volume","db_inode"),
                             ("live-container",None),("history",None),("state.json","utc"),
                             ("checkpoint-08-writes_may_resume.json",None)):
            with self.subTest(evidence=evidence,key=key):
                ctrl,op,t=self.maintenance_exit();rt=ctrl.rt;h=rt.h;work=ctrl.job(op)
                if evidence=="signed-volume":rt.signed.return_value={**rt.signed.return_value,key:999}
                elif evidence=="live-container":rt.live.return_value=("foreign",*rt.live.return_value[1:])
                elif evidence=="history":rt.schema.return_value=(t["schema_sha256"],["other"])
                else:
                    path=(work if evidence in ("start-intent.json","state.json","checkpoint-08-writes_may_resume.json") else rt.root)/evidence
                    if key is None:path.unlink()
                    else:path.write_text(json.dumps({**h.doc(path),key:"foreign"}),encoding="utf-8")
                self.assertEqual(ctrl.review("maintenance-off",op,t),"unknown")
                self.assertTrue(rt.inflight.is_file());self.assertTrue(rt.maintenance.is_file())
                self.assertFalse((work/"complete.json").exists())
                h.creation.assert_not_called();h.publish.assert_not_called()
                h.dock.assert_not_called();h.enrolled_writer.assert_not_called();rt.app_run.assert_not_called()

    def test_denied_peers_preserve_writer_grants_and_block_start(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);op="a"*32;work=root/op;work.mkdir()
            boundary=root/"writer-boundary.json";permit=root/"writer-permit.json"
            for receipt in (boundary,permit):receipt.write_bytes(b'{"boot_id":"prior"}')
            h=Mock(ETC=root,RUN=root)
            h.doc.side_effect=lambda p:json.loads(p.read_bytes())
            h.observed_row.return_value={"State":{"Running":False}}
            peer=self.enterContext(patch("gfctl.adapters.release_broker.prove_peer_policy",side_effect=ValueError("unexpected account privilege")))
            h.dock.side_effect=AssertionError("unexpected Docker call")
            rt=Mock(h=h,root=root);ctrl=Controller(rt)
            old={"release":"a"*40};new={"release":"b"*40}
            manifest={"release":new["release"],"volume_id":"vol-lab"}
            rt.signed.return_value=manifest
            with patch("gfctl.adapters.release_broker.synced_remove",side_effect=lambda _,p:p.unlink()):
                with self.assertRaisesRegex(ValueError,"unexpected account privilege"):
                    ctrl.start({"action":"deploy"},op,"c"*64,old,new,{},{})
            rt.signed.assert_called_once_with(new)
            peer.assert_called_once_with(op,"c"*64,rt.boot,"grant")
            self.assertEqual(boundary.read_bytes(),b'{"boot_id":"prior"}')
            self.assertEqual(permit.read_bytes(),b'{"boot_id":"prior"}')
            self.assertFalse(list(work.iterdir()))
            h.creation.assert_not_called();h.publish.assert_not_called()
            h.enrolled_writer.assert_not_called();h.dock.assert_not_called()

    def test_root_checkpoints_never_overwrite_an_intent(self):
        with tempfile.TemporaryDirectory() as td:
            r=Path(td);op="a"*32;(r/op).mkdir()
            def create(p,o):
                with p.open("x") as f:json.dump(o,f)
            h=Mock();h.doc=lambda p:json.loads(p.read_bytes());h.creation=create;h.publish=lambda p,o,m:p.write_text(json.dumps(o))
            rt=Mock();rt.h=h;rt.root=r;ctrl=Controller(rt)
            ctrl.changed(op,"APPROVED");ctrl.changed(op,"SCHEMA_WRITE_BOUNDARY","unknown");ctrl.changed(op,"WRITES_MAY_RESUME","may_resume")
            with self.assertRaises(Blocked):ctrl.changed(op,"APPROVED")
            self.assertEqual(len(list((r/op).glob("checkpoint-*.json"))),3);self.assertEqual(ctrl.status(op)["writes"],"may_resume")
            with self.assertRaises(Blocked):ctrl.job("../bad")
    def test_newer_history_never_becomes_image_rollback(self):
        rt=Runtime.__new__(Runtime);rt.h=Mock();rt.base={"host_id":"lab-a"};rt.slots=[{"release":"A","schema_sha256":"a"*64,"catalog_sha256":"b"*64},
                    {"release":"B","rollback_compatible":True,"schema_sha256":"c"*64,"catalog_sha256":"d"*64}]
        state=(rt.slots[1],"r",{},True,True,False,"c"*64,["first","newer"],"canonical-captured",{})
        with patch("gfctl.adapters.installed_ci.verify_slot",return_value="canonical-captured"),patch("gfctl.adapters.release_runtime.profile",return_value={}),patch("gfctl.adapters.release_runtime.migrations.plan",return_value={"eligible":True,"risk":"N"}):
            with self.assertRaisesRegex(Blocked,"never restore"):rt.peek("rollback",state)
        rt.h.image.assert_not_called()
