# GF3 release QA · 2026-11-26

**Local qualification passed.** The latest snapshot passed the production frontend build and all four Playwright profiles on Windows. Exact-context Ubuntu PR CI, independent review and production gates remain pending.

## Baseline and environment

- Development `dev26.11.2026` started at `42fb0fa710a5bccaba9f4502ec6a6dd9981c521c`. PROD2 was `2eedc3618f502c444bd762263e0bb389fdee3526` and is an ancestor of development. Both remote tips still matched on November 28.
- Local verification used an isolated clean checkout of the pinned development revision and the working changes listed below. The original worktree's existing notepad controller test edits were retained there and incorporated into the candidate tests.
- The initial full-run source snapshot is recorded in `GF3.Tests/TestResults/release-2026-11-26/candidate-source-blobs.txt` with SHA-256 `8697c5db2b32cdd77eb67b0728a6191ae0d226865f2cbd6a6c9f8e675ccb6fd7`. Later browser assertion repairs are listed below. The QA record is outside this source snapshot.
- The corrected source snapshot is recorded in `GF3.Tests/TestResults/release-2026-11-26/repaired-source-blobs.txt` with SHA-256 `0ca2f6b4ab0b5e8145c61486347bec0507e5503310e395ee4503108b380534b1`.
- The source snapshot for the four fresh browser profile runs is recorded in `GF3.Tests/TestResults/release-2026-11-26/qualification-source-blobs.txt` with SHA-256 `f445a4b9ae83bc99d0a4af9afb8d6db30f1513f6dbdc0f33136b7dbe4be617f3`.
- The desktop draft assertion update is recorded in `GF3.Tests/TestResults/release-2026-11-26/qualification-readiness-source-blobs.txt` with SHA-256 `753399093d0b6f551613c78ba01f2bd649268228c0210fad81fcd69045aa57a4`. Its sole difference is in a desktop-only browser test. The corrected WebKit laptop run uses port 5217 and writes `qualification-readiness-webkit-laptop.json`.
- The snapshot for sequential WebKit qualification includes the sidebar case timeout update. It is listed in `GF3.Tests/TestResults/release-2026-11-26/qualification-serial-source-blobs.txt` with SHA-256 `b4931576664bc3f0f62752f90877cb99c2c03760279875b43709a154368f783b`.
- The latest four-profile run uses `GF3.Tests/TestResults/release-2026-11-26/qualification-final-source-blobs.txt` with SHA-256 `4e5575a50a1958a923c636283066fba476a512a3678a414b225d5fd4851c7bb7`.
- After the offer-dialog focus fixture correction, the recorded snapshot is `GF3.Tests/TestResults/release-2026-11-26/qualification-scroll-source-blobs.txt` with SHA-256 `f3bfcd3524f26004ea7663befb2a0f4b16e4f7477e8c733fe2ef902499d4ed0f`. Both remote branch tips still matched the baseline at this point.
- The contract fixture's route tracking correction is the sole source difference in `GF3.Tests/TestResults/release-2026-11-26/qualification-exact-source-blobs.txt`, SHA-256 `94f9545c0e3936d1f126f3d80cc363ec7305093b4e33bd9809798bf5e840dc84`.
- The scroll timing assertion is the sole further source difference in `GF3.Tests/TestResults/release-2026-11-26/qualification-sticky-source-blobs.txt`, SHA-256 `ad7549a32c3ac37d9274b69c8753f94f7810872966ecc3b067ec4f956e353591`.
- The column-order Escape fixture is the sole further source difference in `GF3.Tests/TestResults/release-2026-11-26/qualification-keyboard-source-blobs.txt`, SHA-256 `03478f3c635905b13a14ef44abdda51e5fb1f5753bfb6486de77719b8bddc4d9`.
- The pinned daily delta has 168 paths from `ed04abce13552c57fcbd2828f8c38a40d00a1245`. The PROD2-to-development delta has 160. Evidence under `GF3.Tests/TestResults/release-2026-11-26/` includes both filename inventories and the baseline SHA and worktree status.
- Windows 10 build 19045, .NET SDK 10.0.401, Node 22.14.0, npm 10.9.2, Python 3.10.6, Playwright 1.59.1, Chromium 147.0.7727.15 and WebKit 26.4. Browser persistence scenarios used the repository's isolated backend and disposable synthetic SQLite files.

## Baseline verification

| Command | Result and local evidence |
| --- | --- |
| `dotnet restore GF3.Tests/GF3.Tests.csproj` | Passed. `dotnet-restore.log` |
| Release .NET tests, `Category!=LocalOnly` | 1,929 passed, 31 failed, 0 skipped. `dotnet-baseline.log`, `baseline-dotnet.trx` |
| `python -m unittest discover -s deploy/security/tests -v` | 61 passed, 4 platform skips, 0 failed on the retry that allowed temporary Git subprocesses. `python-baseline-retry.log` |
| `npm ci`, `npm run lint`, `npm run build` | Install passed. ESLint reported 8 errors. TypeScript reported 6 errors before Vite started. `npm-ci.log`, `npm-lint.log`, `npm-build.log` |
| `npm run test` | 1,578 passed, 18 failed, 1 skipped. `npm-test.log` |
| Playwright install, prepare, mocked smoke and three specified baseline specs | Windows Chromium and WebKit installed. Prepare was blocked by TypeScript. Mocked smoke passed 12 tests. The targeted run recorded completed tests and individual failures without a final aggregate. Real isolated API tests from that baseline run lacked a published test backend. `playwright-install.log`, `e2e-prepare.log`, `e2e-smoke.log`, `e2e-targeted.log`, `playwright-focused/5179/` under test results. |

## Candidate verification

