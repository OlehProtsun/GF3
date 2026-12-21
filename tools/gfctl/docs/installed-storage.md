# Installed Storage (disposable Ubuntu only)

Open the installed dashboard and press **S**. Opening it reads the shared storage summary; it does not scan recursively or delete anything.

The sections are **Local Storage**, **Offsite Storage**, **Backup History**, and **Restore Verification**. The three offsite sections display only cached observations. They neither connect to a provider nor enable retention. Actual provider sizing, history, and recovery times remain unknown until verified. See [the Storage Box runbook](hetzner-storage-box.md).

Select **Analyze storage** and wait for the bounded scan to finish. Use **Sort largest** or **Section** to inspect Overview, What grew, Protected, and History. Select a row and press **I** for the complete explanation. The compact layout preserves keyboard access at 80×24.

Only explicitly recommended, reproducible, service-owned disposal objects may be selected. **Select recommended** selects up to sixteen eligible objects only when the set fits, otherwise select individually. **Review cleanup** shows the exact set, expiry, actor and digest. Cancel is the initial focus. Apply requires the exact phrase and the worker independently checks the plan again before any irreversible action. **U** on the active cleanup journal requests stop for remaining objects; completed removals cannot be undone. Reattach to the same job after losing SSH, not another apply.

The installed launcher is `gfctl-v2` on an explicitly enrolled lab. To read JSON:

```sh
gfctl-v2 storage --json
gfctl-v2 storage scan --json
gfctl-v2 storage show <scan-id> --json
gfctl-v2 storage history --json
gfctl-v2 storage offsite --json
gfctl-v2 cleanup plan --scan-id <scan-id> --object-id <opaque-object-id> --json
gfctl-v2 storage result <operation-id> --json
```

For apply, extract the plan alone from the reviewed response and use the exact digest and a fresh stable request ID:

```sh
gfctl-v2 cleanup apply --confirm <exact-digest> --request-id <stable-request-id> --json < plan-only.json
gfctl-v2 ops attach <stable-request-id> --follow --json
```

Allocated blocks, logical size, unaccounted usage, and observed filesystem free space are distinct. Estimated recovery never counts as current free capacity for deploy, backup or restore. Logical bytes may not equal real space released. The worker does not prune Docker, remove volumes, expire backups, remove system packages or kernels, or clean arbitrary paths. Older images and unfamiliar stopped containers remain separate review/read-only, not recommendations.

Do not run cleanup on production. Local Textual/CLI tests are presentation and protocol evidence, not proof of actual freeing of blocks. Keep their fixtures separate from independently witnessed Ubuntu results.
