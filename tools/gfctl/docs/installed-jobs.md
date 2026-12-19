# Installed service jobs in a disposable GF laboratory

This is an implementation and a qualification recipe, **not installation or production evidence**. Never select a production host, Docker socket, address, environment or volume to run it.

## Identity and permissions

Only a pre-enrolled Ubuntu VM with matching root-owned provisioner and service registries may run the worker. The machine ID, independently witnessed run, instance, VM UUID and operator roles must agree. Old fixture journal directories are rejected. The journal must be initialized once in the exact private runner-owned directory; partial/preexisting alien state is not initialized. No business rows are created. The socket is systemd-owned, mode 0660; each connection must also pass SO_PEERCRED and the root-controlled role map. `view` may observe; `operate` controls the pinned app and can start the bounded health observation; `backup` and `restore` are distinct. The operator never receives a shell command executor, Docker socket or generic sudo.

`gfctl --service dashboard` uses installed capabilities exclusively. `gfctl demo` is in memory; explicit `--lab` uses fixtures; a plain status observer is read-only. Neither a disconnected socket nor missing independent evidence switches to a fixture.

The app adapter accepts only fixed app-service verbs with a short command deadline and an independent fresh runtime receipt including exact image, container identity, startup incarnation and both health probes. The existing Nginx, maintenance, cleanup, power and deploy fixture actions are **not** authorized installed operations. Missing capabilities stay unavailable. The observed health series is intentionally a *read-only* workload, not an assertion that a long deployment/reboot was tested.

## Asynchronous lifecycle

Each plan is issued by the daemon, bound to actor, target, live evidence and policy, expires in five minutes and is single-use. The first request durably records an intent before any external effect; the caller receives a stable operation ID. A duplicate with exactly the same request ID, body and actor observes the same job; different content is denied. State/role are rechecked under the same guest legacy host-change inode and stage locks. Long work does not run in the request handler. The unique service executor owns its bounded pool (two active jobs; eight bounded short connections). Upon restart it only reads back interrupted work: corroborated results can be reconciled, otherwise RECOVERY_REQUIRED blocks conflicting new effects. There is deliberately no exactly-once promise for an external system.

Separate client/frame budget (12 s timeout, 32 KiB envelope); service app command (90 s), subsequent health window (35 s with bounded observer subprocesses); read-only watch job (26 observations, five seconds between scheduled samples). External restore/offsite backends have their own stage limits. The default worker is AF_UNIX-only: a remote offsite action must not be reported validated or needlessly enable broader network access. The old 120-second per-connection unit no longer owns any job.

## Operator commands

- `gfctl --service --json ops show <operation-or-request-id>`: latest checkpoint only.
- `gfctl --service --json ops attach <id> --after 0 --limit 7`: one bounded page. Continue from `next_cursor` while `has_more`. Valid range 1–20; oversized details explicitly omitted. `gap` is distinct from an empty page or normal interleaving across jobs; never skip silently. Journal corruption is a recovery error rather than a stream gap.
- `gfctl --service --json ops attach <id> --after 0 --limit 7 --follow --wait-seconds 180`: bounded NDJSON pages and read-only reconnect. Duplicate requests need not be resubmitted to follow an operation. Expiry or a disconnect preserves the cursor; resumption is an explicit new invocation. Standard interactive attach follows by default. Exit 7 denotes partial/no result and 6 denotes recovery.
- `gfctl --service --json ops list`: last 20 job heads. History and progress in the installed TUI use the same journal, bounded pages, and current-source capabilities.

- `gfctl --service offsite verify --backup-id <id>` requests an independently verified remote-copy plan; `offsite restore-plan --backup-id <id>` prepares restore to a new volume, and `offsite restore --confirm <digest> --request-id <id>` submits the exact immutable plan on stdin. These actions have distinct roles and do not infer a successful application restore from a repository check.

## Required independent guest evidence

Use independent host console/VM identity and a verified running GF3 plus its root-controlled observer. In an operator SSH session, run `python -I qualify_installed_watch.py send --expected-disposable-run <run> --request-id <new-id>` with the installed GF package available (the root verifier can stage this reviewed script). It deliberately drops the initial reply, then verifies that an exact duplicate receives the same operation. Close this SSH session. In a separate operator SSH session run the same command with `verify`: it requires one operation, >20 ordered events without loss or duplication, 26 actual observations, and a span >120 real seconds. Save both outputs and independent observer/controller evidence. If installation, credentials, isolated network or the independent observer is unavailable, report **BLOCKED**, not a pass. Unit progress callbacks and Textual pilots are never evidence that a guest or production service changed.
