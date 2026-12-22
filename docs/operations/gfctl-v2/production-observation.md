# Production observation, not production admission to operate

This optional observer is separate from the installed LAB controller. It provides
a bounded live check of the **local** Linux host after independently approved
enrollment. It never uses the LAB Unix socket, starts a process unit, imports a
release, talks to Docker, opens SSH/HTTP, reads SQLite or backup data, or modifies
system configuration. Nothing in the package installs a production trust root or
enables this observer automatically.

## Independent observation authority

On a separately approved setup, the production owner provisions the root-owned,
non-group/other-writable directory /etc/gfctl-v2/production-observer and three
regular single-link, root-owned records readable by the intended unprivileged
reader. No symbolic links; do not copy any disposable enrollment or test key.

- **authority**: one LF-terminated OpenSSH allowed-signers line, exactly
  the principal "gfctl-production-observer", then
  the option 'namespaces="gfctl-production-observe-v1"', then the single
  dedicated production Ed25519 public key (no trailing comment or other key).
  Provision the public key out of band. Keep its private half off the observed
  host, outside GFCTL, the release package, LAB, and GitHub.
- **admission.json**: exact fields kind ("gfctl-production-observer/1"),
  scope ("local-read-only-status"), host_id (canonical short label), reader_uid
  (specific non-root UID), machine_id_sha256 (SHA-256 of the ASCII
  prefix "gfctl-production-observer-machine-v1:" followed by the 32 lowercase
  hex characters from /etc/machine-id without its newline), valid_from and
  expires_at (UTC Unix seconds, lifetime at most 24 hours).
- **admission.json.sig**: detached OpenSSH signature over the exact
  admission.json bytes, created by the independent authority using ssh-keygen
  -Y sign with namespace gfctl-production-observe-v1. No operation, release,
  target path, endpoint, credential or signing private key belongs in a payload.

The fixed authority file is the out-of-band trust anchor. A LAB signer, LAB
signature namespace, unsigned record, stale lease, different machine/UID, LAB
identity marker, redirected path, or changed admission is not accepted. The
owner must not reuse a test key as a production trust anchor. This enrollment
is not part of an installation or deployment approval.

## Use after enrollment

Run **gfctl production status --json** from an independently trusted installation
as the enrolled account. The exact interactive command \`gfctl production dashboard\` reads the same signed profile in a TTY, without any operation controls. Other options or commands are refused.
A valid observation is exit 7 (partial); missing or untrusted enrollment is exit
3 with no host observation; selectors and operation verbs are exit 2. Standard
commands selecting production-example still cannot operate a host.

Scope: active and installed kernels, Ubuntu reboot marker, systemd failures
and fixed Docker/containerd/SSH/Guard unit states, Guard timer dispatch/next time,
and root filesystem capacity, kernel CPU, RAM, swap and uptime. A confirmed first
Guard timer can be normal startup. Dispatch or exit zero does not establish a
completed scan; completed scans/feed health are unavailable here. GF3/Nginx,
database/TLS, data-volume contents, release identity, backups, offsite storage
and restore are outside this scope and cannot appear healthy by default.

The signature authenticates **permission to observe**, not the output and never
permission to mutate. Deploy/restore, writer fencing, privileged peer policies,
v1-compatible installation/withdrawal, and separate production approval are
different requirements. No production mutation can consume this report.


## Optional single-host workload receipt

This is an incomplete rollout integration, not a production installation
authorization. The unprivileged reader retains its existing signed lease and
never connects to Docker or makes an HTTP request. A separately reviewed
root-owned publisher may provide the fixed receipt
\`/run/gfctl-v2-live/observation.json\`. Its existing parent must be controlled by
root, mode 0750, a non-root dedicated observer group. This group grants only
sanitized receipts, never Docker, sudo, journal or data-volume access. The
publisher neither creates that directory nor enables a service or timer; those
are separate, inactive-by-default installation decisions. No payload, actor or
client chooses a path, executable, health host or container.

The publisher inspects only the two exact expected Docker names on the local
socket and requires the expected named GF3 \`/data\` mount. It verifies rebuild
consistency before/after inspection, checks the fixed HTTPS health endpoint via
TLS SNI on 127.0.0.1 with the normal trust store, and reads only local GF3 backup
*metadata*, never SQLite or GIF bytes. A metadata result does not verify backup
bytes or restore. Unsupported hosts, absent, malformed, stale, future, foreign
machine or rebooted receipts produce unknown signals, not guessed health. None of
this data is an approval for deploy, rollback, restore, cleanup or handover.


The display revalidates the signed admission at each refresh and replaces a
disconnected or blocked reading with unknown. It never keeps stale health green
and never runs a synthetic demo in this profile. Use 1/2/3/4 to switch between
host, GF3, Guard and local backup facts; r refreshes and q exits. Read-only
interactive entry is independent of the separately approved operation handover.
