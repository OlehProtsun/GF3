"""Independent contract tests. Mock admissions are NOT installed GF3 qualification."""
import contextlib
import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import build
import client
import installer
import payload
import slots


def miniature(source="a"*40, extra_core=None, dependency_edit=None):
    """Fixed names but tiny artificial wheels; this does not certify real dependencies."""
    base={"gfctl/cli/__init__.py":b"","gfctl/tui/installed.py":b"",**(extra_core or {})}
    core="gfctl-2.0.0-py3-none-any.whl"
    files={"assets/gfctl":b"#!/bin/sh\nexit 1\n","assets/client.py":b"# test\n",
           "assets/run-verified":b"# test\n","assets/README.uk.md":b"test\n",
           "deploy/bootstrap/controller.py":b"# test\n","deploy/bootstrap/worker@.service":b"[Unit]\n",
           "wheels/"+core:build.zipbytes(base)}
    lock=[]
    for i,name in enumerate(["textual",*[f"project{x}" for x in range(8)]]):
        b=build.zipbytes({name+"/__init__.py":str(i).encode()})
        lock.append(name+"==1.0 --hash=sha256:"+payload.sha(b))
        files["wheels/"+name+"-1.0-py3-none-any.whl"]=b
    files["assets/requirements-tui.lock"]=("\n".join(lock)+"\n").encode()
    if dependency_edit: dependency_edit(files)
    manifest={"format":1,"kind":"GF3-R4-OPERATOR-LAB","source":source,"core_wheel":core,
              "hashes":{n:payload.sha(b) for n,b in files.items()},"bootstrap":"not invoked","production":False}
    return build.zipbytes({**files,"bundle.json":payload.compact(manifest)})


def admission():
    return {"vm":{"machine":"2"*64,"not_after":1300},"witness":{"expires":1290,"issued":1000,
            "schema":"20261218000000_Base"},"v1":{"active":{"sha":"a"*40},"app":{"health":"healthy"},
            "proxy":{"image":"sha256:"+"4"*64},"guard":{"gf3-guard.timer":{"active":True}}}}


class ManifestTests(unittest.TestCase):
    def test_exact_package_requires_core_tui_and_bootstrap(self):
        manifest,files=payload.unpack(miniature())
        self.assertIn("lib/gfctl/cli/__init__.py",files)
        self.assertIn("deploy/bootstrap/worker@.service",files)
        self.assertEqual(len([s for s in files if s.startswith("wheels/")]),10)
        self.assertFalse(manifest["production"])

    def test_reject_member_corruption_even_with_valid_container(self):
        raw=payload.files(miniature(),2**20,100);raw["assets/client.py"]+=b"x"
        with self.assertRaisesRegex(payload.Refused,"receipt"):payload.unpack(build.zipbytes(raw))

    def test_changed_dependency_still_fails_after_making_new_manifest(self):
        edit=lambda f:f.update({"wheels/textual-1.0-py3-none-any.whl":build.zipbytes({"textual/__init__.py":b"1"})})
        with self.assertRaisesRegex(payload.Refused,"offline wheel"):payload.unpack(miniature(dependency_edit=edit))

    def test_extra_dependency_refused(self):
        edit=lambda f:f.update({"wheels/extra-1.0-py3-none-any.whl":b"extra"})
        with self.assertRaisesRegex(payload.Refused,"offline wheel"):payload.unpack(miniature(dependency_edit=edit))

    def test_missing_dependency_refused(self):
        with self.assertRaisesRegex(payload.Refused,"offline wheel"):
            payload.unpack(miniature(dependency_edit=lambda f:f.pop("wheels/textual-1.0-py3-none-any.whl")))

    def test_pure_wheel_never_installs_startup_or_native_or_escape(self):
        for name in ("local.pth","vendor/sitecustomize.py","foo.data/x","pkg.ext.pyd","../out","/out","a//b"):
            with self.subTest(name=name),self.assertRaises(payload.Refused):payload.unpack(miniature(extra_core={name:b"x"}))

    def test_fail_closed_symlink_and_case_duplicates(self):
        a=io.BytesIO()
        with zipfile.ZipFile(a,"w") as archive:
            link=zipfile.ZipInfo("trick");link.create_system=3;link.external_attr=(stat.S_IFLNK|0o777)<<16
            archive.writestr(link,"target")
        for b in (a.getvalue(),build.zipbytes({"READ":"a".encode(),"read":b"b"})):
            with self.assertRaises(payload.Refused):payload.files(b,1024,10)

    def test_case_collisions_across_wheels_refused(self):
        with self.assertRaises(payload.Refused):payload.unpack(miniature(extra_core={"TeXtUaL/__init__.py":b"x"}))

    def test_denies_invalid_ttl_and_untrusted_state(self):
        a=admission()
        with self.assertRaisesRegex(payload.Refused,"time bound"):
            slots.plan(Path("not-used"),miniature(),a,"place",1121,1000,lambda p:b"")
        with mock.patch.object(slots,"current",return_value=(None,None)):
            doc=slots.plan(Path("not-used"),miniature(),a,"place",1100,1000,lambda p:b"")
        self.assertFalse(any(doc[k] for k in ("service_start","writer_activation","database_restore","v1_replacement")))
        self.assertEqual(doc["v1_snapshot"]["at"],1000)

    def test_inactive_client_is_not_a_live_metric(self):
        a=admission()
        with mock.patch.object(slots,"current",return_value=(None,None)):
            p=slots.plan(Path("."),miniature(),a,"place",1100,1000,lambda p:b"")
        out=io.StringIO()
        with contextlib.redirect_stdout(out):
            rc=client.observation(["--json","status"],{"source":"a"*40},{"v1_snapshot":p["v1_snapshot"]},"unavailable")
        result=json.loads(out.getvalue());self.assertEqual(rc,0)
        self.assertFalse(result["writer_connected"]);self.assertFalse(result["live"])
        self.assertIn("CPU",result["unknown_live"])

    def test_build_rejects_symbolic_git_reference(self):
        with self.assertRaisesRegex(ValueError,"exact commit"):build.raw(Path("."),"HEAD")


