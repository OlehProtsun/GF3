"""Same-host compatibility regressions, entirely synthetic; no production probes."""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from gfctl.adapters import existing_backup as e
from gfctl.core import backup
from gfctl.core.backup_fs import BackupError, digest_file, mkdir, private
from gfctl.core.dr_lab import DB, GIF, HISTORY, IMAGE, KEY, MEDIA, RELEASE, fixture, synthetic_smoke


SNAP="SQLite-auto-20261221-130752705-"+"a"*32
OP="1"*32
SAVEPOINT=b"unchanged-existing-v1-data"


def _entry(f):
    n,h=digest_file(f)
    return {"name":f.name,"size":n,"sha256":h}


def _manifest(root):
    d={"version":1,"database":_entry(root/DB),"media":[_entry(file) for file in sorted((root/MEDIA).iterdir())],
       "mode":"referenced","createdAtUtc":"2026-03-20T13:07:52.7053247Z"}
    p=root/backup.LEGACY
    p.write_text(json.dumps(d,separators=(",",":")),encoding="ascii")
    return hashlib.sha256(p.read_bytes()).hexdigest()


class Existing(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory(prefix="gfctl-existing-backup-fixture-")
        self.addCleanup(t.cleanup)
        self.root=Path(t.name).resolve()
        if os.name=="posix":self.root.chmod(0o700)
        self.source,self.vault,self.seed=(mkdir(self.root,n) for n in ("appvol","vault","fixture-capture"))
        self.shelf=mkdir(self.source,"backups")
        self.live=self.enterContext(fixture(self.source))
        self.raw_source=self.source/DB
        point=backup.capture(self.seed,self.raw_source,release=RELEASE,image_digest=IMAGE)
        self.snap=self.shelf/SNAP
        self.snap.mkdir(mode=0o700)
        shutil.copyfile(point/DB,self.snap/DB)
        (self.snap/MEDIA).mkdir(mode=0o700)
        shutil.copyfile(point/MEDIA/(KEY+".gif"),self.snap/MEDIA/(KEY+".gif"))
        self.pin=_manifest(self.snap)
        self.binding=e.BoundBackupSpace("synthetic-lab","same-host-backup-lab","f"*64,
                                        self.source,e._identity(self.source),self.source.stat().st_uid,
                                        self.vault,e._identity(self.vault))
        self.guard=lambda:self.binding
        self.a=e.ExistingBackup(self.guard)
        self.existing_v1=self.source/"established-v1-timer.fixture"
        self.existing_v1.write_bytes(SAVEPOINT)

    def verify(self,op=OP):
        return self.a.review(SNAP,self.pin,operation_id=op)

    def apply(self,op=OP):
        d=self.verify(op)
        return self.a.materialize(SNAP,self.pin,operation_id=op,review_sha256=d["review_sha256"])

    def test_exact_v1_review_and_persistent_no_writer_copy(self):
        source_before={p.relative_to(self.snap).as_posix():digest_file(p) for p in self.snap.rglob("*") if p.is_file()}
        d=self.verify()
        self.assertEqual(d["plan"]["data"]["ef_count"],len(HISTORY))
        self.assertEqual(d["plan"]["data"]["media_count"],1)
        self.assertEqual(d["plan"]["data"]["manifest_sha256"],self.pin)
        self.assertEqual(list(self.vault.iterdir()),[]) # review writes nothing
        result=self.apply()
        self.assertEqual(result["state"],"materialized-local-data")
        self.assertFalse(any(result[k] for k in ("application_started","actual_rollback","offsite_restore_verified",
                                                 "release_compatibility_verified")))
        target=self.vault/result["private_volume"]
        self.assertTrue(synthetic_smoke(target))
        self.assertEqual({p.relative_to(target).as_posix():digest_file(p) for p in target.rglob("*") if p.is_file()},source_before)
        self.assertEqual({p.relative_to(self.snap).as_posix():digest_file(p) for p in self.snap.rglob("*") if p.is_file()},source_before)
        self.assertEqual(self.existing_v1.read_bytes(),SAVEPOINT)
        self.assertFalse(any(self.snap.glob("SQLite.db-*")))
        self.assertFalse(os.path.samefile(target/DB,self.snap/DB))
        self.assertEqual(self.a.offsite_status()["availability"],"unavailable")
        self.assertFalse(self.a.offsite_status()["write_authorized"])

    def test_metadata_list_does_not_open_payload(self):
        with patch.object(e,"_inspect_sealed",side_effect=AssertionError("not a database read")), \
             patch.object(e,"_digest_member",side_effect=AssertionError("not a payload hash")):
            out=self.a.candidates()
        self.assertEqual(out["state"],"present")
        self.assertEqual(out["snapshots"][0]["snapshot_id"],SNAP)
        self.assertFalse(out["snapshots"][0]["verified"])
        self.assertEqual(out["snapshots"][0]["manifest_sha256"],self.pin)
        self.assertEqual(list(self.vault.iterdir()),[])

    def test_review_approval_cannot_replay_under_a_new_operation_id(self):
        a,b=self.verify(OP),self.verify("2"*32)
        self.assertNotEqual(a["review_sha256"],b["review_sha256"])
        with self.assertRaisesRegex(BackupError,"review changed"):
            self.a.materialize(SNAP,self.pin,operation_id="2"*32,review_sha256=a["review_sha256"])
        self.assertFalse(any(self.vault.glob("restore-*")))
        self.assertEqual(self.apply()["review_sha256"],a["review_sha256"])

    def test_before_publication_retry_resumes_exact_claim_not_partial_bytes(self):
        good=self.verify()
        orig=e._copy_member
        def fail(src,dst,*w):
            if src.name==DB:
                dst.write_bytes(b"partial-copy")
                raise OSError("test interrupted materialization")
            return orig(src,dst,*w)
        with patch.object(e,"_copy_member",side_effect=fail),self.assertRaises(OSError):
            self.a.materialize(SNAP,self.pin,operation_id=OP,review_sha256=good["review_sha256"])
        a=e.ExistingBackup(self.guard)
        self.assertEqual(a.reconcile(OP,good["review_sha256"])["state"],"pending")
        self.assertEqual(len(list(self.vault.glob("incomplete-*"))),1)
        got=a.materialize(SNAP,self.pin,operation_id=OP,review_sha256=good["review_sha256"])
        self.assertEqual(got["state"],"materialized-local-data")
        self.assertEqual(len(list(self.vault.glob("incomplete-*"))),1) # no auto-removal of prior evidence
        self.assertEqual(a.reconcile(OP,good["review_sha256"]),got)

    def test_disconnect_after_publication_reconciles_without_replay(self):
        good=self.verify()
        def lost(stage,dest):
            e_publish(stage,dest)
            raise OSError("synthetic disconnect after atomic publish")
        e_publish=e.publish
        with patch.object(e,"publish",side_effect=lost), self.assertRaises(OSError):
            self.a.materialize(SNAP,self.pin,operation_id=OP,review_sha256=good["review_sha256"])
        a=e.ExistingBackup(self.guard)
        receipt=a.reconcile(OP,good["review_sha256"])
        with patch.object(e,"_copy_member",side_effect=AssertionError("must not recopy")):
            self.assertEqual(a.materialize(SNAP,self.pin,operation_id=OP,review_sha256=good["review_sha256"]),receipt)
        self.assertEqual(len(list(self.vault.glob("restore-*"))),1)

    def test_source_can_age_out_after_committed_copy(self):
        receipt=self.apply()
        rotated=self.source/"synthetic-rotated-tree"
        self.assertTrue(self.snap.is_relative_to(self.root) and rotated.is_relative_to(self.root))
        self.snap.rename(rotated)
        self.assertEqual(self.a.reconcile(OP,receipt["review_sha256"]),receipt)
        self.assertEqual(self.a.materialize(SNAP,self.pin,operation_id=OP,review_sha256=receipt["review_sha256"]),receipt)

    def test_no_overwrite_even_when_foreign_final_looks_valid(self):
        good=self.verify()
        existing=mkdir(self.vault,"restore-"+OP)
        (existing/"protected").write_bytes(SAVEPOINT)
        with self.assertRaisesRegex(BackupError,"unowned"):
            self.a.materialize(SNAP,self.pin,operation_id=OP,review_sha256=good["review_sha256"])
        self.assertEqual((existing/"protected").read_bytes(),SAVEPOINT)
        self.assertFalse(os.path.lexists(self.vault/"backup-copy-claims"))

    def test_wrong_hash_raw_live_name_wal_duplicate_manifest_and_extra_files_refused(self):
        with self.assertRaisesRegex(BackupError,"manifest changed"):
            self.a.review(SNAP,"d"*64)
        for name in (DB,"../../SQLite.db","/var/lib/gf/SQLite.db","..",".test-copy"):
            with self.subTest(name=name),self.assertRaises(BackupError):
                self.a.review(name,self.pin)
        p=self.snap/backup.LEGACY
        raw=p.read_bytes()
        duplicate=raw.replace(b'{',b'{"version":1,',1)
        p.write_bytes(duplicate)
        with self.assertRaisesRegex(BackupError,"duplicate"):
            self.a.review(SNAP,hashlib.sha256(duplicate).hexdigest())
        p.write_bytes(raw)
        for name in ("SQLite.db-wal","SQLite.db-shm","other.txt"):
            f=self.snap/name
            f.write_bytes(b"unexpected member")
            with self.subTest(name=name),self.assertRaises(BackupError):
                self.a.review(SNAP,self.pin)
            f.unlink()
        self.assertFalse(any(self.vault.glob("restore-*")))

    def test_legacy_db_only_and_corrupted_gif_never_qualify(self):
        p=self.snap/MEDIA/(KEY+".gif")
        p.write_bytes(b"x"*len(GIF))
        with self.assertRaisesRegex(BackupError,"checksum"):
            self.a.review(SNAP,self.pin)
        p.unlink()
        bad=_manifest(self.snap)
        with self.assertRaisesRegex(BackupError,"referenced"):
            self.a.review(SNAP,bad)

    def test_foreign_key_failure_with_matching_manifest_is_refused(self):
        db=self.snap/DB
        with closing(sqlite3.connect(db)) as c:
            c.execute("INSERT INTO extra VALUES(99,999)")
            c.commit()
        forged=_manifest(self.snap)
        with self.assertRaisesRegex(BackupError,"foreign key"):
            self.a.review(SNAP,forged)

    def test_valid_plan_blocks_changed_enrollment_and_concurrent_operation(self):
        d=self.verify()
        original=self.binding
        from dataclasses import replace
        self.binding=replace(original,machine_sha256="b"*64)
        with self.assertRaisesRegex(BackupError,"enrollment changed"):
            self.a.materialize(SNAP,self.pin,operation_id=OP,review_sha256=d["review_sha256"])
        self.binding=original
        with e._receipt_lock(self.vault),self.assertRaisesRegex(BackupError,"busy"):
            self.a.materialize(SNAP,self.pin,operation_id=OP,review_sha256=d["review_sha256"])
        self.assertEqual(self.apply()["state"],"materialized-local-data")

    def test_changed_materialized_copy_and_claim_invalidates_reconciliation(self):
        result=self.apply()
        target=self.vault/result["private_volume"]
        (target/MEDIA/(KEY+".gif")).write_bytes(b"x"*len(GIF))
        with self.assertRaisesRegex(BackupError,"checksum"):
            self.a.reconcile(OP,result["review_sha256"])

    def test_no_disk_reserve_leaves_pending_but_no_partial_copy(self):
        d=self.verify()
        with patch.object(e.shutil,"disk_usage",return_value=SimpleNamespace(total=2<<30,free=8<<20)), \
             patch.object(e,"_copy_member",side_effect=AssertionError("no partial file before headroom check")):
            with self.assertRaisesRegex(BackupError,"space after reserve"):
                self.a.materialize(SNAP,self.pin,operation_id=OP,review_sha256=d["review_sha256"])
        self.assertEqual(self.a.reconcile(OP,d["review_sha256"])["state"],"pending")
        self.assertFalse(any(self.vault.glob("restore-*")))
        self.assertFalse(any(self.vault.glob("incomplete-*")))

    def test_hardlinked_backup_file_refused(self):
        p=self.snap/MEDIA/(KEY+".gif")
        try:
            os.link(p,self.root/"synthetic-other-hardlink")
        except OSError as err:
            self.skipTest("local filesystem has no hard link support: "+type(err).__name__)
        with self.assertRaises(BackupError):
            self.a.review(SNAP,self.pin)


if __name__=="__main__":
    unittest.main(verbosity=2)
