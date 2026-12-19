# GF3 full CI performance: dev19

## Verified baseline

The remote `PROD2` head when work started was `465a2d840563583e237436472259354bd13bdf13`. Times below come from GitHub REST API run and job timestamps for attempt 1. Wall time means creation to the final required check. Runner minutes are summed job durations excluding skipped jobs, not billing data.

| Run | Event | Wall time | Runner minutes | Build and test | Playwright smoke | Docker image |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| [#273](https://github.com/OlehProtsun/GF3/actions/runs/50408900613) | PROD2 push | 38:20 | 326.1 | 13:27 | 35:07 | 38:20 |
| [#270](https://github.com/OlehProtsun/GF3/actions/runs/50193387994) | PROD2 push | 37:42 | 312.6 | 12:55 | 37:10 | 37:42 |
| [#268](https://github.com/OlehProtsun/GF3/actions/runs/50176986312) | PROD2 push | 38:55 | 319.5 | 13:38 | 34:57 | 38:55 |
| [#272](https://github.com/OlehProtsun/GF3/actions/runs/50402984587) | PR to PROD2 | 38:32 | 318.6 | 17:25 | 33:31 | 38:32 |

The three production pushes had a 38:20 median, with a 37:42–38:55 range. The PR used head `d8cba42daf73cbe1d273a9c188573918f95459b1`; its result did not qualify the separate production push SHA. Nightly and manual diagnostic runs are excluded. GitHub reported strict branch protection, with the three named contexts from GitHub App ID 15368 and no additional effective branch rules. Names and protection were not changed.

### Critical path in #273

- Backend ran from 0:06 to 13:21. The combined build and test step took 12:46. Docker started at 13:24: candidate image 5:37 (including about 3:38 exporting the cache), pinned historical images 6:01, rehearsal 12:06, ingress 0:32.
- Frontend inventory and API build completed after 1:14 and 1:17. Twelve browser jobs started at 1:19–1:20. The longest was Chromium 1 (32:51, including 31:16 of tests); the shortest was laptop WebKit 2 (14:15). The Playwright gate finished at 35:07.
- Browser jobs consumed 278.3 runner minutes: 248.6 for test steps and 16.9 for npm and browser installation. One checkout took 5:17; the other checkouts totaled 0:34. The published API artifact was about 203 MB.
- The complete workflow is gated by the slowest required path, so savings on Docker and browsers must not be added. The 28-minute goal is a benchmark, not a measured result.

## Reproducing the measurement

```powershell
$run = '50408900613'
gh api "repos/OlehProtsun/GF3/actions/runs/$run"
gh api --paginate "repos/OlehProtsun/GF3/actions/runs/$run/attempts/1/jobs?per_page=100"
gh api repos/OlehProtsun/GF3/branches/PROD2/protection/required_status_checks
gh api repos/OlehProtsun/GF3/rules/branches/PROD2
```

Record the event, head and tested SHA, attempt, creation and required-job timestamps, and setup, test, artifact and cache steps. Time between dependency completion and job start includes orchestration and queueing; it is not pure runner queue time. Compare like events, runner sizes and cache states. One new run is one observation, not a median or p95. A PR run is not production qualification: after merge, exact PROD2 push SHA and attempt proofs are required.

## Docker: prepare sealed fixtures earlier

- An independent producer runs only tagged synthetic fixture scenarios. Full `Category!=LocalOnly` backend and its separate proof are still mandatory. Docker waits for the producer instead of the full backend. The download is bound to an immutable artifact ID; the manifest verifies SHA, run, attempt and exact files.
- On baseline PROD2, nine scenarios produced five historical fixture families (36 files, about 21.8 MB uncompressed; historical hosted archive about 0.78 MB). Tests took 22 s; total Windows setup, build and sealing took 98.3 s. In dev19, ten EF tests produced six families, 26 prefixes and 40 files (24.3 MB). Tests took 13 s and the full Windows process 44.95 s. Thirty-one integrated Python proof checks passed. Do not equate these local measurements with hosted Linux.
- If the hosted producer and queue take 2–4 minutes, the old workload projects a Docker finish at 26:56–28:56; dev19 adds a historical image and rehearsal. The extra fixture runner can increase runner minutes while decreasing wall time.
- Alternative: build images early on another runner, then transfer OCI data. The old lower bound is approximately max(13:15 fixture chain, 11:38 image build plus export/upload) + download/load + 12:38 rehearsal/ingress. Even zero transfer cost leaves about 26 minutes. Multi-image upload size and time were not measured; keeping the existing single-runner image reuse is lower risk.
- #273 BuildKit imported the cache manifest in 0.5 s, exported and loaded the candidate in 23.5 s (daemon import 9.0 s), and remotely exported the cache in 217.9 s. The candidate had two explicit cache hits; the six historical builds had 59. `GF3_BUILD_ID` is set after `npm ci`, but is compiled into both PWA JavaScript and `version.json`; post-build JSON stamping alone would diverge. Pinned source SHAs do not pin Docker base tags. Cache policy, health checks and rehearsal order are unchanged.
- Roll back this change independently if it admits a missing or foreign fixture, changes a required mode, or repeatedly makes the critical path worse without a justified trade-off.

## Playwright: exact inventory and measured durations

- History uses verified successful PROD2 pushes #268, #270 and #273, attempt 1, 12 reports and one worker. #272 is a held-out PR replay. Current Playwright discovery, not history, defines coverage. New cases receive conservative weights and remain in the same run.
- Shard counts remain 4/4/2/2. Only the audited `swap-exchange-workflow.spec.ts` is split by unique, exact test names; it has no shared lifecycle or serial dependencies. If source or selector safety changes, the file becomes atomic again. Playwright 1.65.1 exact-list verification covered 12/12 lists: none of the 2,201 baseline identities were removed, 45 were added, zero duplicates, and the 74 documented skips were unchanged. Seventeen scheduler/importer/proof tests passed.
- #273 replay: longest shard test payload 29.84 → 27.33 minutes with calibrated atomic files → 25.38 with safe splitting. Total test payload remains 238.97 runner minutes. Including observed fixed overhead and fan-in, the gate projects 31:00 with a normal checkout, or 36:14 if the 5:17 checkout outlier repeats on the heavier shard. Held-out #272: 28.96 → 24.15 test minutes; projected gate 29:59. The integrated dev19 estimate is 25.54 payload minutes before overhead.
- Growth simulations: eight new tests per profile → 2,233 cases and longest payload 25.93 minutes; +25% through new files → 2,753 cases, 552 unknown weights and 36.85 minutes; one additional atomic serial group per profile with 60×30 s → 2,441 cases, 30-minute atomic group, 40.25-minute longest payload. Audit and split long independent groups before adding runners; if total profile load is the limit, assess queue and CPU/RAM first. A 3/3/3/3 replay improved #273 (25.38 to 23.93) but worsened held-out #272 (24.15 to 24.62).
- #273 recorded 142 fresh isolated API/SQLite starts: 7.9 runner minutes and median readiness 3.28 s. Across four profiles, the measured live sign-in case used 3.28–5.07 s to start ASP.NET/SQLite, 0.77–0.87 s to seed via real POSTs, 4.03–6.24 s in the UI including the settings PUT, and 0.06–0.09 s to clean up. Isolation, live requests, database startup, and cleanup are unchanged.
- Roll back the browser planner separately if exact selection changes, unsupported skips appear, proof can accept foreign/partial reports, or repeated measurements show a regression beyond ordinary runner variance.

## Local checks and release scope

`py -3.11 scripts/agent/check.py targeted --plan --base origin/PROD2` previews the exact local plan without starting tests or creating a checkpoint. If it falls back to full local CI, use `--focus <test file>` and leave full regression to GitHub. Five measurements yielded 0.787 s median for a 22-step preview and 0.963 s for a one-step focus; these measure planning only. The local tool suite passed 21 checks.

Application coverage includes account-synced themes and Warsaw-day Auto, animation lifecycle, mobile scrolling, and stale schedule-column preferences. Before the first full PR run, 119 Vitest, seven .NET and five Playwright targeted checks passed. The one additive migration is `20261219160000_AddEmployeeHeroThemes` (EF history 89→90); the new table starts empty, old rows and media are preserved, and negative controls rejected row drift, backfill, and an unexpected index. The old App Activity path still uses its exact historical image. CI replays the candidate on a synthetic copy. Installed server tooling, including `gfctl [11]`, has not been changed or authorized for this new transition.

## First hosted PR observation

[PR run #274](https://github.com/OlehProtsun/GF3/actions/runs/50522390253) passed synthetic fixture production and Docker qualification, including the new Hero migration rehearsal and ingress. Fixtures finished at 1:26, Docker started at 1:28, and Docker finished at 28:31 after workflow creation. Docker finished 10:01 earlier than in baseline PR #272, even though its own runtime was longer. This is a Docker-path comparison, not a fully green workflow measurement.

The follow-up keeps Auto as the initial setting when no preference has been saved. Explicit manual choices (including GF Blue) are retained; there is no backfill or new schema change. It also guards optional pull effects when the platform does not provide matchMedia, restores the manager navigation glass fallback, and verifies native scrolling without a separate backdrop. The focused checks cover 6 layout/renderer unit tests, 8 API cases, 4 real two-device browser cases, 8 manager browser cases, and 16 native-scrolling/layout browser cases across all four projects.