class InteractivePlacementTests(unittest.TestCase):
    def setUp(self):
        self.body=miniature()
        self.package=Path("gfctl-r4.pyz")
        self.profile=mock.Mock(HOME=Path("operator"))
        self.profile.inspect_v1.return_value=admission()
        self.small=mock.Mock(return_value=b"signature")
        self.apply=self.enterContext(mock.patch.object(slots,"apply",return_value={"result":"TOOL_PLACED"}))
        self.current=self.enterContext(mock.patch.object(slots,"current",return_value=(None,None)))
        self.enterContext(mock.patch.object(installer.time,"time",return_value=1000))
        self.output=io.StringIO()
        self.output.isatty=lambda:True
        self.enterContext(contextlib.redirect_stdout(self.output))
        self.enterContext(contextlib.redirect_stderr(io.StringIO()))

    def install(self,typed,tty=True):
        terminal=io.StringIO(typed)
        terminal.isatty=lambda:tty
        with mock.patch.object(sys,"stdin",terminal):
            installer.observe_install(self.package,self.body,self.profile,slots,self.small)

    def test_exact_interactive_approval_dispatches_existing_transaction(self):
        plan=installer.plan_for(self.profile,slots,self.body,"place")
        self.install(plan["approval"]+"\n")
        rows=[json.loads(line) for line in self.output.getvalue().splitlines()]
        self.assertEqual(rows,[plan,{"result":"TOOL_PLACED"}])
        self.apply.assert_called_once_with(self.profile.HOME,self.body,b"signature","place",
                                           plan["expires"],plan["approval"],installer.time.time,
                                           self.profile.inspect_v1,self.profile.release)

    def test_no_mutation_for_missing_incorrect_or_noninteractive_approval(self):
        for typed,tty in (("",True),("\n",True),("f"*64+"\n",True),("f"*64+"\n",False)):
            with self.subTest(typed=typed,tty=tty),self.assertRaises(payload.Refused):
                self.install(typed,tty)
        self.apply.assert_not_called()
        self.small.assert_not_called()

    def test_preflight_refusal_stops_before_prompt_or_mutation(self):
        self.profile.inspect_v1.side_effect=payload.Refused("restore evidence missing")
        with self.assertRaisesRegex(payload.Refused,"restore evidence missing"):
            self.install("f"*64+"\n")
        self.assertEqual(self.output.getvalue(),"")
        self.apply.assert_not_called()


