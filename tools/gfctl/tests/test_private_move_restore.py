"""Pin private F staging to actual SQLite/WAL, exact media and stock verification. Remote Restic transport is simulated."""
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
import sqlite3
import time
import unittest
from unittest.mock import patch

from gfctl import PROTOCOL
from gfctl.adapters import channel, cold_selection_claim as claim, cutover_authority as ca, installed_backup as ib
from gfctl.adapters import private_move_restore as move, installed_identity as ii
from gfctl.adapters.independent_restic import IndependentRepository
from gfctl.contracts import canonical, digest, utc
from gfctl.core import backup, dr_lab
from gfctl.core.backup_fs import digest_file, mkdir
from gfctl.core.lab import Blocked
from tests import test_cold_selection_claim as claims


class Carrier(IndependentRepository):
    """Provide recorded-shaped remote replies; run stock identity, inventory, restore, readback checks above this seam."""

    def __init__(self,test,actor,target):
        self.test=test
        self.lab=ib.directory(actor.work,actor.home.name)
        ib.directory(self.lab,"restores")
        self.sid=target["selection"]["snapshot"]
        self.witness={"repository_id":target["repository"]}
        self.bundle=test.f_bundle
        self.doc=test.f_doc

    def _exec(self,args,*,cwd=None):
        t=self.test
        t.calls.append(tuple(str(x) for x in args))
        if args==["cat","config"]:
            return json.dumps({"version":2,"id":t.base.F["repository_id"]})
        if args==["snapshots","--json"]:
            return json.dumps([{"id":t.base.H["snapshot"]},{"id":self.sid}])
        if args==["check","--read-data"]:
            return ""
        if args==["dump",self.sid,"/manifest.json"]:
            return (self.bundle/backup.MANIFEST).read_bytes().decode("utf-8")
        if args==["ls","--json",self.sid]:
            nodes=[dict(struct_type="snapshot",id=self.sid,tags=[self.doc["backup_id"]])]
            def node(path,typ,size):
                nodes.append(dict(struct_type="node",path="/"+path,name=path.rsplit("/",1)[-1],
                                  type=typ,size=size,permissions="drwx------" if typ=="dir" else "-rw-------"))
            node(backup.MANIFEST,"file",(self.bundle/backup.MANIFEST).stat().st_size)
            node(backup.MEDIA,"dir",0)
            for e in self.doc["files"]:node(e["name"],"file",e["size"])
            if t.after_inventory:t.after_inventory()
            return "\n".join(map(json.dumps,nodes))
        if args[:3]==["restore",self.sid,"--target"] and len(args)==5 and args[4]=="--verify":
            dst=Path(args[3])
            if dst.parent!=self.lab/"restores" or not dst.name.startswith("drill-") or dst.exists() and any(dst.iterdir()):
                raise AssertionError("restore target outside the fresh private stage")
            shutil.copytree(self.bundle,dst,dirs_exist_ok=True)
            return ""
        raise AssertionError(f"unapproved test transport verb: {args[0]}")