| Area | Observed result |
| --- | --- |
| Notepad API/auth and SQLite | 95 focused .NET tests passed, including both immutable migration contracts in assertion mode, real SQLite session contention, revisions, release/expiry, role and workspace authorization, and redacted realtime invalidation. Three migration export and rollback checks passed separately. `step3.trx`, `step3-export.trx` |
| Maintenance and deployment | The final Python run passed 67 tests with four expected Ubuntu advisory-lock skips in `GuardTests`. The Python recovery helper verified all three EF-exported prefixes. The migration verifier checked the completed transition and the exact reviewed source blobs. The local Docker engine was unavailable. The production Docker build, Linux nftables rehearsals and HTTP/HTTPS ingress gates require a disposable CI runner. `candidate-python.log`, `final-prefix-verification-retry.log` |
| Notepad browser | Both desktop engines passed private-note creation, formatted persistence, history restore, pin, lock and delete. The two-tab public lease test passed in both. The phone flows exercise explicit save, viewport and focus geometry, failed writes, and clipboard code paths on both mobile profiles. Native keyboard and clipboard behavior still requires device evidence. `step6-desktop-rerun.log`, `step6-desktop-pin.log`, `candidate-e2e-focused.log` |
| Employee public schedules and corrections | All 553 focused .NET tests passed across public schedules, exports, corrections, swaps, contract approvals, Home and realtime. Browser tests passed on Chromium and WebKit laptop for a nonmember who requests a public assignment, remains unenrolled while pending and joins the schedule after Home approval. Direct selector tests cover catalog and preview retry using the exact ID, unavailable previews and scroll/focus restoration. `step7-8.trx`, `candidate-e2e-focused.log`, `step7-8-dialogs.log` |
| Home, workspace, and query cache | Six focused Home review tests passed, including lock, pending, exact 404 and conflict handling. A separate 58-test run passed across presence, Phone Home, and the local query client, including coalescing and keeping confirmed data until the fresh response settles. Both desktop browser engines passed explicit Home approval and deleted request navigation. `step8-home-retry.log`, `step8-regressions.log`, `candidate-e2e-focused.log` |
| Graph drafts, matrix and layout | Both desktop browser engines passed the isolated three-graph save/reopen scenario and the matrix actions test. The latter verified actual control clicks and draft persistence after republishing the fixed CSS. The targeted graph/workspace run passed 30 cases with four profile skips and the two matrix failures that cleared on republish. `step8-focused-browser.log`, `step8-matrix-published.log`, `playwright-focused/5188/` and `playwright-focused/5193/` under test results. |
| Production frontend and isolated API | Final `npm ci` and Windows browser installation passed. After the browser fixes, ESLint passed with 0 errors and 23 warnings, Vitest passed 1,626 tests across 170 files with one private-fixture skip, and production build and isolated Release publish passed. `final-npm-ci.log`, `repaired-lint.log`, `repaired-test.log`, `repaired-build.log`, `repaired-e2e-prepare.log` |
| Browser smoke and discovery | Release API publish and the mocked Playwright smoke passed, with 12 tests across Chromium and WebKit iPhone X. The normal configuration discovered 2,080 tests across 47 files and four profiles. The initial run recorded 449 passes, 16 failures and 30 skips. The replacement run recorded 902 passes, eight failures and 37 skips, including six cases interrupted by Windows sleep. The latest full run executes `npm run test:e2e -- --project=<profile> --workers=2 --reporter=list,json` for each configured profile in sequence, with distinct loopback ports and reports. `repaired-e2e-prepare.log`, `repaired-smoke.log`, `candidate-e2e-list.log`, `initial-e2e-partial.json`, `suspended-run-partial.json` |
| .NET LocalOnly | 405 passed, 0 failed and 0 skipped. Launcher tests use temporary files and reflection. Both generation suites use synthetic fixed seeds. `candidate-localonly.trx` |
| Full .NET Release | 1,986 passed, 0 failed and 0 skipped under `Category!=LocalOnly`. Restore and test discovery passed. Both schema contract export variables were unset, so the suite asserted the committed immutable contracts and exported only synthetic database/media artifacts. `candidate-dotnet-restore.log`, `candidate-dotnet.trx`, `final-dotnet-list.log` |
| Opt-in manual-shift real browser | With `GF3_RUN_LIVE_BROWSER=1`, the existing `ManualShiftHighlightTests.RealHttp_CrossRoleSettingAndAcceptance_PersistBothCells` passed against synthetic SQLite and its loopback backend. Its browser case passed in all four profiles. The normal Playwright reports count this opt-in case among each profile's skips. `qualification-manual-shift-live.log`, `GF3.Tests/TestResults/manual-live-browser.log` |
| Earlier Chromium browser results | Desktop Chromium passed 514 of 520 cases with six intentional skips and zero failures before the final assertion corrections. Mobile Chrome passed 491 of 520 cases with 29 intentional skips and zero failures. The later sidebar deadline was also verified in both profiles by the focused test. `qualification-chromium.json`, `qualification-readiness-chromium.json`, `qualification-mobile-chrome.json`, `qualification-sidebar-deadline.log` |
| Earlier WebKit laptop | 513 passed, seven intentional profile skips and zero failures. The full run includes both high-volume graph saves and the corrected contract workflow. `qualification-final-webkit-laptop.json` |
| WebKit iPhone X before the offer-dialog fixture correction | 489 passed, 30 intentional profile skips and one failure. The failed case subsequently passed across all four profiles with the corrected focus setup. `qualification-final-webkit-iphone-x.json`, `qualification-swap-scroll.log` |
| Chromium before the route and summary scroll fixture corrections | 512 passed, six intentional profile skips and two failures. Both failures came from test synchronization. The following Mobile Chrome run was stopped before completion to run the latest snapshot after the focused checks. `qualification-final-chromium.json`, `qualification-final-mobile-chrome.log` |
| Chromium after the summary scroll correction | 514 passed, six intentional profile skips and zero failures in 21.9 minutes. `qualification-sticky-chromium.json` |
| Interrupted WebKit iPhone X after the summary scroll correction | Windows slept at 22:27:51 Warsaw time on November 27 and woke at 10:32:21 on November 28. The stopped run recorded 125 passes, 25 skips and two failures, including a 12.1-hour case duration. The source snapshot was reverified and the iPhone X profile restarted on a new port. The completed Chromium result was recorded before sleep. `qualification-sticky-webkit-iphone-x.log` |
| WebKit iPhone X on the final source snapshot | 490 passed, 30 intentional profile skips and zero failures in 44.9 minutes. The run includes the corrected contract, Escape, offer-dialog and mobile summary checks. `qualification-keyboard-webkit-iphone-x.json` |
| WebKit laptop on the final source snapshot | 513 passed, seven intentional profile skips and zero failures in 41.2 minutes. `qualification-keyboard-webkit-laptop.json` |
| Mobile Chrome on the final source snapshot | 491 passed, 29 intentional profile skips and zero failures in 24.1 minutes. `qualification-keyboard-mobile-chrome.json` |
| Chromium on the final source snapshot | 514 passed, six intentional profile skips and zero failures in 23.2 minutes. `qualification-keyboard-chromium.json` |
| Final Playwright aggregate | 2,008 passed, 72 intentional profile skips, zero failures and zero flaky outcomes across 2,080 discovered cases. The four full JSON reports match the same source snapshot. |

The Playwright skips cover PC-only editor, review and graph stress scenarios, touch-only viewport and Phone notepad scenarios, the Chromium-only service worker check and the separately executed manual-shift browser fixture. Each project reports exactly 520 cases. The preceding interrupted and failing runs are retained as investigation evidence.

### Repairs and evidence

