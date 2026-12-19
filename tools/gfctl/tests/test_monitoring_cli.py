"""The operator can collect once, close, and inspect via the ordinary CLI without new work."""
import json
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from gfctl.cli import main as cli
from gfctl.core.lab import atomic_json, create_lab
from gfctl.monitor_agent import main as tick
from gfctl.monitor_signals import utc
from gfctl.monitoring import alert_history


class MonitorCLI(unittest.TestCase):
    def test_explicit_tick_and_two_readonly_views(self):
        with tempfile.TemporaryDirectory() as d:
            root=create_lab(Path(d))
            stamp=utc(time.time())
            atomic_json(root/"monitor-evidence.json", {"signals":{
                "disk_free_percent":{"value":3,"observed_at":stamp},
                "maintenance":{"value":"on","observed_at":stamp},
                "private_health":{"value":"fail","observed_at":stamp}}})
            output=StringIO()
            with patch("socket.socket",side_effect=AssertionError), redirect_stdout(output):
                self.assertEqual(tick(["--lab",str(root),"--alerts","sqlite-local"]),0)
                self.assertEqual(tick(["--lab",str(root),"--alerts","sqlite-local"]),0)
            self.assertEqual([x["code"] for x in alert_history(root)],["DISK_FREE"])
            current={p.name:p.stat().st_mtime_ns for p in root.iterdir()}
            for cmd in ("monitor","doctor"):
                out=StringIO()
                with redirect_stdout(out):
                    rc=cli([cmd,"--lab",str(root),"--json"])
                response=json.loads(out.getvalue())
                self.assertIn(rc,(0,7))
                if cmd=="monitor":
                    self.assertEqual(response["signals"]["disk_free_percent"]["value"],3)
                else:
                    self.assertEqual(next(x for x in response["findings"] if x["code"]=="DISK_FREE")["severity"],"critical")
            self.assertEqual(current,{p.name:p.stat().st_mtime_ns for p in root.iterdir()})
