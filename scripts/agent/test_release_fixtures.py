import contextlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import ci
import release_fixtures as fixtures


class FixtureProofTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.enter = contextlib.ExitStack()
        self.addCleanup(self.enter.close)
        self.enter.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.enter.enter_context(patch.dict(os.environ, GITHUB_SHA="a"*40, GITHUB_RUN_ID="11", GITHUB_RUN_ATTEMPT="2"))
        for name, count in fixtures.PREFIX_COUNTS.items():
            family = self.root / name
            (family / "prefixes").mkdir(parents=True)
            (family / "communication-gifs").mkdir()
            (family / "SQLite.db").write_bytes(b"synthetic")
            (family / "communication-gifs" / "synthetic.gif").write_bytes(b"gif")
            for i in range(count):
                (family / "prefixes" / f"prefix-{i}.db").write_bytes(b"first")
        (self.root / "app-activity" / "migration-window.json").write_text("[0,1]")

    def test_seal_refuses_omitted_family_prefix_media_or_window(self):
        for name in fixtures.PREFIX_COUNTS:
            base = self.root / name
            for file in [base / "SQLite.db", base / "prefixes" / "prefix-0.db",
                         base / "communication-gifs" / "synthetic.gif"]:
                with self.subTest(path=file):
                    content = file.read_bytes()
                    file.unlink()
                    with self.assertRaises(ValueError):
                        fixtures.check(self.root, seal=True)
                    file.write_bytes(content)
        (self.root / "app-activity" / "migration-window.json").unlink()
        with self.assertRaises(ValueError):
            fixtures.check(self.root, seal=True)

    def test_roundtrip_and_no_overwrite(self):
        fixtures.check(self.root, seal=True)
        fixtures.check(self.root, seal=False)
        with self.assertRaises(FileExistsError):
            fixtures.check(self.root, seal=True)

    def test_unqualified_empty_or_missing_baseline(self):
        with self.assertRaises(ValueError):
            fixtures.check(self.root, seal=False)
        (self.root / "SQLite.db").write_bytes(b"")
        with self.assertRaises(ValueError):
            fixtures.check(self.root, seal=True)

    def test_wrong_sha_run_or_attempt(self):
        fixtures.check(self.root, seal=True)
        for key, value in (("GITHUB_SHA", "b"*40), ("GITHUB_RUN_ID", "12"), ("GITHUB_RUN_ATTEMPT", "1")):
            with self.subTest(key=key), patch.dict(os.environ, {key: value}), self.assertRaises(ValueError):
                fixtures.check(self.root, seal=False)

    def test_missing_extra_or_corrupt_file(self):
        fixtures.check(self.root, seal=True)
        path = self.root / "prefixes" / "prefix-0.db"
        path.unlink()
        with self.assertRaises(ValueError):
            fixtures.check(self.root, seal=False)
        path.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            fixtures.check(self.root, seal=False)
        path.write_bytes(b"first")
        (self.root / "extra").write_bytes(b"unexpected")
        with self.assertRaises(ValueError):
            fixtures.check(self.root, seal=False)

    def test_real_release_job_inventory_requires_fixture_and_backend(self):
        names = ci.release_jobs(Path(__file__).resolve().parents[2])
        for name in ("Synthetic release fixtures", "Backend tests", "Build and test", "Docker image"):
            self.assertEqual(names.count(name), 1)


if __name__ == "__main__":
    unittest.main()