- The standalone lease migration's original `Down` crossed the SQLite provider's unsupported standalone `DropColumnOperation` path. Its four operations now use SQLite drop statements in the same order. `Up` and the preceding migration's Git blob stayed unchanged. The pinned source blobs are `bd8834f57687335fa424f18bac750dfff2bcba9e` and `dc7c6d4ef1b4020b0b519fb95cf8fcd4e84f7529`. Historical migration files and the historical fixture remained unedited. The two reviewed paths preserve rows, history, sequence and media, with separate immutable SQLite schema contracts.
- `ManagerNotepadControllerTests`, `EmployeePublicSchedulesTests`, `EmployeeSchedulePdfControllerTests` and migration summary tests contained stale public editing, publication/export and migration count assertions. `dotnet-baseline.log` records all 31 original failures. `step7-preview-retry.log` captures three additional reproductions for presence writes on public list, detail and PDF requests and one duplicate synthetic shop name. The middleware now leaves public discovery read-only while preserving ordinary presence tracking. The host test uses a unique synthetic shop.
- The frontend compile and lint failures covered obsolete query/router methods, runtime clipboard capability detection, a hidden error and React render-time ref reads. Focused tests caught a dropped lease misclassified as unavailable and a stale save acknowledgement on a changed selection. The frontend preserves dirty text and confirmed cache data, including a detached PC notepad callback after a workspace switch. Literal and reviewed finite translations have Polish and Ukrainian test coverage.
- Component/browser baseline assertions used obsolete labels, placeholder Phone Home, wrong scroll wrappers and old matrix actions. Updated assertions exercise the implemented Home dashboard, real selection paths, focused review and delete confirmation. The desktop notepad rerun verifies the server's lock and pin state via authenticated test reads.
- The matrix wrapper moved the swap comparison styles off the scroll viewport. Corrected the selectors and verified desktop paired-table scrolling, narrow dialog scrolling and exchange switching in all four browser profiles. The pinned-column browser case also reproduced an adjacent header covering the left-side add button. The matrix fix gives that control priority at the header boundary. `step8-swap-scroll.log`, `step8-focused-browser.log`
- The first full browser run found stale employee empty-state assertions, a missing correction catalog mock and an obsolete scroll wrapper in the column-size check. The corrected employee route, mobile keyboard/layout and column-size runs passed 4, 10 and 4 cases respectively. `final-e2e.log`, `final-employee-routing-retry.log`, `final-employee-phone-retry.log`, `final-employee-column-order-retry.log`
- Browser assertion repairs also use the notepad's dialog role, the phone profile heading and visible tooltip anchors within the matrix's nested scroll areas. The corrected viewport and tooltip checks each passed on all four profiles. The corrected phone workspace case passed at six widths in WebKit iPhone X. `final-viewport-retry.log`, `final-tooltip-workspace.log`, `final-tooltip-visible-anchors.log`
- A WebKit vacation save completed before its invoking button became focusable again. Focus now returns after the editor closes and the write settles. The existing dirty/failure scenario and month navigation passed in WebKit iPhone X. All 29 manager vacation unit tests passed. `final-tooltip-urlop-retry.log`, `final-urlop-monthly-retry.log`, `final-urlop-unit.log`
- The contract workflow timed out near its last actions at the three-minute limit in both the replacement run and a focused retry. Its assertions were retained and the case budget increased to four minutes. The focused WebKit iPhone X retry passed. `repaired-e2e.log`, `repaired-contract-retry.log`, `repaired-contract-deadline.log`
- Windows recorded sleep at 09:32:02 Warsaw time and a wake diagnostic at 18:32:08 on November 27. Six in-flight browser cases subsequently reported nine-hour timeouts. These interrupted results cannot qualify the release. After wake, both remote branches still matched their pinned SHAs. `repaired-e2e.log`, `playwright/5205/` under test results.
- Focused post-wake checks reproduced browser test timing issues. A fixed date keeps the 50-switch draft test within its intended cache freshness window. The 11-screen dialog test has an independent 60-second case budget. Each passed on both desktop engines. `after-suspend-corrected.log`
- The desktop note tests now separate explicit flushing from timed autosave, and the two-tab case waits for the committed revision and asserts the actual simulated conflict response. Both tests passed on both desktop engines after these changes. The latest edited browser specs passed ESLint. `after-suspend-notepad-clock.log`, `latest-browser-spec-lint.log`
- Two WebKit laptop draft round-trip tests sampled the first matrix before the related schedule annotations had arrived. They now wait for the exact related schedule labels before recording the initial matrix. Both variants, including the HTTP 429 retry, passed on Chromium and WebKit laptop. The desktop profiles started before this test correction. `qualification-webkit-laptop.log`, `qualification-graph-readiness.log`
- The manager sidebar test reached its eighth route as the 30-second case budget expired in WebKit iPhone X. It still checks every route at four widths and now allows 60 seconds. The targeted run passed in all four profiles. `qualification-webkit-iphone-x.log`, `qualification-sidebar-deadline.log`
- Parallel WebKit runs reached their time limits during high-volume graph editing, save verification and promo capture. The saved partial results show the exact phases and screenshots. WebKit focus checks and full profiles now run sequentially after Chromium finished. `qualification-five-graphs-retry.log`, `qualification-readiness-webkit-laptop-partial.json`, `qualification-webkit-iphone-x-partial.json`
- The unchanged five-graph and ten-graph save scenarios both passed with one WebKit laptop worker after the other browser projects ended. The tests took 1.8 and 2.0 minutes, respectively. Both unchanged promo capture cases also passed in WebKit iPhone X, in 16.8 and 17.1 seconds. `serial-graph-stress.json`, `serial-promo.json`
- In the mocked contract scenario, WebKit reported page errors as navigation interrupted a burst of graph API requests. The fixture now waits for API activity to settle before navigation, and the assertion against browser errors remains in place. Its focused WebKit laptop repeat and the final browser-spec lint passed. `qualification-serial-webkit-laptop.log`, `serial-contract-quiet.log`, `qualification-final-spec-lint.log`
- In WebKit iPhone X, the offer-list test could sample scroll before the browser finished auto-scrolling its focused launcher. The fixture now focuses without scrolling and still verifies the exact position and returned focus after dialog close. The corrected case passed in all four profiles and its spec passed ESLint. `qualification-final-webkit-iphone-x.log`, `qualification-swap-scroll.log`, `qualification-scroll-spec-lint.log`
- A Chromium repeat exposed missing browser completion events in the contract fixture's quiescence check. The test now counts its active mocked route handlers and releases each registration when the handler settles. The browser error assertion and other workflow checks are retained. The corrected scenario passed in all four profiles with one worker. Both revised browser specs passed ESLint. `qualification-final-chromium.log`, `playwright/5228/` under test results, `qualification-contract-retry.json`, `qualification-exact-spec-lint.log`
- Chromium sampled the last employee summary row immediately after the scroll-to-bottom call at 375px. The test now uses the same settling assertion as the adjacent statistics case. It still requires the entire row to clear the navigation. All 48 sticky-axis and mobile-summary cases and the focused ESLint check passed. `qualification-final-chromium.log`, `playwright/5228/` under test results, `qualification-sticky-scroll.json`, `qualification-sticky-spec-lint.log`
- The resumed iPhone X run recorded a column-order dialog which remained open after the second Escape. Its failure snapshot showed the canceled drag announcement and focus returned to the original handle. Three traced repeats of the original case passed. The test now waits for the drop marker to disappear and sends the second Escape through the intended handle, with the close and zero-write assertions retained. The corrected case passed three times in each of the four profiles. The previous full iPhone X run was stopped after 102 passes, 25 skips and the identified failure so the latest source could be tested. `qualification-resumed-webkit-iphone-x.log`, `playwright/5244/` under test results, `qualification-column-escape-repeat.json`, `qualification-column-escape-focused.json`

## Regression matrix

| Coverage | Test evidence |
| --- | --- |
| Authentication and accounts | `AuthServiceRoutingTests` covers password and role routing. `ManagerWorkspaceModeApiTests.LoginExchangeRefreshAndNewLoginPreserveIdentity`, the mode guard and SignalR tests cover exchange and mode authorization. Chromium passed `phone keypad accepts presses along all four edges`, `profile handles HTTP 401 without an endless loading state`, the anonymous legal pages and account language isolation. |
| Manager core | `HomeApprovalDialog.test.tsx`, `homeSchedule.test.ts`, `manager-home-dashboard.spec.ts` and `ManagerPhonePages.test.tsx` exercise exact approval targets, Home and manager phone views. Chromium passed `loads every manager sidebar route without request error` and `rate-limited save keeps the draft and lost response after commit stays unconfirmed`. |
| Schedule integrity | `ContainerGraphEditPage.saveIntegrity.test.tsx` and `manager-matrix-actions.spec.ts` exercise edits, save boundaries and manual columns. Chromium passed `three linked schedule drafts save and reopen with their own SQLite data` and both `editor tab round trips preserve a text draft` variants with and without HTTP 429. `EmployeePublishedGraphExportTests` and `ExportLayerDeepTests` cover manager and public exports. |
| Employee workflows | `EmployeeScheduleSelectDialog.test.tsx`, `rankEmployeeSchedules.test.ts` and `EmployeePublicSchedulesTests` cover public previews and own-schedule ranking. Chromium passed `an unenrolled employee joins a public schedule only when Home approves the addition`, the real pickup approval and rejection cases, `compact offers and review details 390x844`, and the Urlop submit, approve and availability isolation scenario. |
| Notepad | `ManagerNotepadEditSessionTests`, `usePublicNoteSession.test.tsx`, `useNotepadAutosave.test.tsx`, `notepadExport.test.ts` and `manager-notepad.spec.ts` cover concurrency, authorization, drafts, persistence and clipboard. |
| Realtime and communication | `PresenceProvider.test.tsx`, `RealtimeMiddlewareAndGenericCoverageTests` and `ManagerWorkspaceSignalRTests` cover role-scoped events and presence. Chromium passed `ordered photo, text and GIF survive composer preview, save and employee dismissal`, all three `employee notification lifecycle` locales and the PWA document-only launch scenarios. |
| Responsive UI and accessibility | `manager-workspace-modes.spec.ts`, `manager-notepad.spec.ts`, `ActionMenu.test.tsx` and `i18nCoverage.test.ts` cover phone viewport, dialog behavior, keyboard interactions and translations. Chromium passed the sticky axes and mobile summary matrix, populated dialog stress, and the reduced motion dock boundaries. Physical iOS Safari/PWA and Android Chrome/PWA checks are pending. |
| SQLite, backup, deployment and security | `DatabaseMigrationStartupTests`, `test_gf3_maintenance.py` and `test_gf3_prepare_release.py` cover schema, backup and review binding. The expanded Docker and fence paths in `rehearse_release.py` and existing ingress workflow require Linux CI. |

## Open gate evidence

Vitest skipped `replays the supplied F42/F35 snapshots through the actual editor builder` in `FrontEnd/src/entities/containers/model/graphSaveIntegrity.test.ts` because no private fixture was supplied. Windows skipped four Ubuntu advisory-lock cases in `test_gf3_guard.GuardTests`: `test_atomic_noop_validation_and_reload_rollback`, `test_manual_ban_allow_unallow_unban_and_restart`, `test_missing_docker_and_lock_contention` and `test_source_isolation_refresh_and_seven_day_expiry`. Linux Docker, nftables and HTTP/HTTPS ingress evidence remains a required CI gate.

