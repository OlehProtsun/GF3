# gfctl v2: local verification boundary

These commands are for the isolated development worktree. There is no production profile in the branch. A successful local test does not qualify a host release.

## Discover before running

For Python-only gfctl checks on Windows:

```powershell
py -3.11 -B scripts/agent/check.py gfctl --plan --base origin/PROD2
py -3.11 -B scripts/agent/check.py gfctl --base origin/PROD2
```

The `gfctl` profile runs standard-library discovery at `tools/gfctl/tests`, fails on zero discoveries, and records JUnit evidence using the existing orchestrator. Run with the optional Textual dependency installed in a worktree-only virtual environment to cover pilot tests; keep dependency-unavailable skips visible. The same profile is selected by a targeted diff touching gfctl/bootstrap paths. It is included in a full profile, not a substitute for application checks. The `release` profile is not needed here.

Inspect `targeted --plan` before using it on a mixed diff. It can select a complete suite including a workstation Docker build, which is not the lab qualification. The latter must not run through an unverified endpoint or on the developer's general Docker daemon. Preserve all original required checks and production protection; do not claim a green remote CI for this branch.

## Evidence map

| Item | Local proof | Stronger environment |
|---|---|---|
| T01, T02 | Contracts, CLI, v1 aliases and clean rescue | Linux package activation and independent recovery session |
| T03, T04 | Private synthetic backup/restore and real local-file Restic where available | Linux unrelated-UID denial and independent lost-host restore |
| T05, T06 | EF inventory, synthetic permitted/denied edits, v2 launch-role guards | OCI-isolated runner on representative prefixes |
| T07–T11 | Local proof authority checks, fault-injected state rechecks, marker and journal validation | Disposable VM with its own daemon, actual reboot/fence/ingress and fault injection |
| T12 | Textual Pilot and rendered demo | Interactive Windows Terminal/SSH review |
| T13 | Local sanitized telemetry and expiry/dedup tests | Measured paired on/off baseline with 0/1/3 SSH sessions |
| T14 | Controller plan and synthetic foreign-volume refusal | Twice bootstrap + loss-of-VM drill with one delivery owner |
| T15 | Available local GF3 component suites | Isolated Docker/VM release qualification |

An isolated Linux VM must have independently confirmed identity, a private project namespace, uniquely labelled resources, own Docker daemon and no production environment or credentials. Win32 WSL context listing is not proof of such a VM. Never simulate a successful reboot, ingress or server install and report it as executed. Any command requiring a confirmed disposable VM remains **BLOCKED** until that environment is demonstrated.
