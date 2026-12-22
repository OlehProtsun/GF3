from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import unittest
from unittest.mock import patch

from gfctl.cli import main


def cli(*args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main([*args, "--json"])
    return code, json.loads(out.getvalue()), err.getvalue()


class PublicProductionObserver(unittest.TestCase):
    def test_absent_independent_enrollment_is_a_policy_refusal_not_unknown_command(self):
        code, result, _ = cli("production", "status")
        self.assertEqual(code, 3)
        self.assertNotIn("signals", result)
        self.assertNotIn("disposable", result["error"])

    def test_production_surface_admits_no_mutation_or_redirect(self):
        for args in (
            ("production", "deploy"), ("production", "reboot"), ("production", "backup"),
            ("production", "status", "--service"), ("production", "status", "--lab", "x"),
            ("production", "status", "--host", "lab-a"), ("production", "status", "--after", "0"),
            ("production", "status", "--confirm", "0" * 64), ("production", "status", "foreign"),
            ("production", "status", "--apply"), ("production", "status", "--controller-dir", "x"),
        ):
            with self.subTest(args=args):
                code, result, _ = cli(*args)
                self.assertEqual(code, 2)
                self.assertNotIn("signals", result)

    def test_lab_route_is_not_promoted_by_a_production_example_label(self):
        code, result, _ = cli("deploy", "apply", "--host", "production-example")
        self.assertEqual(code, 3)
        self.assertNotIn("plan", result)

class AdmissionFixture:
    NOW = 1700000000
    UID = 19001
    MACHINE = "d" * 64

    def payload(self, **replace):
        from gfctl.contracts import production_observation as c
        return json.dumps({"kind": c.KIND, "scope": c.SCOPE, "host_id": "site-prod-02",
                           "machine_id_sha256": self.MACHINE, "reader_uid": self.UID,
                           "valid_from": self.NOW - 7, "expires_at": self.NOW + 100, **replace},
                          sort_keys=True).encode("ascii")

    def parse(self, raw):
        from gfctl.contracts import production_observation as c
        return c.admission(raw, now=self.NOW, uid=self.UID, machine=self.MACHINE)


class TrustedProductionAdmission(AdmissionFixture, unittest.TestCase):
    def test_exact_grant_rejects_labs_unknown_scope_roles_identity_and_time(self):
        self.assertEqual(self.parse(self.payload())["host_id"], "site-prod-02")
        for fields in (
            {"host_id": "lab-a"}, {"host_id": "lab-new"}, {"host_id": "production-example"},
            {"scope": "deploy"}, {"kind": "gfctl-disposable-vm"}, {"command": "reboot"},
            {"reader_uid": 0}, {"reader_uid": True}, {"reader_uid": 19002},
            {"machine_id_sha256": "e" * 64}, {"expires_at": self.NOW},
            {"expires_at": self.NOW + 86401}, {"valid_from": self.NOW + 1}, {"expires_at": True},
        ):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.parse(self.payload(**fields))
        with self.assertRaises(ValueError):
            self.parse(b'{"kind":"LAB",' + self.payload()[1:])

    def test_machine_binding_is_fixed_and_not_raw_machine_id(self):
        from gfctl.contracts import production_observation as c
        self.assertEqual(c.machine_binding(b"a" * 32 + b"\n"), c.machine_binding(b"a" * 32))
        self.assertNotEqual(c.machine_binding(b"a" * 32), c.machine_binding(b"b" * 32))
        for value in (b"0" * 32, b"A" * 32, b"a" * 32 + b"\n\n"):
            with self.assertRaises(ValueError):
                c.machine_binding(value)

    def test_real_openssh_signature_requires_exact_bytes_scope_and_separate_key(self):
        from pathlib import Path
        import os
        import shutil
        import subprocess
        import sys
        import tempfile
        from gfctl.adapters import production_observer as o
        from gfctl.contracts import production_observation as c
        from gfctl.core.lab import Blocked

        system_binary = (Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/OpenSSH/ssh-keygen.exe"
                         if sys.platform == "win32" else Path(o.SSH_KEYGEN))
        binary = str(system_binary) if system_binary.is_file() else shutil.which("ssh-keygen")
        if not binary:
            self.skipTest("local OpenSSH signing tool absent")
        with tempfile.TemporaryDirectory(prefix="gfctl-synthetic-observer-") as directory:
            root = Path(directory)
            def run(args, data=None, check=True):
                return subprocess.run([binary, *args], input=data, capture_output=True, timeout=10,
                                      check=check, cwd=root)
            keys = {name: root / name for name in ("observation-fixture", "disposable-fixture")}
            for key in keys.values():
                run(["-q", "-t", "ed25519", "-N", "", "-f", str(key)])
            authority = root / "authority"
            pub = keys["observation-fixture"].with_suffix(".pub").read_bytes().split()[:2]
            authority.write_bytes(
                f'{c.PRINCIPAL} namespaces="{c.NAMESPACE}" '.encode("ascii") + b" ".join(pub) + b"\n")
            self.assertTrue(c.authority_line(authority.read_bytes()))
            self.assertFalse(c.authority_line(b"* " + b" ".join(pub) + b"\n"))
            self.assertFalse(c.authority_line(authority.read_bytes() * 2))
            raw = self.payload()
            def signature(name, key, namespace):
                payload = root / name
                payload.write_bytes(raw)
                run(["-Y", "sign", "-f", str(keys[key]), "-n", namespace, str(payload)])
                return payload.with_suffix(".sig")
            good = signature("good", "observation-fixture", c.NAMESPACE)
            wrong_key = signature("wrongkey", "disposable-fixture", c.NAMESPACE)
            wrong_ns = signature("wrongns", "observation-fixture", "gfctl-disposable-vm")
            result = [(good, raw, True), (good, raw + b"\n", False),
                      (wrong_key, raw, False), (wrong_ns, raw, False)]
            fake = root / "fake.sig"
            fake.write_bytes(b"not-a-signature")
            result.append((fake, raw, False))
            for signed, data, expected in result:
                with self.subTest(signature=signed.name, admitted=expected):
                    if sys.platform == "linux":
                        # Exercise the actual production FD handoff; no privileged trust
                        # directory, credentials, network target or installed daemon is used.
                        with authority.open("rb") as key, signed.open("rb") as sig:
                            records = {"authority": (key.fileno(), authority.read_bytes(), None),
                                       "admission.json.sig": (sig.fileno(), signed.read_bytes(), None),
                                       "admission.json": (0, data, None)}
                            if expected:
                                o._verify(records)
                            else:
                                with self.assertRaises(Blocked):
                                    o._verify(records)
                    else:
                        command = o._signature_command(binary, str(authority), str(signed))
                        completed = subprocess.run(command, input=data, capture_output=True, cwd=root, timeout=10)
                        self.assertEqual(completed.returncode == 0, expected)


class ProductionObserverProjection(AdmissionFixture, unittest.TestCase):

    def test_positive_cli_passes_only_sanitized_partial_local_result(self):
        from contextlib import contextmanager
        import time
        from types import SimpleNamespace
        from gfctl.adapters import production_observer as o
        from gfctl.adapters.monitor_sources import reading
        stamp = int(time.time())
        raw = self.payload(valid_from=stamp - 1, expires_at=stamp + 60)
        records = {"admission.json": (1, raw, 1), "admission.json.sig": (2, b"detached", 2),
                   "authority": (3, b"pinned", 3)}
        @contextmanager
        def get():
            yield records
        host = {"kernel_active": reading("7.0.0-48-generic", time.time()),
                "ram_available_bytes": reading(98_304, time.time()),
                "app_state": reading("running", time.time())}
        with patch.object(o, "sys", SimpleNamespace(platform="linux")), \
             patch.object(o, "os", SimpleNamespace(getuid=lambda: self.UID, geteuid=lambda: self.UID)), \
             patch.object(o, "_records", get), patch.object(o, "_not_lab"), \
             patch.object(o, "_current_machine", return_value=self.MACHINE), \
             patch.object(o, "boot_id", return_value="same-private-boot"), \
             patch.object(o, "_verify") as verify, patch.object(o, "_capture", return_value=host) as capture, \
             patch("gfctl.cli.service_call", side_effect=AssertionError("LAB channel called")), \
             patch("gfctl.cli.Engine", side_effect=AssertionError("mutation engine called")):
            status, result, _ = cli("production", "status")
        self.assertEqual(status, 7)
        verify.assert_called_once_with(records)
        capture.assert_called_once_with()
        self.assertEqual(result["kind"], "ProductionObservation")
        self.assertFalse(result["mutation_authorized"])
        self.assertEqual(result["state"], "partial")
        self.assertEqual(result["signals"]["ram_available_bytes"]["value"], 98_304)
        self.assertIsNone(result["signals"]["guard_last_completed_at"]["value"])
        self.assertNotIn("app_state", result["signals"])
        self.assertNotIn("same-private-boot", json.dumps(result))
        self.assertNotIn(self.MACHINE, json.dumps(result))

    def test_denial_precedes_probes_and_revocation_suppresses_readback(self):
        from contextlib import contextmanager
        import time
        from types import SimpleNamespace
        from gfctl.adapters import production_observer as o
        from gfctl.core.lab import Blocked
        stamp = int(time.time())
        raw = self.payload(valid_from=stamp - 1, expires_at=stamp + 60)
        rec = {"admission.json": (1, raw, 1), "admission.json.sig": (2, b"detached", 2),
               "authority": (3, b"pinned", 3)}
        @contextmanager
        def get(which):
            yield which
        changed = dict(rec, authority=(3, b"changed", 4))
        for deny in ("LAB", "signature", "changed"):
            with self.subTest(deny=deny), patch.object(o, "sys", SimpleNamespace(platform="linux")), \
                 patch.object(o, "os", SimpleNamespace(getuid=lambda: self.UID, geteuid=lambda: self.UID)), \
                 patch.object(o, "_records", side_effect=[get(rec), get(changed)]), \
                 patch.object(o, "_not_lab", side_effect=Blocked("disposable") if deny=="LAB" else None), \
                 patch.object(o, "_current_machine", return_value=self.MACHINE), \
                 patch.object(o, "boot_id", return_value="same"), \
                 patch.object(o, "_verify", side_effect=Blocked("unsigned") if deny=="signature" else None), \
                 patch.object(o, "_capture", return_value={}) as capture:
                status, result, _ = cli("production", "status")
            self.assertEqual(status, 3)
            self.assertNotIn("signals", result)
            self.assertEqual(capture.call_count, int(deny=="changed"))

    def test_guard_first_timer_visible_but_no_inferred_completion(self):
        from gfctl.adapters import production_observer as o
        from gfctl.adapters import postboot_sources as post
        units = (
            "Id=gf3-guard.timer\nLoadState=loaded\nActiveState=active\nUnitFileState=enabled\n\n"
            "Id=gf3-guard.service\nLoadState=loaded\nActiveState=inactive\nResult=success\n"
        )
        with patch.object(post, "state_signals", return_value={}), \
             patch.object(post, "run", return_value=units) as run, \
             patch.object(post, "guard_schedule", return_value=(1, 300_000_001, 0, 60_000_000, True)), \
             patch.object(post, "guard_execution", return_value=(0, 0)):
            first = o._system(1700000000, 1.0)
        self.assertEqual(first["guard_cycle"]["value"], "first_scheduled")
        self.assertIn("guard_next_at", first)
        self.assertNotIn("guard_last_completed_at", first)
        self.assertEqual(tuple(run.call_args.args[0][-6:]), o.UNITS)
        self.assertNotIn("gfctl-lab-app.service", run.call_args.args[0])
        with patch.object(post, "state_signals", return_value={}), patch.object(post, "run", return_value=units), \
             patch.object(post, "guard_schedule", return_value=(1, 601_000_000, 300_000_001, 60_000_000, True)), \
             patch.object(post, "guard_execution", return_value=(300_000_005, 301_000_000)):
            later = o._system(1700000700, 700.0)
        self.assertEqual(later["guard_cycle"]["value"], "unverified")
        self.assertNotIn("guard_last_completed_at", later)
