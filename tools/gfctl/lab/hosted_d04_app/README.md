# R4 native source-data proof (disposable LAB only)

This separately gated workflow admits one new stock Ubuntu 26.04/KVM A on the
owner's LAB ref, with 94176a04a8a8fa785c90e4ad8591cbc44bf850d3 controller and
d571ddd27ec9f6216f2840b6970cbb5b92ee861a independent native harness.
The stock first-writer controller and Ansible installation are unmodified.
The separate launcher composes narrow hooks on the pinned original controller
in memory. A one-use launch flag is added to the independently transferred
console only before media issuance; the same enrolled publisher independently
signs the VM/boot/run/release/image/container and exact guest-witness code.
Only the three private synthetic inputs (manager name, manager password and
fixture JSON) are staged as bounded, byte-identical single-link files.
Rock Ridge otherwise preserves host hardlink counts and the installed host
would correctly refuse those regular files. Existing readonly media,
seed pins, host checks and the separate TLS pin all remain mandatory.
The application writes exactly one communication with a generated two-frame
GIF through its authenticated private HTTPS API. A lost HTTP response never
causes a second POST. An unrelated seeded row and GIF must remain identical.
The installed backup operator creates and verifies a full snapshot via separate
public commands. Read-only guest verification checks both row/media coordinates
in that exact sealed DB/manifest. No GF3 settings or roles are edited.

Only one small final public JSON artifact is retained: approved code/image and
manifest digests, ephemeral LAB IDs, exact completion flags, the two GIF
hashes, counts and timings. No SQLite/GIF/manifest bytes, image tar, host
witness dump, private key, credential, policy, console record or VM disk
is uploaded. Failed runs produce no completion artifact; the log may contain
a fixed stage and error category plus an HTTP status, never an exception
message or guest response. The POST stage denotes possible effect and must
not be replayed.

This qualifies the A-side application and installed local backup only, after
an actual run. There is deliberately no Restic, external storage, restore,
writer cutover, production route, deploy entitlement or release result.
The dedicated LAB push path does not trigger other native workflows. If the
pinned historic OCI artifact expires, obtain a separately verified replacement
instead of relaxing the manifest or silently substituting an image.

## Optional portable handoff, not D04

With no flag the workflow above still has no Restic and emits only the source
receipt. Opting in uses the installed native full-dr capture and readback
already proved above. It reads only the sealed SQLite, the exact old and
application-created GIFs, and their stock manifest, using authenticated
bounded SSH chunks; the publisher's grant must name this particular disposable
B public certificate. The complete point is checked again by stock
`gfctl.core.backup.verify`, then processed outside A in private runner scratch
via the same stock `Uploader` and `Verifier` used by the installed transfer
adapter. This is not `InstalledTransfer`: no storage-VM enrollment, fixed
TLS relay, SFTP, append-only enforcement, or external provider is exercised.

Before an explicitly approved run, obtain the expected B UUID from the
independent VirtualBox controller. Generate a dedicated short-lived LAB
X.509 recipient key on that separate disposable B, not on A, not on the
source runner and never on production. Keep the private key local to B
(owner-only 0600 below a 0700 directory). Record SHA-256 of both the exact
public PEM and the DER SPKI over an independent channel. The source runner
takes only these public requirements under its private
`RUNNER_TEMP/gf3-r4-d04-portable-input`, containing exactly:

- `recipient.pem`: the exact approved public certificate (RSA 3072 or larger).
- `recipient.json`: `{"format":"gfctl-r4-d04-b-public/1","vm_uuid":"<B UUID>","public_sha256":"<PEM SHA-256>","spki_sha256":"<DER SPKI SHA-256>"}`.
- `restic-test`: the already reviewed Linux amd64 Restic 0.18.1 binary,
  independently hash-checked against the stock pin.

All inputs must be ready before setting `GFCTL_D04_PORTABLE=1`; missing or
misbound inputs stop, with no plaintext or direct provider fallback.
Run only in the same separately gated LAB runner shown above. Ordinary workflow runs deliberately do not enable these inputs or upload either portable output. The independently approved public test below can enable the two typed encrypted outputs. Choose approved separate durable destinations **before** enabling an
ephemeral runner, or its teardown will discard the handoff. No real data,
credentials or repository should ever be used here.

- `gf3-r4-d04-portable-transport/portable-restic.zip` contains only the
  ciphertext Restic repository and a bounded public capsule manifest, never
  source SQLite, media bytes, a private key or a plaintext Restic password.
- `gf3-r4-d04-portable-escrow/recovery-key.cms` is separate. Its independent
  Restic password and exact repository/snapshot/manifest binding are sealed
  to B's public key using OpenSSL CMS authenticated AES-256-GCM and RSA-OAEP
  with SHA-256. Do not copy the source password, private key or app SSH keys.
  Transport ciphertext and escrow through separately approved custody paths;
  do not attach escrow to the public proof or to the repository archive.
- Retain the exact source SHA and `portable-handoff-proof.json` through an
  authenticated source evidence channel. Use the capsule SHA-256 from
  that verified receipt, not one supplied by an untrusted transporter.

### Clean B procedure, not run by this lane

1. On the separate Windows VirtualBox machine, independently record the
   disposable B guest UUID, new disk, exact approved Ubuntu image and
   isolated NICs with no source disk or share. Do not power up or reuse A.
   Retain hypervisor/storage custody evidence separately. The source
   capsule does not authorize or prove this physical step.
