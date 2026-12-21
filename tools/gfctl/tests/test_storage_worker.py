"""Arithmetic, peer scope and object selection only. NO filesystem changes in this unit suite."""
import sys,time,unittest
from pathlib import Path
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from gfctl import PROTOCOL
from gfctl.adapters.channel import dispatch
from gfctl.adapters.installed_storage import Storage
from gfctl.adapters.storage_cleanup import Cleanup
from gfctl.core.lab import Blocked
from gfctl.core.locks import conflicts
from gfctl.core.service_jobs import DurableService,ROLE
from gfctl.core.storage_scan import CATS,row,reservations
class Arithmetic(unittest.TestCase):
    def inputs(self):
        cats=[row(c) for c in CATS]
        for c in cats:
            if c["id"] in {"sqlite","wal","media"}:c.update(coverage="complete",allocated_bytes=8<<20)
        fs=[{"id":k,"capacity_bytes":2<<30,"available_bytes":240<<20} for k in ("a","b")];return fs,cats
    def test_same_filesystem_not_counted_twice_or_freed_in_advance(self):
        fs,cats=self.inputs();o=reservations(fs,dict.fromkeys(("data","staging","backups"),"a"),cats)
        self.assertEqual(len(o[0]["filesystems"]),1); self.assertEqual(o[0]["filesystems"][0]["peak_bytes"]-o[0]["filesystems"][0]["reserve_bytes"],48<<20)
        self.assertEqual(o[0]["state"],"sufficient");self.assertEqual(o[1]["state"],"unknown")
        self.assertTrue(all(x["cleanup_credit_bytes"]==0 for x in o))
    def test_backup_two_disks_and_known_deficit(self):
        fs,cats=self.inputs();fs[1]["available_bytes"]=8<<20
        got=reservations(fs,{"backups":"a","staging":"b","data":"a"},cats)
        self.assertEqual(len(got[0]["filesystems"]),2);self.assertEqual(got[0]["state"],"insufficient")
        self.assertEqual(got[2]["state"],"insufficient");self.assertTrue(got[2]["missing"])
    def test_absence_is_not_zero(self):
        fs,cats=self.inputs();next(c for c in cats if c["id"]=="wal").update(coverage="partial",allocated_bytes=0)
        got=reservations(fs,dict.fromkeys(("data","staging","backups"),"a"),cats);self.assertTrue(all(r["state"]=="unknown" for r in got))
        self.assertIsNone(row("images")["allocated_bytes"]);self.assertEqual(row("volumes")["reclaimable_bytes"],0)
class Admission(unittest.TestCase):
    def setUp(self):
        self.st=Storage(Path("/unused"),lambda p:{"adapter":"installed-lab-service","environment":"lab","host_id":"lab-a","legacy_executor":"disabled"},lambda:{},'test')
        self.sid="b"*32;self.ids=["gfart-"+c*32 for c in "ab"]
        self.view={"scan_id":self.sid,"state":"partial","measured_epoch":time.time(),"objects":[{"id":self.ids[1],"selectable":True},{"id":self.ids[0],"selectable":False}]}
    def test_single_exact_selected_and_no_implicit_expansion(self):
        with patch.object(self.st,'show',return_value=self.view):
            self.assertEqual(self.st.confirm_options(self.sid,[self.ids[1]]),[self.ids[1]])
            for denied in (self.ids,[],[self.ids[1]]*2,["/tmp/foo"],["tender_shamir"],["volumes"],[{}],"*"):
                with self.subTest(denied=denied),self.assertRaises(Blocked):self.st.confirm_options(self.sid,denied)
    def test_expired_scan_and_foreign_host(self):
        with patch.object(self.st,'show',return_value={**self.view,"measured_epoch":time.time()-901}),self.assertRaises(Blocked):self.st.confirm_options(self.sid,[self.ids[1]])
        for m in ({"environment":"prod"},{"host_id":"lab-b"},{"legacy_executor":"enabled"}):
            with patch.object(self.st,'identity',return_value={**self.st.marker(),**m}),self.assertRaises(Blocked):Cleanup(self.st,{}).available("cleanup")
    def test_wire_and_peer_capability_are_exact(self):
        svc=object.__new__(DurableService);svc.authorize=lambda uid,role: uid==1001 and role=="view";svc.storage=self.st
        for verb,body in (("storage-plan",{"scan_id":self.sid,"ids":[self.ids[1]]}),("storage-start",{"root":"/"}),("storage-result",{"path":"/tmp"}),("storage-cancel",{"id":self.sid,"force":True})):
            with self.subTest(verb=verb),self.assertRaises(Blocked):dispatch(svc,{"protocol":PROTOCOL,"verb":verb,"payload":body},1001,{1001})
    def test_public_plan_scope_and_stable_fingerprints(self):
        c=Cleanup(self.st,{"scan_id":self.sid,"ids":self.ids});c.base={"filesystem":"fs-9-9"};c.rows=[{"id":k,"identity":[1,2,3000,5,6,8],"created":2,"expires":3} for k in self.ids]
        out=c.target("cleanup",{"host_id":"lab-a","instance":"b"*32});self.assertEqual(out["component"],"storage");self.assertEqual(out["environment"],"lab");self.assertEqual(out["ids"],self.ids);self.assertEqual(out["estimated_bytes"],2*4096)
        self.assertEqual(DurableService.selection({"action":"cleanup","target":out}),c.sel);self.assertEqual(ROLE["cleanup"],"storage-cleanup")
    def test_all_mutating_lanes_share_lock(self):
        self.assertTrue(all(conflicts("cleanup",a) for a in ("move","deploy","backup","restore","rollback","migrate","self-update","offsite-upload","offsite-verify","offsite-restore","guard","reboot","maintenance")));self.assertFalse(conflicts("cleanup","observe-health"))
if __name__=="__main__":unittest.main()
