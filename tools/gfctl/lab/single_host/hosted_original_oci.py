"""Prepare the exact synthetic archives from an unpublished mirror or a verified cache."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from hosted_scope import HOSTED_REPO, HOSTED_TEMP, OWNER_REF, RESCUE_REF, require_owner_hosted
from prepare import need

ORIGINALS = {int(key): tuple(pin) for key, pin in
             json.loads(Path(__file__).with_name("hosted-fixture-archives.json").read_bytes()).items()}
MIRROR = f"repos/{HOSTED_REPO}/releases/495276429"
MIRROR_TARGET = "7c821472cf701d36727e6ba4287c6a665e3c0c14"
STAGED = "r4-pinned-original-oci"


def exact_source(path, size, digest):
    need(path.is_file() and not path.is_symlink() and path.stat().st_size == size, "wrong-original-archive-size")
    with path.open("rb") as stream:
        need(hashlib.file_digest(stream, "sha256").hexdigest() == digest, "wrong-original-archive-digest")


def copy_original(artifact, size, digest, destination):
    root = require_owner_hosted()
    need(ORIGINALS.get(artifact) == (size, digest), "not-a-restored-original-archive")
    source = root / STAGED / f"artifact-{artifact}.zip"
    need(source.is_file() and not source.is_symlink(), "invalid-original-archive-source")
    with source.open("rb") as stream, destination.open("xb") as target:
        shutil.copyfileobj(stream, target, 1 << 20)
    exact_source(destination, size, digest)


def gh_api(root, path, *, destination=None):
    gh = shutil.which("gh")
    need(gh in ("/usr/bin/gh", "/usr/local/bin/gh", "/opt/gh/bin/gh") and os.environ.get("GH_TOKEN"),
         "no-GitHub-qualification-input")
    env = {"PATH": "/usr/bin:/bin", "HOME": str(root), "GH_TOKEN": os.environ["GH_TOKEN"],
           "GH_HOST": "github.com", "GH_PROMPT_DISABLED": "1", "LC_ALL": "C"}
    command = [gh, "api", path]
    if destination is None:
        return json.loads(subprocess.check_output(command, env=env, stdin=subprocess.DEVNULL, timeout=45))
    with destination.open("xb") as stream:
        subprocess.run([*command, "-H", "Accept: application/octet-stream"], env=env, stdin=subprocess.DEVNULL,
                       stdout=stream, timeout=750, check=True)


def prepare():
    need(os.geteuid() != 0 and os.environ.get("GITHUB_ACTIONS") == "true" and
         os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted" and os.environ.get("GITHUB_REPOSITORY") == HOSTED_REPO and
         os.environ.get("GITHUB_REF") in (OWNER_REF,RESCUE_REF) and os.environ.get("RUNNER_TEMP") == str(HOSTED_TEMP)
         and not Path("/opt/gf").exists(), "requires-isolated-hosted-fixture-preparation")
    destination = HOSTED_TEMP / STAGED
    names = {f"artifact-{key}.zip": pin for key, pin in ORIGINALS.items()}
    if not destination.exists():
        release = gh_api(HOSTED_TEMP, MIRROR)
        need(release["draft"] is True and release["published_at"] is None and release["target_commitish"] == MIRROR_TARGET,
             "wrong-unpublished-LAB-mirror")
        assets = release["assets"]
        destination.mkdir(mode=0o700)
        for name, (size, digest) in names.items():
            matching = [item["id"] for item in assets if item["name"] == name and item["state"] == "uploaded"
                        and item["size"] == size and item["digest"] == "sha256:" + digest]
            need(len(matching) == 1 and type(matching[0]) is int, "exact-mirror-asset-unavailable")
            gh_api(HOSTED_TEMP, f"repos/{HOSTED_REPO}/releases/assets/{matching[0]}", destination=destination / name)
    verify(destination)


def verify(destination):
    names = {f"artifact-{key}.zip": pin for key, pin in ORIGINALS.items()}
    need(destination.is_dir() and not destination.is_symlink() and {p.name for p in destination.iterdir()} == set(names),
         "unexpected-cached-LAB-archive-inventory")
    for name, (size, digest) in names.items():
        exact_source(destination / name, size, digest)


def stage():
    verify(require_owner_hosted() / STAGED)


if __name__ == "__main__":
    if sys.argv[1:] == ["prepare"]:
        prepare()
    else:
        need(not sys.argv[1:], "unexpected-fixture-command")
        stage()