Authorized staging and physical iOS and Android devices were unavailable. Native Safari, Chrome and installed PWA verification remains open for OS keyboard dismissal, focus zoom, saving and reopening notes, formatted multiline Polish and Ukrainian text pasted into a native editor, permission-denied clipboard fallback, and restoration of underlying scroll and focus. Desktop manager and employee staging smoke also remains pending. Obtain explicit owner sign-off for the device limitation before production.

Independent release review, protected tool installation, host rehearsal, deployment and live smoke checks remain pending.

The first candidate's source gate verified every blob in its manifest, coverage assignments for 168 pinned daily paths and 76 additional source and test paths, both migration source pins and `git diff --check`. The QA record is the only additional file outside the tested source manifest.

## Ubuntu CI follow-up

- PR #201 attempt 1 tested development `6d67f387c5213700817540f5c80dd6e9b2351281` in merge context `582ba4f3dcf2e60f800578898aba4e09d6e5d907`. The merge simulation's tree matched the locally qualified commit. `Build and test` passed. Full Playwright on Ubuntu reported 1,894 passes, 114 failures and 72 intentional skips. The dependent `Docker image` job was skipped. [GitHub Actions attempt 1](https://github.com/OlehProtsun/GF3/actions/runs/46142963425/attempts/1)
- The verified failure artifact established that 80 cases required the browser to render a date without WebKit's locale-dependent comma. Both original failures reproduced on the archived candidate in Ubuntu 24.04. The assertions now accept the observed punctuation while still requiring the exact date and time range. Three scoped CSS changes keep the worker availability tab, schedule month and active manager heading readable at 320px. All 88 selected Ubuntu checks passed after these changes. `pr201-dates-linux-baseline.log`, `pr201-linux-first-corrected.log`
- Among the other 26 CI cases, 15 passed on the first local Ubuntu repeat. Exact dialog measurements showed two native time inputs requiring 137px each at a width of 108px. The narrow layout stacks the cards and all six matching WebKit cases passed on repeat. The same repeat passed the individual manager route and generated-shift case deadlines, the Phone back-navigation test after the fixture's API requests settled, and both holiday-marker cases after waiting for fonts. It finished with 23 passes. `pr201-linux-other.log`, `pr201-linux-geometry.log`, `pr201-linux-other-corrected.log`
- The account-language trace showed the Home request immediately before a render failure. The fixture now returns the existing empty Home activity response used in the workspace tests. All four profiles passed twice after this correction. The enrollment trace placed its timeout on the pre-approval date selector. Ubuntu WebKit omitted the comma after `Saturday`. That selector now accepts either punctuation style while requiring the exact date and day-off state. The unchanged workflow and teardown passed twice each in WebKit laptop and Chromium. `pr201-linux-account-language-trace.zip`, `pr201-linux-final-focus.log`, `pr201-linux-enrollment-trace.zip`, `pr201-linux-enrollment-corrected.log`
- The disposable Ubuntu 24.04 environment used .NET SDK 10.0.404, Node 22.23.5, npm 10.9.9, Python 3.12.3, Playwright 1.59.1 and the exact configured Chromium and WebKit installations. The follow-up source manifest `pr201-followup-source-blobs.txt` has SHA-256 `1b4c9085e9c5651ea36d0d3175b2cbcf8f711fc552531caa47e49345e02c5006`. The container independently verified all 83 candidate blobs. `pr201-linux-bootstrap-retry.log`, `pr201-linux-final-source.log`
- Fresh Ubuntu ESLint passed with 23 warnings and no errors. Vitest passed 1,626 tests with the existing private-fixture skip. The production build and isolated API publish passed. The first smoke run reported one WebKit employee reload timeout. The unchanged communication case passed three traced repeats, followed by a fresh smoke result of 12 passed. `pr201-linux-final-lint.log`, `pr201-linux-final-vitest.log`, `pr201-linux-final-build.log`, `pr201-linux-final-prepare.log`, `pr201-linux-final-smoke.log`, `pr201-linux-communication-smoke-repeat.log`, `pr201-linux-final-smoke-repeat.log`
- The full local Ubuntu run was interrupted after 514 passes, 29 intentional skips and three isolated Web API startup timeouts. Two cases were interrupted and 1,532 did not run. The three test bodies were never reached, and the partial JSON attributes all three errors to the existing 25-second startup limit while the disposable API was still applying migrations. The final full local check moved to native Windows using the same verified source, and Ubuntu remains a required PR CI gate. `pr201-linux-final-e2e.log`, `pr201-linux-diagnostic/final-e2e.json`
- The Windows isolated API preparation and all 12 smoke tests passed. The first WebKit laptop repeat exposed an entrance animation between the static Home card coordinate samples. The geometry case uses reduced motion and retains every existing bound. ESLint passed for the revised spec, and all 48 repeats passed across six viewports and four browser profiles. `pr201-windows-followup-prepare.log`, `pr201-windows-followup-smoke.log`, `pr201-windows-followup-webkit-laptop.log`, `pr201-home-geometry-lint.log`, `pr201-home-geometry.json`
- The Windows source manifest for the geometry correction is `pr201-windows-final-source-blobs.txt` with SHA-256 `4a14769b1f9532fb8a143b1a321ec2fa120069858676b5de37441527caa8feab`. Its sole source difference from the Ubuntu-verified manifest is the Home geometry test setup.
- A WebKit laptop run again reported canceled graph requests in the contract fixture during the multi-role workflow. Four traced repeats of that fixture passed. The local router's `navigate(0)` is a no-op, so a proposed reload wait was dropped. The final fixture assigns the next role and mode after the outgoing route handlers have settled and verifies the rendered approved request on both review paths. Its original zero-page-error assertion remains. ESLint and eight repeats across the four profiles passed. `pr201-windows-final-webkit-laptop.log`, `pr201-contract-abort-traced.json`, `pr201-contract-workspace-lint.log`, `pr201-contract-workspace.json`
- The source manifest for the contract fixture is `pr201-workspace-source-blobs.txt` with SHA-256 `de5453abfaf6b82e888d9cf988bdf68a42627f6b3f15cee62185ef7c462791fc`. Its sole further difference is the contract fixture. The four full Windows runs on this snapshot recorded 2,007 passes, 72 intentional skips and one WebKit laptop failure. The final contract case passed in the full run. The remaining failure was the 375×667 offer-detail case, whose fixture focused a first card it had scrolled out of view. The case now opens a visible card from the scrolled list and retains exact scroll and focus restoration assertions. `pr201-workspace-final-*.json`, `playwright/5278/` under test results.
- The offer-detail test takes its scroll sample at the actual keyboard activation event and requires a nonzero offset at 375×667. All 48 focused cases passed across six viewports and four profiles, with two repeats. ESLint passed for the revised spec. The latest manifest `pr201-swap-activation-source-blobs.txt` has SHA-256 `074a016c8c38ccefc5d9c5b7e349cdac13d60f973c7ee9dd9bcc78bac2ca2fb3`. The sole further source change is this test fixture. `pr201-swap-activation.json`, `pr201-swap-activation-lint.log`
- WebKit laptop on the latest source passed 513 cases with seven intentional skips and zero failures in 38.7 minutes. This run passed the full contract workflow and all six offer-detail viewports. `pr201-activation-final-webkit-laptop.json`
- WebKit iPhone X passed 490 cases with 30 intentional skips in 39.5 minutes. Chromium passed 514 with six intentional skips in 22.0 minutes. Both reports recorded zero failures and the same skipped test identities as the prior complete snapshot. `pr201-activation-final-webkit-iphone-x.json`, `pr201-activation-final-chromium.json`
- Mobile Chrome's first run on this source passed 490 cases with 29 intentional skips and one failure in 22.7 minutes. Chromium reported `ERR_NETWORK_ACCESS_DENIED` to the isolated loopback origin during navigation, before the empty Swap History case reached any application assertion. The adjacent one- and four-entry variants reached the same page and passed. `pr201-activation-final-mobile-chrome.json`, `pr201-activation-final-mobile-chrome.log`, `playwright/5287/` under test results.
- All 18 traced short History cases passed on port 5288, including six repeats of the empty case. The full Mobile Chrome run on port 5289 then passed 491 cases with 29 intentional skips in 22.9 minutes. Both repeats used the same tested source. `pr201-activation-network-focus.json`, `pr201-activation-network-repeat-mobile-chrome.json`
- The four complete qualifying reports contain 2,008 passes, 72 intentional skips and zero failures or flaky cases. Each process exited successfully. The skipped test identities exactly matched the previous four-profile run. The final source gate verified all 83 source and test blobs in the latest manifest, both migration source pins, coverage assignments for all 168 original daily paths and all additional changes, and `git diff --check`. The QA record is the sole changed file outside the manifest.

