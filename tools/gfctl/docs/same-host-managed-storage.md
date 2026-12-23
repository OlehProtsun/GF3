# Managed Storage: what is connected, and what must already be enrolled

The managed terminal's **s** dialog does not clean anything on entry. **V** lists the real catalog; **A/SCAN** writes one small filesystem-capacity report in the separately registered private cache. A new scan cannot run more than once a minute and it does not delete its predecessor. The default cache retention is 24 hours. **C** requires a currently listed exact object ID, repeats its size/scope and requires the separate `CLEAN` confirmation. No directory names, arbitrary paths, log truncation, Docker prune, offsite maintenance or retention commands are accepted. **I** is a receipt lookup; it remains available for a pending operation. An unreadable or uncertain result is not success and does not permit another unlink.

## Separate host role and image protection

The installer/reviewer—not the UI—must prepare all of the following before write operations can be admitted. The product never self-signs, auto-approves, reuses a passive read role, or creates credentials, directories or options to satisfy a missing admission.

1. Existing enrolled v2 Control with both incumbent native locks, exact protected tooling, current cold-ingress/drain evidence and an idle owner. Every fresh effect repeats the ingress check under those same lock descriptions. Backup/Deploy approvals cannot authorize Storage.
2. A preprovisioned, root-only private `/var/lib/gfctl-v2-storage-cache` (not a different filesystem or bind over its parent), its `restore-verification` private vault, existing private `storage-v1/{objects,hold,receipts}`, `storage-v1/catalog.lock`, and the four ordinary private lock files in `locks/` named `host-change.lock`, `db-media.lock`, `proxy-guard.lock`, `sealed-storage.lock`. The catalog may initially be empty. No old path, new mount or file is adopted. A legitimate existing-v1 registration must bind the correct data volume, owner and shelf inodes. The existing v1 hourly automatic backup (SQLite, GIF, manifest) must be recent and fully verifiable; dashboard metadata or a v2 local snapshot cannot substitute for this contract.
3. Two bounded, purpose-scoped files signed with the already-enrolled **site and publisher keys**, respectively. No new key pair or paid host is needed. The site and publisher must explicitly consent to the new namespaces: a hooks signature, OBSERVER role or v1 receipt will be rejected. `/etc/gfctl/storage-owner.allowed_signers` must authorize principal `gfctl-storage-site` in namespace `gfctl-v2-single-host-storage-role` and repeat the same key as the existing managed-hooks `trust/site` pin. The signed `/etc/gfctl/same-host-storage.json` + its `.sig` bind the managed host, slot instance, reviewed Control and fixed physical cache/vault/application volume inode identities; its exact scope is `["write-local-analysis-cache","clean-one-expired-cache"]`. No issuer, role, paths or key may come from the operator request.
4. `/etc/gfctl/storage-release.allowed_signers` must authorize principal `gfctl-storage-release`, namespace `gfctl-v2-same-host-storage-retained-images`, with exactly the already-enrolled managed-hooks `trust/publisher` key. In the root-owned `/etc/gfctl/same-host-retained-images/`, the signed `release-set.json` and `.sig` bind the SHA-256 of that site grant and the ordered current/prior releases. Supply the immutable `{current,prior}-{manifest,config}.json` bytes for those two approved Linux/AMD64 OCI images. Raw hashes, the OCI manifest's config descriptor, runtime image ID semantics, Linux platform, revision and complete rootfs layer chain must agree with local Docker readback. The incumbent container and retained stock rollback tag are selected by the controller, not the operator. A tag alone, a registry digest for a different manifest, missing previous image, or stale/expired/reordered receipt is an explicit refusal. The program opens no remote registries and fetches no images.

Acquisition order remains prepare → deploy → registered local locks. The controller records an exact `storage-clean-one` request and never infers deletion from a missing file. Only a terminal inner journal, physically reread under the original protected cache identity, can close the outer record. Known pre-effect refusal is distinct from verified completion; an incomplete or contradictory journal leaves the global owner blocked. No automatic replay. On reboot, inspection/reconciliation never runs a new cleanup.

## Test evidence and limits

Native Linux acceptance removed one synthetic expired cache on a private tmpfs. For one recorded run: **11,403,264 allocated B**, **11,350,016 B** actual increase in available space, **−1** net free inode because the operation created durable receipts. Ten protected inode/SHA pairs (including a live approved cache, unregistered object, SQLite/GIF/legacy manifest and v1 tooling) remained unchanged. The native PTY confirmed the exact object; release guards were evaluated from real, namespace-verified OpenSSH signatures over **synthetic** OCI bytes plus **simulated** Docker projections. Real SQLite/GIF/manifest checks, kernel flocks, quarantine/unlink, disk accounting and durable journals were not mocked. Missing signed platform retention, v1/stale generation, wrong confirmation, cold-ingress drift or ambiguous interrupt fail closed. These tests are not a production enrollment, native Docker/Ubuntu whole-system qualification or a real BX11 operation.

## Existing-v1 operator workflow

Open the installed v2 operator as the currently commissioned owner, then **S → V**.
This does not create an analysis object. It groups the actual local capacity by filesystem
and reports protected regular-file allocations for SQLite, SQLite sidecars, GF3 media,
the application's automatic and manual backup shelves, v2 local points, and the persisted
system journal. Missing permissions, unstable directories and scan limits yield unknown or
partial results, not an assumed zero. The bounded metadata scan (up to 2,400 entries,
5 nested directory levels, 2 seconds of scan budget) does not follow symlinks, cross
nested mounts, read file contents or inspect Docker layer stores, secrets or remote repositories.
Hardlinks are counted once within each category. Categories may share data; their sum
is not a cleanup target. The mounted filesystem's used space includes other data, metadata,
and potentially shared/COW blocks. No sizing of BX11 or offsite proof is inferred.

The usage read does not require the separate signed **Storage write role**. Listing the
cache requires the pre-existing validated cache enrollment. If it is unavailable the menu
explicitly reports the candidate total as unknown. C only reviews an individually selected
row from this exact listing (its number or full object ID). It checks the signed Storage
capabilities, full/recent automatic v1 bundle and active/rollback images before offering
confirmation. A cache's allocated bytes are not a guarantee of how many free bytes will
become available. The final **I** receipt reports the exact item, available bytes before/after,
net difference and inode difference. The net includes receipt writes and concurrent filesystem
usage. Do not retry an uncertain cleanup. No broad prune, journal vacuum, or backup deletion.
