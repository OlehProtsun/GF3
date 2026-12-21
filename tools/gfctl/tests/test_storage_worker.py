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
            if c["id"] in {"sqlite","wal","media"}:c.update(coverage="complete",allocated_bytes=8<<20,logical_bytes=8<<20,entry_count=1)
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
        self.assertIn(got[2]["state"],("unknown","insufficient"));self.assertTrue(got[2]["missing"])
    def test_absence_is_not_zero(self):
        fs,cats=self.inputs();next(c for c in cats if c["id"]=="wal").update(coverage="partial",allocated_bytes=0)
        got=reservations(fs,dict.fromkeys(("data","staging","backups"),"a"),cats);self.assertTrue(all(r["state"]=="unknown" for r in got))
        self.assertIsNone(row("images")["allocated_bytes"]);self.assertEqual(row("volumes")["reclaimable_bytes"],0)
class Admission(unittest.TestCase):
    def setUp(self):
        self.st=Storage(Path("/unused"),lambda p:{"adapter":"installed-lab-service","environment":"lab","host_id":"lab-a","legacy_executor":"disabled"},lambda:{},'test')
        self.sid="b"*32;self.ids=["gfart-"+c*32 for c in "ab"]
        self.view={"scan_id":self.sid,"state":"partial","measurement_boot":"test","measured_epoch":time.time(),"objects":[{"id":self.ids[1],"selectable":True},{"id":self.ids[0],"selectable":False}]}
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
class DockerReadback(unittest.TestCase):
    def test_inactive_never_connects(self):
        from gfctl.adapters import storage_readback as sr
        with patch.object(sr,"daemon_active",return_value=False),patch.object(sr,"fixed_get",side_effect=AssertionError) as get:
            self.assertEqual(sr.inventory(type("Lab",(),{"base":{"host_id":"lab-a","scenario":"new"}})()),{"active":False,"kinds":{}})
            get.assert_not_called()
    def test_stopped_container_names_are_private_and_not_selectable(self):
        from gfctl.adapters.storage_readback import project
        stopped={"Id":"b"*64,"State":"exited","Names":["/synthetic_tender_shamir"]}
        rows=project("containers",[stopped,{"Id":"c"*64,"State":"running"}],"f"*32)
        self.assertEqual(rows["count"],1);o=rows["objects"][0];self.assertFalse(o["selectable"]);self.assertEqual(o["status"],"unknown")
        self.assertNotIn("tender_shamir",str(rows));self.assertNotIn("b"*64,str(rows)); self.assertIsNone(o["allocated_bytes"])
    def test_shared_layers_never_summed(self):
        from gfctl.adapters.storage_readback import project
        self.assertNotIn("allocated_bytes",project("images",[{"Size":900},{"Size":900}],"f"*32))
        self.assertEqual(project("build-cache",{"BuildCache":[{"Shared":True,"InUse":False,"Size":900},{"Shared":False,"InUse":False,"Size":20}]},"f"*32)["reported_nonshared_logical_bytes"],20)
    def test_active_rollback_observation_uses_signed_order_not_tag(self):
        from gfctl.adapters import storage_readback as sr
        s1,s2={"release":"1"*40},{"release":"2"*40}
        rt=Mock();rt.base={"host_id":"lab-a","scenario":"new"};rt.slots=[s1,s2];rt.checksum="4"*64;rt.active.return_value=s2;rt.signed.side_effect=lambda s:s
        rt.h.image.side_effect=lambda s:{"platform_digest":"sha256:"+s["release"][0]*64,"runtime_image_id":"sha256:"+s["release"][0]*64}
        with patch.object(sr,"daemon_active",return_value=True):
            z=sr.protected(rt);self.assertEqual(z["rollback"]["release"],s1["release"]);self.assertEqual(z["status"],"present")
            rt.active.return_value=s1;z=sr.protected(rt);self.assertIsNone(z["rollback"]);self.assertEqual(z["status"],"no-previous-signed-release")
