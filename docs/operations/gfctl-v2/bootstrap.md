# Bootstrap and host migration (package 09)

No production inventory exists; no server or SSH session was contacted. The controller treats
`lab-a` and `lab-b` as distinct identities and `staging` / `production-example` as inert examples,
with no default selection. The CLI's bootstrap/migration preview returns a plan, never an implicit
apply. See `deploy/bootstrap/profiles.json` and `inventory.example.yml`.

## Disposable Ubuntu qualification: prepare, don't guess

Use a **separate** Linux controller. Windows may use an already authorized Linux/WSL controller,
not an arbitrary Docker Desktop or workstation host; do not install global services for this test.
Use an offline Python environment and a reviewed, pinned ansible-core (requires at least 2.16 for
literal command arguments). Check [the supported control node](https://docs.ansible.com/projects/ansible/latest/installation_guide/intro_installation.html)
and [command argument behavior](https://docs.ansible.com/projects/ansible/latest/collections/ansible/builtin/command_module.html).
No sample contains real keys, inventory addresses or business data.

A separate hypervisor operator must create disposable Ubuntu 22.04/24.04 guests. Confirm DMI UUID,
actual independently controlled console, 2 vCPU/2 GiB and at least 4 GiB free floor (size for actual
fixture separately), boot media source and guest disk ownership. Isolate network **outside** the
guest; map a dedicated high controller loopback port to one VM's SSH; pin that VM's test host key
from its console. Verify routing/egress denial for IPv4 **and IPv6** and no production volumes,
credentials, clients, environment or delivery endpoints. Do not attempt production status.

The independent provisioner supplies:
1. A root-owned, non-writable-to-others `/etc/gfctl-disposable.json` containing kind
   `gfctl-disposable-vm`, host, UUID, random run ID, `independent_console=true`,
   `block_external_egress=true`, `delivery_sinks=loopback-only`.
2. Read-only `/mnt/gfctl-offline` artifacts with independently recorded SHA-256s:
   qualified wheelhouse TAR, synthetic TLS cert/key, inspected Guard artifact, optionally approved
   versioned/dependency-ordered offline DEBs. The VM's independently pinned `policy-rc.d` must
   deny starting Docker/containerd/Nginx during package installation (101). No package metadata
   refresh, registry pull, system firewall/SSHD edits or real certificate issuance.
3. Private 0600 controller proof JSON with the same bound host/run/UUID, single SSH port,
   synthetic `gfctl-lab` user/host key, immutable image digest, approved artifacts and optional deb
   package map (`name,version,file`), controller executable SHA-256, policy SHA-256 and expiry under one
   hour. Keep generated disposable SSH identity `id_gfctl_lab` beside **only** that synthetic proof
   in an owner-controlled directory outside the repository. Never send or store a real key here.

Use the documented `controller.py --host lab-a --scenario new --proof <private-lab-proof>`:
**planning only**, no contacts. On a qualified disposable Linux controller, adding `--apply` and
the explicit pinned `--controller` path requires retyping the exact current plan digest on a TTY, or a
separate reviewed, private operation-specific `--approved-request` with action/host/run/plan_digest/
expires_at. A profile, artifact, role or receipt change invalidates permission. A test receipt isn't
production identity proof. No public/network profile is selectable; SSH uses pinned known_hosts, no
agent, ambient config or proxy. Running an arbitrary playbook with your own extra vars is not this
entrypoint. One target only.

**What Ansible stages:** guarded system users and per-run private vault/restore handoff, scoped owned
volume with durable identity, optional offline packages, Docker/Compose availability check, pinned
wheelhouse/Guard, synthetic Nginx loopback TLS responder, no-network no-start Compose inspection
template, and monitoring/backup calendar intentions. The adjacent `gfctl` role inventories inactive
service/socket/polkit/rescue artifacts. It does **not** install or activate a live GF app, services,
real TLS, Guard, production timers or system-wide firewall rules. Start a native private restore/health
only via a separately qualified lifecycle. Explicitly repeat a real playbook twice, compare changes,
and interrupt between ownership/volume/artifact tasks. Return codes, change counts, guest identity and
known remaining debt must be recorded before claiming clean bootstrap or idempotence.

## Three different operations

* **New:** an empty verified disk plus an explicit initialization decision is needed. This staged
  playbook will not manufacture an empty business database even for a new lab.
* **Disk loss:** restore the selected independently verified full point to a fresh volume; never use
  a newly initialized SQLite as a substitute. Retain the compatible release image and templates and
  retrieve credentials separately from the authorized source. Verify EF, media, native health,
  outbound-deny and a read-only private app probe before considering ingress.
* **Planned move:** restore/qualify new private A/B target; fence all old writers **and deliveries**,
  acquire independently witnessed authority across both nodes, take and transfer a final fenced point,
  revalidate the new target, then simulate stale DNS clients reaching the old VM. Old remains
  read-only. Durably mark `WRITES_MAY_RESUME` **before** enabling any new writer/sender. After that
  boundary an old volume must never receive traffic/writes; forward repair or reverse-migrate a
  *fresh* coherent point instead. Only before the boundary may a verified source be reopened.
  Local single-host locks are insufficient. `CutoverLab` proves sequencing, durable boundary,
  deduplicated synthetic events and profile segregation in one controller DB **only**. It is not a
  distributed hardware fence or a tested real cross-host migration adapter.

A foreign, linked or altered nonempty volume yields STOP without changing its contents. Restore to
a fresh sibling and require exact VM ID + host + run ownership on retry; do not recursively chmod
or chown old data. Timers, public traffic, Guard and imports stay off on missing evidence.

## Independent access / network / restart gates

Before any future changes to SSH, IPv4/IPv6, Docker ingress, firewall or reboot: obtain tested
out-of-band console and alternate operator access, inventory both address families and actual
Docker/bridge paths, pin host identity, test a second session, snapshot current rules and prepare a
timed verified rollback from console. Verify new and established connections, DNS caches, IPv6 and
VPN/management routes in a disposable guest. Separate approvals per operation; never enable a new
firewall/SSH policy solely from the current connection. Restore UID may operate on one private
working copy, not list original vaults; root broker hands over only the validated point. In a
qualified disposable guest, `verify_backup_access.py --host lab-a --run <run> --vm-uuid <uuid>`
actually drops to three distinct unprivileged UIDs to check positive and negative access, with
an intentionally traversable parent so denial is meaningful.

**Current evidence for this package:** controller planning/ownership/irreversible-write tests PASS, YAML parsed
syntactically in the Windows lab. Real clean Ubuntu bootstrap twice/restart, synthetic UID separation
and daemon/service installation, two-VM traffic/fencing, external delivery-deny and independent
hypervisor recovery were not performed by this Ansible controller. The project’s separately identified serial-only Ubuntu guest has no SSH or Ansible controller path for this play; see the project-wide evidence for any actual reboot/UID test performed independently. Do not equate that with a two-VM cutover.
