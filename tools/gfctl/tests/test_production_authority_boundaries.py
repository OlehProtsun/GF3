"""LAB-only regression: even a valid observer admission is never release consent.

Uses disposable keys, a synthetic durable journal and a canary instead of Docker.
Only the negative path is exercised through the stock root release broker.
"""
from __future__ import annotations

from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from gfctl.adapters import channel, production_observer, release_broker
from gfctl.adapters.installed_release import InstalledRelease
from gfctl.contracts import Invalid, digest, production_observation as observer_contract
from gfctl.core.engine import Engine
from gfctl.core.lab import Blocked, create_lab, open_lab
from gfctl.core.service_jobs import DurableService


class SeparateReleaseAuthority(unittest.TestCase):
    VIEWER = 19101
    OPERATOR = 19102

    def signed_observation(self, scratch):
        """Check the very same signed bytes in their authorized observation lane."""
        binary = (Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/OpenSSH/ssh-keygen.exe"
                  if sys.platform == "win32" else Path(production_observer.SSH_KEYGEN))
        if not binary.is_file():
            self.skipTest("local OpenSSH signer unavailable")
        key = scratch / "ephemeral-observer-key"
        admission = scratch / "observer.json"
        authority = scratch / "observer-authority"
        signature = scratch / "observer.json.sig"
        now = int(time.time())
        machine = observer_contract.machine_binding(b"bc" * 16)
        grant = {"kind": observer_contract.KIND, "scope": observer_contract.SCOPE,
                 "host_id": "qualification-prod-observer", "reader_uid": self.VIEWER,
                 "machine_id_sha256": machine, "valid_from": now-2, "expires_at": now+90}
        raw = json.dumps(grant, sort_keys=True, separators=(",", ":")).encode("ascii")
        admission.write_bytes(raw)

        def invoke(*args, data=None):
            return subprocess.run([str(binary), *map(str, args)], input=data, capture_output=True,
                                  cwd=scratch, timeout=10, check=True)
        invoke("-q", "-t", "ed25519", "-N", "", "-f", key)
        public = b" ".join(key.with_suffix(".pub").read_bytes().split()[:2])
        allowed = (f'{observer_contract.PRINCIPAL} namespaces="{observer_contract.NAMESPACE}" '.encode()
                   + public + b"\n")
        authority.write_bytes(allowed)
        self.assertTrue(observer_contract.authority_line(allowed))
        invoke("-Y", "sign", "-n", observer_contract.NAMESPACE, "-f", key, admission)
        if sys.platform == "linux":
            with authority.open("rb") as signer, signature.open("rb") as sig:
                production_observer._verify({
                    "authority": (signer.fileno(), allowed, None),
                    "admission.json.sig": (sig.fileno(), signature.read_bytes(), None),
                    "admission.json": (0, raw, None),
                })
        else:
            subprocess.run(production_observer._signature_command(str(binary), str(authority), str(signature)),
                           input=raw, capture_output=True, cwd=scratch, timeout=10, check=True)
        self.assertEqual(observer_contract.admission(raw, now=now, uid=self.VIEWER, machine=machine), grant)
        return grant

    def test_valid_observer_signature_cannot_dispatch_or_consume_a_lab_release(self):
        with tempfile.TemporaryDirectory(prefix="gfctl-authority-separation-") as tmp, ExitStack() as cleanup:
            scratch = Path(tmp)
            viewer_grant = self.signed_observation(scratch)
            root = create_lab(scratch)
            marker = open_lab(root)
            canary = scratch / "single-approved-lab-effect"
            before, after = "1" * 40, "2" * 40
            roles = {self.VIEWER: ("view",), self.OPERATOR: ("view", "release")}
            calls = []

            def fixed_lab_endpoint(q):
                self.assertEqual(q["action"], "deploy")
                if q["verb"] == "peek":
                    return {
                        "current": {"app": "running", "release": before},
                        "target": {"host_id": marker["host_id"], "instance": marker["instance"],
                                   "component": "gf3-release", "from_release": before,
                                   "release": after, "state": "serving"},
                        "preconditions": {"boot_id": "synthetic-boot", "release_eligible": False},
                    }
                if q["verb"] == "reconcile":
                    return (q["target"]["release"] == after and canary.is_file()
                            and canary.read_text(encoding="ascii") == q["operation"])
                self.assertEqual(q["verb"], "apply")
                self.assertEqual(q["approved"], digest(q["plan"]))
                with canary.open("x", encoding="ascii") as f:
                    f.write(q["operation"])
                calls.append(q["operation"])
                return {"writes_may_resume_recorded": True}
            def factory(action, selection):
                self.assertIsNone(selection)
                return InstalledRelease(action, fixed_lab_endpoint)

            service = DurableService(root, factory=factory, identity=open_lab, boot_id="synthetic-boot",
                authorize=lambda uid, role: role in roles.get(uid, ()), snapshot=Engine(root).snapshot)
            cleanup.callback(service.close)

            def dispatch(uid, verb, **payload):
                return channel.dispatch(service, {"protocol": 2, "verb": verb, "payload": payload}, uid, roles)

            def submit(uid, plan, request, confirm=None):
                return dispatch(uid, "apply", plan=plan, request_id=request, confirm=confirm or digest(plan))

            plan = dispatch(self.OPERATOR, "plan", action="deploy")
            self.assertEqual(plan["kind"], "OperationPlan")
            self.assertFalse(dispatch(self.VIEWER, "capabilities")["actions"]["deploy"]["available"])
            for uid in (self.VIEWER, self.OPERATOR):
                with self.assertRaises((Invalid, Blocked)):
                    submit(uid, viewer_grant, "observer-admission")
            with self.assertRaises(Blocked):
                submit(self.VIEWER, plan, "same-exact-lab-consent")
            with self.assertRaises((Invalid, Blocked)):
                submit(self.OPERATOR, plan, "observer-digest", digest(viewer_grant))

            # Direct stock root request parser/role check as a second boundary.
            # No privileged socket is run; any attempt to acquire the host lock is a failure.
            helper = Mock(ETC=scratch)
            helper.doc.return_value = {"roles": {str(uid): r for uid, r in roles.items()}}
            runtime = SimpleNamespace(h=helper, root=scratch / "never-created-root-jobs")
            def broker(p):
                return release_broker.dispatch(runtime, {"verb": "apply", "action": "deploy",
                    "operation": "3" * 32, "plan": p, "approved": digest(p)})
            with patch.object(release_broker, "shared_lock",
                              side_effect=AssertionError("foreign admission reached the effect gate")) as lock:
                with self.assertRaises((Invalid, Blocked)):
                    broker(viewer_grant)
                with self.assertRaises(Invalid):
                    broker(dict(plan, environment="production"))
                with self.assertRaises(Blocked):
                    broker(dict(plan, consent={**plan["consent"], "actor": f"uid-{self.VIEWER}"}))
                lock.assert_not_called()
            self.assertEqual(dispatch(self.OPERATOR, "ops"), [])
            self.assertFalse(canary.exists())
            self.assertEqual(calls, [])
            self.assertFalse(runtime.root.exists())

            # Positive control: an independently issued stock LAB plan remains usable by
            # its authenticated RELEASE role and only one synthetic effect can run.
            accepted = submit(self.OPERATOR, plan, "one-exact-lab-operation")
            service.close()
            op = accepted["operation_id"]
            self.assertEqual(dispatch(self.OPERATOR, "show", id=op)["state"], "SUCCEEDED")
            self.assertEqual(submit(self.OPERATOR, plan, "one-exact-lab-operation")["operation_id"], op)
            self.assertEqual(calls, [op])
            self.assertEqual(canary.read_text(encoding="ascii"), op)
