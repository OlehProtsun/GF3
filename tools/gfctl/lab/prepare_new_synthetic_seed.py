"""Build a NEW portable synthetic GF3 seed. Never operates on a host volume or existing DB."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import xml.etree.ElementTree as ET
from contextlib import closing

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/gfctl"))
from gfctl.core import migrations

TEST = "GF3.Tests.DatabaseMigrationStartupTests.EmployeeHeroMigration_FromProd2_PreservesExistingRowsAndExportsSyntheticBaseline"
MEDIA = "aabbccddeeff00112233445566778899.gif"
GIF = bytes.fromhex("47494638396101000100800000000000ffffff21f90401000000002c000000000100010000020144003b")


def need(value, message):
    if not value:
        raise ValueError(message)


def ordinary(path, *, directory=False):
    st = path.lstat()
    correct = stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode) and st.st_nlink == 1
    need(correct and not getattr(st, "st_file_attributes", 0) & 0x400, "Unexpected file or directory type.")
    return path


def reserve(root, run_id, volume_id):
    need(re.fullmatch("[0-9a-f]{32}", run_id) and re.fullmatch("vol-[0-9a-f]{32}", volume_id),
         "Supply the preselected controller run ID and independently enrolled volume ID.")
    parent = ordinary(root, directory=True)
    for part in (".gf3-agent", "installed-new-synthetic"):
        parent = parent / part
        parent.mkdir(mode=0o700, exist_ok=True)
        ordinary(parent, directory=True)
    job = parent / run_id
    job.mkdir(mode=0o700)  # Existing, partial and linked locations are never reused.
    return job


def checkout(sha):
    # Workstation-only: never execute on a service checkout, under Unix root, or in system paths.
    need(ROOT.is_relative_to(Path.home().resolve()) and ROOT != Path.home().resolve() and
         (os.name != "posix" or os.geteuid() != 0), "Use a non-system, user-owned worktree in your home.")
    ordinary(ROOT / ".git")  # Require a linked worktree, not a deployed/main clone.
    def git(*args):
        return subprocess.check_output(["git", "-C", str(ROOT), *args], text=True, timeout=30).strip()
    need(re.fullmatch("[0-9a-f]{40}", sha) and git("rev-parse", "HEAD") == sha and
         Path(git("rev-parse", "--show-toplevel")).resolve() == ROOT, "Exact local checkout required.")
    need(not git("status", "--porcelain=v1", "--untracked-files=normal"), "Use a clean dedicated worktree.")
    need(git("check-ignore", "--", ".gf3-agent/installed-new-synthetic/check") ==
         ".gf3-agent/installed-new-synthetic/check", "Private output must be ignored by Git.")


def export(job):
    # No caller-selected file, connection string, external package feed or application process.
    # Only this fresh, private test directory can become an input.
    cache = Path(os.environ.get("NUGET_PACKAGES", Path.home() / ".nuget/packages")).resolve(strict=True)
    need(cache.is_dir(), "A complete local NuGet cache is required.")
    tmp = job / "private-tmp"
    tmp.mkdir(mode=0o700)
    env = {k: os.environ[k] for k in ("PATH", "SystemRoot", "WINDIR", "PATHEXT", "ComSpec", "ProgramFiles",
           "ProgramFiles(x86)", "ProgramW6432", "ProgramData", "USERPROFILE", "HOME", "DOTNET_ROOT", "LANG")
           if k in os.environ}
    env.update(TEMP=str(tmp), TMP=str(tmp), TMPDIR=str(tmp), NUGET_PACKAGES=str(cache),
               DOTNET_CLI_HOME=str(job / "dotnet-home"), DOTNET_NOLOGO="1", DOTNET_CLI_TELEMETRY_OPTOUT="1",
               DOTNET_SKIP_FIRST_TIME_EXPERIENCE="1", DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE="1",
               DOTNET_ADD_GLOBAL_TOOLS_TO_PATH="0", MSBUILDDISABLENODEREUSE="1",
               DOTNET_ENVIRONMENT="GfctlEvidenceLab", ASPNETCORE_ENVIRONMENT="GfctlEvidenceLab",
               GF3_EXPORT_RELEASE_BASELINE_DIRECTORY=str(job / "fresh-export"))
    # NuGet on Windows needs profile directories even when all packages are local.
    # A private config plus a single offline source avoids consulting user package feeds.
    if os.name == "nt":
        for key in ("APPDATA", "LOCALAPPDATA"):
            private = job / "dotnet-home" / key
            private.mkdir(parents=True, mode=0o700)
            env[key] = str(private)
    config = ET.Element("configuration")
    sources = ET.SubElement(config, "packageSources")
    ET.SubElement(sources, "clear")
    ET.SubElement(sources, "add", key="offline", value=str(cache))
    offline = job / "offline-nuget.config"
    with offline.open("xb") as file:
        ET.ElementTree(config).write(file, encoding="utf-8", xml_declaration=True)
    project = "GF3.Tests/GF3.Tests.csproj"
    common = ["--artifacts-path", str(job / "isolated-build"), "-p:NuGetAudit=false"]
    commands = [
        ["dotnet", "restore", project, "--configfile", str(offline), "--source", str(cache), "--disable-parallel", *common],
        ["dotnet", "test", project, "--no-restore", "-c", "Release", "--disable-build-servers", "-m:1",
         "-p:UseSharedCompilation=false", "-p:SkipFrontendBuild=true", "--filter", "FullyQualifiedName=" + TEST,
         "--logger", "trx;LogFileName=fixture.trx", "--results-directory", str(job / "proof"), *common],
    ]
    with (job / "local-build.log").open("xb") as log:
        for argv in commands:
            subprocess.run(argv, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                           env=env, timeout=600, check=True)
    verify_trx(job / "proof/fixture.trx")


def verify_trx(path):
    report = ET.parse(ordinary(path))
    cases = report.findall(".//{*}UnitTestResult")
    need(len(cases) == 1 and cases[0].get("testName") == TEST and cases[0].get("outcome") == "Passed",
         "The exact synthetic exporter did not pass once.")


def checked_copy(source, dst):
    ordinary(source)
    need(0 < source.stat().st_size <= 96 * 1024 * 1024, "Source file outside bounded synthetic fixture.")
    with source.open("rb") as src, dst.open("xb") as out:
        shutil.copyfileobj(src, out, length=1024 * 1024)


def seal(job, run_id, volume_id, sha):
    # The source was produced by export() in a directory that did not exist before this run.
    source = ordinary(job / "fresh-export", directory=True)
    for part in ("employee-hero", "prefixes"):
        source = ordinary(source / part, directory=True)
    source = ordinary(source / "prefix-1.db")
    need(not any(source.with_name(source.name + tail).exists() for tail in ("-wal", "-shm", "-journal")),
         "Synthetic fixture has outstanding database sidecars.")
    gif = ordinary(ordinary(source.parents[1] / "communication-gifs", directory=True) / MEDIA)
    need(gif.stat().st_size == len(GIF) and gif.read_bytes() == GIF, "Unexpected synthetic GIF.")
    known = json.loads((ROOT / "tools/gfctl/lab/fixtures/hero-history-v1.json").read_text())
    need(0 < source.stat().st_size <= 96 * 1024 * 1024, "Synthetic DB is outside the expected size bound.")
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        history = migrations.read_history(db)
        schema = migrations.schema_stamp(db)
        need(schema == known["schema"] and history == [row[0] for row in known["identities"]],
             "Unexpected schema/history: do not use a historical seed as a newer release.")
        need(db.execute("PRAGMA quick_check").fetchall() == [("ok",)] and not db.execute("PRAGMA foreign_key_check").fetchone(),
             "Synthetic DB did not pass consistency checks.")
    out = job / "seed"
    out.mkdir(mode=0o700)
    primary = out / "primary"
    primary.mkdir(mode=0o700)
    media = primary / "communication-gifs"
    media.mkdir(mode=0o700)
    checked_copy(source, primary / "SQLite.db")
    checked_copy(gif, media / MEDIA)
    with (primary / ".gfctl-volume-id").open("xb") as f:
        f.write((volume_id[4:] + "\n").encode("ascii"))
    files = {}
    for item in (primary / "SQLite.db", media / MEDIA, primary / ".gfctl-volume-id"):
        with item.open("rb") as stream:
            files[item.relative_to(out).as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
    receipt = dict(format="gfctl-new-synthetic-seed/v1", scenario="new", source_sha=sha,
                   controller_run_id=run_id, controller_volume_id=volume_id,
                   source_test=TEST, history_count=len(history), last_migration=history[-1],
                   expected_schema_sha256=schema, files=files, qualified_for_install=False)
    with (out / "seed-receipt.json").open("x", encoding="utf-8", newline="\n") as f:
        json.dump(receipt, f, sort_keys=True, indent=2)
        f.write("\n")
    return out


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--source-sha", required=True, help="exact clean local source revision")
    cli.add_argument("--new-run-id", required=True, help="fresh 32-lowercase-hex disposable run")
    cli.add_argument("--controller-volume-id", required=True, help="independently selected vol-<32 lowercase hex>")
    args = cli.parse_args()
    checkout(args.source_sha)
    job = reserve(ROOT, args.new_run_id, args.controller_volume_id)
    export(job)
    checkout(args.source_sha)
    print(seal(job, args.new_run_id, args.controller_volume_id, args.source_sha))
