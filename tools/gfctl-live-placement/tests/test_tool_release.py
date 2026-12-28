import errno
import io
import os
import subprocess
import tempfile
from pathlib import Path
import stat
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from live_wire import Refused, canonical, key_role, sha
from tool_release import (KIND, MEMBER_MODE, admit_release, build_release, component_digest,
                          core_approval, unpack_release)


class ToolFixture:
    def setUp(self):
        self.compatibility = {"platform": "linux", "launcher": 1, "api": 1, "config": 1}
        self.policy = {"repository": "example/GF3", "publisher": "example-tool",
                       "workflow": ".github/workflows/tool.yml", "event": "workflow_dispatch",
                       "checks": ["tool-tests"]}
        self.meta = {"kind": KIND, "channel": "stable", "version": "2.1.1", "source": "a" * 40,
                     "compatibility": self.compatibility, "build": self.policy, "summary": "Dashboard"}
        self.members = {"core/snapshot.py": b"count = 1\n", "ui/dashboard.py": b"display = True\n"}
        self.raw = build_release(self.meta, self.members)
        self.manifest, _ = unpack_release(self.raw)
        self.options = {"compatibility": self.compatibility, "build_policy": self.policy,
                        "active_core": component_digest(self.manifest, "core"),
                        "accepted_version": "2.1.0", "release_key": b"lab-release-key",
                        "rejected": set()}

    def admit(self, raw, **overrides):
        return admit_release(raw, b"lab-release-signature", **{**self.options, **overrides})

class ToolReleaseTests(ToolFixture, unittest.TestCase):
    def test_ui_module_addition_keeps_core_identical(self):
        edited = {**self.members, "ui/widgets/cpu.py": b"metric = 'cpu'\n"}
        raw = build_release(self.meta, edited)
        self.assertEqual(raw, build_release(self.meta, dict(reversed(list(edited.items())))))
        with patch("tool_release.verify") as verify:
            manifest, values = self.admit(raw)
        self.assertEqual(values, edited)
        self.assertEqual(component_digest(manifest, "core"), self.options["active_core"])
        self.assertNotEqual(component_digest(manifest, "ui"), component_digest(self.manifest, "ui"))
        verify.assert_called_once_with(raw, b"lab-release-signature", b"lab-release-key", "tool-release")

    def test_skipped_release_requires_separate_core_approval(self):
        raw = build_release({**self.meta, "version": "2.1.2"},
                            {**self.members, "core/snapshot.py": b"count = 2\n",
                             "ui/dashboard.py": b"display = False\n"})
        with patch("tool_release.verify") as verify, patch("tool_release.public", side_effect=[1, 2]):
            with self.assertRaisesRegex(Refused, "tool-core-approval-required"):
                self.admit(raw)
            manifest, _ = self.admit(raw, core_key=b"core-key", core_signature=b"core-signature")
        verify.assert_called_with(core_approval(manifest), b"core-signature", b"core-key", "tool-core")

    def test_same_key_cannot_supply_core_approval(self):
        with patch("tool_release.verify"), patch("tool_release.public", return_value="same"):
            with self.assertRaisesRegex(Refused, "tool-authorities-must-be-independent"):
                self.admit(self.raw, active_core="0" * 64, core_key=b"core-key", core_signature=b"sig")

    def test_version_barrier_is_independent_of_active_core(self):
        with patch("tool_release.verify"):
            for accepted in ("2.1.1", "2.2.0"):
                with self.subTest(accepted=accepted), self.assertRaisesRegex(Refused, "replay-or-downgrade"):
                    self.admit(self.raw, accepted_version=accepted)
            with self.assertRaisesRegex(Refused, "rejected-tool-release"):
                self.admit(self.raw, rejected={sha(self.raw)})

    def test_build_compatibility_and_signature_rejections(self):
        with patch("tool_release.verify"):
            denied = (({"compatibility": {**self.compatibility, "api": 2}}, "incompatible-tool-release"),
                      ({"build_policy": {**self.policy, "workflow": "other"}}, "unapproved-tool-build"),
                      ({"build_policy": {**self.policy, "checks": ["another-check"]}}, "unapproved-tool-build"))
            for change, error in denied:
                with self.subTest(change=change), self.assertRaisesRegex(Refused, error):
                    self.admit(self.raw, **change)
        with patch("tool_release.verify", side_effect=Refused("invalid-signature")), patch("tool_release.unpack_release") as unpack:
            with self.assertRaisesRegex(Refused, "invalid-signature"):
                self.admit(self.raw)
            unpack.assert_not_called()

    def test_forbidden_entries_and_modified_inventory(self):
        cases = [
            ("../escape", MEMBER_MODE, b"denied", "unsafe-live-package-path"),
            ("ui/escape", stat.S_IFLNK | 0o777, b"/etc", "unexpected-tool-archive-mode"),
            ("ui/run", stat.S_IFREG | 0o555, b"denied", "unexpected-tool-archive-mode"),
            ("ui/extra.py", MEMBER_MODE, b"unlisted", "tool-inventory-differs"),
            ("ui/sitecustomize.py", MEMBER_MODE, b"denied", "forbidden-tool-member"),
        ]
        for path, mode, body, error in cases:
            with self.subTest(path=path):
                data = io.BytesIO()
                with ZipFile(data, "w") as archive:
                    for name, value in {**self.members, "release.json": canonical(self.manifest), path: body}.items():
                        info = ZipInfo(name)
                        info.create_system = 3
                        info.external_attr = (mode if name == path else MEMBER_MODE) << 16
                        archive.writestr(info, value)
                with self.assertRaisesRegex(Refused, error):
                    unpack_release(data.getvalue())


