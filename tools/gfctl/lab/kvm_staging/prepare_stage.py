"""Manual only: pinned offline native private-stage lane. Does not create or trigger a workflow."""
from __future__ import annotations

import os
from pathlib import Path
import stat
import subprocess
import sys

H=Path(__file__).resolve().parent
# -I omits the script directory; admit only siblings from this fixed checkout.
sys.path.insert(0,str(H))
import wire as w

LAB=H.parent
REPO=H.parents[3]


def main(*,inactive=False):
    if not (w.admissible(os.environ,inactive=inactive) and os.geteuid()>0 and not Path("/opt/gf").exists()
            and Path(os.environ["GITHUB_WORKSPACE"])==REPO and stat.S_ISCHR(Path("/dev/kvm").stat().st_mode)):
        raise SystemExit("strict disposable hosted KVM lane required")
    # Refuse any changes to the previously reviewed fixture carrier/roles, even if a lab branch moved.
    for name,pin in w.SOURCE_FILES.items():
        p=LAB/name
        if p.is_symlink() or w.pin(p.read_bytes())!=pin:
            raise SystemExit("fixed native lab dependency changed")
    candidate=REPO/"candidate"
    if candidate.is_symlink() or subprocess.check_output(["git","-C",str(candidate),"rev-parse","HEAD"],text=True).strip()!=w.CANDIDATE:
        raise SystemExit("exact private product checkpoint unavailable; no fallback or experiment")
    if subprocess.check_output(["git","-C",str(candidate),"status","--porcelain","--untracked-files=all"]):
        raise SystemExit("candidate checkout differs from the reviewed Git object")
    wheel=Path(w.RUNNER)/"gfctl-2.0.0-py3-none-any.whl"
    if wheel.is_symlink() or not wheel.is_file() or w.pin(wheel.read_bytes())!=w.WHEEL:
        raise SystemExit("exact independently prepared wheel required")
    if not (Path(w.RUNNER)/"gfctl-dr-stock-inputs"/"a-seed").is_dir():
        raise SystemExit("run the pinned stock input collector only during the approved native lab run")
    raw=(LAB/"kvm_disk_loss"/"prepare.sh").read_bytes()
    subprocess.run(["/bin/bash","-s"],cwd=REPO,input=w.prelude(raw,inactive=inactive),check=True)
    subprocess.run([sys.executable,"-IBu",str(H/"native_stage.py"),*(["--inactive-readiness"] if inactive else [])],cwd=REPO,check=True)


if __name__=="__main__":
    main(inactive=w.inactive_flag(sys.argv[1:]))
