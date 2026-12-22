# GFCTL terminal console (isolated laboratory)

Start the optional terminal UI with **gfctl demo**. No host configuration, network, Docker, credentials or application database are needed. The deterministic session starts at 10:00:00 UTC. Closing it discards the synthetic clock and records; it does not stop any service. Runtime UI imports do not include the evidence exporter.

## Four explicit modes

| Header | Source | Actions |
|---|---|---|
| DEMO | In-memory synthetic state; the header includes version, scenario, simulated observation age and current status | Plan a fictional deployment, stop/restart the fixture app or restore a selected full routine copy. F injects a synthetic failure into an existing simulated operation. All state is per session. |
| LAB READ-ONLY | A supplied, explicit StatusSnapshot v2 for the lab | No executor callbacks or discovery. Unknown is not zero or success. |
| LAB FIXTURE | Disposable lab Engine with a FixtureAdapter and durable journal | Server management can prepare app-start, app-stop or app-restart. The core validates consent digest, exact target, time and identity under its lock. Every request has a durable ID. History can inspect independently staged release receipts; no deploy, rollback, restore, host-power, arbitrary command or service operation is enabled by the TUI. |
| LAB SERVICE | Fixed locally enrolled LAB socket with typed, independent host observations | Only server-issued plans for installed, actor-authorized actions. A stopped or incompatible service does not fall back to demo. This is not a production profile. |

Cancel is the initial focus in Confirmation. Enter in a complete input can focus Apply; only explicit activation of the enabled Apply button submits. No refresh, resize or navigation submits or silently retries. Rendering a view does not prepare a plan. The exact artifact, environment/host, plan ID, target, expiry, an existing backup and the still-uncreated release checkpoint are distinct; artifact identities are available in the inspector. A repeating key does not submit more than once. Mismatches and expired plans must be prepared again.

## Read the evidence

- Capture, offsite verification and restore are different facts. In the baseline, B17 is newer than B16, but the latest successful restore is **R16 from B16** everywhere. Creating B18 or recording a failed restore does not change it. Dashboard, Backups, logs, Diagnostics and History share the same ledger. A successful restore from B18 supersedes R16.
- The cadence for routine captures is **30 min**. The allowed age of a *verified full independent offsite point* is **120 min** in the default lab-standard profile or **60 min** with the explicit lab-strict profile. An inaccessible offsite has unknown current status, not a pass. A partial newer point, local-only release point or scheduled transfer does not establish offsite coverage.
- The deployment progression comes from the same RELEASE_PHASES as the laboratory runner. A sealed final F42 is not scheduled B17. After migration, schema/data checks precede private read-only health. A durable WRITES_MAY_RESUME precedes writable startup; ingress opens before the final public check.
- Failure separates **current writer access**, **whether writes could already have happened**, durable marker, actual observed rows and evidence quality. A current fence cannot undo prior writes. Missing / incoherent journals leave historical state unknown unless there is independent positive row evidence. A proven pre-write recovery path is to a fresh volume; never automatic replacement of the active database.
- Rollback examines the old image against the **currently observed schema**. Running previously on 089 is not qualification on 090. Unknown compatibility blocks image rollback. The ordinary LAB pages show actual private-fixture receipts and schema IDs, not the demo's display aliases.
- Freshness, data coverage and overall health are independent. Diagnostics and the Dashboard use the same system warning filter. A different candidate from the running version is not automatically installed-configuration drift.

## Keyboard and layout

- Arrows select; Enter inspects; **N** focuses navigation. On a compact display press N again while navigation has focus to hide it, or N from the table to reopen it. Tab/Shift+Tab moves through controls. **X** expands the main panel, **I** toggles the inspector. On narrow screens Escape/Back returns from details.
- **R** refreshes, **?** shows shortcuts, **Q** leaves the observer. Text input owns printable keys. **P** prepares an eligible plan, never submits. **T** opens/attaches/detaches the running job; **H** opens History. Confirmation, progress and completed/failed results are contextual views, not permanent menu sections.
- **L** opens Logs. Slash filters retained presentation rows, C cycles the fixed sources, and Space pauses/follows. On Monitoring, W changes the range. A paused or closed observer does not pause a running operation.
- Installed Logs displays real sanitized current-boot **Guard** runs from the existing observation cache, and **Job checkpoints** (latest verified durable heads; shared maximum one journal read each 15 seconds). Checkpoints are not container logs. GF3 and Nginx runtime sources are explicitly unavailable until a verified sanitized producer is enrolled. An older worker that does not supply the typed view stays unavailable; there is no raw-journal or DEMO fallback. Search/source selection are local and never send filters or source names to the host.
- Settings are session-local: refresh interval, clock (UTC or a fixed +01:00), ASCII glyphs, mouse and color. NO_COLOR takes priority; GFCTL_ASCII=1 enables ASCII borders/charts and GFCTL_MOUSE=0 disables mouse. The demo Settings data-state row exercises unavailable and stale states without affecting a real host.
- The running job and a compact phase stay in a dedicated one-line footer area. Table values wrap in their own columns and remain selectable in the inspector. The inspector explains the highlighted evidence; read the page footer for actions.

## Reproduce the review

Python 3.11+ with the pinned optional wheel lock is recommended. The ordinary CLI does not need Textual. For a trusted offline wheelhouse:

    python -m pip install --no-index --find-links WHEELHOUSE --only-binary=:all: --require-hashes -r tools/gfctl/requirements-tui.lock

From the repository root set PYTHONPATH to tools/gfctl. Run with the same interpreter used to install the optional dependency:

    python -m unittest discover -s tools/gfctl/tests -p "test_tui*.py"
    python -m unittest discover -s tools/gfctl/tests -p "test_installed_logs.py"
    python -m gfctl.tui.review --workspace . --revision FULL_TESTED_SHA --color-preview --out .gf3-agent/gfctl-tui-review

The release exporter checks that the specified full Git SHA matches the local import and refuses a dirty checkout. With --draft, results are explicitly marked preliminary in revision.json and the HTML index. --color-preview emulates a color terminal for export only; the operator's NO_COLOR settings are not changed.

The native Textual compositor exports 16 wide sections at 120x36, three compact views at 80x24, and 16 named additional scenarios (35 SVG/TXT pairs). Each entry has the simulated timestamp, case, source revision and separate SHA-256 for SVG and TXT. Open index.html offline. No external fonts or network resources are required. These are deterministic simulations, not evidence that a real rollout, VM or SSH connection succeeded.
