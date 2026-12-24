"""One fixed owner-hosted LAB identity shared by artifact prep and native runner."""
import os
import stat
from pathlib import Path

HOSTED_REPO="OlehProtsun/GF3"
HOSTED_REF="refs/heads/codex/gf3-v20-lab-existing-v1-data-1222"
OWNER_REF="refs/heads/codex/gf3-v20-lab-managed-qualification-1223"
RESCUE_REF="refs/heads/codex/gf3-v20-lab-rescue-only-1224"
HOSTED_TEMP=Path("/home/runner/work/_temp")


def require_hosted(*, owner_inputs=False):
    refs=(HOSTED_REF,OWNER_REF,RESCUE_REF) if owner_inputs else (HOSTED_REF,)
    if not (os.geteuid()!=0 and os.environ.get("GITHUB_ACTIONS")=="true" and
            os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and os.environ.get("GITHUB_REPOSITORY")==HOSTED_REPO and
            os.environ.get("GITHUB_REF") in refs and os.environ.get("RUNNER_TEMP")==str(HOSTED_TEMP) and
            not Path("/opt/gf").exists() and Path("/dev/kvm").exists() and stat.S_ISCHR(Path("/dev/kvm").lstat().st_mode)):
        raise ValueError("requires-real-owner-hosted-lab-kvm")
    return HOSTED_TEMP


def require_owner_hosted():
    if os.environ.get("GITHUB_REF") not in (OWNER_REF,RESCUE_REF):
        raise ValueError("requires-separate-managed-lab-branch")
    return require_hosted(owner_inputs=True)


def require_rescue_lane(rescue_only,owner,physical):
    if not (rescue_only==(os.environ.get('GITHUB_REF')==RESCUE_REF) and (not rescue_only or owner and physical)):
        raise ValueError('requires-explicit-separated-rescue-component-lane')
