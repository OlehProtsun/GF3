#!/usr/bin/env bash
# No private provider, no third-party marketplace code, no access tokens. Fetch only officially authenticated dependencies before network isolation.
set -euo pipefail
test "${GITHUB_ACTIONS:-}" = true && test "${GITHUB_REPOSITORY:-}" = OlehProtsun/GF3
test "${GITHUB_REF:-}" = refs/heads/codex/gf3-r4-lab-offsite-sftp && test "${RUNNER_ENVIRONMENT:-}" = github-hosted
test "$(id -u)" != 0 && test "$(uname -m)" = x86_64
. /etc/os-release
test "$ID:$VERSION_ID" = ubuntu:26.04
test ! -e /opt/gf && test "$GITHUB_WORKSPACE" = /home/runner/work/GF3/GF3
T="$RUNNER_TEMP/gfctl-box-synthetic-inputs";mkdir -m 700 "$T";cd "$T"
sudo apt-get -q update
# Use the exact resolute security package from Ubuntu's signed APT repository, not a mutable binary URL.
v='1.60.1+dfsg-4ubuntu3.2'
apt-get -q download "rclone=$v"
shopt -s nullglob;packages=("$T"/rclone_*.deb)
test "${#packages[@]}" = 1;p="${packages[0]}"
test "$(dpkg-deb -f "$p" Package)" = rclone && test "$(dpkg-deb -f "$p" Version)" = "$v"
apt-cache show "rclone=$v" > "$T/ubuntu-metadata"
python3 -IB - "$T/ubuntu-metadata" "$p" "$v" <<'PY'
from pathlib import Path
import hashlib,sys
m,p,version=sys.argv[1:];sha=hashlib.sha256(Path(p).read_bytes()).hexdigest()
rows=[dict(line.split(': ',1) for line in block.splitlines() if ': ' in line and not line.startswith(' ')) for block in Path(m).read_text().split('\n\n')]
assert any(d.get('Package')=='rclone' and d.get('Version')==version and d.get('Architecture') in ('amd64','amd64v3') and d.get('SHA256')==sha and d.get('Filename','').startswith('pool/universe/r/rclone/') for d in rows),'no exact signed Ubuntu package identity'
print('Verified Ubuntu rclone',version,sha,flush=True)
PY
dpkg-deb -x "$p" "$T/pkg";test -x "$T/pkg/usr/bin/rclone"
for p in openssh-server apache2-utils; do
  dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep -q '^install ok installed$' || sudo env DEBIAN_FRONTEND=noninteractive apt-get -qy install --no-install-recommends "$p"
done
curl --fail --silent --show-error --location --proto '=https' -o restic.bz2 https://github.com/restic/restic/releases/download/v0.18.1/restic_0.18.1_linux_amd64.bz2
echo '680838f19d67151adba227e1570cdd8af12c19cf1735783ed1ba928bc41f363d  restic.bz2' | sha256sum --check
bzip2 -dc restic.bz2 > restic-test
echo '01143daba61a1dc8afb0cb3d03ba83e6b118f55b6b146b27473a09efc3df13d6  restic-test' | sha256sum --check
# The root half requires this exact hosted chain and a fresh path. It runs with loopback only, no route.
sudo env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C W="$GITHUB_WORKSPACE" T="$T" unshare --net --mount --propagation private -- python3 -IB "$GITHUB_WORKSPACE/tools/gfctl/lab/storage_box/lab.py"
