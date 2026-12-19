"""Run *inside* the separately attested disposable Linux VM after bootstrap, never on a workstation.

Use a 0711 parent so denial is genuinely at the vault/work copy, not an inaccessible enclosing /tmp.
All objects are freshly allocated; no production DB/system ACL inspection or network access.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import stat
import sys
import tempfile


def must(ok, message):
    if not ok:
        raise RuntimeError(message)


def as_uid(identity, fn):
    pid = os.fork()
    if pid == 0:
        try:
            os.setgroups([])
            os.setgid(identity.pw_gid)
            os.setuid(identity.pw_uid)
            fn()
        except BaseException as e:
            os.write(2, (type(e).__name__ + ": " + str(e) + "\n").encode())
            os._exit(1)
        os._exit(0)
    _, status = os.waitpid(pid, 0)
    must(os.waitstatus_to_exitcode(status) == 0, "test principal failed")


def expect_denied(fn):
    try:
        fn()
    except PermissionError:
        return
    raise RuntimeError("unapproved principal could access private backup")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True, choices=["lab-a", "lab-b"])
    parser.add_argument("--run", required=True)
    parser.add_argument("--vm-uuid", required=True)
    a = parser.parse_args()
    must(sys.platform.startswith("linux") and os.geteuid() == 0, "verified disposable Linux guest root required")
    import pwd
    import re
    must(re.fullmatch("[0-9a-f]{32}",a.run) and re.fullmatch("[a-f0-9-]{36}",a.vm_uuid), "invalid receipt ID")
    p = Path("/etc/gfctl-disposable.json")
    st = p.lstat()
    must(stat.S_ISREG(st.st_mode) and not p.is_symlink() and st.st_uid == 0 and
         not stat.S_IMODE(st.st_mode) & 0o022, "foreign marker")
    receipt = json.loads(p.read_bytes())
    must(receipt["kind"] == "gfctl-disposable-vm" and receipt["host"] == a.host and receipt["run"] == a.run and
         receipt["uuid"] == a.vm_uuid and receipt["block_external_egress"] is True and
         receipt["independent_console"] is True and receipt["delivery_sinks"] == "loopback-only", "unproved VM")
    must(Path("/sys/class/dmi/id/product_uuid").read_text().strip().lower() == a.vm_uuid, "wrong VM")
    roles = [pwd.getpwnam(x) for x in ("gfctl-lab-backup","gfctl-lab-restore","nobody")]
    must(len({p.pw_uid for p in roles}) == 3 and all(p.pw_uid != 0 for p in roles), "non-overlapping unprivileged UIDs required")
    backup_user, restore_user, outsider = roles
    from gfctl.core.backup import DB, capture, manifest_digest, verify
    from gfctl.core.backup_fs import copy_private, mkdir
    from gfctl.core.dr_lab import fixture, RELEASE, IMAGE
    with tempfile.TemporaryDirectory(prefix="gfctl-disposable-uid-proof-") as work:
        root = Path(work)
        root.chmod(0o711)
        vault, source, copy = (root / s for s in ("vault","source","restore"))
        for d, who in [(vault, backup_user),(source, backup_user),(copy, restore_user)]:
            d.mkdir(mode=0o700)
            os.chown(d, who.pw_uid, who.pw_gid)
        def create_as_owner():
            os.umask(0)  # Worst-case umask; primitive specifies 0600/0700 at creation.
            with fixture(source):
                b = capture(vault, source/DB, release=RELEASE, image_digest=IMAGE)
                verify(b, manifest_digest(b))
        as_uid(backup_user, create_as_owner)
        packs = list(vault.iterdir())
        must(len(packs)==1, "unexpected artifact set")
        b = packs[0]
        must(stat.S_IMODE(b.stat().st_mode)==0o700, "vault not private")
        must(all(stat.S_IMODE(x.stat().st_mode)==0o600 for x in b.rglob("*") if x.is_file()), "file not private")
        for principal in (restore_user, outsider):
            as_uid(principal, lambda: expect_denied(lambda: (b/DB).read_bytes()))
        # Minimal handoff: do not add ACLs/read access to historical or unrelated originals.
        # Root broker copies *just one selected sealed point* into a fresh private destination.
        dest = copy/"selected"
        dest.mkdir(mode=0o700)
        for f in b.rglob("*"):
            target = dest/f.relative_to(b)
            if f.is_dir():
                target.mkdir(mode=0o700)
            else:
                with f.open("rb") as src:
                    fd = os.open(target, os.O_CREAT|os.O_EXCL|os.O_WRONLY, 0o600)
                    with os.fdopen(fd,"wb") as out:
                        while chunk := src.read(65536):
                            out.write(chunk)
                        out.flush()
                        os.fsync(out.fileno())
        for f in [*dest.rglob("*"),dest]:
            os.chown(f, restore_user.pw_uid, restore_user.pw_gid)
        import hashlib
        pin = hashlib.sha256((b/"manifest.json").read_bytes()).hexdigest()
        def restore_as_principal():
            from gfctl.core.backup import materialize
            from gfctl.core.dr_lab import synthetic_smoke
            # Keep destination outside the selected source package for atomic materialization.
            volume_root = mkdir(copy,"volumes")
            restored = materialize(dest, volume_root, "data", expected_digest=pin)
            must(synthetic_smoke(restored), "authorized copy cannot restore")
        as_uid(restore_user, restore_as_principal)
        as_uid(outsider, lambda: expect_denied(lambda: (dest/DB).read_bytes()))
    print("PASS: synthetic regular backup/restore; owner, dedicated restore UID and unrelated UID segregated")


if __name__ == "__main__":
    main()
