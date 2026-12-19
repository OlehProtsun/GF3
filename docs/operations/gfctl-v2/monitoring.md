# Monitoring, diagnostics, drift and local alerts

**Package 07. Scope: explicit, isolated lab only.** A view does not run Docker, SQL, a scan, a backup, a restore, TLS/HTTP probes or any command, and never starts a collector. The CLI, Textual client and file sink use the same normalized evidence. Nothing selects a live host or sends anything off-machine.

## Try it

From `tools/gfctl` use the repository's Python 3.11 or its qualified virtual environment:

```text
python -B -m gfctl lab init --parent <private-temporary-parent> --host lab-a --json
python -B -m gfctl monitor --lab <returned-lab-directory> --json
python -B -m gfctl.monitor_agent --lab <returned-lab-directory> --live --alerts sqlite-local --cooldown 3600
python -B -m gfctl doctor --lab <returned-lab-directory> --json
python -B -m gfctl drift --lab <returned-lab-directory> --json
```

The first monitor read normally has no evidence, not zero CPU or a green system. A tick accepts existing lab evidence; it does not manufacture green measurements. In a separate explicitly configured scheduler, issue one collector tick while sampling is wanted. No interval or worker is registered on the machine. Use `--alerts off` (default) or the fixed local SQLite sink. There is no webhook, email or provider URL option. The resource/current-view APIs never submit an operation. Stop the optional scheduler to roll back collection; no production installation or uninstall step exists.

## Inputs and meanings

All files here are fixed under the private directory validated by `open_lab`; no environment URLs, home-directory settings or production paths are inherited. Use `gfctl.core.lab.atomic_json` for lab JSON files. Unknown metric names are dropped. Outputs contain only allowed event codes, categories, numeric measurements, times and catalogued source names. Never feed unredacted logs, employee information or secret/config contents into fixtures.

- `monitor-evidence.json`: `{"signals":{"private_health":{"value":"ok","observed_at":"2026-12-19T20:00:00Z"}}}`. This is a **fixture receipt** from the named probe, not proof of a real probe. In `monitor_signals.SPECS`, each signal has an independent type, source, unit and cadence. Results expire after two source intervals. Invalid/missing/future or wrong-source inputs cannot become fresh. Stale retained values retain their original timestamp and are never counted as a pass.
- `monitor-linux-samples.json`: two explicitly supplied procfs captures, selected leaf block device and interface. The offline decoder computes CPU from non-guest aggregate tick deltas; RAM uses MemAvailable; read/write and RX/TX are byte/s using two boot-consistent samples. Unknown device, counter reset, wall-clock gap, zero interval or reboot yields no rate, not zero. PSI memory is avg10 percent; use actual available blocks/inodes, not just free bytes. No local or remote procfs is read by the UI. See `tests/test_monitoring_proc.py` for a complete fixture.
- `monitor-fixture.sqlite3`: optional private **sealed synthetic SQLite file** only. Explicit sample uses URI read-only/immutable and reads the schema B-tree without a write. Outstanding WAL/rollback journal makes the probe unavailable. This is not an implicit integrity scan, schema-version match or proof of recovery. The latter require independent inspection receipts. No GF user DB is opened.
- Distinguish application private/public view, proxy, container count/restart delta, protected images, release journal, active operation idle time, timers, maintenance, TLS validity, EF lock state, backup capture, upload and successful restore. A skipped Guard scan is not a successful check or reload: all three observations are stored separately. A remote upload cannot manufacture a restore receipt. A suspected abandoned EF lock never authorizes or attempts unlock.
- Optional real **disposable Linux VM only**: the sidecar's `--verified-linux-lab --live` requires the existing root-owned VM registry, machine ID, isolation flags and non-root role. It can read fixed local kernel files and the lab mount's statvfs, never an arbitrary path or network endpoint. Select one leaf device/interface via private `monitor-targets.json`; unspecified devices produce unknown rates. No systemd unit or actual VM collector was started on the personal PC.
- To use more than hand-authored receipts, run the explicit sidecar with `--lab <lab> --sync-journal` after real synthetic backup/restore jobs. It verifies the local operations journal once and projects sealed-capture and independently smoke-tested restoration times. Periodic samples compare the durable head witness and compute ages cheaply; if the head changes, reproject, or the evidence becomes unavailable. Upload age is never derived from either local operation. Source proof is lab-only, not production backup monitoring.
- Most continuous host/disk/status evidence: every 60 s; private/public health 15/30 s; container reconciliation 30 s; SQLite connectivity 45 s; capture/upload/restore and integrity-receipt *status* 120–300 s; TLS 6 h. CPU/RAM/I/O/NET deltas are requested only with an open live sampler, up to 2 s. A missing or failed input keeps its original age. Each due source is sampled once per interval across all concurrent collectors.
- Standalone fresh snapshot contract: `schema_version:2, kind:StatusSnapshot, host_id, environment, timestamp, signals`. Each signal has `value, unit, source, observed_at, quality, error`. Published source and timestamp refer to that signal, not display refresh time. View-only SQLite handles are mode=ro/query_only. No polling process survives a closed view.

## Doctor and drift

