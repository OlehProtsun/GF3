"""Integration proof: real synthetic WAL/media job and fresh-volume restore, not invented UI values."""
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from gfctl.adapters.operations_lab import LabDataAdapter
from gfctl.contracts import digest
from gfctl.core.engine import Engine
from gfctl.core.lab import create_lab
from gfctl.monitor_receipts import receipt_samples, sync_receipts
from gfctl.monitoring import sample_lab


class ReceiptTests(unittest.TestCase):
    def test_verified_capture_and_restore_do_not_imply_upload(self):
        with tempfile.TemporaryDirectory() as parent:
            root=create_lab(Path(parent))
            def run(action, backup_id=None):
                eng=Engine(root,adapter=LabDataAdapter(root,backup_id=backup_id))
                plan=eng.make_plan(action)
                return eng.apply(plan,request_id="monitor-proof-"+action,consent_digest=digest(plan))["result"]
            with patch("socket.socket",side_effect=AssertionError):
                self.assertEqual(sync_receipts(root)["captured_at"],None)
                capture=run("backup")
                self.assertEqual(receipt_samples(root,time.time()),{})  # Old witness, new operation.
                p=sync_receipts(root)
                self.assertIsNotNone(p["captured_at"])
                self.assertIsNone(p["restored_at"])
                with patch("gfctl.core.journal.connect", side_effect=AssertionError):
                    snapshot=sample_lab(root)
                self.assertEqual(snapshot["signals"]["backup_age_s"]["quality"],"fresh")
                self.assertIsNone(snapshot["signals"]["upload_age_s"]["value"])
                self.assertIsNone(snapshot["signals"]["restore_age_s"]["value"])
                run("restore",capture["backup"])
                self.assertEqual(receipt_samples(root,time.time()),{})
                self.assertIsNotNone(sync_receipts(root)["restored_at"])
                observed=receipt_samples(root,time.time())
                self.assertIn("restore_age_s",observed)
                self.assertNotIn("upload_age_s",observed)
