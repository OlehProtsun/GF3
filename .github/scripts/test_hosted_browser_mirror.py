import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import hosted_browser_mirror as m


ENV = {"GITHUB_ACTIONS":"true", "RUNNER_ENVIRONMENT":"github-hosted", "RUNNER_OS":"Linux", "RUNNER_ARCH":"X64"}
OS = {"ID":"ubuntu", "VERSION_ID":"24.04"}
TEMPLATE = (b"# Noble cloud image\nTypes: deb\nURIs: mirror+file:/etc/apt/apt-mirrors.txt\n"
            b"Suites: %s\nComponents: main restricted universe multiverse\n"
            b"Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg\n")
SOURCES = TEMPLATE % b"noble noble-updates noble-backports" + b"\n" + TEMPLATE % b"noble-security"


class MirrorTests(unittest.TestCase):
    def config(self, mirrors, sources=SOURCES, *, env=ENV, after=m.PREFERRED, sed_error=None):
        def read(p, limit):
            if p == m.SOURCES:
                return sources
            self.assertEqual(p, m.MIRRORS)
            if isinstance(mirrors, Exception):
                raise mirrors
            return after if write.called else mirrors
        with patch.dict(os.environ, env, clear=True), patch.object(m.platform, "freedesktop_os_release", return_value=OS), \
             patch.object(m, "image_file", side_effect=read), patch.object(m.subprocess, "run", side_effect=sed_error) as write:
            result = m.configure()
            return result, write

    def test_exact_azure_reorders_only_existing_priorities(self):
        import hashlib
        self.assertEqual(hashlib.sha256(m.ORIGINAL).hexdigest(),
                         "e0d6b0af979e4662d16357a27ae456cc6f21e26da031540f4df8706ebed1d583")
        result, write = self.config(m.ORIGINAL)
        self.assertIn("official HTTPS", result)
        write.assert_called_once_with(("/usr/bin/sudo", "-n", *m.EDIT, str(m.MIRRORS)), check=True, timeout=10)
        before = [x.partition(b"\t")[0] for x in m.ORIGINAL.splitlines()]
        self.assertEqual(before, [x.partition(b"\t")[0] for x in m.PREFERRED.splitlines()])
        self.assertEqual([x[-1:] for x in m.PREFERRED.splitlines()], [b"2", b"1", b"3"])

    def test_unknown_aws_duplicate_missing_changed_already_set_are_no_op(self):
        cases = (b"", m.ORIGINAL.replace(b"azure.", b"us-east-2.ec2."), m.ORIGINAL + m.AZURE, m.AZURE + m.ARCHIVE,
                 m.ORIGINAL.replace(b"https://archive.", b"https://unrecognized."), m.ORIGINAL + b"\n", m.PREFERRED,
                 FileNotFoundError(), PermissionError())
        for data in cases:
            with self.subTest(data=data):
                result, write = self.config(data)
                self.assertIn("unchanged", result); write.assert_not_called()

    def test_unknown_sources_never_rewritten(self):
        for changed in (b"", SOURCES.replace(b"noble-security", b"noble-proposed"), SOURCES.replace(b"Signed-By:", b"Other:"),
                        SOURCES.replace(b"Types: deb", b"Types: deb\nTrusted: yes"), SOURCES.replace(b"ubuntu-archive-", b"other-"),
                        SOURCES.replace(b"main restricted", b"main main restricted"), SOURCES.replace(b"URIs:", b" URIs:"), SOURCES + b" another key", SOURCES.replace(b"Types: deb", b"Types: deb\nTypes: deb")):
            with self.subTest(changed=changed):
                self.assertFalse(m.known_sources(changed)); self.config(m.ORIGINAL, changed)[1].assert_not_called()

    def test_narrow_host_gate(self):
        self.assertTrue(m.hosted(ENV, OS))
        for key in ENV:
            env = dict(ENV); env.pop(key)
            self.config(m.ORIGINAL, env=env)[1].assert_not_called()
        self.assertFalse(m.hosted(ENV, {"ID": "ubuntu", "VERSION_ID":"26.04"}))
        self.config(m.ORIGINAL, env={**ENV, "RUNNER_ENVIRONMENT":"self-hosted"})[1].assert_not_called()

    def test_cannot_silently_report_success_after_failed_or_incomplete_write(self):
        with self.assertRaises(RuntimeError): self.config(m.ORIGINAL, after=m.ORIGINAL)
        with self.assertRaises(subprocess.CalledProcessError):
            self.config(m.ORIGINAL, sed_error=subprocess.CalledProcessError(1, ["fixed-sed"]))

    @unittest.skipUnless(Path("/usr/bin/sed").is_file(), "native sed required")
    def test_actual_fixed_edit_changes_only_two_bytes(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"mirrors"; p.write_bytes(m.ORIGINAL)
            subprocess.run((*m.EDIT, str(p)), check=True, timeout=10)
            self.assertEqual(p.read_bytes(), m.PREFERRED)
            self.assertEqual(sum(a!=b for a,b in zip(m.ORIGINAL, p.read_bytes(), strict=True)), 2)
            # Even if the checked bytes unexpectedly change immediately before the exact sed,
            # it must not reorder a partial list or an unknown replacement endpoint.
            for foreign in (m.ORIGINAL + b"https://unrecognized.invalid/\tpriority:4\n",
                            m.ORIGINAL.replace(b"azure.", b"other.")):
                p.write_bytes(foreign)
                subprocess.run((*m.EDIT, str(p)), check=True, timeout=10)
                self.assertEqual(p.read_bytes(), foreign)


    def test_ci_keeps_locked_cli_engines_and_strict_attempt_coverage(self):
        raw = (Path(__file__).resolve().parents[1]/"workflows/ci.yml").read_text()
        for job, end, engines in (("browser-smoke","browser-shards","chromium webkit"), ("browser-shards","playwright-smoke",'"$ENGINE"')):
            section = raw.split("\n  "+job+":\n",1)[1].split("\n  "+end+":\n",1)[0]
            cmd = f"./node_modules/.bin/playwright install-deps {engines}"
            self.assertEqual(section.count(cmd), 1)
            self.assertIn("timeout-minutes: 12\n        run: |\n          set -euo pipefail\n"
                          "          python3 -I -S -B ../.github/scripts/hosted_browser_mirror.py\n          "+cmd, section)
            self.assertIn("timeout-minutes: 5\n        run: ./node_modules/.bin/playwright install "+engines, section)
            self.assertNotIn("continue-on-error", section)
        self.assertIn("GF3_BUILD_ID: ${{ github.sha }}-${{ github.run_id }}-${{ github.run_attempt }}", raw)
        self.assertIn("python3 scripts/ci-browser/shards.py verify", raw)
        self.assertIn('test "$SMOKE" = "$GF3_BUILD_ID"', raw)