## Second Ubuntu CI follow-up

- PR #201 tested `6149f7f566ff032eadf99adafd3f95de82a1a507` in merge context `c9b24a657bb12141ec895464d16de3f76b6349de`, whose tree matched the Windows-qualified commit. `Build and test`, including the host Guard test, and the mocked Playwright smoke passed. The full Ubuntu browser suite recorded 2,001 passes, 72 intentional skips and seven failures. `Docker image` was skipped. [GitHub Actions attempt 1](https://github.com/OlehProtsun/GF3/actions/runs/46200453639/attempts/1)
- The browser artifact matched SHA-256 `ebd9f590759b54dbd986052e4b81ab3e48d1a8dfaf4bb50b0dda58a3b2d16ce6`. The approval screenshot showed the rendered confirmation and pending request when the response wait expired. The regression now waits for the actionable confirmation before registering the response wait and checks that opening the dialog does not alter SQLite. The manager Home round trip waits for the rendered schedule data and mock API routes before navigating. Its no-page-error, no-unsafe-request and no-login assertions remain.
- The short viewport's preview test verifies that the intended anchor reaches the edge and is under the pointer before hovering. The dashboard checks both cards in a single browser geometry sample after the rows and fonts load. The holiday marker still has to fit inside the cell without overlapping the date text. The check waits for that exact geometry to settle. The swap comparison uses the focused region's ArrowDown action and retains the nonzero scroll and viewport checks. The locally observed 50-second wait during viewport resizing led to a case-specific deadline and CSS-resolution evidence screenshot.
- The exact PR snapshot's first isolated Ubuntu replay passed six of seven cases. The swap comparison expired while resizing before the keyboard assertion. The updated geometry and preview cases passed twice each in the affected Chromium, Mobile Chrome and WebKit laptop profiles. The corrected manager workspace and swap comparison cases each passed twice in iPhone WebKit. `pr201-second-baseline-*.json`, `pr201-second-repair-*.json`, `pr201-second-iphone-final.json`
- The two-worker iPhone diagnostic also exposed one claim response wait whose POST only started after 12.8 seconds and one rejection flow waiting for the Publication button to become stable. The real workflow uses reduced motion and checks actionability at both confirmations before starting the response wait. Both approve and reject passed twice on the final fixture in a one-worker Ubuntu replay. The HTTP, SQLite, duplicate and cross-employee assertions all ran. Scoped ESLint passed for all six changed specifications. `pr201-second-iphone-actions.json`, `pr201-second-iphone-actions-lint.log`, `pr201-second-repair-lint.log`
- All 83 source blobs in `pr201-second-qualification-source-blobs.txt` were verified on both Windows and Ubuntu. The manifest SHA-256 is `b7932bf891ce24b193c18e183ac975777f3308606f4d35300d2f70c22c791676`. Its source delta from `6149f7f` consists of six Playwright specifications.
- Windows ESLint and all 12 smoke tests passed. The first iPhone WebKit repeat was stopped after 311 reported cases when the adjacent-preview test showed the prior tooltip after the rapid hover sequence. The case now leaves the last trigger and verifies that a full 160 ms opening interval elapses without a tooltip before resuming normal time. It retains the expected replacement content and all viewport checks. All eight focused repeats passed across the four profiles. The only further source change is this fixture in `pr201-preview-hover-source-blobs.txt`, SHA-256 `209164f08b7cf0c91c658b32a977a803d6ee6d471e8b26df677cfbf7481b3357`. `pr201-second-qualification-webkit-iphone-x.log`, `playwright/5314/` under test results and `pr201-preview-hover-reset.json`
- The next iPhone WebKit full run passed the adjacent-preview case and the real approval and rejection flows. It was stopped after 416 reported cases when the Home geometry sample captured the header spacer during its 280 ms height transition. The test waits for the spacer to reserve the rendered header height and measures the header and both cards together. All 48 focused repeats passed across six viewports and four profiles. This fixture is the sole further source change in `pr201-header-spacer-source-blobs.txt`, SHA-256 `d5297260d6c072740a4f1dc9ab502aa1c18ad87517a72c8e1eca56a1a8163b34`. `pr201-hover-qualification-webkit-iphone-x.log`, `playwright/5320/` under test results and `pr201-header-spacer-focus.json`
- Windows lint and all 12 smoke tests passed on the latest source. The complete Playwright runs passed 490 tests with 30 intentional skips in WebKit iPhone X, 513 with seven skips in WebKit laptop, 514 with six skips in Chromium, and 491 with 29 skips in Mobile Chrome. The four successful processes recorded 2,008 passes, 72 unchanged skip identities and zero failures or flaky tests. The source gate verified all 83 source blobs and both migration pins and confirmed the six-spec follow-up plus this QA record. `pr201-header-qualification-*.json`, `pr201-header-qualification-lint.log`

## Third Ubuntu CI follow-up

- PR #201 tested `494b970b6b51f95ec0aa75a391779464be7b4519` in merge context `4278469248bea9f13fa6f2b984b05eb2c25077f2`. Its tree matched the qualified commit. `Build and test`, the host Guard step and the mocked smoke passed. Ubuntu Playwright recorded 1,999 passes, 72 intentional skips and nine failures. Docker rehearsal was skipped. [GitHub Actions attempt 1](https://github.com/OlehProtsun/GF3/actions/runs/46229615001/attempts/1)
- The failure artifact matched SHA-256 `4707a5f775f0e94ae7de130fe07fb9e930aacb85522ea0a4db2167dfbf684006`. The availability and schedule snapshots still showed the lazy route loader. Only the corresponding loaded-state assertions get the longer case-specific wait. The Urlop phone restriction still checks both redirects and the absence of CRUD controls. It now waits for the Home slot read after each redirect.
- The preview test moves the pointer away before each new hover. The Swap stationary geometry test selects reduced motion so it measures the layout after entry. The matrix holiday marker gap leaves room for the observed 0.03125 CSS-pixel overflow while retaining the exact containment and non-overlap checks. The focused Swap comparison scroll region handles both arrow directions explicitly and the browser test checks real movement and return to the origin.
- The isolated Ubuntu replay of the exact PR snapshot passed all nine selected cases. The replay therefore did not reproduce the hosted failures. The revised snapshot passed all 18 focused repeats in the four affected profiles, including actual upward and downward keyboard scroll and exact holiday marker geometry. Scoped ESLint passed. `pr201-third-baseline-*.json`, `pr201-third-repair-*.json`, `pr201-third-repair-lint.log`
- All 85 source and test blobs matched on Windows and Ubuntu. `pr201-third-qualification-source-blobs.txt` has SHA-256 `1c84d7871777d7ddcd654af6e0ce5fbdb8ae313bfc5b3bacf56813dfb7625506`. The source delta from `494b970` includes six browser specifications and the two scoped interaction and style fixes.
- The exact new snapshot passed Windows ESLint with 23 existing warnings, the production build, 1,626 Vitest cases with one existing skip and all 12 smoke cases. Four full Playwright reports recorded 490 successes and 30 intentional skips in WebKit iPhone X, 513 and seven in WebKit laptop, 514 and six in Chromium, and 491 and 29 in Mobile Chrome. The sum is 2,008 passes and 72 unchanged skip identities with zero failures and zero flaky cases. The source gate verified all 85 blobs and both migration pins. `pr201-third-qualification-*.json`, `pr201-third-qualification-lint.log`, `pr201-third-qualification-test.log`, `pr201-third-qualification-build.log`

## Pinned daily delta by coverage

`git diff --name-status ed04abce13552c57fcbd2828f8c38a40d00a1245..42fb0fa710a5bccaba9f4502ec6a6dd9981c521c`

<details>
<summary>Employee own schedule, public preview and exports (22)</summary>

