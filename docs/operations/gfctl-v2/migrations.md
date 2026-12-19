# EF migration qualification and read-only startup

**Scope.** This is an opt-in laboratory implementation. No production service, database, network, runner, signed admission receipt or installation is asserted by these tests. No synthetic migration lives under `DataAccessLayer/Migrations`.

## Operating modes

| Generation / mode | Behavior |
|---|---|
| Unset or `v1` | Existing working startup/maintenance contract, existing-file guard and backup remain. Development and the dedicated browser-test initialization keep their existing behavior. |
| `DatabaseStartup__Generation=v2`, ordinary Production | Requires the existing protected `/data/SQLite.db` and exact host-supplied `DatabaseStartup__ExpectedSchemaSha256`. A read-only connection checks the real WAL-aware snapshot, quick integrity, FK integrity, EF lock representation, exact history and schema **before** hosted workers start. It never calls EF Migrate, seeds or initializes a missing DB. |
| `v2 --gf3-maintenance-migrate` | The private, explicitly approved runner checks the actual pre-schema, the authorized exact EF prefix and expected post-schema; only then calls existing guarded backup/migrate on pending migrations and re-verifies. The writer fence, backup/restore point and single-use operation consent are separate trusted prerequisites; these settings are not an approval mechanism. `DatabaseStartup__BeforeSchemaSha256` and `DatabaseStartup__BeforeHistorySha256` are mandatory. |
| `v2 --gf3-maintenance-health` | Protected read-only volume, only private health route, no workers/delivery services. Verifies the expected schema/history at start and on health requests. |
| `v2 --gfctl-v2-verify-restore` | Same protected, isolated configuration and read-only check, exits without starting a listener. |
| `--gfctl-v2-lab-verify-restore <absolute-private-temp-dir> <expected-schema>` | Portable **synthetic restore only**. Native GF entry point, shared verification; requires DOTNET_ENVIRONMENT and ASPNETCORE_ENVIRONMENT both `GfctlRestoreLab`, no GF3_CONNECTION_STRING, a private direct temp subdirectory `gfctl-v2-restore-<guidN>` and regular `SQLite.db`/sidecars. Does not read app configuration, construct the app host, register workers, accept HTTP, or modify the database. This is not a full HTTP business smoke test. |
| `--gfctl-v2-inspect-ef` | Isolated candidate only (set both DOTNET_ENVIRONMENT and ASPNETCORE_ENVIRONMENT to GfctlEvidenceLab in a disposable sandbox with no GF3_CONNECTION_STRING): the real configured EF SQLite provider, `IMigrationsAssembly`, compiled `UpOperations` and provider `MigrationCommand` instances (including transaction suppression). No filesystem DB or API host. The host checks a bounded, duplicate-key-rejecting JSON data document and **does not execute the candidate’s DDL**. |

Keep production EF generation opt-in. The project does not set the flag in active Compose. Even in Development, opt-in v2 normal startup requires an explicit existing SQLite path and verifies it rather than initializing it. A typo in the generation, unknown v2 mode, expired/missing operator evidence, unverified artifact/schema, or lack of a qualified host must not turn into legacy automigration. An empty v2 Production database is never seeded automatically. Provision an empty lab/dev database explicitly; an initial production enrollment has to be designed, approved, and independently reviewed.

## Classification and evidence

`gfctl.core.migrations.plan` accepts an independently enrolled baseline and the candidate descriptor. It checks ordered IDs, all previous compiled operation/command identities, provider/version, runtime-seed indicators, and observed physical baseline. It returns **eligibility, not permission**. No-op application activation also needs the same verified OCI artifact and deployment state; no pending EF IDs alone is insufficient.

- **N:** no pending operations; history, physical schema, old rows and media still must match.
- **A:** simple empty table, nullable column without default/backfill, ordinary nonunique index. Compare the actual provider command with narrowly reconstructed SQL. Mixed or unrecognized commands cannot sneak into this path.
- **A\*:** empty child table against a confirmed stable baseline PK; test rejected orphan and delete behavior on independent synthetic records, plus unchanged parents and other rows. A new-parent dependency or unmodeled composite/update action does not qualify automatically.
- **B:** nonnullable addition, default, unique, rename/type/FK change, backfill, rebuild or transaction-suppressed effect. The shared additive validator refuses deployment/qualification. Such a migration needs a separately reviewed invariant-specific validator, exact artifact/base/policy/evidence/expiry and fresh single-use operator consent. No generic bypass or `force` is implemented.
- **C:** drops, arbitrary SQL, unknown/unsupported side effects, imprecise or incomplete extraction, version drift or inconsistent evidence. Refuse. A mixed batch inherits the highest risk; some interactions fail closed even when each step is supported individually.

