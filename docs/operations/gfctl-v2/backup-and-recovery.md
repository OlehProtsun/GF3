# Backup and disaster recovery (packages 01/02)

**Scope:** a local-only, synthetic implementation. It does not change installed v1, existing copies,
server permissions, real customer data, Restic provider accounts or a production schedule. Nothing on
the actual server was inspected. Windows validates functional behavior; POSIX UID/ACL/directory
durability and a different physical failure domain are separate gates.

## What has to be recoverable

| Source in the reviewed tree | Recovery rule |
|---|---|
| `GF3.WebApi/Infrastructure/DatabaseAutoBackupHostedService.cs`, `DataAccessLayer/Administration/SqliteDatabaseWorkspace.cs` | Hourly and manual GUI copies flow into `SqliteMediaBackup.cs`. V1 remains intact. |
| `GF3.WebApi/Infrastructure/DatabaseMigrationStartup.cs` | The pre-migration capture also uses the workspace. Do not equate any single old DB with full DR. |
| `GF3.WebApi/Services/CommunicationGifStorage.cs`, `DataAccessLayer/Administration/SqliteMediaBackup.cs` | Mutable assets for GIF, photo and content block media all reside in `communication-gifs/<normalized-guid>.gif`. Names/sizes derive from the copied DB, not a live query after the fact. Unknown content in this directory stops the capture. |
| `deploy/security/gf3_release.py` / `gf3_maintenance.py` | Existing release and fenced final points have independent trust gates. Never change their bytes or logic to manufacture v2 compatibility. |
| `deploy/docker-compose.yml`, `Dockerfile` | The mutable volume holds SQLite and app media. Templates/static assets come with the retained compatible image. Nonsecret runtime templates, approved package and independently available secret references must be retrievable separately. A database/media package is not a full machine image. |
| Host-only ad hoc copy utility | Not in checkout; the historic 0644 finding is not a current probe. Migrate future creation to the sealed API or a private adapter; do not repair old paths automatically. `backup_access` only inventories the synthetic lab fixture. |

`gfctl.core.backup.classify` distinguishes standalone SQLite (**incomplete**), v1 referenced-media,
v1 fenced-full, and v2 regular/final. Legacy labels are compatibility identification, not an
independent recovery receipt or an image/provenance attestation. Do not overwrite or delete v1.

## V2 storage and trust

The capture vault must already be a local, private, owner-controlled directory. Never pass a system,
live or user-data path to these lab APIs. No shell provider URLs are accepted. Source, vault and restore
destination must be separate. POSIX requires 0700 directories, 0600 files, current owner, nonlinked
leaf files and no unexpected POSIX access/default ACL. Owner-only modes take effect at create, not
after copying. The private parent prevents temporary exposure; no process-global umask is changed.
Unknown existing names, reparse points, symlinks, hard links and collisions are not followed.
On Windows these code paths **do not claim DACL enforcement**; the Windows lab uses synthetic data only.

The database is captured through the SQLite Online Backup API (including committed WAL pages).
Capture also checks EF identity/history and product versions, integrity, foreign keys and EF locks.
Referenced files are streamed to private names, hashed, fsynced and rechecked for concurrent cleanup
or replacement. No partial package is published. A fenced final capture acquires a SQLite writer
reservation, rechecks an external writer/delivery fence and includes referenced **and unreferenced**
supported media. A boolean in the test fixture is not hypervisor fencing. Supervising real writers,
delivery workers and mandatory access control remains a distinct requirement before deployment.

`manifest.json` binds a UUID package ID, capture UTC, regular/pre-release kind, exact release SHA,
compatible platform-image digest, template revision, complete EF rows, immutable resource inventory,
SHA-256, byte counts, permission policy and tool/schema versions. No database rows, passwords or
private keys appear in the manifest. Restore evidence never mutates the immutable package. On Linux
publication uses fsynced directories and an atomic no-replace rename on one filesystem. A failed
capture can leave a private `incomplete-*` directory. Do not confuse it with a sealed artifact;
inspect by ID and explicitly dispose only verified owned remnants. Unknown/quarantined entries
block local pruning. A stale mutation lock after interruption is not automatically broken.

Materialization re-verifies a trusted external manifest digest before copying to a new private
directory, rechecks each byte count/hash, SQLite and EF, then publishes without overwrite. Never
restore over an unknown or existing working volume. Rehydrate compatible OCI bytes from the
independently retained release artifacts; the manifest's digest is a reference, **not** image bytes.

## Offsite and retention

`gfctl.adapters.restic_local` runs an actual pinned Restic process against a **filesystem** repository
with fresh synthetic credentials, no inherited provider/SSH environment and a fixed argument list.
The repository's format and identity are enrolled and matched. Mutable operations acquire a
private interprocess lock. The uploader backs up the contents of one sealed point (not its host path);
the verifier reads repository data and checks the exact remote manifest; the driller restores the
snapshot into a new workspace, verifies it, independently materializes the volume and runs its
scoped smoke. Receipts for `UPLOADED`, `VERIFIED` and `RESTORE_TESTED` live outside the backup. A
failed stage cannot advance the state. `CREATED` alone does not count towards offsite RPO.

Capabilities are separate in code; one local OS owner is **not** proof of provider IAM isolation.
A production provider would require separate append-only upload rights (no snapshot/payload delete),
verification/restore readers with only necessary lock permissions, and a separate, seldom-used
delete identity with independent approval and recoverable credentials. Prefer immutable retention
against a compromised host, use a separate administrative account/failure domain, and keep a third
recoverable copy. Two directories on one disk do not fulfill 3-2-1. No provider was contacted.

