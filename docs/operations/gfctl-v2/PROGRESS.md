# gfctl v2 implementation progress

- Branch: `gfctl-v2` (local only; no upstream configured for this branch).
- Baseline: `610ba19eab2b342cd24775ee5290d70e1a39be00` (verified GitHub PROD2 tip at creation).
- Clean isolated Git worktree. The user's dirty development checkout is not the work area.
- Scope: synthetic and local only, no production connectivity, publication, workflow dispatch, provider calls, global Docker changes, or legacy removal. Stale or skipped evidence is not a PASS.

| Package | Result and still-required evidence |
|---|---|
| 01. Private backup permissions | Private capture, restore identity and synthetic permission inventory built. A native offline Ubuntu guest denied a foreign UID access to a private fixture journal/state. Full existing-backup and three-principal Ansible installation proof deferred. |
| 02. Backup, offsite, DR | Real local Restic roundtrip with exact EF90 and a referenced GIF verified by the native GF private restore verifier. Same disk, no external backup provider and no real-host RPO/RTO claim. |
| 03. Versioned tool | Core wheel, optional Textual lock, clean offline install, independently restored package slot and standalone rescue. |
| 04. Core, CLI, journal and worker | Durable-intent and duplicate-request logic built. Native Ubuntu systemd-powered reboot of a fixture Engine verified; actual installed channel, Polkit and remote SSH not claimed. |
| 05. EF policy and startup roles | Immutable Hero plus independent current candidate extraction. Real EF transitions qualify from 89 to 90 and through an independently compiled 100-migration synthetic chain. Full disposable Docker qualification deferred. |
| 06. Release and one image | CLI-staged, exact same offline synthetic OCI digest used without rebuilding; post-write public-health fault retains new record. Future protected pipeline templates inert, no remote publish capability executed. Real GF Docker cutover deferred. |
| 07. Monitoring/doctor | Synthetic monitoring, drift and local alerts; short Windows measured 0/1/3 headless viewers. Three matched 15-minute profiles finished with no surviving viewers; no SSH wire measurement. |
| 08. Textual TUI | Windows TTY demonstration and 35 final renders across base and reviewed states; 30 focused TUI tests. No real SSH/TLS performance claim. |
| 09. Bootstrap and move | Offline controller and Ansible role validation, synthetic restore/move scenarios; no actual guest Ansible play or two-host handover. |
| 10. Regression/evidence | Dedicated local Python profile, frontline coverage from component suites; exact reviewed combined profile passed (161 pass, one Windows skip); .NET full baseline and final-source focused C# passed. Frontend full unit/lint/build and loopback smoke complete. |

The large benchmark and the test runner evidence are ignored runtime outputs, not Git artifacts. Before resuming, inspect the branch and active check IDs; do not start a duplicate test. Baseline push CI #276 is a result for the merged PROD2 base, not qualification of this branch. See [verification](verification.md) and [transition plan](transition.md).

Final reviewed source: "af21b166d3e8a3891902a0b1d83c5b755cd73943". See [R01-R09 acceptance and final T01-T15 results](RESULTS.md), including exact review run, benchmark scope and remaining installation gates.