2. On B only, run `portable_handoff.py` from the exact reviewed code with
   the trusted stock package available. Supply an empty private
   `--verify-work`, the `--capsule`, its separately verified
   `--capsule-sha256`, the separate `--escrow`, local
   `--recipient-cert` and `--recipient-private`, expected `--expected-b`
   UUID and the pinned `--restic`. No response prints password or files.
   It rejects incorrect keys or modified ciphertext, admits one exact
   snapshot, checks all repository data and matches the full stock
   manifest and inventory. It creates no GF3 volume and never starts
   GF3. A passed component result has `restore_tested:false`.
3. Separately enroll the clean target and an actually independent
   read-only lab storage authority with the exact repository, snapshot,
   manifest and source/B identities. For the stock installed path,
   review `gfctl-v2 offsite restore-plan --backup-id <id> --json`, bind its
   one-use consent to the new private volume, then restore and independently
   verify EF history, integrity/foreign keys, both original/new synthetic
   rows and media, and the same pinned GF3 app on B. Perform physical
   restore and app smoke under separate approval, preserving A custody
   and using no production or real Box. Only that evidence can qualify
   an independent restore. Do not run `forget`, `prune` or writer cutover.

`rehearse_portable_component.py` is an explicit offline synthetic test using
the official hash-pinned Restic. It leaves out native A transport, actual
independent B enrollment, physical restoration, external/production
qualification and production credential custody. It must not be used as a
replacement for those acceptance gates.

### Hosted transport approval (public repository, dormant by default)

This gate exists on the dedicated LAB ref only. It never uses the production
branch, a private key, provider credentials or a third-party endpoint.
Ordinary pushes remain source-proof-only, even while a previously used public
intent is still in the tree. To land **only this whole unarmed patch**, the
verified owner can use the exact subject `Validate disabled native D04 portable handoff`
in an isolated one-commit LAB push. The exact reviewed landing diff is
checked independently. That push runs the protocol tests and preflight,
but never starts KVM or any upload. Other ordinary scoped edits still run
native source proof. GitHub's manual dispatch requires a default branch
registration; this lane does not change the default branch.

**Only after the owner separately approves one public test** with the two
encrypted synthetic-only outputs, add exactly these three files in one
new commit under `portable-owner-intent/`, without any other diff:

1. `recipient.pem` and `recipient.json`: the exact approved B public files.
2. `intent.json`: use the following schema. Every digest is lower-case;
   timestamps are exact UTC with a Z suffix (valid window at most one hour).
   `parent_sha` is the current LAB tip after landing the unarmed code,
   not the future arming commit. `b_custody_receipt_sha256` is only the
   digest of the independently verified B-local custody proof, never the
   guest private key, full receipt or private diagnostic paths.

    ```json
    {
      "format": "gfctl-r4-d04-hosted-arm/1",
      "public_synthetic_approval": "public-synthetic-ciphertext-and-separate-b-wrapped-escrow-1day",
      "product_sha": "94176a04a8a8fa785c90e4ad8591cbc44bf850d3",
      "parent_sha": "<exact 40-hex prior LAB tip>",
      "nonce": "<one-time 32 lower-case hex characters>",
      "approved_utc": "<owner approval in UTC>",
      "expires_utc": "<UTC time no more than one hour after approval>",
      "recipient_json_sha256": "<SHA-256 of exact public enrollment JSON bytes>",
      "recipient_pem_sha256": "<SHA-256 of exact public PEM bytes>",
      "b_custody_receipt_sha256": "<verified B-local custody receipt SHA-256>"
    }
    ```

The commit subject must be exactly
`Authorize one public synthetic D04 ciphertext handoff: <nonce>`.
Only the verified GitHub repository owner may push that single, non-force
arming commit on the exact LAB ref; the first attempt only can arm.
An altered, expired or reused approval does not grant transport. A normal
descendant/cleanup commit is proof-only. If it fails, do not re-run the
armed action or append a new arm without fresh, explicit owner approval.

Once armed, the runner installs only the exact pinned official Restic
archive and executable into private disposable scratch, re-reads the
isolated native A sealed point, and will not produce an artifact unless
stock verification, exact source archive/capsule hashes and B recipient
crosschecks all pass. For the sole approved successful run:

- `r4-d04-synthetic-ciphertext-<run_id>-1` contains only `portable-restic.zip`.
- `r4-d04-synthetic-b-wrapped-escrow-<run_id>-1` contains only `recovery-key.cms`.

Both separate packages expire after one day. That armed run uploads exactly
two artifacts, not an additional JSON. Read only the bounded SHA and stage
receipt in its D04_LAB_PUBLICATION_READY log. Ordinary source-proof runs
still retain the normal sanitized JSON. Repository viewers may be able
to obtain these disposable **ciphertexts**. Same-provider transient transport
is not separate administrative custody; only the off-GitHub B private key can
unlock the escrow. Neither portable path uploads an original DB/GIF, a
plaintext password, a private key, signed guest media or a VM disk. Retrieve
only after the exact run concludes SUCCESS and reports attempt 1 (a ready
log does not prove that the two uploads completed). Read exactly one
D04_LAB_PUBLICATION_READY JSON line from the successful check and compare its
run ID, LAB revision, stock controller pin and the two public B key pins.
List that run's artifacts, require exactly the two expected names, and
record both artifact IDs and GitHub-reported sha256 digests. Independently
check each downloaded outer GitHub ZIP against its own artifact digest.
Require exactly one ordinary member per outer ZIP, and compare the
portable-restic.zip and recovery-key.cms member bytes against the separate
capsule_sha256 and escrow_sha256 in the typed log. The outer GitHub/AWS
archive digest or HTTP ETag is not either inner payload hash. Verify that
neither wrapper contains any additional file before delivery, and never
re-run attempt 2 to repair a missing upload. Continue to the clean-B plan
above. The proof-only artifact is still
just bounded JSON and does not qualify network offsite or physical restore.
