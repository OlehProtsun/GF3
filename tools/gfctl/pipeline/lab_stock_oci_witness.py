"""Verify an exported stock GF3 snapshot against an externally chosen GitHub Actions identity.
This utility is read-only. Digests confirm specific contents, not release authority, signing or deploy approval.
"""
import argparse
import contextlib
import hashlib
import json
from pathlib import Path
import re
import tarfile

from inspect_oci import inspect_archive

ASP_MANIFEST = "4244b023f263ba06f5bc03c57a18c7706b23113bd897ede5110ec30b3049625f"
ASP_CONFIG = "89d16b372a53ba3e5479514a8b6a62b9e0714ae889e320d4724ebf149e885f36"
TARGETS = {"app/wwwroot/version.json", "app/wwwroot/index.html", "app/WebApi.dll"}


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_exact(z, desc):
    key = desc["digest"]
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", key), "invalid reference")
    obj = z.getmember("blobs/sha256/" + key[7:])
    require(obj.isfile() and obj.size == desc["size"] and 0 < obj.size < 16 << 20, "bad metadata")
    with contextlib.closing(z.extractfile(obj)) as f:
        raw = f.read()
    require("sha256:" + hashlib.sha256(raw).hexdigest() == key, "metadata digest mismatch")
    return json.loads(raw)


def witness(output, github, source, tree, workflow_sha, run_id, attempt, base_manifest, base_cfg):
    require(all(re.fullmatch(r"[a-f0-9]{40}", x) for x in (source, tree, workflow_sha))
            and run_id.isdigit() and attempt.isdigit(), "missing immutable GitHub identities")
    require(github.get("workflow_sha") == workflow_sha and github.get("product_sha") == source
            and github.get("product_tree") == tree and github.get("run_id") == run_id
            and github.get("attempt") == attempt and github.get("registry_publication") is False
            and github.get("release_eligible") is False, "artifact receipt has incorrect builder identity/scope")
    require(output.stat().st_size == github.get("archive_bytes") and 10 << 20 < output.stat().st_size < 650 << 20
            and sha(output) == github.get("archive_sha256"), "incorrect archive bytes")
    inspect = inspect_archive(output, source)
    require(inspect == github.get("output"), "independent OCI stream verification disagrees with producer")
    require(sha(base_manifest) == ASP_MANIFEST and sha(base_cfg) == ASP_CONFIG
            and github["selected_official_inputs"]["ASPNET"] == "mcr.microsoft.com/dotnet/aspnet@sha256:" + ASP_MANIFEST,
            "wrong approved ASP.NET base blobs")
    asp = json.loads(base_manifest.read_bytes())
    require(asp["config"]["digest"] == "sha256:" + ASP_CONFIG
            and base_cfg.stat().st_size == asp["config"]["size"], "base config not addressed by base manifest")
    prefix = json.loads(base_cfg.read_bytes())["rootfs"]["diff_ids"]
    require(len(prefix) == len(asp["layers"]) == 6, "unrecognized base runtime")
    with tarfile.open(output, mode="r:") as z:
        with contextlib.closing(z.extractfile("index.json")) as f:
            require(hashlib.sha256(f.read()).hexdigest() == github["index_json_sha256"], "raw index mismatch")
        md = inspect["platform_digest"]
        item = z.getmember("blobs/sha256/" + md[7:])
        manifest = read_exact(z, {"digest": md, "size": item.size})
        config = read_exact(z, manifest["config"])
        require(config["rootfs"]["diff_ids"][:6] == prefix and len(manifest["layers"]) > 6, "wrong underlying ASP.NET root filesystem")
        require(config["config"].get("Entrypoint") == ["dotnet", "WebApi.dll"] and config["config"]["User"] == "app",
                "wrong process configuration")
        # Work only on already verified ordered members; no filesystem extraction. Track directory
        # white-outs so an inherited or deleted target cannot count as a current file.
        files = {}
        for layer in manifest["layers"][6:]:
            name = "blobs/sha256/" + layer["digest"][7:]
            new = {}
            gone = set()
            with contextlib.closing(z.extractfile(name)) as fp, tarfile.open(fileobj=fp, mode="r|*") as inner:
                for member in inner:
                    path = member.name.removeprefix("./").rstrip("/")
                    parent, _, base = path.rpartition("/")
                    if base.startswith(".wh."):
                        killed = parent if base == ".wh..wh..opq" else (parent + "/" if parent else "") + base[4:]
                        gone.update(t for t in TARGETS if not killed or t == killed or t.startswith(killed + "/"))
                    if path not in TARGETS:
                        continue
                    require(path not in new and member.isfile() and 0 < member.size <= 16 << 20, "ambiguous or invalid on-disk application field")
                    with contextlib.closing(inner.extractfile(member)) as file:
                        b = file.read()
                    new[path] = json.loads(b) if path.endswith("version.json") else {"bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()}
            for deleted in gone:
                files.pop(deleted, None)
            files.update(new)
    require(set(files) == TARGETS and files["app/wwwroot/version.json"]["buildId"] == f"gh-lab-{run_id}-{attempt}-{source}",
            "missing stock publish output or different build")
    return dict(schema=1, scope="independent GitHub-hosted export byte witness; no installed runtime, signature or release approval",
                source_sha=source, source_tree=tree, workflow_sha=workflow_sha, run_id=run_id, attempt=attempt,
                sha256=sha(output), bytes=output.stat().st_size, platform_digest=inspect["platform_digest"],
                config_digest=inspect["config_digest"], layers=inspect["layers"], original_official_aspnet_layer_diff_prefix=len(prefix),
                independently_verified_contents=files, independently_verified_unpacked_bytes=inspect["verified_unpacked_bytes"],
                producer_passed=True, clean_runtime_import="PENDING separate VM")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for x in ("archive", "receipt", "base_manifest", "base_cfg"):
        p.add_argument(x, type=Path)
    for x in ("source", "tree", "workflow", "run", "attempt"):
        p.add_argument("--" + x, required=True)
    a = p.parse_args()
    print(json.dumps(witness(a.archive, json.loads(a.receipt.read_bytes()), a.source, a.tree,
                             a.workflow, a.run, a.attempt, a.base_manifest, a.base_cfg), sort_keys=True))
