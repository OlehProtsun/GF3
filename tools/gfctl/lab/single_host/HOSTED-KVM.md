# Hosted disposable KVM: exact inputs, invocation and remaining native gate

**Not a verified native pass.** This is a private LAB runbook plus disabled preparation and native workflow drafts for the fixed artifact. A narrowly guarded positive passive-only wrapper is provided. It was checked locally as a component, not yet run under KVM. Existing historical KVM installed-A is not existing-v1 qualification. Do not select its retired `v1` mode through direct import: the actual historical CLI at this commit deliberately permits only `installed-a` and its v1 body calls the retired installer. Never rename a guest to evade live admission, remove markers, run this on an owned server, or use PROD2, real BX11 or paid resources. Do not add a deploy binding/default branch change.

## Provenance and retrieval (on the controller only)

| Item | Exact binding |
| --- | --- |
| Product / unsigned byte identity | `c7a474c82e0fe15342d0d104b874c9fbcc8b6276`; stock bundle SHA-256 `64f807af730abc7f0c2f094a8c4846660d77c3b91be4a19436d9065635f5272d`, 2,933,592 bytes. This exact SHA built independently again without the network. The LAB publisher signs it separately, not the standalone tool package from December. |
| Native **fresh-A** reference (not a v1 pass) | [GitHub-hosted run 51040654289](https://github.com/OlehProtsun/GF3/actions/runs/51040654289), exact harness `e9673714f685f33d0729e2d9a32725a56c428a5a`, `.github/workflows/r4-lab-five.yml`, `tools/gfctl/lab/hosted_guest_pilot/controller.py` and `tools/gfctl/lab/hosted_clean_r3/prepare.py`. Its actual installed product was `94176a04a8a8fa785c90e4ad8591cbc44bf850d3`. |
| Original GF3 OCI only | [Artifact 17447070793](https://github.com/OlehProtsun/GF3/actions/runs/50821646278/artifacts/17447070793), SHA-256 `02804ec3fee9eeecd1b5ec2fd2b7cef2ba028e2a0eea9995174ec26c59b48bc8`, 310,364,744 bytes archived; `application.oci.tar` SHA-256 `3a52204b22c8255d751ef3aaa95ce4a96a032ea957354c90638494632974b283`. GitHub metadata at 2026-12-22 13:10 UTC said available, expires **2026-12-23 14:26:17 UTC**. After expiry use independently retained identical bytes or report a blocked input, not a floating tag. |
| Reviewed **synthetic** EF90 seed/GIF only | [Artifact 17376136643](https://github.com/OlehProtsun/GF3/actions/runs/50646739667/artifacts/17376136643), SHA-256 `62169273c9d0400c0f8a64f67ac5781c9b8facadcab3b3b28a0ee0e62d1fefae`, 876,170 bytes archived, expires 2027-03-20 16:29:34 UTC. Extract only the old preparer's two specified members. It inserts one per-run synthetic manager and linked GIF row locally then validates EF90, Integrity/FK. Never substitute population or production. |
| Official Ubuntu guest image | Exact version `https://cloud-images.ubuntu.com/releases/resolute/release-20261212/ubuntu-26.04-server-cloudimg-amd64.img`, SHA-256 `3deac6366b7ab3a2f0c60e96292362ec707ea245c8a5d3cbdff02f5afaa6f1c0`. Follow the prior controller `inputs()` checks for signed Canonical `SHA256SUMS`, key fingerprint `D2EB44626FDDC30B513D5BB71A5D6C4C7DB87C81` and distro 26.04/AMD64. Any absent pinned mirror/input fails closed. |
| Guest package input | Use the exact independent 29-package offline plan in `e967…:tools/gfctl/lab/hosted_guest_pilot/verified-packages.json`, plan SHA-256 `741e1ab25fcb95f06aecb29d56c28fadb4e78a5f8fede058c52daa9f5e03cff5`; use the unmodified `guest_install_debs.py` and validate every version/byte digest from the plan before attaching. Guest never uses Ubuntu/Docker Hub, PyPI or GitHub directly. |
| Historical raw v1 and official Nginx | exact menu/helpers `386a4177457804024a6015316d3ec0d322f726f9`, former R3 source `3da3c9d10177e75ceeb9508dcecfe7fd06049492`. `tools/gfctl-install/lab/pinned_nginx.py` in historical source calls `obtain(destination)`, whose official Docker Hub verification and final `8028cc0a…f4d4de` hash were independently reproduced. |

Use a new private job directory (`umask 077`, real `/home/runner/work/_temp/gf3-v1-qualification-…`, at least 8.5 GiB free). Runner must be standard GitHub-hosted `ubuntu-26.04`, actual `/dev/kvm`, owner repository exact, test ref independently approved, no `/opt/gf` on the **controller**. Use only `contents:read` and `actions:read` permissions and a job step-scoped short token for the historical artifact fetch. The only authorized native test ref in these drafts is `refs/heads/codex/gf3-v20-lab-existing-v1-1222`. The old preparer rightly rejects that ref; it is **not** invoked or tricked into accepting it. `hosted_r3_inputs.py` uses a new owner/runner/ref/KVM gate, verifies the exact old code and every ancillary file from raw Git, and compiles only the reviewed artifact/SQLite fixture body. It does not import historical CLI admission or any former runner. It writes the private `gf3-r3-hosted-input` tree under this job's temp directory. Do not invoke the historical `prepare_inputs.py` release chain or application deployment on this lane.

The disabled `hosted-prep.workflow.example` shows the exact guarded checkout, extraction, stock artifact and baseline-media prep on the newly designated isolated test ref. Before preparing the second ISO, also include the exact current qualification runner and **only** the two controller public LAB signers under `qualification/`. Generate release/site/observation/operation and the two extra lab roles from six independent test keys outside the guest; retain none in artifacts. Keep test private SSH keys, seed cloud-init, OCI, virtual disks, role approvals and serial output private. GitHub artifacts may contain only explicitly enumerated sanitized receipts.

## Real boot recipe (operator/controller; no blind use of old flow)

Set `w` to the new private runner directory and use a known free controller loopback port (historical `54911`). Prepare `w/user-data`, `w/meta` and `w/net` using the audited host bootstrap from `hosted_guest_pilot/controller.py` lines 73–85 of exact `e967…`: per-run synthetic `gf3ev-adoption-<8-hex>`, random real VM UUID and test-only keys; no root SSH or password login; pin independent test host key; one MAC and private static `192.0.2.15/24` with **no** DHCP/RA/default route; package update and upgrade disabled. Verify same identity independently over the real QMP process and private serial handoff. No external load, fixture status spoof or fallback accelerator.

Create `w/input.iso` from the exact stock first-media input tree using label `GF3TEST`, root ownership and read-only files, including authenticated guest package tar and the private synthetic manager credential pair required only by the genuine linked GIF proof. Create `w/v1-fixture.iso` from the prepared second tree using `genisoimage -quiet -R -J -uid 0 -gid 0 -file-mode 0444 -dir-mode 0555 -V GF3_R4_V1 -o "$w/v1-fixture.iso" "$w/v1-tree"`. Record the exact SHA of each ISO and cloud-init seed. Prepare and attach the private disks with the same signed-image/boot constraints as the audited prior controller:

```bash
cloud-localds --network-config "$w/net" "$w/cloud-seed.iso" "$w/user-data" "$w/meta"
qemu-img create -f qcow2 -F qcow2 -b "$w/ubuntu-26.04-server-cloudimg-amd64.img" "$w/os.qcow2" 12G
qemu-system-x86_64 -name "$name" -machine q35,accel=kvm,smbios-entry-point-type=64 -cpu host \
  -uuid "$uuid" -smp 2 -m 4096 -display none -nodefaults -no-user-config -monitor none \
  -serial "file:$w/guest.serial" -qmp "unix:$w/qmp,server=on,wait=off" \
  -drive "file=$w/os.qcow2,if=virtio,format=qcow2" -device virtio-scsi-pci,id=scsi0 \
  -drive "file=$w/cloud-seed.iso,if=none,id=seed,format=raw,media=cdrom,readonly=on" -device scsi-cd,drive=seed,bus=scsi0.0 \
  -drive "file=$w/input.iso,if=none,id=media,format=raw,media=cdrom,readonly=on" -device scsi-cd,drive=media,bus=scsi0.0 \
  -drive "file=$w/v1-fixture.iso,if=none,id=v1,format=raw,media=cdrom,readonly=on" -device scsi-cd,drive=v1,bus=scsi0.0 \
  -netdev "user,id=g0,restrict=on,ipv6=off,net=192.0.2.0/24,host=192.0.2.2,dhcpstart=192.0.2.15,hostfwd=tcp:127.0.0.1:$port-192.0.2.15:22" \
  -device "virtio-net-pci,netdev=g0,mac=$mac" -sandbox on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny
```

A reviewed native orchestration step must still generate the above identity/media, verify the live QMP exact inventory and actual default-route/bridge state, pin SSH (`-F /dev/null`, no inherited agent/config, strict pinned new host key, localhost endpoint only) and bind an independent sanitized serial/SSH proof before passing either guest command. It must guarantee stop/cleanup of only this ephemeral QEMU process. It may use only the reviewed bootstrap parts from the former launcher, never its installed-A/deploy path. The separate `hosted.py` wrapper now implements these steps for the exact new dedicated isolated branch and fixed artifact. It keeps only the hash-verified safe `e967…` boot prefix, not its CLI guard or obsolete mode body; it invokes a separate scoped guest adapter. Do not copy unknown host files, use a separate user account, pass an arbitrary URL or broaden that gate. The manual steps below are the review map for the guarded automation, not extra commands to execute after the automated run.

1. In the **verified disposable guest only**, mount by `LABEL=GF3TEST` at `/run/gf3-evening-media` and `LABEL=GF3_R4_V1` at `/run/gfctl-v1-fixture`, read-only ISO9660, `nosuid,nodev`, and record controlled fstab entries for those two ephemeral media to survive reboot. Run the exact offline guest installer `GF3_TEST_NONCE=<verified nonce> python3 -IB /run/gf3-evening-media/guest_install_debs.py /run/gf3-evening-media/ubuntu-debs.tar --start-lab-docker` before `/opt/gf` exists. Independently ensure Docker and containerd boot enablement **before** baseline setup; the old helper starts them but does not itself assert both are enabled. Any optional host Nginx packaged unit is distinct from the genuine Compose Nginx and must not be brought into service by the fixture.
2. Run the fixed baseline-only `setup` with independently observed stdin scope as in README. If it refuses or only partial, stop. Observe again after the normal first Guard run, amassing independent sanitized baseline, sole writer, exact helpers/IDs/inodes, HTTPS and local restore evidence. A genuine fresh active-row receipt is separate from the immutable old restore copy; a missing receipt must stay unknown. Do not force Guard. Only the real QEMU guest is permitted to reboot in an approved later passive test.
3. Set the fixed disposable marker; create the stated separate LAB root with the six signer roles. On the controller run `python3 -B tools/gfctl/lab/single_host/qualification_witness.py --history "$historical_git" --proof "$w/host-proof.canonical.json" --inventory "$w/v1-tree/inventory.json" --runner "$w/v1-tree/qualification/qualification.py" --bundle "$w/gfctl-live-r4.pyz" --port "$port" --hostname "$name" > "$w/topology.json"`. `host-proof.canonical.json` is produced by the independent pinned live QMP/serial proof, never fabricated from the guest request. The helper rechecks real QMP and binds exact identities. Observer uses real private ephemeral signer to sign the raw bytes, e.g. `openssl pkeyutl -sign -rawin -inkey "$private_hypervisor_test_key" -in "$w/topology.json" -out "$w/topology.json.sig"`. External LAB operator supplies its **separate** test signature. Do not upload these files wholesale or co-locate the keys with the guest. The usual stock OpenSSH lab release/site/observation/operation roles must be independently issued per the actual stock design; use exact namespace `gfctl-live-placement-<role>-v1`, sorted compact ASCII JSON + LF, and `ssh-keygen -Y sign -f <test-role-key> -n <role-namespace> <exact-file>` on the controller, never arbitrary plaintext interpreter input.
4. First request read-only `facts` with explicit scoped LAB approval and real stock enrollment, then bind independent local restore witness to the observed actual topology and `baseline_sha256`. Only then perform signed LAB `plan place` and exact plan/operation approvals, `apply` and `status` against the dedicated test slot. Signed outer approvals use compact canonical bytes without LF; stock wire records use the stock canonical format **with** LF. Correct product `LIVE_TOOL_PLACED` result is nested under `LAB_QUALIFICATION_ONLY` with a genuine stock disposable denial before/after. Re-read v1/data/Guard independently; if requested also perform deliberately approved same-host **tool-only** withdrawal and normal disposable reboot, with fresh topology after reboot. Passive placement is not writer transfer, application deployment, installed production TUI or D04/D05.
5. Retain the completed stages only. A successful package/input prep, sealed descriptor check, `NO_CHANGE`, forced V1 repair, failed plan, or independently resolved prior native run is never a native PASS of this candidate. No stock live root, key, service, bucket, mount, production connection, app/DB mutation, or GF3 deployment is authorized by the LAB approval.

## Dedicated passive runner invocation

After reviewing the separate hosted adapter patch and enabling only `hosted-native.workflow.example` on the actual new dedicated isolated ref, use the workflow steps as written. The exact native command on the approved standard hosted runner after authentic synthetic input preparation is:

```bash
w="$RUNNER_TEMP/r4-v1-qualification-prep"
/usr/bin/python3 -B tools/gfctl/lab/single_host/hosted.py \
  --history exact-history --prepared "$w/v1-tree" --bundle "$w/gfctl-live-r4.pyz" \
  --out "$RUNNER_TEMP/gf3-r4-v1-passive-receipts"
```

It boots one real Linux analogue, waits for the genuine stock Guard timer completion, and asks the production gate to deny its disposable marker while actual passive place/withdraw occurs only in a separate LAB slot. It queries only the fixed synthetic row read-only from committed active SQLite, and separately checks legacy files, running container identities, live health and the original lock inodes. Distinct test role keys used by automation are minted in one appropriately isolated controller for this explicitly approved synthetic scenario, not independently held production custody. Only `completed-passive-steps.json` and `passive-terminal.json` are uploadable. No reboot, unsafe promotion, active rollout, production-readable backup, installed stock TUI or v2 ownership is part of this lane. If only the first passive stage completed, retain its receipt and report the next blocked stage.

## Optional independent real SSH dashboard receipt (exact `3af…` artifact)

The native placement lane remains independent. After the reviewed stock LAB placement is confirmed, optionally pass `--dashboard` to the same scoped `hosted.py` command and add the official Ubuntu `python3-pyte` package to the **hosted controller** apt tool list only. No default job or production workflow is changed. The new extra test must not be used to pass the actual live-production profile. It uses a separately signed boot/identity/exact-slot/UID/SSH-key/expiry-bound LAB grant; the production observer remains unchanged and is genuinely called under the test UID only to require its disposable-identity refusal. A dedicated forced-command SSH UID/GID has no Docker/sudo/journal memberships and permits only typed `status`, foreground `dashboard`, and a negative stock-admission check. It cannot run any other command, and non-PTY dashboard requests refuse.

The test uses the exact verified stock Textual component from the sandboxed installed `3af…` slot, with a persistent `LAB` banner and the **actual producer** timestamp displayed. A separate bounded root-side diagnostic call publishes the same boot-bound receipt protocol using real fixed-name inspect of the already-running v1 containers and strict synthetic-CA HTTPS to pinned `127.0.0.1:18443` with SNI `gf3-v1-lab.invalid`. It does not replace the incumbent data mount, modify system certificate trust, give the reader Docker privileges, or start a service. Its only publication is a root-owned tmpfs record in `/run/gfctl-v2-v1-qualification-view`; production registry/cache stay untouched. Each real `2` panel render must visibly show fresh app/HTTPS/DB data and its producer timestamp, and `r` must visibly render a distinct new genuine timestamp while the same SSH session stays foreground. Host/disk/CPU/RAM/systemd remain stock live reads. Guard completion and actual backup integrity/offsite are not inferred by the view adapter. The test visits all four panels and exits using `q`.

Only `lab-dashboard-terminal.json` (or its fixed `lab-dashboard-blocked.json` reason) should be retained separately from the passive receipts. Do not retain terminal streams, raw snapshots, guest identities, users, signing material, certificates or media. Reader failure still proceeds to verified passive withdrawal and does not upgrade the independent placement receipt. No application write, deployment, reboot, installed writer activation, D04 or production enrollment occurs.

### Terminal-size evidence

For the optional dashboard exercise, the controller opens **three separate** native
SSH PTYs (80×24, 120×36 and the original 142×44). Each must display its own
Textual-reported terminal size, Host, GF3, Guard and the backup view, plus two
distinct fresh workload observations. Six increasing timestamps, not terminal
buffers, are retained. The receipt is explicitly not management or deploy admission.
The local `test_single_host_v1_viewports.py` stdio-OpenSSH test uses fixture
observations only; it is not the hosted Ubuntu/GF3 run.

The marked guest additionally invokes only the unmodified stock control's read-only
`status` from the exact selected Git tree. Its specific disposable-identity refusal
must precede enrollment. Both an unexpected success and an unrelated refusal fail
the test. This negative is not an ownership-transfer, rollback or deploy approval.

`lab-existing-v1-data-basis.json` contains only sanitized counts and hashes from
the active synthetic SQLite and all media on that same KVM. It cannot certify that
a managed backup was created, restored or sent offsite. The independent
`managed_backup_witness.witness` can verify a completed point only when supplied
a separately observed review, actual terminal ledger row, unchanged source window
and the correct local disk identities. Its optional component suite uses physical
SQLite/WAL, GF3 fixtures and the real Backup capture engine; workload/commissioning
in that suite remain fixtures. The existing passive authority can never run it as a
replacement for an admitted v2 writer.
