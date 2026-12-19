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
