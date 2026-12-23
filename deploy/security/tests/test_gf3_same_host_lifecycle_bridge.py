"""Verify the completed private lease against the unchanged native lifecycle adapter; never invoke Docker."""

from contextlib import contextmanager
import copy
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_gf3_same_host_control as fixture

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools/gfctl"))
from gfctl.adapters import single_host_lifecycle as native
from gfctl.adapters import single_host_lifecycle_control as bridge
from gfctl.core.lab import Blocked, Recovery


ctl = fixture.c
ORIGINAL = native.apply
STARTED = "2026-12-22T13:00:00.123456789Z"
AFTER = "2026-12-22T13:01:00.123456789Z"


@unittest.skipUnless(ctl is not None, "Linux same-host lock proof")
class LifecycleBridgeTest(unittest.TestCase):
    write_private = staticmethod(fixture.ControlTest.write_private)
    plan = fixture.ControlTest.plan
    switch = fixture.ControlTest.switch
    enter_v2 = fixture.ControlTest.enter_v2

    def setUp(self):
        fixture.ControlTest.setUp(self)
        self.live = {"boot": fixture.BOOT, "container": "2" * 64, "image": "sha256:" + "3" * 64,
                     "revision": "4" * 40, "mount_dev": 9, "mount_ino": 10, "db_dev": 9, "db_ino": 11,
                     "restart_policy": "unless-stopped", "state": "running", "started_at": STARTED}
        self.calls = []
        self.evidence = []
        self.error = None
        self.after_extra = {}
        self.live_patch = self.enterContext(patch.object(native, "read_current", side_effect=lambda: dict(self.live)))
        self.enterContext(patch.object(native, "os", SimpleNamespace(geteuid=lambda: 0)))
        self.enterContext(patch.object(native, "apply", side_effect=self.run_native))

    def assert_lock_held(self):
        for path in (self.legacy_prepare, self.legacy_deploy):
            with self.assertRaisesRegex(ctl.Refused, "busy"):
                with ctl.locked(path, self.uid):
                    self.fail("lock released before native lifecycle completed")

    def proof(self, plan, current, phase):
        self.assert_lock_held()
        self.assertEqual(self.live, current)
        self.evidence.append(phase)
        return {"kind": bridge.PROOF_KIND, "phase": phase, "boot": current["boot"],
                "native_sha256": native.digest(plan), "state_sha256": native.digest(current),
                "container": current["container"], "image": current["image"], "revision": current["revision"],
                "app_state": current["state"], "nginx_id": "5" * 64, "nginx_image": "sha256:" + "6" * 64,
                "network_id": "7" * 64, "guard_contract_sha256": "8" * 64,
                "writer_ids": [current["container"]] if current["state"] == "running" else [],
                "expected_ef": "9" * 64, "actual_ef": "9" * 64, "expected_schema": "0" * 64,
                "actual_schema": "0" * 64, "observed": self.now, "expires": self.now + 10,
                **(self.after_extra if phase == "after" else {})}

    def run_native(self, plan, approved, intent):
        return ORIGINAL(plan, approved, intent, clock=lambda: self.now, current=native.read_current,
                        invoke=self.effect, health=self.health)

    def effect(self, argv):
        self.assert_lock_held()
        state = self.control.load()
        self.assertEqual(state["owner"], "v2")
        receipt = state["requests"][state["active"]]
        self.assertEqual(receipt["status"], "live-intent")
        verb=receipt["action"].removeprefix("app-")
        self.assertEqual(argv, [*native.SELECT, verb,
                                *(["--signal=SIGTERM","--timeout=-1"] if verb!="start" else []),
                                "--",self.live["container"]])
        self.calls.append(argv)
        if self.error is not None:
            raise self.error
        if argv[len(native.SELECT)] == "stop":
            self.live["state"] = "exited"
            self.workload = None  # The independent healthy stock switches remain blocked.
        else:
            self.live["state"] = "running"
            self.live["started_at"] = AFTER if self.live["started_at"] == STARTED else STARTED
            self.workload = "d" * 64

    def health(self, _now):
        self.assert_lock_held()
        return {key: {"value": "ok"} for key in ("https_reachable", "gf3_db_health", "private_health")}

    def review_app(self, action, n=2, evidence=None):
        return bridge.plan_operation(self.control, action, f"{n:032x}",
                                     self.proof if evidence is None else evidence, now=lambda: self.now)

    def run_app(self, value, evidence=None):
        return bridge.apply_operation(self.control, value, native.digest(value["plan"]),
                                      self.proof if evidence is None else evidence, now=lambda: self.now)

    def test_exact_native_stop_start_restart_with_two_held_locks_and_terminal_readback(self):
        self.enter_v2()
        for idx, action in enumerate(("app-stop", "app-start", "app-restart"), 2):
            with self.subTest(action=action):
                if action == "app-start":
                    with self.assertRaisesRegex(ctl.Refused, "no verified same-host workload"):
                        self.plan("return-v1", 99)
                reviewed = self.review_app(action, idx)
                result = self.run_app(reviewed)
                self.assertEqual(result["receipt"]["status"], "lifecycle-completed")
                self.assertEqual(result["receipt"]["target"], native.digest(reviewed["native"]))
                self.assertTrue(bridge.sha(result["receipt"]["result_sha256"]))
                self.assertEqual(self.evidence[-4:], ["before", "before", "before", "after"])
                self.assertIsNone(self.control.load()["active"])
                self.assertTrue(self.run_app(reviewed)["replayed_readback"])
        self.assertEqual([each[len(native.SELECT)] for each in self.calls], ["stop", "start", "restart"])
        self.assertEqual(self.switch(self.plan("return-v1", 5))[0], True)

    def test_new_fixed_operation_scope_refuses_unowned_exit_and_binds_terminal_stop(self):
        self.enter_v2()
        seal="d"*64
        def exact(plan,current,phase):
            return {**self.proof(plan,current,phase),"kind":bridge.MANAGED_KIND,"runtime_sha256":"e"*64,
                    "stop_seal":seal if current["state"]=="exited" else None}
        self.live["state"]="exited"
        with self.assertRaisesRegex(Blocked,"no unique completed"):
            self.review_app("app-start",3,exact)
        self.live["state"]="running"
        stop=self.review_app("app-stop",3,exact)
        done=self.run_app(stop,exact)
        stored=done["receipt"]
        req=stop["plan"]["request"]
        self.assertEqual(stored["result_sha256"],bridge.stop_receipt(req,stored["approval"],seal))
        self.assertTrue(self.run_app(stop,exact)["replayed_readback"])
        begin=self.review_app("app-start",4,exact)
        seal="b"*64
        with self.assertRaisesRegex(Blocked,"no unique completed"):
            self.run_app(begin,exact)
        self.assertEqual([each[len(native.SELECT)] for each in self.calls],["stop"])
        self.assertIsNone(self.control.load()["active"])
        seal="d"*64
        self.assertEqual(self.run_app(begin,exact)["receipt"]["status"],"lifecycle-completed")
        self.assertEqual([each[len(native.SELECT)] for each in self.calls],["stop","start"])


    def test_missing_place_only_stale_and_wrong_exited_writer_proof_never_authorize(self):
        self.enter_v2()
        self.live["state"] = "exited"
        for proof in (None, lambda *_: {"kind": "tool-only", "restore_verified": True},
                      lambda *args: {**self.proof(*args), "expires": self.now},
                      lambda *args: {**self.proof(*args), "writer_ids": [self.live["container"]]},
                      lambda *args: {**self.proof(*args), "actual_ef": "d" * 64},
                      lambda *args: {**self.proof(*args), "state_sha256": "d" * 64}):
            with self.subTest(proof=proof), self.assertRaises(Blocked):
                bridge.plan_operation(self.control, "app-start", "2" * 32, proof, now=lambda: self.now)
        self.assertEqual(self.control.load()["active"], None)
        self.assertEqual(self.calls, [])

    def test_cannot_use_release_lease_or_v1_authority_to_mutate_app(self):
        with self.assertRaisesRegex(Blocked, "idle lifecycle authority"):
            self.review_app("app-restart")
        self.enter_v2()
        deploy = self.plan("deploy", 9, fixture.TARGET)
        with self.control.app_locks() as fds:
            self.assertTrue(self.control.apply("deploy", deploy["request"], deploy["issued"], ctl.digest(deploy),
                                               target=deploy["target"], prepare_fd=fds[0], deploy_fd=fds[1])[0])
            with self.assertRaisesRegex(ctl.Refused, "differs from review"):
                self.control.app_effect(deploy["request"], "app-restart", "c" * 64, ctl.digest(deploy), fds=fds)
        with self.assertRaisesRegex(Blocked, "idle lifecycle authority"):
            self.review_app("app-restart")
        self.assertEqual(self.calls, [])

    def test_before_drift_refuses_without_effect_or_intent(self):
        self.enter_v2()
        reviewed = self.review_app("app-restart")
        self.live["db_ino"] += 1
        with self.assertRaisesRegex(Blocked, "changed since review"):
            self.run_app(reviewed)
        self.assertIsNone(self.control.load()["active"])
        self.assertEqual(self.calls, [])

    def test_still_requires_fresh_evidence_after_admission_before_effect(self):
        self.enter_v2()
        reviewed = self.review_app("app-restart")
        def changed(plan, current, phase):
            proof = self.proof(plan, current, phase)
            if len(self.evidence) == 3:
                proof["network_id"] = "a" * 64
            return proof
        with self.assertRaisesRegex(Blocked, "changed before"):
            self.run_app(reviewed, changed)
        self.assertEqual(self.calls, [])
        self.assertIsNone(self.control.load()["active"])
        self.assertEqual(self.control.load()["requests"][reviewed["plan"]["request"]]["status"],
                         "refused-before-live-intent")

    def test_timeout_after_intent_keeps_latch_and_readback_never_redispatches(self):
        self.enter_v2()
        reviewed = self.review_app("app-restart")
        self.error = subprocess.TimeoutExpired("synthetic-control", 1)
        with self.assertRaises(Recovery):
            self.run_app(reviewed)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.control.load()["active"], reviewed["plan"]["request"])
        self.now += 1000
        reply = self.run_app(reviewed)
        self.assertTrue(reply["replayed_readback"])
        self.assertEqual(reply["receipt"]["status"], "live-intent")
        with self.assertRaisesRegex(ctl.Refused, "running/unresolved"):
            self.plan("return-v1", 9)
        self.assertEqual(len(self.calls), 1)

    def test_after_effect_wrong_schema_and_nginx_retains_unresolved_intent(self):
        self.enter_v2()
        reviewed = self.review_app("app-restart")
        self.after_extra = {"nginx_id": "a" * 64, "expected_schema": "a" * 64, "actual_schema": "a" * 64}
        with self.assertRaisesRegex(Recovery, "changed across lifecycle"):
            self.run_app(reviewed)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.control.load()["active"], reviewed["plan"]["request"])
        self.assertTrue(self.run_app(reviewed)["replayed_readback"])
        self.assertEqual(len(self.calls), 1)

    def test_independent_after_proof_cannot_finish_a_second_unrecorded_restart(self):
        self.enter_v2()
        value=self.review_app("app-restart")

        def change_after_readback(*args):
            result=self.run_native(*args)
            # Same container, image, volume and health, but no longer the
            # exact startup witnessed by the native readback.
            self.live["started_at"]="2026-12-22T13:02:00.123456789Z"
            return result

        with patch.object(native,"apply",side_effect=change_after_readback), \
                self.assertRaisesRegex(Recovery,"no longer matches"):
            self.run_app(value)
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.control.load()["active"],value["plan"]["request"])
        self.assertEqual(self.run_app(value)["receipt"]["status"],"live-intent")
        self.assertEqual(len(self.calls),1)

    def test_bound_plan_rejects_alternate_mutator_and_stock_engine_cannot_use_lifecycle(self):
        self.enter_v2()
        reviewed = self.review_app("app-restart")
        fake = copy.deepcopy(reviewed)
        fake["plan"]["action"] = "deploy"
        with self.assertRaisesRegex(Blocked, "mismatched"):
            self.run_app(fake)
        with self.control.app_locks() as fds:
            self.control.app_begin(reviewed["plan"], native.digest(reviewed["plan"]), fds=fds)
            with self.assertRaisesRegex(ctl.Refused, "stock target"):
                self.control.effect(reviewed["plan"]["request"], fds[1], fixture.TARGET)
            with self.assertRaisesRegex(ctl.Refused, "stock release result"):
                self.control.finish(reviewed["plan"]["request"], fds[1], success=True)
            with self.assertRaisesRegex(ctl.Refused, "wrong stock child"):
                with self.control.engine("deploy", fixture.TARGET, fds[1],
                                         {ctl.FD_ENV: str(fds[0]), ctl.REQ_ENV: reviewed["plan"]["request"]}):
                    self.fail("stock release consumed lifecycle-only lease")
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
