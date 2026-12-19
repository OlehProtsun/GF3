"""Offline-only sealed transfer. No arbitrary binary, repository, credential or URI in a client request."""
import os
import stat
import re
from pathlib import Path
from gfctl.core import backup
from gfctl.adapters.restic_pins import platform_pin
from gfctl.adapters.restic_local import LocalRepository
from gfctl.core.lab import Blocked, Recovery, atomic_json, private_path, read_private


class OffsiteLab:
    supported={"offsite-upload":"sealed-transfer"}

    def __init__(self,root,*,backup_id=None):
        self.root=Path(root)
        self.backup_id=backup_id
        self.work=self.root/"work"
        self.packages=self.root/"packages"
        self.index=self.work/"operation-evidence.json"
        self.vault=self.work/"vault"
        self.home=self.work/"independent-offsite"
        self.receipt=self.work/"last-sealed-transfer.json"

    def profile(self):
        _, expected, leaf = platform_pin()  # Fail before touching any package, repository or executable.
        pin=self.packages/"reviewed-restic.json"
        if not pin.is_file():
            raise Blocked("no independently pinned Restic for the local laboratory; external storage is not configured")
        data=read_private(pin)
        if (set(data)!={"origin","sha256","review_id"} or data["origin"]!="reviewed-restic-lab"
            or not re.fullmatch(r"[a-f0-9]{64}",str(data["sha256"])) or not data["review_id"]):
            raise Blocked("unknown local Restic provenance")
        # Qualification of more platforms is additive and independent of application deployment.
        # A caller cannot turn a self-authored pin into executable authority.
        if data["sha256"] != expected:
            raise Blocked("local Restic review does not match the fixed platform pin")
        binary=self.packages/leaf
        if os.name == "posix":
            private_path(self.packages, directory=True)
            st = binary.lstat()
            if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1
                or st.st_uid not in (0, os.geteuid()) or st.st_mode & 0o6022
                or not os.access(binary, os.X_OK)):
                raise Blocked("untrusted or non-executable local Restic")
        from gfctl.core.backup_fs import digest_file
        if digest_file(binary)[1]!=data["sha256"]:
            raise Blocked("local Restic bytes differ from independent pin")
        return binary,data["sha256"]

    def observe(self):
        _,pin=self.profile()
        if not self.backup_id or not re.fullmatch(r"gf-[a-f0-9]{32}",self.backup_id):
            raise Blocked("an exact prior laboratory --backup-id is required")
        d=read_private(self.index)
        expected=d.get("copies",{}).get(self.backup_id)
        if not expected or backup.manifest_digest(self.vault/self.backup_id)!=expected:
            raise Blocked("retained sealed local manifest unavailable or changed")
        # No network or SQL scan here; upload revalidates the full source through the DR adapter.
        return {"source_manifest":expected,"restic":pin,"repository":"independent local storage in this lab",
                "last_transfer":read_private(self.receipt) if self.receipt.is_file() else None}

    def target(self,action,marker):
        s=self.observe()
        return {"host_id":marker["host_id"],"instance":marker["instance"],"component":"local-offsite-fixture",
                "state":"sealed-transfer","backup_id":self.backup_id,"manifest":s["source_manifest"],"restic":s["restic"]}

    def execute(self,action,op,target):
        binary,pin=self.profile()
        bundle=self.vault/target["backup_id"]
        backup.verify(bundle,expected_digest=target["manifest"])
        if not self.home.exists():
            self.home.mkdir(mode=0o700)
            r=LocalRepository.initialize(self.home,binary,pin)
        else:
            r=LocalRepository(self.home,binary,pin)
        uploaded=r.uploader().upload(bundle)
        checked=r.verifier().check(uploaded["snapshot"])
        if checked["manifest"]!=target["manifest"] or checked["stage"]!="VERIFIED":
            raise Recovery("independent local repository evidence mismatch")
        evidence={"source":"pinned Restic, separate filesystem repository inside the lab","backup":self.backup_id,
                  "snapshot":checked["snapshot"],"verification":"VERIFIED","restore_tested":False}
        atomic_json(self.receipt,{"operation":op,"target":target,"evidence":evidence})
        return evidence

    def reconcile(self,op,target):
        if not self.receipt.is_file():
            return False
        d=read_private(self.receipt)
        if d["operation"]!=op or d["target"]!=target:return False
        binary,pin=self.profile()
        verified=LocalRepository(self.home,binary,pin).verifier().check(d["evidence"]["snapshot"])
        return verified["manifest"]==target["manifest"]

    def status(self):
        if not self.receipt.is_file():return {"source":"local fixture only","stage":"unknown","last_transfer":None}
        return {"source":"last durable local verification, not a new scan","stage":"VERIFIED","last_transfer":read_private(self.receipt)["evidence"]}