Doctor returns a stable code, severity (ok/info/warning/critical/unknown), observation time, source, explanation, consequence, next safe action and approval indicator for every check. Incomplete evidence is represented even next to healthy evidence. Severity is subject to documented defaults in `monitor_doctor.RULES`; these are lab thresholds, not a quoted SLA. A stale report cannot clear an open incident. Doctor and drift make no repairs.

For drift, provision three separate private artifacts. `monitor-manifest.json` has `components` for compose, nginx, guard, systemd, scripts, schema and gfctl (sanitized content digests), plus timezone and retention_days. `monitor-pin.json` contains the SHA-256 of canonical expected components (`monitor_drift.pin`) supplied independently of the observed inventory. `monitor-inventory.json` has those component keys and its own UTC observed_at. If the pin is absent/wrong, observations are untrusted; if inventory is missing or stale, it is unavailable. Within fixed policy only a known timezone/retention variation may be marked allowed_local. A different component is significant. The output shows only classifications, **never raw values, extra keys, paths, or secrets**. Do not treat files in one writable lab directory as adversarial production attestation; a verified installation/release must provision its own read-only anchor.

## Alerts, observer and history

One local transaction records an opened, escalated, reminder or recovered event together with incident state. Parallel viewers cannot duplicate an opening. Escalation can bypass cooldown; missing, stale or future evidence never triggers recovery. Suppression during observed maintenance is limited to expected availability/restart events; SQLite/integrity, storage, backup, restore, protected images and data threats are never suppressed. The disabled sink does no writes. Read deliveries with `gfctl.monitoring.alert_history(root)`. No personally identifiable labels, bodies or third-party destinations are accepted.

Independent host-loss test template: create **distinct** disposable lab-a and lab-b, on an isolated observer deliver `monitor-peer-inbox.json` as `{"host_id":"lab-a","last_observed_at":"<UTC of independently confirmed heartbeat>"}`. Run `check_peer(lab_b, expected_host="lab-a", timeout_s=90)`. First healthy receipt gives on_time; after the deadline the observer sees missing even if the monitored fixture stops. A missing initial receipt or mismatched/future heartbeat is unknown; same-host observation is rejected. This is a file-transport simulation, not an external availability claim. A real independent monitor must itself be supervised on another isolated machine during qualification; no real target or channel is configured.

The shared store caps pages at 2,048 x 4 KiB (8 MiB data, below 32 MiB even with rollback journal). At most 256 timestamped history frames, one per 60 s, and 512 alert and 512 log events are retained. The bounded log adapter accepts at most 128 codes per batch, reports truncation, and never persists raw message text. Older history is intentionally discarded; durable release/backup/audit records belong to the separate operation store.

## T13: reproduce and interpret

```text
python -B -m unittest discover -s tests -p "test_monitoring*.py" -v
python -B -m benchmarks.monitor_profiles --seconds 900
python -B -m benchmarks.monitor_profiles --seconds 900 --textual
```

The second command measures serialized monitor projections. The third runs the actual 120x36 **headless Textual** app and requires its separately locked dependencies. Each same-machine profile starts 0, 1 or 3 independent child readers against one synthetic store with one collector. Collector and per-view CPU are measured as CPU seconds / wall seconds for one logical core; per-view RSS is process peak working set. All children must exit. The separate log burst offers 50 x 1,000 safe events while maintaining a bounded store.

Short qualification on Windows/Python 3.11.3 (20 s each, 2 s read-only projection cadence):

| Readers | Collector CPU | Per-reader CPU | Per-reader peak RSS | Store |
|---:|---:|---:|---:|---:|
| 0 | 0.078% | n/a | n/a | 45,056 B |
| 1 | 0.469% | 0.391% | 21.46 MiB | 49,152 B |
| 3 | 0.703% | 0.469–0.625% | 21.14–21.71 MiB | 49,152 B |

50,000 offered log codes, 6,400 accepted, retained 512, 0.45 s wall/0.344 s CPU, 65,536 B. All readers exited. Serialized JSON bytes (2.338 KiB/s per viewer) are **not SSH wire usage**. These short results exercise contention and bounded storage, not historical GF production load. Under a qualified disposable Linux VM, repeat 15 min/profile in the real PTY at 120x36, record both independent CPU/RSS and actual encrypted network byte deltas (subtract idle transport and measure one dedicated connection per viewer); exercise high-volume logs separately. Real SSH bandwidth, actual host/broker endpoints, a physically separate VM-loss alert, and production acceptance are unverified until there is an isolated two-VM environment. None is inferred from this local lab.

**Actual optional UI (40 s/profile, 120x36, Textual headless test driver, same Windows host).** Initial viewer CPU: 1.718% alone, 1.796/2.109/2.500% with three; two exceeded the <2% goal. Matching UI refresh to the 2 s source and avoiding redundant widget redraws reduced it to 1.172% alone, 1.133/1.133/1.250% with three. Peak RSS after the change was 40.32 MiB. Shared collector CPU with 0/1/3 views was 0.039/0.469/0.430%; store ≤49,152 bytes. Forty unnecessary 1 s reads per session became 20 reads per 40 s. All viewers exited. See [raw local results](evidence/t13-monitor-local.json); these do not measure an actual SSH stream or real-terminal rendering.