class Staging(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        claims.Claim.setUpClass()
        cls.addClassCleanup(claims.Claim.doClassCleanups)

    def setUp(self):
        f=self.base=claims.Claim("runTest")
        f.setUp()
        self.addCleanup(f.doCleanups)
        source=mkdir(f.parent,"synthetic-a")
        vault=mkdir(f.parent,"independent-test-copies")
        self.calls=[]
        self.after_inventory=None
        with dr_lab.fixture(source) as a:
            self.h_bundle=backup.capture(vault,source/backup.DB,release=f.H["release"],image_digest=f.H["image_digest"],kind="full-dr")
            a.execute("UPDATE marker SET value='distinct-cold-F' WHERE id=1")
            a.commit()
            self.f_bundle=backup.capture(vault,source/backup.DB,release=f.H["release"],image_digest=f.H["image_digest"],kind="full-dr")
        source.rename(f.parent/"disconnected-a")
        self.h_doc=backup.verify(self.h_bundle)
        self.f_doc=backup.verify(self.f_bundle)
        def pin(doc,bundle):
            return dict(backup_id=doc["backup_id"],manifest=backup.manifest_digest(bundle),captured_at=doc["captured_at"])
        f.H.update(pin(self.h_doc,self.h_bundle))
        f.F.update(pin(self.f_doc,self.f_bundle))
        f.b["backup_manifest_sha256"]=f.H["manifest"]
        f.adm["destination"]["backup_manifest_sha256"]=f.H["manifest"]
        self.clock=utc(f.F["captured_at"])+timedelta(seconds=10)
        f.t=self.clock
        f.adm.update(issued_at=f.z(-55),expires_at=f.z(130))
        raw,sig=f.signed(f.adm,"physical")
        f.res.update(admission_sha256=ca.sha(raw),rehearsal_sha256=digest(f.H),valid_from=f.z(-50),expires_at=f.z(100))
        f.files.update({ca.ADMISSION:raw,ca.SIGNATURE:sig})
        f.marker["network"]="isolated-private"
        self.enterContext(patch.object(claim,"now",side_effect=lambda:self.clock))
        self.enterContext(patch.object(ii,"identity",side_effect=lambda root:f.marker.copy()))
        self.enterContext(patch.object(ib.IndependentRecovery,"profile",return_value=(f.parent/"restic-binary","e"*64)))
        def carrier(adapter,target):
            return Carrier(self,adapter,target)
        self.enterContext(patch.object(move.PrivateMoveRestore,"_repo",carrier))
        f.svc=self.worker()
        self.live=mkdir(f.root,"not-staged-primary")
        with closing(sqlite3.connect(self.live/backup.DB)) as b:
            b.execute("CREATE TABLE current_live(marker TEXT)")
            b.execute("INSERT INTO current_live VALUES ('untouched')")
            b.commit()
        self.primary_hash=digest_file(self.live/backup.DB)
        self.rehearsal_receipt=f.root/"work"/"installed-independent-recovery.json"
        with self.rehearsal_receipt.open("xb") as h:
            h.write(canonical({"operation":"a"*32,"immutable_test_H":f.H["manifest"]}))
        self.rehearsal_receipt.chmod(0o600)
        self.rehearsal_readback=self.rehearsal_receipt.read_bytes()
        f.publish()
        f.claim()
        self.issue_grant()

    def issue_grant(self,change=None,signer="physical"):
        f=self.base
        doc=claim.claim_record(f.root,f.marker,f.uid,f.rid)
        body={k:doc[k] for k in move.GRANT_READBACK} | {
            "kind":move.GRANT_KIND,"scope":move.GRANT_SCOPE,"claim_sha256":digest(doc),
            "issued_at":self.clock.isoformat(),"expires_at":f.z(19)}
        if change:body.update(change)
        f.files[move.GRANT],f.files[move.GRANT_SIG]=f.signed(body,signer)

    def worker(self):
        s=self.base.service()
        old=s.factory
        s.factory=lambda action,ref: move.PrivateMoveRestore(s.root,ref) if action==move.ACTION else old(action,ref)
        return s

    def cli(self,stage=False,svc=None,uid=None,extra=(),rid=None,plan=None):
        f=self.base
        args=["--service","offsite","stage-private-move" if stage else "private-move-status","--json","--request-id",rid or f.rid]
        if stage:args.extend(["--confirm",plan or f.pin])
        return f.cli(args=args,uid=uid,svc=svc,extra=extra)

    def wait(self,svc=None,expected=None):
        end=time.monotonic()+12
        while time.monotonic()<end:
            rd=self.cli(svc=svc)
            if (expected is not None and rd[1].get("state")==expected or
               expected is None and rd[1].get("state") in {"PRIVATE_STAGED","RECOVERY_REQUIRED","FAILED_NO_EFFECT"}):
                return rd
            time.sleep(.025)
        self.fail(f"private staging did not finish in bound: {rd[1].get('state')}")

    def untouched(self):
        self.assertEqual(self.rehearsal_receipt.read_bytes(),self.rehearsal_readback)
        self.assertEqual(digest_file(self.live/backup.DB),self.primary_hash)

    def op(self):
        f=self.base
        r=claim.claim_record(f.root,f.marker,f.uid,f.rid)
        return move.internal_request(move.ref_from(r))

    def test_exact_pinned_final_copy_is_really_materialized_before_any_writer(self):
        f=self.base
        self.assertEqual(self.cli()[1]["state"],"CLAIM_RECORDED")
        ack=self.cli(stage=True)
        self.assertEqual((ack[0],ack[1]["state"]), (0,"ACCEPTED"))
        code,done,_=self.wait()
        self.assertEqual((code,done["state"],done["restore_operation_id"]),(0,"PRIVATE_STAGED",ack[1]["restore_operation_id"]))
        self.assertFalse(done["writer_authorized"])
        self.assertTrue(done["data_only"])
        self.assertEqual(done["final_selection_sha256"],digest(f.F))
        out=f.root/"work"/"installed-restores"/done["restored_private_volume"]
        with closing(sqlite3.connect((out/backup.DB).as_uri()+"?mode=ro&immutable=1",uri=True)) as b:
            self.assertEqual(b.execute("SELECT value FROM marker").fetchall(),[("distinct-cold-F",)])
            self.assertEqual(b.execute("PRAGMA integrity_check").fetchall(),[("ok",)])
            self.assertEqual(b.execute("PRAGMA foreign_key_check").fetchall(),[])
            self.assertEqual([list(r) for r in b.execute('SELECT * FROM "__EFMigrationsHistory" ORDER BY MigrationId')],dr_lab.HISTORY)
        self.assertEqual((out / backup.MEDIA / (dr_lab.KEY+".gif")).read_bytes(),dr_lab.GIF)
        self.assertEqual([x[1] for x in self.calls if x[0]=="restore"],[f.F["snapshot"]])
        self.assertEqual(self.cli(stage=True)[1]["state"],"PRIVATE_STAGED")
        self.assertEqual(sum(x[0]=="restore" for x in self.calls),1)
        self.untouched()
        # Live readback cannot advertise safe staging after tampering with a private artifact.
        (out/"unexpected").write_bytes(b"synthetic extra data")
        self.assertEqual(self.cli()[0],6)
        self.assertEqual(self.cli(stage=True)[0],6)
        self.assertEqual(sum(x[0]=="restore" for x in self.calls),1)

    def test_exact_actor_and_dedicated_entry_point_no_backup_override(self):
        f=self.base
        for extra,uid in ((("--backup-id",f.F["backup_id"]),None),((),1034),((),1035)):
            self.assertIn(self.cli(stage=True,uid=uid,extra=extra)[0],(2,3))
        self.assertEqual(self.cli(stage=True,rid="not-enrolled")[0],3)
        self.assertEqual(self.cli(stage=True,plan="0"*64)[0],3)
        typed={"protocol":PROTOCOL,"verb":"plan","payload":{"action":move.ACTION}}
        with self.assertRaises(Blocked):channel.dispatch(f.svc,typed,f.uid,{f.uid})
        typed={"protocol":PROTOCOL,"verb":"apply","payload":{"plan":{"action":move.ACTION},"request_id":"r","confirm":"a"*64}}
        with self.assertRaises(Blocked):channel.dispatch(f.svc,typed,f.uid,{f.uid})
        for it in ("restore-plan",):
            code,doc,_=f.cli(args=["--service","offsite",it,"--backup-id",f.F["backup_id"],"--json"])
            self.assertEqual(code,3,doc)
        self.assertEqual(self.calls,[])
        self.untouched()

    def test_revoked_authority_after_inventory_never_extracts_and_never_replays(self):
        f=self.base
        self.after_inventory=lambda:f.files.pop(claim.FINAL,None)
        self.assertEqual(self.cli(stage=True)[0],0)
        code,doc,_=self.wait()
        self.assertEqual((code,doc["state"]),(6,"RECOVERY_REQUIRED"))
        self.assertTrue(any(x[0]=="ls" for x in self.calls))
        self.assertFalse(any(x[0]=="restore" for x in self.calls))
        self.assertFalse((f.root/"work"/"installed-restores").exists())
        self.assertEqual(self.cli(stage=True)[0],6)
        self.untouched()

    def test_old_claim_without_a_separate_pinned_stage_grant_is_not_permission(self):
        f=self.base
        f.files.pop(move.GRANT)
        self.assertEqual(self.cli(stage=True)[0],3)
        self.issue_grant({"scope":"activate-writer"})
        self.assertEqual(self.cli(stage=True)[0],3)
        self.issue_grant({"claim_sha256":"e"*64})
        self.assertEqual(self.cli(stage=True)[0],3)
        self.issue_grant(signer="storage")
        self.assertEqual(self.cli(stage=True)[0],3)
        self.assertEqual(self.cli()[1]["state"],"CLAIM_RECORDED")
        self.assertEqual(self.calls,[])
        self.untouched()

    def test_concurrent_stage_submissions_share_one_stock_intent(self):
        f=self.base
        def submit(_):
            return move.stage(f.svc,f.uid,f.rid,f.pin)
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes=list(pool.map(submit,range(2)))
        self.assertEqual(len({o["restore_operation_id"] for o in outcomes}),1)
        self.assertEqual(self.wait()[1]["state"],"PRIVATE_STAGED")
        self.assertEqual(sum(x[0]=="restore" for x in self.calls),1)
        self.untouched()

    def test_exact_fresh_grant_replaced_during_restore_never_attests_or_replays(self):
        f=self.base
        self.after_inventory=lambda:self.issue_grant({"expires_at":f.z(18)})
        self.assertEqual(self.cli(stage=True)[0],0)
        code,doc,_=self.wait()
        self.assertEqual((code,doc["state"]),(6,"RECOVERY_REQUIRED"))
        self.assertTrue(any(x[0]=="ls" for x in self.calls))
        self.assertFalse(any(x[0]=="restore" for x in self.calls))
        self.issue_grant()
        self.assertEqual(self.cli(stage=True)[0],6)
        self.untouched()

    def test_expired_or_rebooted_claim_never_queues_first_effect(self):
        f=self.base
        self.clock=utc(f.z(25))
        self.assertEqual(self.cli(stage=True)[0],3)
        self.clock=utc(f.z(0))
        f.boot=claims.U(300)
        b=self.worker()
        self.assertEqual(self.cli(stage=True,svc=b)[0],3)
        self.assertEqual(self.cli(svc=b)[1]["state"],"CLAIM_RECORDED")
        self.assertEqual(self.calls,[])
        self.untouched()

    def test_no_ack_after_complete_receipt_can_reconcile_local_bytes_on_new_worker(self):
        f=self.base
        # The worker dies after writing and syncing the receipt, before it journals success.
        with patch.object(move.PrivateMoveRestore,"reconcile",side_effect=SystemExit("simulated worker exit")):
            self.assertEqual(self.cli(stage=True)[0],0)
            f.svc.close()  # waits for the in-flight task; no new operation
        self.assertTrue((f.folder/"stage-receipt.json").is_file())
        with f.svc.db() as db:
            from gfctl.core.op_pages import show
            self.assertEqual(show(db,self.op())["state"],"RUNNING")
        observed=list(self.calls)
        f.boot=claims.U(400)
        self.clock=utc(f.z(60))
        f.files.pop(claim.FINAL,None)
        reboot=self.worker()
        reboot.inspect_interrupted()
        self.assertEqual(self.cli(svc=reboot)[1]["state"],"PRIVATE_STAGED")
        self.assertEqual(self.cli(stage=True,svc=reboot)[1]["state"],"PRIVATE_STAGED")
        self.assertEqual(self.calls,observed)
        self.assertEqual(sum(x[0]=="restore" for x in self.calls),1)
        self.untouched()

    def test_unknown_after_materialization_without_receipt_never_restarts(self):
        f=self.base
        with patch.object(ib,"atomic_json",side_effect=SystemExit("simulated exit before durable receipt")):
            self.assertEqual(self.cli(stage=True)[0],0)
            f.svc.close()
        self.assertFalse((f.folder/"stage-receipt.json").exists())
        self.assertEqual(len(list((f.root/"work"/"installed-restores").iterdir())),1)
        reboot=self.worker()
        reboot.inspect_interrupted()
        self.assertEqual(self.cli(svc=reboot)[0],6)
        self.assertEqual(self.cli(stage=True,svc=reboot)[0],6)
        self.assertEqual(sum(x[0]=="restore" for x in self.calls),1)
        self.untouched()


if __name__=="__main__":unittest.main()
