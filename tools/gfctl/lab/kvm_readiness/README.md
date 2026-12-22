# D05 inactive private F candidate (disposable LAB only)

This is the next independent slice after the native private restore at
`df75d773` / product `71632ff`. It creates an **inactive proof**, not an
application primary, a writer permission, or a full cutover. No public CLI,
service, production setting, workflow or trigger is added.

The internal caller is a pinned B LAB harness, not a network argument. It must
obtain the installed actor's `PRIVATE_STAGED` readback, trusted B claim and receipt,
and original H enrollment. The local adapter checks the exact F selection,
cold/fence lineage, stage event and receipt, B boot/installation/disk, enrolled
request/plan/epoch, and untouched H/baseline. It accepts a fresh fence
observation from the physical custody signer and an operation-specific grant
from a separately enrolled promotion key. Neither key may match the storage
review key. The grant has only a private, read-only purpose and expires within
30 seconds; it cannot start a service, lease or transfer a writer or route.

A fresh, fsynced latch precedes the real bind mount. The mount lives only in a
new private mount/network namespace with loopback only, is remounted
`ro,nosuid,nodev,noexec` and every member's write-open must return EROFS. The
child verifies SQLite, EF, sizes and media digests, then exits. There is no
mount in the parent. The independent H bundle and materialized H and the
business-primary sentinel are checked again before the proof is written.
A missing or interrupted receipt leaves the fixed latch intact; do not retry.
Historical readback never remounts or carries fresh authority.

The test uses actual SQLite/GIF data, official wheel bytes and Linux mount and
network namespaces; **the signer statements are test fixtures**. It does not
claim a native A/B promotion or execute existing `host_operations.drive`.
Use the already verified LF wheel for product
`71632ff4605445c23cda551acc5f5c0351d82587` and invoke:

```bash
GFCTL_READINESS_TEST_WHEEL=/path/to/gfctl-2.0.0-py3-none-any.whl \
  /usr/bin/python3 -IBu tools/gfctl/lab/kvm_readiness/test_readiness.py
```

The synthetic component can run alone. The separate opt-in carrier below adds
the B console fixture without chmod of the primary, AppArmor changes, or
granting the worker access to a Docker socket.

The stock mover still submits the H-only restore API for F, and stage 3
specifically requires a real private application smoke and a selected-volume
witness; do not translate this read-only receipt into that success. Before
any further writer/route work, a physically separate root authority must own
an operation-scoped no-return boundary and one-time exclusive-writer
actuation, same-epoch fenced A and reboot/route rechecks, and independent
commit/sink verification. It must fail closed on ACK loss, expiry, reboot,
unknown or mismatched state. None of those actuators is enabled here.


## Separate native follow-on (not launched by this patch)

The carrier is based on the successful private F harness
`df75d773dcd3926a45999dfe669f74b2a7d4e876`, using the unchanged product
`71632ff4605445c23cda551acc5f5c0351d82587` and unchanged Linux wheel
`db29de56c90b7b844b85e7a203a4f017d12bc057bfa62dcf3983453e566f2755`.
It requires an additional independently reviewed push-only workflow on exactly
`refs/heads/codex/gf3-r4-d05-inactive-readiness-1222`, fresh GitHub-hosted Ubuntu
26.04, run attempt 1, exact candidate checkout and `GF3_D05_INACTIVE_READINESS=1`.
No workflow or trigger is added here. The original branch forbids the opt-in and
its normal stage protocol, media, private receipt and default behavior remain
unchanged.

Under the new approved isolated workflow, use the same leave-off-production
preflight, exact checkout/wheel rebuild and fixture input hashes as the passing
run, then execute the same sanitized launcher with explicit opt-in:
`python3 -IBu tools/gfctl/lab/kvm_staging/qualification.py inputs --inactive-readiness`
and `python3 -IBu tools/gfctl/lab/kvm_staging/qualification.py stage --inactive-readiness`.
Supply the read-only artifact token only to the inputs step, not the stage.
Stop if fixed fixture inputs have expired, isolation is unavailable, or anything
is ambiguous. Do not copy disks, keys, state, logs or credentials to an artifact
or redirect output around the bounded transcript.

The new lane reruns the previously qualified native F stages on fresh synthetic
A/B/C. It then reconfirms A's exited hypervisor pid, original protected disk inodes
and tap hold; and B's delivery hold and C's empty sink. The local B bridge invokes
the installed CLI at the actual restore operator UID and compares its exact
status to the already pinned SSH role. A distinct read-only worker child obtains
the stock durable claim and B receipt under the real owner. The root B helper
derives a typed primary fingerprint (only metadata/digest) and current H proof;
it never passes primary bytes or a raw descriptor to any child. C independently
requires its previously signed F record and the fresh site-fence statement and
uses a distinct nonexported promotion key for this one inactive view only.

The root B mount helper uses a new private mount/net namespace and the fixed
read-only volume, checks all read-only mount flags, then permanently drops
real/effective/saved root and supplemental groups to the installed worker.
It uses neither a Docker/app startup nor an unprivileged user-namespace
fallback. Root verifies the original baseline and live B status after the
child exits and confirms that no mount propagated. A deliberately invalid
authority is refused before the one-shot latch. The accepted grant and latch
cannot be reused. After a stock worker restart, only historical readback is
allowed. Typed public output contains only bounded non-secret proof facts.

Local tests exercise the real unprivileged synthetic SQLite/GIF namespace
component, both cryptographic purposes, exact new branch gating, bounded
private/ready receipt pairing and sanitization. The cross-UID native root mount,
real installed B console/SSH, C signer and hypervisor custody must still pass
together in the new KVM run; do not infer them from the local component tests.
This lane has intentionally false `stock_stage3`, `app_private_smoke`,
`complete_D05`, `application_activated`, `writer_lease` and route-release facts.