@unittest.skipUnless(sys.platform=="linux" and os.geteuid()==0 if hasattr(os,"geteuid") else False,
                     "uses real Linux flock, ownership, atomic pointer and fsync; requires isolated root")
class RootSlotTests(unittest.TestCase):
    def setUp(self):
        # Trusted parents are required by the product; a world-writable /tmp
        # must never be treated as a protected operator installation prefix.
        self.tmp=tempfile.TemporaryDirectory(prefix=".gfctl-slot-test-",dir=Path.home())
        self.addCleanup(self.tmp.cleanup);self.base=Path(self.tmp.name);self.home=self.base/"operator"
        self.pack=miniature();self.clock=lambda:1000
        self.v1=self.base/"unchanged-v1";self.v1.write_bytes(b"v1-nonempty-test-bytes")
        self.files=set(self.base.iterdir())
        self.load=lambda p:p.read_bytes()
        self.admit=lambda _:admission()

    def action(self,action,body=None):
        body=body or self.pack
        plan=slots.plan(self.home,body,admission(),action,1100,1000,self.load)
        key=payload.sha(payload.compact(plan))
        result=slots.apply(self.home,body,b"unit-sig",action,1100,key,self.clock,self.admit,self.load)
        self.assertEqual(self.v1.read_bytes(),b"v1-nonempty-test-bytes")
        return key,result

    def test_first_install_repeat_fresh_plan_and_withdraw(self):
        approval,result=self.action("place")
        self.assertEqual(result["result"],"TOOL_PLACED")
        repeat=slots.apply(self.home,self.pack,b"unit-sig","place",1100,approval,self.clock,self.admit,self.load)
        self.assertEqual(repeat["result"],"ALREADY_APPLIED")
        self.assertEqual(self.action("place")[1]["result"],"NO_CHANGE")
        self.assertEqual(self.action("tool-rollback")[1]["result"],"TOOL_WITHDRAWN_USE_UNCHANGED_V1")
        self.assertIsNone(slots.current(self.home)[1]["slot"])
        self.assertEqual(set(self.base.iterdir()),self.files|{self.home})

    def test_new_candidate_and_tool_rollback_select_previous_exact_slot(self):
        self.action("place");self.action("place",miniature("b"*40))
        _,r=self.action("tool-rollback",miniature("b"*40))
        self.assertEqual(r["slot"],payload.sha(self.pack))
        self.assertEqual(slots.current(self.home)[1]["source"],"a"*40)

    def test_uninstall_after_upgrade_really_removes_current_runnable_command(self):
        self.action("place"); upgraded=miniature("b"*40);self.action("place",upgraded)
        self.action("tool-rollback",upgraded)
        approval,r=self.action("uninstall",upgraded)
        self.assertEqual(r["result"],"TOOL_UNINSTALLED")
        self.assertFalse((self.home/"current/gfctl").exists());self.assertFalse((self.home/"current/client.py").exists())
        gen,s=slots.current(self.home);slots.validate_current(self.home,gen,s,self.load)
        self.assertIsNone(s["slot"]);self.assertEqual({p.name for p in (self.home/gen).iterdir()},{"state.json"})
        self.assertTrue((self.home/("slot-"+payload.sha(self.pack))/"tool.pyz").is_file())
        same=slots.apply(self.home,upgraded,b"unit-sig","uninstall",1100,approval,self.clock,self.admit,self.load)
        self.assertEqual(same["result"],"ALREADY_APPLIED");self.assertEqual(self.action("uninstall",upgraded)[1]["result"],"NO_CHANGE")
        self.assertEqual(self.action("place",upgraded)[1]["result"],"TOOL_PLACED");self.assertTrue((self.home/"current/gfctl").is_file())

    def test_explicit_uninstall_removes_legacy_initial_withdrawal_stub(self):
        self.action("place");self.action("tool-rollback")
        self.assertTrue((self.home/"current/gfctl").is_file())
        _,r=self.action("uninstall")
        self.assertEqual(r["result"],"TOOL_UNINSTALLED");self.assertFalse((self.home/"current/gfctl").exists())
        gen,st=slots.current(self.home);slots.validate_current(self.home,gen,st,self.load)
        self.assertEqual(st["previous"],payload.sha(self.pack));self.assertEqual(self.action("uninstall")[1]["result"],"NO_CHANGE")

    def test_uninstall_on_absent_tool_never_creates_anything(self):
        self.assertEqual(self.action("uninstall")[1]["result"],"NO_CHANGE");self.assertFalse(self.home.exists())

    def test_changes_during_staging_are_not_published(self):
        p=slots.plan(self.home,self.pack,admission(),"place",1100,1000,self.load)
        count=0
        def drift(_):
            nonlocal count
            count+=1;a=admission()
            if count>=3:a["v1"]["app"]["health"]="starting"
            return a
        with self.assertRaisesRegex(payload.Refused,"baseline changed"):
            slots.apply(self.home,self.pack,b"unit-sig","place",1100,payload.sha(payload.compact(p)),self.clock,drift,self.load)
        self.assertEqual(slots.current(self.home),(None,None));self.assertEqual(self.v1.read_bytes(),b"v1-nonempty-test-bytes")

    def test_invalid_confirmation_does_not_create_directory(self):
        with self.assertRaisesRegex(payload.Refused,"consent"):
            slots.apply(self.home,self.pack,b"unit-sig","place",1100,"1"*64,self.clock,self.admit,self.load)
        self.assertFalse(self.home.exists())

    def test_unmanaged_foreign_additions_and_changed_old_files_refuse(self):
        self.action("place");p=self.home/"foreign";p.write_bytes(b"old operator")
        with self.assertRaisesRegex(payload.Refused,"unknown placement"):slots.current(self.home)
        p.unlink();gen,s=slots.current(self.home)
        bad=self.home/("slot-"+s["slot"])/"gfctl";bad.chmod(0o600);bad.write_bytes(b"changed")
        with self.assertRaisesRegex(payload.Refused,"slot bytes"):slots.validate_current(self.home,gen,s,self.load)



