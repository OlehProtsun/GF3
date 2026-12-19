"""Optional offline native + Restic rehearsal using ONLY the repo's synthetic EF lab fixture.

Not unittest discovery: requires explicit verified Restic executable, built .NET lab verifier and generated
synthetic EF fixture. Any missing prerequisite yields a nonzero result, never a skipped-green claim.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
import uuid

from gfctl.adapters.restic_local import LocalRepository
from gfctl.core.backup import DB, MEDIA, capture, manifest_digest, materialize, verify
from gfctl.core.backup_fs import copy_private, mkdir, need, new_file, no_links, private, read_json, regular
from gfctl.core.dr_lab import IMAGE


def rehearse(restic, pin, dotnet):
    repo_root = Path(__file__).resolve().parents[3]
    state = repo_root / ".gf3-agent"
    fixture = no_links(state / "gfctl-ef" / "fixtures" / "employee-hero")
    baseline = read_json(repo_root / "tools/gfctl/lab/fixtures/hero-history-v1.json")
    need(baseline["format"] == "gfctl-historical-lab/v1" and baseline["repository"] == "OlehProtsun/GF3",
         "unknown synthetic fixture provenance")
    source_db = fixture / "prefixes/prefix-1.db"
    regular(source_db)
    binary = repo_root / "GF3.WebApi/bin/Release/net10.0/WebApi.dll"
    regular(binary)
    regular(dotnet)
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="gfctl-native-dr-", dir=state) as t:
        root = Path(t)
        private(root, True)
        source, vault, target, offsite = (mkdir(root,n) for n in ("source","vault","new-volumes","offsite"))
        with new_file(source / DB):
            pass
        with closing(sqlite3.connect(source_db.as_uri()+"?mode=ro", uri=True)) as src, \
             closing(sqlite3.connect(source / DB)) as dst:
            src.backup(dst)
        media = mkdir(source, MEDIA)
        for f in (fixture / MEDIA).iterdir():
            need(re.fullmatch(r"[a-f0-9]{32}\.gif", f.name), "unrecognized fixture media")
            copy_private(f, media / f.name)
        # The schema fixture's GIF begins unreferenced. Attach it to a new synthetic message in this
        # invocation's *private copy*, never the original fixture, so the real GF schema exercises media-backed DR.
        files = list(media.iterdir())
        need(len(files) == 1, "one synthetic GIF fixture required")
        g = files[0]
        attachment = json.dumps({"Key":g.stem,"Size":g.stat().st_size})
        with closing(sqlite3.connect(source / DB)) as db, db:
            db.execute("INSERT INTO communication_message (title,body,deadline_at_utc,created_at_utc,"
                       "created_by_manager_name,gif_attachment_json) VALUES(?,?,?,?,?,?)",
                       ("Synthetic DR marker", "Test fixture only", "2024-01-02T00:00:00Z",
                        "2024-01-01T00:00:00Z","Synthetic lab",attachment))
        package = capture(vault, source/DB, release=baseline["revision"], image_digest=IMAGE)
        manifest = verify(package)
        need([x[0] for x in manifest["compatibility"]["ef_prefix"]] == [x[0] for x in baseline["identities"]],
             "synthetic input does not match the reviewed real EF prefix")
        need(len(manifest["files"]) == 2, "expected GF database and its referenced GIF")
        r = LocalRepository.initialize(offsite, restic, pin)
        u = r.uploader().upload(package)
        v = r.verifier().check(u["snapshot"])
        source.rename(root/"detached-source")
        vault.rename(root/"detached-vault")
        restoring = time.monotonic()
        downloaded = r.driller().restore(v["snapshot"])
        volume = materialize(downloaded, target, "gfctl-v2-restore-"+uuid.uuid4().hex, expected_digest=v["manifest"])
        result = {}
        def native_smoke(path):
            app_env = {"ASPNETCORE_ENVIRONMENT":"GfctlRestoreLab","DOTNET_ENVIRONMENT":"GfctlRestoreLab",
                       "TMP":str(target),"TEMP":str(target),"TMPDIR":str(target),"HOME":str(root),
                       "USERPROFILE":str(root),"DOTNET_CLI_HOME":str(root),"DOTNET_NOLOGO":"1",
                       "DOTNET_CLI_TELEMETRY_OPTOUT":"1","DOTNET_SKIP_FIRST_TIME_EXPERIENCE":"1"}
            if os.name == "nt":
                app_env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
            proc = subprocess.run([str(dotnet),str(binary),"--gfctl-v2-lab-verify-restore",str(path),baseline["schema"]],
                                  cwd=root, env=app_env, capture_output=True, timeout=90, check=False,
                                  stdin=subprocess.DEVNULL, shell=False)
            need(proc.returncode == 0, "native readiness exited " + str(proc.returncode) + ": " +
                 (proc.stderr.decode("utf-8", errors="replace")[:200] or "no diagnostic"))
            evidence = json.loads(proc.stdout.decode("utf-8"))
            need(evidence.get("status") == "ok" and evidence.get("mode") == "private-restore-only"
                 and evidence.get("schemaVerified") is True and evidence.get("historyVerified") is True
                 and evidence.get("workersStarted") is False, "native private readiness evidence missing")
            result["native_health"] = evidence
            return True
        receipt = r.driller().attest(v["snapshot"], downloaded, volume, native_smoke)
        stats = json.loads(r._exec(["stats","--mode","raw-data","--json"]))
        result.update(status="PASS", proof_scope="real .NET isolated restore readiness; no GF listener, VM or external store",
                      stage=receipt["stage"], ef_rows=len(manifest["compatibility"]["ef_prefix"]),
                      payload_bytes=sum(f["size"] for f in manifest["files"]), files=len(manifest["files"]),
                      repo_files_bytes=sum(f.stat().st_size for f in r.repo.rglob("*") if f.is_file()),
                      blob_bytes=stats["total_size"], recovery_seconds=round(time.monotonic()-restoring,3),
                      total_seconds=round(time.monotonic()-start,3), image="synthetic digest metadata, not a loaded GF image")
        return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--restic",type=Path,required=True)
    p.add_argument("--restic-sha256",required=True)
    p.add_argument("--dotnet",type=Path,required=True)
    a=p.parse_args()
    print(json.dumps(rehearse(a.restic,a.restic_sha256,a.dotnet),sort_keys=True))
