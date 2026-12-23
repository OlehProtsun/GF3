"""Disposable deployment/recovery exercise. Run only on a local or CI Docker engine."""

import ast
import errno
import importlib.util
from contextlib import closing, nullcontext
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch


HERE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("gf3_release", HERE / "gf3_release.py")
release = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = release
spec.loader.exec_module(release)
spec = importlib.util.spec_from_file_location("gf3_guard", HERE / "gf3_guard.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)
spec = importlib.util.spec_from_file_location("gf3_maintenance", HERE / "gf3_maintenance.py")
maintenance = importlib.util.module_from_spec(spec)
spec.loader.exec_module(maintenance)
spec = importlib.util.spec_from_file_location("gf3_prepare_release", HERE / "gf3_prepare_release.py")
prepare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prepare)
if os.name == "nt":
    release.ENV = dict(os.environ)
    release.ENV.pop("DOCKER_HOST", None)


def diagnostic_command(*args, cwd=None, timeout=120, capture=True, check=True, data=None, extra_env=None):
    if args[0] == "git":
        return production_command(*args, cwd=cwd, timeout=timeout, capture=capture, check=check,
                                  data=data, extra_env=extra_env)
    result = subprocess.run(args, cwd=cwd, env={**release.ENV, **(extra_env or {})}, timeout=timeout, text=True, input=data,
                            capture_output=capture)
    if check and result.returncode:
        raise release.ReleaseError(f"{args[0]} {args[1]} failed (exit {result.returncode}): {result.stderr or ''}")
    return result.stdout if capture else ""


production_command = release.command
HISTORICAL_PRIOR = "353f8e23dbd3f6c9989e7df2198346b72c700487"
HISTORICAL_TARGET = "1175c39461e149a7bb35f428babed28279727899"
HISTORICAL_TARGET_IMAGE = "gf3-web:maintenance-target"
NOTEPAD_BASELINE_IMAGE = "gf3-web:prod2-notepad-baseline"
CORRECTION_BASELINE = "b392451c32fa990cc86391cee53f57577b17ea28"
CORRECTION_BASELINE_IMAGE = "gf3-web:prod2-correction-baseline"
WORKFLOW_BASELINE_IMAGE = "gf3-web:prod2-workflow-baseline"
ACTIVITY_BASELINE_IMAGE = "gf3-web:prod2-app-activity-baseline"
# CI-only qualification: these values do not authorize any host deployment.
HERO_BASELINE = "465a2d840563583e237436472259354bd13bdf13"
HERO_BASELINE_IMAGE = "gf3-web:prod2-employee-hero-baseline"
# Immutable merged PR #207. Never treat a future candidate as the one-migration Hero pairing.
HERO_TARGET = "610ba19eab2b342cd24775ee5290d70e1a39be00"
HERO_TARGET_IMAGE = "gf3-web:prod2-employee-hero-target"
HERO_MIGRATION = "20261219160000_AddEmployeeHeroThemes"
HERO_BLOB = "2d432f0bdcd90cf3277b771230661794b7f09b03"
HERO_SCHEMA_PREFIXES = (
    "546204a5b2139b198f08c34cc2f3a72ca31c55128df11cebd2bf7c5bf7b10a2d",
    "3dc5bfb5fcc36a7da0440c22b20d4e3afdbc9b703cac926063bafbc3a3b958e7",
)
CANDIDATE_IMAGE = "gf3-web:ci"
ONE_BUNDLE_SCENARIOS = ("full-chain", "final-backup-failure", "final-backup-fence-lost")


def free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def rehearse_migrations(root, revision, candidate_image):
    """Exercise the exact pinned PROD2-to-candidate migration on a seeded synthetic DB."""
    repo = HERE.parents[1]

    def git(*args):
        return release.git(*args, root=repo)

    target = maintenance.migration_ids(git, revision)
    baseline = maintenance.REVIEWED_SCHEMA_PREFIX_CONTRACTS[0]["migrationId"]
    cutoff = target.index(baseline) + 1
    before, added = target[:cutoff], target[cutoff:]
    assert added == maintenance.REVIEWED_RELEASE_MIGRATIONS
    columns = maintenance.migration_plan(git, maintenance.RELEASE_BASELINE, revision, added)
    image, = release.docker_json("image", "inspect", candidate_image)
    source_dir = repo / "GF3.Tests/TestResults/release-baseline"
    source_db = source_dir / "SQLite.db"
    source_media = source_dir / maintenance.MEDIA_DIRECTORY
    assert source_db.is_file() and source_media.is_dir(), "Synthetic pinned PROD2 fixture artifact is missing"
    with closing(sqlite3.connect(source_db)) as db:
        maintenance.verify(db, before)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("SELECT COUNT(*) FROM employee").fetchone()[0] >= 2
        assert db.execute("SELECT COUNT(*) FROM shift_swap_request").fetchone()[0] >= 1
        assert db.execute("SELECT COUNT(*) FROM shift_correction_request").fetchone()[0] >= 1
        assert db.execute("SELECT COUNT(*) FROM workflow_log_entry").fetchone()[0] >= 1
        assert db.execute("SELECT COUNT(*) FROM communication_message").fetchone()[0] >= 1
        assert dict(db.execute("SELECT name,seq FROM sqlite_sequence")).get("shift_correction_request", 0) >= 9001
    frozen = root / "maintenance-backup.db"
    maintenance.snapshot(source_db, frozen, before, quiesced=True)
    shutil.copytree(source_media, root / maintenance.MEDIA_DIRECTORY)

    # Exercise protected prefix classification and data-preserving rollback checks from each
    # independently generated EF state, including the correction AUTOINCREMENT high-water mark.
    prefix_directory = source_dir / "prefixes"
    for prefix in range(len(added) + 1):
        prefix_db = prefix_directory / f"prefix-{prefix}.db"
        assert prefix_db.is_file(), f"Synthetic EF prefix {prefix} is missing"
        assert maintenance.verify_no_data_drift(frozen, prefix_db, columns, target) == prefix
    recovered = root / "maintenance-recovered.db"
    maintenance.snapshot(frozen, recovered, before)
    assert maintenance.verify_no_data_drift(frozen, recovered, columns, target) == 0

    dirty = root / "maintenance-dirty.db"
    shutil.copyfile(source_dir / "prefixes/prefix-1.db", dirty)
    with closing(sqlite3.connect(dirty)) as db, db:
        db.execute("UPDATE employee SET first_name = first_name || ' drift' WHERE id = (SELECT MIN(id) FROM employee)")
    try:
        maintenance.verify_no_data_drift(frozen, dirty, columns, target)
    except maintenance.MaintenanceError as error:
        assert "Database writes may have occurred" in str(error)
    else:
        raise AssertionError("Recovery accepted changed legacy employee data")
    unknown = root / "maintenance-unknown.db"
    shutil.copyfile(source_db, unknown)
    with closing(sqlite3.connect(unknown)) as db, db:
        db.execute("ALTER TABLE employee_account ADD COLUMN unreviewed TEXT")
    try:
        maintenance.verify_no_data_drift(frozen, unknown, columns, target)
    except maintenance.MaintenanceError as error:
        assert "reviewed schema prefix" in str(error)
    else:
        raise AssertionError("Recovery accepted an unknown partial schema")

    maintenance.rehearse(release.command, release.docker_json, image["Id"], root, frozen, before, target, columns)
    maintenance.rehearse(release.command, release.docker_json, image["Id"], root, frozen, before, target, columns,
                         verify_modes=True)
    print("Maintenance rehearsal passed: full seven-migration chain, eight schema prefixes, row preservation, media, and safe rollback")

    # Make the first new-column migration fail after the swap-index prefix has committed.
    table, name, affinity = columns.nullable_columns[0]
    fixture = root / "maintenance-failed-prefix.db"
    shutil.copyfile(frozen, fixture)
    with closing(sqlite3.connect(fixture)) as db, db:
        db.execute(f'ALTER TABLE "{table}" ADD COLUMN "{name}" {affinity} NULL')
    try:
        maintenance.rehearse(release.command, release.docker_json, image["Id"], root, fixture, before, target, columns)
    except maintenance.MaintenanceError as error:
        assert "Candidate stopped before rehearsal health passed" in str(error)
    else:
        raise AssertionError("Injected full-chain migration failure passed the isolated rehearsal")
    finally:
        assert not list(root.glob("clone-*"))
    with closing(sqlite3.connect(frozen)) as db:
        maintenance.verify(db, before)
    assert maintenance.media_stamp(root / maintenance.MEDIA_DIRECTORY) == maintenance.media_stamp(source_media)
    print("Maintenance rehearsal passed: injected mid-chain failure stayed isolated; verified baseline and media remained recoverable")


def rehearse_notepad_migrations(root, candidate_image):
    repo = HERE.parents[1]

    def git(*args):
        return release.git(*args, root=repo)

    revision = CORRECTION_BASELINE
    _, before, target = maintenance.classify(
        git, maintenance.NOTEPAD_RELEASE_BASELINE, revision,
        lambda path: path in maintenance.BOOTSTRAP_PATHS | maintenance.REVIEWED_BUILD_INPUTS
        or not prepare.critical_path(path, build_inputs=True),
    )
    added = target[len(before):]
    assert added == maintenance.NOTEPAD_RELEASE_MIGRATIONS
    columns = maintenance.migration_plan(git, maintenance.NOTEPAD_RELEASE_BASELINE, revision, added)
    assert columns.migration_blobs == tuple((key, blob, None) for key, blob in maintenance.NOTEPAD_RELEASE_BLOBS.items())
    image, = release.docker_json("image", "inspect", candidate_image)
    source_dir = repo / "GF3.Tests/TestResults/release-baseline/notepad"
    source_db, source_media = source_dir / "SQLite.db", source_dir / maintenance.MEDIA_DIRECTORY
    assert source_db.is_file() and source_media.is_dir(), "Synthetic notepad baseline artifact is missing"
    source_stamp = maintenance.digest_file(source_db)
    media_stamp = maintenance.media_stamp(source_media)
    with closing(maintenance.open_db(source_db, "ro")) as db:
        maintenance.verify(db, before)
        assert maintenance.referenced_media(db) and len(media_stamp) >= 2
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        for table in ("employee", "schedule", "schedule_slot", "shift_swap_request", "shift_correction_request", "workflow_log_entry", "communication_message"):
            assert db.execute(f"SELECT COUNT(*) FROM {maintenance.quoted(table)}").fetchone()[0] >= 1
        assert db.execute("SELECT COUNT(DISTINCT manager_account_id) FROM manager_note").fetchone()[0] == 2
        assert db.execute("SELECT COUNT(*) FROM manager_notepad_state WHERE height <> 520").fetchone()[0] >= 1
        assert maintenance.sequence_values(db)["manager_note"] >= 9001
    root.mkdir()
    frozen = root / "notepad-backup.db"
    maintenance.snapshot(source_db, frozen, before, quiesced=True)
    backup_stamp = maintenance.digest_file(frozen)
    shutil.copytree(source_media, root / maintenance.MEDIA_DIRECTORY)
    prefixes = tuple(source_dir / "prefixes" / f"prefix-{prefix}.db" for prefix in range(3))
    for prefix, path in enumerate(prefixes):
        assert path.is_file(), f"Missing synthetic notepad prefix {prefix}"
        assert maintenance.verify_no_data_drift(frozen, path, columns, target) == prefix
    maintenance.verify_migration(frozen, prefixes[2], before, target, columns)

    tampered = root / "notepad-tampered.db"
    for sql in (
        "UPDATE manager_note SET content = 'drift' WHERE id = 101",
        "UPDATE manager_note SET edit_started_at_ms = 42 WHERE id = 101",
        "INSERT INTO manager_note_share SELECT min(id), max(manager_account_id) FROM manager_note",
        "DROP INDEX IX_manager_note_version_note_id_revision",
        "UPDATE sqlite_sequence SET seq = seq + 1 WHERE name = 'manager_note'",
        "DELETE FROM __EFMigrationsHistory WHERE MigrationId LIKE '%EditSessions'",
    ):
        shutil.copyfile(prefixes[2], tampered)
        with closing(sqlite3.connect(tampered)) as db, db:
            db.execute(sql)
        for verify in (lambda: maintenance.verify_no_data_drift(frozen, tampered, columns, target),
                       lambda: maintenance.verify_migration(frozen, tampered, before, target, columns)):
            try:
                verify()
            except maintenance.MaintenanceError:
                pass
            else:
                raise AssertionError("Reviewed notepad verification accepted a changed synthetic database")

    for verify_modes in (False, True):
        maintenance.rehearse(release.command, release.docker_json, image["Id"], root, frozen, before, target, columns,
                             verify_modes=verify_modes)
    failed = root / "notepad-failed-prefix.db"
    shutil.copyfile(frozen, failed)
    with closing(sqlite3.connect(failed)) as db, db:
        db.execute("ALTER TABLE manager_note ADD COLUMN edit_session_id TEXT")
    failed_stamp = maintenance.digest_file(failed)
    try:
        maintenance.rehearse(release.command, release.docker_json, image["Id"], root, failed, before, target, columns)
    except maintenance.MaintenanceError as error:
        assert "Candidate stopped before rehearsal health passed" in str(error), str(error)
    else:
        raise AssertionError("The injected notepad migration failure unexpectedly passed")
    assert not list(root.glob("clone-*"))
    assert maintenance.digest_file(failed) == failed_stamp
    assert maintenance.digest_file(frozen) == backup_stamp
    assert maintenance.digest_file(source_db) == source_stamp
    assert maintenance.media_stamp(root / maintenance.MEDIA_DIRECTORY) == maintenance.media_stamp(source_media) == media_stamp
    print("Notepad maintenance rehearsal passed: two migrations, three schema prefixes, data/media preservation and isolated failure")


