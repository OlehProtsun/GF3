"""Pure receipt tests. No subprocess, network interface, VM or filesystem modifications."""
import copy,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import abrupt_watch as a
class CarrierEvidence(unittest.TestCase):
    def setUp(self):
        self.lo=100*10**9;self.marks={'same_boot_device':True,'carrier_down_guest_mono_ns':self.lo,'carrier_up_guest_mono_ns':self.lo+127*10**9}
        self.p=[[n,self.lo+(5*n-4)*10**9] for n in range(1,27)]
    def test_complete_real_interval(self):self.assertEqual(a.overlapping(self.p,self.marks,self.lo-1),list(range(1,27)))
    def test_synthetic_bad_metadata(self):
        for delta in ({'same_boot_device':False},{'carrier_down_guest_mono_ns':True},{'carrier_up_guest_mono_ns':self.lo},{'carrier_up_guest_mono_ns':self.lo+176*10**9}):
            with self.subTest(delta=delta),self.assertRaises(RuntimeError):a.overlapping(self.p,self.marks|delta,self.lo-1)
        with self.assertRaises(RuntimeError):a.overlapping(self.p,self.marks,self.lo+1)
    def test_after_job_cannot_claim_loss(self):
        lo=self.lo+150*10**9;j=self.marks|{'carrier_down_guest_mono_ns':lo,'carrier_up_guest_mono_ns':lo+127*10**9}
        with self.assertRaises(RuntimeError):a.overlapping(self.p,j,self.lo-1)
    def test_gaps_duplicates_reorder_fail(self):
        for mutate in (lambda p:p[:-1],lambda p:p[:1]+p,lambda p:[p[1],p[0],*p[2:]],lambda p:[[*p[0]],[2,p[0][1]],*p[2:]]):
            with self.assertRaises(RuntimeError):a.overlapping(mutate(copy.deepcopy(self.p)),self.marks,self.lo-1)
    def test_private_ssh_only(self):
        self.assertEqual(a.conn('CONN 192.0.2.2 52138 192.0.2.15 22')[1],'52138')
        for s in ('CONN somehost 22 192.0.2.15 22','CONN 192.0.2.2 23 203.0.113.1 22','CONN 192.0.2.2 0 192.0.2.15 22','CONN 192.0.2.2 70000 192.0.2.15 22'):
            with self.assertRaises(RuntimeError):a.conn(s)
if __name__=='__main__':unittest.main()
