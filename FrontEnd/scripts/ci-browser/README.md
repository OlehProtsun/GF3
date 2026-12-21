# Release browser sharding

Inventory, not history, decides coverage. CI discovers at the exact current checkout and
partitions those IDs across the existing 4/4/2/2 jobs, one worker each. Keep
`SHARDS` a literal in `shards.py`: the independent release-proof reader parses it.
Missing telemetry never makes a test optional. Historical results cannot pass a gate.

## How weights work

The checked-in `timing-history.json` contains median **test-body plus test-fixture**
milliseconds per profile and exact file/title path across three successful PROD2 pushes,
with source SHA, run and attempt. It excludes runner setup, Playwright fan-in, and time
outside test results. A renamed or new unmeasured test gets its file's median positive
sample or 10 s if none exists. With no history file the legacy whole-file weights and
10 s/new test apply. The plan prints and archives unknown IDs, largest indivisible group
and predicted load; the verifier logs observed vs predicted when reports arrive.
These are hints/diagnostics, never enforcement of a performance target.

The planner uses deterministic largest-first packing. All files remain atomic by default.
Only the reviewed, test-scoped, flat swap-exchange file can use title-level test lists:
it has no shared mutable test state, suite-wide hooks or serial groups. Selection uses
the literal Playwright 1.65.1 separator (`›`), not regexes/line numbers. If its normalized
source digest changes, or discovery includes a title the format cannot express exactly,
it automatically stays together. New ordinary specs enter immediately; no list to edit.
If updating that digest, review dependencies and shared fixture/helper behavior first.
For a pathological new serial suite, more workers alone cannot fix its indivisible cost.

## Verify / refresh

Run from the root (Python 3.11+, locked frontend dependencies installed). Offline
preflight exercises all actual npm test-list selections without starting the app:

```sh
python -m unittest discover -s FrontEnd/scripts/ci-browser -v
python FrontEnd/scripts/ci-browser/shards.py plan GF3.Tests/TestResults/browser-plan-local
python FrontEnd/scripts/ci-browser/shards.py audit-lists GF3.Tests/TestResults/browser-plan-local
```

Refreshing timings is optional and needs no credentials during required CI. Download
**complete, successful, comparable PROD2 push** archives using a read-only GitHub login;
the gate will still produce and verify entirely fresh evidence on the next release:

```sh
# POSIX shell; run once per relevant run. R includes the SHA/run/attempt in its proof.
R=50408900613
D="GF3.Tests/TestResults/browser-calibration/$R"
mkdir -p "$D"
gh run view "$R" -R OlehProtsun/GF3 --json databaseId,headSha,attempt,event,headBranch,conclusion,status > "$D/run.json"
gh run download "$R" -R OlehProtsun/GF3 -p 'browser-report-*' -p 'browser-plan-*' -D "$D"
# From the same root after collecting all listed runs:
python FrontEnd/scripts/ci-browser/calibrate.py --out FrontEnd/scripts/ci-browser/timing-history.json \
  GF3.Tests/TestResults/browser-calibration/50176986312 \
  GF3.Tests/TestResults/browser-calibration/50193387994 \
  GF3.Tests/TestResults/browser-calibration/50408900613
```

The importer rejects incomplete/failed/cancelled runs, duplicate run IDs, wrong version
or worker count, missing/mixed-attempt evidence, duplicate/omitted tests or retried
results. It validates archived discovery/partition, not current names: renamed/new tests
are always taken from current discovery. PR merge-checkout SHAs can differ from PR
heads; PR or diagnostic runs are intentionally not used for this push calibration.

Rolling this optimization back means reverting just the browser scheduler, history,
and its tooling/tests together; no changes to releases, profile names or the app.

## Diagnose exactly one failed case (not release qualification)

On a failed **Critical browser smoke** or **Browser regression** job, open the job
summary. Download the original attempt's linked artifact *before* using any GitHub
re-run button. Keep it private: Playwright traces may include requests, screenshots
and fixture data. Check the original ZIP's SHA-256 against the digest shown in the
summary. The generated `verify-saved` command checks the original downloaded
ZIP's digest, identity stamp, source attempt and recorded failure without extracting
or executing anything. It reports whether the failure *references* a trace, not
that every captured browser event was inspected. Legacy unstamped smoke artifacts
can't pass this check. If an artifact has expired or disappeared, say so; a later
trace does not replace the first failure. The original job and attempt links remain separate.

