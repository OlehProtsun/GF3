#!/usr/bin/env bash
# Native data plane only. No host variables, cloud credentials, real customer data or deployment.
# Refuse to run on operator machines or on an existing installation. Process and test identities
# are disposable, but explicitly NOT independent sites or physically separate storage.
set -euo pipefail
test "${GITHUB_ACTIONS:-}" = true
test "${GITHUB_REPOSITORY:-}" = OlehProtsun/GF3
test "${GITHUB_REF:-}" = refs/heads/codex/gf3-r4-host-qualification
test "${RUNNER_ENVIRONMENT:-}" = github-hosted
test "$(id -u)" != 0
test "$(uname -m)" = x86_64
. /etc/os-release
test "$ID:$VERSION_ID" = ubuntu:26.04

W="$GITHUB_WORKSPACE"; T="$RUNNER_TEMP/gfctl-host-role-pack"
mkdir -m 700 "$T"
for b in ssh ssh-keygen openssl; do command -v "$b" >/dev/null; done
if ! command -v /usr/sbin/sshd >/dev/null || ! command -v htpasswd >/dev/null || ! command -v bpftool >/dev/null; then
  sudo apt-get -q update
  sudo env DEBIAN_FRONTEND=noninteractive apt-get -qy install --no-install-recommends openssh-server apache2-utils bpftool
fi
# Independent official release archives, both against a committed digest, before any isolated service starts.
curl --fail --silent --show-error --location --proto '=https' -o "$T/restic.bz2" https://github.com/restic/restic/releases/download/v0.18.1/restic_0.18.1_linux_amd64.bz2
curl --fail --silent --show-error --location --proto '=https' -o "$T/rest-server.tar.gz" https://github.com/restic/rest-server/releases/download/v0.14.0/rest-server_0.14.0_linux_amd64.tar.gz
(cd "$T"; echo "680838f19d67151adba227e1570cdd8af12c19cf1735783ed1ba928bc41f363d  restic.bz2" | sha256sum -c -; echo "4c9c95bc079a0334e81fad379b19dc5c3353c71c2c88d652cafce2081c2b1c66  rest-server.tar.gz" | sha256sum -c -)
bzip2 -dc "$T/restic.bz2" > "$T/restic-test"
(cd "$T"; echo "01143daba61a1dc8afb0cb3d03ba83e6b118f55b6b146b27473a09efc3df13d6  restic-test" | sha256sum -c -)
python3 - "$T" <<'PY'
import sys,tarfile,pathlib
p=pathlib.Path(sys.argv[1])
with tarfile.open(p/'rest-server.tar.gz') as arc:
    members=[m for m in arc.getmembers() if m.isfile() and pathlib.PurePosixPath(m.name).name=='rest-server']
    if len(members)!=1 or not 1<=members[0].size<=64<<20: raise SystemExit('unexpected official server archive')
    with (p/'rest-server').open('xb') as f: f.write(arc.extractfile(members[0]).read())
PY
(cd "$W/tools/gfctl"; python3 -B -c 'import sys,wheel_backend; print(wheel_backend.build_wheel(sys.argv[1]))' "$T")

sudo env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C LANG=C HOME=/root \
    W="$W" T="$T" bash "$W/tools/gfctl/lab/run_host_restore_namespace.sh"
