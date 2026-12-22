"""Installed disposable backup adapter. There is deliberately no synthetic fixture fallback."""
from __future__ import annotations
import os
from pathlib import Path
import re
from gfctl.adapters.installed_volume import require, resolve_volume
from gfctl.adapters.offsite_lab import OffsiteLab
from gfctl.core import backup
from gfctl.adapters import backup_catalog
from gfctl.core.backup_fs import digest_file, mkdir, private
from gfctl.adapters import installed_identity
from gfctl.core.lab import Blocked, atomic_json, read_private


def valid_id(value):
    return isinstance(value, str) and re.fullmatch(r"gf-[a-f0-9]{32}", value) is not None


def directory(parent, name):
    child = parent / name
    return private(child, True) if os.path.lexists(child) else mkdir(parent, name)


class InstalledBackup:
    supported = {"backup": "capture-identified-gf3", "restore": "materialize-new-private-volume"}

    def __init__(self, root, *, action="backup", backup_id=None):
        self.root, self.action, self.backup_id = Path(root), action, backup_id
        if backup_id is not None and not valid_id(backup_id):
            raise Blocked("invalid backup ID")
        self.work = self.root / "work"
        self.path = self.work / "installed-backups.json"
        self.vault = self.work / "installed-vault"
        self.restores = self.work / "installed-restores"

    def _index(self):
        marker = installed_identity.identity(self.root)
        if not os.path.lexists(self.path):
            return {"format": 1, "host_id": marker["host_id"], "instance": marker["instance"],
                    "generation": 0, "last_operation": None, "copies": {}, "sources": {}}
        value = read_private(self.path)
        require(type(value.get("format")) is int and value["format"] in (1,2)
                and value.get("instance") == marker["instance"] and value.get("host_id") == marker["host_id"]
                and isinstance(value.get("copies"), dict) and isinstance(value.get("sources"), dict)
                and value["copies"].keys() == value["sources"].keys(), "foreign or incomplete installed backup ledger")
        backup_catalog.header(value)
        return value

    def _copy(self, index, key):
        require(valid_id(key), "unknown backup from this enrolled GF3 lab")
        try:pin,identity=backup_catalog.entry(self.work,index,key)
        except (ValueError,OSError) as exc:raise Blocked("unknown or damaged backup from this enrolled GF3 lab") from exc
        d = backup.verify(self.vault / key, expected_digest=pin)
        require(d["backup_id"] == key and identity["host_id"] == index["host_id"] and
                identity["instance"] == index["instance"] and identity["release"] == d["compatibility"]["release"]
                and identity["image_digest"] == d["compatibility"]["image_digest"],
                "source or version does not match the retained installed backup")
        return d, pin

    def available(self, action):
        require(action in self.supported, "unknown installed backup capability")
        if action == "backup":
            resolve_volume(self.root)
        else:
            require(bool(self._index()["copies"]), "no sealed installed copies to restore")
        return True

    def observe(self):
        i = self._index()
        state = {"generation": i["generation"], "last_operation": i["last_operation"]}
        if self.action == "backup":
            state["live_source"] = resolve_volume(self.root).identity
        elif self.action == "restore":
            _, state["manifest"] = self._copy(i, self.backup_id)
        return state

    def target(self, action, marker):
        require(action == self.action and action in self.supported, "unknown installed backup command")
        t = {"host_id": marker["host_id"], "instance": marker["instance"], "component": "installed-gf3",
             "state": self.supported[action]}
        if action == "backup":
            t["source_identity"] = resolve_volume(self.root).identity
        else:
            _, pin = self._copy(self._index(), self.backup_id)
            t.update(backup_id=self.backup_id, manifest=pin, destination="fresh private volume; no switch or writers")
        return t

    def execute(self, action, op, target):
        require(action == self.action and action in self.supported and isinstance(op, str)
                and re.fullmatch(r"[a-f0-9]{32}", op), "invalid installed backup operation")
        i = self._index()
        require(target == self.target(action, installed_identity.identity(self.root)), "installed target changed")
        if action == "backup":
            backup_catalog.reserve(i)  # safe-stop prior to capture if the qualified horizon is reached
            volume = resolve_volume(self.root)
            require(volume.identity == target["source_identity"], "selected workload changed")
            def guard():
                return resolve_volume(self.root) == volume
            vault = directory(self.work, self.vault.name)
            bundle = backup.capture(vault, volume.path / backup.DB, release=volume.identity["release"],
                                    image_digest=volume.identity["image_digest"], kind="full-dr", source_guard=guard)
            pin = backup.manifest_digest(bundle)
            captured_at = backup.verify(bundle, pin)["captured_at"]
            i["copies"][bundle.name], i["sources"][bundle.name] = pin, volume.identity
            # Published in the same atomic journal ledger commit; restores and read-only views never advance it.
            i['latest_capture']={'id':bundle.name,'manifest_sha256':pin,'captured_at':captured_at}
            evidence = {"backup": bundle.name, "captured_at": captured_at, "manifest_digest": pin, "stage": "CREATED",
                        "source": "attested live GF3 volume; SQLite online snapshot and complete stable communication media", "full_media": True,
                        "restore_tested": False, "offsite": False}
        else:
            doc, pin = self._copy(i, self.backup_id)
            require(pin == target["manifest"], "installed backup identity changed")
            parent = directory(self.work, self.restores.name)
            restored = backup.materialize(self.vault / self.backup_id, parent, "restore-"+op, expected_digest=pin)
            require(all(digest_file(restored / f["name"]) == (f["size"], f["sha256"]) for f in doc["files"]),
                    "restored DB or attachment differs")
            evidence = {"backup": self.backup_id, "manifest_digest": pin, "private_volume": restored.name,
                        "source": "local new volume: file hashes, SQLite integrity, FK and EF checked",
                        "application_started": False, "restore_tested": False,
                        "note": "Materialization alone is not GF3 health or offsite restore evidence."}
        i.update(generation=i["generation"]+1, last_operation=op, last_target=target, last_evidence=evidence)
        if action=='backup':backup_catalog.compact(self.work,i)
        atomic_json(self.path, i)
        return evidence

    def reconcile(self, op, target):
        i = self._index()
        if i["last_operation"] != op or i.get("last_target") != target:
            return False
        e = i["last_evidence"]
        doc, pin = self._copy(i, e["backup"])
        if pin != e["manifest_digest"]:
            return False
        if "private_volume" in e:
            if e["private_volume"] != "restore-"+op: return False
            restored = private(self.restores / e["private_volume"], True)
            return all(digest_file(private(restored / f["name"])) == (f["size"], f["sha256"]) for f in doc["files"])
        return True

    def list_copies(self,page=0):
        return backup_catalog.page(self.work,self._index(),page)

    def verify_copy(self, backup_id):
        d, pin = self._copy(self._index(), backup_id)
        return {"backup": backup_id, "verified_manifest": pin, "files": len(d["files"]),
                "restore_tested": False, "source": "sealed installed GF3 lab backup; no app smoke"}


