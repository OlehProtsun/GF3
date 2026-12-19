import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from gfctl.adapters.channel import dispatch
from gfctl.contracts import Invalid, digest, utc, validate
from gfctl.core.engine import Engine, FixtureAdapter, unknown_snapshot
from gfctl.core.lab import Blocked, Recovery, atomic_json, create_lab, read_private
from gfctl.core.locks import acquire, conflicts
from gfctl.rescue import rescue


class CoreTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=create_lab(Path(self.temp.name))
        self.e=Engine(self.root)

    def approved(self,plan=None,req="r1"):
        p=plan or self.e.make_plan("app-start")
        return self.e.apply(p,request_id=req,consent_digest=digest(p))

    def test_view_and_plan_do_not_write(self):
        def files():
            return {p.relative_to(self.root):(p.stat().st_mtime_ns,p.read_bytes()) for p in self.root.rglob("*") if p.is_file()}
        before=files()
        self.e.make_plan("app-start"); self.e.snapshot(); self.e.history()
        self.assertEqual(before,files())

    def test_idempotent_request_and_one_time_consent(self):
        p=self.e.make_plan("app-restart"); first=self.approved(p)
        self.assertEqual(first,self.approved(p))
        self.assertEqual([x["phase"] for x in self.e.events("r1")],["intent","succeeded"])
        self.assertEqual([x["seq"] for x in self.e.events(first["operation_id"])],[1,2])
        with self.assertRaises(Blocked): self.approved(p,"r2")
        other=self.e.make_plan("app-stop")
        with self.assertRaises(Blocked): self.approved(other,"r1")
        self.assertEqual(1,self.e.adapter.observe()["generation"])

    def test_different_sessions_use_existing_plan_once(self):
        p=self.e.make_plan("app-start")
        q=Engine(self.root).make_plan("app-stop")
        self.approved(p)
        with self.assertRaises(Blocked): self.approved(q,"another")
        self.assertEqual("running",self.e.adapter.observe()["app"])

    def test_forged_target_consent_or_unknown_profile(self):
        p=self.e.make_plan("app-start")
        with self.assertRaises(Blocked): self.e.apply(p,request_id="r",consent_digest="wrong")
        with self.assertRaises(Blocked): self.e.apply(p,request_id="r",consent_digest=digest(p),actor="different")
        p["target"]["state"]="arbitrary"
        with self.assertRaises(Blocked): self.approved(p)
        marker=read_private(self.root/".gfctl-lab.json")
        atomic_json(self.root/".gfctl-lab.json",{**marker,"legacy_executor":"unknown"})
        with self.assertRaises(Blocked): self.e.make_plan("app-start")

    def test_stale_future_and_new_major(self):
        p=self.e.make_plan("app-start")
        old=utc(p["timestamp"]); self.e.clock=lambda:old+timedelta(days=1)
        with self.assertRaises(Blocked): self.approved(p)
        self.e.clock=lambda:old-timedelta(seconds=1)
        with self.assertRaises(Blocked): self.approved(p)
        p["schema_version"]=9
        with self.assertRaises(Invalid): self.approved(p)
        with self.assertRaises(Blocked): self.e.make_plan("shutdown")

    def test_lost_response_and_reboot_reconcile_without_replay(self):
        class Lost(FixtureAdapter):
            def execute(inner,*args):
                super(Lost,inner).execute(*args)
                raise OSError("simulated acknowledgement loss")
        self.e=Engine(self.root,adapter=Lost(self.root),boot_id="boot-a")
        p=self.e.make_plan("app-start")
        with self.assertRaises(Recovery): self.approved(p)
        self.e=Engine(self.root,adapter=Lost(self.root),boot_id="boot-b")
        out=self.approved(p)
        self.assertEqual(("reconciled","boot-b"),(out["phase"],out["boot_id"]))
        self.assertEqual(1,self.e.adapter.observe()["generation"])

    def test_enospc_before_intent_has_no_side_effect(self):
        p=self.e.make_plan("app-start")
        with patch("gfctl.core.journal.append",side_effect=sqlite3.OperationalError("disk is full")):
            with self.assertRaises(Recovery): self.approved(p)
        self.assertEqual(0,self.e.adapter.observe()["generation"])
        self.assertEqual([],self.e.history())

    def test_external_failure_without_readback_never_retries(self):
        class Broken(FixtureAdapter):
            def execute(inner,*args): raise OSError("simulated")
        self.e=Engine(self.root,adapter=Broken(self.root))
        p=self.e.make_plan("app-start")
        with self.assertRaises(Recovery): self.approved(p)
        with self.assertRaises(Recovery): self.approved(p)
        with self.assertRaises(Recovery): self.approved(self.e.make_plan("app-stop"),"r2")

    def test_bad_chain_or_version_stops_and_rescue_reads_without_imports(self):
        p=self.e.make_plan("app-start"); self.approved(p)
        with closing(sqlite3.connect(self.root/"operations.sqlite")) as c,c:
            c.execute("UPDATE events SET checksum='damaged' WHERE seq=1")
        with self.assertRaises(Recovery): self.e.history()
        self.assertEqual("recovery-required",rescue(self.root)["state"])

    def test_version_read_and_mutation_boundaries(self):
        with closing(sqlite3.connect(self.root/"operations.sqlite")) as c,c: c.execute("PRAGMA user_version=1")
        self.assertEqual([],self.e.history())
        with self.assertRaises(Recovery): self.approved()
        with closing(sqlite3.connect(self.root/"operations.sqlite")) as c,c: c.execute("PRAGMA user_version=99")
        with self.assertRaises(Recovery): self.e.history()
        self.assertEqual("recovery-required",rescue(self.root)["state"])

    def test_conflicts_and_independent_transfer(self):
        actions=("deploy","backup","restore","rollback","cleanup","maintenance","self-update","guard","certbot","timer","app-restart","reboot","offsite-upload")
        for a in actions:
            for b in actions:
                self.assertEqual(conflicts(a,b),conflicts(b,a))
                with acquire(self.root,a):
                    if conflicts(a,b):
                        with self.assertRaises(Blocked):
                            with acquire(self.root,b): pass
                    else:
                        with acquire(self.root,b): pass
        with acquire(self.root,"guard"):
            self.assertEqual(rescue(self.root)["locks"]["advisory"]["proxy-guard.lock"],"busy")
        self.assertTrue(conflicts("deploy","guard"))
        self.assertFalse(conflicts("deploy","offsite-upload"))

    def test_channel_authentication_and_protocol(self):
        def call(proto,verb,body,uid=1000):
            return dispatch(self.e,{"protocol":proto,"verb":verb,"payload":body},uid,[1000])
        self.assertEqual("StatusSnapshot",call(1,"snapshot",{})["kind"])
        for proto,verb,body,uid in ((1,"plan",{"action":"app-start"},1000),(2,"snapshot",{},2000),
              (2,"plan",{"action":"app-start","path":"not permitted"},1000),(3,"snapshot",{},1000)):
            with self.assertRaises(Blocked): call(proto,verb,body,uid)
        p=call(2,"plan",{"action":"app-start"})
        self.assertEqual("uid-1000",p["consent"]["actor"])
        self.assertEqual("succeeded",call(2,"apply",{"plan":p,"request_id":"r","confirm":digest(p)})["phase"])

    def test_unknown_not_falsified_as_zero(self):
        d=unknown_snapshot(); d["signals"]["health"]["value"]=0
        with self.assertRaises(Invalid): validate(d)
