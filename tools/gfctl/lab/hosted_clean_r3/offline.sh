#!/usr/bin/env bash
# Called only by the owner-controlled nonrelease branch, in private mount, pid, UTS and no-uplink net namespaces.
set -euo pipefail
umask 077
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C LANG=C HOME=/root
src="$1"; receipt="$2"; nonce="$3"; hostnet="$4"; mode="$5"
[[ "$mode" == snapshotter || "$mode" == classic ]] || exit 32
export GF3_NATIVE_STORE="$mode"
[[ "$src" == /home/runner/work/_temp/gf3-r3-hosted-input ]]
[[ "$receipt" == /home/runner/work/_temp/gf3-r3-public-receipt.json ]]
[[ "$nonce" =~ ^[0-9a-f]{12}$ ]]
test "$(id -u)" = 0 && test "$$" = 1
test ! -e /opt/gf
test "$(readlink /proc/self/ns/net)" != "$hostnet"
. /etc/os-release
test "$ID" = ubuntu
test "$VERSION_ID" = 26.04
test "$(uname -m)" = x86_64
hostname "gf3ev-clean-oci-r3-$nonce"
ip -j link | python3 -c 'import json,sys; assert [x["ifname"] for x in json.load(sys.stdin)]==["lo"]'
ip link set lo up
test -z "$(ip -4 route show default)"
test -z "$(ip -6 route show default)"
mount -t tmpfs -o mode=0755 tmpfs /run
mount -t tmpfs -o mode=0755 tmpfs /mnt
# Host VM is single-use, but expose a private /root and an empty /var/lib directory to the workload.
disk="$src/store"; test ! -e "$disk"; install -m 0700 -d "$disk" "$disk/root" "$disk/varlib" "$disk/etc-docker"
mount --bind "$disk/root" /root
mount --bind "$disk/varlib" /var/lib
mkdir -p /etc/docker
mount --bind "$disk/etc-docker" /etc/docker
install -m 0700 -d /root/gf3-oci-consumer /root/gf3-oci-consumer/empty-verifier /run/gf3-evening-media
install -m 0755 -d /mnt/gfctl-offline /etc/gf3-diagnostic-issuer
for f in offhost-oci.json offhost-oci.json.sig producer.json fixture.json installed_host.py distribution.py runtime.py create-proxy-bridge.py manager-name manager-password; do install -m0600 "$src/$f" "/root/gf3-oci-consumer/$f"; done
cp -r --no-dereference "$src/seed" /root/gf3-oci-consumer/seed
install -m0444 "$src/issuer.gpg" /etc/gf3-diagnostic-issuer/issuer.gpg
for f in installed-oci-manifest.json installed-oci-config.json; do install -m0444 "$src/$f" "/mnt/gfctl-offline/$f"; done
mount --bind /mnt/gfctl-offline /mnt/gfctl-offline; mount -o remount,bind,ro /mnt/gfctl-offline
touch /run/gf3-evening-media/application.oci.tar
mount --bind "$src/application.oci.tar" /run/gf3-evening-media/application.oci.tar
mount -o remount,bind,ro /run/gf3-evening-media/application.oci.tar
export GF3_TEST_NONCE="$nonce" GF3_NETNS="$hostnet"
test ! -S /run/docker.sock; test ! -e /var/lib/docker; test ! -e /var/lib/containerd
df -B1 --output=avail "$disk" | tail -1 | awk '{exit !($1 > 4300000000)}'
command -v dockerd; command -v containerd
if [[ "$mode" == snapshotter ]]; then printf '%s\n' '{"features":{"containerd-snapshotter":true}}'; else printf '%s\n' '{"features":{"containerd-snapshotter":false},"storage-driver":"overlay2"}'; fi > /etc/docker/daemon.json
dockerd --host=unix:///run/docker.sock --pidfile=/run/gf3-daemon.pid > /root/gf3-dockerd.log 2>&1 &
daemon=$!
trap 'kill -TERM "$daemon" 2>/dev/null || true' EXIT
for i in $(seq 1 50); do
  if docker info --format '{{.ServerVersion}}' 2>/dev/null; then break; fi
  if ! kill -0 "$daemon" 2>/dev/null; then tail -n 25 /root/gf3-dockerd.log; exit 45; fi
  sleep 1
done
cd /root/gf3-oci-consumer
python3 -IB - <<'PY'
import json,os,subprocess
j=json.loads(subprocess.check_output(["docker","info","--format","{{json .}}"]))
assert j["Images"]==j["Containers"]==0 and j["OSType"]=="linux"
assert any("io.containerd.snapshotter" in str(x) for x in j["DriverStatus"]) == (os.environ["GF3_NATIVE_STORE"]=="snapshotter")
if os.environ["GF3_NATIVE_STORE"]=="classic": assert j["Driver"]=="overlay2"
print("Independent Ubuntu clean NATIVE engine:",j["ServerVersion"], j["Driver"],j["DriverStatus"],flush=True)
PY
python3 -IB -u runtime.py
test -s hosted-receipt.json
install -m0644 hosted-receipt.json "$receipt"
