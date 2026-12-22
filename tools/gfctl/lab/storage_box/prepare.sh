#!/usr/bin/env bash
# No private provider, no third-party marketplace code, no access tokens. Fetch only officially authenticated dependencies before network isolation.
set -euo pipefail
test "${GITHUB_ACTIONS:-}" = true && test "${GITHUB_REPOSITORY:-}" = OlehProtsun/GF3
test "${GITHUB_REF:-}" = refs/heads/codex/gf3-r4-rights-7a3c42a && test "${RUNNER_ENVIRONMENT:-}" = github-hosted
test "$(id -u)" != 0 && test "$(uname -m)" = x86_64
. /etc/os-release
test "$ID:$VERSION_ID" = ubuntu:26.04
test ! -e /opt/gf && test "$GITHUB_WORKSPACE" = /home/runner/work/GF3/GF3
T="$RUNNER_TEMP/gfctl-box-synthetic-inputs";mkdir -m 700 "$T";cd "$T"
cp -- "$RUNNER_TEMP/gfctl-2.0.0-py3-none-any.whl" "$T/product.whl"
echo '540f62a09a87292202ae33397f644b27c16de88d4ef04293a38ed1b71263b54e  product.whl' | sha256sum --check -
sudo apt-get -q update
# Pinned upstream build closes the pipe reader before the SFTP handle on partial reads.
archive=rclone-v1.76.1-linux-amd64
curl --fail --silent --show-error --location --proto '=https' -o rclone.zip "https://github.com/rclone/rclone/releases/download/v1.76.1/$archive.zip"
echo '76e009a1d5d9325eeec3f9e0f6140c48f7b06a8cc66cec4d8ce8f1024ffa6c31  rclone.zip' | sha256sum --check
unzip -p rclone.zip "$archive/rclone" > rclone-test
test -s rclone-test
echo '61cf690cecc327eb3d9cfa0fcb2555f1a068c580ab59ae2bbd87f15ddd9c2192  rclone-test' | sha256sum --check
for p in openssh-server apache2-utils; do
  dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep -q '^install ok installed$' || sudo env DEBIAN_FRONTEND=noninteractive apt-get -qy install --no-install-recommends "$p"
done
curl --fail --silent --show-error --location --proto '=https' -o restic.bz2 https://github.com/restic/restic/releases/download/v0.18.1/restic_0.18.1_linux_amd64.bz2
echo '680838f19d67151adba227e1570cdd8af12c19cf1735783ed1ba928bc41f363d  restic.bz2' | sha256sum --check
bzip2 -dc restic.bz2 > restic-test
echo '01143daba61a1dc8afb0cb3d03ba83e6b118f55b6b146b27473a09efc3df13d6  restic-test' | sha256sum --check
# The root half requires this exact hosted chain and a fresh path. It runs with loopback only, no route.
sudo env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C W="$GITHUB_WORKSPACE" T="$T" unshare --net --mount --propagation private -- python3 -IB "$GITHUB_WORKSPACE/tools/gfctl/lab/storage_box/lab.py"
