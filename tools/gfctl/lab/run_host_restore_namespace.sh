#!/usr/bin/env bash
# Internal root half for disposable hosted runner only. It also checks machine + Git ref itself.
set -euo pipefail
test "$(id -u)" = 0
test "$W" = /home/runner/work/GF3/GF3 && test "$T" = /home/runner/work/_temp/gfctl-host-role-pack
test "$(/usr/bin/git -c safe.directory="$W" -C "$W" branch --show-current)" = codex/gf3-r4-host-qualification
test "$(cat /sys/class/dmi/id/sys_vendor)" != Hetzner
test "$(systemd-detect-virt --vm)" != none
NS=gfctl-r4-offline-transport
BASE=/var/lib/gfctl-r4-synthetic-transport
for f in /etc/gfctl-v2 /opt/gfctl-lab /usr/libexec/gfctl-lab /usr/local/bin/gfctl /usr/local/bin/gfctl-v2 /run/gfctl-lab.sock "$BASE" /run/gfctl-r4-transport-fixture /run/netns/$NS; do
  test ! -e "$f" && test ! -L "$f" || { echo "Refusing pre-existing fixture destination"; exit 1; }
done
for u in gfctl-runner gfctl-restore-operator gfctl-host-operator gfctl-test-storage; do ! getent passwd "$u" >/dev/null || exit 1; done
! getent group gfctl-operators >/dev/null || exit 1
umask 077
groupadd --system gfctl-operators
useradd --system --user-group --no-create-home --shell /usr/sbin/nologin gfctl-runner
useradd --system --user-group --no-create-home --shell /usr/sbin/nologin gfctl-test-storage
useradd --create-home --gid gfctl-operators --shell /bin/sh gfctl-restore-operator
useradd --system --user-group --no-create-home --shell /usr/sbin/nologin gfctl-host-operator
# Non-password valid account; no password is known/printed. Only a pinned key is accepted by test sshd.
printf 'gfctl-restore-operator:%s\n' "$(openssl rand -base64 36)" | chpasswd
printf 'single-VM synthetic only\n' > /run/gfctl-r4-transport-fixture
chmod 0444 /run/gfctl-r4-transport-fixture
install -d -m755 "$BASE" /etc/gfctl-v2 /opt/gfctl-lab /usr/libexec/gfctl-lab /run/sshd
install -d -m700 -o gfctl-host-operator -g gfctl-host-operator "$BASE/controller" "$BASE/controller/lab-b" "$BASE/controller-scratch"
install -d -m700 -o gfctl-runner -g gfctl-runner "$BASE/worker"
install -d -m700 "$BASE/rest-store"
install -m0555 "$T/restic-test" /usr/libexec/gfctl-lab/restic-test
install -m0555 "$T/rest-server" /usr/libexec/gfctl-lab/test-rest-server
install -m0444 "$W/tools/gfctl/lab/qualify_host_restore_transport.py" "$BASE/probe.py"
python3 -m venv --without-pip /opt/gfctl-lab/verified
chmod -R a+rX /opt/gfctl-lab/verified
PY=/opt/gfctl-lab/verified/bin/python
# Deterministic base wheel was built from exact checkout. No index, installed projects or customer credentials.
"$PY" -I - "$T" <<'PY'
import sysconfig,zipfile,sys,pathlib
files=list(pathlib.Path(sys.argv[1]).glob('gfctl-*-py3-none-any.whl'))
assert len(files)==1
with zipfile.ZipFile(files[0]) as z:
  for name in z.namelist():
    p=pathlib.PurePosixPath(name)
    assert not p.is_absolute() and '..' not in p.parts
    dest=pathlib.Path(sysconfig.get_paths()['purelib'])/p
    dest.parent.mkdir(parents=True,exist_ok=True)
    with dest.open('xb') as output:output.write(z.read(name))
PY
chmod -R a+rX /opt/gfctl-lab/verified
install -m0755 "$W/deploy/bootstrap/roles/gfctl_installed/files/gfctl-installed" /usr/local/bin/gfctl-v2
# Detect any misrouted attempt without installing v1 or starting an application.
install -o gfctl-restore-operator -g gfctl-operators -m0600 /dev/null "$BASE/v1-canary"
printf '#!/bin/sh\necho v1-called >> /var/lib/gfctl-r4-synthetic-transport/v1-canary\nexit 91\n' > /usr/local/bin/gfctl
chmod 0755 /usr/local/bin/gfctl

