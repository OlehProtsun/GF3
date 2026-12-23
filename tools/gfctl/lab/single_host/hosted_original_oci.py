"""Transfer two byte-identical historical LAB archives to a fresh hosted runner."""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

from hosted_scope import HOSTED_REPO, require_owner_hosted
from prepare import need

ORIGINALS = {
    17447070793: (310364744, "02804ec3fee9eeecd1b5ec2fd2b7cef2ba028e2a0eea9995174ec26c59b48bc8"),
    17451911723: (310364148, "34660b468e50e9dbdb2737490e1846e69a8ee55dd5accda5b6442d3c6dc6382d"),
}
RESTORED = (
    17710217129, 620729194, "4a11ecad6f017d432080f146d4152b92746738ca3a4bd85b0a559a3357fa79bb",
    51446685198, "9e70318c5ae042b707f6edc57d8852209b8be34f", 1,
)
BRANCH = "codex/gf3-v20-oci-restoration-1223"
STAGED = "r4-pinned-original-oci"


def exact_source(path, size, digest):
    need(path.is_file() and not path.is_symlink() and path.stat().st_size == size, "wrong-original-archive-size")
    with path.open("rb") as stream:
        need(hashlib.file_digest(stream, "sha256").hexdigest() == digest, "wrong-original-archive-digest")


def copy_original(artifact, size, digest, destination):
    root = require_owner_hosted()
    need(ORIGINALS.get(artifact) == (size, digest), "not-a-restored-original-archive")
    source = root / STAGED / f"artifact-{artifact}.zip"
    exact_source(source, size, digest)
    with source.open("rb") as stream, destination.open("xb") as target:
        shutil.copyfileobj(stream, target, 1 << 20)
    exact_source(destination, size, digest)


def stage():
    root = require_owner_hosted()
    artifact, size, digest, run, head, attempt = RESTORED
    gh = shutil.which("gh")
    need(gh in ("/usr/bin/gh", "/usr/local/bin/gh", "/opt/gh/bin/gh") and os.environ.get("GH_TOKEN"),
         "no-readonly-GitHub-qualification-input")
    env = {"PATH": "/usr/bin:/bin", "HOME": str(root), "GH_TOKEN": os.environ["GH_TOKEN"],
           "GH_HOST": "github.com", "GH_PROMPT_DISABLED": "1", "LC_ALL": "C"}
    api = f"repos/{HOSTED_REPO}/actions/artifacts/{artifact}"
    meta = json.loads(subprocess.check_output([gh, "api", api], env=env, stdin=subprocess.DEVNULL, timeout=45))
    origin = meta["workflow_run"]
    need(meta["id"] == artifact and meta["name"] == f"r4-restored-original-oci-{run}-{attempt}" and
         meta["size_in_bytes"] == size and meta["digest"] == "sha256:" + digest and meta["expired"] is False and
         origin["id"] == run and origin["head_sha"] == head and origin["head_branch"] == BRANCH and
         origin["repository_id"] == origin["head_repository_id"] == 1086715477, "unexpected-OCI-transport-provenance")
    with tempfile.TemporaryDirectory(prefix="r4-oci-recovery-", dir=root) as temporary:
        bundle = Path(temporary) / "transport.zip"
        with bundle.open("xb") as stream:
            subprocess.run([gh, "api", api + "/zip"], env=env, stdin=subprocess.DEVNULL, stdout=stream,
                           timeout=1200, check=True)
        exact_source(bundle, size, digest)
        dest = root / STAGED
        dest.mkdir(mode=0o700)
        with zipfile.ZipFile(bundle) as archive:
            names = {f"artifact-{i}.zip": pin for i, pin in ORIGINALS.items()}
            need(len(archive.infolist()) == len(names) and set(archive.namelist()) == set(names),
                 "unexpected-OCI-transport-members")
            for name, (original_size, original_digest) in names.items():
                need(archive.getinfo(name).file_size == original_size, "unexpected-OCI-transport-member-size")
                with archive.open(name) as stream, (dest / name).open("xb") as target:
                    shutil.copyfileobj(stream, target, 1 << 20)
                exact_source(dest / name, original_size, original_digest)


if __name__ == "__main__":
    stage()