class VerifiedFootprint(unittest.TestCase):
    def test_signed_precached_image_and_latest_sealed_payload_have_concrete_peaks(self):
        fs,cats=Arithmetic().inputs();fs[0].update(capacity_bytes=64<<30,available_bytes=28<<30,free_inodes=5000)
        mapping=dict.fromkeys(("data","staging","restore","backups","release-backups","rehearsal","release-policy","docker"),"a")
        backing={"backup":{"id":"gf-"+"a"*32,"members":3,"copy_ceiling_bytes":26<<20},
                 "candidate":{"release":"4"*40,"state":"already-local-signed","same_catalog":True,"image_incremental_bytes":0}}
        o=reservations(fs,mapping,cats,backing);self.assertEqual([x["state"] for x in o],["sufficient"]*3)
        self.assertEqual(o[1]["filesystems"][0]["peak_bytes"]-o[1]["filesystems"][0]["reserve_bytes"],52<<20)
        self.assertGreater(o[2]["filesystems"][0]["peak_bytes"],1<<30)
        fs[0]["free_inodes"]=4;self.assertTrue(all(x["state"]=="insufficient" for x in reservations(fs,mapping,cats,backing)))
    def test_aggregate_capacity_does_not_ignore_sparse_logical_input(self):
        fs,cats=Arithmetic().inputs();c=next(c for c in cats if c["id"]=="sqlite");c["logical_bytes"]=6<<30
        mapping=dict.fromkeys(("data","staging","backups"),"a");z=reservations(fs,mapping,cats)[0]
        self.assertEqual(z["state"],"insufficient");self.assertGreater(z["filesystems"][0]["deficit_bytes"],10<<30)
    def test_unavailable_schema_growth_is_not_implicit_permission(self):
        fs,cats=Arithmetic().inputs();fs[0].update(capacity_bytes=64<<30,available_bytes=28<<30,free_inodes=5000)
        m=dict.fromkeys(("data","staging","restore","backups","release-backups","rehearsal","release-policy","docker"),"a")
        o=reservations(fs,m,cats,{"candidate":{"state":"already-local-signed","same_catalog":False,"image_incremental_bytes":0}})
        self.assertEqual(o[2]["state"],"unknown");self.assertTrue(o[2]["missing"]);self.assertEqual(o[2]["cleanup_credit_bytes"],0)
    def test_cached_scan_from_another_boot_cannot_be_approved(self):
        x=Admission();x.setUp()
        with patch.object(x.st,"show",return_value={**x.view,"measurement_boot":"old boot"}),self.assertRaises(Blocked):
            x.st.confirm_options(x.sid,[x.ids[1]])
class ReceiptEvidence(unittest.TestCase):
    def test_unknown_legacy_receipt_not_reinterpreted_as_deleted(self):
        from gfctl.adapters.storage_cleanup import position
        with patch("os.open",side_effect=AssertionError):
            self.assertEqual(position(21,22,"a"*32,{"id":"gfart-"+"b"*32}),"older-or-incomplete-identity-unverified")
    def test_occupied_filename_not_original_without_matching_inode(self):
        import os
        from types import SimpleNamespace
        from contextlib import ExitStack
        from gfctl.adapters import storage_cleanup as sc
        item={"id":"gfart-"+"b"*32,"private_before":{"identity":[10,20,8,7,9,1],"mount_id":30,"sha256":"c"*64}}
        with ExitStack() as cx:
            for n in ("O_NOFOLLOW","O_CLOEXEC","O_NONBLOCK"):cx.enter_context(patch.object(os,n,0,create=True))
            cx.enter_context(patch.object(os,"open",side_effect=[36,FileNotFoundError()]))
            cx.enter_context(patch.object(os,"close"));cx.enter_context(patch.object(os,"fstat",return_value=SimpleNamespace(st_dev=10,st_ino=21,st_size=8,st_mtime_ns=9)))
            cx.enter_context(patch.object(sc,"ordinary",return_value=True))
            with patch.object(sc,"hashfd",side_effect=AssertionError):self.assertEqual(sc.position(21,22,"a"*32,item),"present-or-conflicting-identity-unverified")
