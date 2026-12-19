# V2 startup and image-only rollback: validation scopes

**Do not install or run this against a production system.** The portable CLI is a synthetic release executor, not a way to control an installed GF3 deployment. A positive method/fixture test does not qualify a real Docker run. The separate real-image probe below is deliberately unavailable without a console-verified isolated guest and two independently qualified local artifacts.

## Ordinary startup (F05)

A newly enrolled Production-mode GF3 v2 has **three independent filesystem inputs**. Persist the enrollment on the operator-controlled guest, outside the business DB. Bind the read-only generation record at `/run/gfctl/enrolled-generation` (exact `v2` plus optional LF) and an independent 32 lowercase hex volume ID at `/run/gfctl/enrolled-volume`. After positively identifying a **new** owned business volume, provision its `/data/.gfctl-volume-id` once with that same ID. Check the actual Docker mount/device outside the application as well. Never create or copy an identity record on an unexpected populated target to make it pass. A pre-existing unmarked v1 host remains v1; the app never enrolls itself. The runtime binds must be recreated from durable enrollment after reboot, not from an unverified environment variable.

Expected schema is the independent target SQLite catalog fingerprint, **not** a platform digest or config ID. Refusals emit one machine-readable line `GFCTL_V2_REFUSED <reason>` and exit 78. Recognized reasons include `MIGRATIONS_PENDING`, `SCHEMA_MISMATCH`, `HISTORY_DIVERGED`, `HISTORY_NEWER`, `DATABASE_MISSING`, `LOCK_HELD`, `GENERATION_MISMATCH`, `ENROLLMENT_MISSING`, `VOLUME_UNKNOWN` and `VOLUME_MISMATCH`. Failure to start Docker, generic exit 125, timeout, unhealthy probe or multiple/conflicting diagnostics must NOT match.

The dynamic Linux Docker rehearsal uses a real nonempty pinned prefix (89 if the 90 baseline is already current), positive ordinary readiness through an isolated Nginx hop, separate zero-digest and real schema mismatch negatives, workerless restore/health, idempotent explicit maintenance and independent SQLite row/history/FK/media verification. For the ordinary no-seed assertion it explicitly provisions the normal pre-existing swap lifecycle activation **only on that synthetic copy**. This separates authorized runtime job writes from EF migrations. The historical full harness has privileged install/network/Compose phases: do not run it on a workstation or as an automatic fallback. Preconditions include offline dependencies, actual isolated guest, exact local candidate and populated release fixture inventory.

## Portable public CLI (F06)

From `tools/gfctl` use `python -B -m gfctl` (or installed `gfctl`). `lab init --parent <private-dir> --release-fixture same-schema` creates a **new** model with distinct retained synthetic OCI manifests on the same EF schema. It does not modify existing enrollment. Standard `lab init` still models a real SQLite M0 → M1 change and its older image must refuse the migrated history. Run `deploy rehearse`, `deploy plan`, and `deploy apply` with that exact plan on stdin, digest and request ID. After a successful release or fenced post-marker 503:

1. `rollback qualify --lab <lab> --json` compares the prior retained config/platform with active DB, history and media; commits separate probe writes on a **copy** and verifies them with another reader.
2. `rollback plan --lab <lab> --json` makes no changes. Inspect the returned image-only plan. Without fresh matching evidence it returns a diagnostic RecoveryPlan, not permission to restore the DB.
3. `rollback apply --lab <lab> --confirm <plan-digest> --request-id <id> --json` consumes the **exact plan JSON on stdin**. The executor rechecks under lock, persists an image rollback write marker before activation, and never restores a DB or issues Down. A new committed row invalidates an old plan. A moved mount, missing pin, stale or uncertain proof does too. After a schema mismatch, the allowed remedy is a new forward release qualified against the current data. `self rollback` remains distinct.

The portable workflow proves only its declared synthetic app contract. Its retained layers are not GF3 binaries. A positive portable receipt cannot open the installed/Docker path.

## Independent real Docker fixture driver (separate lab qualification, NOT an installed adapter)

Entrypoint: `deploy/security/tests/real_image_rollback.py`. No Docker command on import, no network/credential/host parameters. The guest driver only uses a local Unix daemon and creates disconnected non-privileged containers attached to its own newly created copy. It never restores/replaces a database or touches existing application containers. This is separate code from the synthetic CLI, so its status cannot be taken from the portable suite.