class ProductionObserverLauncherTests(unittest.TestCase):
    """Selected-generation launcher tests with a synthetic ownership/placement fixture."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="gfctl-placement-route-")
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.home = base / "tool"
        self.generation = "gen-" + "7" * 64
        self.slot = "8" * 64
        selected = self.home / self.generation
        selected.mkdir(parents=True)
        self.pointer = self.home / "current"
        self.entry = selected / "client.py"
        self.entry.write_bytes((ROOT / "client.py").read_bytes())
        self.state = selected / "state.json"
        self.state.write_text(json.dumps({"slot": self.slot, "source": "a" * 40, "machine": "2" * 64,
            "v1_snapshot": {"at": 1000, "release": "b" * 40, "app_health": "healthy"}}), encoding="utf-8")
        toolslot = self.home / ("slot-" + self.slot)
        (toolslot / "lib").mkdir(parents=True)
        (toolslot / "package.json").write_text(json.dumps({"sha256": self.slot, "source": "a" * 40,
                                                            "production": False}), encoding="utf-8")
        self.wheel = toolslot / "wheels" / "gfctl-2.0.0-py3-none-any.whl"
        self.wheel.parent.mkdir()
        self.wheel.write_bytes(b"synthetic-LAB-wheel")
        self.v1 = base / "gfctl-v1"
        self.v1.write_bytes(b"unchanged-v1")
        self.enterContext(mock.patch.object(client, "HOME", self.home))
        self.enterContext(mock.patch.object(client, "__file__", str(self.entry)))
        self.enterContext(mock.patch.object(client, "safe", side_effect=lambda path, directory=False: path))
        self.enterContext(mock.patch.object(client, "os", mock.Mock(readlink=lambda path: self.generation)))
        real_lstat = Path.lstat
        self.enterContext(mock.patch.object(Path, "lstat", lambda p: (mock.Mock(st_mode=stat.S_IFLNK, st_uid=0)
                                                                     if p == self.pointer else real_lstat(p))))
        self.system = mock.Mock(flags=mock.Mock(isolated=True, no_site=True, dont_write_bytecode=True), path=[])
        self.enterContext(mock.patch.object(client, "sys", self.system))
        # Consume the exact checked-out core CLI under the existing clean test interpreter.
        self.enterContext(mock.patch.object(sys, "path", [str(ROOT.parent / "gfctl"), *sys.path]))
        self.managed = self.enterContext(mock.patch.object(client, "authorize", side_effect=ValueError("no managed permit")))
        self.worker = self.enterContext(mock.patch("gfctl.cli.service_call",
                                                  side_effect=AssertionError("observer reached LAB worker")))
        self.observe = self.enterContext(mock.patch("gfctl.adapters.production_observer.observe"))

    def invoke(self, *args):
        self.system.argv = [str(self.entry), *args]
        capture = io.StringIO()
        with contextlib.redirect_stdout(capture), contextlib.redirect_stderr(io.StringIO()):
            rc = client.main()
        return rc, json.loads(capture.getvalue()) if capture.getvalue() else None

    def test_exact_observer_route_does_not_read_managed_admission_or_worker(self):
        self.observe.return_value = {"schema_version": 2, "kind": "ProductionObservation",
                                     "environment": "production", "state": "partial", "mutation_authorized": False}
        rc, view = self.invoke("production", "status", "--json")
        self.assertEqual((rc, view["kind"], view["state"]), (7, "ProductionObservation", "partial"))
        self.assertFalse(view["mutation_authorized"])
        self.observe.assert_called_once_with()
        self.managed.assert_not_called()
        self.worker.assert_not_called()
        self.assertEqual(self.v1.read_bytes(), b"unchanged-v1")

    def test_refused_observer_returns_core_error_without_v1_fallback(self):
        from gfctl.core.lab import Blocked
        self.observe.side_effect = Blocked("no current independently signed production observation admission")
        rc, view = self.invoke("production", "status", "--json")
        self.assertEqual((rc, view["code"]), (3, 3))
        self.assertIn("independently signed", view["error"])
        self.assertNotIn("last_witness", view)
        self.assertNotIn("signals", view)
        self.managed.assert_not_called()
        self.worker.assert_not_called()

    def test_malformed_production_forms_do_not_reach_either_authority(self):
        for args in (("production", "status"), ("production", "deploy", "--json"),
                     ("production", "status", "--json", "--json"), ("--json", "production", "status"),
                     ("production", "status", "--json", "--service"),
                     ("production", "status", "--json", "--lab", "x"),
                     ("production", "status", "--json", "--host", "lab-a"),
                     ("production", "status", "--json", "--confirm", "0" * 64)):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, "production status --json"):
                self.invoke(*args)
        self.observe.assert_not_called()
        self.managed.assert_not_called()
        self.worker.assert_not_called()

    def test_v1_snapshot_and_existing_managed_route_keep_their_own_gates(self):
        rc, view = self.invoke("status", "--json")
        self.assertEqual(rc, 0)
        self.assertFalse(view["live"])
        self.assertFalse(view["writer_connected"])
        self.assertEqual(view["last_witness"]["release"], "b" * 40)
        with self.assertRaisesRegex(ValueError, "no managed permit"):
            self.invoke("deploy", "apply", "--json")
        self.observe.assert_not_called()
        self.worker.assert_not_called()

        self.managed.side_effect = None
        self.managed.return_value = {"core_wheel_sha256": payload.sha(self.wheel.read_bytes())}
        with mock.patch("gfctl.cli.main", return_value=0) as operator:
            self.assertEqual(self.invoke("ops", "show", "production", "--json")[0], 0)
        operator.assert_called_once_with(["--service", "ops", "show", "production", "--json"])
        self.assertEqual(self.v1.read_bytes(), b"unchanged-v1")

    def test_withdrawn_slot_never_reaches_observer(self):
        self.state.write_text('{"slot":null}', encoding="ascii")
        with self.assertRaisesRegex(ValueError, "v2 withdrawn"):
            self.invoke("production", "status", "--json")
        self.observe.assert_not_called()
        self.worker.assert_not_called()
if __name__=="__main__":unittest.main()
