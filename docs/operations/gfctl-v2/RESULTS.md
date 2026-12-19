# gfctl v2 — local implementation review

**Ready for local review. Not approved for production installation or cutover.** No production access, deployment, remote repository writes, connection to real providers, or CI dispatch was performed for this branch. Existing v1 remains the default. Green PROD2 CI #276 is baseline evidence only.

- Branch: `gfctl-v2` (local only; no upstream).
- PROD2 base: `610ba19eab2b342cd24775ee5290d70e1a39be00`.
- Pre-review integrated baseline: `4f025b8be85bb95e2e3de0054ded626cfcdbbdc0`.
- Exact reviewed code: `af21b166d3e8a3891902a0b1d83c5b755cd73943`. The archive README identifies the final documentation-only commit separately.
- Exact profile: `python -B scripts/agent/check.py gfctl --base origin/PROD2`, run `750c5893e42a45c18cac8250`: 161 PASS, 0 FAIL, 1 native POSIX SKIP on Windows; 85.844 s. The earlier detached review suite passed 160, with one Windows POSIX skip.
- Reproduce the app-free preview from the repository root with the local Textual environment: set `PYTHONPATH=tools/gfctl` and run `python -B -m gfctl demo`. Open the archive's `gallery/index.html` offline to review 35 SVG/text pairs: 16 wide, three compact and 16 additional scenarios. The gallery and test profile identify the same clean source commit.
- See [baseline results](BASELINE-RESULTS.md) for profiling scope; [verification](verification.md) for reproducing checks; [transition plan](transition.md) for prerequisites.

## R01–R09 acceptance

| Finding | Tested behavior |
|---|---|
| R01 | Dashboard/Backups/Logs/Doctor/History reconcile a shared ledger. R16 proves B16; B17/B18 as newer backups and a failed restore do not move the successful-restore pointer. |
| R02 | Post-release rollback names active schema 090, independent compatibility of old image A and final copy F42 distinct from regular B17. Unknown compatibility blocks image rollback; possible writes block automatic old-DB restore. |
| R03 | Current fence, historical write permission and evidence quality are separate across TUI, CLI and journal. Early failure, post-marker HTTP 503 with a preserved real synthetic row, and uncertain journal each have independent evidence. |
| R04 | Shared phase definitions preserve schema/data verification, private health, durable write-permission marker, one writer, ingress and public health order. UI uses the same phase identifiers. |
| R05 | Contextual confirmation displays host, profile, action, plan, exact digest, expiry, regular copy and not-yet-created final copy separately. Cancel-first focus; expiry, target change, double Enter and incompatible profile covered. |
| R06 | Standalone wide/compact/resize cases exercise long identifiers, translated labels, fixed operation status and collapsible navigation. |
| R07 | Deployments and History own contextual results and confirmations. Direct scenario selection remains in DEMO gallery/testing. |
| R08 | Freshness, completeness and result are distinct. Warning scope is named; an expected candidate/active difference is not installed drift. |
| R09 | Schedule interval, newest complete offsite point age and profile RPO are distinct. Offline and stale states remain distinct and non-green. |

## Packages and T01–T15

| Package | Result |
|---|---|
| 01. Private backup permissions | Local permission denial and private backup staging passed; installed three-principal Ansible policy unverified. |
| 02. Backup, offsite and DR | Synthetic Restic/native GF restore passed; no real offsite transfer or credentials used. |
| 03. Versioned tool | Local package, independent rescue and version rollback passed. |
| 04. Restricted worker | Durable intent and fixed-channel fixtures passed. Actual installed socket/Polkit, legacy ownership hand-off and SSH proof are outstanding. |
| 05. EF policy/startup | Eight native synthetic transitions passed; actual GF container ordinary boot remains unverified. |
| 06. Release | Single-digest OCI/loopback release passed. Real GF image cutover with a protected publisher is outstanding. |
| 07. Monitoring | Bounded history/alerts and local Textual measurements passed; WAN/SSH unmeasured. |
| 08. TUI | Reviewed terminal interface and 35 synthetic renders passed. |
| 09. Bootstrap and move | Ansible controller/role validation and synthetic copy were exercised; full real isolated two-host bootstrap/move not run. |
| 10. Regression/evidence | Exact local gfctl, baseline app suites, verified local ZIP manifest. No hosted CI or full isolated browser matrix for this branch. |

