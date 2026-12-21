"""Portable scope tests for the five native release subjects; do not model hardware as proof."""
import unittest
from gfctl.adapters import qualified_stock as stock,installed_ci as verify
from gfctl.core.lab import Blocked

class ImmutableStock(unittest.TestCase):
    def test_exact_five_source_identities_and_archive_binding(self):
        self.assertEqual(len(stock.SUBJECTS),5)
        self.assertEqual([x[-2] for x in stock.SUBJECTS.values()],[90,90,91,92,92])
        self.assertEqual(len({x[3] for x in stock.SUBJECTS.values()}),5)
        for sha,(control,tree,run,artifact,checksum,ef,schema) in stock.SUBJECTS.items():
            slot={"release":sha,"schema_sha256":schema,"ci_run_id":run}
            case={"controller_sha":control,"run":run,"attempt":1,"artifact_id":artifact,"artifact_sha256":checksum}
            self.assertEqual(stock.subject(slot,case),(control,tree,ef))
            for key,other in (("controller_sha","a"*40),("run",1),("attempt",True),("attempt",2),("artifact_id",0),("artifact_sha256","b"*64)):
                with self.subTest(key=key),self.assertRaises(Blocked):stock.subject(slot,{**case,key:other})
            for key,other in (("release","a"*40),("schema_sha256","1"*64),("ci_run_id",1)):
                with self.subTest(key=key),self.assertRaises(Blocked):stock.subject({**slot,key:other},case)

    def test_clean_native_job_never_authorizes_nonlab_or_standard_release(self):
        self.assertEqual(stock.NATIVE_RUNS,{("bef0070c22598270747fba9e047da90a08d40b93",50837936791)})
        with self.assertRaises(Blocked):
            verify.isolated(None,{"host_id":"not-lab-a"},{},{"release_eligible":True},None,{})
        with self.assertRaises(Blocked):
            verify.canonical({},{"format":"gfctl-release-lab-ci/1"})
