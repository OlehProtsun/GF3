# gfctl v2: local review guide

**Status: development and disposable laboratory only.** This branch does not install or activate production control, does not remove legacy tools and does not use a production profile. The existing `PROD2` path remains authoritative. Never point a test at a host or working tree you did not explicitly create for the test.

[R4: Ukrainian operator guide, disconnects and transition gates](R4-operator.uk.md)

## Entry points

- Python package: `tools/gfctl/pyproject.toml`, Python 3.11 or newer. The core requires no dependency beyond Python. Optional Textual is locked separately where the TUI dependency proof is described.
- From the worktree root on Windows, set `PYTHONPATH` to the absolute `tools/gfctl` directory and run `py -3.11 -B -m gfctl help --json`. A read-only, non-TTY status is supported independent of Textual; a missing/unknown signal is a distinct, non-green state.
- With Textual available in the isolated environment and a real terminal, run `python -B -m gfctl demo`. DEMO is deterministic in memory; it accepts no host options and does not connect to a daemon. The source also exposes `gfctl` and `gfctl-rescue` package entrypoints.
- `gfctl lab init` requires an explicitly named existing local parent. It creates a fresh private synthetic directory, prints its exact identity and refuses to guess a location. Reuse that exact directory with `--lab`; never supply a normal GF data path. `--service` is a separate, fixed Linux lab channel.
- `status`, `doctor`, `drift`, `ops attach` and the rescue reader do not perform a release. `plan` is not `apply`. A mutating command cannot accept a random environment, object path or command string; its prerequisites include the exact reviewed plan, digest and a stable request ID. Operations that lack a verified adapter are blocked, not simulated as production success.
- See [local verification](verification.md) and [implementation progress](PROGRESS.md) for executable checks, restrictions and evidence.

## Component and trust map

| Area | Source and assumptions |
|---|---|
| CLI, contracts, coordinator | `tools/gfctl/gfctl/{cli,contracts,core}`. Local schemas distinguish app, package, protocol and record versions. Intent is persisted before crossing an effect boundary. A repeated request returns the same committed operation or an ambiguous-effect hold; no external exactly-once claim. |
| Narrow Linux boundary | `tools/gfctl/gfctl/adapters/channel.py` and `deploy/bootstrap/roles/gfctl/` describe a fixed local socket and a synthetic unit. This does not grant the TUI root, Docker socket or arbitrary commands. Service/VM proof is separate from tests of the fixture engine. |
| EF evidence and boot roles | `GF3.WebApi/Infrastructure/Gfctl{EfCatalog,V2Startup}.cs`; data access options are shared with normal startup. Legacy is unchanged by default. The opt-in v2 startup requires a matching schema and refuses pending migrations; the explicit runner is separate, and locked/unknown state never triggers lock removal. |
| Backup and recovery | `tools/gfctl/gfctl/core/{backup,dr_lab}.py`. Format-tagged packages distinguish older database-only copies from complete or fenced copies. A Restic upload receipt is not a restore receipt. No provider credential or external delivery exists in a test. |
| Release proof | `tools/gfctl/gfctl/core/release.py` and laboratory adapters. A simulated trusted issuer is not a production attestation authority. The future dedicated artifact path does not install a server, and the app candidate cannot bless its own migration policy. |
| Telemetry and interface | `tools/gfctl/gfctl/monitor*.py` and `tools/gfctl/gfctl/tui/`. Local snapshots carry source/quality/time, bounded history and strict separation between DEMO and host view. |

## Non-production failure rules

- Missing artifact, changed inputs or unknown approval: do nothing to the active writer.
- An unresolved intent, unproven fence or failed durable write checkpoint: report recovery required rather than rerunning or restoring an older DB.
- After `WRITES_MAY_RESUME`: preserve possible newer data. Historical backup is not a safe automatic rollback.
- A real operating-system reboot or UID test is credited only to an independently identified disposable VM with no production routes. Such proof is not interchangeable with actual Docker/Ansible integration.
