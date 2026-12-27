#!/usr/bin/env python3
"""Trusted default-branch issuer. No target-provided program runs in this process."""

import argparse
import hashlib
import contextlib
import tarfile
import tempfile
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from inspect_oci import inspect_archive, MANIFEST

REPO, RID = "OlehProtsun/GF3", 1086715477
CI, WID, BLOB = ".github/workflows/ci.yml", 306281689, "c13b6ab5b3fbf1fcfd6f5b4cb53c60de19734bec"
WF = ".github/workflows/gfctl-release-publisher.yml"
BASELINE = "1a8d5da3f2a1e874bba2a8e59232fee01cec880f"  # Known qualified LAB input, NOT an assertion about the active site.
PREDICATE = "https://github.com/OlehProtsun/GF3/attestations/single-host-release/v1"
GATE_ID = "gf3-single-host-release"
CRITICAL = [
    "compiled-ef",
    "exact-protected-push",
    "qualified-platform-image",
    "reviewed-ci-controls",
]
CHECKS = {"Build and test", "Playwright smoke", "Docker image"}
JOBS = (
    CHECKS
    | {
        "Backend tests",
        "Frontend lint and unit tests",
        "Host Guard tests",
        "Browser frontend build and inventory",
        "Browser API publish",
        "Critical browser smoke",
        "Synthetic release fixtures",
    }
    | {
        f"Browser regression ({p}-{i})"
        for p, n in [
            ("chromium", 2),
            ("mobile-chrome", 2),
            ("webkit-laptop", 4),
            ("webkit-iphone-x", 4),
        ]
        for i in range(1, n + 1)
    }
)

# Hash the control scripts that establish coverage and aggregate results, not just the YAML wrapper.
# Accepted canonical production baseline differs from qualified APP in its first-transition rehearsal.
CI_CONTROLS = {
    CI: BLOB,
    "scripts/agent/release_proof.py": "184fd0c81d5d12b6a323057bfabf0e391ce06c1f",
    "scripts/agent/release_fixtures.py": "e6de5f0d3f39c2156e9a7e3d9a8133a2ff51163e",
    "FrontEnd/scripts/ci-browser": "a8c47ca4cb48065a7aa3860574163fab84020831",
    "FrontEnd/scripts/playwright-preview.mjs": "70834196ad4261f6678b7fff5f11cff666fa051f",
    "FrontEnd/playwright.config.ts": "f031341d3ba79255356aa40611fbf387e5793631",
    "FrontEnd/playwright.smoke.config.ts": "94d1fc973b00056e81f2471ace2cde46b94a704a",
    "GF3.Tests/GF3.Tests.csproj": "273b6f30bfe25246757b3095aacf82821b90fdec",
    "deploy/security/tests/rehearse_release.py": "3a66ed9308ba6f3be9b0be586045feea6664da33",
}

# Explicitly reviewed NON-AUTHORITY paths only. Changing a workflow's name, privileges,
# ref, triggers, external actions, or any of its helpers requires a new policy review.
# Map path -> (approved target regular blob or None when deleted, reviewed predecessor
# blob or None when this is an addition). This is not a pattern authorizing future files.
CI_INVENTORY = {
    k: (CI_CONTROLS[k], CI_CONTROLS[k])
    for k in (
        CI,
        "scripts/agent/release_proof.py",
        "scripts/agent/release_fixtures.py",
        "FrontEnd/playwright.config.ts",
        "FrontEnd/playwright.smoke.config.ts",
    )
}


def nonauthority_path(k):
    if (
        not isinstance(k, str)
        or len(k) > 220
        or not re.fullmatch(r"[A-Za-z0-9._/-]+", k)
        or any(t in ("", ".", "..") for t in k.split("/"))
    ):
        return False
    blocked = (
        "publish",
        "deploy",
        "attest",
        "credential",
        "enroll",
        "retention",
        "signer",
        "secret",
        "permission",
        "oidc",
        "security",
        "admin",
        "gfctl-",
    )
    if k == WF or any(word in k.lower() for word in blocked):
        return False
    return bool(
        re.fullmatch(r"\.github/workflows/[a-z0-9][a-z0-9-]*\.ya?ml", k)
        or re.fullmatch(
            r"(scripts/agent|FrontEnd/scripts/ci-browser)/[A-Za-z0-9][A-Za-z0-9._-]*\.(py|json|mjs|ts)",
            k,
        )
        or re.fullmatch(r"FrontEnd/playwright(?:\.[A-Za-z0-9_-]+)?\.config\.ts", k)
    )