class InstalledTransfer(OffsiteLab):
    """Only independent, enrolled storage: no same-disk or synthetic fallback."""
    def __init__(self, root, *, backup_id=None):
        super().__init__(root, backup_id=backup_id)
        self._data = InstalledBackup(root, action="backup-list", backup_id=backup_id)
        self.index, self.vault = self._data.path, self._data.vault
        self.home = self.work / "installed-restic"
        self.receipt = self.work / "installed-transfer.json"

    def profile(self):
        from gfctl.adapters.independent_restic import installed_binary
        return installed_binary()

    def available(self, action):
        from gfctl.adapters.independent_restic import enrollment
        require(action == "offsite-upload", "unknown independent storage capability")
        self.profile()
        enrollment(self.root)
        require(bool(self._data._index()["copies"]), "no enrolled captured source")
        return True

    def observe(self):
        from gfctl.adapters.independent_restic import enrollment
        _, pin = self.profile()  # platform-capability failure precedes any repository access
        peer = enrollment(self.root)
        _, manifest = self._data._copy(self._data._index(), self.backup_id)
        return {"source_manifest": manifest, "restic": pin, "repository": peer["repository_id"],
                "storage_vm_uuid": peer["storage_vm_uuid"], "storage_disk_uuid": peer["storage_disk_uuid"],
                "run_id": peer["run_id"], "last_transfer": read_private(self.receipt) if self.receipt.is_file() else None}

    def target(self, action, marker):
        s = self.observe()
        return {"host_id": marker["host_id"], "instance": marker["instance"], "component": "append-only-lab-storage",
                "state": "sealed-transfer", "backup_id": self.backup_id, "manifest": s["source_manifest"],
                **{k:s[k] for k in ("restic", "repository", "storage_vm_uuid", "storage_disk_uuid", "run_id")}}

    def _repo(self, target):
        from gfctl.adapters.independent_restic import IndependentRepository, enrollment
        peer = enrollment(self.root)
        require(peer["repository_id"] == target["repository"] and
                all(peer[k] == target[k] for k in ("storage_vm_uuid", "storage_disk_uuid", "run_id")),
                "independent storage or authority changed")
        binary, pin = self.profile()
        require(pin == target["restic"], "Restic identity changed")
        return IndependentRepository(self.root, directory(self.work, self.home.name), binary, pin, peer)

    def execute(self, action, op, target):
        from gfctl.adapters.restic_local import PendingQueue
        require(action == "offsite-upload" and target == self.target(action, installed_identity.identity(self.root)),
                "independent upload authority changed")
        repo = self._repo(target)
        q = PendingQueue(directory(self.work, "installed-pending-offsite"))
        q.add(self.backup_id, target["manifest"])  # Interrupted/unavailable transfer remains visible, never auto-replayed.
        uploaded = repo.uploader().upload(self.vault / self.backup_id)
        verified = repo.verifier().check(uploaded["snapshot"])
        require(verified["backup_id"] == self.backup_id and verified["manifest"] == target["manifest"]
                and verified["stage"] == "VERIFIED", "independent storage verification mismatch")
        e = {"backup": self.backup_id, "snapshot": verified["snapshot"], "verification": "VERIFIED",
             "manifest": verified["manifest"], "captured_at": verified["captured_at"], "restore_tested": False,
             "full_media": self._data._copy(self._data._index(), self.backup_id)[0]["backup_type"] in ("full-dr", "pre-release"),
             "external_offsite": False, "independent_lab_disk": True, "source": "separate enrolled disposable lab VM/disk"}
        atomic_json(self.receipt, {"operation": op, "target": target, "evidence": e})
        q.acknowledge(uploaded)
        return e

    def reconcile(self, op, target):
        if not self.receipt.is_file(): return False
        d = read_private(self.receipt)
        if d["operation"] != op or d["target"] != target: return False
        verified = self._repo(target).verifier().check(d["evidence"]["snapshot"])
        if verified["manifest"] != target["manifest"] or verified["backup_id"] != self.backup_id: return False
        # Reconciliation is a readback. A crash before local queue acknowledgment
        # can retain a pending item, never justify a blind re-upload or false success.
        return True

    def status(self):
        from gfctl.adapters.independent_restic import read_ticket
        try:
            selected = [read_ticket(self.root)["backup_id"]]
        except (Blocked, OSError, ValueError):
            selected = []
        if not self.receipt.is_file():
            return {"source": "no installed lab upload verification", "stage": "unknown", "last_transfer": None,
                    "selected_backup_ids": selected}
        data = read_private(self.receipt)
        return {"source": "historical independent lab readback; not current availability or a restore drill",
                "stage": "VERIFIED", "last_transfer": data["evidence"], "external_offsite": False, "selected_backup_ids": selected}


