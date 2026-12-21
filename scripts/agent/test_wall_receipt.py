"""Receipt emission never reclassifies a failed, repeated, incomplete or skipped case."""
import copy
import json
import unittest

import wall_receipt as w


class WallReceiptTests(unittest.TestCase):
    def setUp(self):
        self.rows=[{"projectName":"chromium", "status":"expected", "expectedStatus":"passed",
                   "results":[{"status":"passed","duration":12}], "annotations":[]}]
        self.report={"errors":[],"suites":[{"specs":[{"file":"small.spec.ts","title":"case","tests":self.rows}]}]}
        self.key=json.dumps(["chromium","e2e/small.spec.ts","case"],separators=(",",":"))
        self.scope="chromium-3"

    def test_strict_success(self):
        self.assertEqual(w.verify_browser([self.key],self.report,{},self.scope),({self.key},{}))

    def test_missing_duplicate_retried_and_wrong_profile_rejected(self):
        for planned,scope in [([],self.scope),([self.key,self.key],self.scope),([self.key],"webkit-iphone-x-1")]:
            with self.subTest(planned=planned,scope=scope),self.assertRaises(ValueError):
                w.verify_browser(planned,self.report,{},scope)
        self.rows[0]["results"].append({"status":"passed"})
        with self.assertRaises(ValueError):w.verify_browser([self.key],self.report,{},self.scope)

    def test_exact_documented_skips_only(self):
        self.rows[0].update(status="skipped",expectedStatus="skipped",results=[{"status":"skipped"}],
                            annotations=[{"type":"skip","description":"reason"}])
        good={self.key:["reason"]}
        self.assertEqual(w.verify_browser([self.key],self.report,good,self.scope),({self.key},good))
        with self.assertRaises(ValueError):w.verify_browser([self.key],self.report,{self.key:["another"]},self.scope)

    def test_filter_fingerprint_changes_with_missing_case_and_not_reorder(self):
        self.assertEqual(w.digest_keys(["b","a"]), w.digest_keys(["a","b"]))
        self.assertNotEqual(w.digest_keys(["b","a"]),w.digest_keys(["b"]))
