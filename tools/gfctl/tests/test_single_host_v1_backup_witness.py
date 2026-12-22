"""Actual WAL + physical point published through the stock Backup model in a component namespace.
This fixture supplies the reviewed *synthetic* workload, NOT an existing-v1 LAB/production grant.
"""
import os
import sqlite3
import sys
import time
import unittest
from pathlib import Path

SRC=Path(__file__).resolve().parents[1]/"lab/single_host";sys.path.insert(0,str(SRC))
import managed_backup_witness as w


@unittest.skipUnless(os.getenv("GFCTL_TEST_BACKUP_PRODUCT"),"requires actual managed Backup product and fixture")
class IndependentBackup(unittest.TestCase):
    def setUp(self):
        product=Path(os.environ["GFCTL_TEST_BACKUP_PRODUCT"]).resolve(strict=True)
        sys.path.insert(0,str(product/"tools/gfctl"))
        sys.path.insert(0,str(product/"deploy/security/tests"))
        import test_gf3_same_host_backup as actual
        self.actual=actual
        self.case=case=actual.Backup();case.setUp();self.addCleanup(case.doCleanups);case.now=int(time.time());case.init()
        self.before=w.basis(case.src.parent)
        # Bind the real inode/device of this private fixture's volume, not a canned test value.
        case.identity["volume"]=self.before["volume"]
        self.review=case.review()
        self.rid=self.review["plan"]["request"]
        self.writes=case.perform(self.review)
        self.ledger=case.control.load()["requests"][self.rid]
        self.point=case.control.state.parent/"managed-local-backups"/("local-"+self.rid)
    def check(self,*,review=None,ledger=None):
        return w.witness(self.case.src.parent,self.case.control.state.parent,before=self.before,
                         review=self.review if review is None else review,ledger=self.ledger if ledger is None else ledger)
    def test_reads_real_wal_application_and_all_media_and_binds_terminal_result(self):
        self.assertGreater(self.case.src.with_name("SQLite.db-wal").stat().st_size,0)
        out=self.check()
        self.assertEqual((out["ef_count"],out["media_count"],out["referenced_gifs"],out["foreign_key_errors"]),(1,2,1,0))
        self.assertEqual(out["logical_db_sha256"],self.before["content"]["logical_db_sha256"])
        self.assertEqual(out["manifest_sha256"],self.writes["manifest_sha256"])
        self.assertFalse(out["production_qualified"] or out["offsite_or_restore_qualified"])
    def test_refuses_missing_unreferenced_media(self):
        (self.point/w.MEDIA/self.case.spare).unlink()
        with self.assertRaisesRegex(ValueError,"local-point-content-differs"):self.check()
    def test_detects_loss_of_non_ef_non_media_business_record_despite_intact_sqlite(self):
        p=self.point/w.DB
        with sqlite3.connect(p) as bad:
            bad.execute("DELETE FROM records");self.assertEqual(bad.execute("PRAGMA integrity_check").fetchall(),[("ok",)])
        bad.close()
        with self.assertRaisesRegex(ValueError,"local-point-content-differs"):self.check()
    def test_refuses_stale_or_nonterminal_ledger_or_relabelled_review(self):
        for partial in ({**self.ledger,"status":"live-intent"},{**self.ledger,"result_sha256":"a"*64},
                        {**self.ledger,"backup_site":[0,0,0,0]},{**self.ledger,"target":"b"*64},{**self.ledger,"ingress_sha256":"c"*64}):
            with self.subTest(row=partial["status"]),self.assertRaises(ValueError):self.check(ledger=partial)
        with self.assertRaisesRegex(ValueError,"unbound-local-backup-plan"):
            self.check(review={**self.review,"approval":"1"*64})
    def test_missing_or_unbound_ingress_cannot_attest_a_backup(self):
        for val in (None,"1"*63,"Z"*64,"2"*64):
            plan=dict(self.review["plan"])
            if val is None:del plan["ingress_sha256"]
            else:plan["ingress_sha256"]=val
            altered={**self.review,"plan":plan,"approval":w.digest(plan)}
            with self.subTest(value=val),self.assertRaises(ValueError):self.check(review=altered)
    def test_refuses_changing_source_window_after_capture(self):
        self.case.live.execute("INSERT INTO records VALUES('later-synthetic-only')");self.case.live.commit()
        with self.assertRaisesRegex(ValueError,"source-changed-from-qualified-backup-window"):self.check()
    def test_refuses_unexpected_snapshot_member(self):
        (self.point/"backups-ambiguous.tmp").touch()
        with self.assertRaisesRegex(ValueError,"unexpected-local-backup-member"):self.check()