def ci_inventory(data, rules):
    need(
        type(rules) is dict and 0 < len(rules) <= 64 and data["truncated"] is False,
        "invalid/incomplete non-authority CI inventory",
    )
    indexed = {}
    for r in data["tree"]:
        k = r["path"]
        if k not in rules:
            continue
        need(k not in indexed, "ambiguous CI inventory")
        indexed[k] = r
    entries = []
    for k, (target, previous) in sorted(rules.items()):
        need(
            nonauthority_path(k) and (previous is None or hex40(previous)),
            "unsafe or unreviewed prior CI inventory path",
        )
        if target is None:
            need(
                hex40(previous) and k not in indexed,
                "retired CI path lacks reviewed old blob or is still present",
            )
            state = "absent"
            mode = None
        else:
            r = indexed.get(k, {})
            need(
                hex40(target)
                and (r.get("type"), r.get("mode"), r.get("sha")) == ("blob", "100644", target),
                "non-authority CI inventory is not exact reviewed regular target",
            )
            state = "present"
            mode = "100644"
        e = {"path": k, "state": state, "mode": mode, "blob_sha": target}
        if previous is not None:
            e["previous_blob_sha"] = previous
        entries.append(e)
    return {"version": 1, "entries": entries}


def controls(data, tree, sha):
    need(data["truncated"] is False and data["sha"] == tree, "incomplete CI control tree")
    want = CI_CONTROLS.copy()
    if sha == BASELINE:
        want["deploy/security/tests/rehearse_release.py"] = (
            "4a7a75eb30a05e681337ee8d4e56e98b78938f03"
        )
    found = {}
    for r in data["tree"]:
        k = r["path"]
        if k not in want:
            continue
        isdir = k == "FrontEnd/scripts/ci-browser"
        need(
            k not in found
            and (r["type"], r["mode"]) == (("tree", "040000") if isdir else ("blob", "100644")),
            "ambiguous or indirect CI control",
        )
        found[k] = r["sha"]
    need(found == want, "CI coverage or release-rehearsal controls changed; review and re-enroll")


def need(condition, reason):
    if not condition:
        raise ValueError(reason)


def jload(raw):
    def pairs(xs):
        d = dict(xs)
        need(len(xs) == len(d), "repeated JSON key")
        return d

    return json.loads(
        raw, object_pairs_hook=pairs, parse_constant=lambda _: need(False, "nonfinite JSON value")
    )


def hex40(x):
    return isinstance(x, str) and re.fullmatch("[a-f0-9]{40}", x)


def number(x):
    return type(x) is int and 0 < x < 2**53


def natural(number_string):
    need(
        isinstance(number_string, str) and re.fullmatch(r"[1-9][0-9]{0,15}", number_string),
        "invalid numeric identity",
    )
    n = int(number_string)
    need(number(n), "identity exceeds limit")
    return n


def package(n):
    need(
        isinstance(n, str) and re.fullmatch(r"gf3-release(?:-[a-z0-9]+)*", n) and len(n) <= 70,
        "set a dedicated private gf3-release package",
    )
    return n


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *unused):
        raise ValueError("unexpected API redirect")


class GitHub:
    def __init__(self):
        self.open = urllib.request.build_opener(NoRedirect()).open

    def __call__(self, path):
        need(
            path.startswith("/")
            and not path.startswith("//")
            and not any(c in path for c in "\r\n#"),
            "bad API path",
        )
        req = urllib.request.Request(
            "https://api.github.com" + path,
            headers={
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "GF3-release-publisher/1",
            },
        )
        if token := os.getenv("GH_TOKEN"):
            req.add_header("Authorization", "Bearer " + token)
        with self.open(req, timeout=25) as r:
            data = r.read(8 * 1024 * 1024 + 1)
        need(len(data) <= 8 * 1024 * 1024, "oversized API response")
        return jload(data)