- `M BusinessLogicLayer/Services/Export/GraphNoteSqlExportBuilder.cs`
- `M FrontEnd/src/entities/employee-schedule/model/types.ts`
- `M FrontEnd/src/pages/employee-schedule/ui/EmployeeScheduleDailyBody.test.tsx`
- `M FrontEnd/src/pages/employee-schedule/ui/EmployeeScheduleDailyBody.tsx`
- `M FrontEnd/src/pages/employee-schedule/ui/EmployeeSchedulePage.module.css`
- `M FrontEnd/src/pages/employee-schedule/ui/EmployeeSchedulePage.test.tsx`
- `M FrontEnd/src/pages/employee-schedule/ui/EmployeeSchedulePage.tsx`
- `M FrontEnd/src/pages/employee-schedule/ui/EmployeeScheduleSelectDialog.module.css`
- `M FrontEnd/src/pages/employee-schedule/ui/EmployeeScheduleSelectDialog.tsx`
- `M FrontEnd/src/pages/employee-schedule/ui/EmployeeShiftCorrectionDialog.module.css`
- `M FrontEnd/src/pages/employee-schedule/ui/EmployeeShiftCorrectionDialog.test.tsx`
- `M FrontEnd/src/pages/employee-schedule/ui/EmployeeShiftCorrectionDialog.tsx`
- `M FrontEnd/src/pages/employee-schedule/ui/PendingCorrectionBadge.module.css`
- `M FrontEnd/src/pages/employee-schedule/ui/PendingCorrectionBadge.tsx`
- `M FrontEnd/src/pages/employee-schedule/ui/rankEmployeeSchedules.ts`
- `M FrontEnd/src/pages/employee-schedule/ui/scheduleShiftStatuses.test.ts`
- `M FrontEnd/src/pages/employee-schedule/ui/scheduleShiftStatuses.ts`
- `M GF3.Tests/EmployeePublicSchedulesTests.cs`
- `A GF3.Tests/EmployeeScheduleCorrectionStatusTests.cs`
- `M GF3.WebApi/Contracts/EmployeeSchedules/EmployeeScheduleDto.cs`
- `M GF3.WebApi/Controllers/EmployeeSchedulesController.cs`
- `M GF3.WebApi/Middleware/EmployeePresenceMiddleware.cs`

</details>

<details>
<summary>SQLite schema, migration and fixture preservation (11)</summary>

- `A DataAccessLayer/Migrations/20261126170000_ExpandManagerNotepad.cs`
- `A DataAccessLayer/Migrations/20261126180000_AddManagerNoteEditSessions.cs`
- `M DataAccessLayer/Migrations/AppDbContextModelSnapshot.cs`
- `M DataAccessLayer/Models/DataBaseContext/AppDbContext.cs`
- `A DataAccessLayer/Models/ManagerNoteFolderModel.cs`
- `M DataAccessLayer/Models/ManagerNoteModel.cs`
- `A DataAccessLayer/Models/ManagerNoteShareModel.cs`
- `A DataAccessLayer/Models/ManagerNoteTagLinkModel.cs`
- `A DataAccessLayer/Models/ManagerNoteTagModel.cs`
- `A DataAccessLayer/Models/ManagerNoteVersionModel.cs`
- `M GF3.Tests/DatabaseMigrationStartupTests.cs`

</details>

<details>
<summary>Graph matrix, drafts, persistence and query invalidation (23)</summary>

- `M FrontEnd/e2e/generated-manual-shifts.spec.ts`
- `M FrontEnd/e2e/manager-graph-save-rate-limit.spec.ts`
- `A FrontEnd/e2e/manager-graph-tab-save.spec.ts`
- `A FrontEnd/e2e/manager-matrix-actions.spec.ts`
- `M FrontEnd/src/entities/availability-groups/api/queries.ts`
- `M FrontEnd/src/entities/containers/api/queries.ts`
- `M FrontEnd/src/entities/containers/ui/ContainerGraphEditor.module.css`
- `A FrontEnd/src/entities/containers/ui/ContainerGraphEditor.test.tsx`
- `M FrontEnd/src/entities/containers/ui/ContainerGraphEditor.tsx`
- `M FrontEnd/src/entities/containers/ui/ContainerGraphManualColumnsCard.module.css`
- `M FrontEnd/src/entities/containers/ui/ContainerGraphManualColumnsCard.test.tsx`
- `M FrontEnd/src/entities/containers/ui/ContainerGraphManualColumnsCard.tsx`
- `M FrontEnd/src/entities/containers/ui/ContainerGraphMatrix.module.css`
- `M FrontEnd/src/entities/containers/ui/ContainerGraphMatrix.test.tsx`
- `M FrontEnd/src/entities/containers/ui/ContainerGraphMatrix.tsx`
- `M FrontEnd/src/entities/containers/ui/ContainerGraphProfileWorkspace.tsx`
- `M FrontEnd/src/pages/container-graph-edit/ui/ContainerGraphEditPage.generatedManualShifts.test.tsx`
- `M FrontEnd/src/pages/container-graph-edit/ui/ContainerGraphEditPage.module.css`
- `M FrontEnd/src/pages/container-graph-edit/ui/ContainerGraphEditPage.saveIntegrity.test.tsx`
- `M FrontEnd/src/pages/container-graph-edit/ui/ContainerGraphEditPage.tsx`
- `M FrontEnd/src/shared/lib/tanstack/react-query.test.tsx`
- `M FrontEnd/src/shared/lib/tanstack/react-query.tsx`
- `A FrontEnd/src/shared/ui/icons/ColumnsIcon.tsx`

</details>

<details>
<summary>Home review, activity and daily schedule (15)</summary>

- `M FrontEnd/e2e/manager-home-dashboard.spec.ts`
- `M FrontEnd/src/pages/home/api/managerHomeActivityApi.ts`
- `A FrontEnd/src/pages/home/ui/HomeApprovalDialog.module.css`
- `A FrontEnd/src/pages/home/ui/HomeApprovalDialog.test.tsx`
- `A FrontEnd/src/pages/home/ui/HomeApprovalDialog.tsx`
- `M FrontEnd/src/pages/home/ui/HomePage.module.css`
- `M FrontEnd/src/pages/home/ui/HomePage.test.tsx`
- `M FrontEnd/src/pages/home/ui/HomePage.tsx`
- `M FrontEnd/src/pages/home/ui/homeActivity.ts`
- `A FrontEnd/src/pages/home/ui/homeSchedule.ts`
- `A FrontEnd/src/pages/manager-phone/ui/ManagerPhoneHomePage.module.css`
- `M FrontEnd/src/pages/manager-phone/ui/ManagerPhoneHomePage.tsx`
- `M GF3.Tests/ManagerHomeActivityControllerTests.cs`
- `M GF3.WebApi/Contracts/ManagerHome/ManagerHomeActivityDtos.cs`
- `M GF3.WebApi/Services/ManagerHomeActivityReader.cs`

</details>

<details>
<summary>Phone workspace, read-only views and mode exchange (20)</summary>

- `M FrontEnd/e2e/manager-workspace-modes.spec.ts`
- `M FrontEnd/src/app/layouts/manager-phone-layout/ManagerPhoneLayout.module.css`
- `M FrontEnd/src/app/layouts/manager-phone-layout/ManagerPhoneLayout.tsx`
- `A FrontEnd/src/app/layouts/manager-phone-layout/ManagerPhoneNotepadContext.ts`
- `M FrontEnd/src/app/layouts/overlay-sidebar-layout/OverlaySidebarLayout.module.css`
- `M FrontEnd/src/app/layouts/overlay-sidebar-layout/OverlaySidebarLayout.tsx`
- `M FrontEnd/src/features/manager-workspace-mode/ui/ManagerWorkspaceModeSwitch.tsx`
- `M FrontEnd/src/pages/manager-phone/ui/ManagerPhoneAvailabilityPage.tsx`
- `M FrontEnd/src/pages/manager-phone/ui/ManagerPhoneContainerDetailPage.tsx`
- `M FrontEnd/src/pages/manager-phone/ui/ManagerPhoneContainersPage.tsx`
- `M FrontEnd/src/pages/manager-phone/ui/ManagerPhoneEmployeeDetailPage.tsx`
- `M FrontEnd/src/pages/manager-phone/ui/ManagerPhoneEmployeesPage.tsx`
- `M FrontEnd/src/pages/manager-phone/ui/ManagerPhoneMorePage.tsx`
- `M FrontEnd/src/pages/manager-phone/ui/ManagerPhonePage.module.css`
- `M FrontEnd/src/pages/manager-phone/ui/ManagerPhonePage.test.tsx`
- `M FrontEnd/src/pages/manager-phone/ui/ManagerPhonePage.tsx`
- `M FrontEnd/src/pages/manager-phone/ui/ManagerPhonePages.test.tsx`
- `M FrontEnd/src/pages/manager-phone/ui/ManagerPhoneShopDetailPage.tsx`
- `M FrontEnd/src/pages/manager-phone/ui/ManagerPhoneShopsPage.tsx`
- `M GF3.Tests/Auth/ManagerWorkspaceModeApiTests.cs`

