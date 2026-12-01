# GF3 CI/CD optimization report

This report continues the November 26 release qualification in [PR #201](https://github.com/OlehProtsun/GF3/pull/201). The starting development commit was `1f943b7bcf599fd1ad49b7a1c69a513991b378b4`. The pinned PROD2 baseline is `2eedc3618f502c444bd762263e0bb389fdee3526`. The [release QA record](release-2026-11-26-qa.md) contains the previous application and migration evidence.

## Baseline measurements

| Stage | Previous hosted result |
| --- | --- |
| Build and test, including .NET, Guard and frontend | 15 minutes in attempt 2, passed |
| Backend .NET | 11.22 minutes in attempt 2 |
| Frontend tests | 1.80 minutes in attempt 2 |
| Standalone frontend build | 0.23 minutes in Build and test and 0.32 minutes in the browser job |
| Isolated API publish and smoke | 1.15 and 0.98 minutes in attempt 2 |
| Full Playwright | 2.9 hours in attempt 1 and 3.2 hours in attempt 2 |
| Docker and ingress | Skipped in both attempts after Playwright failed |
| Browser inventory | 2,080 scenarios in 47 files and four profiles |
| Attempt 2 | 1,983 passed, 72 documented skips, 25 failed |

The same source passed the complete Windows run with 2,008 passes and the same 72 skips. The hosted failures concentrated in iPhone WebKit (19) and laptop WebKit (5). Chromium had one failure. Two isolated API startups exceeded 25 seconds while applying EF migrations in attempt 1, before test bodies started. The same 12 cases passed on isolated Ubuntu. The Chromium PDF assertion originally sampled before the actual button click. Capturing at click time reproduced a second, genuine scrollbar move from 239px to 354px when the ready notice was inserted above the schedule. The notice now stays in view outside the schedule flow. No additional export is needed on share retry or download. Timeouts during WebKit click readiness, rendering and screenshots varied between attempts. CPU and memory utilization for the old hosted runners are unavailable. [Attempt 1](https://github.com/OlehProtsun/GF3/actions/runs/46253941699/attempts/1) · [Attempt 2](https://github.com/OlehProtsun/GF3/actions/runs/46253941699/attempts/2)

## CI levels

| Level | Trigger and coverage |
| --- | --- |
| Fast CI | Development pushes on main, master and DEV2, non-release PRs, or manual CI with the full option off. TypeScript, production-mode Vite build, lint, the frontend suite, Guard and mocked smoke for PWA, communications, login and session recovery. When the event base confirms all changes are in the frontend or documentation, .NET runs the targeted contract tests. Backend changes and events without a reliable base run the full non-LocalOnly suite. Feature branches such as dev26 use PR checks, which avoids a duplicate push workflow for the release PR. |
| Full Regression | PRs into PROD2, PROD2 pushes and a manual CI run with the diagnostic profile left blank. Complete non-LocalOnly .NET and frontend suites, Guard, smoke and all 2,080 browser cases. |
| Production Qualification | The same full workflow on the exact PROD2 push commit and attempt. The Docker job independently runs image build, all existing migration and recovery rehearsals, and isolated HTTP/HTTPS ingress once its synthetic fixture is available. |
| Nightly | 01:30 UTC with the workflow present on the default branch (currently master). Additional visual evidence, repeated browser stress checks, and the existing fixed-seed synthetic .NET generation stress suite run as separate jobs. The required release run retains generation business rules and a regression for the pathological fixed seed. The standalone Windows Launcher suite remains a local check. |

## Changes and coverage

- Each browser profile is assigned whole files by longest measured duration first. There are four runners per WebKit profile and two per Chromium profile, with one worker on each and zero retries. The starting weights combine exact Windows JSON durations with the longest reported Ubuntu file durations. The iPhone Swap file alone took 41.7 minutes in the hosted baseline and gets a runner of its own. The largest estimated first-run test assignment is 41.7 minutes before setup.
- The browser frontend and isolated API are prepared once for each workflow attempt. Browser jobs install the appropriate engine and use attempt-scoped artifacts. A built-in identity check rejects frontend or API artifacts from a different attempt. npm uses the lockfile cache, .NET uses the NuGet package cache, and Docker uses BuildKit layer caching. The Docker build retains its production build path.
- The release aggregator checks actual JSON test identities against discovery, checks shard completeness and exact SHA/run/attempt, and validates each intentional skip against the reviewed existing list. Any failed, absent or extra shard, undocumented skip, retry or missing blob fails qualification. Blob reports supply HTML and retain failure traces and screenshots. Runner CPU, memory and disk measurements and browser API startup timings are recorded.
- All previous browser test identities and all platform skips remain represented. The consolidation removes 48 demonstration screenshot operations from required CI in five high-cost specs. Local runs and the visual diagnostic/nightly mode can still generate them. Assertions and geometry attachments remain active. UI focus, scroll, layout and role transitions stay in Playwright. Authorization, persistence, migration contracts and pure rules stay covered by .NET and frontend suites. A change to the 72-skip list requires explanation in review.
- Each live browser test still creates a fresh directly supervised loopback .NET process and synthetic SQLite database. Even identical tests retain independent browser contexts, working directories and database state. Startup now reports time to readiness. A reusable mutable database or pre-migrated snapshot would remove part of the real startup path guarded by `BrowserTestStartup`. The current optimization shares only the publish output.
- `Build and test`, `Playwright smoke` and `Docker image` remain the only required release job names for the existing server verifier. `CI` keeps its workflow identity and location. Migration pins, immutable schema fixtures, backup, rollback, Guard, firewall and production approvals are preserved. The historical and current rehearsals stay on one isolated Linux runner to reuse their images. A concurrent rehearsal would require a separate runner because it touches host network rules and locks.

## Targeted verification

Use **Browser diagnostics** for a single profile, weighted shard or spec and title filter. On a branch before the workflow is registered on the default branch, dispatch **CI** on that branch and supply `profile`. Full qualification requires a separate CI run. Diagnostic jobs may use one to three repetitions and have separate reports.

```sh
gh workflow run ci.yml --ref dev26.11.2026 \
  -f profile=webkit-iphone-x -f spec=shift-corrections.spec.ts \
  -f grep='compact correction history' -f repeat=2
```

### Local results before qualification

- The same 19 iPhone WebKit and five desktop WebKit failures passed after the pipeline changes with one worker. They took 16.12 and 6.91 minutes on the disposable Ubuntu runner. A separately measured pair of simultaneous API processes took 4.74 and 4.61 seconds to start, used distinct ports and SQLite paths, rejected each other's isolation identifiers and removed both databases at shutdown.
- After the PDF scroll fix, all 12 Ubuntu Chromium and iPhone WebKit PDF checks passed in 2.77 minutes. Share, download and the share-activation fallback each passed twice on both profiles. All 35 schedule page component tests and TypeScript checks passed.
- Fast smoke ran 32 cases on the prebuilt artifact and passed with the exact discovery inventory in 3.3 minutes on Windows. A real two-test sample emitted JSON and blob reports and merged successfully to HTML. Actionlint passed all three workflow files. The complete production rehearsal and ingress commands were compared byte-for-byte after line-ending normalization.

The complete test inventory was compared against the prior full JSON reports. All 2,080 identities match, and Playwright discovery verified all 12 disjoint file assignments. The verifier's negative tests exercise missing and duplicated evidence, incorrect SHA/run/attempt, unapproved skips and retries. The exact hosted timing and qualification status are recorded on PR #201 and in its Actions run and artifacts. GitHub Actions billed minutes are unavailable locally. Real devices, independent review and protected production actions remain release prerequisites.

### First hosted validation

The [first Fast CI run](https://github.com/OlehProtsun/GF3/actions/runs/46418964115/attempts/1) passed on development commit `e1c2bed1b7cfa79dae685e6e062b1634c53175d8` in 7:00 from creation to completion, using the targeted backend suite. The backend took 6:50, frontend lint and unit tests 2:56, browser asset build and discovery 1:07, critical smoke 3:15 and Guard 0:13. These six successful jobs, including the final aggregator, occupied a total of 14:25 of runner wall time. The Actions billing ledger was unavailable.

The [first hosted diagnostic dispatch](https://github.com/OlehProtsun/GF3/actions/runs/46418969916/attempts/1) stopped before running a test because GitHub passed the repeat input as a string to a reusable workflow expecting a number. The caller now converts the dispatch inputs to the reusable workflow's number and boolean types.

The [first sharded release run](https://github.com/OlehProtsun/GF3/actions/runs/46418787952/attempts/1) finished in 30:55 for the PR source `e1c2bed1b7cfa79dae685e6e062b1634c53175d8` and merge tree tested at `6b2f993d8b8c40a81afc6e93e256b131afdf5da6`. All 12 captured reports partitioned the same 2,080 scenarios, with 2,005 passed, 72 documented skips, three WebKit failures and zero retries. The browser gate failed and still published the combined HTML report.

| Hosted stage | Elapsed | Result |
| --- | ---: | --- |
| Backend job, including the synthetic migration fixture export | 12:09 | Passed |
| Frontend lint and unit tests | 3:21 | Passed |
| Browser frontend assets and inventory | 1:17 | Passed |
| Isolated API publish | 1:28 | Passed |
| Host Guard | 0:13 | Passed |
| Critical smoke | 2:08 | Passed |
| Browser shards and aggregator | 29:22 | Failed on three WebKit scenarios |
| Docker candidate image build | 5:46 | Passed |
| Docker rehearsals and ingress | 0:43 before stopping | Historical image build lost access to the Ubuntu package mirrors. The migration and ingress checks did not run. |

The first release run used 302:19 of runner wall time across the separate jobs. GitHub Actions billing minutes remain unavailable. The browser runners had four CPUs and about 16 GiB of RAM. WebKit shard means ranged from 14% to 27% idle CPU. Chromium means ranged from 62% to 64% idle. There was swap activity in one of 1,009 samples. The median isolated API startup was 4.09 seconds across 128 processes, with a 95th percentile of 8.89 seconds and a maximum of 17.70 seconds. The slowest browser shard spent 26:55 in tests.

The WebKit traces identified three timing issues. The manager dock's artificial clock fired an unrelated SignalR timeout before the focus refresh, so the test now advances wall time without delivering those timers. In the original PC shell test, full-page navigation aborted in-flight home routes even after an initial attempt to wait for API quiet. The test now opens Employee through the real sidebar link after the shell loads. The language test's first profile assertion started before session and profile readiness, and now waits for the profile response. The unchanged scenarios each passed three local Ubuntu repeats, which confirms the first failures depended on timing.

With the corrections, the language, dock and adjacent Phone switching checks passed three times on each Ubuntu WebKit profile. The PC shell check passed three times on each WebKit profile and twice on each Chromium profile. This gives 28 successful focused checks of the retained source and tests.

The Docker rehearsal now uses the same job-local BuildKit builder for the pinned historical image builds. The current image used that builder and successfully fetched the same public Ubuntu repositories. A local targeted historical build confirmed the exact context, revision label and builder invocation, but the workstation still refused the archive's HTTP connections. The second hosted replay built all three pinned images. The historical worktrees, migration inputs and the default configuration for the recovery scenarios are preserved. [Docker build drivers](https://docs.docker.com/build/builders/) · [First hosted Docker job](https://github.com/OlehProtsun/GF3/actions/runs/46418787952/job/141854922198)

The synthetic generation stress job selected all 400 existing fixed-seed tests locally. All passed in 8:22. GitHub cannot schedule the new workflow until its definition is on the default branch.

### Second hosted validation

The [release run](https://github.com/OlehProtsun/GF3/actions/runs/46426415805/attempts/1) on `ea02f21b9546e1c262deee7c2779ad27fb276d98` finished in 32:29. Playwright consumed 31:12 of that wall time and reported 2,006 passes, 72 documented skips, two failures and zero retries across the same 2,080 cases. The previous three WebKit failures all passed. Build and test, frontend lint and unit tests, critical smoke and Guard passed. The backend job took 17:36, frontend 2:54, browser frontend preparation 0:59, API publish 1:12 and smoke 3:04. Total runner wall time was 311:04.

The [Fast CI run](https://github.com/OlehProtsun/GF3/actions/runs/46426470910/attempts/1) used the full backend fallback and passed in 15:42. The targeted Fast configuration previously passed in 7:00. The [Chromium PDF diagnostic](https://github.com/OlehProtsun/GF3/actions/runs/46426475382/attempts/1) passed both repeats in 2:24. The [iPhone WebKit diagnostic](https://github.com/OlehProtsun/GF3/actions/runs/46426472779/attempts/1) passed all six repeats in 4:30. These diagnostic jobs have their own reports and provide no release status.

The [Docker job](https://github.com/OlehProtsun/GF3/actions/runs/46426415805/job/141884787596) built the candidate in 2:54, built the historical images and passed the seven-migration chain across eight schema prefixes, recovery from injected failure, media preservation and rollback. The 4:36 rehearsal stopped when the production classifier encountered the two added workflow paths. The owner approved adding those exact paths to the protected review list. An added workflow now requires its exact candidate blob in the same independent review as the other changed build inputs. Local checks on the real Git diff verified both pinned notepad migrations and showed that omitting either workflow still fails review.

The two remaining browser traces showed an unstable animated employee picker and a stall on the Ukrainian employee availability route during the localized layout matrix. An unchanged Ubuntu replay reproduced a second shift click timeout and passed two of three runs. The revised shift test requests reduced motion, uses touch interactions in touch-enabled profiles and verifies the selected employee and subsequent publication. It passed all three Ubuntu iPhone WebKit repeats in 4:00. The layout test intercepts API requests only and keeps every direct navigation, width, locale and geometry assertion. It moves 832 unasserted demonstration captures across the four profiles to local and nightly visual runs. All three Ubuntu laptop WebKit layout repeats passed in 2:54. The diagnostic workflow publishes the optional visual evidence alongside the JSON and HTML reports.

### Third hosted validation

The [full qualification](https://github.com/OlehProtsun/GF3/actions/runs/46438667900/attempts/1) tested `0c65d10a0df4b8a886f1bed5a9adbcebef2456a3` in 30:47 and used 282:51 of runner wall time. Playwright and its aggregator took 29:27. All 12 shards reported the same 2,080 test identities, including 2,006 passes, 72 documented skips and two failures. The previous generated-shift and Ukrainian layout failures passed. Build and test passed with 1,986 backend tests, 1,626 frontend passes, 71 Guard tests, seven evidence verifier tests and 12 smoke cases. The [touch diagnostic](https://github.com/OlehProtsun/GF3/actions/runs/46438711798/attempts/1) passed two repeats in 5:49. The [layout diagnostic](https://github.com/OlehProtsun/GF3/actions/runs/46438715905/attempts/1) passed in 2:44 and published all 20 [visual snapshots](https://github.com/OlehProtsun/GF3/actions/runs/46438715905/artifacts/15388857446).

The remaining browser failures were an empty hero frame sample after the two-second startup window and an isolated API timeout while EF applied SQLite migrations before the PDF test body. The hero test now installs browser observers before navigation and starts measuring when the actual CSS animation appears. It keeps the interpolation, reduced-motion and keyboard assertions. The 40-employee schedule gives its entrance and selection effects up to 10 seconds to release their styles, after a loaded Ubuntu replay exceeded the previous 5 seconds. Both motion modes passed three Ubuntu iPhone WebKit repeats in 47.4 seconds.

The startup deadline rises from 25 to 45 seconds only for the CI isolated backend process. The fixture still creates a fresh database and requires confirmed readiness and identity. Three ordinary PDF repeats passed on Ubuntu laptop WebKit in 2.3 minutes, with startup between 14.4 and 22.9 seconds. Artificially delayed local probes that crossed 45 seconds failed at the deadline. Browser action and scenario timeouts are unchanged.

The [Docker job](https://github.com/OlehProtsun/GF3/actions/runs/46438667900/job/141926962806) took 6:18, including 2:31 building the image. It passed the historical migration and failure-recovery tests and the updated release classification. A harness call passed a filesystem path to the media validator, which requires an open SQLite connection. The fixed harness uses the existing read-only database connection. The prior run's exact synthetic artifact passed all three notepad schema prefixes and all six negative cases for both SQLite validators locally, up to the first Docker container operation.

### Release controls

The [next full qualification](https://github.com/OlehProtsun/GF3/actions/runs/46467606511/attempts/1) passed both notepad migrations, all three notepad schema prefixes, media preservation and the isolated failure check. Its fenced cutover stopped because an unmanaged privileged container was still running. Local `docker inspect` reproduced the BuildKit container's privileged running state and confirmed it stopped after `docker buildx stop`. The updated Docker job prepares all images first, stops its own builder, verifies all four local image revisions and then runs the original maintenance and ingress checks. Use `gh workflow run ci.yml -f docker_only=true --ref <diagnostic-ref>` for this gate and its backend fixture job in isolation.

Run 224's five failing WebKit cases involved Swap offers, empty manager Availability, the employee Polish layout at Swap, employee route navigation and the Polish schedule greeting. The traces show pending lazy assets before route content existed and identify the PWA installation dialog blocking employee navigation. The scoped readiness check waits for actual route content, with critical mocked API responses checked where applicable. The employee layout enters Swap in-app and the navigation test dismisses the known PWA prompt through its own button. The original behavioral and geometry assertions are retained.

On `df4244b`, the [desktop WebKit replay](https://github.com/OlehProtsun/GF3/actions/runs/46521708651) passed 12 tests in 55 seconds and the [iPhone WebKit replay](https://github.com/OlehProtsun/GF3/actions/runs/46521708656) passed 15 in 6.3 minutes. The [Docker-only run](https://github.com/OlehProtsun/GF3/actions/runs/46521708604) confirmed the privileged BuildKit stop, verified all four image revisions and passed the historical and notepad schema rehearsals. The protected notepad full-chain then rejected changed media permissions. A Linux replay reproduced a file changing from mode 0644 to 0600 under umask 0077. With owner approval, rehearsal cloning now uses the existing media snapshot copier and retains the exact metadata checks. The new POSIX regression failed on the old source and passed with the correction. Full qualification still requires a successful isolated Docker run.

On `12ce201`, [Docker-only](https://github.com/OlehProtsun/GF3/actions/runs/46526557718) passed every protected rehearsal and HTTP/HTTPS ingress. The [full pull request run](https://github.com/OlehProtsun/GF3/actions/runs/46532466138) passed Build and test and Docker, including the approved media clone fix. The browser gate failed on three new WebKit cases. Both Swap traces show internal WebKit resource errors for the same lazy-loading JS and CSS while the mocked offers API returned 200. The Polish manager layout stayed in its route loading state on Communications. The traces establish that the Swap assertions were blocked at asset loading. They do not identify the exact upstream failure or establish a cause for the Communications stall.

The candidate pins the existing Playwright development dependency to 1.65.1. Discovery matched all 2,080 prior test IDs. The same 159-test Ubuntu Desktop WebKit shard passed on the old and new browser builds in 12:33 and 8:56 respectively. The updated iPhone WebKit shard passed 159 tests in 12:20, and all six manager localization checks passed in 3:12. The isolated Docker gate passed protected rehearsals and HTTP/HTTPS ingress on the same candidate and attempt. The old browser also passed its control run, so the exact cause of the intermittent asset errors remains unconfirmed. [Playwright 1.65.1](https://github.com/microsoft/playwright/releases/tag/v1.65.1) · [Old WebKit](https://github.com/OlehProtsun/GF3/actions/runs/46588402220) · [Desktop WebKit](https://github.com/OlehProtsun/GF3/actions/runs/46588552297) · [iPhone WebKit](https://github.com/OlehProtsun/GF3/actions/runs/46588552310) · [Localization](https://github.com/OlehProtsun/GF3/actions/runs/46588552437) · [Docker-only](https://github.com/OlehProtsun/GF3/actions/runs/46588552319)

All eight WebKit shards passed in the full PR qualification of `7872cd5`. Chromium Desktop and Mobile Chrome failed the same Swap History check at four viewport widths. The older Chromium passed those eight scenarios. Targeted Ubuntu Mobile Chrome reported wrapping, exact title alignment and zero overflow on all 180 sampled cards. The only mismatch was the computed style `flow-start` for the authored `flex-start`. CSS Box Alignment defines these as aliases. The test accepts either serialization and continues to verify wrapping, title alignment, badge containment, independent scrolling and focus restoration. [Full qualification](https://github.com/OlehProtsun/GF3/actions/runs/46593050614) · [Computed style diagnostics](https://github.com/OlehProtsun/GF3/actions/runs/46595957193) · [CSS Box Alignment](https://drafts.csswg.org/css-align-3/#valdef-justify-content-flex-start)

On November 30, GitHub reported no submitted reviews on PR #201, `protected: false` for PROD2, and no active branch rules for PROD2. The owner needs to verify and configure the intended branch protection and obtain independent approval before merge. The existing production host still checks the exact PROD2 push SHA, workflow, run and attempt. Activating scheduled Nightly CI also requires the workflow to reach the default branch, `master`.

The current head, final check summaries and run-specific artifacts are linked from [PR #201](https://github.com/OlehProtsun/GF3/pull/201) and its [CI runs](https://github.com/OlehProtsun/GF3/actions/workflows/ci.yml?query=branch%3Adev26.11.2026). Check the source SHA and run attempt when interpreting that evidence.
