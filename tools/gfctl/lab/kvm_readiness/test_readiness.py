"""Synthetic SQLite/GIF and a real private mount namespace; never a cutover or a native A/B substitute."""
from contextlib import closing,redirect_stdout
from datetime import datetime, timedelta, timezone
import hashlib
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

here=Path(__file__).resolve().parent
sys.path.insert(0,str(here.parent/"kvm_staging"))
sys.path.insert(0,str(here))
wheel=Path(os.environ["GFCTL_READINESS_TEST_WHEEL"]).resolve(strict=True)
pin="f8b6baf131346d78adca8694947274c5bbaaedc495e27f67b583ff3d2039b3da"
assert hashlib.sha256(wheel.read_bytes()).hexdigest()==pin
sys.path.insert(0,str(wheel))
import readiness as r
import controller_readiness as ctrl
import wire as w
from gfctl.adapters import cold_selection_claim as claim, cutover_authority as ca
from gfctl.adapters.private_move_restore import ref_from
from gfctl.contracts import canonical,digest
from gfctl.core import backup
from gfctl.core.lab import Blocked,Recovery


class Readiness(unittest.TestCase):
    def setUp(self):
        old_umask=os.umask(0o077);self.addCleanup(os.umask,old_umask)
        td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup);self.p=Path(td.name).resolve()
        self.work=self.p/"work";self.work.mkdir(mode=0o700)
        self.files=[];pub=[]
        for i in ("physical","storage","promotion"):
            key=self.p/(i+".pem")
            subprocess.run(["/usr/bin/openssl","genpkey","-algorithm","ED25519","-out",str(key)],check=True,capture_output=True)
            self.files.append(key)
            pub.append(subprocess.check_output(["/usr/bin/openssl","pkey","-in",str(key),"-pubout"]))
        self.keys=r.Authorities(*pub)
        # This Dot's parent namespace remaps the verified OS openssl owner.
        # The test still runs stock memfd seals and real native Ed25519 verification.
        # No product/fixture code relaxes protected owner checks.
        if ca.OPENSSL.stat().st_uid!=0:
            protected=ca.protected
            self.enterContext(patch.object(ca,"protected",side_effect=lambda p,*lim: p if p==ca.OPENSSL else protected(p,*lim)))
        self.primary=self.p/"old-primary.sqlite"
        with closing(sqlite3.connect(self.primary)) as db:
            db.execute("CREATE TABLE old_primary(x)")
            db.execute("INSERT INTO old_primary VALUES ('never replace')")
            db.commit()
        self.boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        self.create_materialized()
        self.hreceipt=self.work/"installed-independent-recovery.json"
        self.hreceipt.write_bytes(canonical(self.hdoc))
        self.params={"work":self.work,"wheel":wheel,"wheel_pin":pin,"primary":self.primary,
                     "rehearsal_receipt":self.hreceipt,"record":self.record,"receipt":self.receipt,
                     "status":self.status,"rehearsal":self.h,"keys":self.keys}
        self.bind=r.binding(self.record,self.receipt,self.status,self.h,self.boot)

    def create_materialized(self):
        src=self.p/"synthetic-only";src.mkdir(mode=0o700)
        media=src/backup.MEDIA;media.mkdir(mode=0o700)
        pic="a"*32
        (media/(pic+".gif")).write_bytes(b"GIF89a"+"x".encode()*36)
        with closing(sqlite3.connect(src/backup.DB)) as db:
            db.executescript('CREATE TABLE "__EFMigrationsHistory" (MigrationId TEXT PRIMARY KEY, ProductVersion TEXT); CREATE TABLE communication_message (title TEXT, gif_attachment_json TEXT);')
            db.executemany('INSERT INTO "__EFMigrationsHistory" VALUES (?,?)',[(f"203001010000{i:02d}_LABOnly","10.0") for i in range(90)])
            db.execute('INSERT INTO communication_message VALUES (?,?)',("synthetic readiness",json.dumps({"Key":pic,"Size":42})))
            db.commit()
        vault=self.p/"vault";vault.mkdir(mode=0o700)
        self.op="a"*32
        parent=self.work/"installed-restores";parent.mkdir(mode=0o700)
        raw=self.work/"installed-move-private-restic"/"restores";raw.mkdir(mode=0o700,parents=True)
        release="3"*40;image="sha256:"+"4"*64
        art=backup.capture(vault,src/backup.DB,release=release,image_digest=image,kind="full-dr")
        f=backup.verify(art)
        self.bundle=raw/("drill-"+self.op);shutil.copytree(art,self.bundle)
        sha=backup.manifest_digest(art)
        self.output=backup.materialize(self.bundle,parent,"private-move-"+self.op,expected_digest=sha)
        one="11111111-1111-1111-1111-111111111111";two=one.replace("1","2");three=one.replace("1","3")
        self.final={"format":1,"run_id":"5"*32,"recovery_host":"lab-b","recovery_vm_uuid":two,"source_vm_uuid":one,
                    "source_host":"lab-a","source_instance":"7"*32,"source_disk_uuid":three,"repository_id":"6"*64,
                    "storage_vm_uuid":one.replace("1","4"),"storage_disk_uuid":one.replace("1","5"),
                    "backup_id":f["backup_id"],"manifest":sha,"snapshot":"8"*64,"backup_type":"full-dr","release":release,
                    "image_digest":image,"captured_at":f["captured_at"]}
        with closing(sqlite3.connect(src/backup.DB)) as db:
            db.execute("UPDATE communication_message SET title='immutable rehearsal H'")
            db.commit()
        h_art=backup.capture(vault,src/backup.DB,release=release,image_digest=image,kind="full-dr")
        h=backup.verify(h_art)
        hx="9"*32
        h_raw=self.work/"installed-restic"/"restores";h_raw.mkdir(mode=0o700,parents=True)
        h_bundle=h_raw/("drill-"+hx);shutil.copytree(h_art,h_bundle)
        h_sha=backup.manifest_digest(h_art)
        self.hvolume=backup.materialize(h_bundle,parent,"independent-"+hx,expected_digest=h_sha)
        self.h=self.final | {"backup_id":h["backup_id"],"manifest":h_sha,"snapshot":"7"*64,"captured_at":h["captured_at"]}
        self.hdoc={"operation":hx,"target":{"selection":self.h},
                   "evidence":{"stage":"VERIFIED","application_started":False,"manifest":h_sha,
                               "snapshot":self.h["snapshot"],"private_volume":self.hvolume.name}}
        now=datetime.now(timezone.utc)
        self.record={"kind":claim.RECORD_KIND,"request_id":"native-stage-"+"a"*32,"plan_sha256":"a"*64,"authority_epoch":"b"*32,
                     "rehearsal_sha256":digest(self.h),"final_selection_sha256":digest(self.final),"source_fence_sha256":"c"*64,
                     "cold_point_sha256":"d"*64,"review_sha256":"e"*64,"restore_uid":1001,"destination_boot":self.boot,
                     "destination_installation":two,"destination_volume":"vol-"+"2"*32,"run_id":self.final["run_id"],
                     "recorded_at":now.isoformat(),"expires_at":(now+timedelta(seconds=25)).isoformat()}
        self.receipt={"operation":self.op,"target":{"host_id":"lab-b","state":"stage-verified-final-to-fresh-private-volume",
                      "selection":self.final,"manifest":sha,"backup_id":self.final["backup_id"],"repository":self.final["repository_id"],
                      "private_claim":ref_from(self.record,"f"*64)},
                      "evidence":{"stage":"VERIFIED","full_media":True,"application_started":False,"external_offsite":False,
                      "independent_lab_disk":True,"restore_tested":False,"backup":f["backup_id"],"snapshot":self.final["snapshot"],
                      "manifest":sha,"private_volume":self.output.name,"files":len(f["files"]),"bytes":sum(x["size"] for x in f["files"])}}
        self.status={"state":"PRIVATE_STAGED","restore_dispatched":True,"writer_authorized":False,"data_only":True,
                     "restore_operation_id":self.op,"restored_private_volume":self.output.name,
                     "restore_event_sha256":"3"*64,"restore_receipt_sha256":digest(self.receipt)}

    def signed(self,raw,key):
        p=self.p/(hashlib.sha256(raw).hexdigest()+".json")
        p.write_bytes(raw)
        return subprocess.check_output(["/usr/bin/openssl","pkeyutl","-sign","-rawin","-inkey",str(self.files[key]),"-in",str(p)])

    def permit(self,*,fence=None,grant=None,issuer=2):
        t=datetime.now(timezone.utc)
        F={"kind":r.FENCE,"scope":r.SCOPE,"binding_sha256":digest(self.bind),"observed_at":(t-timedelta(seconds=1)).isoformat(),
           "observations":r.OBSERVED}
        fb=canonical(F|dict(fence or {}))
        G={"kind":r.GRANT,"scope":r.SCOPE,"binding":self.bind,"fence_sha256":ca.sha(fb),
           "issued_at":t.isoformat(),"expires_at":(t+timedelta(seconds=20)).isoformat()}
        gb=canonical(G|dict(grant or {}))
        return {"fence":fb,"fence_sig":self.signed(fb,0),"grant":gb,"grant_sig":self.signed(gb,issuer)}

    def call(self,extras=None,params=None):
        return r.qualify(**(self.params|dict(params or {})),**(extras if extras is not None else self.permit()))

    def test_native_readonly_mount_and_one_shot_historical_readback(self):
        old=r.fingerprint(self.primary); h=r.fingerprint(self.hreceipt); hv=r.fingerprint(self.hvolume/backup.DB)
        new=r.fingerprint(self.output/backup.DB)
        x=self.call()
        self.assertTrue(x["read_only_mount"] and x["database_verified"] and x["media_verified"])
        self.assertEqual(x["files"],2)
        self.assertFalse(any(x[k] for k in ("writer_lease","application_activated","dest_route_released","stock_stage3","app_private_smoke","mount_retained","complete_D05")))
        self.assertEqual((r.fingerprint(self.primary),r.fingerprint(self.hreceipt),r.fingerprint(self.output/backup.DB)),(old,h,new))
        self.assertEqual(r.fingerprint(self.hvolume/backup.DB),hv)
        self.assertFalse(any((self.work/r.LATCH/"view").iterdir())) # Not mounted in the parent at all.
        with self.assertRaises(Recovery): self.call()
        with patch.object(r,"prove_mount",side_effect=AssertionError("not a historical action")):
            self.assertEqual(r.historical(self.work),x|{"historical_only":True})

    def test_unsigned_wrong_purpose_and_key_never_create_latch(self):
        for bad in (self.permit(issuer=0),self.permit(issuer=1), self.permit(grant={"scope":"activate-writer"}),
                    self.permit(fence={"observations":r.OBSERVED|{"source_powered_off":False}}),
                    self.permit(fence={"observations":r.OBSERVED|{"delivery_count":True}}),
                    self.permit(grant={"binding":self.bind|{"restore_receipt_sha256":"1"*64}}),
                    self.permit(grant={"binding":self.bind|{"destination_boot":"12345678-2222-2222-2222-222222222222"}}),
                    self.permit(grant={"binding":self.bind|{"authority_epoch":"5"*32}}),
                    self.permit(grant={"fence_sha256":"1"*64})):
            with self.subTest(bad_sha=ca.sha(bad["grant"])), self.assertRaises(Blocked): self.call(bad)
            self.assertFalse((self.work/r.LATCH).exists())

    def test_time_and_same_key_refused(self):
        old=(datetime.now(timezone.utc)-timedelta(seconds=50)).isoformat()
        with self.assertRaises(Blocked):self.call(self.permit(fence={"observed_at":old}))
        with self.assertRaises(Blocked):self.call(self.permit(grant={"issued_at":old}))
        dup=r.Authorities(self.keys.site,self.keys.storage,self.keys.site)
        with self.assertRaises(Blocked):self.call(params={"keys":dup})
        self.assertFalse((self.work/r.LATCH).exists())

    def test_native_purpose_binds_root_baseline_and_actor_status(self):
        native=self.bind|{"status_sha256":"1"*64,"baseline_sha256":"2"*64}
        t=datetime.now(timezone.utc)
        f=canonical({"kind":r.FENCE,"scope":r.NATIVE_SCOPE,"binding_sha256":digest(native),
                     "observations":r.OBSERVED,"observed_at":t.isoformat()})
        g=canonical({"kind":r.GRANT,"scope":r.NATIVE_SCOPE,"binding":native,"fence_sha256":ca.sha(f),
                     "issued_at":t.isoformat(),"expires_at":(t+timedelta(seconds=29)).isoformat()})
        fs,gs=self.signed(f,0),self.signed(g,2)
        expected={"binding_sha256":digest(native),"physical_fence_sha256":ca.sha(f),"promotion_grant_sha256":ca.sha(g)}
        self.assertEqual(r.admitted(native,f,fs,g,gs,self.keys,t,native=True),expected)
        for field in ("status_sha256","baseline_sha256"):
            with self.assertRaises(Blocked):r.admitted(native|{field:"3"*64},f,fs,g,gs,self.keys,t,native=True)
        with self.assertRaises(Blocked):r.admitted(self.bind,f,fs,g,gs,self.keys,t)
        with self.assertRaises(Blocked):r.admitted(native,f,fs,g,gs,self.keys,t)
        with self.assertRaises(Blocked):r.admitted(native,f,fs,g,gs,self.keys,t+timedelta(seconds=31),native=True)

    def peer_placeholders(self):
        def require(ok,message):
            if not ok: raise Blocked(message)
        a=SimpleNamespace(vm=self.bind["source_vm_uuid"],disk=self.bind["source_disk_uuid"],role="a")
        b=SimpleNamespace(vm=self.bind["destination_vm_uuid"],role="b")
        c=SimpleNamespace(vm=self.final["storage_vm_uuid"],disk=self.final["storage_disk_uuid"],role="storage")
        return SimpleNamespace(require=require),a,b,c

    def test_controller_fixed_order_one_positive_and_no_app_commands(self):
        k,a,b,c=self.peer_placeholders()
        rid=self.bind["request_id"];op=self.op
        bound=self.bind|{"status_sha256":digest(self.status),"baseline_sha256":"a"*64}
        view={"binding":bound,"files":2}
        proof={"binding_sha256":digest(bound),"inactive_receipt_sha256":"4"*64,"files":2}
        verbs=[];ssh=[]
        def fixed_ssh(cmd,*,check,timeout):
            ssh.append(cmd)
            self.assertEqual(cmd,"sudo -n systemctl restart gfctl-lab.service")
            return SimpleNamespace(returncode=0)
        b.ssh=fixed_ssh
        def see(vm,verb,request=None,*,allow_policy=False):
            verbs.append((vm.role,verb,allow_policy))
            if verb=="inactive-view":return view
            if verb=="inactive-key":return {"promotion_public":w.encode(self.keys.promotion)}
            if verb=="inactive-enroll":
                raw=w.decoded(request["enrollment"],16384)
                ca.verify_bytes(raw,w.decoded(request["signature"],64),self.keys.site)
                return {"enrolled":True,"key_sha256":ca.sha(self.keys.promotion),"binding_sha256":digest(bound)}
            if verb=="inactive-authorize":
                fw=w.decoded(request["fence"],16384)
                ca.verify_bytes(fw,w.decoded(request["fence_sig"],64),self.keys.site)
                t=datetime.now(timezone.utc)
                raw=canonical({"kind":r.GRANT,"scope":r.NATIVE_SCOPE,"binding":bound,"fence_sha256":ca.sha(fw),
                               "issued_at":t.isoformat(),"expires_at":(t+timedelta(seconds=15)).isoformat()})
                return {"grant":w.encode(raw),"grant_sig":w.encode(self.signed(raw,2))}
            if verb=="inactive-probe" and allow_policy:
                self.assertEqual(ca.unique_json(w.decoded(request["grant"],16384))["scope"],"no-readiness-permission")
                return None
            self.assertIn(verb,("inactive-probe","inactive-history"))
            return proof
        # These are process/route/SSH doubles only. Real signatures above and
        # real local namespace mount are exercised separately in this suite.
        with patch.object(ctrl,"guest",side_effect=lambda k,w,*a,**kw:see(*a,**kw)), patch.object(ctrl,"current_fence") as fence, redirect_stdout(StringIO()) as stream:
            ctrl.run(k,w,a,b,c,SimpleNamespace(pub=self.keys.site,sign=lambda raw:self.signed(raw,0)),
                     rid,{},None,self.status,{"writer":False,"delivery_runtime":False},
                     lambda who,command,key:self.status,lambda who,key,operation:self.status)
        self.assertEqual(verbs.count(("b","inactive-probe",False)),1)
        self.assertEqual(verbs.count(("b","inactive-probe",True)),1)
        self.assertEqual(verbs.count(("storage","inactive-authorize",False)),1)
        self.assertLess(verbs.index(("b","inactive-probe",True)),verbs.index(("storage","inactive-authorize",False)))
        self.assertEqual(ssh,["sudo -n systemctl restart gfctl-lab.service"])
        self.assertGreaterEqual(fence.call_count,4)
        receipt=json.loads(stream.getvalue().split("GFCTL_D05_NATIVE_INACTIVE_RECEIPT ",1)[1])
        self.assertFalse(any(receipt[k] for k in ("writer_lease","application_activated","route_released","stock_stage3","complete_D05")))

    def test_actor_status_disagreement_aborts_before_enrollment(self):
        k,a,b,c=self.peer_placeholders()
        stale=self.bind|{"status_sha256":"8"*64,"baseline_sha256":"a"*64}
        with patch.object(ctrl,"guest",return_value={"binding":stale,"files":2}) as guest, self.assertRaises(Blocked):
            ctrl.run(k,w,a,b,c,None,self.bind["request_id"],{},None,self.status,{},None,None)
        self.assertEqual(guest.call_count,1)
        self.assertEqual(guest.call_args.args[3],"inactive-view")

    def test_h_ticket_and_staged_status_must_be_exact(self):
        for bad in ({"rehearsal":self.final},{"record":self.record|{"destination_boot":"11111111-1111-1111-1111-111111111111"}},
                    {"status":self.status|{"writer_authorized":True}},{"status":self.status|{"restore_receipt_sha256":"2"*64}}):
            with self.subTest(bad=tuple(bad)), self.assertRaises(Blocked):self.call(params=bad)
        self.assertFalse((self.work/r.LATCH).exists())

    def test_real_corrupt_media_refusal_leaves_no_replayable_intent(self):
        p=next((self.output/backup.MEDIA).iterdir())
        p.write_bytes(p.read_bytes()+b"x")
        old=r.fingerprint(self.primary)
        with self.assertRaises(Recovery):self.call()
        self.assertTrue((self.work/r.LATCH/"intent.json").is_file())
        self.assertFalse((self.work/r.LATCH/"receipt.json").exists())
        self.assertFalse(any((self.work/r.LATCH/"view").iterdir()))
        self.assertEqual(r.fingerprint(self.primary),old)
        with self.assertRaises(Recovery):self.call()


if __name__=="__main__":
    unittest.main()
