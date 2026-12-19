# GFCTL terminal console (isolated laboratory)

After installing GFCTL with its optional terminal dependencies, run **gfctl demo** in a terminal.
No host setup, credentials or Docker are needed. Every view is marked DEMO. Nothing in that mode
opens a real configuration, database, journal or provider. The simulated operation and telemetry
clock exist only in the process. Quitting discards the demo session; it does not stop or change
a system service. Framework development integrations are not enabled in the operator shell.

## Three modes, never silently interchangeable

| Header | Source | Explicit actions |
|---|---|---|
| DEMO | In-memory deterministic fixtures, starting at 10:00:00 UTC | Prepare a fictional deploy, app stop, selected container restart or full B17 restore. Apply only after confirming the precise target. F injects a synthetic failure into an already running simulated job. |
| LAB READ-ONLY | Supplied, named local lab StatusSnapshot v2; without a known source show Unknown | No action callbacks. An absent log, health value or restore receipt is not a successful check. |
| LAB FIXTURE | Explicitly selected disposable lab Engine plus its own snapshot and journal | Server management can prepare app-start, app-stop and app-restart. Apply uses the same validated plan, digest and durable request ID as the independent CLI. Only the local FixtureAdapter is accepted; no real service or host adapter. History re-attaches to real fixture job evidence after restarting the client. |

The initial selection in Confirmation is **Cancel**. Enter while typing can focus Apply, but
never submits itself. Only explicitly activating the enabled Apply button submits. The core
revalidates consent, expiry, target, generation and identity within its lock. An ambiguous
result displays a request ID and is never automatically replayed. A denied, unknown or
expired plan never becomes an action because of a redraw, polling or a resize.
Real host power, deployment, old database restore and rollback are not enabled by these fixture
controls. In the demo, a failed operation retains recovery ownership; after a possible write
boundary the old database must not be restored. An isolated fixture stop is not a host shutdown.

## Navigate

- Arrows select, Enter inspects; **N** focuses navigation. Tab/Shift+Tab moves through controls.
- **R** refreshes, **?** shows shortcuts, **X** expands the main panel, **I** toggles the inspector.
  **Esc** returns/cancels. **Q** leaves the observer. Text input owns printable keys.
- **P** prepares an eligible plan; it never submits. **T** attaches/detaches. **H** opens durable
  operation history in a fixture or the synthetic history in demo.
- **L** shows logs for the selected container in demo. Slash searches, C cycles source,
  Space pauses/follows; dropping retained rows is counted. On Monitoring, W changes the range.
- Settings control this session's refresh interval, clock (UTC or an explicitly fixed +01:00),
  ASCII glyphs, color and mouse, not host policy. The DEMO data-state row cycles through the
  unavailable and stale states without affecting any real host. NO_COLOR wins over color selection.
  GFCTL_ASCII=1 enables ASCII borders and charts even with a UTF-8 terminal; GFCTL_MOUSE=0
  disables mouse. All interactions have keyboard paths. On a narrow terminal the inspector
  replaces the main area when requested; its Back control or Esc returns to the table.

## Reproduce the review

Python 3.11 or newer is recommended for the pinned optional wheel lock. The ordinary GFCTL CLI
does not require Textual. With a trusted offline wheelhouse, the install verification is:

    python -m pip install --no-index --find-links WHEELHOUSE --only-binary=:all: --require-hashes -r tools/gfctl/requirements-tui.lock

In an environment containing this package and its optional dependencies:

    python -m unittest discover -s tools/gfctl/tests -p "test_tui*.py"
    python -m gfctl.tui.review --out .gf3-agent/gfctl-tui-review

For a source checkout set PYTHONPATH to tools/gfctl. The review command uses Textual's native
compositor and its SVG export (remote font definitions removed). It writes 16 views at 120x36
and Dashboard, Progress and Confirmation at 80x24 as offline SVG/text, a manifest and local
index.html. No network or backend is needed. The screens illustrate separate deterministic
fixtures; a gallery page is not evidence that a real rollout succeeded.

Validated on Windows using Python 3.11.3 / Textual 8.2.8, a local interactive console session
and Pilot. The optional libraries are pinned to universal wheels with SHA-256. A real Windows
Terminal-to-SSH session and live host operations are not prerequisites for this offline review
and were not certified by the Windows lab tests.