`verify_rehearsal` compares two independent consistent DB copies against a private host-created reference. Only SQL reconstructed by the narrow host grammar is applied there. Every existing row is included in a disk-backed multiset of typed, length-framed row digests with explicit duplicate counts. Old columns are compared by name; NULL, bytes, strings, integers, floats and duplicates stay distinct. New tables must be empty and new nullable columns all NULL. Before/after EF history includes old product versions. The validator rejects unmatched schema, including views, indexes, triggers, PK/FK/delete actions, nullability and defaults. Resource/row/scratch/elapsed quotas block rather than sample.

SQLite catalog fingerprint `gfctl-sqlite-catalog-v1` includes catalog object type/name/table/raw DDL with explicit framing and CRLF normalization only outside literals/quoted identifiers. Unknown or differently expressed schemas conservatively require review. The EF lock table is handled separately; presence of an empty known lock table alone is not a lock. A populated lock with an independently active runner, a confirmed-absent runner, or no liveness evidence is reported as active, possibly abandoned, or unknown. Unknown layout is blocking. Never delete or clear a lock automatically: fence writers, retain a copy, diagnose the exact runner/operation and schema/history integrity, rehearse a separately consented recovery.

On the first baseline enrollment, `enroll_baseline` requires matching separate catalog and schema observations. Ownership, source/reviewer independence, artifact identity and approval are enforced outside the calculator. CI’s fixed `tools/gfctl/lab/fixtures/hero-history-v1.json` is only a laboratory anchor, **not** a production baseline or public signing key.

## Reproducing the evidence

1. Build `GF3.Tests/GF3.Tests.csproj` in Release. Set `GF3_EXPORT_RELEASE_BASELINE_DIRECTORY` to a fresh private **synthetic** fixture directory and run the test `EmployeeHeroMigration_FromProd2_PreservesExistingRowsAndExportsSyntheticBaseline`. Do not copy production data.
2. Run `tools/gfctl/lab/export_historical_ef.py --revision <SHA> --output <new-file> --temp-root <private-scratch>` twice, for `465a2d840563583e237436472259354bd13bdf13` and `610ba19eab2b342cd24775ee5290d70e1a39be00`. This reads immutable local Git objects, compiles each historical source tree separately using the **local** package cache and the same EF reader. No fetching. The latter is the merged PR #207 target. All 89/90 prior operation/SQL identities must agree with the receipt and candidate.
3. Run `python tools/gfctl/lab/rehearse_ef_chains.py --fixture <fixtures>/employee-hero --base-json <first-file> --hero-json <second-file> --scratch-root <private-scratch>`. The generator compiles a separate test-only assembly of 100 real EF migrations, runs actual SQLite migrations on private database **and media** copies, and independently compares state. It exercises no-auth-no-listener classification; it cannot approve deployment.
4. Use the repository’s `scripts/agent/check.py gfctl` for portable stdlib unit tests, and `dotnet test GF3.Tests/GF3.Tests.csproj -c Release --filter "FullyQualifiedName~GfctlV2MigrationTests|FullyQualifiedName~EmployeeHeroThemeTests"` to exercise EF and startup. `deploy/security/tests/rehearse_release.py` retains the fixed Hero pair and separately derives the current candidate plan and exercises v2 modes on a disposable Linux Docker runner. Do not point that runner at an external Docker endpoint or production.

### Exercised native transition matrix

| Independently checked states | Pending | Result |
|---|---:|---|
| Historic 89 → 90 (Hero) | 1 | A*: empty child, stable parent PK, rejected orphan, observed delete cascade; 54 old user tables and 14 synthetic rows preserved. The real provider emits no CHECK for EF MaxLength. |
| 90 → 91 / 91 → 92 | 1 each | A |
| 89 → 92 (skipped release) | 3 | A* |
| 92 → 102 / 102 → 152 | 10 / 50 | A |
| 90 → 190 | 100 | A |
| 190 → 190 (repeat) | 0 | N |

Portable checks also cover changed prior operations, newer/non-prefix/partial history, unexpected side tables/views/triggers or row/backfill, original type/duplicate preservation, rejected raw/unknown commands, seed/provider drift, and EF locking. Historical API tests retain lazy Auto and persisted explicit manual theme behavior. A passing native isolated transition is **not** a completed privileged Linux VM, Docker full-release or production qualification.
