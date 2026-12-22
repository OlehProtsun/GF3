"""Installed private claim contract. Protected enrollment is simulated; signatures and transport frames are real."""
import copy
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

from gfctl import PROTOCOL
from gfctl.adapters import channel, cold_selection_claim as target, cutover_authority as ca
from gfctl.adapters import host_fence_channel as fc, independent_restic as ir, installed_identity as ii, linux_lab
from gfctl.adapters.installed_backup import IndependentRecovery
from gfctl.cli import main
from gfctl.contracts import canonical, digest
from gfctl.core.lab import Blocked, Dependency, Recovery, create_lab
from gfctl.core.service_jobs import DurableService

def U(n):
    return str(uuid.UUID(int=n))


class Claim(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.folder=tempfile.TemporaryDirectory(prefix="gfctl-cold-claim-unit-")
        cls.addClassCleanup(cls.folder.cleanup)
        cls.keys_folder=Path(cls.folder.name)
        os.chmod(cls.keys_folder,0o700)
        cls.openssl=Path(shutil.which("openssl") or (r"C:\Program Files\Git\usr\bin\openssl.exe" if os.name=="nt" else "/usr/bin/openssl"))
        if not cls.openssl.is_file():raise RuntimeError("real OpenSSL signatures required")
        cls.pub={}
        for name in ("physical","storage"):
            key=cls.keys_folder/(name+".pem")
            subprocess.run([str(cls.openssl),"genpkey","-algorithm","ED25519","-out",str(key)],check=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            cls.pub[name]=subprocess.check_output([str(cls.openssl),"pkey","-in",str(key),"-pubout"],stderr=subprocess.PIPE)

    def signed(self,doc,role):
        raw=canonical(doc) if not isinstance(doc,bytes) else doc
        with tempfile.TemporaryDirectory(dir=self.keys_folder,prefix="sign-") as work:
            p=Path(work)/"bytes"
            p.write_bytes(raw)
            sig=subprocess.check_output([str(self.openssl),"pkeyutl","-sign","-rawin","-inkey",str(self.keys_folder/(role+".pem")),"-in",str(p)],stderr=subprocess.PIPE)
        return raw,sig

    def windows_verify(self,raw,sig,pem):
        with tempfile.TemporaryDirectory(dir=self.keys_folder,prefix="verify-") as work:
            parent=Path(work)
            p,s,k=(parent/x for x in ("bytes","sig","pem"))
            for path,buf in ((p,raw),(s,sig),(k,pem)):path.write_bytes(buf)
            z=subprocess.run([str(self.openssl),"pkeyutl","-verify","-rawin","-pubin","-inkey",str(k),"-in",str(p),"-sigfile",str(s)],
                             stdin=subprocess.DEVNULL,stderr=subprocess.PIPE,stdout=subprocess.PIPE)
            if z.returncode:raise Blocked("real OpenSSL could not verify these test bytes")

    def setUp(self):
        self.t=datetime.now(timezone.utc)
        self.z=lambda s:(self.t+timedelta(seconds=s)).isoformat()
        self.boot=U(30)
        self.uid=1033
        self.rid="lab-move-143"
        self.pin="7"*64
        self.parent=Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gfctl-claim-"))).resolve()
        self.root=create_lab(self.parent,host="lab-b")
        def row(n):
            return dict(host="lab-a" if n==1 else "lab-b",uuid=U(n),run=f"{n:032x}",installation_id=U(50+n),
                volume_id=f"vol-{n:032x}",image_digest="sha256:"+"1"*64,backup_manifest_sha256=f"{n:064x}",
                fence_authority="fence-"+"7"*32,receipt_sha256=f"{16+n:064x}")
        a,b=self.a,self.b=row(1),row(2)
        H=self.H=dict(format=1,run_id=b["run"],recovery_host=b["host"],recovery_vm_uuid=b["uuid"],storage_vm_uuid=U(9),
            storage_disk_uuid=U(10),repository_id="1"*64,source_host=a["host"],source_vm_uuid=a["uuid"],source_disk_uuid=U(11),
            source_instance="2"*32,backup_id="gf-"+"a"*32,snapshot="5"*64,manifest=b["backup_manifest_sha256"],release="e"*40,
            image_digest=a["image_digest"],captured_at=self.z(-70),backup_type="full-dr")
        self.F=dict(H,backup_id="gf-"+"b"*32,snapshot="8"*64,manifest="c"*64,captured_at=self.z(-8))
        driver="6"*64;epoch="3"*32
        self.adm=dict(kind="gfctl-disposable-cutover-admission-v1",scope="dispatch-only-no-writer-rights",driver_sha256=driver,
              authority=a["fence_authority"],epoch=epoch,source={k:a[k] for k in ca.ROW},destination={k:b[k] for k in ca.ROW},
              controls=list(ca.GATES),issued_at=self.z(-55),expires_at=self.z(130))
        adm,sig=self.signed(self.adm,"physical")
        self.res=dict(kind="gfctl-disposable-private-reservation/1",scope=target.SCOPE,request_id=self.rid,plan_sha256=self.pin,
            restore_uid=self.uid,destination_boot=self.boot,admission_sha256=ca.sha(adm),authority_epoch=epoch,rehearsal_sha256=digest(H),
            driver_sha256=driver,storage_key_sha256=ca.sha(self.pub["storage"]),source=a,destination=b,valid_from=self.z(-50),expires_at=self.z(100))
        self.files={ca.ADMISSION:adm,ca.SIGNATURE:sig,ca.PUBLIC_KEY:self.pub["physical"],target.STORAGE_KEY:self.pub["storage"]}
        original=ca.protected
        def read(p,limit=None):
            if p==target.RESERVATION:return canonical(self.res)
            if p in self.files:return self.files[p]
            if p==ca.OPENSSL and limit is None:return original(p)
            raise FileNotFoundError("missing a fixed trusted file")
        self.enterContext(patch.object(ca,"protected",side_effect=read))
        self.enterContext(patch.object(ir,"read_ticket",side_effect=lambda _:copy.deepcopy(self.H)))
        self.console=dict(host="lab-b",run=b["run"],uuid=b["uuid"],installation_id=b["installation_id"],
                          volume_id=b["volume_id"],restore_selection=self.H)
        self.enterContext(patch.object(ir,"trusted_json",side_effect=lambda p:copy.deepcopy(self.console) if p==ir.CONSOLE else self.fail("unexpected alternate console")))
        self.enterContext(patch.object(ii,"boot_id",side_effect=lambda:self.boot))
        if sys.platform=="win32":self.enterContext(patch.object(ca,"verify_bytes",side_effect=self.windows_verify))
        self.marker=dict(host_id="lab-b",environment="lab",adapter="installed-lab-service",legacy_executor="disabled",
                          run_id=b["run"],vm_uuid=b["uuid"],instance="e"*32,network="isolated-private")
        self.factory_calls=[]
        self.roles={self.uid:{"view","restore"},1034:{"view"},1035:{"view","restore"}}
        self.svc=self.service()
        self.folder=self.root/"work"/target.LEDGER

    def service(self):
        def factory(action,choice):
            self.factory_calls.append((action,choice))
            return IndependentRecovery(self.root,action=action,backup_id=choice)
        service=DurableService(self.root,factory=factory,identity=lambda _:copy.deepcopy(self.marker),boot_id=self.boot,
            authorize=lambda uid,role:role in self.roles.get(uid,set()),snapshot=lambda:{})
        self.addCleanup(service.close)
        return service

    def publish(self,change=None,storage_signer="storage"):
        pins=[]
        rid=self.res["request_id"];plan=self.res["plan_sha256"]
        ident=dict(request_id=rid,plan_digest=plan,source_uuid=self.a["uuid"],
             destination_uuid=self.b["uuid"],source_volume=self.a["volume_id"],destination_volume=self.b["volume_id"],
             fence_authority=self.a["fence_authority"],authority_epoch=self.res["authority_epoch"])
        facts=(dict(source_receipt_sha256=self.a["receipt_sha256"],destination_receipt_sha256=self.b["receipt_sha256"],
                    hardware_fence_ready=True,restore_role_enrolled=True,rehearsal_backup_id=self.H["backup_id"]),
               dict(storage_fence=fc.FENCE,delivery_fence=fc.FENCE,old_reboot_delivery=False),
               dict(source_disk_fenced=True,capture_source="physically-fenced-source",cold_snapshot_verified=True,
                    backup_manifest_sha256=self.F["manifest"],**{k:self.F[k] for k in ("backup_id","snapshot","repository_id",
                         "source_disk_uuid","storage_vm_uuid","storage_disk_uuid","source_instance","captured_at")}))
        for i,(p,s) in enumerate(target.CHAIN):
            ev=dict(ident,stage=fc.STAGES[i],previous_evidence_sha256=pins[-1] if pins else None,
                    observed_at=self.z((-35,-14,-6)[i]),observations={**fc.baseline_gates(self.F["manifest"])[i],**facts[i]})
            if change:change(i,ev)
            self.files[p],self.files[s]=self.signed(ev,"physical");pins.append(ca.sha(self.files[p]))
        doc={k:self.res[k] for k in target.COMMON}
        doc.update(kind="gfctl-disposable-final-selection/1",scope=target.SCOPE,source_fence_sha256=pins[1],
                   cold_point_sha256=pins[2],destination_volume=self.b["volume_id"],destination_installation=self.b["installation_id"],
                   issued_at=self.z(-2),expires_at=self.z(20),final_selection=self.F)
        if change:change(3,doc)
        self.files[target.FINAL],self.files[target.FINAL_SIG]=self.signed(doc,storage_signer)

    def verify(self):
        return target.verify(self.root,self.marker,self.boot,self.uid,self.rid,self.pin)

    def claim(self):
        return target.claim(self.svc,self.uid,self.rid,self.pin)

    def cli(self,verb=None,*,uid=None,extra=(),svc=None,args=None):
        peer=self.uid if uid is None else uid
        worker=svc or self.svc
        calls=[]
        def transport(op,payload=None):
            calls.append((op,payload))
            c,b=socket.socketpair()
            with c,b:
                channel.send_frame(c,{"protocol":PROTOCOL,"verb":op,"payload":payload or {}})
                with patch.object(linux_lab,"peer_uid",return_value=peer):
                    linux_lab.handle(b,worker,set(self.roles))
                try:return channel.read_frame(c)
                except ConnectionResetError as exc:raise Dependency("peer rejected before reading the frame") from exc
        stdin=StringIO("not read by either private claim command")
        if args is None:
            args=["--service","offsite",verb,"--request-id",self.rid,"--json"]
            if verb=="claim-private-move":args+=["--confirm",self.pin]
        out=StringIO()
        with patch.object(channel,"request",side_effect=transport),patch("sys.stdin",stdin),redirect_stdout(out),redirect_stderr(StringIO()):
            rc=main([*args,*extra])
        self.assertEqual(stdin.tell(),0)
        return rc,json.loads(out.getvalue()),calls

    def test_operator_claim_and_readback_at_cli_worker_boundary(self):
        self.publish()
        H=copy.deepcopy(self.H)
        code,doc,calls=self.cli("claim-private-move")
        self.assertEqual((code,doc["state"],doc["final_selection_sha256"]),(0,"CLAIM_RECORDED",digest(self.F)))
        self.assertEqual(calls,[("private-move-claim",{"request_id":self.rid,"plan_sha256":self.pin})])
        self.assertEqual(self.cli("claim-private-move")[0],6)
        self.svc.close()
        self.boot=U(99)  # worker/host reboot: the record remains visible, but is not a renewed grant
        code,out,calls=self.cli("private-move-status",svc=self.service())
        self.assertEqual((code,out["state"],out["destination_boot"]),(0,"CLAIM_RECORDED",U(30)))
        self.assertEqual(calls,[("private-move-status",{"request_id":self.rid})])
        self.assertIs(out["restore_dispatched"],False)
        self.assertIs(out["writer_authorized"],False)
        self.assertFalse({"backup_id","snapshot","signature","restore_uid","final_selection"} & out.keys())
        self.assertEqual(self.H,H)
        self.assertEqual(self.factory_calls,[])

    def test_generic_restore_cannot_resolve_claim_and_H_still_available(self):
        self.publish(); self.claim()
        original=self.H["backup_id"]
        with patch.object(IndependentRecovery,"profile",return_value=(self.parent/"restic","e"*64)),patch("gfctl.cli.small_stdin",side_effect=AssertionError):
            for bid,expected in ((self.F["backup_id"],3),(original,0)):
                # Execute the existing service plan path through the same actual CLI/framing.
                rc,res,calls=self.cli(args=["--service","offsite","restore-plan","--backup-id",bid,"--json"])
                self.assertEqual(rc,expected)
                self.assertEqual(calls,[("plan",{"action":"offsite-restore","backup_id":bid})])
                if not rc:self.assertEqual(res["plan"]["target"]["selection"],self.H)

    def test_cli_will_not_select_a_copy_fixture_socket_or_other_host(self):
        for extra in (("--backup-id",self.F["backup_id"]),("--host","lab-a"),("--lab",str(self.root)),("--from","lab-a")):
            with self.subTest(extra=extra):
                rc,_,calls=self.cli("claim-private-move",extra=extra)
                self.assertIn(rc,(2,3));self.assertEqual(calls,[])
        rc,_,calls=self.cli(args=["offsite","claim-private-move","--request-id",self.rid,"--json"])
        self.assertIn(rc,(2,3));self.assertEqual(calls,[])
        self.assertFalse(self.folder.exists())
        self.assertEqual(self.cli("private-move-status")[0],7)

    def test_other_viewer_and_other_restore_actor_cannot_claim_or_read(self):
        self.publish()
        for uid in (0,1034,1035):
            rc=self.cli("claim-private-move",uid=uid)[0]
            if uid==0:self.assertIn(rc,(3,4))
            else:self.assertEqual(rc,3)
        self.assertFalse(self.folder.exists())
        self.claim()
        for uid in (0,1034,1035):
            rc=self.cli("private-move-status",uid=uid)[0]
            if uid==0:self.assertIn(rc,(3,4))
            else:self.assertEqual(rc,3)
        with patch.dict(self.roles,{self.uid:{"view"}}):self.assertEqual(self.cli("private-move-status")[0],3)

    def test_wrong_request_scope_installation_or_approval_refused(self):
        for k,v in (("scope","activate-writer"),("extra",False),("destination_volume","vol-"+"9"*32),
                    ("destination_installation",U(100)),("request_id","move-2"),("plan_sha256","1"*64),
                    ("authority_epoch","a"*32),("admission_sha256","5"*64),("rehearsal_sha256","0"*64),
                    ("source_fence_sha256","f"*64),("cold_point_sha256","f"*64),("restore_uid",1035),
                    ("destination_boot",U(100))):
            with self.subTest(k=k):
                self.publish(change=lambda i,e:e.update({k:v}) if i==3 else None)
                with self.assertRaises(Blocked):self.verify()
        with self.assertRaises(Blocked):target.claim(self.svc,self.uid,self.rid,"0"*64)
        self.assertFalse(self.folder.exists())

    def test_wrong_or_incomplete_fence_refused(self):
        for i,k,v in ((0,"rehearsal_backup_id","gf-"+"9"*32),(0,"target_writable",True),(1,"old_delivery",True),
                      (1,"old_boot_fenced",False),(1,"storage_fence","transient"),(2,"cold_snapshot_verified",1),
                      (2,"source_quiesced",False),(2,"snapshot","f"*64)):
            with self.subTest(k=k):
                self.publish(change=lambda j,e:e["observations"].update({k:v}) if i==j else None)
                with self.assertRaises(Blocked):self.verify()
        self.publish(change=lambda i,e:e.update(previous_evidence_sha256="f"*64) if i==2 else None)
        with self.assertRaises(Blocked):self.verify()

    def test_changed_source_repository_or_non_distinct_full_copy_refused(self):
        for k,v in (("backup_type","regular-dr"),("source_vm_uuid",U(40)),("recovery_vm_uuid",U(42)),("release","0"*40),
                    ("repository_id","e"*64),("storage_disk_uuid",U(41)),("source_instance","f"*32),
                    ("manifest",self.H["manifest"]),("snapshot",self.H["snapshot"]),("backup_id",self.H["backup_id"])):
            with self.subTest(k=k),patch.dict(self.F,{k:v}):
                self.publish()
                with self.assertRaises(Blocked):self.verify()

    def test_clock_freshness_and_current_B_identity(self):
        for k,v in (("issued_at",self.z(-9)),("expires_at",self.z(-1)),("expires_at",self.z(60))):
            with self.subTest(k=k):
                self.publish(change=lambda i,e:e.update({k:v}) if i==3 else None)
                with self.assertRaises(Blocked):self.verify()
        with patch.dict(self.F,{"captured_at":self.z(-20)}):
            self.publish()
            with self.assertRaises(Blocked):self.verify()
        self.publish()
        with patch.dict(self.console,{"installation_id":U(777)}),self.assertRaises(Blocked):self.claim()
        with patch.dict(self.marker,{"host_id":"lab-a"}),self.assertRaises(Blocked):self.claim()
        with patch.object(target,"now",side_effect=[self.t,self.t+timedelta(seconds=30)]),self.assertRaises(Blocked):self.claim()
        self.boot=U(99)
        with self.assertRaises(Blocked):target.claim(self.service(),self.uid,self.rid,self.pin)
        self.assertFalse(self.folder.exists())

    def test_independent_real_signatures_and_recovery_key_separation(self):
        self.publish(storage_signer="physical")
        with self.assertRaises(Blocked):self.verify()
        with patch.dict(self.res,{"storage_key_sha256":ca.sha(self.pub["physical"])}),patch.dict(self.files,{target.STORAGE_KEY:self.pub["physical"]}):
            with self.assertRaises(Blocked):self.verify()
        self.publish()
        sig=self.files[target.FINAL_SIG]
        with patch.dict(self.files,{target.FINAL_SIG:bytes([sig[0]^1])+sig[1:]}):
            with self.assertRaises(Blocked):self.verify()
        wrong=self.signed(self.files[target.CHAIN[1][0]],"storage")
        with patch.dict(self.files,{target.CHAIN[1][1]:wrong[1]}):
            with self.assertRaises(Blocked):self.verify()
        duplicate=self.files[target.FINAL][:-1]+b',"scope":"private-restore-claim-only-no-writer"}'
        raw,sig=self.signed(duplicate,"storage")
        with patch.dict(self.files,{target.FINAL:raw,target.FINAL_SIG:sig}):
            with self.assertRaises(Blocked):self.verify()

    def test_revocation_after_verification_and_busy_worker_never_claim(self):
        self.publish()
        read=ca.protected.side_effect
        seen=[]
        def changed(path,limit=None):
            if path==target.FINAL:
                seen.append(path)
                if len(seen)==2:raise FileNotFoundError("independent selection withdrawn")
            return read(path,limit)
        with patch.object(ca,"protected",side_effect=changed),self.assertRaises(Blocked):self.claim()
        self.assertEqual(len(seen),2)
        with patch.object(self.svc,"quarantined",True),self.assertRaises(Recovery):self.claim()
        with patch.object(self.svc,"unresolved",return_value=["offsite-restore"]),self.assertRaises(Recovery):self.claim()
        self.assertFalse(self.folder.exists())

    def test_concurrent_single_private_latch_and_no_later_new_request(self):
        self.publish()
        def attempt(_):
            try:return self.claim()["state"]
            except Recovery:return "RECOVERY"
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(attempt,range(2))),["CLAIM_RECORDED","RECOVERY"])
        other,new="move-two","e"*64
        with patch.dict(self.res,{"request_id":other,"plan_sha256":new}):
            self.publish()
            with self.assertRaises(Recovery):target.claim(self.svc,self.uid,other,new)
            with self.assertRaises(Blocked):target.status(self.svc,self.uid,other)
        self.assertEqual(target.status(self.svc,self.uid,self.rid)["state"],"CLAIM_RECORDED")

    def test_interrupted_receipt_owner_needs_readback_no_replay(self):
        self.publish()
        with patch.object(target,"atomic_json",side_effect=OSError("interrupted")),self.assertRaises(Recovery):self.claim()
        self.assertTrue(self.folder.is_dir())
        self.assertFalse((self.folder/"receipt.json").exists())
        self.assertEqual(self.cli("private-move-status",svc=self.service())[0],6)
        self.assertEqual(self.cli("claim-private-move")[0],6)
        self.assertEqual(self.factory_calls,[])


if __name__=="__main__":unittest.main()