The disk queue deduplicates by ID+manifest, defaults to 24 and reports a hard stop when full instead of
quietly dropping the newest copy. A matching upload ACK is required to remove a queued item. The
caller must retry pending items with bounded backoff; no timers are activated in this branch.
UTC retention: 10 local hourly buckets plus protected/unverified points; offsite 24 hourly, 7 daily,
8 ISO weekly, 12 monthly, plus the latest independent good point, incident holds and active rollback
points. All pre-release points are conservatively retained, including ones whose lifetime is unclear.
No deletion against a partial inventory. Exact proposed IDs and approvals are rechecked across
role-specific operations. Local deletion retires a sealed directory by atomic rename first. Any
remaining partial retirement is a STOP. Before installing real provider access, qualify new remote IAM,
retention synchronization and multi-writer behavior independently.

Capacity planner: at growth factors 1/5/10, reserve
`payload × growth × (retained × observed_unique_fraction + independent_restore + overlap) / (1 - reserve)`.
If deduplication is unmeasured, use 1.0; do not assume claimed compression savings. This conservative
model is not filesystem free-space measurement. Measure actual vault and destination bytes and
inodes before bootstrap/deploy. Example: 24,619 B test payload, 51 retained, 1 restore, 1 overlap,
20% reserve and no dedup assumption: 1,631,009 / 8,155,044 / 16,310,088 bytes. Deduplicated
repository objects, locks, caches, integer block sizes and system growth add costs.

## Reproducing and reading the evidence

Set `PYTHONPATH=tools/gfctl` or install the reviewed package in a private environment.
`python -m unittest discover -s tools/gfctl/tests -p "test_dr*.py"` uses new synthetic tempdirs only.
An operator on a verified offline lab can call
`gfctl.core.dr_lab.run_drill(empty_private_root, restic_binary=absolute_pinned_binary, restic_sha=sha256, scenario="monthly")`,
and repeat independently with `scenario="quarterly-loss"`. Without a binary and trusted pin the default
exercises only local capture and materialization; it explicitly says no offsite test occurred. Use
`RESTORE_TESTED` only with the reported scope. To qualify a real deployment, run the real app's
private health mode against representative restore volumes, no business workers/senders/ingress,
and confirm native integrity, correct EF prefix, rendered attachment, source controls and release image.

Observed on Windows 2026-12-19, Restic 0.18.1 Windows AMD64 from the
[official release](https://github.com/restic/restic/releases/tag/v0.18.1), ZIP SHA-256
`0c1a713440578cb400d2e76208feb24f1b339426b075a21f73b6b2132692515d`. The two independent drills
used synthetic committed WAL rows, two EF entries and a media object (24,619 B total payload).
Both ran actual init, backup, read-data check, exact remote manifest dump, new restore with verify,
and SQLite/FK/EF/marker/media smoke. In the loss scenario the original source and local vault were
detached before restoring. In representative measured runs monthly took 11.093 s including upload
(1.890 s restore, 9.832 s capture age); quarterly 12.954 s (2.500 s restore, 11.371 s capture age).
These tiny local same-disk timings **do not establish** production RPO ≤2h, local RTO ≤1h, new-VM
RTO ≤4h, a real offsite provider, native GF health, separate UIDs, or physical VM loss. Schedule a
monthly full restore and a quarterly fresh VM loss drill only after independent qualification.
RPO uses capture time of the last available complete offsite data point, never upload/drill time.
The small monthly archive had 5 blobs, 2,591 compressed data bytes; the actual repository held 6
files totaling 4,428 logical bytes. Quarterly measured 2,588 blob bytes and 4,426 repository bytes.
One snapshot does not measure dedup across time or predict a business deployment.

**Separate real native readiness drill:** `tools/gfctl/tests/rehearse_native_restore.py` took the
current synthetic GF database through all 90 actual migrations, attached the fixture GIF to a
synthetic message in a private copy, then captured, uploaded, verified, detached both original
paths and recovered solely from Restic. It verified the 827,434-byte database+GIF pair (42 B
referenced attachment), then invoked the actual .NET GF application’s isolated read-only readiness
entrypoint. Exact EF history and normalized runtime schema passed; it reported no workers started.
No app listener was launched. Sample: 12.953 s recovery; 25.187 s end to end; 30,817 B in the
local repo, of which 28,880 B were Restic blob data. The image digest in this fixture is a test
reference, not proof of loading a production GF image.

`tools/gfctl/tests/rehearse_restic_failure.py` independently performed three actual uploads:
a changed hold rejected stale prune approval, a fresh explicit plan removed just the eligible
synthetic snapshot, and both newest and last-restore-tested remained. An offline test repository
and an intentionally damaged disposable pack both failed verification with no false VERIFIED receipt.
See [machine-readable results](evidence/dr-recovery.json).

[Restic backup](https://restic.readthedocs.io/en/stable/040_backup.html) ·
[Restore](https://restic.readthedocs.io/en/stable/050_restore.html) ·
[Retention](https://restic.readthedocs.io/en/stable/060_forget.html) · [Bootstrap](bootstrap.md).

## Installed isolated Linux backup

See [installed workload, independent storage and evidence contract](installed-backup-contract.md). A synthetic operator rehearsal and an installed GF3 workload capture are separate paths. A same-guest repository can never qualify as independent disaster recovery.