def same_repo(r):
    return type(r) is dict and r.get("id") == RID and r.get("full_name") == REPO


def check_jobs(data, c):
    rows = data["jobs"]
    need(
        type(rows) is list and data["total_count"] == len(rows) == len(JOBS) + 1,
        "incomplete job set",
    )
    names = set()
    ids = set()
    for r in rows:
        name = r["name"]
        need(name not in names and number(r["id"]) and r["id"] not in ids, "duplicate job")
        names.add(name)
        ids.add(r["id"])
        need(
            r["run_id"] == c["run_id"]
            and r["run_attempt"] == c["run_attempt"]
            and r["head_sha"] == c["head_sha"]
            and r["status"] == "completed",
            "job identity/status mismatch",
        )
        if name == "diagnostic":
            need(r["conclusion"] == "skipped", "unexpected diagnostic job")
            continue
        need(
            name in JOBS
            and r["conclusion"] == "success"
            and r["runner_group_name"] == "GitHub Actions"
            and r["labels"] == ["ubuntu-24.04"],
            "missing passing hosted job",
        )
    need(names == JOBS | {"diagnostic"}, "unexpected job inventory")


def validate_ci(api, sha, rid, attempt):
    need(hex40(sha) and number(rid) and number(attempt), "invalid candidate identity")

    def get(p):
        return api("/repos/" + REPO + p)

    repo = get("")
    need(
        same_repo(repo) and repo["default_branch"] == "master" and repo["visibility"] == "public",
        "source identity or attestation visibility changed",
    )
    b = get("/branches/PROD2")
    sc = b["protection"]["required_status_checks"]
    checks = sc["checks"]
    need(
        b["name"] == "PROD2"
        and b["protected"] is True
        and b["protection"]["enabled"] is True
        and b["commit"]["sha"] == sha
        and sc["enforcement_level"] == "everyone"
        and CHECKS <= {r["context"] for r in checks if r["app_id"] == 15368},
        "not current protected PROD2 with enrolled required checks",
    )
    w = get(f"/actions/workflows/{WID}")
    need(
        w["id"] == WID and w["name"] == "CI" and w["path"] == CI and w["state"] == "active",
        "unrecognized CI workflow",
    )
    index = get(f"/actions/workflows/{WID}/runs?branch=PROD2&event=push&head_sha={sha}&per_page=2")
    need(
        index["total_count"] == 1 and [r["id"] for r in index["workflow_runs"]] == [rid],
        "ambiguous canonical CI run",
    )

    def validate(r):
        need(
            same_repo(r["repository"])
            and same_repo(r["head_repository"])
            and all(
                r[k] == v
                for k, v in {
                    "id": rid,
                    "run_attempt": attempt,
                    "workflow_id": WID,
                    "path": CI,
                    "event": "push",
                    "head_branch": "PROD2",
                    "head_sha": sha,
                    "status": "completed",
                    "conclusion": "success",
                }.items()
            ),
            "not latest successful exact canonical push CI attempt",
        )

    validate(get(f"/actions/runs/{rid}"))
    validate(get(f"/actions/runs/{rid}/attempts/{attempt}"))
    file = get(f"/contents/{CI}?ref={sha}")
    need(
        file["type"] == "file" and file["path"] == CI and file["sha"] == BLOB,
        "CI source changed; review and enroll a new policy",
    )
    c = {
        "workflow_id": WID,
        "path": CI,
        "blob_sha": BLOB,
        "run_id": rid,
        "run_attempt": attempt,
        "event": "push",
        "head_sha": sha,
    }
    check_jobs(get(f"/actions/runs/{rid}/attempts/{attempt}/jobs?per_page=100"), c)
    g = get(f"/git/commits/{sha}")
    tree = g["tree"]["sha"]
    before = g["parents"][0]["sha"]
    need(
        g["sha"] == sha and hex40(tree) and hex40(before),
        "cannot establish candidate tree/first parent",
    )
    tree_data = get("/git/trees/" + tree + "?recursive=1")
    controls(tree_data, tree, sha)
    inventory = ci_inventory(tree_data, CI_INVENTORY)
    return {
        "ci_paths": inventory,
        "source": {
            "repository": REPO,
            "repository_id": RID,
            "ref": "refs/heads/PROD2",
            "sha": sha,
            "tree": tree,
        },
        "ci": c,
        "first_parent": before,
    }


