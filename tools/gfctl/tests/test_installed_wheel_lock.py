"""Offline input decoding only. No package install, VM, key or network."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_installed_bootstrap import host


class OfflineWheelLockTests(unittest.TestCase):
    def test_underscored_reviewed_distribution_keeps_its_exact_digest_and_artifact_set(self):
        # A tiny deterministic stand-in for the optional wheel tests the role's real lock
        # and media digest path. The core wheel's ZIP/content checks have their own tests.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wheel = "typing_extensions-4.16.0-py3-none-any.whl"
            file_set = {wheel: b"test dependency", host.WHEEL: b"test core",
                        "lab-tls.crt": b"placeholder", "lab-tls.key": b"placeholder"}
            digests = {name: hashlib.sha256(body).hexdigest() for name, body in file_set.items()}
            for name, body in file_set.items():
                (root / name).write_bytes(body)
            (root / "tui.lock").write_text(
                "typing_extensions==4.16.0 --hash=sha256:" + digests[wheel] + "\n", encoding="ascii")
            with patch.object(host, "__file__", str(root / "installed_host.py")), patch.object(host, "MEDIA", root), \
                 patch.object(host, "trusted", side_effect=lambda path, **kw: path.stat()), patch.object(host, "core_wheel") as core:
                self.assertEqual(host.manifest_artifacts({"files": digests}), sorted((wheel, host.WHEEL)))
                self.assertEqual(core.call_count, 1)
                for files in ({k: v for k, v in digests.items() if k != wheel},
                              {**digests, wheel: "0" * 64}, {**digests, "unexpected.whl": "1" * 64}):
                    with self.assertRaises(host.Refused):
                        host.manifest_artifacts({"files": files})
                (root / wheel).write_bytes(b"not the approved bytes")
                with self.assertRaisesRegex(host.Refused, "artifact hash mismatch"):
                    host.manifest_artifacts({"files": digests})
                self.assertEqual(core.call_count, 1)