def maintenance_scenario(root, previous, candidate, baseline, git_dir, before, sha, scenario, sql, tags, columns, added,
                         candidate_image):
    """Run the real maintenance engine on the runner's disposable Docker volume and nftables."""
    database = release.maintenance_database(baseline[2])
    database_inode = database.stat().st_ino
    with closing(sqlite3.connect(database)) as db:
        historical = tuple(row[0] for row in db.execute('SELECT MigrationId FROM "__EFMigrationsHistory" ORDER BY MigrationId'))
    assert not set(historical).intersection(added)
    expected = historical + added
    media_before = maintenance.media_stamp(database.parent / maintenance.MEDIA_DIRECTORY)
    full_chain = scenario in ONE_BUNDLE_SCENARIOS
    if not full_chain:
        data = root / "recovery"
        data.mkdir(mode=0o700)
        journal = maintenance.Journal(release.STATE, data, release.store)
        journal.begin({"before": before, "target": sha})
    release.activate(previous)
    timer = [True, True]
    real_command = release.command
    original_git = release.git
    original_verify = release.verify_web
    final_verify_failed = False
    real_migrate = release.migrate_fenced
    real_restore = maintenance.restore_database
    assert subprocess.run(["nft", "list", "table", "inet", "gf3_maintenance"], capture_output=True).returncode != 0

    def local_command(*args, **kwargs):
        if args[0] != "systemctl":
            return real_command(*args, **kwargs)
        if args[1] == "show" and args[2].endswith(".service"):
            return "inactive\n"
        if args[1] == "show":
            return (f"ActiveState={'active' if timer[1] else 'inactive'}\n"
                    f"UnitFileState={'enabled' if timer[0] else 'disabled'}\n")
        if args[2].endswith(".timer"):
            if args[1] in ("enable", "disable"):
                timer[0] = args[1] == "enable"
            else:
                timer[1] = args[1] == "start"
        return ""

    def git(*args, root=None):
        if scenario == "git-failure" and "merge" in args:
            raise release.ReleaseError("synthetic Git activation failure")
        return original_git(*args, root=root or git_dir)

    def guard_result(bundle, *args):
        if scenario == "guard-failure":
            raise release.ReleaseError("synthetic Guard failure")
        def fixture_feed(_):
            raise OSError("offline synthetic fixture")

        updater = guard.Guard(release.RUNTIME, root, fetch=fixture_feed,
                              run_command=lambda args, **options: subprocess.run(args, env=release.ENV, **options))
        updater.compose = ["docker", *release.compose_args(), "-f", str(bundle / "compose.json"), "exec", "-T", "nginx"]
        if args[0] == "run":
            state = updater.state()
            state["bans"]["8.8.8.8"] = {"expires": time.time() + 3600, "reason": "manual"}
            updater.save_state(state)
        return updater.execute(guard.arguments(args))

    def observe_web(bundle, acme=True, address=None):
        nonlocal final_verify_failed
        if scenario == "failure-after-open" and not final_verify_failed:
            journal_state = journal.read()
            result = subprocess.run(["nft", "list", "table", "inet", "gf3_maintenance"], capture_output=True)
            if journal_state["writes_may_resume"] and result.returncode != 0:
                sql("INSERT INTO rehearsal_marker VALUES ('arrived-after-reopen')")
                final_verify_failed = True
                raise release.ReleaseError("synthetic failure after reopening")
        try:
            return original_verify(bundle, acme, address)
        except release.ReleaseError:
            scope = "private Docker address" if address is not None else "published loopback"
            print(f"Maintenance web verification failed via {scope}: {bundle.name}", flush=True)
            raise

    def simulate_restart(*args):
        if scenario == "migration-before-start":
            raise release.ReleaseError("Synthetic failure before the first migration")
        if scenario == "fence-lost":
            # Exercise the same hazards as a reboot without rebooting the GitHub runner:
            # the kernel table disappears and the Docker daemon re-reads restart policies.
            real_command("nft", "delete", "table", "inet", "gf3_maintenance")
            real_command("systemctl", "restart", "docker")
        result = real_migrate(*args)
        if scenario in {"migration-failure", "partial-restore"}:
            raise release.ReleaseError("Synthetic failure after the migration chain")
        return result

    def interrupt_restore(database, bundle, metadata, assert_quiet, consume_restore, expected_stamp, record_progress):
        assert scenario not in {"final-backup-failure", "final-backup-fence-lost", "migration-before-start"}, (
            "Pre-migration recovery must never replace SQLite"
        )
        def progress(value):
            record_progress(value)
            if scenario == "partial-restore" and value["stage"] == "database-installed":
                raise OSError("synthetic interruption before media installation")

        return real_restore(database, bundle, metadata, assert_quiet, consume_restore, expected_stamp, progress)

    try:
        with (patch.object(release, "command", local_command), patch.object(release, "git", git),
              patch.object(release, "guard_result", guard_result), patch.object(release, "verify_web", observe_web),
              patch.object(release, "migrate_fenced", simulate_restart),
              patch.object(maintenance, "restore_database", interrupt_restore)):
            if full_chain:
                rehearse_one_bundle(root, previous, candidate, baseline, before, sha, scenario,
                                    historical, expected, columns, tags, sql, candidate_image)
                assert timer == ([True, False] if scenario == "final-backup-fence-lost" else [True, True])
                return
            try:
                release.maintenance_cutover(maintenance, journal, candidate, previous, before, sha, baseline,
                                            historical, expected, columns)
            except release.ReleaseError as error:
                if scenario == "migration-before-start":
                    assert "recovered using the existing SQLite database" in str(error), str(error)
                    assert database.stat().st_ino == database_inode and not (data / "failed-database").exists()
                elif scenario in {"migration-failure", "git-failure", "guard-failure"}:
                    assert "were recovered" in str(error), str(error)
                elif scenario == "fence-lost":
                    assert journal.read()["phase"] == "RECOVERY_REQUIRED" and not (data / "failed-database").exists()
                    assert all(not release.container(name)["State"]["Running"] for name in ("gf3-app", "nginx"))
                    with closing(sqlite3.connect(database)) as db:
                        maintenance.verify(db, historical)
                    print("Maintenance transaction remained offline after losing the fence and restarting Docker")
                    return
                elif scenario == "partial-restore":
                    state = journal.read()
                    assert state["phase"] == "RECOVERY_REQUIRED" and state["failed_in"] == "RESTORING"
                    assert state["restore_progress"]["stage"] == "database-installed"
                    assert (data / "failed-database" / maintenance.MEDIA_DIRECTORY).is_dir()
                    assert Path(state["restore_progress"]["staged_media"]).is_dir()
                    assert all(not release.container(name)["State"]["Running"] for name in ("gf3-app", "nginx"))
                    print("Interrupted database/media restore retained its evidence and stayed offline")
                    return
                elif scenario == "failure-after-open":
                    assert journal.read()["writes_may_resume"] and not (data / "failed-database").exists()
                    assert final_verify_failed, str(error)
                else:
                    raise
            else:
                assert scenario == "success"
        assert release.topology() == baseline
        recovered = scenario in {"migration-before-start", "migration-failure", "git-failure", "guard-failure"}
        activated = previous if recovered else candidate
        assert release.active_bundle() == activated
        assert maintenance.media_stamp(database.parent / maintenance.MEDIA_DIRECTORY) == media_before
        if scenario != "failure-after-open":
            maintenance.verify_migration(data / "final.db", database, historical,
                                         historical if recovered else expected, () if recovered else columns)
        with closing(sqlite3.connect(database)) as db:
            maintenance.verify(db, historical if recovered else expected)
            values = [row[0] for row in db.execute("SELECT value FROM rehearsal_marker")]
            assert len(values) == (2 if scenario == "failure-after-open" else 1)
            assert ("arrived-after-reopen" in values) == (scenario == "failure-after-open")
        if recovered:
            assert json.loads((data / "transaction.json").read_text())["phase"] == "RECOVERED"
            assert release.container("gf3-app")["Image"] == release.docker_json("image", "inspect", tags[0])[0]["Id"]
        print(f"Maintenance transaction passed on Linux Docker: {scenario}")
    finally:
        # This test operates only on a disposable runner and must clean up any fenced failure case.
        subprocess.run(["nft", "delete", "table", "inet", "gf3_maintenance"], capture_output=True)


