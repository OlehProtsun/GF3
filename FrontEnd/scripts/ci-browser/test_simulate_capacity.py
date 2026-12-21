import json
import unittest

from balance import PROFILES, token
from simulate_capacity import layouts, model


class CapacityTests(unittest.TestCase):
    def test_layouts_score_each_profile_without_dropping_or_overallocating_slots(self):
        for slots in (4,8,12,16,20,25):
            counts=list(layouts(slots))
            self.assertEqual(len(counts),len(set(counts)))
            self.assertTrue(all(len(item)==4 and min(item)>0 and sum(item)==slots for item in counts))

    def test_replay_measured_times_do_not_influence_pre_run_partition(self):
        measured={}; prior={}
        for profile in PROFILES:
            for i in range(5):
                title=f"case {i}"; path=f"e2e/example-{i}.spec.ts"; key=token([profile,path,title])
                measured[key]=500+i
                prior[path]={token([title]):[2000+i,5000+i,1000+i,1000+i]}
        inputs=(prior,{},set(),[4,5],dict.fromkeys(PROFILES,1),2,3,200)
        first=model(measured,*inputs)
        shifted={k:(30000 if json.loads(k)[0]=="mobile-chrome" else ms) for k,ms in measured.items()}
        second=model(shifted,*inputs)
        self.assertEqual([x["allocation"] for x in first],[x["allocation"] for x in second])
        self.assertTrue(all(x["estimatedFullWallSeconds"]==200 for x in first+second))
        self.assertGreater(second[0]["estimatedBrowserWallSeconds"],first[0]["estimatedBrowserWallSeconds"])
