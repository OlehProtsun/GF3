# Existing single-host GF3 v1 backup compatibility

This data-plane slice consumes a **committed** app automatic backup
(`backups/SQLite-auto-*` in a separately enrolled GF3 volume). It does not open
the live database, create another automatic schedule, stop the v1 backup or
Restic mechanisms, edit timers, adopt their credentials, or contact any remote
repository. A standalone SQLite file, incomplete/retired point, sidecar,
unrecognized legacy shape or unverified payload is not complete.

## Installed broker interface and authorization

The caller supplies `BoundBackupSpace` from its independent trusted installed
single-host admission, not from TUI/CLI file paths. It binds machine identity,
actual live-volume device/inode and app owner, and a distinct owner-private
published restore vault (device/inode). The admitted reader may read the app's
committed snapshot shelf, not alter it; the private vault's writer is the
backup operator. Access/role proof on a real host and binding to its exact
non-aliased local mount remain independent prerequisites. This module does
**not** enroll a host, authorize writes, start an application, install a service,
or grant any path to an observer key. Windows is synthetic functional evidence
only; the installed realm is POSIX and does not inherit lab permissions.

* `candidates()`: metadata-only list; no SQLite/media payload is opened.
* `review(snapshot_id, manifest_sha256, operation_id=...)`: verify an explicit
  stock selector and pinned bytes. Reuse shared SQLite integrity, foreign key,
  EF lock/history and attachment-ref checks. Check exact `backup-manifest.json`,
  filenames, byte counts/hashes, and all referenced communication-media
  attachments. No sidecars or extra files; no “SQLite alone” fallback. An
  operation ID is required for a usable one-shot authorization, not for review.
* `materialize(..., operation_id=..., review_sha256=...)`: after the broker's
  explicit approval of the exact review and ID, copy byte-exact SQLite,
  `communication-gifs` and the original v1 manifest to `restore-<id>/volume`
  inside the admitted vault. The private sibling output is never mounted, bound
  over an incumbent volume, or started. The plan is bound to the exact host and
  inode identities, manifest, and operation, and its digest cannot authorize a
  second operation ID. Validate once before the copy and again on the resulting
  data; publish the data and receipt together with no overwrite.
* `reconcile(operation_id, review_sha256)`: reports not claimed, pending,
  or an exact, reverified data receipt after transport loss. Interrupted
  private scratch is retained, not silently deleted. Restart can retry an
  exact pending operation after the broker's admission, while a published
  operation never recopies. Unknown/foreign objects block; a valid owned copy
  can still be reverified if v1 rotated away the original snapshot.

The v1 producer continues to create consistent SQLite backups with the Online
Backup API and atomically renames them into the shelf. It captures all media
referenced by that point, not necessarily unattached files. This interface
accepts the app's version-1 `referenced` shape and no v1 ad-hoc/fenced or v2
format by implication. Parsing is bounded (2 GiB DB, 300 attachments, 64 KiB
manifest, 3 GiB combined); before staging, preserve a disk reserve of at
least 64 MiB/5% of the filesystem, plus inode headroom on POSIX. Source
reads and target placement reject links, wrong owner/mount, or a changing
selected point. Unknown permissions or unsafe live aliases fail closed at the
broker, not by changing ownership/permissions on existing data.

## Read-only backup history in the installed single-host dashboard

Open the admitted `gfctl-v2 production dashboard` in a terminal and press **4**.
The existing root observation collector reads only bounded manifests and
member metadata from the fixed app volume, even while the app container is
stopped if Docker can still attest its exact mount. No database or GIF payload
is opened, and neither the automatic backup schedule nor any access to offsite
storage is changed. The same typed history is available in `production status --json`.

The panel lists up to ten most recent visible stock v1 rows (capture UTC,
SQLite size, and count/size of referenced GIFs). A missing or stale receipt is
not an empty shelf. Malformed bundles, an interrupted/oversized enumeration or
a rotation race prevent reporting the total or latest as known. Unknown partial
observations are not successful backups. No raw names, paths or hashes are
displayed. The installed read-only key cannot start a backup, verify a payload,
or materialize data. Previous collector builds without the history signal
show the new panel as unavailable until the matching collector is in place.
Pair the collector and reader when upgrading; older readers refuse cache fields they
do not know.

For an on-demand copy use the existing GF3 Database page's manual-copy action
if the SystemManager tools are enabled. That sanctioned path uses the same
snapshot producer and serialization gate as the hourly backups, but saves to
GF3's separate manual-copy shelf without automatic rotation. The TUI does not
reuse application credentials, call that action, or count its copies here.

## Evidence and limits

A verified **data** copy is not app/HTTPS health, ordinary or maintenance
mode startup, deployment-image compatibility, rollback of live data, or
independent/offsite recovery. It does not remove a copy, take over retention
or announce a successful offsite point. Real BX11 availability/write/restore
is `unavailable` to this adapter; the incumbent mechanism is untouched.

In addition to the portable synthetic regression suite, the stock C#
`SqliteMediaBackup.CreateAsync` (unchanged source on the exact candidate)
produced a synthetic committed-WAL backup. The adapter copied that backup
and the already cached, pinned Restic 0.18.1 implementation ran against a
*new local filesystem lab repository* with disposable credentials. It
verified read-data, exact manifest dump, new `restore --verify` target, and
byte-identical data with SQLite/EF/attachment smoke. No app, real provider,
v1 timer, production data or installed writer was involved.
