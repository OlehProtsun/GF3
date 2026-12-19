# gfctl v2 implementation progress

- Branch: `gfctl-v2` (local only).
- Baseline: `610ba19eab2b342cd24775ee5290d70e1a39be00` (verified GitHub PROD2 tip at creation).
- Clean isolated Git worktree. The user's dirty development checkout is not the work area.
- Scope: synthetic and local only, no production connectivity, publication, workflow dispatch, provider calls, global Docker changes, or legacy removal. No stale evidence is a PASS.
- Existing GF3 orchestration: inspect planned commands before execution. Never use a plan entry that reaches an unverified Docker daemon, live host, external delivery service or writable real data source.

| Package | Owner / dependency | Status / next evidence |
|---|---|---|
| 01. Private backup permissions | Backup and bootstrap; isolated paths first | In progress; validate creation and failure paths. A real foreign-UID proof requires an isolated Linux target. |
| 02. Backup, offsite, DR | Backup package plus isolation | In progress; synthetic SQLite/GIF and independent restore. |
| 03. Versioned tool | Core packaging | In progress; check compatibility and rescue. |
| 04. Core, CLI, journal and worker | Core; before cross-module proof | In progress; verify CLI and durable write boundary on synthetic records. |
| 05. EF policy and startup roles | Migration and app seam | In progress; EF inventory and data/suffix invariants. |
| 06. Release and one image | Release verifier; Core + EF + Backup | In progress; local fixture proof, no registry writes. |
| 07. Monitoring/doctor | Monitor; shared readers | In progress; sanitized local telemetry and synthetic alerts. |
| 08. Textual TUI | TUI; CLI adapter | In progress; DEMO, 16+3, keyboard and fallback. |
| 09. Bootstrap and move | Backup/bootstrap; verified manifest | In progress; require isolated VM before system effects. |
| 10. Regression/evidence | Root; all modules | In progress; add local profile, inventory and real/simulated/blocked evidence. |

Initial environment: Windows development checkout, Python/.NET/Node/Docker clients present. A dedicated disposable VM with its own Docker daemon has not been verified. No system-changing test may run until such an environment is verified and disposable. The workstation's Docker context list alone is not isolation evidence.

Resume: inspect only this worktree's branch/diff, then check active scoped test processes and the evidence matrix before restarting verification.
