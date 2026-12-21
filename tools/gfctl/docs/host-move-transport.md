# Dedicated host mover and installed restore transport

**Scope:** two independently enrolled disposable lab VMs, a storage witness and a dedicated controller.
Do not install these units with a production SSH key. This repository does not sign a site’s own physical fencing evidence.
Staging a replacement, successfully rebuilding a SQLite file or accepting a job does not transfer a writer lease.

## Operator path

1. Place the reproducibly built `host-operations-v1` at the fixed dedicated-controller path using the
   separately qualified operator installation. The public bootstrap controller, private VM receipts and
   the two scoped SSH identities must already be enrolled. The mover submits only its fixed templates to
   the **v2** launcher; the legacy `gfctl` name is reserved.
2. Run `gfctl migrate --from lab-a --to lab-b --controller-dir /var/lib/gfctl-host-controller --json`.
   Inspect both guests, disks, release, offsite selection, approval expiration and required gates. Missing
   independently operated fencing or storage is a block, not a reason to run a site script manually.
3. For an eligible plan, supply that exact saved plan on stdin with the same options and
   `--apply --request-id <new-id> --confirm <review-digest>`. An independent systemd-owned worker
   continues after the operator disconnects. Check it, without applying again, with
   `gfctl migrate --from lab-a --to lab-b --controller-dir /var/lib/gfctl-host-controller --request-id <id> --json`.
   Incomplete or ambiguous physical evidence retains both claims. Never clear those claims just to try again.

## Optional private storage connectivity

The ordinary installed GF worker has **no INET socket capability**. Optional offsite Restic uses only
`/run/gfctl-lab-offsite.sock` (root:gfctl-runner, 0660). A socket-activated, unprivileged,
separate TLS client checks the real local kernel peer UID, the explicitly pinned CA and the storage
certificate's IP SAN, then connects only to `192.0.2.13:8443`. It does not choose hosts from traffic,
contact DNS or fall back to a general network. Its systemd unit has deny-all with one /32 exception.
The optional image needs the official Ubuntu `bpftool` in its offline package plan. Missing effective kernel ingress or egress BPF, signed approval, storage credentials, host isolation,
certificate, exact installed Restic file or enrolled source IP blocks the transport.

Place the exact official uncompressed Linux amd64 Restic 0.18.1 binary as
`offsite-restic-linux-amd64` and the public pinned storage CA as `offsite-ca.pem` on the read-only ISO.
The role verifies both, then stages them together with the public signed storage registration without
overwriting foreign state. The independent provisioning controller must provide the private scoped
credentials and separately authenticated recovery ticket. Do **not** put them into a repository, grants,
archives for review, workflows or chat. For the optional channel the independently signed, read-only media
must contain `offsite-network.json` and its detached `.sig` made by the enrolled lab publisher. Supply the
same SHA-256 in the controller's approved artifact list and in the console's `offsite_network_sha256`.

The grant has **exactly** these fields:
- `kind: gfctl-offsite-network/1`, `policy: fixed-testnet-restic-tls13-v1`.
- `binding`: exact trusted host manifest fields `run_id, host_id, vm_uuid, machine_id, instance, installation_id, volume_id`.
- `offsite`: exact existing independent console/storage enrollment, including its run, host, guest and
  disk identities, repository ID, CA hash, private network ID and `append_only: true`. Do not add a selectable endpoint.

For a fresh **restore-only B**, the independently selected *initial* point can also be installed from
`offsite-selection.json` and its detached signature on the same read-only media. Its digest must be
in the approved artifact list and in the console's `offsite_selection_sha256`. The selection has
`kind: gfctl-offsite-selection/1`, the same host `binding`, the exact `network_grant_sha256`, and
the `selection` object independently supplied in the console's `restore_selection`. The captured
source disk, repository, image, release and manifest must all agree. Identical reinstallation is
safe, but a different existing ticket is never overwritten. Staging does not execute a restore,
update a final post-fence recovery point or release any writer.

Without the network grant the installation does not activate that socket; the normal local GF controller stays offline.
This is lab infrastructure, **not** independent physical/offsite or live GF3 boot evidence.
