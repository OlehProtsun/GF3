# Review evidence: pre-review implementation baseline

This inventory is not the final R01–R09 acceptance report. It preserves independent evidence so the review fixes do not invalidate or hide an earlier defect. The first combined local profile passed on clean `4f025b8be85bb95e2e3de0054ded626cfcdbbdc0`. Production base is `610ba19eab2b342cd24775ee5290d70e1a39be00`. The base PROD2 CI result is not a test of this unpublished branch.

| Test | Result at the pre-review boundary | Scope / remaining limit |
|---|---|---|
| T01 | PASS unit/contract | Versioned strict contracts, bad members and CLI JSON envelopes. |
| T02 | PASS native Windows / synthetic | Clean offline wheel, CLI without Textual, legacy mapping, separate rescue, slot pin/update/rollback/unsupported protocol. Installed host package parity remains unverified. |
| T03 | PASS native Ubuntu scope / one Windows SKIP | Real guest permissions denied an unrelated UID for private fixture state. Backup scope/hardlinks/staging were tested; separate three-principal Ansible installation and actual historical backup ACLs not changed. |
| T04 | PASS real Restic / native read-only .NET | Actual restore in fresh synthetic volume after original data/vault detached; exact EF90 and a referenced GIF, corruption/unavailable repository fail closed; no background workers. Real-loss freshly provisioned full service RTO unproved. |
| T05 | PASS native EF | Eight physical transitions, including exact historical 89→90 and separately compiled 100-migration chain; old rows/media proof, orphan/cascade, mismatch and lock handling. See [native EF evidence](evidence/t05-native-ef.json). |
| T06 | PASS native readiness and targeted integration | v2 opt-in rejects unmatched/missing schema, candidate's independent startup path and private restore use no implicit migrations or background workers. Real candidate normal startup under Docker with pending migrations remains BLOCKED. |
| T07 | PASS local OCI/loopback integration | Same digest, synthetic proof issuer, job/ref/attempt verification, bad diffID and changed approved artifact refused. No real protected publisher/registry/production CI qualification from this branch. |
| T08 | PASS Windows isolated / synthetic | Fixed actuator scope, lock conflict pairs, timed consent and actual two CLI processes, idempotent retries. Actual installed restricted socket/Polkit ownership versus v1 remains unverified. |
| T09 | PASS native guest reboot and synthetic fault injection | Real Ubuntu VirtualBox reboot preserved completed request identity and held unacknowledged intent; no duplicate result. Separate live SSH detach against installed socket not executed. See [VM evidence](evidence/vm-reboot.json). |
| T10 | PASS synthetic capacity/failure and SQLite/loopback | Bytes and inode gates, transactional migration failure, private health and ingress failures. Physical filled disk/ENOSPC injection and real GF ingress daemon were not used. |
| T11 | PASS real synthetic DB and loopback HTTP | Actual user row committed after durable write permission survives failed public health; old DB automatic overwrite blocked. |
| T12 | PASS Windows PTY and Textual runnable lab demo | 19 focused baseline tests, 16+3 native baseline renders, state/resize/focus and local Engine/journal path. R01–R09 require separate final render/tests; baseline gallery must not be used. |
| T13 | PASS short same-machine probes; long soak pending at baseline | Real Textual headless 0/1/3 bounded 40s runs, peak 1.25% of a logical core per viewer and 40.32 MiB RSS, no SSH wire measurement. 900-second profiles started on pre-review code, see retained runtime evidence. |
| T14 | PASS offline Restic and model; BLOCKED full Ansible deployment | Foreign volume refusal and lost-source native verification. Real two-VM bootstrap/migrate with Docker + one writer prove remains outstanding. |
| T15 | PASS accessible suites below; full local Playwright shards and GF Docker qualification not claimed | Test outputs kept locally; no remote CI dispatched. |

## Baseline counts with execution evidence

| Suite | Outcome | Duration / proof |
|---|---|---|
| Combined Python gfctl: check.py gfctl --base origin/PROD2 | 136 PASS, 0 FAIL, 1 SKIP | Run 9708fbdbbc604ec29b423418, .gf3-agent/checks. |
| Frontend Vitest full | 1,823 PASS, 0 FAIL, 1 SKIP | 584.82 s, .gf3-agent/gfctl-v2-evidence/frontend-unit.json. |
| Frontend ESLint/TypeScript/Vite | Exit 0 all three | 56.26 / 26.44 / 27.43 s. |
| Playwright loopback smoke | 13 PASS, 0 FAIL, 0 SKIP | 110.61 s, .gf3-agent/gfctl-v2-evidence/playwright-smoke-rerun.json. Baseline local wrapper failed before discovery because the sibling shard allocator module was not on sys.path; fixed and regression-tested, no suite dropped. |
| Local orchestration / browser evidence | 96 / 17 PASS, no skips | agent-tools.xml (91.172 s); browser-evidence.xml (0.141 s). |
| Legacy host guard Python | 76 PASS, 0 FAIL, 5 SKIP | 388.281 s, host-guard.xml. Unit tests only, not a Linux host or Docker rehearsal. |
| .NET full local | 2,222 PASS, 0 FAIL, 0 SKIP | TRX elapsed 1,555.30 s, launcher 1,561.9 s. The testhost loaded its build before the late lab-only verifier seam; source was in progress, not the exact final commit. |
| Final-source C# EF targeted | 19 PASS, no failures or skips | 34 s, separate artifact paths, final C# sources including the lab-only seam. Compiled native extraction and EF transitions proved independently. R01–R09 change no .NET sources. |

No test from one row is added to a total for another row. Logs have mixed local/UTC timestamps; copied evidence in the review ZIP must be sanitized summaries, not the raw files. Synthetic release timings and backup restore latency do not measure production downtime, peak resources, real RPO or recovery SLA.
