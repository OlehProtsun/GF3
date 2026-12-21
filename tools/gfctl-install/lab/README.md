# Isolated v1/v2 coexistence acceptance (R4)

**Never run on production, on an arbitrary SSH host, in Docker in place of a VM, or through a user's SSH config.** This fixture is additive test tooling, not a server installer or an authorization to deploy. It deliberately tests a nonempty v1 analogue and the **software-only** v2 profile. Reading last-witness metrics does not qualify as live monitoring. The installed writer, offsite disaster recovery and physical-site independence are different lanes.

Requirements: dedicated unprivileged Linux QEMU controller and clean Ubuntu 26.04 amd64 KVM guest, Git checkout with full history, Docker 29.1.3 and Compose in the guest, independently verified pre-existing R3 OCI and fresh EF90 synthetic seed on read-only medium #1. The controller must have a serial console, pinned test SSH host key and QMP channel; the VM must have one restricted local-only NIC and no shared folders/default routes. Never use application or production credentials. Generation of wheels/OCI is online only outside the guest; the guest remains offline.

1. Prepare separate read-only medium #2. Preparation obtains nine locked PyPI wheels and the exact Docker Official Nginx manifest (or use `--wheels` and `--nginx-oci` with pre-verified inputs). From the repository root, with `V1WORK` an empty private directory:
   ```sh
   umask 077
   python3 -B tools/gfctl-install/lab/prepare_fixture.py --work "$V1WORK" --iso "$V1WORK/v1-fixture.iso" --candidate "$EXACT_OPERATOR_COMMIT"
   ```
   The controller must compare the produced ISO checksum and expose it read-only at `/run/gfctl-v1-fixture` (label `GF3_R4_V1`) after *both* boots. The other existing medium is mounted at `/run/gf3-evening-media`. Never upload `v1-control` wholesale: three short-lived private test signing keys stay on the controller. No secret goes on medium #2, in this repository or into published evidence.

2. With the new, empty, **named synthetic** VM booted, use the fixed-port loopback-only SSH endpoint whose newly generated public host key was witnessed out of band. The proof JSON comes from the QEMU controller; the runner verifies live QMP UUID, KVM, input devices, restricted network and actual boot identity. Use the same `V1WORK` and keys on both phases:
   ```sh
   python3 -B tools/gfctl-install/lab/side_by_side.py --phase before --work "$V1WORK" \
     --host-proof "$RUN/host-proof.json" --port "$PORT" --user gfctl-lab \
     --identity "$LAB_IDENTITY" --known-hosts "$PINNED_HOSTS"
   ```
   Do not start the second phase unless the first has succeeded: it creates a real v1 analogue (Git checkout, original menu/helpers/Guard, pinned GF3+Nginx, actual private HTTPS on the original Nginx template) and verifies a local SQLite online backup, a separate-volume restore, a real authenticated GF3 request and referenced GIF. It places the prior signed operator, then the candidate, and runs its real CLI and Textual interface through a PTY. Every software action has a fresh expiring, host/machine/boot/package-specific approval.

3. The independently bound hypervisor controller performs **one real full guest OS reboot**. It must re-witness the guest host key/machine/changed boot ID, refresh its proof JSON, and independently measure application HTTPS outage/recovery from the runner. OpenSSH forwards only to the independently enrolled private Nginx endpoint `172.29.76.3:443` through the pinned lab guest; use strict TLS and SNI `gf3-v1-lab.invalid`. The two containers are on one internal-only bridge, with no default route and **no published port**. This substantiates isolated HTTPS, not external firewall/public routing. Do **not** manually start GF3, Nginx, the Guard, Docker or gfctl after the reboot, or accelerate the original 5-minute timer. Run the same command with `--phase after`. It waits for the real, uniquely identified non-skipped Guard completion in the *new* boot journal, checks actual GF3/TLS/linked GIF and the same v2 operator, exercises a signed tool-only rollback, then explicit uninstall (active v2 command disappears; v1, data and immutable software receipts remain).

Only after both phases pass should the two small controller receipts `v1-control/before-reboot.json` and `v1-control/after-reboot.json` be reported, alongside the independently captured hypervisor/HTTPS result. A prepared tree, passing package test, timeout, skipped step, or a previous guest boot identity is **not** a native installation/reboot result.