| Test | Result and boundary |
|---|---|
| T01 | PASS: versioned contracts, validators and CLI JSON envelopes. |
| T02 | PASS: offline package, rescue and package rollback; installed host parity not run. |
| T03 | PASS: foreign UID denied private fixture state in offline Ubuntu guest. Native Windows POSIX test skipped; full installation ACL parity not run. |
| T04 | PASS: real native Restic restore of fresh synthetic EF90 SQLite plus referenced 42-byte GIF; private readiness and no workers; 12.953 s restore, 25.187 s upload + restore on a single disk; no service RPO/RTO claim. |
| T05 | PASS: native EF transitions 89→90, 90→91, 91→92, 89→92, 92→102, 102→152, 90→190, 190→190; old rows/media preserved. |
| T06 | PASS native readiness/runner checks; BLOCKED full GF Docker qualification with pending-migration ordinary startup. |
| T07 | PASS local same-digest OCI and provenance fixture; real protected issuer/publisher and registry not exercised. |
| T08 | PASS local client conflict, duplicate and consent fixtures; installed SSH/systemd/Polkit channel and v1 ownership handoff not run. |
| T09 | PASS offline Ubuntu fixture reboot with durable intent and replay prevention; actual installed SSH disconnect not run. |
| T10 | PASS injected bytes/inode pressure, SQLite and loopback failures; full physical disk and actual GF ingress daemon not used. |
| T11 | PASS real synthetic row after durable marker survives public 503, with automatic old-DB restoration refused. |
| T12 | PASS reviewed Textual suite (30/30 focused, included in combined suite) and 35 independent synthetic renders; no production host used. |
| T13 | PASS measured Windows same-machine Textual, not a Linux host or SSH/WAN qualification. See measurements below. |
| T14 | PASS offline restore and ownership model; BLOCKED real two-VM Ansible/Docker new-host service restoration and proof of one active writer. |
| T15 | PASS accessible local suites: full .NET 2,222/2,222 (1,555.30 s), exact final C# focused 19/19, frontend 1,823 pass/1 skip (584.82 s), lint/types/build clean, loopback Playwright 13/13 (110.61 s), agent checks 96/96, browser evidence 17/17 and legacy Guard 76 pass/5 Windows skips. Full .NET started before the late lab-only seam, which was covered by the focused suite. Full local browser matrix and actual GF Docker qualification were NOT RUN on this branch. |

## T13: local measurements, not a wire benchmark

The pre-review commit ran actual Windows Textual headless 120×36 sessions for 900 s each: 0, 1 and 3 concurrent viewers; no surviving viewers. Collector peak 0.556% of one logical core; viewer peak 1.208% of one logical core and 41.57 MiB RSS, maximum history 114,688 B. Ambient .NET and VM work was concurrent at launch. A 50,000-code pressure sample stored a bounded latest 512 records and occupied 65,536 B. The reviewed UI ran supplemental 40 s profiles with the same viewer counts: zero surviving viewers, viewer peak 1.562% and 39.73 MiB RSS, max ordinary history 49,152 B. There was no SSH or real PTY wire measurement. Results are not directly comparable over different run durations. See [sanitized local run receipt](evidence/final-local-review.json); the checks exercised Windows headless Textual, loopback and an independently powered offline Ubuntu fixture only where explicitly identified.

## Before any installation

Run independent real GF Docker qualification, verify the installed restricted systemd/socket/Polkit path under real SSH including reconnect and ownership, and prove a complete two-machine recovery on disposable Ubuntu systems with synthetic data. Review protected artifact identity, actual backup coverage and restore instructions before any separate production authorization. Do not select gfctl v2 for production based on this archive.
