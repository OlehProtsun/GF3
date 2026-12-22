# D05 native private-stage stimulus, not a cutover

The companion workflow is push-only, on the one disposable branch
`codex/gf3-r4-d05-native-stage-1222`. It accepts a fresh GitHub-hosted Ubuntu 26.04
KVM runner and run attempt 1 only. Before pushing the reviewed LAB history, make
the unchanged local product commit `71632ff4605445c23cda551acc5f5c0351d82587`
reachable via the separate exact product ref `codex/gf3-r4-d05-stage-product-71632`.
Do not open a PR or use a release, PROD2 or another LAB branch. The workflow
checks out the full product hash, not the product ref's moving head, and checks
the independently rebuilt wheel hash pinned in `wire.py`. If this commit or a
fixed authenticated fixture is unavailable or expired, stop. Do not obtain data
from a live server or substitute a new source, branch, credential or workflow.

The existing authenticated synthetic input collector and network and disk
isolation are prerequisites. The preparer reuses the SHA-pinned media setup and
adds only two fixed recovery-test scripts to the isolated CD. It never uses the
earlier success/failure harness as a shortcut for the new negative and positive
stage admissions. No external storage, secrets, old application writer or real
site route is needed.

1. Boot the three existing disposable roles A/B/C. Rehearse H on actual B via
   the existing pinned SSH restore peer and verify the data on a private B
   disk while A is still writable. The health witness is that recovery
   receiver and sealed H, not a GF3 application health result or an active writer.
2. Enroll a narrow, root-owned B reservation and trust keys. The site signer
   is retained on the KVM controller; C generates and retains a separate
   storage signer. Software installation still uses the original pinned LAB
   signing key. Physical source and old-delivery gates are independently
   tested after A reboots with its data disk hardware read-only, before the
   distinct cold backup is captured. Original A is then powered off with
   its disks and route put under the existing hypervisor fence.
3. C independently verifies actual Restic inventory and every F member.
   Only after that verification does C issue a fresh signed F record. B
   checks the first three linked physical attestations and storage signature.
   The installed restore role must refuse staging both before a claim and
   again after a claim without the separately issued site stage grant.
4. Send one fixed `stage-private-move` through the real pinned B SSH role.
   Follow only `private-move-status` to actual private media and SQLite readback,
   then check a new connection after restarting the isolated worker. The
   byte and inode identity of H and the primary sentinel must not change.
   B must not boot GF3, acquire a writer lease or send to C's isolated sink.
   No backup is pruned, deleted or rewritten.

The existing input artifacts are read-only fixture sources and are not uploaded
again. Neither operation logs, disks, databases, fixtures, account passwords,
private keys nor a warmed cache are published or retained as new GitHub assets.
The collector's output is discarded; the native worker pipe publishes only
known phase codes and an exact size/type-constrained `GFCTL_D05_LAB_RECEIPT`
when the process succeeds and there is exactly one fully verified receipt.
A failed or ambiguous run exposes a fixed outcome code, not raw diagnostic
output. The artifact read token is passed to the input collector only.

A good run proves a data-only private F stage through the stock installed B
worker from the fixed native LAB controller/console/SSH stimulus. It does not
exercise all eight stages of `gfctl migrate --apply`, an independent production
site controller, promotion of the staged disk, real Storage Box, or a writer or
route handoff. The exact KVM run with this candidate is still required. A
short-lived signed record can expire; that is a failed qualification, not a
reason to extend trust or replay an uncertain effect.
