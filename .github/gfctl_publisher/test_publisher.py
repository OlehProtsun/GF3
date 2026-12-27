"""Isolated negative tests and actual age/skopeo file-only handoff; no signing/publish/network."""

import contextlib
import copy
import gzip
import io
import json
import os
import shutil
import sqlite3
import subprocess as sp
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import publisher as p
import rehearse

R = 777
A = 2
S = "1" * 40
T = "2" * 40
MASTER = "3" * 40
REPO = {"id": p.RID, "full_name": p.REPO, "default_branch": "master", "visibility": "public"}
ROW = {
    "id": R,
    "run_attempt": A,
    "workflow_id": p.WID,
    "path": p.CI,
    "event": "push",
    "head_branch": "PROD2",
    "head_sha": S,
    "status": "completed",
    "conclusion": "success",
    "repository": REPO,
    "head_repository": REPO,
}
JOBS = [
    {
        "name": n,
        "id": 100 + i,
        "run_id": R,
        "run_attempt": A,
        "head_sha": S,
        "status": "completed",
        "conclusion": "skipped" if n == "diagnostic" else "success",
        "runner_group_name": "GitHub Actions",
        "labels": ["ubuntu-24.04"],
    }
    for i, n in enumerate(sorted(p.JOBS | {"diagnostic"}))
]
TREE = [
    {
        "path": k,
        "sha": v,
        "type": "tree" if k == "FrontEnd/scripts/ci-browser" else "blob",
        "mode": "040000" if k == "FrontEnd/scripts/ci-browser" else "100644",
    }
    for k, v in p.CI_CONTROLS.items()
]
ENV = {
    "GITHUB_REPOSITORY": p.REPO,
    "GITHUB_REPOSITORY_ID": str(p.RID),
    "GITHUB_EVENT_NAME": "workflow_run",
    "GITHUB_REF": "refs/heads/master",
    "GITHUB_SHA": MASTER,
    "GITHUB_WORKFLOW_SHA": MASTER,
    "ENROLLED_POLICY_TREE": MASTER,
    "MEASURED_POLICY_TREE": MASTER,
    "GITHUB_WORKFLOW_REF": p.REPO + "/" + p.WF + "@refs/heads/master",
    "GITHUB_RUN_ID": "222",
    "GITHUB_RUN_ATTEMPT": "1",
}
EVENT = {"action": "completed", "workflow_run": ROW, "repository": REPO}
BASE = "/repos/" + p.REPO


def entries():
    return copy.deepcopy(
        {
            BASE: REPO,
            BASE + "/branches/master": {
                "name": "master",
                "protected": True,
                "commit": {"sha": MASTER},
            },
            BASE + "/branches/PROD2": {
                "name": "PROD2",
                "protected": True,
                "commit": {"sha": S},
                "protection": {
                    "enabled": True,
                    "required_status_checks": {
                        "enforcement_level": "everyone",
                        "checks": [{"context": n, "app_id": 15368} for n in p.CHECKS],
                    },
                },
            },
            BASE + f"/actions/workflows/{p.WID}": {
                "id": p.WID,
                "name": "CI",
                "path": p.CI,
                "state": "active",
            },
            BASE
            + f"/actions/workflows/{p.WID}/runs?branch=PROD2&event=push&head_sha={S}&per_page=2": {
                "total_count": 1,
                "workflow_runs": [{"id": R}],
            },
            BASE + f"/actions/runs/{R}": ROW,
            BASE + f"/actions/runs/{R}/attempts/{A}": ROW,
            BASE + f"/contents/{p.CI}?ref={S}": {"path": p.CI, "type": "file", "sha": p.BLOB},
            BASE + f"/actions/runs/{R}/attempts/{A}/jobs?per_page=100": {
                "jobs": JOBS,
                "total_count": len(JOBS),
            },
            BASE + f"/git/commits/{S}": {
                "sha": S,
                "tree": {"sha": T},
                "parents": [{"sha": "4" * 40}],
            },
            BASE + f"/git/trees/{T}?recursive=1": {"truncated": False, "sha": T, "tree": TREE},
        }
    )