class ActualReleaseFloor(unittest.TestCase):
    def fixture(self):
        f={"id":"a","capacity_bytes":8<<30,"available_bytes":1800<<20,"free_inodes":10000};_,cats=Arithmetic().inputs()
        for row in cats:
            row["entry_count"]=3 if row["id"]=="media" else 1
        m=dict.fromkeys(("data","staging","restore","backups","release-backups","rehearsal","release-policy","docker"),"a")
        e={"candidate":{"state":"already-local-signed","same_catalog":True,"image_incremental_bytes":0}}
        return f,cats,m,e
    def test_existing_broker_byte_floor_cannot_be_overruled_by_roomy_smaller_forecast(self):
        f,c,m,e=self.fixture();z=reservations([f],m,c,e)[2]
        self.assertEqual(z["state"],"insufficient");x=z["filesystems"][0]
        self.assertGreaterEqual(x["peak_bytes"],(2<<30)+12*(24<<20));self.assertGreater(x["deficit_bytes"],0)
    def test_existing_broker_inode_floor_and_db_ceiling(self):
        f,c,m,e=self.fixture();f["available_bytes"]=8<<30;f["free_inodes"]=2050
        z=reservations([f],m,c,e)[2];self.assertEqual(z["state"],"insufficient");self.assertGreaterEqual(z["filesystems"][0]["min_free_inodes"],2078)
        f["free_inodes"]=32768;f["available_bytes"]=80<<30;next(x for x in c if x["id"]=="sqlite")["logical_bytes"]=385<<20
        z=reservations([f],m,c,e)[2];self.assertEqual(z["state"],"insufficient");self.assertTrue(z["policy_blockers"])
class DailyEvidence(unittest.TestCase):
    def test_exact_capture_pointer_stays_bounded_after_ten_days_without_deleting_snapshots(self):
        from gfctl.adapters.storage_capacity import head_selection
        copies={"gf-"+("%032x"%i):"a"*64 for i in range(300)};k=list(copies)[-1];t="2026-12-20T14:00:00Z"
        idx={"copies":copies,"sources":{k:{}}, "latest_capture":{"id":k,"manifest_sha256":copies[k],"captured_at":t}}
        self.assertEqual(head_selection(idx),([(k,copies[k])],t));self.assertEqual(len(copies),300)
        with self.assertRaises(Blocked):head_selection({**idx,"latest_capture":{**idx["latest_capture"],"manifest_sha256":"b"*64}})
        with self.assertRaises(Blocked):head_selection({"copies":copies})
    def test_legacy_small_catalog_and_changed_disks(self):
        from gfctl.adapters.storage_capacity import head_selection
        from gfctl.core.storage_scan import changed_mounts
        self.assertEqual(head_selection({"copies":{"gf-"+"a"*32:"b"*64}}),([("gf-"+"a"*32,"b"*64)],None))
        old={"staging":"a","backups":"a","data":"b","restore":"b"}
        ids={"a":"x","b":"y"};fs={"a":{"identity_token":"x"},"b":{"identity_token":"y"}}
        self.assertFalse(changed_mounts("backup",old,{**old,"data":"c"},ids,fs,"boot","boot"))
        self.assertTrue(changed_mounts("backup",old,{**old,"backups":"b"},ids,fs,"boot","boot"))
        self.assertTrue(changed_mounts("restore",old,old,{**ids,"b":"replaced"},fs,"boot","boot"))
        self.assertTrue(changed_mounts("backup",old,old,ids,fs,"prior","new"))
class IndependentGate(unittest.TestCase):
    def test_missing_stock_workload_observation_is_a_closed_gate_not_a_worker_crash(self):
        from gfctl.core.storage_objects import EvidenceUnavailable
        st=Storage(Path("/unused"),lambda p:{},lambda:{},'test')
        with patch("gfctl.adapters.installed_app.InstalledApp.observe",side_effect=FileNotFoundError),self.assertRaises(EvidenceUnavailable) as ex:st.guard()
        self.assertEqual(ex.exception.reason_code,"fresh-workload-health");self.assertIsInstance(ex.exception,Blocked)
    def test_missing_latest_backup_or_signed_image_remains_a_distinct_no_effect_refusal(self):
        from gfctl.core.storage_objects import EvidenceUnavailable
        st=Storage(Path("/unused"),lambda p:{},lambda:{},'test');app={"healthy":True,"proxy_healthy":True,"container_id":"a"*64}
        with patch("gfctl.adapters.installed_app.InstalledApp.observe",return_value=app),patch("gfctl.adapters.storage_capacity.latest",side_effect=PermissionError),self.assertRaises(EvidenceUnavailable) as ex:st.guard()
        self.assertEqual(ex.exception.reason_code,"sealed-backup-members")
        with patch("gfctl.adapters.installed_app.InstalledApp.observe",return_value=app),patch("gfctl.adapters.storage_capacity.latest",return_value={}),patch("gfctl.adapters.installed_release.exchange",side_effect=ConnectionRefusedError),self.assertRaises(EvidenceUnavailable) as ex:st.guard()
        self.assertEqual(ex.exception.reason_code,"signed-local-images")
if __name__=="__main__":unittest.main()