def rehearse_one_bundle(root, previous, staged, baseline, before, target, scenario, historical, expected, columns, tags, sql,
                       candidate_image):
    """Use the real prepare and deploy entry points, with local substitutes for host trust inputs."""
    database = release.maintenance_database(baseline[2])
    media = database.parent / maintenance.MEDIA_DIRECTORY
    late_media = media / ("f" * 32 + ".gif")
    approval = root / "approved-release.conf"
    repo_digest = release.docker_json("image", "inspect", "nginx:stable-alpine")[0]["RepoDigests"][0]
    pin = "nginx@" + repo_digest.rsplit("@", 1)[1]
    release.write(approval, f"APPROVED_SHA={before}\nNGINX_IMAGE={pin}\n".encode())
    release.store(previous / "release.json", {"sha": before})
    tag = f"gf3-app:{root.name}"
    tags.append(tag)
    release.command("docker", "build", "--tag", tag, "--label", f"org.opencontainers.image.revision={target}",
                    "-", data=f"FROM {candidate_image}\n")
    image = release.docker_json("image", "inspect", tag)[0]["Id"]
    config = json.loads((staged / "compose.json").read_text())
    original_git, snapshot, manifest, backend = release.git, release.snapshot, maintenance._write_backup_manifest, release.backend
    deploy_lock = root / "deploy.lock"
    before_backup = None

    def git(*args, root=None):
        if args[:2] == ("remote", "get-url"):
            return "https://github.com/OlehProtsun/GF3.git\n"
        if args[0] == "fetch":
            return original_git("update-ref", "refs/remotes/origin/PROD2", target)
        return original_git(*args, root=None if root == release.ROOT else root)

    def state(sha, **kwargs):
        release.no_active_maintenance()
        assert sha == target and release.git("rev-parse", "HEAD").strip() == before
        assert release.active_bundle() == previous and release.topology() == baseline
        return (before, previous, {"sha": before}, prepare.read_approval(), b"fixture", b"fixture", baseline,
                tuple(release.container(name)["Id"] for name in ("gf3-app", "nginx")),
                (previous / "compose.json").read_bytes(), (1, 1))

    def changes(*_):
        return [], historical, expected, columns

    def load_helper(code, namespace):
        exec(code, namespace)
        namespace.update(APPROVAL=approval, maintenance_state=state, maintenance_changes=changes,
                         candidate=lambda *_: nullcontext(root))

    def stage(candidate, work, cidr, volume, nginx_image, app_image):
        assert (work, cidr, volume, nginx_image, app_image) == (root, baseline[1], baseline[2], pin, image)
        config["services"]["gf3-app"]["image"] = app_image
        release.save_compose(candidate, config)
        (candidate / "guard-enabled").touch()

    def capture_previous(bundle, volume):
        snapshot(bundle, volume)
        tags.extend(service["image"] for service in json.loads((bundle / "compose.json").read_text())["services"].values())

    def confirm(prompt):
        if "Begin" in prompt:
            # This write happens after the rehearsal and must be captured by the fenced backup.
            sql("INSERT INTO rehearsal_marker VALUES ('after-rehearsal')")
            late_media.write_bytes(b"synthetic late media")
            return "yes"
        return target

    def deploy(action, bundle, sha, nonce):
        assert action == "maintenance-deploy"
        assert not list(bundle.glob("rehearsal-*")) and not (bundle / "SQLite.db").exists()
        with release.lock(deploy_lock):
            release.no_active_maintenance()
            release.maintenance_deploy(bundle, sha, nonce)
        return 0

    def write_manifest(bundle, db, media_entries, mode):
        nonlocal before_backup
        journal = maintenance.Journal(release.STATE, bundle, release.store)
        journal.require_phase("FENCED")
        before_backup = maintenance.database_stamp(database)
        if scenario == "final-backup-fence-lost":
            release.command("nft", "delete", "table", "inet", "gf3_maintenance")
        if scenario != "full-chain":
            raise OSError(errno.ENOSPC, "synthetic backup manifest write failure")
        return manifest(bundle, db, media_entries, mode)

    def start_backend(bundle):
        if scenario == "final-backup-failure":
            assert maintenance.database_stamp(database) == before_backup, "Recovery altered the fenced SQLite files"
        return backend(bundle)

    with (patch.object(prepare, "release", release), patch.object(prepare, "APPROVAL", approval),
          patch.object(prepare, "DEPLOY_LOCK", deploy_lock), patch.object(prepare, "maintenance_state", state),
          patch.object(prepare, "maintenance_changes", changes), patch.object(prepare, "candidate", lambda *_: nullcontext(root)),
          patch.object(prepare, "engine", deploy), patch.object(sys.stdin, "isatty", return_value=True),
          patch("builtins.input", side_effect=confirm), patch.object(release, "git", git),
          patch.object(release, "maintenance_tool", return_value=maintenance), patch.object(release, "exec", load_helper, create=True),
          patch.object(release, "preflight"), patch.object(release, "stage_bundle", stage),
          patch.object(release, "snapshot", capture_previous), patch.object(release, "backend", start_backend),
          patch.object(maintenance, "image_id", return_value=image),
          patch.object(maintenance, "_write_backup_manifest", write_manifest)):
        try:
            assert prepare.maintenance_rehearse(target, deploy=True) == 0
        except release.ReleaseError as error:
            if scenario == "final-backup-failure":
                assert "recovered using the existing SQLite database" in str(error), str(error)
            elif scenario == "final-backup-fence-lost":
                assert "Maintenance needs intervention" in str(error), str(error)
            else:
                raise
        else:
            assert scenario == "full-chain"

    bundle, = release.STATE.glob(f"maintenance-{target[:12]}-*")
    assert (bundle / "capability-consumed.json").exists() and not (bundle / "capability.json").exists()
    assert json.loads((bundle / "rehearsal.json").read_text())["stage"] == "passed"
    assert not (bundle / "failed-database").exists()
    assert late_media.read_bytes() == b"synthetic late media"
    journal = maintenance.Journal(release.STATE, bundle, release.store)
    if scenario == "final-backup-fence-lost":
        state = journal.read()
        assert state["phase"] == "RECOVERY_REQUIRED" and state["failed_in"] == "FENCED"
        assert not state["writes_may_resume"]
        assert all(not release.container(name)["State"]["Running"] for name in ("gf3-app", "nginx"))
    else:
        assert not journal.path.exists() and release.topology() == baseline
        assert subprocess.run(["nft", "list", "table", "inet", "gf3_maintenance"], capture_output=True).returncode != 0
        state = json.loads((bundle / "transaction.json").read_text())
        if scenario == "full-chain":
            assert state["phase"] == "COMPLETED" and state["writes_may_resume"]
            assert release.active_bundle() == Path(state["candidate"])
            final = maintenance.verify_final_backup(bundle, state["backup"])
            maintenance.verify_migration(final, database, historical, expected, columns)
            assert (bundle / maintenance.MEDIA_DIRECTORY / late_media.name).read_bytes() == late_media.read_bytes()
        else:
            assert state["phase"] == "RECOVERED" and state["failed_in"] == "FENCED" and state["writes_may_resume"]
            assert "backup" not in state and not (bundle / maintenance.BACKUP_MANIFEST).exists()
            assert release.active_bundle() == previous
            assert release.container("gf3-app")["Image"] == release.docker_json("image", "inspect", tags[0])[0]["Id"]
    assert release.git("rev-parse", "HEAD", root=root / "checkout").strip() == (target if scenario == "full-chain" else before)
    with closing(maintenance.open_db(database, "ro")) as connection:
        maintenance.verify(connection, expected if scenario == "full-chain" else historical)
        assert connection.execute("SELECT value FROM rehearsal_marker WHERE value='after-rehearsal'").fetchone()
    print(f"Single-bundle maintenance rehearsal passed on Linux Docker: {scenario}")