def context(api, env, event):
    need(
        env["GITHUB_REPOSITORY"] == REPO
        and env["GITHUB_REPOSITORY_ID"] == str(RID)
        and env["GITHUB_EVENT_NAME"] == "workflow_run"
        and env["GITHUB_REF"] == "refs/heads/master"
        and event["action"] == "completed"
        and same_repo(event["repository"]),
        "not a trusted default-branch workflow_run",
    )
    master = env["GITHUB_SHA"]
    need(
        hex40(master)
        and master == env["GITHUB_WORKFLOW_SHA"]
        and hex40(env["ENROLLED_POLICY_TREE"])
        and env["MEASURED_POLICY_TREE"] == env["ENROLLED_POLICY_TREE"]
        and env["GITHUB_WORKFLOW_REF"] == REPO + "/" + WF + "@refs/heads/master",
        "publisher commit/workflow not enrolled",
    )
    b = api("/repos/" + REPO + "/branches/master")
    need(
        b["name"] == "master" and b["protected"] is True and b["commit"]["sha"] == master,
        "publisher ref unprotected or advanced",
    )
    e = event["workflow_run"]
    need(
        same_repo(e["repository"])
        and same_repo(e["head_repository"])
        and e["workflow_id"] == WID
        and e["status"] == "completed"
        and e["conclusion"] == "success"
        and e["event"] == "push"
        and e["head_branch"] == "PROD2",
        "not a qualifying source event",
    )
    p = validate_ci(api, e["head_sha"], e["id"], e["run_attempt"])
    p["publisher"] = {
        "workflow": WF,
        "sha": master,
        "run_id": natural(env["GITHUB_RUN_ID"]),
        "run_attempt": natural(env["GITHUB_RUN_ATTEMPT"]),
    }
    p["gate"] = {
        "id": GATE_ID,
        "version": 1,
        "result": "passed",
        "policy_revision": env["MEASURED_POLICY_TREE"],
        "critical": CRITICAL,
    }
    return p


def ensure_private(api, n, enrolled_id):
    n = package(n)
    p = api("/users/OlehProtsun/packages/container/" + n)
    need(
        number(enrolled_id)
        and p.get("id") == enrolled_id
        and p["name"] == n
        and p["package_type"] == "container"
        and p["visibility"] == "private"
        and p["owner"]["login"] == "OlehProtsun"
        and same_repo(p["repository"]),
        "existing GHCR package is not private and bound to this repo",
    )
    return "ghcr.io/olehprotsun/" + n


def encrypted_artifact(api, aid, p):
    need(number(aid), "invalid exact encrypted artifact ID")
    r = api(f"/repos/{REPO}/actions/artifacts/{aid}")
    w = r["workflow_run"]
    pub = p["publisher"]
    need(
        r["id"] == aid
        and r["expired"] is False
        and number(r["size_in_bytes"])
        and r["size_in_bytes"] <= 5 << 30
        and r["name"] == f"encrypted-gf3-{pub['run_id']}-{pub['run_attempt']}"
        and w["id"] == pub["run_id"]
        and w["repository_id"] == RID
        and w["head_repository_id"] == RID
        and w["head_sha"] == pub["sha"]
        and w["head_branch"] == "master",
        "encrypted artifact not issued by this exact publisher run/attempt",
    )


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def image_row(archive, sha, name):
    capture = {}
    r = inspect_archive(archive, sha, metadata_out=capture)
    cfg = jload(capture["installed-oci-config.json"])
    man = jload(capture["installed-oci-manifest.json"])
    need(
        man["mediaType"] == MANIFEST
        and 0 < r["verified_unpacked_bytes"] <= 12 << 30
        and len(cfg["rootfs"]["diff_ids"]) <= 256,
        "unsupported runtime OCI",
    )
    return {
        "name": name,
        "platform": "linux/amd64",
        "manifest_digest": r["platform_digest"],
        "config_digest": r["config_digest"],
        "unpacked_bytes": r["verified_unpacked_bytes"],
        "rootfs_sha256": digest(
            json.dumps(cfg["rootfs"]["diff_ids"], separators=(",", ":"), ensure_ascii=True).encode(
                "ascii"
            )
        ),
    }