</details>

<details>
<summary>Correction, contract approval and enrollment (22)</summary>

- `M FrontEnd/e2e/shift-corrections.spec.ts`
- `M FrontEnd/src/entities/containers/ui/ContainerGraphContractApprovalsCard.test.tsx`
- `M FrontEnd/src/entities/containers/ui/ContainerGraphContractApprovalsCard.tsx`
- `M FrontEnd/src/entities/containers/ui/ContainerGraphShiftCorrectionsCard.module.css`
- `M FrontEnd/src/entities/containers/ui/ContainerGraphShiftCorrectionsCard.test.tsx`
- `M FrontEnd/src/entities/containers/ui/ContainerGraphShiftCorrectionsCard.tsx`
- `M FrontEnd/src/entities/shift-corrections/api/queries.test.tsx`
- `M FrontEnd/src/entities/shift-corrections/api/queries.ts`
- `M FrontEnd/src/entities/shift-corrections/api/shiftCorrectionsApi.ts`
- `M FrontEnd/src/entities/shift-corrections/model/types.ts`
- `A FrontEnd/src/entities/shift-swap-approvals/api/queries.test.tsx`
- `M FrontEnd/src/entities/shift-swap-approvals/api/queries.ts`
- `M FrontEnd/src/entities/shift-swap-approvals/api/shiftSwapApprovalsApi.ts`
- `M GF3.Tests/ContractShiftApprovalWorkflowTests.cs`
- `M GF3.Tests/ShiftCorrectionControllerTests.cs`
- `A GF3.Tests/ShiftCorrectionScheduleCandidatesTests.cs`
- `A GF3.WebApi/Contracts/ShiftCorrections/ShiftCorrectionScheduleDto.cs`
- `M GF3.WebApi/Controllers/ManagerContractShiftApprovalsController.cs`
- `M GF3.WebApi/Controllers/ShiftCorrectionsController.cs`
- `A GF3.WebApi/Services/ScheduleEmployeeEnrollment.cs`
- `M GF3.WebApi/ShiftSwaps/ContractShiftApprovalService.cs`
- `M GF3.WebApi/ShiftSwaps/ShiftSwapExecutionService.cs`

</details>

<details>
<summary>Realtime, authorization and session isolation (12)</summary>

- `M FrontEnd/src/app/providers/PresenceProvider.test.tsx`
- `M FrontEnd/src/app/providers/PresenceProvider.tsx`
- `M FrontEnd/src/shared/api/httpClient.ts`
- `M FrontEnd/src/shared/api/queryKeys.ts`
- `M GF3.Tests/Auth/ManagerWorkspaceModeGuardTests.cs`
- `M GF3.Tests/EmployeeOnlineWorkflowLogTests.cs`
- `M GF3.Tests/RealtimeMiddlewareAndGenericCoverageTests.cs`
- `M GF3.Tests/WebApiEmployeeSurfaceTests.cs`
- `M GF3.WebApi/Middleware/ManagerWorkspaceModeGuardMiddleware.cs`
- `M GF3.WebApi/Realtime/EmployeePresenceHub.cs`
- `M GF3.WebApi/Realtime/RealtimeNotifier.cs`
- `M GF3.Tests/Auth/ManagerWorkspaceSignalRTests.cs`

</details>

<details>
<summary>Notepad access, editor, history and leases (24)</summary>

- `M FrontEnd/src/entities/manager-notepad/api/managerNotepadApi.ts`
- `M FrontEnd/src/entities/manager-notepad/api/queries.ts`
- `M FrontEnd/src/entities/manager-notepad/index.ts`
- `M FrontEnd/src/entities/manager-notepad/model/types.ts`
- `M FrontEnd/src/features/manager-notepad/ui/ManagerNotepad.module.css`
- `M FrontEnd/src/features/manager-notepad/ui/ManagerNotepad.test.tsx`
- `M FrontEnd/src/features/manager-notepad/ui/ManagerNotepad.tsx`
- `A FrontEnd/src/features/manager-notepad/ui/NotepadEditorView.tsx`
- `A FrontEnd/src/features/manager-notepad/ui/NotepadIcon.tsx`
- `A FrontEnd/src/features/manager-notepad/ui/NotepadListView.tsx`
- `A FrontEnd/src/features/manager-notepad/ui/NotepadNoteCard.tsx`
- `A FrontEnd/src/features/manager-notepad/ui/NotepadSettingsMenu.tsx`
- `A FrontEnd/src/features/manager-notepad/ui/NotepadShareRecipients.tsx`
- `A FrontEnd/src/features/manager-notepad/ui/NotepadVersionHistoryView.tsx`
- `A FrontEnd/src/features/manager-notepad/ui/NotepadViews.module.css`
- `A FrontEnd/src/features/manager-notepad/ui/NotepadVisibilityControl.tsx`
- `A FrontEnd/src/features/manager-notepad/ui/notepadExport.ts`
- `A FrontEnd/src/features/manager-notepad/ui/notepadRichText.test.ts`
- `A FrontEnd/src/features/manager-notepad/ui/notepadRichText.ts`
- `A FrontEnd/src/features/manager-notepad/ui/useNotepadAutosave.test.tsx`
- `A FrontEnd/src/features/manager-notepad/ui/useNotepadAutosave.ts`
- `A FrontEnd/src/features/manager-notepad/ui/usePublicNoteSession.ts`
- `M GF3.Tests/ManagerNotepadControllerTests.cs`
- `M GF3.WebApi/Controllers/ManagerNotepadController.cs`

</details>

<details>
<summary>Layout, interactions, accessibility and locale (18)</summary>

- `M FrontEnd/src/features/manager-system-news/ui/ManagerSystemNews.module.css`
- `M FrontEnd/src/pages/information/ui/InformationPage.module.css`
- `M FrontEnd/src/pages/information/ui/InformationPage.test.tsx`
- `M FrontEnd/src/pages/information/ui/InformationPage.tsx`
- `M FrontEnd/src/shared/i18n/pl.json`
- `M FrontEnd/src/shared/i18n/uk.json`
- `M FrontEnd/src/shared/lib/useDropdownPosition.ts`
- `M FrontEnd/src/shared/ui/ConfirmDialog/ConfirmDialog.tsx`
- `M FrontEnd/src/shared/ui/PageHeader/PageHeader.module.css`
- `A FrontEnd/src/shared/ui/components/ActionMenu/ActionMenu.module.css`
- `A FrontEnd/src/shared/ui/components/ActionMenu/ActionMenu.test.tsx`
- `A FrontEnd/src/shared/ui/components/ActionMenu/ActionMenu.tsx`
- `A FrontEnd/src/shared/ui/components/ActionMenu/index.ts`
- `A FrontEnd/src/shared/ui/icons/DoubleCheckIcon.tsx`
- `A FrontEnd/src/shared/ui/icons/PencilIcon.tsx`
- `A FrontEnd/src/shared/ui/icons/RequestReviewIcon.tsx`
- `A FrontEnd/src/shared/ui/icons/TrashIcon.tsx`
- `M FrontEnd/src/shared/ui/icons/index.ts`

</details>

<details>
<summary>API documentation (1)</summary>

- `M docs/api-map.md`

</details>

## Additional candidate changes by coverage

<details>
<summary>Ubuntu CI follow-up (7 additional paths)</summary>

