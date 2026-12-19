from contextlib import closing, nullcontext
from pathlib import Path
import copy
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gf3_maintenance as maintenance
import gf3_release as release


BEFORE = ("20260101000000_Initial",)
AFTER = BEFORE + ("20260102000000_AddComment",)
COLUMNS = (("employee", "comment", "TEXT"),)


class MaintenanceTests(unittest.TestCase):
    def test_employee_hero_plan_accepts_only_the_reviewed_migration_source(self):
        baseline = "465a2d840563583e237436472259354bd13bdf13"
        target = "a" * 40
        migration = "20261219160000_AddEmployeeHeroThemes"
        source = f"{maintenance.MIGRATIONS}/{migration}.cs"
        root = Path(__file__).resolve().parents[3]

        def git(command, revision):
            self.assertEqual(revision, f"{target}:{source}")
            return subprocess.check_output(["git", command, f"HEAD:{source}"], cwd=root, text=True)

        plan = maintenance.migration_plan(git, baseline, target, (migration,))
        self.assertEqual(plan.migrations, (migration,))
        self.assertEqual(plan.empty_new_tables, ((1, "employee_hero_theme"),))
        for before, pending in (("b" * 40, (migration,)), (baseline, (migration, AFTER[-1]))):
            with self.subTest(before=before, pending=pending), self.assertRaises(maintenance.MaintenanceError):
                maintenance.migration_plan(git, before, target, pending)
        with self.assertRaisesRegex(maintenance.MaintenanceError, "blob changed"):
            maintenance.migration_plan(Mock(return_value="0" * 40), baseline, target, (migration,))

    def test_employee_hero_rehearsal_checks_schema_history_and_unchanged_data(self):
        baseline = (BEFORE[0], maintenance.ACTIVITY_MIGRATION)
        target = baseline + (maintenance.HERO_MIGRATION,)
        plan = maintenance.migration_plan(Mock(return_value=maintenance.HERO_BLOB),
                                          maintenance.HERO_BASELINE, "a" * 40, target[-1:])
        with closing(sqlite3.connect(self.live)) as db, db:
            db.execute('CREATE TABLE "employee_account" ("id" INTEGER PRIMARY KEY)')
            db.execute("INSERT INTO employee_account VALUES (1)")
            db.execute("INSERT INTO __EFMigrationsHistory VALUES (?, '10.0.0')", baseline[-1:])
        maintenance.snapshot(self.live, self.snapshot, baseline)

        schema = """
            CREATE TABLE "employee_hero_theme" (
                "account_id" INTEGER NOT NULL CONSTRAINT "PK_employee_hero_theme" PRIMARY KEY,
                "theme_id" TEXT NOT NULL,
                CONSTRAINT "FK_employee_hero_theme_employee_account_account_id" FOREIGN KEY ("account_id")
                    REFERENCES "employee_account" ("id") ON DELETE CASCADE
            )
        """
        for case, sql, mutation, error in (
            ("valid", schema, "", None),
            ("wrong FK", schema.replace("ON DELETE CASCADE", "ON DELETE RESTRICT"), "", "schema prefix"),
            ("seeded", schema, "INSERT INTO employee_hero_theme VALUES (1, 'ink')", "is not empty"),
            ("changed data", schema, "UPDATE employee SET name = 'changed'", "rows changed"),
            ("wrong history", schema, "DELETE FROM __EFMigrationsHistory WHERE ProductVersion = '10.0.0'",
             "history"),
        ):
            with self.subTest(case=case):
                clone = self.root / f"{case}.db"
                maintenance.snapshot(self.snapshot, clone, baseline)
                with closing(sqlite3.connect(clone)) as db, db:
                    db.execute(sql)
                    db.execute("INSERT INTO __EFMigrationsHistory VALUES (?, '10.0.1')", target[-1:])
                    if mutation:
                        db.execute(mutation)
                with self.assertRaisesRegex(maintenance.MaintenanceError, error) if error else nullcontext():
                    maintenance.verify_migration(self.snapshot, clone, baseline, target, plan)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.live = self.root / "live.db"
        self.snapshot = self.root / "snapshot.db"
        self.clone = self.root / "clone.db"
        with closing(sqlite3.connect(self.live)) as db, db:
            db.executescript("""
                CREATE TABLE employee(id INTEGER PRIMARY KEY, name TEXT, note BLOB,
                                      CONSTRAINT ck_employee_id CHECK (id > 0));
                INSERT INTO employee VALUES (1, 'Fixture Employee', X'00FF');
                CREATE TABLE __EFMigrationsHistory(MigrationId TEXT PRIMARY KEY, ProductVersion TEXT NOT NULL);
            """)
            db.execute("INSERT INTO __EFMigrationsHistory VALUES (?, '10.0.0')", BEFORE)

    def apply(self, db):
        db.execute('ALTER TABLE employee ADD COLUMN "comment" TEXT NULL')
        db.execute("INSERT INTO __EFMigrationsHistory VALUES (?, '10.0.1')", AFTER[-1:])

    def test_online_backup_includes_committed_wal_and_clone_preserves_data(self):
        with closing(sqlite3.connect(self.live)) as writer:
            writer.execute("PRAGMA journal_mode=WAL")
            writer.execute("INSERT INTO employee VALUES (2, 'WAL fixture', NULL)")
            writer.commit()
            maintenance.snapshot(self.live, self.snapshot, BEFORE)
        maintenance.snapshot(self.snapshot, self.clone, BEFORE)
        with closing(sqlite3.connect(self.clone)) as db, db:
            self.apply(db)
        maintenance.verify_migration(self.snapshot, self.clone, BEFORE, AFTER, COLUMNS)
        with closing(sqlite3.connect(self.live)) as db:
            self.assertEqual(maintenance.verify(db, BEFORE)[0][0], BEFORE[0])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM employee").fetchone(), (2,))

    def test_quiesced_backup_refuses_an_existing_writer_and_cleans_up(self):
        with closing(sqlite3.connect(self.live)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            writer.execute("DELETE FROM employee")
            with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                maintenance.snapshot(self.live, self.snapshot, BEFORE, quiesced=True)
            self.assertFalse(self.snapshot.exists())
        maintenance.snapshot(self.live, self.snapshot, BEFORE, quiesced=True)
        # Recover into a fresh file. No live writer or in-place replacement is needed.
        maintenance.snapshot(self.snapshot, self.clone, BEFORE)
        with closing(sqlite3.connect(self.clone)) as recovered:
            self.assertEqual(recovered.execute("SELECT name, note FROM employee").fetchall(),
                             [("Fixture Employee", b"\x00\xff")])
            self.assertEqual(maintenance.verify(recovered, BEFORE), ((BEFORE[0], "10.0.0"),))

    def test_missing_corrupt_and_wrong_history_leave_no_backup(self):
        corrupt = self.root / "corrupt.db"
        corrupt.write_bytes(b"this is not SQLite")
        for source, ids in ((self.root / "missing.db", BEFORE), (corrupt, BEFORE), (self.live, AFTER)):
            with self.subTest(source=source.name):
                with self.assertRaises((OSError, sqlite3.Error, maintenance.MaintenanceError)):
                    maintenance.snapshot(source, self.snapshot, ids)
                self.assertFalse(self.snapshot.exists())

    def test_rehearsal_rejects_extra_schema_changes_and_modified_rows(self):
        maintenance.snapshot(self.live, self.snapshot, BEFORE)
        for sql in ("CREATE INDEX extra ON employee(name)", "UPDATE employee SET name = 'changed'",
                    "UPDATE employee SET comment = 'new value'"):
            with self.subTest(sql=sql):
                maintenance.snapshot(self.snapshot, self.clone, BEFORE)
                with closing(sqlite3.connect(self.clone)) as db, db:
                    self.apply(db)
                    db.execute(sql)
                with self.assertRaises(maintenance.MaintenanceError):
                    maintenance.verify_migration(self.snapshot, self.clone, BEFORE, AFTER, COLUMNS)
                self.clone.unlink()

    def test_interruption_and_startup_failure_remove_container_and_clone(self):
        maintenance.snapshot(self.live, self.snapshot, BEFORE)
        for failure in (KeyboardInterrupt(), subprocess.TimeoutExpired("docker", 1), ValueError("startup")):
            with self.subTest(failure=type(failure).__name__):
                with (patch.object(maintenance, "start_clone", side_effect=failure),
                      patch.object(maintenance, "remove_clone") as remove,
                      self.assertRaises(type(failure))):
                    maintenance.rehearse(Mock(), Mock(), "image", self.root, self.snapshot, BEFORE, AFTER, COLUMNS)
                remove.assert_called_once()
                self.assertEqual(list(self.root.glob("clone-*")), [])
                with closing(sqlite3.connect(self.live)) as db:
                    maintenance.verify(db, BEFORE)

    @unittest.skipIf(os.name == "nt", "Rehearsal file modes require POSIX")
    def test_rehearsal_copy_preserves_media_under_private_umask(self):
        maintenance.snapshot(self.live, self.snapshot, BEFORE)
        media = self.root / maintenance.MEDIA_DIRECTORY
        media.mkdir()
        retained = media / ("a" * 32 + ".gif")
        retained.write_bytes(b"synthetic media")
        retained.chmod(0o644)
        original_stamp = maintenance.media_stamp(media)

        def migrate(_command, _inspect, _name, _image, data):
            self.assertEqual(maintenance.media_stamp(data / maintenance.MEDIA_DIRECTORY), original_stamp)
            with closing(sqlite3.connect(data / "SQLite.db")) as db, db:
                self.apply(db)

        previous_umask = os.umask(0o077)
        try:
            with (patch.object(maintenance, "start_clone", side_effect=migrate),
                  patch.object(maintenance, "remove_clone")):
                maintenance.rehearse(Mock(), Mock(), "image", self.root, self.snapshot, BEFORE, AFTER, COLUMNS)
        finally:
            os.umask(previous_umask)
        self.assertEqual(maintenance.media_stamp(media), original_stamp)
        self.assertEqual(list(self.root.glob("clone-*")), [])

    def test_health_probe_does_not_exec_into_container_with_failed_startup(self):
        command = Mock()
        inspect = Mock(side_effect=[
            [{"State": {"Running": True, "Health": {"Status": "starting"}}}],
            [{"State": {"Running": False, "Health": {"Status": "unhealthy"}}}],
        ])
        with (patch.object(maintenance.time, "sleep"),
              self.assertRaisesRegex(maintenance.MaintenanceError, "Candidate stopped")):
            maintenance.probe(command, inspect, "candidate")
        command.assert_not_called()

    def test_health_probe_requires_expected_application_response(self):
        command = Mock(return_value='{"status":"ok", "canConnect":false}')
        inspect = Mock(return_value=[{"State": {"Running": True, "Health": {"Status": "healthy"}}}])
        with self.assertRaisesRegex(maintenance.MaintenanceError, "health failed"):
            maintenance.probe(command, inspect, "candidate")
        command.return_value = '{"status":"ok", "canConnect":true}'
        maintenance.probe(command, inspect, "candidate")
        self.assertNotIn("check", command.call_args.kwargs)

    def test_changed_sha_and_duplicate_review_keys_fail(self):
        def review(target):
            return json.dumps({"before": "before", "target": target, "add_nullable_columns": COLUMNS})

        self.assertEqual(maintenance.review_plan(review("target"), "before", "target"), COLUMNS)
        with self.assertRaisesRegex(maintenance.MaintenanceError, "SHAs"):
            maintenance.review_plan(review("other"), "before", "target")
        with self.assertRaisesRegex(maintenance.MaintenanceError, "Duplicate"):
            maintenance.review_plan('{"target": "old", "target": "new"}', "before", "new")

    def test_reviewed_seven_migration_chain_is_pinned_to_exact_baseline_and_git_blobs(self):
        target = "a" * 40

        def git(*args):
            path = args[1].split(":", 1)[1]
            migration = Path(path).name.removesuffix(".Designer.cs").removesuffix(".cs")
            source, designer = maintenance.REVIEWED_RELEASE_BLOBS[migration]
            return designer if path.endswith(".Designer.cs") else source

        plan = maintenance.migration_plan(git, maintenance.RELEASE_BASELINE, target, maintenance.REVIEWED_RELEASE_MIGRATIONS)
        self.assertIsInstance(plan, maintenance.ReviewedReleaseTransition)
        self.assertEqual(plan.migrations, maintenance.REVIEWED_RELEASE_MIGRATIONS)
        self.assertEqual(len(plan.schema_prefix_contracts), 8)
        self.assertEqual(len(plan.expected_new_values), 8)
        with self.assertRaisesRegex(maintenance.MaintenanceError, "does not match the reviewed schema prefixes"):
            maintenance.verify_migration(None, None, (), (), plan)
        with self.assertRaisesRegex(maintenance.MaintenanceError, "pinned PROD2 baseline"):
            maintenance.migration_plan(git, "b" * 40, target, maintenance.REVIEWED_RELEASE_MIGRATIONS)
        migrations = maintenance.REVIEWED_RELEASE_MIGRATIONS
        for changed in (migrations[:-1], migrations[::-1], (*migrations, "20261123150000_Unknown")):
            with self.subTest(migrations=changed), self.assertRaisesRegex(maintenance.MaintenanceError, "complete ordered chain"):
                maintenance.migration_plan(git, maintenance.RELEASE_BASELINE, target, changed)
        for extension in (".cs", ".Designer.cs"):
            suffix = f"/{migrations[0]}{extension}"
            with self.subTest(extension=extension), self.assertRaisesRegex(maintenance.MaintenanceError, "blob changed"):
                maintenance.migration_plan(lambda *args: "0" * 40 if args[1].endswith(suffix) else git(*args),
                                           maintenance.RELEASE_BASELINE, target, migrations)

    def test_schema_contract_constant_matches_ef_generated_fixture(self):
        fixture = Path(__file__).parent / "fixtures" / "reviewed-schema-prefix-contracts.json"
        contracts = json.loads(fixture.read_text(encoding="utf-8"))
        self.assertEqual(maintenance.REVIEWED_SCHEMA_PREFIX_CONTRACTS, contracts)
        self.assertEqual(len(contracts), 8)
        self.assertEqual(tuple(item["migrationId"] for item in contracts),
                         ("20261115135735_RefreshManualShiftOffer",) + maintenance.REVIEWED_RELEASE_MIGRATIONS)
        self.assertTrue(all(len(item["tables"]) == len(maintenance.REVIEWED_SCHEMA_TABLES) for item in contracts))

    def test_notepad_contract_matches_ef_fixture_and_rejects_changed_constraints(self):
        fixture = Path(__file__).parent / "fixtures" / "reviewed-notepad-schema-prefix-contracts.json"
        contracts = json.loads(fixture.read_text(encoding="utf-8"))
        self.assertEqual(maintenance.NOTEPAD_SCHEMA_PREFIX_CONTRACTS, contracts)
        self.assertTrue(maintenance.validate_notepad_schema_contracts(contracts))
        changed = copy.deepcopy(contracts)
        changed[1]["tables"][0]["columns"][7][4] = "1"
        with self.assertRaisesRegex(maintenance.MaintenanceError, "defaults"):
            maintenance.validate_notepad_schema_contracts(changed)

    def test_notepad_standalone_classification_and_plan_require_the_exact_pinned_chain(self):
        baseline = maintenance.NOTEPAD_RELEASE_BASELINE
        target = "a" * 40
        pending = maintenance.NOTEPAD_RELEASE_MIGRATIONS
        predecessor = maintenance.NOTEPAD_SCHEMA_PREFIX_CONTRACTS[0]["migrationId"]
        originals = (predecessor,)
        target_ids = originals + pending
        blobs = {f"{maintenance.MIGRATIONS}/{name}.cs": blob for name, blob in maintenance.NOTEPAD_RELEASE_BLOBS.items()}

        def record(path, mode="100644", status="A", old="000000"):
            return f":{old} {mode} {'0' * 40} {blobs.get(path, 'a' * 40)} {status}\0{path}\0"

        first, second = blobs
        valid = record(first) + record(second)
        diff, listed, ancestry, overrides = valid, target_ids, True, {}

        def git(*args):
            if args[0] == "merge-base":
                if not ancestry:
                    raise maintenance.MaintenanceError("Divergent fixture revisions")
                return ""
            if args[0] == "diff":
                return diff
            if args[0] == "grep":
                return "".join(f'[Migration("{value}")]\n' for value in (listed if args[-3] == target else originals))
            path = args[1].split(":", 1)[1]
            return overrides.get(path, blobs[path])

        self.assertEqual(maintenance.classify(git, baseline, target)[1:], (originals, target_ids))
        plan = maintenance.migration_plan(git, baseline, target, pending)
        self.assertEqual(plan.migrations, pending)
        self.assertEqual(plan.migration_blobs, tuple((name, blob, None) for name, blob in maintenance.NOTEPAD_RELEASE_BLOBS.items()))
        self.assertEqual(plan.schema_tables, maintenance.NOTEPAD_SCHEMA_TABLES)
        self.assertEqual(plan.empty_new_tables, tuple((1, table) for table in maintenance.NOTEPAD_NEW_TABLES))
        self.assertEqual(len(plan.nullable_columns), 6)
        self.assertEqual(len(plan.expected_new_values), 10)
        self.assertIsNone(plan.correction_rebuild_prefix)
        for diff, listed, ancestry, overrides, before in (
            (valid, target_ids, True, {}, maintenance.RELEASE_BASELINE),
            (valid, target_ids, True, {second: "0" * 40}, baseline),
            (record(first), originals + pending[:1], True, {}, baseline),
            (valid + record(first.replace(".cs", ".Designer.cs")), target_ids, True, {}, baseline),
            (valid + record(f"{maintenance.MIGRATIONS}/20261126190000_Extra.cs"), target_ids + ("20261126190000_Extra",), True, {}, baseline),
            (valid + record(f"{maintenance.MIGRATIONS}/{predecessor}.cs", status="M", old="100644"), target_ids, True, {}, baseline),
            (valid + record(f"{maintenance.MIGRATIONS}/{predecessor}.cs", mode="000000", status="D", old="100644"), target_ids, True, {}, baseline),
            (record(first, mode="100755") + record(second), target_ids, True, {}, baseline),
            (valid, target_ids, False, {}, baseline),
            (valid + record(".github/workflows/unreviewed.yml"), target_ids, True, {}, baseline),
            (valid, target_ids + (pending[1],), True, {}, baseline),
        ):
            with self.subTest(diff=diff, listed=listed, ancestry=ancestry, before=before):
                with self.assertRaises(maintenance.MaintenanceError):
                    maintenance.classify(git, before, target, lambda path: path.startswith("FrontEnd/"))
        for invalid in (pending[::-1], pending[1:], (*pending, "20261126190000_Extra")):
            with self.assertRaisesRegex(maintenance.MaintenanceError, "complete ordered chain"):
                maintenance.migration_plan(git, baseline, target, invalid)

    def test_workflow_plan_refuses_incomplete_altered_or_unexpected_migrations(self):
        self.check_workflow_plan(direct=False)

    def test_direct_workflow_plan_refuses_incomplete_altered_or_unexpected_migrations(self):
        self.check_workflow_plan(direct=True)

    def check_workflow_plan(self, direct):
        baseline = maintenance.WORKFLOW_DIRECT_BASELINE if direct else maintenance.WORKFLOW_RELEASE_BASELINE
        target = "a" * 40
        pending = ((maintenance.WORKFLOW_RELEASE_BASELINE_MIGRATION,) if direct else ()) + maintenance.WORKFLOW_RELEASE_MIGRATIONS
        pins = ((maintenance.WORKFLOW_CORRECTION_BLOBS,) if direct else ()) + maintenance.WORKFLOW_RELEASE_BLOBS
        originals = (maintenance.WORKFLOW_DIRECT_PREDECESSOR if direct else maintenance.WORKFLOW_RELEASE_BASELINE_MIGRATION,)
        blobs = {}
        for name, (source, designer) in zip(pending, pins, strict=True):
            blobs[f"{maintenance.MIGRATIONS}/{name}.cs"] = source
            if designer:
                blobs[f"{maintenance.MIGRATIONS}/{name}.Designer.cs"] = designer

        def records(files, mode="100644"):
            return "".join(f":000000 {mode} {'0' * 40} {blob} A\0{path}\0" for path, blob in files.items())

        valid = records(blobs)
        changes, listed, altered = valid, originals + pending, {}
        def git(command, *args):
            if command == "merge-base":
                return ""
            if command == "diff":
                return changes
            if command == "grep":
                return "".join(f'[Migration("{name}")]\n' for name in (listed if args[-3] == target else originals))
            path = args[0].split(":", 1)[1]
            return altered.get(path, blobs[path])

        self.assertEqual(maintenance.classify(git, baseline, target)[1:], (originals, originals + pending))
        plan = maintenance.migration_plan(git, baseline, target, pending)
        self.assertEqual(plan.empty_new_tables, ((3 + direct, "schedule_cell_lock"), (4 + direct, "foreground_activity_session")))
        self.assertEqual(tuple(item["migrationId"] for item in plan.schema_prefix_contracts), originals + pending)
        self.assertEqual(len(plan.expected_new_values), 7 + direct)
        if direct:
            self.assertIn("shift_correction_request", plan.schema_tables)
            self.assertIn((1, "shift_correction_request", "cancelled_at_utc", None), plan.expected_new_values)
            self.assertIn((2, "shift_swap_request", "auto_cancel_at_utc", None), plan.expected_new_values)
            self.assertIn((5, "workflow_log_entry", "actor_manager_id", None), plan.expected_new_values)
            with self.assertRaisesRegex(maintenance.MaintenanceError, "complete ordered chain"):
                maintenance.migration_plan(git, baseline, target, pending[:1])
            with self.assertRaisesRegex(maintenance.MaintenanceError, "complete ordered chain"):
                maintenance.migration_plan(git, baseline, target, pending[1:])
        self.assertIsNone(plan.correction_rebuild_prefix)
        first, designer = tuple(blobs)[:2]
        extra = "20261217120001_UnknownNewMigration"
        for changes, listed, altered, before in (
            (valid, originals + pending, {first: "0" * 40}, baseline),
            (valid, originals + pending, {designer: "0" * 40}, baseline),
            (valid, originals + pending, {}, maintenance.RELEASE_BASELINE),
            (records({p: b for p, b in blobs.items() if p != designer}), originals + pending, {}, baseline),
            (valid + records({f"{maintenance.MIGRATIONS}/{pending[-1]}.Designer.cs": "c" * 40}),
                originals + pending, {}, baseline),
            (records({p: b for p, b in blobs.items() if p != first}) + records({first: blobs[first]}, mode="100755"),
                originals + pending, {}, baseline),
            (valid + records({f"{maintenance.MIGRATIONS}/{extra}.cs": "c" * 40}),
                originals + pending + (extra,), {}, baseline),
        ):
            with self.subTest(diff=changes, altered=altered, before=before):
                with self.assertRaises(maintenance.MaintenanceError):
                    maintenance.classify(git, before, target)
        for invalid in (pending[::-1], pending[:3], (*pending, extra)):
            with self.assertRaisesRegex(maintenance.MaintenanceError, "complete ordered chain"):
                maintenance.migration_plan(git, baseline, target, invalid)

    def test_app_activity_route_refuses_wrong_baseline_source_designer_and_extra_migrations(self):
        migration = maintenance.ACTIVITY_MIGRATION
        base = maintenance.ACTIVITY_BASELINE
        target = "a" * 40
        git = Mock(return_value=maintenance.ACTIVITY_BLOB)
        plan = maintenance.migration_plan(git, base, target, (migration,))
        self.assertTrue(plan.activity_seeded)
        self.assertEqual(plan.schema_tables, maintenance.ACTIVITY_TABLES)
        self.assertEqual(tuple(c["sha256"] for c in plan.schema_prefix_contracts), maintenance.ACTIVITY_PREFIX_HASHES)
        for before, pending in ((base, ()), (base, (migration, "20261219000000_Extra")),
                                (maintenance.WORKFLOW_DIRECT_BASELINE, (migration,)), ("c" * 40, (migration,))):
            with self.subTest(before=before, pending=pending), self.assertRaises(maintenance.MaintenanceError):
                maintenance.migration_plan(git, before, target, pending)
        git.return_value = "0" * 40
        with self.assertRaises(maintenance.MaintenanceError):
            maintenance.migration_plan(git, base, target, (migration,))
        with self.assertRaisesRegex(maintenance.MaintenanceError, "protected tooling review"):
            maintenance.bootstrap_paths(git, base, target, "")
        prior = maintenance.WORKFLOW_RELEASE_MIGRATIONS[-1]
        def file_record(suffix):
            return f":000000 100644 {'0' * 40} {maintenance.ACTIVITY_BLOB} A\0{maintenance.MIGRATIONS}/{migration}{suffix}\0"
        def history(command, *args):
            if command == "diff":
                return file_record(".cs") + file_record(".Designer.cs")
            if command == "grep":
                return "".join(f'[Migration("{name}")]\n' for name in ((prior, migration) if args[-3] == target else (prior,)))
            return ""
        with self.assertRaisesRegex(maintenance.MaintenanceError, "one standalone"):
            maintenance.classify(history, base, target)

    def test_app_activity_recovery_requires_exact_witness_and_pristine_policy_seed(self):
        src = Path(__file__).resolve().parents[3] / maintenance.MIGRATIONS / (maintenance.ACTIVITY_MIGRATION + ".cs")
        sql = src.read_text(encoding="utf-8").split('migrationBuilder.Sql("""')[1].split('"""')[0]
        before = (maintenance.WORKFLOW_RELEASE_MIGRATIONS[-1],)
        target = before + (maintenance.ACTIVITY_MIGRATION,)
        plan = maintenance.migration_plan(Mock(return_value=maintenance.ACTIVITY_BLOB), maintenance.ACTIVITY_BASELINE,
                                          "a" * 40, (maintenance.ACTIVITY_MIGRATION,))
        with closing(sqlite3.connect(self.live)) as db, db:
            db.execute("UPDATE __EFMigrationsHistory SET MigrationId=?", before)
            db.execute("CREATE TABLE workflow_log_settings(id INTEGER PRIMARY KEY,is_enabled INTEGER,audience TEXT)")
            db.execute("INSERT INTO workflow_log_settings VALUES(1,1,'employees')")
        shutil.copyfile(self.live, self.snapshot)
        with closing(sqlite3.connect(self.snapshot)) as db, db:
            db.executescript(sql)
            db.execute("INSERT INTO __EFMigrationsHistory VALUES(?, '10.0.0')", target[-1:])
            started, = db.execute("SELECT started_unix FROM schedule_modification_coverage").fetchone()
        window = (started, started)
        witness = maintenance.verify_migration(self.live, self.snapshot, before, target, plan, migration_window=window)
        self.assertEqual(witness, (1, started, 0, None))
        self.assertEqual(0, maintenance.verify_no_data_drift(self.live, self.live, plan, target))
        self.assertEqual(1, maintenance.verify_no_data_drift(self.live, self.snapshot, plan, target, witnessed=witness))
        with self.assertRaisesRegex(maintenance.MaintenanceError, "witness"):
            maintenance.verify_no_data_drift(self.live, self.snapshot, plan, target)
        with self.assertRaisesRegex(maintenance.MaintenanceError, "timestamp outside"):
            maintenance.verify_migration(self.live, self.snapshot, before, target, plan, migration_window=(0, started - 1))
        for statement in (
            "UPDATE schedule_modification_coverage SET started_unix=started_unix+1",
            "UPDATE schedule_modification_coverage SET workflow_complete_from_unix=started_unix",
            "UPDATE schedule_modification_coverage SET receipt_epoch=1",
            "INSERT INTO schedule_modification_coverage(id,started_unix) VALUES(2,1)",
            "DELETE FROM schedule_modification_coverage",
            "INSERT INTO schedule_modification_event VALUES('synthetic',1,1,0)",
            "UPDATE employee SET name='changed'",
            "DROP INDEX ix_schedule_modification_time",
        ):
            shutil.copyfile(self.snapshot, self.clone)
            with closing(sqlite3.connect(self.clone)) as changed, changed:
                changed.execute(statement)
            with self.subTest(statement=statement):
                with self.assertRaises(maintenance.MaintenanceError):
                    maintenance.verify_migration(self.live, self.clone, before, target, plan, migration_window=window)
                with self.assertRaises(maintenance.MaintenanceError):
                    maintenance.verify_no_data_drift(self.live, self.clone, plan, target, witnessed=witness)

    def test_schema_prefix_fingerprint_rejects_changed_index_and_default(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript("CREATE TABLE a (id INTEGER PRIMARY KEY, actor_id INTEGER); CREATE INDEX ix_a_actor ON a(actor_id);")
            fingerprint = maintenance.schema_contract_hash(maintenance.reviewed_schema_prefix(db, "base", ("a",)))
            plan = Mock(schema_tables=("a",), schema_prefix_contracts=({"migrationId": "base", "sha256": fingerprint},))
            maintenance.require_reviewed_schema(db, plan, 0)
            db.execute("DROP INDEX ix_a_actor")
            db.execute("CREATE UNIQUE INDEX ix_a_actor ON a(actor_id)")
            with self.assertRaisesRegex(maintenance.MaintenanceError, "reviewed schema prefix 0"):
                maintenance.require_reviewed_schema(db, plan, 0)
            db.executescript("DROP TABLE a; CREATE TABLE a (id INTEGER PRIMARY KEY, actor_id INTEGER DEFAULT 0); "
                             "CREATE INDEX ix_a_actor ON a(actor_id);")
            with self.assertRaisesRegex(maintenance.MaintenanceError, "reviewed schema prefix 0"):
                maintenance.require_reviewed_schema(db, plan, 0)

    def test_notepad_tooling_review_must_cover_every_changed_reviewed_path(self):
        baseline, target = maintenance.NOTEPAD_RELEASE_BASELINE, "a" * 40
        old, new = "b" * 40, "c" * 40
        helper = "deploy/security/gf3_prepare_release.py"
        ci = ".github/workflows/ci.yml"
        rehearsals = "deploy/security/tests/rehearse_release.py"
        workflows = (".github/workflows/browser-diagnostics.yml", ".github/workflows/ci-nightly.yml")
        diff = "".join(f":100644 100644 {old} {new} M\0{path}\0" for path in (helper, ci, rehearsals))
        diff += "".join(f":000000 100644 {'0' * 40} {new} A\0{path}\0" for path in workflows)
        git = Mock(side_effect=lambda command, *_: diff if command == "diff" else new)
        inputs = {path: {"status": "M", "before": old, "after": new} for path in (ci, rehearsals)}
        inputs.update({path: {"status": "A", "before": None, "after": new} for path in workflows})
        review = {"before": baseline, "target": target, "blobs": {helper: new},
                  "reviewed_build_inputs": inputs}
        self.assertEqual(maintenance.bootstrap_paths(git, baseline, target, json.dumps(review)), {helper, *inputs})
        for workflow in workflows:
            missing = {path: entry for path, entry in inputs.items() if path != workflow}
            wrong_blob = {**inputs, workflow: {**inputs[workflow], "after": old}}
            wrong_status = {**inputs, workflow: {**inputs[workflow], "status": "M"}}
            for invalid_inputs in (missing, wrong_blob, wrong_status):
                with self.subTest(workflow=workflow, inputs=invalid_inputs), self.assertRaises(maintenance.MaintenanceError):
                    maintenance.bootstrap_paths(git, baseline, target, json.dumps({**review, "reviewed_build_inputs": invalid_inputs}))
        for invalid in (
            b"", b"{invalid", b"[]", json.dumps({**review, "target": "d" * 40}), json.dumps({**review, "before": old}),
            json.dumps({**review, "blobs": {}}), json.dumps({**review, "blobs": {helper: old}}),
            json.dumps({**review, "reviewed_build_inputs": {ci: review["reviewed_build_inputs"][ci]}}),
            json.dumps({**review, "blobs": {**review["blobs"], "GF3.WebApi/Program.cs": new}}),
        ):
            with self.subTest(review=invalid), self.assertRaises(maintenance.MaintenanceError):
                maintenance.bootstrap_paths(git, baseline, target, invalid)
        diff += f":000000 100644 {'0' * 40} {new} A\0.github/workflows/unreviewed.yml\0"
        with self.assertRaisesRegex(maintenance.MaintenanceError, "Unreviewed critical build input"):
            maintenance.bootstrap_paths(git, baseline, target, json.dumps(review))

    def test_direct_tooling_prior_input_requires_reviewed_historical_blob_and_exact_scope(self):
        before, target = maintenance.WORKFLOW_DIRECT_BASELINE, "b" * 40
        path, blob = "scripts/agent/check.py", "1" * 40
        diff = f":000000 100644 {'0' * 40} {blob} A\0{path}\0"
        review = {"before": before, "target": target, "blobs": {},
                  "reviewed_build_inputs": {path: {"status": "A", "before": None, "after": blob}}}
        historical = {f"{maintenance.WORKFLOW_RELEASE_BASELINE}:{path}": blob}
        def git(command, *args):
            return diff if command == "diff" else historical[args[0]]

        self.assertEqual(maintenance.bootstrap_paths(git, before, target, json.dumps(review)), {path})
        with self.assertRaises(maintenance.MaintenanceError):
            maintenance.bootstrap_paths(git, before, target, b"")
        with self.assertRaises(maintenance.MaintenanceError):
            maintenance.bootstrap_paths(git, before, target, json.dumps({**review, "reviewed_build_inputs": {}}))
        with self.assertRaises(maintenance.MaintenanceError):
            maintenance.bootstrap_paths(git, maintenance.WORKFLOW_RELEASE_BASELINE, target,
                                        json.dumps({**review, "before": maintenance.WORKFLOW_RELEASE_BASELINE}))
        historical[f"{maintenance.WORKFLOW_RELEASE_BASELINE}:{path}"] = "2" * 40
        with self.assertRaisesRegex(maintenance.MaintenanceError, "reviewed intermediate revision"):
            maintenance.bootstrap_paths(git, before, target, json.dumps(review))

    def test_notepad_reviewed_recovery_and_qualification_reject_row_schema_and_sequence_drift(self):
        contracts = maintenance.NOTEPAD_SCHEMA_PREFIX_CONTRACTS
        original_ids = (contracts[0]["migrationId"],)
        target_ids = original_ids + maintenance.NOTEPAD_RELEASE_MIGRATIONS
        git = lambda _, path: maintenance.NOTEPAD_RELEASE_BLOBS[Path(path).stem]
        plan = maintenance.migration_plan(git, maintenance.NOTEPAD_RELEASE_BASELINE, "a" * 40, target_ids[1:])
        paths = [self.root / f"notepad-prefix-{prefix}.db" for prefix in range(3)]
        for prefix, (path, contract) in enumerate(zip(paths, contracts, strict=True)):
            with closing(sqlite3.connect(path)) as db, db:
                db.executescript("""
                    CREATE TABLE manager_account(id INTEGER PRIMARY KEY);
                    INSERT INTO manager_account VALUES (1), (2);
                    CREATE TABLE manager_notepad_state(manager_account_id INTEGER PRIMARY KEY, height INTEGER);
                    INSERT INTO manager_notepad_state VALUES (1, 777);
                    CREATE TABLE employee(id INTEGER PRIMARY KEY, name TEXT);
                    INSERT INTO employee VALUES (1, 'fixture');
                    CREATE TABLE __EFMigrationsHistory(MigrationId TEXT PRIMARY KEY, ProductVersion TEXT NOT NULL);
                    """)
                for kind, _, _, sql in contract["schemaObjects"]:
                    if kind == "table":
                        db.execute(sql)
                indexes = {name: sql for kind, name, _, sql in contract["schemaObjects"] if kind == "index"}
                for table in contract["tables"]:
                    for item in reversed(table["indexes"]):
                        name = item["row"][1]
                        if name in indexes:
                            db.execute(indexes[name])
                db.execute("""INSERT INTO manager_note
                    (id, manager_account_id, title, content, color, created_at_utc, updated_at_utc)
                    VALUES (1, 1, 'fixture', 'legacy', 'blue', 'created', 'updated')""")
                db.execute("UPDATE sqlite_sequence SET seq=9001 WHERE name='manager_note'")
                db.executemany("INSERT INTO __EFMigrationsHistory VALUES (?, '10.0.9')",
                               [(item,) for item in target_ids[:prefix + 1]])
            self.assertEqual(maintenance.verify_no_data_drift(paths[0], path, plan), prefix)
        maintenance.verify_migration(paths[0], paths[2], original_ids, target_ids, plan)
        for sql in (
            "UPDATE manager_note SET title='changed'",
            "DELETE FROM manager_note",
            "UPDATE manager_notepad_state SET height=900",
            "UPDATE employee SET name='changed'",
            "UPDATE manager_note SET is_pinned=1",
            "UPDATE manager_note SET edit_expires_at_ms=1",
            "INSERT INTO manager_note_folder VALUES (1,1,'folder','created','updated')",
            "INSERT INTO manager_note_share VALUES (1,2)",
            "INSERT INTO manager_note_tag VALUES (1,1,'tag','created')",
            "INSERT INTO manager_note_tag_link VALUES (1,1)",
            "INSERT INTO manager_note_version VALUES (1,1,1,'title','content','blue','created',1)",
            "DROP INDEX IX_manager_note_version_note_id_revision",
            "CREATE INDEX extra ON employee(name)",
            "DELETE FROM __EFMigrationsHistory WHERE MigrationId LIKE '%EditSessions'",
            "UPDATE __EFMigrationsHistory SET ProductVersion='different' WHERE MigrationId LIKE '%ContentBlocks'",
            "UPDATE sqlite_sequence SET seq=9002 WHERE name='manager_note'",
            "UPDATE manager_note SET manager_account_id=999",
        ):
            with self.subTest(sql=sql):
                shutil.copyfile(paths[2], self.clone)
                with closing(sqlite3.connect(self.clone)) as db, db:
                    db.execute(sql)
                with self.assertRaises(maintenance.MaintenanceError):
                    maintenance.verify_no_data_drift(paths[0], self.clone, plan)
                with self.assertRaises(maintenance.MaintenanceError):
                    maintenance.verify_migration(paths[0], self.clone, original_ids, target_ids, plan)

    def test_correction_sequence_accepts_only_the_reviewed_rebuild_value_before_rollback(self):
        for path, high in ((self.snapshot, 9001), (self.clone, 4)):
            with closing(sqlite3.connect(path)) as db, db:
                db.executescript("CREATE TABLE shift_correction_request(id INTEGER PRIMARY KEY AUTOINCREMENT);"
                                 "INSERT INTO shift_correction_request VALUES (4);")
                db.execute("UPDATE sqlite_sequence SET seq=?", (high,))
        with closing(sqlite3.connect(self.snapshot)) as before, closing(sqlite3.connect(self.clone)) as after:
            self.assertEqual(maintenance.reviewed_correction_sequence(before, after, 4), (9001, 4))
            with self.assertRaisesRegex(maintenance.MaintenanceError, "outside the reviewed correction rebuild"):
                maintenance.reviewed_correction_sequence(before, after, 3)
            with after:
                after.execute("UPDATE sqlite_sequence SET seq=5")
            with self.assertRaisesRegex(maintenance.MaintenanceError, "outside the reviewed correction rebuild"):
                maintenance.reviewed_correction_sequence(before, after, 4)
            with after:
                after.execute("UPDATE sqlite_sequence SET seq=4")
        maintenance.preserve_reviewed_correction_sequence(self.clone, 9001, 4)
        with closing(sqlite3.connect(self.clone)) as after:
            self.assertEqual(maintenance.sequence_values(after), {"shift_correction_request": 9001})

    def test_reviewed_build_inputs_require_exact_null_delimited_git_diff(self):
        path = "GF3.WebApi/WebApi.csproj"
        old, new = "a" * 40, "b" * 40
        review = {"before": "before", "target": "target", "blobs": {},
                  "reviewed_build_inputs": {path: {"status": "M", "before": old, "after": new}}}
        git = Mock(return_value=f":100644 100644 {old} {new} M\0{path}\0")
        self.assertEqual(maintenance.bootstrap_paths(git, "before", "target", json.dumps(review)), {path})
        git.assert_called_once_with("diff", "--raw", "--no-abbrev", "--no-renames", "--no-ext-diff",
                                    "-z", "before", "target", "--")
        git.return_value += f":100644 100644 {old} {new} M\0Elsewhere.csproj\0"
        with self.assertRaisesRegex(maintenance.MaintenanceError, "Unreviewed critical build input"):
            maintenance.bootstrap_paths(git, "before", "target", json.dumps(review))

    def test_only_complete_regular_append_only_migrations_pass(self):
        migration = f"{maintenance.MIGRATIONS}/{AFTER[-1]}"

        def record(status, path, new="100644", old="000000"):
            return f":{old} {new} {'0' * 40} {'a' * 40} {status}\0{path}\0"

        def git(*args):
            if args[0] == "diff":
                return diff
            if args[0] == "grep":
                ids = BEFORE if args[-3] == "before" else AFTER
                return "".join(f'    [Migration("{value}")]\n' for value in ids)
            self.assertEqual(args, ("merge-base", "--is-ancestor", "before", "target"))
            return ""

        valid = record("A", migration + ".cs") + record("A", migration + ".Designer.cs")
        diff = valid
        self.assertEqual(maintenance.classify(git, "before", "target")[1:], (BEFORE, AFTER))
        diff = valid + record("M", "FrontEnd/app.txt", old="100644")
        self.assertEqual(maintenance.classify(git, "before", "target", lambda path: path.startswith("FrontEnd/"))[0][-1],
                         "FrontEnd/app.txt")
        for diff in (record("A", migration + ".cs"), valid + record("M", "Dockerfile", old="100644"),
                     valid + record("A", migration + "Link.cs", new="120000"),
                     valid + record("D", "DataAccessLayer/Migrations/old.cs", new="000000", old="100644")):
            with self.subTest(diff=diff), self.assertRaises(maintenance.MaintenanceError):
                maintenance.classify(git, "before", "target")

    def test_final_backup_and_once_only_recovery_preserve_rows(self):
        bundle = self.root / "bundle"
        bundle.mkdir()
        journal = maintenance.Journal(self.root, bundle, lambda path, body: path.write_text(json.dumps(body)))
        journal.begin({"before": BEFORE[0], "target": AFTER[-1]})
        journal.advance("FENCING")
        journal.advance("FENCED")
        quiet = Mock()
        backup = maintenance.final_backup(self.live, bundle, BEFORE, quiet,
                                          lambda metadata: journal.advance("BACKED_UP", backup=metadata))
        journal.advance("MIGRATING")
        with closing(sqlite3.connect(self.live)) as db, db:
            self.apply(db)
        maintenance.verify_no_data_drift(bundle / "final.db", self.live, COLUMNS, AFTER)
        maintenance.restore_database(self.live, bundle, backup, quiet, lambda: journal.advance("RESTORING"))
        with closing(sqlite3.connect(self.live)) as db:
            maintenance.verify(db, BEFORE)
            self.assertEqual(db.execute("SELECT name FROM employee").fetchone(), ("Fixture Employee",))
        with closing(sqlite3.connect(bundle / "failed-database" / "live.db")) as db:
            maintenance.verify(db, AFTER)
        journal.advance("RECOVERY_READY")
        journal.advance("WRITES_MAY_RESUME")
        restarted = maintenance.Journal(self.root, bundle, journal.store)
        self.assertTrue(restarted.read()["writes_may_resume"])
        with self.assertRaises(maintenance.MaintenanceError):
            restarted.advance("RESTORING")
        restarted.fail("interrupted")
        self.assertTrue(restarted.read()["writes_may_resume"])
        with self.assertRaises(maintenance.MaintenanceError):
            restarted.begin({})

    def test_failed_or_tampered_backup_and_new_writes_fail_closed(self):
        bundle = self.root / "backup"
        bundle.mkdir()
        with patch.object(maintenance, "snapshot", side_effect=OSError("no space")):
            record = Mock()
            with self.assertRaises(OSError):
                maintenance.final_backup(self.live, bundle, BEFORE, Mock(), record)
            record.assert_not_called()
        metadata = maintenance.final_backup(self.live, bundle, BEFORE, Mock(), Mock())
        with closing(sqlite3.connect(self.live)) as db, db:
            db.execute("INSERT INTO employee VALUES (2, 'Later write', NULL)")
        with self.assertRaisesRegex(maintenance.MaintenanceError, "writes may have occurred"):
            maintenance.verify_no_data_drift(bundle / "final.db", self.live)
        with closing(sqlite3.connect(self.live)) as db, db:
            db.execute("DELETE FROM employee WHERE id = 2")
            self.apply(db)
            db.execute("UPDATE employee SET comment = 'new data'")
        with self.assertRaisesRegex(maintenance.MaintenanceError, "data in a new column"):
            maintenance.verify_no_data_drift(bundle / "final.db", self.live, COLUMNS, AFTER)
        (bundle / "final.db").write_bytes(b"damaged")
        with self.assertRaisesRegex(maintenance.MaintenanceError, "checksum"):
            maintenance.verify_final_backup(bundle, metadata)

    def test_final_backup_accepts_empty_wal_sidecars_but_detects_committed_writes(self):
        bundle = self.root / "backup"
        bundle.mkdir()
        with closing(sqlite3.connect(self.live)) as writer:
            writer.execute("PRAGMA journal_mode=WAL")
            writer.execute("INSERT INTO employee VALUES (2, 'Committed before the fence', NULL)")
            writer.commit()
        backup = maintenance.final_backup(self.live, bundle, BEFORE, Mock(), Mock())
        self.assertEqual(maintenance.database_stamp(self.live), backup["source"])
        with closing(sqlite3.connect(self.live)) as writer:
            writer.execute("INSERT INTO employee VALUES (3, 'Unexpected later write', NULL)")
            writer.commit()
            self.assertNotEqual(maintenance.database_stamp(self.live), backup["source"])
        with closing(maintenance.open_db(bundle / "final.db", "ro")) as snapshot:
            self.assertEqual(snapshot.execute("SELECT id FROM employee ORDER BY id").fetchall(), [(1,), (2,)])

    def test_referenced_and_fenced_full_media_bundles_validate_and_restore(self):
        vectors = json.loads((Path(__file__).parent / "fixtures" / "communication-media-vectors.json").read_text(encoding="utf-8"))
        key = vectors["legacy"]["Key"].replace("-", "").lower()
        media = self.root / maintenance.MEDIA_DIRECTORY
        media.mkdir()
        payload = b"1234"
        (media / (key + ".gif")).write_bytes(payload)
        retained = "fedcba9876543210fedcba9876543210.gif"
        (media / retained).write_bytes(b"retained")
        with closing(sqlite3.connect(self.live)) as db, db:
            db.execute("CREATE TABLE communication_message(gif_attachment_json TEXT, photo_attachment_json TEXT, content_blocks_json TEXT)")
            db.execute("INSERT INTO communication_message VALUES (?, ?, ?)",
                       (json.dumps(vectors["legacy"]), json.dumps(vectors["photo"]), json.dumps(vectors["blocks"])))
        with closing(sqlite3.connect(self.live)) as db:
            refs = maintenance.referenced_media(db)
        self.assertEqual(refs, {key + ".gif": len(payload)})
        referenced = self.root / "referenced"
        referenced.mkdir()
        maintenance.snapshot(self.live, referenced / "SQLite.db", BEFORE)
        entries = maintenance.copy_media_snapshot(referenced / "SQLite.db", media, referenced / maintenance.MEDIA_DIRECTORY)
        manifest = maintenance._write_backup_manifest(referenced, referenced / "SQLite.db", entries, "referenced")
        self.assertEqual(maintenance.verify_backup_bundle(referenced, manifest), referenced / "SQLite.db")
        self.assertEqual({path.name for path in (referenced / maintenance.MEDIA_DIRECTORY).iterdir()}, {key + ".gif"})

        bundle = self.root / "fenced"
        bundle.mkdir()
        backup = maintenance.final_backup(self.live, bundle, BEFORE, Mock(), Mock())
        (media / (key + ".gif")).write_bytes(b"changed-media-bytes")
        maintenance.restore_database(self.live, bundle, backup, Mock(), Mock())
        self.assertEqual((media / (key + ".gif")).read_bytes(), payload)
        self.assertEqual((media / retained).read_bytes(), b"retained")
        self.assertEqual((bundle / "failed-database" / maintenance.MEDIA_DIRECTORY / (key + ".gif")).read_bytes(), b"changed-media-bytes")

    def test_media_parser_rejects_duplicate_keys_invalid_size_and_missing_files(self):
        key = "0123456789abcdef0123456789abcdef"
        with closing(sqlite3.connect(self.live)) as db, db:
            db.execute("CREATE TABLE communication_message(gif_attachment_json TEXT, photo_attachment_json TEXT, content_blocks_json TEXT)")
            db.execute("INSERT INTO communication_message VALUES (?, NULL, NULL)",
                       ('{"Key":"' + key + '","key":"' + key + '","Size":1}',))
        with closing(sqlite3.connect(self.live)) as db:
            with self.assertRaises(maintenance.MaintenanceError):
                maintenance.referenced_media(db)

    def test_ordinary_release_backup_includes_referenced_media_from_db_override(self):
        key = "0123456789abcdef0123456789abcdef"
        media = self.root / maintenance.MEDIA_DIRECTORY
        media.mkdir()
        payload = b"ordinary-backup-media"
        (media / (key + ".gif")).write_bytes(payload)
        with closing(sqlite3.connect(self.live)) as db, db:
            db.execute("CREATE TABLE communication_message(gif_attachment_json TEXT)")
            db.execute("INSERT INTO communication_message VALUES (?)", (json.dumps({"Key": key, "Size": len(payload)}),))
        bundle = self.root / "ordinary"
        bundle.mkdir()
        release.backup(bundle, "unused", self.live)
        self.assertEqual((bundle / maintenance.MEDIA_DIRECTORY / (key + ".gif")).read_bytes(), payload)
        self.assertEqual(maintenance.verify_backup_bundle(bundle).name, "SQLite.db")

    def test_process_death_keeps_the_persisted_reopen_boundary(self):
        source = """
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import gf3_maintenance as maintenance
import gf3_release as release
state = Path(sys.argv[2])
journal = maintenance.Journal(state, state / "bundle", release.store)
journal.begin({})
for phase in ("FENCING", "FENCED", "BACKED_UP", "MIGRATING", "VERIFYING",
              "ACTIVATING_GIT", "READY_TO_REOPEN", "WRITES_MAY_RESUME"):
    journal.advance(phase)
print("ready", flush=True)
time.sleep(10)
"""
        with subprocess.Popen([sys.executable, "-c", source, str(Path(maintenance.__file__).parent), str(self.root)],
                              stdout=subprocess.PIPE, text=True) as process:
            self.assertEqual(process.stdout.readline().strip(), "ready")
            process.kill()
            process.wait(timeout=5)
        with patch.object(release, "STATE", self.root), self.assertRaisesRegex(release.ReleaseError, "unfinished"):
            release.no_active_maintenance()
        journal = maintenance.Journal(self.root, self.root / "bundle", release.store)
        self.assertTrue(journal.read()["writes_may_resume"])
        with self.assertRaises(maintenance.MaintenanceError):
            journal.advance("RESTORING")

    def test_release_engine_checks_exact_authorization_and_consumes_it_once(self):
        target = "a" * 40
        before = "b" * 40
        nonce = "c" * 64
        image = "sha256:" + "d" * 64
        bundle = self.root / f"maintenance-{target[:12]}-fixture"
        bundle.mkdir(mode=0o700)
        capability = bundle / "capability.json"
        consumed = bundle / "capability-consumed.json"
        reviewed = (before, None, None, (), b"env", b"review", (), (), b"compose", (34, 2))
        permit = {"nonce": nonce, "target": target, "before": before, "review": "review-digest", "image": image,
                  "migrations": "migration-digest", "expires": 1010}
        audit = {"stage": "passed", "target": target, "before": before, "image": image, "ci": [34, 2]}
        release.store(bundle / "rehearsal.json", audit)

        def load_helper(_, namespace):
            namespace.update(maintenance_state=lambda *_args, **_kwargs: reviewed,
                             review_digest=lambda _: "review-digest",
                             maintenance_changes=lambda *_: ([], BEFORE, AFTER, COLUMNS),
                             candidate=lambda *_: nullcontext(self.root))

        with (patch.object(release, "STATE", self.root),
              patch.object(release, "protected_json", side_effect=lambda path: json.loads(path.read_bytes())),
              patch.object(release, "safe_path"),
              patch.object(release.time, "time", return_value=1000),
              patch.object(release, "git", side_effect=lambda op, *_: (
                  "https://github.com/OlehProtsun/GF3\n" if op == "remote" else target + "\n")) as git,
              patch.object(release, "maintenance_tool", return_value=maintenance),
              patch.object(release, "exec", side_effect=load_helper, create=True),
              patch.object(release, "migration_fingerprint", side_effect=lambda _, sha: (
                  "migration-digest" if sha == target else "prior-digest")),
              patch.object(release, "docker_json", return_value=[{
                  "Id": image, "Config": {"Labels": {"org.opencontainers.image.revision": target}},
              }]),
              patch.object(release, "preflight", side_effect=release.ReleaseError("staging stopped for test"))
              as preflight):
            with self.assertRaises(FileNotFoundError):
                release.maintenance_deploy(bundle, target, nonce)
            for stale in ({"nonce": "e" * 64}, {"target": before}, {"expires": 999}):
                with self.subTest(stale=tuple(stale)):
                    release.store(capability, {**permit, **stale})
                    with self.assertRaisesRegex(release.ReleaseError, "authorization does not match"):
                        release.maintenance_deploy(bundle, target, nonce)
            git.assert_not_called()
            release.store(capability, permit)
            release.store(bundle / "rehearsal.json", {**audit, "ci": [34, 1]})
            with self.assertRaisesRegex(release.ReleaseError, "state changed after maintenance approval"):
                release.maintenance_deploy(bundle, target, nonce)
            self.assertFalse(consumed.exists())
            preflight.assert_not_called()
            release.store(bundle / "rehearsal.json", audit)
            with self.assertRaisesRegex(release.ReleaseError, "staging stopped for test"):
                release.maintenance_deploy(bundle, target, nonce)
            self.assertEqual(json.loads(consumed.read_bytes()), permit)
            self.assertFalse(capability.exists())
            release.store(capability, permit)
            with self.assertRaisesRegex(release.ReleaseError, "already consumed"):
                release.maintenance_deploy(bundle, target, nonce)
            preflight.assert_called_once()


if __name__ == "__main__":
    unittest.main()
