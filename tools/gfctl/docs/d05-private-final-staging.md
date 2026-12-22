# D05: stage a final copy on private lab B without any writer action

This increment follows the independently enrolled private move claim. The claim
alone still authorizes only its receipt. Before starting a single staging job,
an independent site authority must sign `stage-authorization.json` using the
already enrolled physical authority key. Publish the exact record and detached
signature on B under the fixed root-controlled private-move directory. The
purpose is `restore-exact-final-to-fresh-private-volume-no-activation`, and the
signature binds the exact receipt hash, move plan, actor, B boot and volume,
authority epoch, rehearsal H, final F and fence/cold-point digests. The original
storage signature and hash-chained physical evidence remain mandatory. No
client-supplied path, backup ID, repository, credential, or signature is accepted.

The enrolled restore operator can submit a private data-only job with
`gfctl-v2 offsite stage-private-move --request-id <reviewed-request> --confirm <approved-plan-digest> --json`.
A valid grant is separate from the claim and must still be fresh before
dispatch, extraction, publication and verification receipt. A site with an
inventory scan that exceeds the signed validity must reconcile without
rerunning. Do not extend validity by relying on an old claim or client retry.
Ordinary `offsite restore` selection remains the unchanged enrolled H.

The installed worker records one intent using a stable request ID derived
from the claim, not from the stage grant. Re-signing the grant cannot reissue an
existing job. It uses the existing independent repository checks and
private-data materialization. The new data and audit evidence stay on B in
separate worker-only paths. No committed result is used to configure Docker,
restart GF3, modify routes, touch the active database, deliver anything, or
transfer a writer lease.

Use `gfctl-v2 offsite private-move-status --request-id <reviewed-request> --json`
after a disconnect. An accepted intent is not proof of data. `PRIVATE_STAGED`
requires a matching worker receipt and a new read of the sealed raw archive
and private copy. Readback is historical and does not restore authority after
expiry or reboot. When the receipt is incomplete, absent or mismatched, report
`RECOVERY_REQUIRED` and never rerun the effect, even when some files exist.

The external site authority still needs to provision this interface and connect
it to the controller using the fixed B restore role. Withheld-writer LAB tests
must exercise actual Ubuntu, physical source fencing, pinned private F
materialization and late or lost acknowledgement before considering promotion.
The destination-volume promotion and exclusive writer lease remain separate
work, and this result cannot be labeled a completed move.
