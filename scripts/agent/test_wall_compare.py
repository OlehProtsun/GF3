import unittest

from wall_compare import base_digests, delta

class WallCompareTest(unittest.TestCase):
    def test_tags_are_not_proof_and_bad_hash_is_not_a_match(self):
        item={"uri":"pkg:docker/node@22-alpine","digest":{"sha256":"a"*64}}
        self.assertEqual(base_digests({"materials":[item]}),[(item["uri"],"a"*64)])
        self.assertIsNone(base_digests({"materials":[dict(item,digest={"sha256":"tag"})]}))
        self.assertIsNone(base_digests({"materials":[dict(item,uri="file://source")]}))
        self.assertIsNone(base_digests({"materials":[]}))

    def test_negative_savings_and_no_zero_denominator(self):
        self.assertEqual(delta(100,105)["savedPercent"],-5)
        self.assertIsNone(delta(0,0)["savedPercent"])
