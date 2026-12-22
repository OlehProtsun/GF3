# D05: installed LAB private-final-copy claim

This is a destination-only admission step, not a cutover recipe or approval to
change a live server. It performs no Restic call, restore, database write,
container action, sender action or lease change. The only write is the installed
B service's private claim receipt. The ordinary restore selection, both makers'
enrollment, gfctl v1, and all writer restrictions are unchanged.

- The existing rehearsal point H remains pinned; its installed lab-B receiver
  identity and the independent storage enrollment must still be valid.
- With its separate fixed console, an independent LAB orchestrator must first
  provision a narrow root-owned pending reservation on B. Pin the exact move
  request and approved plan digest, enrolled restore UID, boot, both enrolled
  installation/volume identities, H, driver/admission and authority epoch. The
  physical public key and its signed admission must match the controller's
  already approved physical fence. The separately protected storage recovery key
  is not the physical key. No private key belongs on A or the application worker.
- Publish the exact physical stages private-target verified, A writers and
  senders externally fenced, and cold source point independently verified. B
  accepts only the complete ordered, hash-chained signed stages from that
  request. The separately signed storage record binds precisely that distinct
  full-dr point, with the same H source and storage identities and release and
  an expiration at most 30 seconds after issuance. All inputs are read from
  fixed root-controlled files (see cold_selection_claim.py); prepare these
  atomically on the separately controlled console, never by the operator CLI.
  A file change/removal or runtime identity change refuses the claim.
- The enrolled restore operator can call
  `gfctl-v2 offsite claim-private-move --request-id <reviewed-request> --confirm <approved-plan-digest> --json`.
  No backup ID, supplied JSON, endpoint, path or signing key is accepted. A
  successful command records one claim on this B installation. It contains only
  identifiers and evidence digests, not a usable selector or writer permit.
- If the response disconnects, use
  `gfctl-v2 offsite private-move-status --request-id <reviewed-request> --json`.
  This readback is historical, not reauthorization, including across service
  restarts and B reboots. An existing or uncertain latch cannot be discarded,
  replaced, retried, or reset by either command. No client may re-run the claim
  after lost acknowledgement. Do not copy the destination's worker ledger
  through the GF3 data restore. A fresh independently enrolled B is needed for
  a new attempt; there is no automatic teardown or source reactivation.

The current installed host driver runs the standard bounded restore channel, so
this isolated step is not automatically dispatched by the whole move. A future
consumer must reference the one-use claim in its own durable job, re-check
current independent authorization and no-writer state before any restore, and
allow only a private volume. Publication, the staged-primary invariant and the
separate durable exclusive writer boundary remain independent gates. Ordinary
`offsite restore-plan` and `offsite restore` never resolve this claim.