def main(scenario=None, historical_pair=False, reviewed_chain=None):
    release.command = diagnostic_command
    project = "gf3-rehearsal-" + secrets.token_hex(5)
    network = project + "_gf3-internal"
    volume = project + "-data"
    app = f"{project}-gf3-app-1"
    marker = secrets.token_hex(16)
    # The engine rejects active bundles below world-writable parents. Use the real
    # entrypoint's permissions in the root-only hosted integration fixture.
    with tempfile.TemporaryDirectory(prefix=project, dir="/var/lib" if scenario else None) as temporary:
        root = Path(temporary)
        release.ROOT = root
        release.STATE = root / "releases"
        release.RUNTIME = root / "deploy/security/runtime"
        release.DOMAIN = "localhost"
        release.PROJECT = project
        release.NETWORK = network
        release.STATE.mkdir(mode=0o700)
        for name in ("nginx", "logs", "state"):
            (release.RUNTIME / name).mkdir(parents=True)
        deploy = root / "deploy"
        web = root / "certbot"
        (web / ".well-known/acme-challenge").mkdir(parents=True)
        for directory in (web, web / ".well-known", web / ".well-known/acme-challenge"):
            directory.chmod(0o755)  # The Nginx worker serves the ACME proof.
        for filename in ("docker-compose.yml", "docker-compose.https.yml"):
            shutil.copyfile(HERE.parent / filename, deploy / filename)
        shutil.copytree(HERE.parent / "nginx", deploy / "nginx")
        cert = root / "fullchain.pem"
        key = root / "privkey.pem"
        subprocess.run(["openssl", "req", "-x509", "-nodes", "-newkey", "rsa:2048", "-days", "2",
                        "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
                        "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
        env_file = deploy / ".env"
        previous_image, candidate_image = {
            "historical": ("gf3-web:maintenance-prior", HISTORICAL_TARGET_IMAGE),
            "seven": (HISTORICAL_TARGET_IMAGE, NOTEPAD_BASELINE_IMAGE),
            "notepad": (NOTEPAD_BASELINE_IMAGE, CORRECTION_BASELINE_IMAGE),
            None: (CANDIDATE_IMAGE, CANDIDATE_IMAGE),
        }["historical" if historical_pair else reviewed_chain]
        env_file.write_text("\n".join([
            f"GF3_IMAGE={previous_image}", "GF3_SERVER_NAME=localhost",
            "GF3_REQUIRE_EXISTING_DATABASE=false",
            "GF3_BACKUP_BEFORE_MIGRATE=true", f"GF3_DATA_VOLUME={volume}",
            "GF3_ADMIN_DEVELOPER_PASSWORD=disposable-only", "GF3_BOOTSTRAP_MANAGER_PASSWORD=743961",
            f"Jwt__SigningKey={secrets.token_hex(48)}", f"GF3_TLS_CERT_PATH={cert.as_posix()}",
            f"GF3_TLS_KEY_PATH={key.as_posix()}", f"GF3_ACME_WEBROOT={web.as_posix()}",
            f"GF3_HTTP_PORT=127.0.0.1:{free_port()}", f"GF3_HTTPS_PORT=127.0.0.1:{free_port()}",
        ]) + "\n")
        base = ("docker", "compose", "-p", project, "--env-file", str(env_file), "-f",
                str(deploy / "docker-compose.yml"), "-f", str(deploy / "docker-compose.https.yml"))
        # Use ephemeral loopback ports in the rehearsal while testing the production cutover functions.
        tags = []

        def curl(scheme, path, *args):
            bundle = current[0]
            internal = "443" if scheme == "https" else "80"
            port = release.compose(bundle, "port", "nginx", internal).strip().rsplit(":", 1)[1]
            return release.command("curl", "--noproxy", "*", "--cacert", str(cert), "-sS", "--max-time", "10",
                                   *args, f"{scheme}://localhost:{port}{path}")

        real_verify = release.verify_web

        def verify(bundle, acme=True, address=None):
            current[0] = bundle
            if address is not None:
                real_curl_at = release.curl_at

                def trusted_curl(address, scheme, path, *args):
                    return real_curl_at(address, scheme, path, "--cacert", str(cert), *args)

                with patch.object(release, "curl_at", trusted_curl):
                    return real_verify(bundle, acme, address=address)
            # The ephemeral port is different from production's port. Keep the real certificate, HTTP and ACME checks.
            def command(*args, **kwargs):
                if args[:2] == ("openssl", "s_client"):
                    port = release.compose(bundle, "port", "nginx", "443").strip().rsplit(":", 1)[1]
                    args = tuple(f"127.0.0.1:{port}" if arg == "127.0.0.1:443" else arg for arg in args)
                return real_command(*args, **kwargs)
            with patch.object(release, "command", command), patch.object(release, "curl", curl):
                real_verify(bundle, acme)

        current = [None]
        activated = []
        real_activate = release.activate
        real_command = release.command
        real_lock = release.lock
        git_dir = root / "checkout"
        git_dir.mkdir()
        release.git("init", "-b", "PROD2", root=git_dir)
        (git_dir / "release-marker").write_text("original\n")
        release.git("add", "release-marker", root=git_dir)
        release.git("-c", "user.name=GF3 Fixture", "-c", "user.email=gf3@example.test",
                    "commit", "--allow-empty", "-m", "before", root=git_dir)
        before = release.git("rev-parse", "HEAD", root=git_dir).strip()
        release.git("switch", "-c", "candidate", root=git_dir)
        (git_dir / "release-marker").write_text(marker)
        if scenario in ONE_BUNDLE_SCENARIOS:
            migrations = git_dir / "DataAccessLayer/Migrations"
            migrations.mkdir(parents=True)
            (migrations / "fixture.txt").write_text("candidate migration fingerprint\n")
        release.git("add", ".", root=git_dir)
        release.git("-c", "user.name=GF3 Fixture", "-c", "user.email=gf3@example.test",
                    "commit", "-m", "candidate", root=git_dir)
        sha = release.git("rev-parse", "HEAD", root=git_dir).strip()
        release.git("switch", "PROD2", root=git_dir)
        real_git = release.git
        if os.name != "nt":
            # A read-only status must not write the index or run its local hook.
            hooks = git_dir / ".git/hooks"
            hook = hooks / "post-index-change"
            hook.write_text("#!/bin/sh\n"
                            "if test -f .git/fixture-armed; then\n"
                            "  rm .git/fixture-armed\n"
                            "  printf 'temporary\\n' > release-marker\n"
                            "fi\n")
            hook.chmod(0o755)
            armed = git_dir / ".git/fixture-armed"
            armed.touch()
            os.utime(git_dir / "release-marker", (1000000000, 1000000000))
            assert not real_git("status", "--porcelain", root=git_dir)
            try:
                real_git("merge", "--ff-only", sha, root=git_dir)
            except release.GitMergeError as error:
                assert error.reason == "tracked changes would be overwritten"
            else:
                raise AssertionError("Index refresh hook did not reproduce Git rejection")
            (git_dir / "release-marker").write_text("original\n")
            armed.touch()
            assert not release.git_status("--porcelain", root=git_dir)
            assert armed.is_file() and (git_dir / "release-marker").read_text() == "original\n"
            armed.unlink()
            hook.unlink()
            print("Rehearsal passed: read-only status prevents index-refresh hook side effects")
        try:
            release.command(*base, "create", "--no-build", "--pull", "never", capture=False)
            bridge, = release.docker_json("network", "inspect", network)
            cidr = next(row["Subnet"] for row in bridge["IPAM"]["Config"] if ":" not in row["Subnet"])
            with env_file.open("a") as output:
                output.write(f"GF3_TRUSTED_PROXY_CIDR={cidr}\n")
            if scenario and not historical_pair:
                fixture = HERE.parents[1] / "GF3.Tests/TestResults/release-baseline"
                if reviewed_chain == "notepad":
                    fixture /= "notepad"
                assert (fixture / "SQLite.db").is_file() and (fixture / "communication-gifs").is_dir()
                release.command("docker", "run", "--rm", "--network", "none", "-v", f"{volume}:/data",
                                "-v", f"{fixture.as_posix()}:/fixture:ro", "mirror.gcr.io/library/python:3.12-alpine",
                                "python3", "-c", "import os,shutil; shutil.copyfile('/fixture/SQLite.db','/data/SQLite.db'); "
                                "shutil.copytree('/fixture/communication-gifs','/data/communication-gifs',dirs_exist_ok=True); "
                                "os.chown('/data',1654,1654); os.chmod('/data',0o755); "
                                "os.chown('/data/SQLite.db',1654,1654); os.chmod('/data/SQLite.db',0o600); "
                                "[(os.chown(os.path.join(r,n),1654,1654),os.chmod(os.path.join(r,n),0o755)) "
                                "for r,ds,fs in os.walk('/data/communication-gifs') for n in ds]; "
                                "[(os.chown(os.path.join(r,n),1654,1654),os.chmod(os.path.join(r,n),0o644)) "
                                "for r,ds,fs in os.walk('/data/communication-gifs') for n in fs]")
            release.command(*base, "up", "-d", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "100")
            baseline = release.topology()

            def sql(statement):
                return release.command("docker", "run", "--rm", "--network", "none", "-v", f"{volume}:/data",
                                       "mirror.gcr.io/library/python:3.12-alpine", "python3", "-c",
                                       "import sqlite3,sys; c=sqlite3.connect('/data/SQLite.db'); "
                                       "print(c.execute(sys.argv[1]).fetchall()); c.commit()", statement)

            def rows(statement):
                return ast.literal_eval(sql(statement).strip())

            sql("CREATE TABLE rehearsal_marker(value TEXT)")
            sql(f"INSERT INTO rehearsal_marker VALUES ('{marker}')")
            migration_history = rows("SELECT MigrationId, ProductVersion FROM __EFMigrationsHistory ORDER BY MigrationId")
            assert migration_history, "rehearsal database has no EF migration history"
            sql("CREATE TABLE IF NOT EXISTS employee "
                "(id INTEGER PRIMARY KEY, contract_type TEXT NOT NULL, first_name TEXT NOT NULL, "
                "last_name TEXT NOT NULL, is_deleted INTEGER NOT NULL DEFAULT 0)")
            employee_id = rows("SELECT COALESCE(MAX(id),0)+1 FROM employee")[0][0]
            sql("INSERT INTO employee(id,contract_type,first_name,last_name,is_deleted) "
                f"VALUES ({employee_id},'zlecenie','GF3 rehearsal','Employee',0)")
            employee_rows = rows(f"SELECT id,contract_type,first_name,last_name,is_deleted FROM employee WHERE id={employee_id}")
            assert employee_rows == [(employee_id, "zlecenie", "GF3 rehearsal", "Employee", 0)]
            assert rows("PRAGMA integrity_check") == [("ok",)]
            previous = release.STATE / ("rollback-" + project)
            previous.mkdir(mode=0o700)
            with patch.object(release, "safe_path"):
                release.snapshot(previous, volume)
            tags.extend(service["image"] for service in json.loads((previous / "compose.json").read_text())["services"].values())
            release.nginx_test(previous)
            verify(previous)

            if scenario:
                candidate = release.STATE / "release-maintenance"
                candidate.mkdir(mode=0o700)
                config = release.render(root)
                release.freeze(config, volume)
                app_service = config["services"]["gf3-app"]
                app_service["image"] = candidate_image
                app_service["environment"]["DatabaseStartup__RequireExistingDatabase"] = "true"
                release.save_compose(candidate, config)
                (candidate / "guard-enabled").touch()
                def repository_git(*args):
                    return release.git(*args, root=HERE.parents[1])

                if historical_pair:
                    added = ("20261114225324_AddShiftCorrectionComment", "20261115135735_RefreshManualShiftOffer")
                    plan = maintenance.migration_plan(repository_git, HISTORICAL_PRIOR, HISTORICAL_TARGET, added)
                elif reviewed_chain == "seven":
                    assert migration_history[-1][0] == maintenance.REVIEWED_SCHEMA_PREFIX_CONTRACTS[0]["migrationId"]
                    added = maintenance.REVIEWED_RELEASE_MIGRATIONS
                    plan = maintenance.migration_plan(repository_git, maintenance.RELEASE_BASELINE,
                                                      maintenance.NOTEPAD_RELEASE_BASELINE, added)
                else:
                    assert reviewed_chain == "notepad"
                    assert migration_history[-1][0] == maintenance.NOTEPAD_SCHEMA_PREFIX_CONTRACTS[0]["migrationId"]
                    added = maintenance.NOTEPAD_RELEASE_MIGRATIONS
                    plan = maintenance.migration_plan(repository_git, maintenance.NOTEPAD_RELEASE_BASELINE, CORRECTION_BASELINE, added)
                with patch.object(release, "verify_web", verify):
                    maintenance_scenario(root, previous, candidate, baseline, git_dir, before, sha,
                                         scenario, sql, tags, plan, added, candidate_image)
                return
            # Certbot replaces symlinks under live/. Recreate Nginx so its file bind follows the replacement.
            for name in (cert, key):
                name.rename(name.with_suffix(".previous"))
            subprocess.run(["openssl", "req", "-x509", "-nodes", "-newkey", "rsa:2048", "-days", "2",
                            "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
                            "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
            release.nginx_test(previous)
            release.start_nginx(previous)
            verify(previous)
            print("Rehearsal passed: certificate replacement and served fingerprint")
            db = root / "test-backup.db"
            # Copy a consistent online backup out of the VM for the actual backup validator.
            release.command("docker", "exec", app, "test", "-f", "/data/SQLite.db")
            release.command("docker", "run", "--rm", "--network", "none", "-v", f"{volume}:/data",
                            "-v", f"{root.as_posix()}:/backup", "mirror.gcr.io/library/python:3.12-alpine",
                            "python3", "-c", "import sqlite3; src=sqlite3.connect('file:/data/SQLite.db?mode=ro',uri=True); "
                            "src.backup(sqlite3.connect('/backup/test-backup.db'))")
            release.backup(previous, volume, db)
            with closing(sqlite3.connect(previous / "SQLite.db")) as backup:
                assert backup.execute("SELECT value FROM rehearsal_marker").fetchall() == [(marker,)]
                assert backup.execute("SELECT MigrationId, ProductVersion FROM __EFMigrationsHistory "
                                      "ORDER BY MigrationId").fetchall() == migration_history
                assert backup.execute("SELECT id,contract_type,first_name,last_name,is_deleted FROM employee "
                                      "WHERE id=?", (employee_id,)).fetchall() == employee_rows
                assert backup.execute("PRAGMA integrity_check").fetchall() == [("ok",)]

            template = deploy / "nginx/https-templates/gf3.conf.template"
            for scenario in ("nginx-syntax", "https-failure", "activation-failure", "transient-worktree", "success"):
                candidate = release.STATE / f"release-{scenario}"
                candidate.mkdir()
                config = release.render(root)
                release.freeze(config, volume)
                tag = release.local_image("gf3-web:ci", f"{project}-app:{scenario}")
                tags.append(tag)
                config["services"]["gf3-app"]["image"] = tag
                variant = candidate / "site.template"
                data = template.read_text()
                if scenario == "nginx-syntax":
                    data += "\ninvalid_gf3_rehearsal_directive;\n"
                if scenario == "https-failure":
                    data = data.replace("    location ^~ /api/ {", "    location = /api/health { return 503; }\n\n"
                                        "    location ^~ /api/ {")
                variant.write_text(data)
                release.mounts(config["services"]["nginx"])[release.TEMPLATE]["source"] = str(variant)
                release.save_compose(candidate, config)
                (candidate / "guard-enabled").touch()
                if os.name != "nt":
                    release.activate(previous)
                if scenario == "nginx-syntax":
                    try:
                        release.nginx_test(candidate)
                    except release.ReleaseError:
                        pass
                    else:
                        raise AssertionError("Invalid Nginx config passed staging")
                    verify(previous)
                else:
                    release.nginx_test(candidate)
                    with patch.object(release, "verify_web", verify), patch.object(
                            release, "activate", side_effect=lambda bundle: activated.append(bundle)
                            if os.name == "nt" else real_activate(bundle)):
                        if scenario == "https-failure":
                            try:
                                release.cutover(candidate, previous, baseline)
                            except release.ReleaseError as error:
                                assert "prior release restored" in str(error)
                            else:
                                raise AssertionError("HTTP 503 passed the cutover")
                        else:
                            timer = {"enabled": False, "active": False}
                            runs = []
                            geo = release.RUNTIME / "nginx/blocked-compiled.geo"

                            def activation_command(*args, **kwargs):
                                if args[0] == "systemctl":
                                    if args[1] == "show":
                                        if args[2] == "gf3-guard.service":
                                            return "inactive\n"
                                        return ("ActiveState=" + ("active" if timer["active"] else "inactive")
                                                + "\nUnitFileState=" + ("enabled" if timer["enabled"] else "disabled"))
                                    if args[-1] == "gf3-guard.timer":
                                        if args[1] in ("enable", "disable"):
                                            timer["enabled"] = args[1] == "enable"
                                        else:
                                            timer["active"] = args[1] == "start"
                                    return ""
                                return real_command(*args, **kwargs)

                            def fixture_feed(_):
                                raise OSError("offline synthetic fixture")

                            def guard_result(bundle, *args):
                                updater = guard.Guard(release.RUNTIME, root, fetch=fixture_feed,
                                                      run_command=lambda args, **options:
                                                      subprocess.run(args, env=release.ENV, **options))
                                updater.compose = ["docker", *release.compose_args(), "-f", str(bundle / "compose.json"),
                                                   "exec", "-T", "nginx"]
                                if args[0] == "run":
                                    runs.append(args)
                                    state = updater.state()
                                    state["bans"]["8.8.8.8"] = {"expires": time.time() + 3600, "reason": "manual"}
                                    updater.save_state(state)
                                if os.name == "nt":
                                    with patch.object(guard, "guard_lock", return_value=nullcontext(True)):
                                        return updater.execute(guard.arguments(args))
                                return updater.execute(guard.arguments(args))

                            def git(*args, root=None):
                                if args[0] == "fetch":
                                    return ""
                                if args == ("rev-parse", "refs/remotes/origin/PROD2"):
                                    return sha
                                is_merge = "merge" in args
                                if is_merge and scenario == "transient-worktree":
                                    path = git_dir / "release-marker"
                                    # Simulate a writer after the clean pre-merge observation.
                                    path.write_text("temporary synthetic value\n")
                                    try:
                                        return real_git(*args, root=git_dir)
                                    finally:
                                        path.write_text("original\n")
                                return real_git(*args, root=root or git_dir)

                            def cutover(*_):
                                release.cutover(candidate, previous, baseline)
                                return candidate, previous, baseline

                            def recover_with_audit(bundle, acme):
                                audit = json.loads((candidate / "git-activation.json").read_text())
                                assert audit["result"] == "failed"
                                real_recover(bundle, acme)

                            def current_bundle():
                                if os.name == "nt":
                                    return activated[-1] if activated else previous
                                return (release.STATE / "active").resolve(strict=True)

                            if scenario == "activation-failure":
                                index_lock = git_dir / ".git/index.lock"
                                index_lock.touch()
                            real_recover = release.recover
                            with (patch.object(release, "command", activation_command),
                                  patch.object(release, "git", git), patch.object(release, "verify_tooling"),
                                  patch.object(release, "deploy", cutover),
                                  patch.object(release, "guard_result", guard_result),
                                  patch.object(release, "lock", side_effect=lambda path:
                                               nullcontext() if os.name == "nt" else real_lock(path)),
                                  patch.object(release, "active_bundle", current_bundle)):
                                if scenario in ("activation-failure", "transient-worktree"):
                                    try:
                                        with patch.object(release, "recover", recover_with_audit):
                                            release.deploy_and_activate(sha, "fixture")
                                    except release.ReleaseError as error:
                                        assert "git-fast-forward:" in str(error) and "prior release restored" in str(error)
                                    else:
                                        raise AssertionError("Unsafe Git update passed activation")
                                    finally:
                                        if scenario == "activation-failure":
                                            index_lock.unlink()
                                    assert real_git("rev-parse", "HEAD", root=git_dir).strip() == before
                                    assert not real_git("--no-optional-locks", "status", "--porcelain", root=git_dir)
                                    assert not any(timer.values()) and not geo.exists()
                                    audit_path = candidate / "git-activation.json"
                                    audit = json.loads(audit_path.read_text())
                                    assert audit["result"] == "failed" and not audit["before"]["tracked"]
                                    if os.name != "nt":
                                        assert audit_path.stat().st_mode & 0o777 == 0o600
                                    if scenario == "transient-worktree":
                                        assert audit["failure"]["reason"] == "tracked changes would be overwritten"
                                        assert audit["failure"]["reported_paths"] == ["release-marker"]
                                        assert not audit["after_failure"]["tracked"]
                                        assert "temporary synthetic value" not in audit_path.read_text()
                                else:
                                    release.deploy_and_activate(sha, "fixture")
                                    assert real_git("rev-parse", "HEAD", root=git_dir).strip() == sha
                                    assert (git_dir / "release-marker").read_text() == marker
                                    assert all(timer.values()) and geo.is_file()
                                    assert json.loads((candidate / "git-activation.json").read_text())["result"] == "merged"
                                assert runs == [("run", "--require-lock")]
                                assert current_bundle() == (candidate if scenario == "success" else previous)
                                with patch.dict(os.environ, {"RENEWED_LINEAGE": "/etc/letsencrypt/live/app-gf.com"}):
                                    if os.name == "nt":
                                        # Windows cannot create the privileged directory symlink used by production.
                                        with patch.object(Path, "exists", side_effect=lambda: True):
                                            release.renew()
                                    else:
                                        release.renew()
                                if scenario == "success":
                                    release.recover(previous, acme=True)
                assert release.topology() == baseline
                if os.name != "nt":
                    assert (release.STATE / "active").resolve() == previous
                elif scenario != "nginx-syntax":
                    assert activated[-1] == previous
                assert rows("SELECT value FROM rehearsal_marker") == [(marker,)]
                assert rows("SELECT MigrationId, ProductVersion FROM __EFMigrationsHistory ORDER BY MigrationId") == migration_history
                assert rows(f"SELECT id,contract_type,first_name,last_name,is_deleted FROM employee WHERE id={employee_id}") == employee_rows
                assert rows("PRAGMA integrity_check") == [("ok",)]
                for service, desired in json.loads((previous / "compose.json").read_text())["services"].items():
                    if scenario != "nginx-syntax":
                        expected = release.docker_json("image", "inspect", desired["image"])[0]["Id"]
                        assert release.container(service)["Image"] == expected
                print(f"Rehearsal passed: {scenario}, original volume and SQLite marker retained")
        finally:
            release.command(*base, "down", "--remove-orphans", "--volumes", check=False)
            for tag in tags:
                release.command("docker", "image", "rm", tag, check=False)


def build_rehearsal_image(repo, revision, image):
    if subprocess.run(["git", "cat-file", "-e", f"{revision}^{{commit}}"], cwd=repo, capture_output=True).returncode:
        subprocess.run(["git", "fetch", "--no-tags", "origin", revision], cwd=repo, check=True)
    builder = os.environ.get("GF3_REHEARSAL_BUILDER")
    build = ["docker", "buildx", "build", "--builder", builder, "--load"] if builder else ["docker", "build"]
    with tempfile.TemporaryDirectory(prefix="gf3-rehearsal-source-") as worktree:
        subprocess.run(["git", "worktree", "add", "--detach", worktree, revision], cwd=repo, check=True)
        try:
            subprocess.run([*build, "-t", image, "--label", f"org.opencontainers.image.revision={revision}", worktree], check=True)
        finally:
            subprocess.run(["git", "worktree", "remove", "--force", worktree], cwd=repo, check=True)


def prepare_rehearsal_images(repo):
    build_rehearsal_image(repo, HISTORICAL_PRIOR, "gf3-web:maintenance-prior")
    build_rehearsal_image(repo, HISTORICAL_TARGET, HISTORICAL_TARGET_IMAGE)
    build_rehearsal_image(repo, maintenance.NOTEPAD_RELEASE_BASELINE, NOTEPAD_BASELINE_IMAGE)
    build_rehearsal_image(repo, CORRECTION_BASELINE, CORRECTION_BASELINE_IMAGE)
    build_rehearsal_image(repo, maintenance.WORKFLOW_RELEASE_BASELINE, WORKFLOW_BASELINE_IMAGE)
    build_rehearsal_image(repo, maintenance.ACTIVITY_BASELINE, ACTIVITY_BASELINE_IMAGE)
    build_rehearsal_image(repo, HERO_BASELINE, HERO_BASELINE_IMAGE)
    build_rehearsal_image(repo, HERO_TARGET, HERO_TARGET_IMAGE)


def verify_rehearsal_images(repo):
    candidate = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    for tag, revision in (
        (CANDIDATE_IMAGE, candidate), (CORRECTION_BASELINE_IMAGE, CORRECTION_BASELINE),
        (WORKFLOW_BASELINE_IMAGE, maintenance.WORKFLOW_RELEASE_BASELINE),
        (ACTIVITY_BASELINE_IMAGE, maintenance.ACTIVITY_BASELINE), (HERO_BASELINE_IMAGE, HERO_BASELINE),
        (HERO_TARGET_IMAGE, HERO_TARGET),
        ("gf3-web:maintenance-prior", HISTORICAL_PRIOR),
        (HISTORICAL_TARGET_IMAGE, HISTORICAL_TARGET), (NOTEPAD_BASELINE_IMAGE, maintenance.NOTEPAD_RELEASE_BASELINE),
    ):
        image, = release.docker_json("image", "inspect", tag)
        assert image["Config"]["Labels"]["org.opencontainers.image.revision"] == revision, tag
        print(f"Verified rehearsal image {tag} at {revision}")


def verify_workflow_fixture(fixture, before, target, plan):
    source = fixture / "SQLite.db"
    for prefix in range(len(plan.migrations) + 1):
        staged = fixture / "prefixes" / f"prefix-{prefix}.db"
        assert maintenance.verify_no_data_drift(source, staged, plan, target) == prefix
    maintenance.verify_migration(source, staged, before, target, plan)


def verify_direct_recovery_refuses_writes(fixture, root, target, plan):
    # After the first migration, restoring the old snapshot must not discard
    # either a new cancellation timestamp or an edit to a pre-existing correction.
    for field, value, reason in (
        ("cancelled_at_utc", "2026-12-10T12:00:00Z", "cancelled_at_utc has an unexpected value"),
        ("requested_to_time", "16:45", "writes may have occurred"),
    ):
        changed = root / f"changed-{field}.db"
        shutil.copyfile(fixture / "prefixes" / "prefix-1.db", changed)
        with closing(sqlite3.connect(changed)) as db:
            assert db.execute(f"UPDATE shift_correction_request SET {field} = ?", (value,)).rowcount == 1
            db.commit()
        try:
            maintenance.verify_no_data_drift(fixture / "SQLite.db", changed, plan, target)
        except maintenance.MaintenanceError as exc:
            assert reason in str(exc), exc
        else:
            raise AssertionError(f"Recovery would discard an existing correction's {field}")


def rehearse_workflow_release(repo, root, fixture, baseline):
    def git(*args):
        return release.git(*args, root=repo)

    # The historical routes were qualified through this exact revision, not an ever-moving HEAD.
    revision = maintenance.ACTIVITY_BASELINE
    direct = baseline == CORRECTION_BASELINE
    assert baseline in (CORRECTION_BASELINE, maintenance.WORKFLOW_RELEASE_BASELINE)
    # CI qualifies these paths, not authorizes them. On the host the operator
    # supplies an independent protected review of the exact old and new blobs.
    accepted = maintenance.BOOTSTRAP_PATHS | maintenance.WORKFLOW_RELEASE_BUILD_INPUTS
    expected = maintenance.WORKFLOW_RELEASE_MIGRATIONS
    if direct:
        accepted = accepted | maintenance.WORKFLOW_DIRECT_PRIOR_INPUTS
        expected = (maintenance.WORKFLOW_RELEASE_BASELINE_MIGRATION,) + expected
    _, before, target = maintenance.classify(
        git, baseline, revision, lambda path: path in accepted or not prepare.critical_path(path, build_inputs=True))
    assert target == before + expected
    plan = maintenance.migration_plan(git, baseline, revision, target[len(before):])
    verify_workflow_fixture(fixture, before, target, plan)
    root.mkdir()
    if direct:
        verify_direct_recovery_refuses_writes(fixture, root, target, plan)
    frozen = root / "SQLite.db"
    shutil.copyfile(fixture / "SQLite.db", frozen)
    media = root / maintenance.MEDIA_DIRECTORY
    shutil.copytree(fixture / maintenance.MEDIA_DIRECTORY, media)
    original = maintenance.digest_file(frozen), maintenance.media_stamp(media)
    assert original[1], "Expected nonempty synthetic media"
    historical, = release.docker_json("image", "inspect", ACTIVITY_BASELINE_IMAGE)
    assert historical["Config"]["Labels"]["org.opencontainers.image.revision"] == revision
    maintenance.rehearse(release.command, release.docker_json, historical["Id"], root,
                         frozen, before, target, plan, verify_modes=True)
    assert (maintenance.digest_file(frozen), maintenance.media_stamp(media)) == original
    print(f"Workflow maintenance rehearsal {baseline[:7]} passed: {len(expected)} pinned migrations, "
          f"{len(expected) + 1} EF prefixes, old rows and media unchanged")


def rehearse_app_activity(repo, root, fixture):
    def git(*args):
        return release.git(*args, root=repo)
    revision = HERO_BASELINE  # exact historical target, not the moving candidate
    allowed = maintenance.BOOTSTRAP_PATHS | maintenance.ACTIVITY_INPUTS
    _, before, target = maintenance.classify(git, maintenance.ACTIVITY_BASELINE, revision,
        lambda path: path in allowed or not prepare.critical_path(path, build_inputs=True))
    assert target == before + (maintenance.ACTIVITY_MIGRATION,)
    plan = maintenance.migration_plan(git, maintenance.ACTIVITY_BASELINE, revision, target[len(before):])
    frozen = fixture / "SQLite.db"
    staged = fixture / "prefixes" / "prefix-1.db"
    assert maintenance.verify_no_data_drift(frozen, fixture / "prefixes" / "prefix-0.db", plan, target) == 0
    window = json.loads((fixture / "migration-window.json").read_text())
    witness = maintenance.verify_migration(frozen, staged, before, target, plan, migration_window=window)
    assert witness and maintenance.verify_no_data_drift(frozen, staged, plan, target, witnessed=witness) == 1
    original = maintenance.digest_file(frozen), maintenance.media_stamp(fixture / maintenance.MEDIA_DIRECTORY)
    assert original[1], "Expected nonempty synthetic media"
    root.mkdir()
    candidate, = release.docker_json("image", "inspect", HERO_BASELINE_IMAGE)
    assert candidate["Config"]["Labels"]["org.opencontainers.image.revision"] == revision
    maintenance.rehearse(release.command, release.docker_json, candidate["Id"], root,
                         frozen, before, target, plan, verify_modes=True)
    assert (maintenance.digest_file(frozen), maintenance.media_stamp(fixture / maintenance.MEDIA_DIRECTORY)) == original
    print(f"App Activity maintenance rehearsal {maintenance.ACTIVITY_BASELINE[:8]} -> {revision}: "
          "one pinned migration, independently generated EF prefixes, old rows and media unchanged")


def verify_hero_copy(source, copy, before_ids, expected_ids):
    """Compare every original table/row; recognize only the independent EF schema on the synthetic copy."""
    table = "employee_hero_theme"
    upgraded = expected_ids == before_ids + (HERO_MIGRATION,)
    assert upgraded or expected_ids == before_ids
    with closing(maintenance.open_db(source, "ro")) as old, closing(maintenance.open_db(copy, "ro")) as new:
        history = maintenance.verify(old, before_ids)
        assert maintenance.verify(new, expected_ids)[:len(history)] == history
        for db, migration, prefix in ((old, before_ids[-1], 0), (new, expected_ids[-1], int(upgraded))):
            assert db.execute("PRAGMA foreign_key_check").fetchall() == []
            fields = maintenance.reviewed_schema_prefix(db, migration, (table,))
            assert maintenance.schema_contract_hash(fields) == HERO_SCHEMA_PREFIXES[prefix], "Hero EF schema changed"
        original, candidate = maintenance.schema(old), maintenance.schema(new)
        if upgraded:
            del candidate["table", table]
            assert new.execute("SELECT COUNT(*) FROM employee_hero_theme").fetchone() == (0,), "Unexpected backfill"
        assert original == candidate, "Unexpected change to legacy SQLite schema"
        for kind, name in original:
            if kind != "table" or name == maintenance.HISTORY:
                continue
            fields = [r[1] for r in old.execute(f"PRAGMA table_xinfo({maintenance.quoted(name)})")]
            assert maintenance.row_digest(old, name, fields) == maintenance.row_digest(new, name, fields), name
        assert old.execute("SELECT count(*) FROM employee_account").fetchone()[0] > 0
        assert old.execute("SELECT count(*) FROM schedule_slot").fetchone()[0] > 0


def rehearse_employee_hero(repo, root, fixture):
    """Replay the pinned Hero migration and qualify the v1 policy in disposable Docker."""
    def git(*args):
        return release.git(*args, root=repo)
    revision = HERO_TARGET
    git("merge-base", "--is-ancestor", HERO_BASELINE, revision)
    paths = sorted(git("diff", "--no-renames", "--name-status", HERO_BASELINE, revision,
                       "--", maintenance.MIGRATIONS).splitlines())
    migration_file = f"{maintenance.MIGRATIONS}/{HERO_MIGRATION}.cs"
    assert paths == [f"A\t{migration_file}", f"M\t{maintenance.MIGRATIONS}/AppDbContextModelSnapshot.cs"]
    assert git("rev-parse", f"{revision}:{migration_file}").strip() == HERO_BLOB
    before, target = (maintenance.migration_ids(git, sha) for sha in (HERO_BASELINE, revision))
    assert before[-1] == maintenance.ACTIVITY_MIGRATION and target == before + (HERO_MIGRATION,)
    records = git("diff", "--raw", "--no-abbrev", "--no-ext-diff", "--no-renames", "-z",
                  HERO_BASELINE, revision, "--").split("\0")
    review = {"before": HERO_BASELINE, "target": revision, "blobs": {}, "reviewed_build_inputs": {}}
    for header, path in zip(records[:-1:2], records[1::2], strict=True):
        _, _, old, new, status = header[1:].split()
        if path in maintenance.BOOTSTRAP_PATHS:
            review["blobs"][path] = new
        if path in maintenance.HERO_INPUTS:
            review["reviewed_build_inputs"][path] = {
                "status": status, "before": None if status == "A" else old, "after": new,
            }
    # This record qualifies the exact diff in CI. The host needs independent operator approval.
    with patch.object(prepare.release, "git", git):
        _, plan_before, plan_target, plan = prepare.maintenance_changes(
            maintenance, HERO_BASELINE, revision, json.dumps(review).encode(), True)
    assert (plan_before, plan_target) == (before, target)
    frozen = fixture / "SQLite.db"
    for index, ids in enumerate((before, target)):
        verify_hero_copy(frozen, fixture / "prefixes" / f"prefix-{index}.db", before, ids)
    candidate, = release.docker_json("image", "inspect", HERO_TARGET_IMAGE)
    assert candidate["Config"]["Labels"]["org.opencontainers.image.revision"] == revision
    root.mkdir(mode=0o700)
    clone = root / "SQLite.db"
    shutil.copyfile(frozen, clone)
    clone.chmod(0o600)
    media = fixture / maintenance.MEDIA_DIRECTORY
    original = maintenance.digest_file(frozen), maintenance.media_stamp(media)
    assert original[1], "Expected nonempty synthetic media"
    maintenance.copy_media_snapshot(frozen, media, root / maintenance.MEDIA_DIRECTORY, full=True)
    name = "gf3-ci-hero-" + secrets.token_hex(12)
    try:
        # Never pass a production path or volume; verify_modes requires a read-only health bind.
        maintenance.start_clone(release.command, release.docker_json, name, candidate["Id"], root, mode="migrate")
        maintenance.remove_clone(release.command, name)
        maintenance.checkpoint_for_read_only_health(clone)
        maintenance.start_clone(release.command, release.docker_json, name, candidate["Id"], root, mode="health")
        assert release.command("docker", "exec", name, "curl", "-sS", "-o", "/dev/null", "-w", "%{http_code}",
                               "--max-time", "5", "http://127.0.0.1:8080/") == "404"
    finally:
        maintenance.remove_clone(release.command, name)
    verify_hero_copy(frozen, clone, before, target)
    maintenance.verify_migration(frozen, clone, before, target, plan)
    assert maintenance.verify_no_data_drift(frozen, clone, plan, target) == 1
    assert (maintenance.digest_file(frozen), maintenance.media_stamp(media)) == original
    assert maintenance.media_stamp(root / maintenance.MEDIA_DIRECTORY) == original[1]
    print(f"Employee hero container rehearsal {HERO_BASELINE[:8]} -> {revision}: "
          "one pinned migration, old rows and media unchanged; no themes backfilled")


def verify_dynamic_v2_modes(root, image_id, baseline, candidate, proof, frozen, media, before_media,
                            *, pending_base, pending_file, pending_schema):
    """Only on the isolated Linux Docker runner. Pending and wrong-digest are DIFFERENT cases."""
    from gfctl.core import migrations
    from gfctl_v2_mode_probe import check_refusal, check_private, check_logging
    root.mkdir(mode=0o700)
    enrolled = root/"enrolled-generation"
    enrolled.write_text("v2\n", encoding="ascii")
    enrolled.chmod(0o444)
    enrolled_volume=root/"enrolled-volume"
    identity=secrets.token_hex(16)
    enrolled_volume.write_text(identity+"\n",encoding="ascii")
    enrolled_volume.chmod(0o444)
    # This file is bound separately; loss of DatabaseStartup__Generation cannot silently fall back.
    uid, gid = (os.getuid() or 1654), (os.getgid() or 1654)
    name_seq = 0

    def volume(label, source=None):
        data = root/label
        data.mkdir(mode=0o700)
        (data/".gfctl-volume-id").write_text(identity+"\n",encoding="ascii")
        (data/".gfctl-volume-id").chmod(0o444)
        if os.geteuid()==0: os.chown(data,uid,gid)
        if source is not None:
            shutil.copyfile(source,data/"SQLite.db")
            (data/"SQLite.db").chmod(0o600)
            if os.geteuid()==0: os.chown(data/"SQLite.db",uid,gid)
            maintenance.copy_media_snapshot(source,media,data/maintenance.MEDIA_DIRECTORY,full=True)
        return data

    def inventory(data):
        return {k:v[1] for k,v in maintenance.media_stamp(data/maintenance.MEDIA_DIRECTORY).items()}

    def assert_same(cat, original, path, schema):
        # Independent row multiset, catalog, EF history, FK and media checks (never the tested startup).
        return migrations.verify_rehearsal(cat,cat,original,path/"SQLite.db",baseline_schema=schema,
                                           before_media=before_media,after_media=inventory(path))

    def case(data, mode, *, reason=None, schema=None, history=None, before=None, generation=True):
        nonlocal name_seq
        name_seq += 1
        name = "gf3-ci-v2-mode-" + secrets.token_hex(12)
        env = {"ASPNETCORE_ENVIRONMENT":"Production","DOTNET_ENVIRONMENT":"Production",
               "ConnectionStrings__Default":"Data Source=/data/SQLite.db",
               "DatabaseStartup__RequireExistingDatabase":"true","DatabaseStartup__BackupBeforeMigrate":"true",
               "DatabaseStartup__ExpectedSchemaSha256":schema or proof["targetSchema"],
               "DatabaseStartup__BeforeSchemaSha256":before or proof["beforeSchema"],
               "DatabaseStartup__BeforeHistorySha256":history or proof["beforeHistory"],
               "GF3_TRUSTED_PROXY_CIDR":"172.31.254.0/24","AllowedHosts":"localhost;127.0.0.1",
               "Push__Enabled":"false","Jwt__SigningKey":secrets.token_hex(48)}
        if generation: env["DatabaseStartup__Generation"]="v2"
        readonly = mode in ("health","restore")
        mount = "type=bind,src="+str(data)+",dst=/data"+(",readonly" if readonly else "")
        flags = {"ordinary":[],"restore":["--gfctl-v2-verify-restore"],
                 "migrate":["--gf3-maintenance-migrate"],"health":["--gf3-maintenance-health"]}
        try:
            release.command("docker","create","--name",name,"--pull","never","--network","none","--read-only",
                "--cap-drop","ALL","--security-opt","no-new-privileges","--pids-limit","128","--memory","1g",
                "--log-driver","local","--log-opt","max-size=1m","--log-opt","max-file=1","--log-opt","compress=false",
                "--user",f"{uid}:{gid}","--tmpfs","/tmp:rw,noexec,nosuid,nodev,size=32m",
                "--health-interval","1s","--health-timeout","4s","--mount",mount,
                "--mount",f"type=bind,src={enrolled},dst=/run/gfctl/enrolled-generation,readonly",
                "--mount",f"type=bind,src={enrolled_volume},dst=/run/gfctl/enrolled-volume,readonly",
                *[v for k,val in env.items() for v in ("-e",k+"="+val)],image_id,*flags[mode])
            observed,=release.docker_json("container","inspect",name)
            if observed["Image"] != image_id or observed["HostConfig"]["NetworkMode"] != "none":
                raise RuntimeError("Rehearsal container identity or isolation differs")
            check_logging(observed["HostConfig"]["LogConfig"])
            release.command("docker","start",name)
            if reason is None and mode in ("health","ordinary"):
                # Long-running successes are verified through health, NEVER docker wait timeout.
                maintenance.probe(release.command,release.docker_json,name)
                body=json.loads(release.command("docker","exec",name,"curl","-fsS","--max-time","4",
                                               "http://127.0.0.1:8080/api/health"))
                if mode=="health" and (body.get("workersStarted") is not False or body.get("schemaVerified") is not True):
                    raise RuntimeError("Private health returned no workerless schema receipt")
                if mode=="ordinary":
                    probe_v2_local_proxy(root,name)
                release.command("docker","stop","-t","10",name,timeout=20)
                if release.docker_json("container","inspect",name)[0]["State"]["Running"]:
                    raise RuntimeError("Controlled shutdown failed")
            else:
                code=release.command("docker","wait",name,timeout=155).strip()
                # The refusal is on stderr. Avoid pseudo-terminal control sequences and
                # capture both streams without changing the general command wrapper.
                output=subprocess.run(["docker","logs","--tail","120",name],env=release.ENV,
                    stdout=subprocess.PIPE,stderr=subprocess.STDOUT,check=True,text=True,timeout=20).stdout
                if reason: check_refusal(code,output,reason)
                else: check_private(code,output,mode)
            print(f"v2 container check {name_seq}: {mode} -> {reason or 'verified'} ({image_id})")
        finally:
            maintenance.remove_clone(release.command,name)

    # Real existing previous schema; an unchanged candidate normally has NO pending
    # migrations versus Hero itself. In that case the independent pinned 89 fixture
    # exercises the 89 -> 90 migration; do not make a fake history by removing a row.
    with closing(maintenance.open_db(pending_file,"ro")) as db:
        initial=migrations.plan(pending_base,candidate,migrations.read_history(db),
                                baseline_schema=pending_schema,observed_schema=migrations.schema_stamp(db))
        previous_history=migrations.history_stamp(migrations.read_history(db))
    if not initial["eligible"] or not initial["pending"]:
        raise RuntimeError("Required pending test did not have independently proven pending migrations")
    pending=volume("pending",pending_file)
    case(pending,"ordinary",reason="MIGRATIONS_PENDING")
    assert_same(pending_base,pending_file,pending,pending_schema)
    case(pending,"ordinary",reason="GENERATION_MISMATCH",generation=False)
    assert_same(pending_base,pending_file,pending,pending_schema)
    missing=volume("missing")
    case(missing,"ordinary",reason="DATABASE_MISSING")
    if (missing/"SQLite.db").exists(): raise RuntimeError("Ordinary startup initialized an absent DB")
    foreign=volume("foreign-owned",pending_file)
    marker=foreign/".gfctl-volume-id";marker.chmod(0o600);marker.write_text(secrets.token_hex(16)+"\n",encoding="ascii")
    case(foreign,"ordinary",reason="VOLUME_MISMATCH")
    assert_same(pending_base,pending_file,foreign,pending_schema)
    marker.unlink()
    case(foreign,"ordinary",reason="VOLUME_UNKNOWN")
    assert_same(pending_base,pending_file,foreign,pending_schema)
    empty=volume("empty")
    (empty/"SQLite.db").touch()
    case(empty,"ordinary",reason="DATABASE_MISSING")
    if (empty/"SQLite.db").stat().st_size != 0: raise RuntimeError("Ordinary startup initialized an empty DB")

    case(pending,"migrate",before=pending_schema,history=previous_history)
    maintenance.checkpoint_for_read_only_health(pending/"SQLite.db")
    result=migrations.verify_rehearsal(pending_base,candidate,pending_file,pending/"SQLite.db",
                  baseline_schema=pending_schema,before_media=before_media,after_media=inventory(pending))
    if result["targetSchema"] != proof["targetSchema"]:
        raise RuntimeError("Runner diverged from the reviewed target")
    current=volume("current",pending/"SQLite.db")
    case(current,"ordinary",reason="SCHEMA_MISMATCH",schema="0"*64)
    assert_same(candidate,pending/"SQLite.db",current,proof["targetSchema"])
    case(current,"migrate",before=pending_schema,history=previous_history)
    assert_same(candidate,pending/"SQLite.db",current,proof["targetSchema"])
    maintenance.checkpoint_for_read_only_health(current/"SQLite.db")
    from gfctl.adapters.release_runtime import prepare_readonly_verification
    prepare_readonly_verification(current/"SQLite.db")
    case(current,"restore")
    case(current,"health")
    assert_same(candidate,pending/"SQLite.db",current,proof["targetSchema"])
    # A previously active GF installation already has its normal swap-lifecycle activation.
    # Model that normal initial state explicitly to avoid mistaking its legitimate first worker
    # startup for a hidden EF migration or seed. Keep strict equality of all rows in the test.
    with closing(sqlite3.connect(current/"SQLite.db")) as db:
        row=db.execute("SELECT id FROM employment_contract_settings WHERE id=1").fetchone()
        if row!=(1,): raise RuntimeError("Missing real GF settings singleton in synthetic fixture")
        db.execute("""UPDATE employment_contract_settings SET swap_lifecycle_activated_at_utc=
                      COALESCE(swap_lifecycle_activated_at_utc,'2026-01-01 00:00:00') WHERE id=1""")
        db.commit()
    maintenance.checkpoint_for_read_only_health(current/"SQLite.db")
    normal_before=root/"normal-before.db"
    with closing(sqlite3.connect(current/"SQLite.db")) as src, closing(sqlite3.connect(normal_before)) as dst: src.backup(dst)
    case(current,"ordinary")
    assert_same(candidate,normal_before,current,proof["targetSchema"])
    # Malformed/newer/foreign history and DB schema drift are separate reasons, on fresh copies only.
    cases=[("drift","CREATE TABLE gfctl_unexpected_schema(id INTEGER PRIMARY KEY)","SCHEMA_MISMATCH"),
           ("newer","INSERT INTO __EFMigrationsHistory VALUES ('99999999999999_LabFuture','10.0.9')","HISTORY_NEWER"),
           ("foreign","ALTER TABLE __EFMigrationsHistory RENAME TO gfctl_unrelated_history","HISTORY_MISSING"),
           ("lock","INSERT INTO __EFMigrationsLock(Id,Timestamp) VALUES(1,'2026-01-01')","LOCK_HELD")]
    for label,sql,reason in cases:
        other=volume(label,pending/"SQLite.db")
        with closing(sqlite3.connect(other/"SQLite.db")) as db:
            db.execute(sql); db.commit()
        original=maintenance.digest_file(other/"SQLite.db"),inventory(other)
        case(other,"ordinary",reason=reason)
        if (maintenance.digest_file(other/"SQLite.db"),inventory(other))!=original:
            raise RuntimeError(f"{label} fixture changed following refused startup")


def probe_v2_local_proxy(root, app_name):
    """An actual Nginx hop, in the app's network=none namespace; proxy has no egress or host port."""
    nginx,=release.docker_json("image","inspect","nginx:stable-alpine")
    cfg=root/"loopback-nginx.conf"
    cfg.write_text("pid /tmp/nginx.pid; error_log stderr; events {} http { access_log off; "
                   "client_body_temp_path /tmp/body; proxy_temp_path /tmp/proxy; "
                   "fastcgi_temp_path /tmp/fcgi; uwsgi_temp_path /tmp/uwsgi; scgi_temp_path /tmp/scgi; "
                   "server { listen 127.0.0.1:18080; location = /check { proxy_set_header Host localhost; "
                   "proxy_pass http://127.0.0.1:8080/api/health; } } }",encoding="ascii")
    cfg.chmod(0o444)
    name="gf3-ci-v2-proxy-"+secrets.token_hex(12)
    try:
        release.command("docker","run","-d","--name",name,"--pull","never","--network","container:"+app_name,
                        "--cap-drop","ALL","--security-opt","no-new-privileges","--read-only","--user","65534:65534",
                        "--tmpfs","/tmp:rw,nosuid,noexec,nodev,size=16m","--entrypoint","nginx",
                        "--mount",f"type=bind,src={cfg},dst=/etc/nginx/nginx.conf,readonly",nginx["Id"],"-g","daemon off;")
        # Curl inside app reaches the distinct proxy process listening ONLY on loopback.
        data=json.loads(release.command("docker","exec",app_name,"curl","-fsS","--retry","5","--retry-connrefused",
                                       "--retry-delay","1","--max-time","4","http://127.0.0.1:18080/check",timeout=30))
        if data.get("status")!="ok" or data.get("canConnect") is not True:
            raise RuntimeError("Isolated proxy failed ordinary readiness")
    finally:
        maintenance.remove_clone(release.command,name)


def rehearse_dynamic_candidate(repo, root, fixture):
    """From the reviewed Hero snapshot to THIS compiled candidate; no per-new-migration edit."""
    sys.path.insert(0, str(repo / "tools/gfctl"))
    from gfctl.core import migrations
    image, = release.docker_json("image", "inspect", CANDIDATE_IMAGE)
    sha = release.git("rev-parse", "HEAD", root=repo).strip()
    if image["Config"]["Labels"]["org.opencontainers.image.revision"] != sha:
        raise RuntimeError("Candidate OCI label does not match the candidate revision")
    from lab.bounded_evidence import read_process_json
    reader_name = "gf3-ci-ef-read-" + secrets.token_hex(12)
    try:
        candidate = read_process_json(
            ["docker","run","--name",reader_name,"--rm","--pull","never","--network","none","--read-only",
             "--cap-drop","ALL","--security-opt","no-new-privileges","--pids-limit","128","--memory","1g",
             "--tmpfs","/tmp:rw,noexec,nosuid,nodev,size=32m","-e","ASPNETCORE_ENVIRONMENT=GfctlEvidenceLab",
             "-e","DOTNET_ENVIRONMENT=GfctlEvidenceLab",image["Id"],"--gfctl-v2-inspect-ef"])
    finally:
        maintenance.remove_clone(release.command, reader_name)
    trusted = json.loads((repo/"tools/gfctl/lab/fixtures/hero-history-v1.json").read_text("utf8"))
    baseline = migrations.pinned_prefix(candidate, trusted)
    print(f"Compiled EF prefix verified for {sha} image={image['Id']} entries={len(trusted['identities'])}")
    frozen = fixture/"prefixes"/"prefix-1.db"
    with closing(maintenance.open_db(frozen,"ro")) as db:
        initial = migrations.plan(baseline, candidate, migrations.read_history(db),
                                  baseline_schema=trusted["schema"], observed_schema=migrations.schema_stamp(db))
    if not initial["eligible"]:
        raise RuntimeError(f"Candidate cannot use ordinary migration path: {initial['risk']} {initial['reasons']}")
    root.mkdir(mode=0o700)
    clone = root/"SQLite.db"
    shutil.copyfile(frozen, clone)
    clone.chmod(0o600)
    media = fixture/maintenance.MEDIA_DIRECTORY
    maintenance.copy_media_snapshot(frozen, media, root/maintenance.MEDIA_DIRECTORY, full=True)
    name = "gf3-ci-dynamic-" + secrets.token_hex(12)
    try:
        # Disposable, isolated, fenced synthetic database. No host qualification is inferred.
        maintenance.start_clone(release.command, release.docker_json, name, image["Id"], root, mode="migrate")
    finally:
        maintenance.remove_clone(release.command, name)
    before = {k:v[1] for k,v in maintenance.media_stamp(media).items()}
    after = {k:v[1] for k,v in maintenance.media_stamp(root/maintenance.MEDIA_DIRECTORY).items()}
    evidence = migrations.verify_rehearsal(baseline,candidate,frozen,clone,baseline_schema=trusted["schema"],
                                           before_media=before,after_media=after)
    if evidence["pending"]:
        pending_base,pending_file,pending_schema=baseline,frozen,trusted["schema"]
    else:
        # The independent 89 prefix is part of the same historical receipt as the Hero 90 snapshot.
        pending_base=migrations.pinned_prefix(candidate,{**trusted,"identities":trusted["identities"][:-1]})
        pending_file,pending_schema=fixture/"prefixes"/"prefix-0.db",trusted["historicalBaseSchema"]
    verify_dynamic_v2_modes(root.parent/"v2-modes",image["Id"],baseline,candidate,evidence,frozen,media,before,
                            pending_base=pending_base,pending_file=pending_file,pending_schema=pending_schema)
    print(f"Dynamic candidate {sha}: {len(evidence['pending'])} migrations, class {evidence['risk']}, "
          f"{evidence['checkedTables']} old tables verified, media unchanged; NOT production authorization")


def run_full_rehearsal(scenarios, reviewed_scenarios, *, images_prepared=False):
    assert sys.platform == "linux", "Full rehearsal requires a disposable Linux Docker runner"
    repo = HERE.parents[1]
    fixtures = repo / "GF3.Tests/TestResults/release-baseline"
    for source, count in ((fixtures, 8), (fixtures / "notepad", 3),
                          (fixtures / "workflow-activity", 5), (fixtures / "workflow-direct", 6),
                          (fixtures / "app-activity", 2), (fixtures / "employee-hero", 2)):
        assert (source / "SQLite.db").is_file() and (source / "communication-gifs").is_dir(), f"Missing fixture {source}"
        assert all((source / "prefixes" / f"prefix-{i}.db").is_file() for i in range(count)), f"Missing EF prefix in {source}"
    privileged = ["sudo", "-n"] if os.geteuid() != 0 else []
    if not shutil.which("nft"):
        subprocess.run([*privileged, "apt-get", "update"], check=True)
        subprocess.run([*privileged, "apt-get", "install", "-y", "nftables"], check=True)
    release.command = diagnostic_command
    if images_prepared:
        verify_rehearsal_images(repo)
    else:
        prepare_rehearsal_images(repo)
    with tempfile.TemporaryDirectory(prefix="gf3-reviewed-migrations-") as directory:
        root = Path(directory)
        historical = root / "seven"
        historical.mkdir()
        rehearse_migrations(historical, maintenance.NOTEPAD_RELEASE_BASELINE, NOTEPAD_BASELINE_IMAGE)
        rehearse_notepad_migrations(root / "notepad", CORRECTION_BASELINE_IMAGE)
        correction = root / "correction"
        correction.mkdir()
        def git(*args):
            return release.git(*args, root=repo)
        baseline_revision = maintenance.WORKFLOW_RELEASE_BASELINE
        before = maintenance.migration_ids(git, CORRECTION_BASELINE)
        target = maintenance.migration_ids(git, baseline_revision)
        assert target == before + (maintenance.WORKFLOW_RELEASE_BASELINE_MIGRATION,)
        columns = maintenance.migration_plan(git, CORRECTION_BASELINE, baseline_revision, target[len(before):])
        assert columns == (("shift_correction_request", "cancelled_at_utc", "TEXT"),)
        frozen = correction / "SQLite.db"
        shutil.copyfile(fixtures / "notepad" / "prefixes" / "prefix-2.db", frozen)
        shutil.copytree(fixtures / "notepad" / maintenance.MEDIA_DIRECTORY, correction / maintenance.MEDIA_DIRECTORY)
        image, = release.docker_json("image", "inspect", WORKFLOW_BASELINE_IMAGE)
        maintenance.rehearse(release.command, release.docker_json, image["Id"], correction, frozen,
                             before, target, columns, verify_modes=True)
        rehearse_workflow_release(repo, root / "workflow-activity", fixtures / "workflow-activity", baseline_revision)
        rehearse_workflow_release(repo, root / "workflow-direct", fixtures / "workflow-direct", CORRECTION_BASELINE)
        rehearse_app_activity(repo, root / "app-activity", fixtures / "app-activity")
        rehearse_employee_hero(repo, root / "employee-hero", fixtures / "employee-hero")
        rehearse_dynamic_candidate(repo, root / "dynamic-candidate", fixtures / "employee-hero")
    main()
    runner = [*privileged, "env", "GF3_DISPOSABLE_CI_RUNNER=true", "/usr/bin/python3", "-u", str(Path(__file__).resolve())]
    for chain in ("seven", "notepad"):
        for case in reviewed_scenarios:
            subprocess.run([*runner, case, chain], check=True)
    for case in scenarios:
        subprocess.run([*runner, case, "historical"], check=True)


if __name__ == "__main__":
    scenarios = ("success", "migration-failure", "git-failure", "guard-failure", "failure-after-open", "fence-lost")
    reviewed_scenarios = (*ONE_BUNDLE_SCENARIOS, *scenarios[1:], "migration-before-start", "partial-restore")
    if len(sys.argv) in (2, 3) and sys.argv[1] in {*scenarios, *reviewed_scenarios}:
        assert os.geteuid() == 0 and os.environ.get("GF3_DISPOSABLE_CI_RUNNER") == "true"
        os.umask(0o077)
        chain = sys.argv[2] if len(sys.argv) == 3 else "seven"
        assert chain in {"historical", "seven", "notepad"}
        historical_pair = chain == "historical"
        assert sys.argv[1] in (scenarios if historical_pair else {*reviewed_scenarios, "success"})
        main(sys.argv[1], historical_pair, None if historical_pair else chain)
    elif sys.argv[1:] == ["--prepare-images"]:
        assert os.environ.get("GITHUB_ACTIONS") == "true" and sys.platform == "linux"
        prepare_rehearsal_images(HERE.parents[1])
    elif sys.argv[1:] == ["--rehearse-images"]:
        assert os.environ.get("GITHUB_ACTIONS") == "true"
        run_full_rehearsal(scenarios, reviewed_scenarios, images_prepared=True)
    elif sys.argv[1:] == ["--full"]:
        assert os.environ.get("GF3_DISPOSABLE_CI_RUNNER") == "true"
        run_full_rehearsal(scenarios, reviewed_scenarios)
    else:
        assert len(sys.argv) == 1
        if os.environ.get("GITHUB_ACTIONS") == "true":
            run_full_rehearsal(scenarios, reviewed_scenarios)
        else:
            main()