def fence_digest(raw, expected):
    need("sha256:" + digest(raw) == expected, "registry changed the OCI platform manifest bytes")


@contextlib.contextmanager
def measured_layout(archive, manifest):
    """Materialize just the checked platform descriptors. Never general-tar-extract into a privileged runner."""
    with (
        tempfile.TemporaryDirectory(prefix="gfctl-layout-") as name,
        tarfile.open(archive, mode="r:") as tar,
    ):
        dst = Path(name)
        blobs = dst / "blobs" / "sha256"
        blobs.mkdir(parents=True)
        files = {}
        for entry in tar:
            k = entry.name.removeprefix("./").rstrip("/")
            if k.startswith("blobs/sha256/") and not entry.isdir():
                need(
                    re.fullmatch("blobs/sha256/[0-9a-f]{64}", k)
                    and type(entry.size) is int
                    and entry.type in (tarfile.REGTYPE, tarfile.AREGTYPE)
                    and not entry.sparse
                    and k not in files,
                    "unsafe OCI blob in transfer",
                )
                files[k] = entry
            need(len(files) <= 8192, "excessive blob count")

        def materialize(d, n=None):
            need(
                re.fullmatch("sha256:[0-9a-f]{64}", d) and ("blobs/sha256/" + d[7:]) in files,
                "invalid staged descriptor",
            )
            q = files["blobs/sha256/" + d[7:]]
            limit = (16 << 20) if n is None else n
            need(
                0 <= q.size <= limit <= 5 << 30 and (n is None or q.size == n),
                "oversized staged descriptor",
            )
            dest = blobs / d[7:]
            h = hashlib.sha256()
            if dest.exists():
                return dest
            with tar.extractfile(q) as f, dest.open("xb") as o:
                for block in iter(lambda: f.read(1 << 20), b""):
                    h.update(block)
                    o.write(block)
            need(h.hexdigest() == d[7:], "OCI content changed after qualification")
            return dest

        m = materialize(manifest)
        doc = jload(m.read_bytes())
        need(
            doc["mediaType"] == MANIFEST
            and doc["schemaVersion"] == 2
            and 0 < len(doc["layers"]) <= 256,
            "invalid platform image assignment",
        )
        for item in [doc["config"], *doc["layers"]]:
            materialize(item["digest"], item["size"])
        (dst / "oci-layout").write_text('{"imageLayoutVersion":"1.0.0"}')
        (dst / "index.json").write_text(
            json.dumps(
                {
                    "schemaVersion": 2,
                    "manifests": [
                        {
                            "mediaType": MANIFEST,
                            "digest": manifest,
                            "size": m.stat().st_size,
                            "annotations": {"org.opencontainers.image.ref.name": "qualified"},
                        }
                    ],
                }
            )
        )
        yield "oci:" + str(dst) + ":qualified"