class IndependentRecovery(InstalledTransfer):
    """Controller-selected recovery on a fresh enrolled B; never uses A's local files/ledger."""
    supported={"offsite-verify":"verify-selected-independent-snapshot", "offsite-restore":"restore-selected-to-fresh-volume"}

    def __init__(self, root, *, action, backup_id=None):
        super().__init__(root,backup_id=backup_id)
        self.action=action
        self.receipt=self.work/"installed-independent-recovery.json"

    def available(self, action):
        from gfctl.adapters.independent_restic import read_ticket
        require(action in self.supported, "unknown independent recovery capability")
        self.profile(); read_ticket(self.root)
        return True

    def selected(self):
        from gfctl.adapters.independent_restic import read_ticket
        point=read_ticket(self.root)
        require(valid_id(self.backup_id) and self.backup_id==point["backup_id"],
                "exact independently selected recovery ID required")
        return point

    def materializing(self):
        return self.action=="offsite-restore"

    def output_name(self,op):
        return "independent-"+op

    def observe(self):
        _,pin=self.profile()
        selected=self.selected()
        return {"restic":pin,"selected":selected,"last_operation":
                read_private(self.receipt)["operation"] if self.receipt.exists() else None}

    def target(self,action,marker):
        require(action==self.action and action in self.supported,"unknown independent recovery operation")
        s=self.observe(); selected=s["selected"]
        return {"host_id":marker["host_id"],"instance":marker["instance"],"component":"independent-storage-recovery",
                "state":self.supported[action],"restic":s["restic"],"repository":selected["repository_id"],
                "backup_id":selected["backup_id"],"manifest":selected["manifest"],"selection":selected,
                **{k:selected[k] for k in ("storage_vm_uuid","storage_disk_uuid","run_id")}}

    def execute(self,action,op,target):
        import shutil
        from datetime import datetime, timezone
        from gfctl.adapters.restic_local import rpo_seconds
        require(isinstance(op,str) and re.fullmatch(r"[a-f0-9]{32}",op) and
                target==self.target(action,installed_identity.identity(self.root)),"independent restore authority changed")
        repo=self._repo(target); selection=target["selection"]
        d=repo.check_selected(selection)
        now=datetime.now(timezone.utc)
        e={"backup":selection["backup_id"],"snapshot":selection["snapshot"],"manifest":selection["manifest"],"stage":"VERIFIED","full_media":d["backup_type"] in ("full-dr","pre-release"),
           "captured_at":d["captured_at"],"available_as_of":now.isoformat(),
           "capture_age_s":rpo_seconds([dict(d,stage="VERIFIED",complete=True,available=True)],now),
           "source":"check --read-data, exact manifest and inventory from separate enrolled lab storage",
           "independent_lab_disk":True,"external_offsite":False,"restore_tested":False,"application_started":False}
        if self.materializing():
            count=sum(f["size"] for f in d["files"])
            available=shutil.disk_usage(self.work).free
            require(available > 2*count+max(64<<20,count//5), "insufficient private restore and verification headroom")
            require(self.selected()==selection,"storage recovery selection was withdrawn or changed")
            raw=mkdir(repo.lab/"restores","drill-"+op)
            repo._exec(["restore",selection["snapshot"],"--target",str(raw),"--verify"])
            backup.verify(raw,selection["manifest"])
            parent=directory(self.work,"installed-restores")
            require(self.selected()==selection,"storage recovery selection changed during restore")
            output=backup.materialize(raw,parent,self.output_name(op),expected_digest=selection["manifest"])
            e.update(private_volume=output.name,bytes=count,files=len(d["files"]),
                     source="independent snapshot restored to fresh private volume; source host and local ledger not required",
                     note="Data-only evidence. An actual separate GF3 app smoke is still required for RESTORE_TESTED.")
        require(self.selected()==selection,"storage recovery selection changed before attestation")
        atomic_json(self.receipt,{"operation":op,"target":target,"evidence":e})
        return e

    def reconcile(self,op,target):
        if not self.receipt.is_file(): return False
        r=read_private(self.receipt)
        if r["operation"]!=op or r["target"]!=target: return False
        e=r["evidence"]
        if e["snapshot"]!=target["selection"]["snapshot"] or e["manifest"]!=target["manifest"]: return False
        if not self.materializing():
            return self._repo(target).check_selected(target["selection"])["backup_id"]==target["backup_id"]
        if e.get("private_volume")!=self.output_name(op): return False
        raw=self.home/"restores"/("drill-"+op)
        d=backup.verify(raw,target["manifest"])
        volume=private(self.work/"installed-restores"/e["private_volume"],True)
        return all(digest_file(private(volume/f["name"]))==(f["size"],f["sha256"]) for f in d["files"])



def installed_backend(root, action, *, backup_id=None):
    if action in ("backup", "restore", "backup-list", "backup-verify"):
        return InstalledBackup(root, action=action, backup_id=backup_id)
    if action in ("offsite-restore", "offsite-verify"):
        return IndependentRecovery(root,action=action,backup_id=backup_id)
    if action in ("offsite-upload", "offsite-status"):
        return InstalledTransfer(root, backup_id=backup_id)
    raise Blocked("no verified installed backup adapter for that action")