ip netns add "$NS"
ip -n "$NS" link set lo up
ip -n "$NS" link add gf3r4dummy type dummy
ip -n "$NS" addr add 192.0.2.12/24 dev gf3r4dummy
ip -n "$NS" link set gf3r4dummy up
ip -n "$NS" addr add 192.0.2.13/32 dev lo
test -z "$(ip -n "$NS" route show default)" && test -z "$(ip -n "$NS" -6 route show default)"
N=(ip netns exec "$NS")
RIDS=()
cleanup(){ for pid in "${RIDS[@]}"; do kill "$pid" 2>/dev/null || true; done; }
trap cleanup EXIT
ssh-keygen -q -t ed25519 -N '' -f "$BASE/ssh-host"
runuser -u gfctl-host-operator -- ssh-keygen -q -t ed25519 -N '' -f "$BASE/controller/lab-b/id_gfctl_restore_operator"
chmod 0644 "$BASE/ssh-host.pub"
printf 'restrict %s\n' "$(cat "$BASE/controller/lab-b/id_gfctl_restore_operator.pub")" > "$BASE/authorized_keys"
chmod 0644 "$BASE/authorized_keys"
cat > "$BASE/sshd.conf" <<CONF
Port 55112
ListenAddress 127.0.0.1
HostKey $BASE/ssh-host
PidFile $BASE/sshd.pid
AuthorizedKeysFile $BASE/authorized_keys
PubkeyAuthentication yes
AuthenticationMethods publickey
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
AllowUsers gfctl-restore-operator
UsePAM no
DisableForwarding yes
PermitTTY no
X11Forwarding no
PermitUserEnvironment no
LogLevel ERROR
CONF
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj '/CN=GF3 disposable test storage' \
   -addext 'subjectAltName=IP:192.0.2.13' -keyout "$BASE/tls.key" -out /etc/gfctl-v2/offsite-ca.pem 2>/dev/null
chmod 0644 /etc/gfctl-v2/offsite-ca.pem
"${N[@]}" "$PY" -I -B "$BASE/probe.py" seed
chown -R gfctl-test-storage:gfctl-test-storage "$BASE/rest-store"
chown gfctl-test-storage:gfctl-test-storage "$BASE/htpasswd" "$BASE/tls.key"
"${N[@]}" runuser -u gfctl-test-storage -- /usr/libexec/gfctl-lab/test-rest-server \
    --listen 192.0.2.13:8443 --path "$BASE/rest-store" --htpasswd-file "$BASE/htpasswd" --private-repos --append-only \
    --tls --tls-cert /etc/gfctl-v2/offsite-ca.pem --tls-key "$BASE/tls.key" >"$BASE/server.log" 2>&1 & RIDS+=("$!")
"${N[@]}" /usr/sbin/sshd -D -e -f "$BASE/sshd.conf" >"$BASE/ssh.log" 2>&1 & RIDS+=("$!")
"${N[@]}" "$PY" -I -B "$BASE/probe.py" serve >"$BASE/worker.log" 2>&1 & RIDS+=("$!")
for i in {1..100}; do test -S /run/gfctl-lab.sock && "${N[@]}" ss -ltn | grep -q '192.0.2.13:8443' && "${N[@]}" ss -ltn | grep -q '127.0.0.1:55112' && break; sleep .1; done
if ! ( test -S /run/gfctl-lab.sock && "${N[@]}" ss -ltn | grep -q '192.0.2.13:8443' && "${N[@]}" ss -ltn | grep -q '127.0.0.1:55112'); then
  echo 'Fixture service did not reach isolated readiness'; cat "$BASE/worker.log"; tail -5 "$BASE/ssh.log" "$BASE/server.log"; exit 1
fi
! runuser -u gfctl-runner -- test -r "$BASE/source-only" || exit 1
! runuser -u gfctl-runner -- test -r "$BASE/rest-store" || exit 1
! runuser -u gfctl-restore-operator -- test -r /etc/gfctl-v2/offsite-key.secret || exit 1
! runuser -u gfctl-host-operator -- test -r /etc/gfctl-v2/offsite-key.secret || exit 1
"${N[@]}" runuser -u gfctl-host-operator -- "$PY" -I -B "$BASE/probe.py" client
"${N[@]}" "$PY" -I -B "$BASE/probe.py" inspect
