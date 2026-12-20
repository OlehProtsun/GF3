# Independent move authority (disposable laboratory only)

**Current status: no physical cutover driver is shipped or qualified.** A restore to a private B,
a stopped process, a disk observation, a console receipt or a green protocol test is not a D05
move. Do not initialize a writer, mark D05 passed, change production, or manually remove an
active host claim because any one of these checks succeeds. No release grants writer rights.

## Admission: safe to dispatch is not safe to activate

The public migration command checks the independently provisioned executable at exactly
`/usr/libexec/gfctl-lab/host-operations-v1` on its dedicated unprivileged Linux controller.
It does not execute this program as a probe. Its bytes must match the SHA-256 independently
pinned by both distinct guest receipts. The fixed, root-owned, non-linked,
non-group/world-writable `/etc/gfctl-lab-fence/` hierarchy must supply:

- `authority-public.pem`: independently enrolled Ed25519 public key (standard SubjectPublicKeyInfo).
  Its private key is controlled outside the guest pair **and** the operator account. It is
  neither installed on an app guest nor placed into the review/download bundle.
- `controller-admission.json` and `controller-admission.sig`: the exact bounded JSON bytes and
  64-byte detached signature from that authority. Fixed system OpenSSL verifies the bytes.
  The admission signs intent to **dispatch only**, never recorded effects or a writer lease.
  Lifetime is at most 300 seconds; plan expiry cannot exceed it. The public key, admission
  digest and epoch are bound into the review digest and checked again before dispatch.

The checks in `gfctl.adapters.cutover_authority` are the wire definition. The exact admission
fields are `kind=gfctl-disposable-cutover-admission-v1`, `scope=dispatch-only-no-writer-rights`,
`driver_sha256`, `authority`, 32-lowercase-hex `epoch`, ordered `source` and `destination`,
the complete ordered `controls` list, `issued_at` and `expires_at` (UTC). Each endpoint binds
host, UUID, run, stable installation and volume, image digest and pinned rehearsal backup.
The authority may admit a pair **only after independent enrollment and verification** of
all six controls: private target, source storage and delivery fence, source reboot interlock,
final capture and restore, single-writer release, and independent commit and delivery.
A key, signature or textual declaration cannot create any of these capabilities.

Once the enrolled provider acts, each of the eight 0600 per-request JSON records retained under
`host-evidence/RID/` needs a sibling `STAGE.sig` (64 raw bytes), signed by the same independent
key over the exact JSON bytes. Each JSON binds the approved plan, request, both VMs and volumes,
authority, observed UTC timestamp, stage observations, admission `authority_epoch`, and
`previous_evidence_sha256` (null at the first event; prior event digest thereafter). An unsigned,
missing, unrelated or inconsistent proof leaves both host claims in recovery. A new admission or
restored target alone does not clear an existing claim. No signing tool for manufacturing
physical observations is provided here.

## What must be built and witnessed outside the guests

1. A narrow, allowlisted host authority on the virtualization/storage side must bind both VM and
   medium identities. Its transport to the isolated controller must permit only the enrolled
   operation, not a general hypervisor/SSH shell. The VM-side caller cannot hold that authority's key.
2. Persistently revoke A's write and outbound delivery paths including reboots, snapshots and
   restarts. Observe from outside A that the old route and storage cannot write or send. A stopped
   guest, disconnected SSH, disabled autostart setting or unplugged disk alone is insufficient.
3. Independently capture/attest the final **quiesced** database and media; admit the exact verified
   restore to isolated B. Keep B non-writable and local sinks non-sending before the durable
   `WRITES_MAY_RESUME` checkpoint. Reconcile failure from the external authority's durable journal.
4. Only then enable the one exact destination under the independent lease. Observe a real committed
   transaction and exactly one local delivery while the old route remains denied. Exercise the
   reboot/failure matrix on disposable full installations before reporting D05.

## Limited VirtualBox hardware diagnostic

`tools/gfctl/lab/vbox_fence_witness.py` is a Windows-only, **read-only** diagnostic for a separate
powered-off synthetic fixture. It accepts only `--fixture gf3ev-witness-<8 lowercase hex>` under
the user's local `gfctl-disposable-cutover` directory. It will not target existing A/B, a running
machine, any NIC, a different storage topology or any production name. It reads two machine
states bracketing the medium query via the fixed, hash-pinned VirtualBox executable. It checks the
enrolled VM and disk IDs and paths, all eight NIC slots, power/autostart settings and both sides of
the test slot. It does not enumerate VMs, modify hardware, sign anything, acquire a lease or
send events. Missing or contradictory observations return status unknown. Its result always says
`fence_complete=false`, `writer_authorized=false`, `counts_as_d05=false`. A successful run only
says what VirtualBox reported at those instants; it is not evidence that a different machine
cannot open storage or that future reactivation is prevented.
