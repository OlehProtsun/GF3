"""Test recovery against an actual online WAL source; never use the live filesystem or Docker."""
from contextlib import closing
import json
import os
import sqlite3
import sys
import unittest
from unittest.mock import patch
import test_gf3_same_host_backup as fixture
from gfctl.adapters import single_host_restore as r


@unittest.skipUnless(sys.platform == "linux", "requires actual native locks and atomic no-replace")
class Restore(unittest.TestCase):
    setUp = fixture.Backup.setUp
    write_private = staticmethod(fixture.Backup.write_private)
    plan_switch = fixture.Backup.plan_switch
    switch = fixture.Backup.switch
    init = fixture.Backup.init
    read = fixture.Backup.read
    review = fixture.Backup.review
    perform = fixture.Backup.perform

    def point(self):
        self.init()
        rev = self.review()
        self.perform(rev)
        req = rev["plan"]["request"]
        return req, self.root / fixture.b.DEST / ("local-" + req)

    def test_published_wal_gifs_reopened_and_missing_or_bad_bytes_never_recreated(self):
        req, source = self.point()
        plan = r.plan(self.control, req)
        self.assertFalse((self.root / r.ROOT).exists())
        out = r.materialize(self.control, plan, "RESTORE " + req)
        dst = self.root / out["location"]
        self.assertFalse(out["already_published"])
        self.assertFalse(out["application_started"] or out["offsite_verified"])
        self.assertEqual(out["media_count"], 2)
        for rel in ("SQLite.db", "backup-manifest.json", "communication-gifs/" + self.gif, "communication-gifs/" + self.spare):
            self.assertEqual((dst/rel).read_bytes(), (source/rel).read_bytes())
            self.assertNotEqual((dst/rel).stat().st_ino, (source/rel).stat().st_ino)
        with closing(sqlite3.connect((dst/"SQLite.db").as_uri()+"?mode=ro&immutable=1",uri=True)) as sql:
            self.assertEqual(sql.execute("select token from records").fetchall(), [("committed-wal-row",)])
        with patch.object(r.fs,"copy_private",side_effect=AssertionError("must not copy twice")):
            self.assertTrue(r.materialize(self.control,plan,"RESTORE "+req)["already_published"])
        (dst/"communication-gifs"/self.spare).write_bytes(b"damaged")
        with self.assertRaises((ValueError,OSError)):
            r.materialize(self.control,plan,"RESTORE "+req)
        self.assertEqual((source/"communication-gifs"/self.spare).read_bytes(),self.payload)
        self.assertEqual((self.media/self.spare).read_bytes(),self.payload)

    def test_bad_approval_stale_generation_or_unknown_id_cannot_publish(self):
        req,src=self.point()
        q=r.plan(self.control,req)
        for wrong in ("", "RESTORE", "RESTORE "+("0"*32)):
            with self.assertRaises(ValueError): r.materialize(self.control,q,wrong)
        for wrong in ({"release":"e"*39},{"manifest_sha256":"0"*64},{"issued":0},{"owner_generation":-1},{"ledger_sha256":""}):
            with self.assertRaises(ValueError):r.materialize(self.control,dict(q,**wrong),"RESTORE "+req)
        with self.assertRaises(ValueError):r.plan(self.control,"../other")
        self.switch(self.plan_switch("return-v1",4))
        with self.assertRaises(ValueError):r.materialize(self.control,q,"RESTORE "+req)
        self.assertFalse((self.root/r.ROOT).exists())

    def test_partial_copy_or_symlink_never_overwritten(self):
        req,src=self.point();q=r.plan(self.control,req)
        with patch.object(r.fs,"copy_private",side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):r.materialize(self.control,q,"RESTORE "+req)
        with self.assertRaises(FileExistsError):r.materialize(self.control,q,"RESTORE "+req)
        dest=self.root/r.ROOT/src.name
        self.assertFalse(dest.exists())
        dest.symlink_to(src, target_is_directory=True)
        with self.assertRaises((ValueError,OSError)):r.materialize(self.control,q,"RESTORE "+req)
        self.assertEqual((self.media/self.gif).read_bytes(),self.payload)
        self.assertEqual((src/"communication-gifs"/self.gif).read_bytes(),self.payload)
        self.assertIsNone(self.control.load()["active"])

    def test_changed_source_manifest_or_busy_stock_lock_refused(self):
        req,src=self.point();q=r.plan(self.control,req)
        with fixture.base.c.locked(self.legacy_prepare,self.uid):
            with self.assertRaises(ValueError):r.materialize(self.control,q,"RESTORE "+req)
        (src/"backup-manifest.json").write_text("{}")
        with self.assertRaises((ValueError, KeyError)):r.materialize(self.control,q,"RESTORE "+req)
        self.assertFalse((self.root/r.ROOT).exists())