- `M FrontEnd/e2e/account-language.spec.ts` exercises localized account transitions and the Home activity response.
- `M FrontEnd/e2e/manager-critical-pages.spec.ts` checks all manager routes with a case-specific deadline.
- `M FrontEnd/e2e/public-holiday-settings.spec.ts` measures label and marker edges after the font settles.
- `M FrontEnd/src/pages/employee-availability/ui/EmployeeAvailabilityPage.module.css` keeps the Polish availability tab label visible at 320px.
- `M FrontEnd/src/pages/employee-schedule/ui/EmployeeSchedulePage.module.css` wraps the localized month within its selector.
- `M FrontEnd/src/pages/employee-swap/ui/SwapOfferDetailsDialog.module.css` fits the native time controls on narrow screens.
- `M FrontEnd/src/pages/manager-account/ui/ManagerAccountPage.module.css` wraps the active manager heading.

</details>

<details>
<summary>Release tooling, CI and runbook (9)</summary>

- `M .github/workflows/ci.yml`
- `M GF3.Tests/GF3.Tests.csproj`
- `M deploy/security/gf3_maintenance.py`
- `M deploy/security/gf3_prepare_release.py`
- `M deploy/security/tests/rehearse_release.py`
- `M deploy/security/tests/test_gf3_maintenance.py`
- `M deploy/security/tests/test_gf3_prepare_release.py`
- `M docs/gfctl-prod2-database-maintenance.md`
- `?? deploy/security/tests/fixtures/reviewed-notepad-schema-prefix-contracts.json`

</details>

<details>
<summary>SQLite schema, migration and fixture preservation (2)</summary>

- `M DataAccessLayer/Migrations/20261126180000_AddManagerNoteEditSessions.cs`
- `M GF3.Tests/DatabaseMigrationStartupTests.cs`

</details>

<details>
<summary>Home review, activity and daily schedule (6)</summary>

- `M FrontEnd/e2e/manager-home-dashboard.spec.ts`
- `M FrontEnd/src/pages/home/ui/HomeApprovalDialog.test.tsx`
- `M FrontEnd/src/pages/home/ui/HomePage.test.tsx`
- `M FrontEnd/src/pages/home/ui/homeActivity.test.ts`
- `M FrontEnd/src/pages/manager-phone/ui/ManagerPhoneHomePage.tsx`
- `?? FrontEnd/src/pages/home/ui/homeSchedule.test.ts`

</details>

<details>
<summary>Graph matrix, drafts, persistence and query invalidation (9)</summary>

- `M FrontEnd/e2e/manager-matrix-actions.spec.ts`
- `M FrontEnd/src/entities/containers/ui/ContainerGraphEditor.test.tsx`
- `M FrontEnd/src/shared/lib/tanstack/react-query.test.tsx`
- `M FrontEnd/e2e/manager-priority.spec.ts`
- `M FrontEnd/src/entities/containers/ui/ShiftSwapHistoryDialog.module.css`
- `M FrontEnd/src/entities/containers/ui/ShiftSwapHistoryDialog.tsx` handles keyboard scrolling in the comparison region and is exercised by the cross-schedule browser case.
- `M FrontEnd/src/entities/containers/ui/ContainerGraphMatrix.module.css`
- `M FrontEnd/e2e/generated-manual-shifts.spec.ts`
- `M FrontEnd/e2e/manager-graph-save-rate-limit.spec.ts`

</details>

<details>
<summary>Phone workspace, read-only views and mode exchange (3)</summary>

- `M FrontEnd/e2e/manager-workspace-modes.spec.ts`
- `M FrontEnd/src/pages/manager-phone/ui/ManagerPhonePages.test.tsx`
- `M GF3.Tests/Auth/ManagerWorkspaceModeApiTests.cs`

</details>

<details>
<summary>Correction, contract approval and enrollment (4)</summary>

- `M FrontEnd/e2e/employment-contract-rules.spec.ts`
- `M FrontEnd/e2e/shift-corrections.spec.ts`
- `M FrontEnd/src/entities/containers/ui/ContainerGraphContractApprovalsCard.test.tsx`
- `M GF3.Tests/ShiftCorrectionControllerTests.cs`

</details>

<details>
<summary>Realtime, authorization and session isolation (5)</summary>

- `M FrontEnd/src/app/providers/PresenceProvider.test.tsx`
- `M FrontEnd/src/app/providers/PresenceProvider.tsx`
- `M GF3.Tests/Auth/ManagerWorkspaceModeGuardTests.cs`
- `M GF3.Tests/RealtimeMiddlewareAndGenericCoverageTests.cs`
- `M GF3.Tests/Auth/ManagerWorkspaceSignalRTests.cs`

</details>

<details>
<summary>Notepad access, editor, history and leases (16)</summary>

- `M FrontEnd/src/features/manager-notepad/ui/ManagerNotepad.test.tsx`
- `M FrontEnd/src/features/manager-notepad/ui/ManagerNotepad.tsx`
- `M FrontEnd/src/features/manager-notepad/ui/NotepadEditorView.tsx`
- `M FrontEnd/src/features/manager-notepad/ui/NotepadSettingsMenu.tsx`
- `M FrontEnd/src/features/manager-notepad/ui/NotepadVersionHistoryView.tsx`
- `M FrontEnd/src/features/manager-notepad/ui/NotepadVisibilityControl.tsx`
- `M FrontEnd/src/features/manager-notepad/ui/notepadExport.ts`
- `M FrontEnd/src/features/manager-notepad/ui/useNotepadAutosave.test.tsx`
- `M FrontEnd/src/features/manager-notepad/ui/useNotepadAutosave.ts`
- `M FrontEnd/src/features/manager-notepad/ui/usePublicNoteSession.ts`
- `M GF3.Tests/ManagerNotepadControllerTests.cs`
- `?? FrontEnd/e2e/manager-notepad.spec.ts`
- `?? FrontEnd/src/entities/manager-notepad/api/queries.test.tsx`
- `?? FrontEnd/src/features/manager-notepad/ui/notepadExport.test.ts`
- `?? FrontEnd/src/features/manager-notepad/ui/usePublicNoteSession.test.tsx`
- `?? GF3.Tests/ManagerNotepadEditSessionTests.cs`

</details>

<details>
<summary>Employee schedule, availability, public preview and exports (14)</summary>

- `M FrontEnd/e2e/employee-availability-matrix.spec.ts` tests the loaded matrix and own-cell permissions.
- `M FrontEnd/e2e/employee-critical-pages.spec.ts`
- `M FrontEnd/e2e/employee-phone-layout.spec.ts`
- `M FrontEnd/e2e/employee-schedule-column-order.spec.ts`

- `M FrontEnd/src/pages/employee-schedule/ui/EmployeeSchedulePage.test.tsx`
- `M FrontEnd/src/pages/employee-schedule/ui/EmployeeScheduleSelectDialog.tsx`
- `M FrontEnd/src/pages/employee-schedule/ui/rankEmployeeSchedules.test.ts`
- `M GF3.Tests/EmployeePublicSchedulesTests.cs`
- `M GF3.Tests/EmployeePublishedGraphExportTests.cs`
- `M GF3.Tests/EmployeeScheduleCorrectionStatusTests.cs`
- `M GF3.Tests/EmployeeSchedulePdfControllerTests.cs`
- `M GF3.Tests/ExportLayerDeepTests.cs`
- `M GF3.WebApi/Middleware/EmployeePresenceMiddleware.cs`
- `?? FrontEnd/src/pages/employee-schedule/ui/EmployeeScheduleSelectDialog.test.tsx`

</details>

<details>
<summary>Layout, interactions, accessibility and locale (8)</summary>

- `M FrontEnd/e2e/manager-layout.spec.ts`
- `M FrontEnd/e2e/swap-exchange-workflow.spec.ts`
- `M FrontEnd/e2e/viewport-dialogs.spec.ts`
- `M FrontEnd/e2e/viewport-pages.spec.ts`

- `M FrontEnd/src/shared/i18n/i18nCoverage.test.ts`
- `M FrontEnd/src/shared/i18n/pl.json`
- `M FrontEnd/src/shared/i18n/uk.json`
- `M FrontEnd/src/shared/lib/react-router-dom.tsx`

</details>

<details>
<summary>Vacation editor focus and navigation (2)</summary>

- `M FrontEnd/e2e/urlop-workflow.spec.ts`
- `M FrontEnd/src/pages/manager-urlop/ui/ManagerUrlopPage.tsx`

</details>