@unittest.skipUnless(os.getenv("GFCTL_TEST_BACKUP_PRODUCT") and os.getenv("GFCTL_TEST_SYNTHETIC_GOLDEN"),
                     "requires the exact published historical synthetic GF3 LAB dataset")
class GoldenGF3BackupStorage(unittest.TestCase):
    def test_exact_90_ef_schema_online_backup_and_native_cache_effect_preserve_all_business_data(self):
        import hashlib
        import json
        import zipfile
        from datetime import datetime,timedelta,timezone
        product=Path(os.environ["GFCTL_TEST_BACKUP_PRODUCT"]).resolve(strict=True)
        sys.path[:0]=[str(product/"tools/gfctl"),str(product/"deploy/security/tests"),str(product/"tools/gfctl/tests")]
        import test_gf3_same_host_backup as bak
        import test_gf3_same_host_storage as cleanup
        import managed_backup_witness as verify
        seed=Path(os.environ["GFCTL_TEST_SYNTHETIC_GOLDEN"]).resolve(strict=True)
        self.assertEqual((seed.stat().st_size,hashlib.sha256(seed.read_bytes()).hexdigest()),
                         (876170,"62169273c9d0400c0f8a64f67ac5781c9b8facadcab3b3b28a0ee0e62d1fefae"))
        case=bak.Backup();case.setUp();self.addCleanup(case.doCleanups);case.now=int(time.time());case.init();case.control.now=time.time  # same live clock as Storage across second boundaries
        live=case.root/"reviewed-synthetic-gf3";live.mkdir(0o700)
        case.src=live/verify.DB
        name="aabbccddeeff00112233445566778899.gif"
        media=live/verify.MEDIA;media.mkdir(0o700)
        with zipfile.ZipFile(seed) as archive:
            df="employee-hero/prefixes/prefix-1.db";gf="employee-hero/communication-gifs/"+name
            self.assertEqual(len(set(archive.namelist())),len(archive.namelist()))
            self.assertEqual((archive.getinfo(df).file_size,archive.getinfo(gf).file_size),(827392,42))
            case.src.write_bytes(archive.read(df));g=archive.read(gf);self.assertEqual(hashlib.sha256(g).hexdigest(),
                    "ef1955ae757c8b966c83248350331bd3a30f658ced11f387f8ebf05ab3368629")
        (media/name).write_bytes(g);(media/("e"*32+".gif")).write_bytes(g)
        conn=sqlite3.connect(case.src);self.addCleanup(conn.close)
        self.assertEqual(conn.execute("PRAGMA journal_mode=WAL").fetchone()[0],"wal");conn.execute("PRAGMA wal_autocheckpoint=0")
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM manager_account").fetchone(),(0,))
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM communication_message").fetchone(),(0,))
        base=datetime.now(timezone.utc);ts=base.isoformat();deadline=(base+timedelta(days=2)).isoformat();visible=(base-timedelta(minutes=1)).isoformat();owner=conn.execute("INSERT INTO manager_account(language,username,display_name,password_hash,is_system,"
             "password_updated_at_utc,created_at_utc,updated_at_utc) VALUES (?,?,?,?,?,?,?,?)",("en","fixture-only","Synthetic marker","!",0,ts,ts,ts)).lastrowid
        conn.execute("INSERT INTO communication_message(title,body,deadline_at_utc,created_at_utc,created_by_manager_id,created_by_manager_name,"
             "visible_from_utc,gif_attachment_json) VALUES (?,?,?,?,?,?,?,?)",
             ("Synthetic private fixture","Post-checkpoint WAL marker",deadline,ts,owner,"Synthetic marker",visible,json.dumps({"Key":name[:-4],"Size":42})))
        conn.commit();self.assertGreater(Path(str(case.src)+"-wal").stat().st_size,0)
        before=verify.basis(live)
        self.assertEqual((len(before["content"]["ef"]),len(before["content"]["refs"]),len(before["content"]["media"])),(90,1,2))
        case.identity.update(volume=before["volume"],db_inode=before["db_inode"],ef_ids_sha256=verify.digest([r[0] for r in before["content"]["ef"]]))
        review=case.review();finished=case.perform(review)
        row=case.control.load()["requests"][review["plan"]["request"]]
        def reopen():return verify.witness(live,case.control.state.parent,before=before,review=review,ledger=row)
        verified=reopen();self.assertEqual(verified["manifest_sha256"],finished["manifest_sha256"])
        # Genuine enrolled Control methods and its one durable ledger for both operations.
        # Only the test role, workload/Git and runtime image projections are fixtures.
        # The signed OCI envelopes, open files, SQLite WAL, locks and measured unlink are real.
        import tempfile
        from unittest.mock import patch
        c=cleanup.One();orig=tempfile.TemporaryDirectory
        def workspace(*args,**kw):
            if kw.get("dir")=="/dev/shm":kw["dir"]=str(case.root)
            return orig(*args,**kw)
        # Fixture pathname selection only, not product role or safety-check substitution.
        with patch.object(tempfile,"TemporaryDirectory",workspace):c.setUp()
        self.addCleanup(c.doCleanups)
        c.control=case.control
        c.img.doc.update(control_review=case.control.load()["review"],issued=case.now-10,expires=case.now+180)
        c.img.seal();stale_path=c.catalog.objects/c.stale
        stale=stale_path.stat();self.assertEqual(c.root.stat().st_dev,live.stat().st_dev)
        old=c.fingerprint();after_backup=case.control.load();approved=c.plan();outer=approved["control"]
        self.assertEqual(outer["ledger_sha256"],verify.digest(after_backup))
        self.assertEqual(outer["ingress_sha256"],review["plan"]["ingress_sha256"])
        self.assertEqual(outer["generation"],review["plan"]["generation"])
        free=lambda loc: os.statvfs(loc).f_bavail*os.statvfs(loc).f_frsize
        available=free(c.root);res=c.apply(approved);released=free(c.root)-available
        self.assertEqual(res["state"],"complete");self.assertFalse(stale_path.exists());self.assertFalse(res["replay_allowed"])
        self.assertGreater(stale.st_blocks*512,8<<20);self.assertGreater(released,8<<20)
        shared=case.control.load();self.assertIsNone(shared["active"]);self.assertEqual(shared["requests"][review["plan"]["request"]],row)
        row2=shared["requests"][outer["request"]];self.assertEqual(row2["status"],"cache-completed")
        self.assertEqual(row2["ingress_sha256"],row["ingress_sha256"])
        self.assertEqual(c.apply(approved),res);self.assertEqual(case.control.load(),shared)
        self.assertEqual(c.fingerprint(),old);self.assertEqual(reopen(),verified)
        self.assertEqual(case.protected.read_bytes(),b"untouched-v1-hourly-copy")
        if os.getenv("GFCTL_TEST_SHOW_SANITIZED_EVIDENCE")=="1":
            print(json.dumps({"scope":"component-not-vm-or-production","seed_artifact":17376136643,
                "same_filesystem":True,"one_durable_control_ledger":True,"same_ingress_generation":True,"wal_business_marker":True,"ef_count":90,"media_count":2,"referenced_gifs":1,
                "logical_sqlite_sha256":verified["logical_db_sha256"],"backup_reopened_before_and_after_cleanup":True,
                "eligible_cache_blocks_bytes":stale.st_blocks*512,"statvfs_available_delta_bytes":released,
                "other_storage_sentinels_unchanged":len(old),"stock_ingress_or_runtime_qualified":False,
                "external_or_independent_restore_qualified":False},sort_keys=True))


if __name__=="__main__":unittest.main()
