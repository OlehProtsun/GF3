"""One fixed owner-hosted LAB identity shared by artifact prep and native runner."""
import os
import stat
from pathlib import Path

HOSTED_REPO="OlehProtsun/GF3"
HOSTED_REF="refs/heads/codex/gf3-v20-lab-existing-v1-data-1222"
HOSTED_TEMP=Path("/home/runner/work/_temp")


def require_hosted():
    if not (os.geteuid()!=0 and os.environ.get("GITHUB_ACTIONS")=="true" and
            os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and os.environ.get("GITHUB_REPOSITORY")==HOSTED_REPO and
            os.environ.get("GITHUB_REF")==HOSTED_REF and os.environ.get("RUNNER_TEMP")==str(HOSTED_TEMP) and
            not Path("/opt/gf").exists() and Path("/dev/kvm").exists() and stat.S_ISCHR(Path("/dev/kvm").lstat().st_mode)):
        raise ValueError("requires-real-owner-hosted-lab-kvm")
    return HOSTED_TEMP