def blob(raw, mt):
    return {"mediaType": mt, "size": len(raw), "digest": "sha256:" + p.digest(raw)}


def oci(path, *, tampered=False, extra=False, duplicate=False):
    def raw(x):
        return json.dumps(x, separators=(",", ":")).encode()

    fs = io.BytesIO()
    with tarfile.open(fileobj=fs, mode="w") as t:
        f = tarfile.TarInfo("witness")
        f.size = 3
        t.addfile(f, io.BytesIO(b"lab"))
    data = fs.getvalue()
    layer = gzip.compress(data, mtime=0)
    diff = "sha256:" + p.digest(data)
    mt = "application/vnd.oci.image."
    cfg = raw(
        {
            "architecture": "amd64",
            "os": "linux",
            "config": {"Labels": {"org.opencontainers.image.revision": S}},
            "rootfs": {"type": "layers", "diff_ids": [diff]},
            "history": [{"created_by": "disposable test"}],
        }
    )
    lc = blob(layer, mt + "layer.v1.tar+gzip")
    c = blob(cfg, mt + "config.v1+json")
    man = raw({"schemaVersion": 2, "mediaType": p.MANIFEST, "config": c, "layers": [lc]})
    m = blob(man, p.MANIFEST)
    files = {
        "oci-layout": raw({"imageLayoutVersion": "1.0.0"}),
        "index.json": raw({"schemaVersion": 2, "manifests": [m, m] if extra else [m]}),
        "blobs/sha256/" + m["digest"][7:]: man,
        "blobs/sha256/" + c["digest"][7:]: cfg,
        "blobs/sha256/" + lc["digest"][7:]: len(layer) * b"x" if tampered else layer,
    }
    with tarfile.open(path, "w:") as t:
        for k, b in files.items():
            info = tarfile.TarInfo(k)
            info.size = len(b)
            t.addfile(info, io.BytesIO(b))
        if duplicate:
            info = tarfile.TarInfo("oci-layout")
            info.size = 0
            t.addfile(info, io.BytesIO())
    return m["digest"], c["digest"], len(data), diff


