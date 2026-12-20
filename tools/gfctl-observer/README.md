# GF3 v1 side-by-side observer

This **separate tool-only profile**, not an application executor, has no path to a migration, restore, deploy, first write, worker, timer, service or port. Its portable zipapp uses Python ≥3.11 standard library, the existing GF contract's canonical JSON functions and stock OpenSSL. It does not import the disposable-LAB code or install the gfctl v1 menu. Qualification of this profile is not qualification of gfctl v2 management.

## Build off-host and review

```text
python3 -B tools/gfctl-observer/build.py --repo . --revision <full reviewed candidate SHA> --out gfctl-observer.pyz
```

All members come from explicit Git objects at the named commit. Build again into a new file to compare bytes. Archive membership is limited to the observer entry point, observer, placement, source identity and shared GF contract modules. No installer downloads another executable. The producing commit is displayed as `source_sha`; it is not the active product SHA.

## Trust before first execution

An independently approved **release** public key and a distinct **observation** public key belong to the operator, out of band. Their root-controlled paths are `/etc/gfctl-observer/release.pem` and `/etc/gfctl-observer/observations.pem`. Neither the builder nor the installer creates, enrolls, replaces or downloads keys. Demo/lab keys must never be accepted on a real host. Use a strict root-owned hierarchy, not a working tree or shared temp dir. Verify the approved SHA-256 through a separate authenticated channel. Do not pipe downloaded scripts into a shell. Before any execution, verify the release signature over the exact bytes with the already trusted system verifier. For an Ed25519 release signed using stock OpenSSL:

```sh
/usr/bin/openssl pkeyutl -verify -rawin -pubin -inkey /etc/gfctl-observer/release.pem -in ./gfctl-observer.pyz -sigfile ./gfctl-observer.pyz.sig
sha256sum ./gfctl-observer.pyz
```

Supported v1 identities are explicit: the helper and unit files at the #278 repository revision, and either of the two published menu SHA-256 values in that maintenance runbook. Other hashes block placement pending review, even when self-consistent. The running proxy must match the v1-approved Nginx digest; the exact Guard units, enabled and active timer, release marker, and a 1 GiB / 4,096 inode reserve on the tool, release and data filesystems are required. The plan binds the capacity class, not changing byte counts.

A successful signature or a matching SHA alone does not authorize an install. If a trust anchor, compatible host, external recovery evidence or native rehearsal is missing, **do not install**.

## Commands and mutation boundaries

**First observation (no state change):** from a separately trusted/verified copy, `/usr/bin/python3 -I -S -B ./gfctl-observer.pyz` is the same as the `inventory` subcommand. It reports sanitized active SHA/manifest hash, checkout ref, container image ID (not the OCI manifest digest), running/health status, Guard, v1 helper hashes and unknowns. The Compose project, service and sole running volume consumer must match v1. A metadata-only epoch of the volume/database/WAL invalidates stale plans even for unrelated writes; it is not proof of EF or a replacement for the independent observation. It never uses the v1 prepare helper, opens the live DB, fetches Git, creates a lock or alters a service. Missing state is not success. Do not substitute `gf3_prepare_release.py --check-only`; it can update refs and create a worktree on the server.

**Independent evidence:** placement requires a root-protected operator-supplied JSON file and a detached observation signature right beside it (`.sig`). Exact fields: `kind: gf3-v1-observations-v1`, `binding` (shared canonical SHA-256 of exact sanitized observed host/boot, active release, v1 helper identities, runtime and Guard), `issued`, `expires`, `schema` (observed last EF migration), `writer: v1-only`, `backup` (verified recovery point ID), `backup_time` and `restore_tested: true`, `proxy_tls_health: true` (independently observed HTTPS and DB-connectivity health). Epoch seconds are UTC. Observation lifetime ≤5 minutes; copy age ≤2 hours. A mere snapshot filename, a source migration list, a presence light or a hand-written guess is not proof. Independently validate the observation producer and original evidence; no production attestation generator is included. This tool is not a distributed lock and cannot certify a live DB schema or an exclusive app writer by itself.

**Plan:** `/usr/bin/python3 -I -S -B ./gfctl-observer.pyz plan place --witness /absolute/trusted/observation.json`. This still does not write. Inspect `not_after_utc_epoch`, `confirmation`, scope, facts, target and backup. On any discrepancy, stale proof or `BLOCKED`, stop. Do not remove guards to make it pass.

**Tool-only placement:** only after separate authorization and native qualification, use the same verified file, same action and immutable plan: `/usr/bin/python3 -I -S -B ./gfctl-observer.pyz apply place --witness /absolute/trusted/observation.json --expires <epoch-from-plan> --confirm <reviewed-digest>`. Expires within 120s; exact host, boot, SHA, image, helper, schema, writer, backup, current tool state, independent key hashes and requested operation are bound. The administrator must have independently verified the package before invoking its Python code. A second plan is rechecked under a nonblocking, observer-only directory lock and again before publishing the pointer. The example is not standing approval or a live install instruction.

**Startup:** same isolated Python flags, `/opt/gfctl-observer/current/gfctl-observer.pyz inventory`. No daemon is started. The install's only persistent target is the separately protected `/opt/gfctl-observer` namespace; `current` is a single atomic pointer to immutable package bytes and their metadata. Staging and pointer writes are fsynced. Interruption before publishing leaves the previous tool; inspect before retry. Unknown prior files are preserved and block replacement. A stale stage can be inspected later without automatic removal. Replacing the pointer may leave either complete generation on a power interruption; inspect actual state.

**Registration** is separate and observation-only: substitute `register-observer` for `place` in plan and apply, using the active package. **Tool upgrade:** use the newly verified package and a fresh `place` plan. **Tool rollback:** fresh `tool-rollback` requires a previous independently signed version and only changes the observer pointer. **Withdrawal:** `withdraw-observer` leaves signed previous versions and history but no active program; use the verified portable copy to withdraw/recover. No automatic cleanup. Registration cannot activate operations. Idempotent placement returns `NO_CHANGE` with no writes.

The only application writer remains whatever the independently witnessed host already had; this profile never becomes one. There is deliberately **no** `activate` / `deploy` / application rollback. V1, Guard and the live data remain untouched; `gfctl → 11` will not install this package. Physical production monitoring, writer handover, rehearsal of the exact full GF3 workload, secrets/trust enrollment and D01–D05 are separate gates, not satisfied by mock or storage transaction tests.
