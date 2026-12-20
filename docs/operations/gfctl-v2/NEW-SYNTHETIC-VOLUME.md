# New synthetic volume before signing (disposable LAB only)

This is the input preparation for `scenario=new` on a new LAB A, **before** the installed host manifest can exist. The historic controller brought up VMs but did not construct `primary/SQLite.db`, its marker, or the signed install manifest. Never use a live volume, an existing target, or a customer backup. This is not a D04 restore, a migration, or a release authorization.

## Produce a fresh portable seed off-server

On a clean linked local worktree under the operator's home, not a main/service checkout or Unix root, with the .NET SDK, Python 3.11+ and the restored local NuGet package cache, run:

```text
python -B tools/gfctl/lab/prepare_new_synthetic_seed.py --source-sha <full-clean-HEAD> --new-run-id <32-lowercase-hex> --controller-volume-id vol-<32-lowercase-hex>
```

Obtain both IDs from the independently controlled disposable enrollment **before** building this bundle. They are identifiers, not credentials. The command accepts no input DB and no destination path. It reserves a new private ignored directory `.gf3-agent/installed-new-synthetic/<run-id>`, compiles into fresh artifacts using the local cache only, then invokes one reviewed EF test that creates the entire database from empty storage. It never launches GF3, a VM, Docker, SSH or a delivery. A previous/partial run refuses, even if its directory is empty. Choose a new run instead; no automatic deletion or cleanup.

After confirming one matching passing test, the helper selects only the Hero **post-migration** snapshot (`prefixes/prefix-1.db`), not the preceding `employee-hero/SQLite.db`. It checks the reviewed schema and complete history, SQLite integrity and the fixed synthetic GIF, and creates:
- `seed/primary/SQLite.db`, `seed/primary/communication-gifs/aabbccddeeff00112233445566778899.gif` and `seed/primary/.gfctl-volume-id`;
- `seed/seed-receipt.json`: the exact source SHA, pinned snapshot, run/volume IDs and SHA-256 of those three files. It contains **no** host inode, signature, approved image digest, live credentials or writer permit.

Use the seed only when the intended image is compatible with that snapshot. The fixture has a placeholder credential, not an operator login, and this alone does not demonstrate ordinary authentication or backup recovery. The GIF is a filesystem specimen; it is not proof of an HTTP-visible linked record. Keep the synthetic DB and all private build artifacts out of Git and review archives.

## Put it on a verified fresh guest before signing

1. Through the independent controller, verify the disposable A UUID, clean dedicated media/disk, internal-only NIC, absence of host shares/default route and known console. Record the preselected run/volume IDs and approved file digests outside the data volume. Authenticate the seed receipt separately; do not derive trust or the expected volume ID from a file on the target.
2. Transfer **only** the sealed three-file payload via read-only guest preparation media, not a host shared directory. On the guest console, verify the signer/pins, the exact file set and each digest **before any write**. The protected base is `/var/lib/gfctl-lab-data`; ROOT-owned, not writable by the application, not a link. Require the exact new run path to be absent. Create the run directory exclusively under that base, then the new `primary` and `communication-gifs`. An existing directory, unexpected mount or partial result is a STOP. Do not repair or adopt it and do not recursively change ownership on unknown data.
3. Populate only those exact **new** regular files without following links or overwriting anything. The root-owned run parent remains non-writable to uid 1654. Assign the primary and media directories to uid/gid 1654 with mode 0700, and the SQLite and GIF files to 1654:1654 with 0600. The independent identity selected by the controller must match the root-owned 0444 `.gfctl-volume-id` (32 lowercase hex, no `vol-`, LF allowed). Never copy the marker of an older volume to make a restored one pass. Recheck all hashes and ownership on the final guest filesystem.
4. Via that separate guest console, read the final directory and database device/inode (four decimal numbers): `stat -c '%d %i' -- <exact-new-primary>` and the same for its `SQLite.db`. Confirm they share the same device, the expected schema/history and media match the seed, and the proposed OS/VM, image and writer remain independently qualified. Never sign Windows, staging or ISO inode numbers as guest proof.
5. The controller now builds and signs the **final installed manifest** with the independently preselected prefixed ID, final guest device/inode values and other existing required fields, including immutable image digest. Bind its exact SHA-256 to a separately approved plan and provide it on a read-only ISO. The installed role reads the data marker and independently provisions `/etc/gfctl-v2/enrolled-volume` from the matched console and signed manifest only. A new boot is not a new writer approval. Do not perform this guest phase until all independent isolation, artifact and identity gates pass.

For `disk-loss`/B use a separately authenticated backup, offline restore and a new externally enrolled destination; verify data, media and single-writer fencing. The seed above is **never** a substitute. Guest transfer, actual verified install/reboot, and recovery require separate evidence.