class TrustedGate(unittest.TestCase):
    def test_exact_context(self):
        r = p.context(entries().__getitem__, ENV, EVENT)
        self.assertEqual(r["ci"]["run_attempt"], 2)
        self.assertEqual(r["source"]["tree"], T)
        self.assertEqual(r["publisher"]["sha"], MASTER)

    def test_versioned_gate_does_not_depend_on_master_readme_or_candidate_parent(self):
        rows = entries()
        old = p.context(rows.__getitem__, ENV, EVENT)
        changed = "b" * 40
        rows[BASE + "/branches/master"]["commit"]["sha"] = changed
        later = p.context(
            rows.__getitem__, {**ENV, "GITHUB_SHA": changed, "GITHUB_WORKFLOW_SHA": changed}, EVENT
        )
        self.assertEqual(old["gate"], later["gate"])
        self.assertNotEqual(old["publisher"]["sha"], later["publisher"]["sha"])
        self.assertEqual(later["gate"]["id"], "gf3-single-host-release")
        self.assertEqual(later["gate"]["version"], 1)
        self.assertEqual(
            later["gate"]["critical"],
            [
                "compiled-ef",
                "exact-protected-push",
                "qualified-platform-image",
                "reviewed-ci-controls",
            ],
        )
        self.assertEqual(old["gate"]["policy_revision"], ENV["MEASURED_POLICY_TREE"])
        self.assertNotEqual(p.BASELINE, old["first_parent"])

    def test_issuer_prepare_emits_measured_contract_not_a_signature(self):
        with tempfile.TemporaryDirectory() as td:
            r = Path(td)
            a = r / "image.oci"
            m, c, _, _ = oci(a)
            event = r / "event"
            event.write_text(json.dumps(EVENT))
            out = r / "out"
            pred = r / "predicate"
            f = entries()
            f["/users/OlehProtsun/packages/container/gf3-release"] = {
                "id": 33,
                "package_type": "container",
                "visibility": "private",
                "name": "gf3-release",
                "repository": REPO,
                "owner": {"login": "OlehProtsun"},
            }
            env = {
                **ENV,
                "GITHUB_EVENT_PATH": str(event),
                "RELEASE_PACKAGE": "gf3-release",
                "RELEASE_PACKAGE_ID": "33",
                "QUALIFIED_EF_COUNT": "2",
                "QUALIFIED_EF_SHA256": "5" * 64,
                "QUALIFIED_EF_HISTORY": "6" * 64,
                "TESTED_MANIFEST": m,
                "TESTED_CONFIG": c,
                "GITHUB_OUTPUT": str(out),
            }
            with (
                patch("publisher.GitHub", return_value=f.__getitem__),
                patch.dict(os.environ, env, clear=True),
                patch(
                    "sys.argv",
                    ["publisher.py", "prepare", "--archive", str(a), "--predicate", str(pred)],
                ),
            ):
                p.main()
            row = json.loads(pred.read_text())
            self.assertEqual(
                set(row), {"schema", "source", "ci", "publisher", "oci", "ef", "gate", "ci_paths"}
            )
            self.assertEqual(
                row["ef"],
                {
                    "format": "gfctl-ef/v1",
                    "provider": "Microsoft.EntityFrameworkCore.Sqlite",
                    "catalog_sha256": "5" * 64,
                    "history_sha256": "6" * 64,
                    "migration_count": 2,
                },
            )
            self.assertTrue(
                row["oci"]["manifest_digest"] == m and row["gate"]["result"] == "passed"
            )
            self.assertNotIn("signature", row)

    def test_ci_inventory_reviewed_split_rename_and_absence(self):
        old = ".github/workflows/ci-old.yml"
        new = ".github/workflows/backend.yml"
        rules = {old: (None, S), new: (T, None)}
        tree = {
            "truncated": False,
            "tree": [{"path": new, "mode": "100644", "type": "blob", "sha": T}],
        }
        out = p.ci_inventory(tree, rules)
        self.assertEqual(out["version"], 1)
        self.assertEqual(
            out["entries"][0], {"path": new, "state": "present", "mode": "100644", "blob_sha": T}
        )
        self.assertEqual(
            out["entries"][1],
            {
                "path": old,
                "state": "absent",
                "mode": None,
                "blob_sha": None,
                "previous_blob_sha": S,
            },
        )
        for path in (
            p.WF,
            ".github/workflows/ci-deploy.yml",
            ".github/workflows/setup-secrets.yml",
            ".github/gfctl_publisher/gate.py",
            "scripts/agent/../secrets.py",
            "deploy/security/tests/test.py",
            ".github/workflows/*",
            "/.github/workflows/ci.yml",
        ):
            self.assertRaises(
                ValueError, p.ci_inventory, {"truncated": False, "tree": []}, {path: (None, S)}
            )
        for changed in ({"sha": S}, {"mode": "120000"}, {"type": "tree"}, {"path": old}):
            bad = copy.deepcopy(tree)
            bad["tree"][0].update(changed)
            self.assertRaises(ValueError, p.ci_inventory, bad, rules)
        self.assertRaises(ValueError, p.ci_inventory, tree, {old: (None, None)})

    def test_refusals(self):
        def validate(rows):
            return p.context(rows.__getitem__, ENV, EVENT)

        for path, fields in (
            (BASE + "/branches/master", {"protected": False}),
            (BASE + "/branches/master", {"commit": {"sha": S}}),
            (BASE + "/branches/PROD2", {"protected": False}),
            (BASE + "/branches/PROD2", {"commit": {"sha": MASTER}}),
            (BASE + f"/actions/runs/{R}", {"run_attempt": 3}),
            (BASE + f"/actions/runs/{R}", {"conclusion": "failure"}),
            (BASE + f"/actions/runs/{R}", {"status": "in_progress"}),
            (BASE + f"/actions/runs/{R}", {"event": "workflow_dispatch"}),
            (BASE + f"/actions/runs/{R}", {"head_repository": {"id": 99, "full_name": p.REPO}}),
            (BASE + f"/contents/{p.CI}?ref={S}", {"sha": MASTER}),
            (BASE + f"/git/trees/{T}?recursive=1", {"truncated": True}),
            (BASE + f"/actions/workflows/{p.WID}", {"path": "custom.yml"}),
        ):
            with self.subTest(path=path, fields=fields):
                rows = entries()
                rows[path].update(fields)
                self.assertRaises(ValueError, validate, rows)
        rows = entries()
        rows[BASE + f"/git/trees/{T}?recursive=1"]["tree"][-1]["sha"] = S
        self.assertRaises(ValueError, validate, rows)
        for k, v in (
            ("GITHUB_EVENT_NAME", "push"),
            ("GITHUB_REF", "refs/heads/PROD2"),
            ("ENROLLED_POLICY_TREE", S),
            ("GITHUB_WORKFLOW_REF", p.REPO + "/foo.yml@refs/heads/master"),
        ):
            with self.subTest(k=k):
                self.assertRaises(
                    ValueError, p.context, entries().__getitem__, {**ENV, k: v}, EVENT
                )
        with self.assertRaises(PermissionError):
            p.context(
                lambda _: (_ for _ in ()).throw(PermissionError("API unavailable")), ENV, EVENT
            )

    def test_newest_attempt_incomplete_or_red_invalidates_previous_green(self):
        # A previous completed green is never enough once a newer attempt exists.
        for status, conclusion in [("in_progress", None), ("completed", "failure")]:
            rows = entries()
            latest = rows[BASE + f"/actions/runs/{R}"].copy()
            latest.update(run_attempt=A + 1, status=status, conclusion=conclusion)
            rows[BASE + f"/actions/runs/{R}"] = latest
            with self.subTest(status=status):
                self.assertRaises(ValueError, p.context, rows.__getitem__, ENV, EVENT)

    def test_selective_rerun_requires_independently_proved_full_coverage(self):
        # v1 current adapter has NO approved cross-attempt aggregation rule or by-name fallback.
        ci = {"run_id": R, "run_attempt": A, "head_sha": S}
        effective = copy.deepcopy(JOBS)
        effective[0]["run_attempt"] = A - 1
        self.assertRaises(
            ValueError, p.check_jobs, {"jobs": effective, "total_count": len(effective)}, ci
        )
        subset = [effective[1]]
        self.assertRaises(ValueError, p.check_jobs, {"jobs": subset, "total_count": 1}, ci)
        p.check_jobs({"jobs": JOBS, "total_count": len(JOBS)}, ci)

    def test_partial_or_disguised_jobs_refused(self):
        ci = {"run_id": R, "run_attempt": A, "head_sha": S}
        for patch_ in (
            {"run_attempt": 1},
            {"run_id": 8},
            {"head_sha": MASTER},
            {"conclusion": "skipped"},
            {"runner_group_name": "Self-hosted"},
            {"labels": ["self-hosted"]},
            {"name": JOBS[1]["name"]},
            {"id": JOBS[1]["id"]},
        ):
            with self.subTest(patch_=patch_):
                rows = copy.deepcopy(JOBS)
                rows[0].update(patch_)
                self.assertRaises(
                    ValueError, p.check_jobs, {"jobs": rows, "total_count": len(rows)}, ci
                )
        self.assertRaises(
            ValueError, p.check_jobs, {"jobs": JOBS[:-1], "total_count": len(JOBS)}, ci
        )

    def test_private_package_readback_and_custody(self):
        good = {
            "id": 33,
            "package_type": "container",
            "visibility": "private",
            "name": "gf3-release",
            "repository": REPO,
            "owner": {"login": "OlehProtsun"},
        }
        self.assertEqual(
            p.ensure_private(lambda _: good, "gf3-release", 33), "ghcr.io/olehprotsun/gf3-release"
        )
        for ch in (
            {"id": 34},
            {"visibility": "public"},
            {"visibility": "internal"},
            {"package_type": "npm"},
            {"repository": None},
            {"owner": {"login": "else"}},
        ):
            self.assertRaises(
                ValueError, p.ensure_private, lambda _: {**good, **ch}, "gf3-release", 33
            )
        for slug in ("gf3", "../gf3-release", "gf3-release/image", "gf3-release:latest"):
            self.assertRaises(ValueError, p.package, slug)

    def test_bound_artifact(self):
        pub = {"publisher": {"run_id": 11, "run_attempt": 2, "sha": MASTER}}
        w = {
            "id": 11,
            "repository_id": p.RID,
            "head_repository_id": p.RID,
            "head_sha": MASTER,
            "head_branch": "master",
        }
        x = {
            "id": 123,
            "expired": False,
            "size_in_bytes": 123,
            "name": "encrypted-gf3-11-2",
            "workflow_run": w,
        }
        p.encrypted_artifact(lambda _: x, 123, pub)
        for ch in (
            {"name": "encrypted-gf3-11-1"},
            {"expired": True},
            {"size_in_bytes": 6 << 30},
            {"id": 124},
            {"workflow_run": {**w, "head_sha": S}},
        ):
            self.assertRaises(ValueError, p.encrypted_artifact, lambda _: {**x, **ch}, 123, pub)

    def test_competing_discovery_tag_fails_without_writes(self):
        good = {
            "source": {"sha": S},
            "ci": {"run_id": R, "run_attempt": A},
            "oci": {
                "name": "ghcr.io/olehprotsun/gf3-release",
                "manifest_digest": "sha256:" + ("8" * 64),
            },
        }
        for cp in (
            sp.CompletedProcess([], 0, b"other", b""),
            sp.CompletedProcess([], 1, b"", b"unauthorized"),
            sp.CompletedProcess([], 1, b"", b"connection refused"),
        ):
            with patch("publisher.subprocess.run", return_value=cp) as fake:
                self.assertRaises(
                    ValueError, p.registry, "stage", Path("/not-read"), good, Path("/no-auth")
                )
                self.assertEqual(fake.call_count, 1)
                self.assertEqual(fake.call_args.args[0][:2], ["skopeo", "inspect"])

    def test_registry_spurious_success_not_admitted(self):
        d = "sha256:" + p.digest(b"original")
        pred = {
            "source": {"sha": S},
            "ci": {"run_id": R, "run_attempt": A},
            "oci": {"name": "ghcr.io/olehprotsun/gf3-release", "manifest_digest": d},
        }
        missing = sp.CompletedProcess([], 1, b"", b"manifest unknown")
        success = sp.CompletedProcess([], 0, b"", b"")
        bad = sp.CompletedProcess([], 0, b"changed", b"")
        with (
            patch("publisher.subprocess.run", side_effect=[missing, success, bad]) as fake,
            patch(
                "publisher.measured_layout",
                return_value=contextlib.nullcontext("oci:/synthetic:qualified"),
            ),
        ):
            self.assertRaises(
                ValueError, p.registry, "stage", Path("/synthetic"), pred, Path("/synthetic-auth")
            )
            self.assertEqual(fake.call_args_list[1].args[0][1], "copy")
            self.assertIn("@" + d, fake.call_args_list[1].args[0][-1])
            self.assertNotIn(":latest", " ".join(fake.call_args_list[1].args[0]))

    def test_oci_exact_bytes_rootfs_and_bad_inputs(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "image.oci"
            m, c, n, r = oci(f)
            o = p.image_row(f, S, "fixture")
            self.assertEqual(
                o,
                {
                    "name": "fixture",
                    "platform": "linux/amd64",
                    "manifest_digest": m,
                    "config_digest": c,
                    "unpacked_bytes": n,
                    "rootfs_sha256": p.digest(json.dumps([r], separators=(",", ":")).encode()),
                },
            )
            self.assertRaises(ValueError, p.image_row, f, MASTER, "fixture")
            for opts in ({"extra": True}, {"tampered": True}, {"duplicate": True}):
                oci(f, **opts)
                self.assertRaises(ValueError, p.image_row, f, S, "fixture")

    def test_real_sqlite_copy_post_write_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            a, b, c = [rehearse.frame(root, n) for n in ("baseline", "point", "staged")]
            with contextlib.closing(sqlite3.connect(a / "SQLite.db")) as db:
                db.executescript(
                    'CREATE TABLE __EFMigrationsHistory(MigrationId TEXT PRIMARY KEY);INSERT INTO __EFMigrationsHistory VALUES("A");CREATE TABLE shop(name TEXT,address TEXT,description TEXT);'
                )
                db.commit()
            rehearse.witness(a, "old", True)
            rehearse.snapshot(a, b)
            rehearse.snapshot(b, c)
            rehearse.witness(c, "new", True)
            rehearse.witness(c, "old")
            self.assertRaises(ValueError, rehearse.witness, b, "new")
            self.assertEqual(rehearse.probe(a), rehearse.probe(c))

    @unittest.skipUnless(
        shutil.which("age") and shutil.which("age-keygen") and shutil.which("skopeo"),
        "file-only age/skopeo integration requires official CLIs",
    )
    def test_real_encryption_and_digest_preserving_local_oci(self):
        with tempfile.TemporaryDirectory() as td:
            r = Path(td)
            f = r / "image.oci"
            m, c, _, _ = oci(f)

            def run(args):
                return sp.run(args, check=True, capture_output=True).stdout

            policy = r / "policy.json"
            policy.write_text(
                '{"default":[{"type":"reject"}],"transports":{"oci":{"":[{"type":"insecureAcceptAnything"}]}}}'
            )  # disposable known fixture, never used for real registry or publisher trust
            run(["age-keygen", "-o", str(r / "a")])
            run(["age-keygen", "-o", str(r / "b")])
            pub = run(["age-keygen", "-y", str(r / "a")]).decode().strip()
            sealed = r / "sealed"
            run(["age", "-r", pub, "-o", str(sealed), str(f)])
            self.assertNotIn(b"org.opencontainers.image.revision", sealed.read_bytes())
            self.assertNotEqual(sealed.read_bytes(), f.read_bytes())
            self.assertEqual(run(["age", "-d", "-i", str(r / "a"), str(sealed)]), f.read_bytes())
            self.assertNotEqual(
                sp.run(
                    ["age", "-d", "-i", str(r / "b"), str(sealed)], capture_output=True
                ).returncode,
                0,
            )
            b = bytearray(sealed.read_bytes())
            b[-1] ^= 1
            sealed.write_bytes(b)
            self.assertNotEqual(
                sp.run(
                    ["age", "-d", "-i", str(r / "a"), str(sealed)], capture_output=True
                ).returncode,
                0,
            )
            o = r / "disk-only"
            with p.measured_layout(f, m) as src:
                run(
                    [
                        "skopeo",
                        "--policy",
                        str(policy),
                        "copy",
                        "--preserve-digests",
                        src,
                        "oci:" + str(o) + ":qualified",
                    ]
                )
            manifest = run(["skopeo", "inspect", "--raw", "oci:" + str(o) + ":qualified"])
            p.fence_digest(manifest, m)
            self.assertEqual(json.loads(manifest)["config"]["digest"], c)


if __name__ == "__main__":
    unittest.main(verbosity=2)
