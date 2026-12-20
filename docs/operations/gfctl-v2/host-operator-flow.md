# Public host workflows (package 09)

**Scope:** disposable, synthetic lab only. No automatic discovery and no default host. A command
returning an OperationPlan, even with exit 0, did not install, restore, move, fence, or contact a VM.

```text
gfctl bootstrap --host lab-a --scenario new
gfctl bootstrap --host lab-b --scenario disk-loss
gfctl migrate --from lab-a --to lab-b
```

The supported scenarios are exactly `new`, `disk-loss` and `planned-move`; the last one on a
single-target bootstrap prepares the **private target**, not a cutover. The older migration spelling
`--host lab-a --target-host lab-b` is equivalent. Unknown, contradictory, repeated, incomplete,
same-VM or irrelevant selectors are rejected; there is no `wipe`. Example profiles never open
inventory or execute. Missing evidence is displayed as UNKNOWN/blocked, not a successful check.

## Controller and approval

On Windows, run the three read-only commands directly, or in your established dedicated Linux
controller terminal. For an execution, open the **already authorized isolated Linux controller**
in Windows Terminal. Do not select the workstation WSL distribution, Docker context, production
SSH config or a general server as a substitute. Run the operator command as the **unprivileged**
qualified controller user. No global installation is needed on Windows. The controller must
already have the reviewed package and Ansible code: either its matching checkout or root-owned
`/usr/share/gfctl-lab/bootstrap/{controller.py,installed-lab.yml,roles,callback_plugins}`, and
the separately verified, fixed, root-owned Ansible executable.

Append `--controller-dir PRIVATE_INVENTORY` to **review** an operator-owned local directory
(0700), containing only disposable inventory; fixed paths are `lab-a/proof.json` and
`lab-b/proof.json` and per-host `id_gfctl_lab`. Host directories are 0700, files 0600, no
links, network mounts/mapped Windows drives or shared credentials. Do not put keys in a repo,
evidence ZIP, chat, shell argument or approved plan. Each short-lived console proof extends the
format in [bootstrap.md](bootstrap.md) with the independently supplied, stable `installation_id`
(canonical lowercase UUID, **not** per-operation `run`), `volume_id` (`vol-` + 32 lowercase
hex chars) and the immutable image digest. The target artifact list must pin the exact signer-verified
`installed-manifest.json` from read-only offline media. Disk-loss and planned target preparation require
`backup_manifest_sha256` for the actual independent backup. These values must match observations
from the provisioned guest; a JSON declaration is not a qualification run.

For a move, both console receipts must pin the same external `fence_authority`
(`fence-` + 32 hex chars) and `host_driver_sha256`, with distinct UUIDs, installations, volumes,
forwarded loopback ports and pinned synthetic host keys. The plan binds both receipt digests;
the selected rehearsal point is **not** a substitute for the final fenced point. The external
two-VM controller is distinct from the guest systemd command service.

TTY review shows identity, disk, backup, image, effects, risks and expiry. It never implicitly applies.
A **new** `--apply --request-id RID` invocation in a TTY asks the operator to type the full digest
of the plan on that screen. To use a previously reviewed plan, on the **isolated Linux controller**
(use a private working directory and an operator-selected, non-reused RID):

```sh
umask 077
gfctl migrate --from lab-a --to lab-b --controller-dir "$lab_inventory" --json > review.json
# A separate operator reviews the complete document; approves this exact consent.review_digest.
gfctl migrate --from lab-a --to lab-b --controller-dir "$lab_inventory" --apply \
  --request-id "$approved_request_id" --confirm "$approved_review_digest" --json < review.json
```

The same sequence works for `bootstrap` with its exact host/scenario. Do not derive approval
automatically by piping the plan into the next command. The controller recomputes identity, intent,
expiry, receipt and program hashes. Plans last at most ten minutes or the earliest evidence expiry,
whichever comes first. The durable ledger claims each host and request before dispatch. A retry of
a still-valid completed identical request returns its recorded result, not a second invocation;
uncertain/interrupted state locks both endpoints, and a request-ID collision is blocked. Do not erase
the ledger or reuse a new ID to get past a recovery state; independently reconcile each named host
and all evidence before any repair.

## What counts as an effect

- Low-level standalone `controller.py` retains **stage/inspect only** by default. It is not the
  full install command and its roles succeeding is not an installed receipt.
- Public bootstrap binds and invokes only `installed-lab.yml`, with the exact guest identity and
  immutable image, not the staging playbook. It requires a successful Ansible exit **and** exactly
  one callback receipt proving the matching host, run, stable disk/installation, 64-hex container,
  image, socket, v2 generation, private/proxy health and approved public plan digest. Lost, malformed,
  duplicate or unrelated receipts mean RECOVERY/unknown, not success.
- A planned move is sent only to a **separately independently qualified** root-owned, non-writable
  fixed executable `/usr/libexec/gfctl-lab/host-operations-v1 apply-reviewed-move`, never an
  operator-supplied command. Missing driver, hash pin or independently signed dispatch admission
  appears in the plan's policy blocks and prevents dispatch. Installing an executable with this name does **not** constitute qualification;
  it must control and independently verify fencing of the actual pair. This software does not turn a
  single-host SQLite model, loss of a source connection, or a staged B into a successful move.
- Its stdin is one bounded JSON envelope: protocol=1, approved plan, request_id and private controller
  inventory directory. It must return a bounded receipt matching both VM UUIDs, both volumes,
  authority, request, final fenced backup and ordered checkpoint hashes. Each hash must match a
  real 0600 file `host-evidence/RID/STAGE.json` beneath that private inventory and a sibling
  `STAGE.sig` from the independently enrolled site authority. See [Independent move authority](independent-cutover-admission.md)
  for the root-controlled admission, signed checkpoint chain and required physical dependencies. Stage records bind
  the identities, approved plan, timestamp, and the observation map checked by
  `gfctl.adapters.qualified_hosts.read_move_records`: private target; independently stopped old
  writer/sender; verified final backup; verified target DB+media; old route/reboot denied; durable
  WRITES_MAY_RESUME before enabling target; single new writer/sender; independent committed row
  and exactly one local delivery. No raw keys or business data are passed to chat/UI. A missing
  file, 503/lost response, inconsistent witness, unknown write boundary or repeated ID is **not**
  permission to fail over or switch back.
- Success of unit/contract tests is not real installation, restore, independently fenced cutover,
  Ubuntu-version qualification, or production readiness. Preserve unverified rows as BLOCKED.