In a **new disposable checkout of the exact reviewed SHA printed in the command**
(PR merge checkout, not necessarily its branch head), install the package-lock
dependencies with `npm ci` in FrontEnd and install the matching Playwright browser.
Never execute unreviewed PR code on your personal workstation or with real credentials.
From the repository root, paste the generated `replay_case.py run gf3d1.…` command.
Add `--list-only` to resolve the exact project, config, file and title without running
the test. Scope, smoke flavor, source run/attempt, tested tree and case identity are
recorded in a new private `GF3.Tests/TestResults/diagnostic/case-*/receipt.json`.
Local regression runs build an API from this checkout; real API cases use the
existing disposable loopback database fixture. Do not reuse a workspace with
other active test services. Keep the original result, fresh JSON and trace distinct.

On GitHub's separate **Browser diagnostics** workflow, choose a reviewed ref that
resolves to the *same* SHA, set the original project and paste the reference into
**exact_case**. Leave other selectors empty and repeat at 1. This optional mode
never checks out an arbitrary ref and refuses a mismatch before dependency setup.
This path requires GitHub to accept manual dispatch for this workflow in the
repository (including default-branch registration). If no dispatchable branch
points to the exact SHA, use the local exact checkout.
The original config matters: critical smoke disables service workers and its
full/short inventory differs from the full regression projects.

Playwright is enumerated first and its actual test-list selection is independently
checked before starting one worker with zero retries. A zero/extra/changed or
unrepresentable case is not approximated by a grep. A run, its case reference or a
locally retained file is **not authenticated release proof** and cannot make red CI
green. The installed v1 and today's release checks still require complete evidence
for their required jobs on the actual PROD2 push attempt; this change adds no release
rerun or cross-attempt PASS reuse. Legacy failures without a summary are not retroactively
attributed by this tool. Review original logs rather than inventing a missing trace.


### Bounded worker startup recovery

The candidate workflow permits one repeat only when the operating system
reports EAGAIN from spawnSync before the Node/Playwright worker exists
(pid 0, no status, no signal). The new process receives the exact same
Playwright options. Because the first process never started, it could not
start a test, start the web server or write any fixture. Any other launch
error, a signal, a timeout, a failed assertion, or a failed worker (even a
lost response after a POST) stays failed. Never retry based on a line of
Playwright output.

The original and replacement launch outcomes are independent JSON files
in the existing browser report artifact. The launcher does not authorize
a release: authoritative application test results and all existing
coverage, attempt and release gates are still required. Test the policy
with node --test scripts/ci-browser/retry-launch.node-check.mjs from FrontEnd.

## Fast exact diagnostic from an original hosted failure

From a clean, reviewed tools branch containing this implementation, use the reference printed by the failed browser step. For example (substitute the actual branch, project and token):

```sh
gh workflow run ci.yml --repo OlehProtsun/GF3 --ref TOOLS_BRANCH -f profile=webkit-laptop -f spec=GF3D1_REFERENCE
```

As a UI alternative use **Actions → CI → Run workflow**, select that tools branch, set **profile** to the original project and **spec** to the complete lower-case `gf3d1.…` reference. Leave other diagnostic filters empty, repeat 1 and Docker only off. A reference is not executable input. In the archived path no release matrix, Docker, GHCR or deployment job runs. Existing spec names, ordinary full CI and release gates are unchanged.

The read-only control step verifies the original same-repository CI run, attempt, naturally failed job, matching tested checkout (including historical PR merge revisions), unique artifact IDs and SHA-256 from the native producer upload logs, GitHub archive hashes and recorded failed case. It authenticates and reuses the original frontend and, for full shards, the original API publish, rather than rebuilding the application. It runs one literal case once, under its original Playwright config, lockfile, project and GF3_FULL setting. The locked app npm ci overlaps its isolated browser-native setup. A second minimal npm ci installs exactly the same official playwright-core tarball and integrity as the source lock, without package scripts; its CLI, version and browser manifest must agree with the installed application before the test runs. A separate diagnostic receipt and trace refer to both runs. A passing replay is not a repaired failure; a failing replay is a diagnostic failure. Neither qualifies a release. Expired artifacts, missing original-attempt producers, fork PRs, differing hashes, a mixed build ID or selection mismatch refuse the operation. For missing artifacts use the separate rebuild/local diagnostic; do not relabel an unverified replay as the original.

### Offline capacity check

With a saved complete, verified attempt-one receipt and its original numbered ZIPs, use `python FrontEnd/scripts/ci-browser/simulate_capacity.py RECEIPT_JSON ORIGINAL_ZIP_DIRECTORY --out NEW_RESULT_JSON`. It rechecks original archive digests, the exact discovered partition, all documented skips and one observed result per case. Alternative layouts retain all four browser profiles, file-level atomicity and any source-reviewed split. It selects layouts using the pre-run timing file at the tested SHA, then reports observed test costs, runner/setup and collect overhead, and the unchanged non-browser completion floor. These estimates never qualify a release; runner contention, account concurrency and Docker must be measured independently.
