#!/usr/bin/env bash
# No artifacts/secrets uploaded. Private per-run keys and synthetic test disks die with the runner.
set -euo pipefail
umask 077
test "${GITHUB_ACTIONS:-}" = true && test "${GITHUB_REPOSITORY:-}" = OlehProtsun/GF3
case "${GITHUB_REF:-}" in
  refs/heads/codex/gf3-r4-host-kvm-qualification|refs/heads/codex/gf3-r4-lab-1221-a7) ;;
  *) exit 3 ;;
esac
test "${RUNNER_ENVIRONMENT:-}" = github-hosted && test "$RUNNER_TEMP" = /home/runner/work/_temp
test "$(id -u)" != 0 && test ! -e /opt/gf && test -c /dev/kvm && test "$(uname -m)" = x86_64
. /etc/os-release; test "$ID:$VERSION_ID" = ubuntu:26.04
H="$GITHUB_WORKSPACE/tools/gfctl/lab/kvm_disk_loss"; T="$RUNNER_TEMP/gfctl-host-kvm-dr"
test ! -e "$T"; mkdir -m700 "$T" "$T/media" "$T/media/debs"
getent group kvm >/dev/null
# Each emulator receives only the kvm supplementary GID; no global chmod/ACL and no account membership changes.
sudo apt-get -q update
sudo env DEBIAN_FRONTEND=noninteractive apt-get -qy install --no-install-recommends qemu-system-x86 qemu-utils cloud-image-utils genisoimage ubuntu-keyring apache2-utils
test -f /usr/share/keyrings/ubuntu-cloudimage-keyring.gpg
# Only signed Ubuntu archive candidates, checked against their authenticated APT SHA before building the off-network CD.
python3 -IB - "$T/media/debs" <<'PY'
import subprocess,re,sys,pathlib,hashlib
d=pathlib.Path(sys.argv[1])
def out(*argv):return subprocess.check_output(argv,text=True)
deps={x.split(':',1)[1].strip() for x in out('apt-cache','depends','bpftool').splitlines() if x.strip().startswith('Depends:')}
for name in sorted({'bpftool',*deps}-{'libc6','zlib1g','libzstd1'}):
    assert re.fullmatch('[a-z0-9][a-z0-9+.-]*',name),name
    version=re.search(r'^\s*Candidate: (\S+)',out('apt-cache','policy',name),re.M)[1];assert version!='(none)'
    body=out('apt-cache','show',f'{name}={version}').split('\n\n')[0]
    pin=re.search(r'^SHA256: ([a-f0-9]{64})$',body,re.M)[1]
    old=set(d.iterdir());subprocess.run(['apt-get','download',f'{name}={version}'],cwd=d,stdout=subprocess.DEVNULL,check=True)
    (pkg,)=set(d.iterdir())-old
    with pkg.open('rb') as f:assert hashlib.file_digest(f,'sha256').hexdigest()==pin
print('Ubuntu signed archive index and offline bpftool dependency hashes verified')
PY
curl --fail --silent --show-error --location --proto '=https' -o "$T/restic.bz2" https://github.com/restic/restic/releases/download/v0.18.1/restic_0.18.1_linux_amd64.bz2
curl --fail --silent --show-error --location --proto '=https' -o "$T/rest-server.tar.gz" https://github.com/restic/rest-server/releases/download/v0.14.0/rest-server_0.14.0_linux_amd64.tar.gz
(cd "$T"; echo "680838f19d67151adba227e1570cdd8af12c19cf1735783ed1ba928bc41f363d  restic.bz2" | sha256sum -c -; echo "4c9c95bc079a0334e81fad379b19dc5c3353c71c2c88d652cafce2081c2b1c66  rest-server.tar.gz" | sha256sum -c -)
bzip2 -dc "$T/restic.bz2" > "$T/media/restic"
(cd "$T/media"; echo "01143daba61a1dc8afb0cb3d03ba83e6b118f55b6b146b27473a09efc3df13d6  restic" | sha256sum -c -)
python3 -IB - "$T" <<'PY'
import sys,pathlib,tarfile
t=pathlib.Path(sys.argv[1])
with tarfile.open(t/'rest-server.tar.gz') as z:
    (m,)=[x for x in z.getmembers() if x.isfile() and pathlib.PurePosixPath(x.name).name=='rest-server']
    assert 0<m.size<64<<20
    with (t/'media/rest-server').open('xb') as f:f.write(z.extractfile(m).read())
PY
D="$GITHUB_WORKSPACE/deploy/bootstrap/roles"
if [[ "$GITHUB_REF" == refs/heads/codex/gf3-r4-lab-1221-a7 ]]; then
  test "$(git -C "$GITHUB_WORKSPACE/candidate" rev-parse HEAD)" = "$CANDIDATE_SHA"
  D="$GITHUB_WORKSPACE/candidate/deploy/bootstrap/roles"
fi
cp "$D/gfctl_installed/files/"{offsite_network.py,installed_host.py,gfctl-installed,gfctl-lab-offsite.socket,gfctl-lab-offsite@.service} "$T/media/"
cp "$D/gfctl/files/"{gfctl-lab.service,gfctl-lab.socket} "$T/media/"
cp "$H"/{target.py,guest.py} "$T/media/"
if [[ "$GITHUB_REF" == refs/heads/codex/gf3-r4-lab-1221-a7 ]]; then
  S="$RUNNER_TEMP/gfctl-dr-stock-inputs"; test -d "$S/a-seed"; test -d "$S/b-runtime"
  # Only A receives the unique synthetic SQLite seed. B gets binaries and no source DB.
  genisoimage -quiet -R -J -uid 0 -gid 0 -file-mode 0400 -dir-mode 0555 -V GF3_R3_A -o "$S/a-only.iso" "$S/a-seed"
  genisoimage -quiet -R -J -uid 0 -gid 0 -file-mode 0400 -dir-mode 0555 -V GF3_R3_B -o "$S/b-only.iso" "$S/b-runtime"
  cp "$H/stock_smoke.py" "$T/media/"
  wheel="$RUNNER_TEMP/gfctl-2.0.0-py3-none-any.whl"
  echo "$CANDIDATE_WHEEL_SHA256  $wheel" | sha256sum --check -
  install -m 0400 "$wheel" "$T/media/"
else
  (cd "$GITHUB_WORKSPACE/tools/gfctl"; python3 -B -c 'import sys,wheel_backend; print(wheel_backend.build_wheel(sys.argv[1]))' "$T/media")
fi
genisoimage -quiet -R -J -uid 0 -gid 0 -file-mode 0555 -dir-mode 0555 -V GF3_DR_MEDIA -o "$T/tools.iso" "$T/media"
python3 -IBu "$H/controller.py"