Prerequisites to supply from the **independently verified disposable guest console** (otherwise BLOCKED, never manufacture a lease): verify guest UUID, machine ID, daemon ID, isolation/egress, absence of production resources, expiry, two real distinct Git revisions built once, tested for linux/amd64, physically retained/published only to this guest’s isolated registry, and immutable platform/config mapping, exact required jobs and independent publisher. The fixture driver checks the artifact identities again; it is **not** a replacement for publisher/CI approval. Require Nginx by independently inspected and already-loaded config digest. The ABI of both GF3 images must support v2 ordinary startup with the expected schema. No pulls, builds, real service credentials or sample production database.

In the guest’s verified fixture builder run the existing `EmployeeHeroMigration_FromProd2_PreservesExistingRowsAndExportsSyntheticBaseline` .NET test with `GF3_EXPORT_RELEASE_BASELINE_DIRECTORY` set to a fresh private directory and `GFCTL_REAL_IMAGE_FIXTURE_PASSWORD` set to an independently generated disposable 64-hex random password (do not log it). The test seeds its own normal GF3 account using the real password-hasher. Put the **exported 90 target** `employee-hero/prefixes/prefix-1.db` at `specimen/SQLite.db`, plus `employee-hero/communication-gifs`. Do not mix the 89 baseline into the healthy same-schema test.

The guest-private directory `/run/gfctl-v2-qualified-rollback` and the empty trial parent `/var/lib/gfctl-v2-rollback-trials` must be preprovisioned root:root, mode 0700, no symlinks. The former contains root-owned 0600 files `lease.json`, `prior.oci-manifest.json`, `current.oci-manifest.json`, `fixture-password` and owned `specimen` (0700; DB 0600). The rollback DB/media exclusively come from the offline synthetic export. The lease schema is:

```text
format: gfctl-disposable-real-rollback/1
host: lab-a | lab-b
run: fresh 32 lowercase hex; one new run per scenario
machine_id, vm_uuid, daemon_id: independently observed identities
independent_console: true; egress: blocked; synthetic_fixture: true
expires_at: Unix timestamp; at most 48 h ahead
scenario: healthy | post-marker-503
current, prior: {revision: 40-hex source SHA, platform: sha256:<raw platform manifest>, config: sha256:<image config>}
fixture_sha256: 64-hex digest of the cold exported synthetic DB (no WAL/SHM/journal)
fixture_media: complete {synthetic gif filename: 64-hex SHA-256}
schema: independently reviewed target SQLite catalog fingerprint
nginx_config_id: sha256:<verified locally loaded Nginx config>
```

The independent controller supplies `<LEASE_SHA>` via the trusted console, not computed from an unknown guest file by the operator. Local immutable refs must be physically present as `127.0.0.1:5000/gfctl/gf3@<platform-digest>`. An OCI index or a local config ID is not a platform manifest.

```sh
python3 deploy/security/tests/real_image_rollback.py prepare --lease-sha256 <LEASE_SHA>
python3 deploy/security/tests/real_image_rollback.py plan --lease-sha256 <LEASE_SHA> > reviewed-plan.json
# A separate test operator inspects the exact target and the plan's fresh digest:
python3 deploy/security/tests/real_image_rollback.py apply --lease-sha256 <LEASE_SHA> --confirm <PLAN_DIGEST> --request-id <FRESH_ID> < reviewed-plan.json
```

`prepare` starts the current real image on a new owned data copy **after** a durable write marker, logs in via the normal employee API, commits a fresh notification-read ID and confirms it in a second SQLite connection. For `post-marker-503`, actual Nginx returns a controlled 503 specifically at the final check; the current writer is fenced and the data kept. On an isolated clone, the actual previous image must reach ordinary readiness, clean an expired row via its hosted worker **before any UI-state GET**, read the new row, perform an authenticated write independently visible in SQLite, pass history/media checks and leave the active DB unchanged. The clone is stopped independently. A new image-only plan applies only to the same current real volume with the same data. The old image must expose the post-marker row and answer the local test proxy. Unknown or incompatible schema, missing image/control data, unrelated errors or lost proofs do not qualify. Trial containers/volumes are never mistaken for a host’s ordinary workload; retain evidence, dispose only the independently owned guest and resources afterward.

**Unverified until actually run on the final candidate:** real registry publication and source/job chain, two real GF3 images’ startup/compatibility, actual Nginx 503 and positive old-image readback, guest systemd/reboot fencing and rollback of a normally installed service. The real-image driver does not implement a production service adapter, external identity provider or proof of cross-VM fencing.