@unittest.skipUnless(sys.platform == "linux" and os.geteuid() == 0
                     and Path("/usr/bin/ssh-keygen").is_file(), "requires Linux LAB root and OpenSSH")
class ToolStageTests(ToolFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        import tool_stage
        self.tool_stage = tool_stage
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/root")))
        self.stage = self.root / "staging"
        self.live = self.root / "live"
        self.stage.mkdir(mode=0o700)
        self.live.mkdir(mode=0o755)
        (self.live / "current").symlink_to("old-generation")
        self.enterContext(patch.object(tool_stage, "STAGING", self.stage))
        self.enterContext(patch.object(tool_stage.slots, "HOME", self.live))
        self.keys = {}
        for role in ("tool-release", "tool-core"):
            path = self.root / role
            subprocess.run(["/usr/bin/ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", path],
                           check=True, capture_output=True, timeout=10)
            whom, namespace = key_role(role)
            public_bytes = path.with_suffix(".pub").read_bytes().split()[:2]
            self.keys[role] = (f'{whom} namespaces="{namespace}" '.encode()
                               + b" ".join(public_bytes) + b"\n")
        self.options["release_key"] = self.keys["tool-release"]

    def sign(self, value, role):
        _, namespace = key_role(role)
        return subprocess.run(["/usr/bin/ssh-keygen", "-Y", "sign", "-n", namespace,
                               "-f", self.root / role, "-"], input=value, check=True,
                              capture_output=True, timeout=10).stdout

    def test_stages_same_signed_bytes_privately_and_preserves_current(self):
        signature = self.sign(self.raw, "tool-release")
        stage = self.tool_stage.stage_release
        digest, manifest = stage(self.raw, signature, **self.options)
        self.assertEqual((digest, manifest), stage(self.raw, signature, **self.options))
        self.assertEqual(os.readlink(self.live / "current"), "old-generation")
        location = self.stage / ("slot-" + digest)
        published = location / "ui/dashboard.py"
        self.assertEqual(published.read_bytes(), self.members["ui/dashboard.py"])
        self.assertEqual(stat.S_IMODE(published.stat().st_mode), 0o444)
        observer = subprocess.run([sys.executable, "-c",
                                   "import os,sys; print(os.getuid()); open(sys.argv[1])",
                                   published], user=65534, group=65534, extra_groups=[],
                                  capture_output=True, text=True, timeout=5)
        self.assertEqual(observer.stdout.strip(), "65534")
        self.assertIn("PermissionError", observer.stderr)
        self.assertEqual(observer.returncode, 1)
        with self.assertRaisesRegex(Refused, "separate-live-signature-refused"):
            stage(self.raw + b"\0", signature, **self.options)
        self.assertEqual(list(self.stage.iterdir()), [location])

    def test_local_delivery_authenticates_the_captured_bytes_before_staging(self):
        from tool_delivery import local_candidate
        repository = self.root / "repository"
        repository.mkdir(mode=0o700)
        digest = sha(self.raw)
        signature = self.sign(self.raw, "tool-release")
        pointer = repository / "stable.json"
        pointer.write_bytes(canonical({"kind": "gfctl-tool-channel/1", "sha256": digest}))
        bundle = repository / (digest + ".zip")
        bundle.write_bytes(self.raw)
        (repository / (digest + ".zip.sig")).write_bytes(signature)
        raw, sig, approval = local_candidate(repository)
        self.assertIsNone(approval)
        self.assertEqual(self.tool_stage.stage_release(raw, sig, **self.options)[0], digest)
        bundle.write_bytes(raw + b"\0")
        with self.assertRaisesRegex(Refused, "tool-download-digest-differs"):
            local_candidate(repository)
        pointer.write_bytes(canonical({"kind": "gfctl-tool-channel/1", "sha256": "../escape"}))
        with self.assertRaisesRegex(Refused, "invalid-tool-channel-marker"):
            local_candidate(repository)

    def test_stage_retries_parent_sync_after_rename(self):
        signature = self.sign(self.raw, "tool-release")
        stage = self.tool_stage.stage_release
        sync = self.tool_stage.slots.sync
        def fail_staging_sync(path):
            if path == self.stage:
                raise OSError("staging parent sync")
            sync(path)
        with patch.object(self.tool_stage.slots, "sync", side_effect=fail_staging_sync):
            with self.assertRaisesRegex(OSError, "staging parent sync"):
                stage(self.raw, signature, **self.options)
            with self.assertRaisesRegex(OSError, "staging parent sync"):
                stage(self.raw, signature, **self.options)
        self.assertEqual(stage(self.raw, signature, **self.options)[0], sha(self.raw))

    def test_stage_refuses_insufficient_blocks_or_inodes_before_writing(self):
        signature = self.sign(self.raw, "tool-release")
        stage = self.tool_stage.stage_release
        for blocks, inodes in ((0, 1000), (1000, 0)):
            space = SimpleNamespace(f_frsize=4096, f_bsize=4096, f_bavail=blocks, f_favail=inodes)
            with self.subTest(blocks=blocks, inodes=inodes), patch.object(os, "fstatvfs", return_value=space):
                with self.assertRaisesRegex(Refused, "tool-staging-space-or-inodes-insufficient"):
                    stage(self.raw, signature, **self.options)
                self.assertEqual(list(self.stage.iterdir()), [])
                self.assertEqual(os.readlink(self.live / "current"), "old-generation")
        self.assertEqual(stage(self.raw, signature, **self.options)[0], sha(self.raw))

    def test_partial_stage_write_failure_preserves_current_and_allows_retry(self):
        signature = self.sign(self.raw, "tool-release")
        stage = self.tool_stage.stage_release
        old = self.live / "old-generation"
        old.mkdir()
        (old / "marker").write_bytes(b"previous")
        write = self.tool_stage.slots.write

        for fault in (errno.ENOSPC, errno.EROFS):
            def failing_write(path, raw, mode):
                if path.name == "release.json":
                    self.assertTrue((path.parent / "core/snapshot.py").is_file())
                    raise OSError(fault, os.strerror(fault))
                write(path, raw, mode)

            with self.subTest(fault=fault), patch.object(self.tool_stage.slots, "write", side_effect=failing_write):
                with self.assertRaises(OSError) as caught:
                    stage(self.raw, signature, **self.options)
                self.assertEqual(caught.exception.errno, fault)
                self.assertEqual(list(self.stage.iterdir()), [])
                self.assertEqual(os.readlink(self.live / "current"), "old-generation")
                self.assertEqual((self.live / "current/marker").read_bytes(), b"previous")
        self.assertEqual(stage(self.raw, signature, **self.options)[0], sha(self.raw))

    def test_stages_skipped_core_after_real_separate_approval(self):
        raw = build_release({**self.meta, "version": "2.1.2"},
                            {**self.members, "core/snapshot.py": b"count = 2\n"})
        manifest, _ = unpack_release(raw)
        release_signature = self.sign(raw, "tool-release")
        stage = self.tool_stage.stage_release
        with self.assertRaisesRegex(Refused, "tool-core-approval-required"):
            stage(raw, release_signature, **self.options)
        self.assertEqual(list(self.stage.iterdir()), [])
        core_signature = self.sign(core_approval(manifest), "tool-core")
        digest, result = stage(raw, release_signature, **self.options,
                               core_key=self.keys["tool-core"], core_signature=core_signature)
        self.assertEqual((digest, result), (sha(raw), manifest))


if __name__ == "__main__":
    unittest.main()
