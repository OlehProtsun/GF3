# Same-host stock release ownership (qualification required)

This adds one opt-in control plane on a host that already runs the **managed stock
v1** release. It does not import disposable LAB authority, establish a new host,
move a volume, change the application writer at activation, or use offsite.
Do not install or activate it on a live host on the strength of the component
tests. No installer step automatically provisions this control.

## Scope

- Known normal v1 operator routes: menu [11] → pinned stock preparer → pinned
  release engine, the same preparer's [13] rehearsal if installed, and direct
  calls to the pinned release program for deploy, database maintenance and code
  rollback. The same lock order is used throughout: existing
  /var/lib/gf3-deploy/gfctl-prepare.lock, then
  /run/lock/gf3-prod-deploy.lock. The direct engine holds the second lock; it is
  refused if another enrolled operator request owns the release control.
- Optional v2 operator mutation: the same stock preparer for **one exact
  approved PROD2 SHA**, with the original canonical CI, protected runtime
  config, readback, cutover, backup and interactive confirmations. The engine is
  not LAB. Stock migration policy still applies: unsupported migrations and
  tooling paths are still refused. This implementation is not generic
  automatic-migration authorization.
- Return only transfers the tool's release-control owner. V1 menu and settings
  are unchanged. This is not application rollback. V2 rollback, backup, file
  cleanup and host management are **not** authorized by this contract. The
  currently installed Guard, Certbot, backup schedules and application continue
  under their existing arrangements. Certbot and Guard use the existing shared
  deployment lock, not the operator's owner token.
- The deployed menu and root environment are host-local, not included in the
  repository. Before enabling the gate, inventory the actual menu, aliases,
  sudo/SSH access, timers/cron, included scripts, and any maintenance or
  recovery copies. Known release mutators must all resolve to these installed
  checked entrypoints. An unknown or alternate writer is a blocker, not an
  assertion to add to a review JSON. A root administrator can explicitly run
  commands outside any cooperative application contract; the handoff does not
  try to sandbox root.

## Provisioning boundary

Root-owned, separately reviewed inputs are required. Obtain the exact relevant
files from a reviewed commit and compare their bytes against an out-of-band
package manifest. In particular, do not trust a bundle to issue its own review
or assume a matching filename means a stock engine.

- Fixed gate module: /usr/local/libexec/gf3/gf3_same_host_control.py; the two
  installed libexec release files must contain these hooks. Bind the actual
  host-local /opt/gf/ops/gfctl, installed preparer, engine, maintenance module
  and control module in the review. No installation or return operation here
  replaces the menu, service units, or legacy approval configuration.
- Fixed root-only review: /etc/gfctl/same-host-release-review.json, mode 0600:
  integer schema=1, engine=gf3-stock-same-host-release-v1,
  machine_sha256=SHA256 of the UTF-8 bytes of the literal
  gf3-same-host-release-v1: prefix plus the local trimmed 32-hex machine ID,
  source=reviewed 40-hex source commit, sha256 mapping exactly the five named
  keys (menu, prepare, engine, maintenance, control) to their verified
  byte hashes. Independent root trust is required; the regular installer,
  operator client, and LAB reviewer cannot create it.
- Fixed root-only initial journal: /var/lib/gf3-deploy/gfctl-same-host-control.json,
  mode 0600, fields kind=gf3-same-host-control-v1, review=SHA256 of the
  canonical review JSON (sorted keys, compact separators, ASCII, no newline),
  generation=0, owner=v1, active=null, requests={}. Initial commissioning
  initializes it exactly once under both pre-existing locks, after confirming
  the reviewed v1 entrypoints, absence of an unfinished release, and actual
  incumbent health. It must not be re-created after a missing/corrupt state.
  There is no reset/override CLI.
- Any one of the gate module, review or journal in the protected installed
  locations opts the stock guarded mutation paths into this contract. If a
  required file is missing, untrusted or inconsistent, there is no fallback to
  the other tool. Never remove these files to clear an unknown operation.
  Preserve the existing lock inodes and mode policy. Hook deployment itself
  needs a dedicated, authorized maintenance window and real v1 rehearsal; the
  optional gate and its complete preverified inputs belong to that same
  installation transaction. An unreviewed alternate stock binary is not used.

## Entry points for a qualified synthetic fixture

With those conditions met, the root-local CLI uses python3 -I and the fixed
libexec paths. Deploy and each ownership change require a **different** 32-hex
request ID, not a reused stock job or test ID. Replace all placeholders only in
an isolated v1-like fixture until the integration is separately approved.

    /usr/bin/python3 -I /usr/local/libexec/gf3/gf3_same_host_control.py status
    /usr/bin/python3 -I /usr/local/libexec/gf3/gf3_same_host_control.py plan activate-v2 --request <id>
    /usr/bin/python3 -I /usr/local/libexec/gf3/gf3_same_host_control.py apply activate-v2 --request <id> --issued <plan-issued> --confirm <plan-digest>

A plan is scoped to the current owner, complete journal head, generation,
reviewed tools, boot, read-only healthy existing GF3 release, topology and
container identities. Stock health checks use already-resolved Docker local
state and HTTPS at loopback; the ownership transaction never opens the
application database or performs a fetch. Inspect the result before manually
passing its digest. Only the private control ledger is replaced atomically.

    /usr/bin/python3 -I /usr/local/libexec/gf3/gf3_same_host_control.py plan deploy --request <new-id> --target <reviewed-sha>
    /usr/bin/python3 -I /usr/local/libexec/gf3/gf3_prepare_release.py --same-host-deploy <reviewed-sha> --request <new-id> --issued <plan-issued> --confirm <plan-digest>

The stock preparer still requires a genuine TTY and its normal stock operator
confirmation. There is no additional sudo, socket or TUI mutation surface in
this change. Access should not be given via a generic root command wrapper.
Deploy needs positive checks in the existing engine to finish; a decline or
already-current release is recorded as no live intent, not a deployed release.

    /usr/bin/python3 -I /usr/local/libexec/gf3/gf3_same_host_control.py status --request <id>
    /usr/bin/python3 -I /usr/local/libexec/gf3/gf3_same_host_control.py plan return-v1 --request <new-id>
    /usr/bin/python3 -I /usr/local/libexec/gf3/gf3_same_host_control.py apply return-v1 --request <new-id> --issued <plan-issued> --confirm <plan-digest>

The same request can be read after reconnect but cannot launch a second
operation. A stock child inherits the actual prepare lock across parent loss.
An unresolved journal entry continues to block ownership change after a
process exit or reboot. No live-intent failure or ambiguous operation is
cleared by this tool, even if a lock is free. Preserve the journal and use a
separately reviewed stock recovery procedure with independent health, release
and data evidence. Do not retry by changing the request ID. Recommissioning
and reconciliation are not provided here.

## Qualification limits

Local tests use true Linux flock between unrelated processes, atomic inode
replacement and inherited open-file descriptions, with synthetic application
protection checks and the stock preparer entry point. They are not a physical
production-shaped deploy, a TUI acceptance run, or evidence that the actual
host-local v1 menu's cleanup/management helpers share this gate. Before live
consideration, prove the actual Ubuntu v1-like profile's supported paths,
including one canonical green, pinned production-shaped test release,
unsupported target/health/overlap refusals, reboot and SSH loss, installed
observer/backup separation, and independently reviewed recovery. A successful
fixture is not production approval.
