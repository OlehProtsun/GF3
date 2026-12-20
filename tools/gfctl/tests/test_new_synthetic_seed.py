"""Portable new-seed safety checks; do not call host, Docker or .NET build in unittest."""
import importlib.util
from pathlib import Path
import sqlite3
import tempfile
import unittest
from contextlib import closing

HERE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("seed_new", HERE / "lab/prepare_new_synthetic_seed.py")
seed = importlib.util.module_from_spec(spec)
spec.loader.exec_module(seed)

class NewSeedTests(unittest.TestCase):
    def test_new_only_work_directory_and_external_id(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for run, identity in (("x", "vol-" + "a"*32), ("1"*32, "unknown"), ("1"*32, "vol-" + "A"*32)):
                with self.assertRaises(ValueError): seed.reserve(root, run, identity)
            self.assertEqual(list(root.iterdir()), [])
            run = "1"*32
            created = seed.reserve(root, run, "vol-" + "a"*32)
            self.assertEqual(created, root / ".gf3-agent/installed-new-synthetic" / run)
            keep = created / "untouched"
            keep.write_bytes(b"partial earlier run")
            with self.assertRaises(FileExistsError): seed.reserve(root, run, "vol-" + "b"*32)
            self.assertEqual(keep.read_bytes(), b"partial earlier run")

    def test_missing_ambiguous_failed_or_unrelated_test_never_counts(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "fixture.trx"
            passed = f'<UnitTestResult testName="{seed.TEST}" outcome="Passed"/>'
            for results in ("", passed * 2, passed.replace("Passed", "Failed"), passed.replace(seed.TEST, "Other")):
                path.write_text("<TestRun><Results>"+results+"</Results></TestRun>")
                with self.assertRaises(ValueError): seed.verify_trx(path)
            path.write_text('<TestRun xmlns="urn:trx"><Results>'+passed+"</Results></TestRun>")
            seed.verify_trx(path)

    def test_mismatched_fresh_schema_or_pending_wal_does_not_issue_receipt(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            job = seed.reserve(root, "1"*32, "vol-"+"a"*32)
            family = job / "fresh-export/employee-hero"
            (family / "prefixes").mkdir(parents=True)
            (family / "communication-gifs").mkdir()
            (family / "communication-gifs" / seed.MEDIA).write_bytes(seed.GIF)
            file = family / "prefixes/prefix-1.db"
            with closing(sqlite3.connect(file)) as db:
                db.execute('CREATE TABLE "__EFMigrationsHistory" (MigrationId TEXT PRIMARY KEY, ProductVersion TEXT)')
                db.commit()
            with self.assertRaisesRegex(ValueError, "schema/history"):
                seed.seal(job, "1"*32, "vol-"+"a"*32, "b"*40)
            self.assertFalse((job / "seed").exists())
            sidecar = file.with_name(file.name + "-wal")
            sidecar.write_bytes(b"do not touch")
            with self.assertRaisesRegex(ValueError, "sidecars"):
                seed.seal(job, "1"*32, "vol-"+"a"*32, "b"*40)
            self.assertEqual(sidecar.read_bytes(), b"do not touch")
            self.assertFalse((job / "seed").exists())

    def test_copy_cannot_replace_an_existing_file(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            src, dst = root / "new", root / "keep"
            src.write_bytes(b"new")
            dst.write_bytes(b"old")
            with self.assertRaises(FileExistsError): seed.checked_copy(src, dst)
            self.assertEqual(dst.read_bytes(), b"old")
