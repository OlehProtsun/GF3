"""Pure guard and local SQLite proof tests, not Docker/VM acceptance."""
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
SOURCE=Path(__file__).resolve().parents[3]/"deploy/security/tests/real_image_rollback.py"
spec=importlib.util.spec_from_file_location("real_rollback",SOURCE)
real=importlib.util.module_from_spec(spec);spec.loader.exec_module(real)

class GuestGuardTests(unittest.TestCase):
    def test_non_guest_controller_and_absent_lease_never_touch_docker(self):
        with patch.object(real.sys,"platform","win32"),patch.object(real,"docker") as daemon:
            with self.assertRaisesRegex(ValueError,"disposable Linux"):real.provisioned("a"*64)
            daemon.assert_not_called()
        with patch.object(real.sys,"platform","linux"),patch.object(os,"geteuid",return_value=0,create=True),patch.object(real,"docker") as daemon:
            with self.assertRaises(ValueError):real.provisioned("not-an-approved-digest")
            daemon.assert_not_called()
    def test_rejects_nonlocal_or_arbitrary_api_actions(self):
        with patch.object(real,"docker") as daemon:
            with self.assertRaisesRegex(ValueError,"fixed probe"):real.request("x","https://invalid.invalid/")
            with self.assertRaisesRegex(ValueError,"fixed probe"):real.request("x","/api/admin")
            daemon.assert_not_called()
    def test_sqlite_readback_requires_real_committed_unique_marker(self):
        with tempfile.TemporaryDirectory() as d:
            import sqlite3
            root=Path(d);db=sqlite3.connect(root/"SQLite.db")
            try:
                db.executescript("create table employee_account(employee_id integer,username text);"
                       "create table employee_notification_read(employee_id integer,notification_id text);"
                       "insert into employee_account values(7,'fixture-worker')")
                db.execute("insert into employee_notification_read values(7,'new')");self.assertFalse(real.confirmed(root,"new"))
                db.commit();self.assertTrue(real.confirmed(root,"new"));self.assertFalse(real.confirmed(root,"other"))
            finally:db.close()
