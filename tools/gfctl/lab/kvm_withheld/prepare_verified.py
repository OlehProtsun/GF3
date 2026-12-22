"""Reuse the unchanged, pinned media-preparation portion of the existing hosted Ubuntu KVM job."""
from hashlib import sha256
from pathlib import Path
import os
import subprocess
import sys
H=Path(__file__).resolve().parent
REPO=H.parents[3]
PATH='tools/gfctl/lab/kvm_disk_loss/prepare.sh'
PIN='6df168635fcba579cdd58ebb8e192eeb49d47bcb020cb9cddcdaee65ff1fca45'
END=b'python3 -IBu "$H/controller.py"\n'

def prelude(raw):
    if sha256(raw).hexdigest()!=PIN or raw.count(END)!=1 or not raw.endswith(END):
        raise ValueError('review the shared preparation before changing the pinned negative lane')
    # All normal prerequisites, input digests, mount/guest admission and wheel checks remain intact. Do not boot
    # the separate ordinary planned-move driver in this lane; the negative driver boots its own three fresh VMs.
    return raw[:-len(END)]

if __name__=='__main__':
    if not (os.environ.get('GITHUB_ACTIONS')=='true' and os.environ.get('GITHUB_REPOSITORY')=='OlehProtsun/GF3'
            and os.environ.get('GITHUB_REF')=='refs/heads/codex/gf3-r4-lab-1221-a7' and
            os.environ.get('RUNNER_ENVIRONMENT')=='github-hosted' and os.environ.get('GF3_PLANNED_MOVE')=='1'
            and os.environ.get('RUNNER_TEMP')=='/home/runner/work/_temp' and os.geteuid()!=0 and not Path('/opt/gf').exists()):
        raise SystemExit('disposable hosted runner required')
    raw=subprocess.check_output(['git','-C',str(REPO),'show','HEAD:'+PATH])
    subprocess.run(['/bin/bash','-s'],input=prelude(raw),check=True,cwd=REPO)
    result=subprocess.run([sys.executable,'-IBu',str(H/'withheld.py')],cwd=REPO)
    raise SystemExit(result.returncode)