def registry(mode, archive, pred, auth):
    o = pred["oci"]
    name = o["name"]
    d = o["manifest_digest"]
    sha = pred["source"]["sha"]
    version = f"sha-{sha}-run-{pred['ci']['run_id']}-a{pred['ci']['run_attempt']}"
    pointer = "sha-" + sha

    def inspect(ref):
        return subprocess.run(
            ["skopeo", "inspect", "--raw", "--authfile", str(auth), "docker://" + name + ref],
            capture_output=True,
            timeout=90,
            check=False,
        )

    def seen(ref):
        s = inspect(ref)
        if s.returncode == 0:
            return "sha256:" + digest(s.stdout)
        need(
            b"manifest unknown" in s.stderr.lower() or b"manifest_unknown" in s.stderr.lower(),
            "cannot distinguish absent tag from registry denial",
        )
        return None

    def require(ref):
        need(seen(ref) == d, "registry did not return the exact signed platform manifest")

    def copy(source, target):
        subprocess.run(
            [
                "skopeo",
                "copy",
                "--preserve-digests",
                "--authfile",
                str(auth),
                source,
                "docker://" + name + target,
            ],
            check=True,
            timeout=1000,
        )
        require(target)

    # Immutable attempt archive. Later attempts may move only the untrusted sha-<SHA> discovery pointer.
    v = seen(":" + version)
    need(v in (None, d), "same CI attempt already has a different archive; never overwrite it")
    if mode == "stage":
        with measured_layout(archive, d) as source:
            copy(source, "@" + d)
    else:
        require("@" + d)
        src = "docker://" + name + "@" + d
        if v is None:
            copy(src, ":" + version)
        if seen(":" + pointer) != d:
            copy(src, ":" + pointer)


def main():
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument(
        "mode", choices=["preflight", "archive-input", "prepare", "stage", "discover", "observe-ci"]
    )
    a.add_argument("--archive", type=Path)
    a.add_argument("--predicate", type=Path)
    a.add_argument("--auth", type=Path)
    a.add_argument("--source")
    a.add_argument("--run", type=int)
    a.add_argument("--attempt", type=int)
    args = a.parse_args()
    api = GitHub()
    if args.mode == "observe-ci":
        print(json.dumps(validate_ci(api, args.source, args.run, args.attempt), sort_keys=True))
        return
    env = os.environ
    e = jload(Path(env["GITHUB_EVENT_PATH"]).read_bytes())
    p = context(api, env, e)
    name = ensure_private(api, env["RELEASE_PACKAGE"], natural(env["RELEASE_PACKAGE_ID"]))
    if args.mode == "archive-input":
        encrypted_artifact(api, natural(env["QUALIFIED_ARTIFACT_ID"]), p)
        return
    if args.mode == "preflight":
        with open(env["GITHUB_OUTPUT"], "a", encoding="ascii") as f:
            f.write(f"sha={p['source']['sha']}\nbaseline={BASELINE}\ntree={p['source']['tree']}\n")
        return
    p.pop("first_parent")
    count = natural(env["QUALIFIED_EF_COUNT"])
    ef_hash = env["QUALIFIED_EF_SHA256"]
    history_hash = env["QUALIFIED_EF_HISTORY"]
    need(
        count <= 4096 and all(re.fullmatch(r"[0-9a-f]{64}", v) for v in (ef_hash, history_hash)),
        "missing compiled EF observations",
    )
    p = {
        "schema": 1,
        **p,
        "ef": {
            "format": "gfctl-ef/v1",
            "provider": "Microsoft.EntityFrameworkCore.Sqlite",
            "catalog_sha256": ef_hash,
            "history_sha256": history_hash,
            "migration_count": count,
        },
    }
    if args.mode == "prepare":
        p["oci"] = image_row(args.archive, p["source"]["sha"], name)
        need(
            p["oci"]["manifest_digest"] == env["TESTED_MANIFEST"]
            and p["oci"]["config_digest"] == env["TESTED_CONFIG"],
            "qualified bytes differ from decrypted archive",
        )
        with args.predicate.open("x") as out:
            json.dump(p, out, sort_keys=True, separators=(",", ":"))
        with open(env["GITHUB_OUTPUT"], "a", encoding="ascii") as f:
            f.write(f"digest={p['oci']['manifest_digest']}\nname={name}\n")
    else:
        saved = jload(args.predicate.read_bytes())
        need(
            ({k: v for k, v in saved.items() if k != "oci"} == p)
            and saved["oci"]["name"] == name
            and saved["oci"]["manifest_digest"] == env["TESTED_MANIFEST"],
            "predicate no longer current",
        )
        registry(args.mode, args.archive, saved, args.auth)


if __name__ == "__main__":
    try:
        main()
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        subprocess.SubprocessError,
    ) as err:
        sys.exit(f"Publisher refused: {err}")
