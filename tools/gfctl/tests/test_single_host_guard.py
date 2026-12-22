"""Fixed same-host Guard journal projection, no raw strings in UI evidence."""
import json
import subprocess
import unittest
from unittest.mock import patch

from gfctl.adapters import single_host_guard as s
from gfctl.core import guard_telemetry as g

NOW=1_798_000_000
MI=100_000_000
BOOT="11111111-2222-3333-4444-555555555555"


def row(message, elapsed=2, boot=BOOT, *, m=None):
    if not isinstance(message,str):
        message=json.dumps(message,sort_keys=True)
    return json.dumps({"_BOOT_ID":boot.replace("-",""),"MESSAGE":message,
                       "__REALTIME_TIMESTAMP":str((NOW-elapsed)*10**6),
                       "__MONOTONIC_TIMESTAMP":str(MI-elapsed*10**6 if m is None else m)})


def success(**changes):
    return {"outcome":"completed","last_error":None,"reloaded":False,"last_run_id":"1"*32,
            "blocked":42,"auto":3,"events":5,"sources":{
                "spamhaus-v4":{"age_seconds":5,"active":1,"stale":False,"last_error":None},
                "spamhaus-v6":{"age_seconds":900000,"active":2,"stale":False,"last_error":"invalid cache"},
                "external-secret":{"age_seconds":5,"active":10,"stale":False,"last_error":"/root/token-confidential"}
            }}|changes


class GuardProjectionTests(unittest.TestCase):
    def project(self,*values):
        return s.project("\n".join(values),boot=BOOT,now=NOW,mono=MI)

    def test_completed_and_fail_closed_boot_filter_and_duplicate_run(self):
        r=self.project(row(success(),2),row(success(),3),row(success(last_run_id="2"*32),1,boot="outside"),
                       row(success(last_run_id="3"*32),3,m=1))
        detail=r["guard_details"]["value"]
        self.assertTrue(g.wire_details(detail))
        self.assertEqual(len(detail["runs"]),1)
        self.assertEqual(detail["scan"]["totals"]["blocked"],42)
        self.assertEqual(detail["scan"]["feeds"]["spamhaus-v6"]["state_at_scan"],"stale")
        self.assertEqual(detail["scan"]["feeds"]["spamhaus-v6"]["error"],"invalid-cache")
        self.assertNotIn("external-secret",json.dumps(r))
        self.assertNotIn("token-confidential",json.dumps(r))
        self.assertEqual(r["guard_last_completed_at"]["value"],detail["scan"]["at"])

    def test_no_systemd_exit_zero_or_contended_lock_implies_completed_scan(self):
        r=self.project(row("Started gf3-guard.service."),row({"status":"another guard run holds the lock"},3),
                       row("GF3 guard: /root/private failed",4))
        d=r["guard_details"]["value"]
        self.assertEqual([x["outcome"] for x in d["runs"]],["skipped","failed"])
        self.assertIsNone(d["scan"])
        self.assertNotIn("guard_last_completed_at",r)
        self.assertNotIn("/root/private",json.dumps(r))

    def test_journal_timeout_is_only_missing_guard_evidence(self):
        with patch.object(s,"run",side_effect=subprocess.TimeoutExpired("journalctl",1)):
            self.assertEqual(s.capture(BOOT),{})

    def test_query_is_current_boot_stock_root_unit_only(self):
        with patch.object(s.time,"time",return_value=NOW),patch.object(s.time,"monotonic_ns",return_value=MI*1000), \
             patch.object(s,"run",return_value=row(success())) as command:
            out=s.capture(BOOT)
        self.assertIn("guard_details",out)
        argv=command.call_args.args[0]
        self.assertEqual(argv[0],"/usr/bin/journalctl")
        self.assertIn("--boot",argv)
        self.assertIn("_SYSTEMD_UNIT=gf3-guard.service",argv)
        self.assertIn("_UID=0",argv)
        self.assertIn("_TRANSPORT=stdout",argv)


if __name__=="__main__":
    unittest.main()
