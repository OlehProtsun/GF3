"""Controller integration; authority/SSH/Restic transport are substitutes, NOT hardware/D04/D05 evidence."""
from contextlib import closing,contextmanager
from datetime import datetime,timedelta,timezone
from io import StringIO
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch,Mock
import uuid

import wheel_backend
from gfctl.adapters import host_dispatch,channel,cutover_authority,host_fence_channel as fence,host_operations as driver
from gfctl.adapters import installed_identity,installed_backup,qualified_hosts as hosts,host_restore_peer as peer
from gfctl.cli import execute,parser
from gfctl.cli.host_flow import make
from gfctl.contracts import canonical,digest
from gfctl.core import backup
from gfctl.core.backup_fs import mkdir
from gfctl.core.dr_lab import fixture,KEY,GIF
from gfctl.core.lab import Blocked,Recovery,atomic_json,create_lab
from gfctl.core.service_jobs import DurableService
from tests.test_public_host_commands import sample
from pipeline.build_host_driver import build


def now():return datetime.now(timezone.utc).isoformat()


class InstalledCLI:
    """Replace SSH and the socket carrier; preserve actual operator CLI, peer role, service job and SQLite."""
    def __init__(self,test):
        self.test=test;self.calls=[];self.selection={};self.repo=Mock()
        t=test;r=self.root=create_lab(t.root,host="lab-b"); b=t.proofs["lab-b"]
        profile={"root":str(r),"host_id":"lab-b","instance":"b"*32,"run_id":b["run"],"vm_uuid":b["uuid"],
                 "machine_id":"c"*32,"isolated":True,"operator_console":True,"v1_disabled":True}
        t.enterContext(patch.object(installed_identity,"guest",return_value=profile))
        atomic_json(r/".gfctl-lab.json",installed_identity.expected_marker(profile))
        self.repo.lab=mkdir(r/"work","installed-restic");mkdir(self.repo.lab,"restores")
        t.enterContext(patch("gfctl.adapters.independent_restic.read_ticket",side_effect=lambda _:self.selection))
        t.enterContext(patch.object(installed_backup.IndependentRecovery,"profile",return_value=(r/"test-binary","a"*64)))
        t.enterContext(patch.object(installed_backup.IndependentRecovery,"_repo",return_value=self.repo))
        self.repo.check_selected.side_effect=lambda sel:backup.verify(self.bundle,sel["manifest"])
        def extract(args):
            t.assertEqual(args[:3],["restore",self.selection["snapshot"],"--target"])
            t.assertEqual(args[-1],"--verify");shutil.copytree(self.bundle,Path(args[3]),dirs_exist_ok=True);return ""
        self.repo._exec.side_effect=extract
        factory=lambda action,sel:installed_backup.installed_backend(r,action,backup_id=sel)
        self.service=DurableService(r,factory=factory,identity=installed_identity.identity,boot_id="test-boot",
            authorize=lambda uid,role:uid==1103 and role in {"view","restore"},snapshot=lambda:None)
        t.addCleanup(self.service.close)
        self.vault=mkdir(t.root,"storage");self.source=mkdir(t.root,"synthetic-source")
        t.enterContext(fixture(self.source))
        self.capture()

    def capture(self):
        a,b=self.test.proofs["lab-a"],self.test.proofs["lab-b"]
        self.bundle=backup.capture(self.vault,self.source/backup.DB,release="f"*40,image_digest=a["image_digest"])
        sig=backup.manifest_digest(self.bundle);manifest=backup.verify(self.bundle,sig)
        self.selection={"format":1,"run_id":b["run"],"backup_id":self.bundle.name,"snapshot":sig,"manifest":sig,"repository_id":"e"*64,
              "recovery_host":b["host"],"recovery_vm_uuid":b["uuid"],"source_host":a["host"],"source_vm_uuid":a["uuid"],
              "storage_vm_uuid":str(uuid.UUID(int=6)),"storage_disk_uuid":str(uuid.UUID(int=7)),
              "source_disk_uuid":str(uuid.UUID(int=8)),"source_instance":"1"*32,"image_digest":a["image_digest"],
              "release":"f"*40,"captured_at":manifest["captured_at"],"backup_type":"regular-dr"}
        return self.selection

    def call(self,verb,*,copy=None,request=None,pin=None,payload=None):
        self.calls.append(verb)
        argv=peer.command(verb,copy=copy,request=request,pin=pin)
        self.test.assertEqual(argv[0],"/usr/local/bin/gfctl-v2", "never call a reserved legacy writer")
        def framed(op,body=None):
            return channel.dispatch(self.service,{"protocol":2,"verb":op,"payload":body or {}},1103,{1103})
        with patch("gfctl.cli.service_call",side_effect=framed),patch("sys.stdin",StringIO(json.dumps(payload))):
            out,rc=execute(parser().parse_args(["--service",*argv[1:]]))
            self.test.assertEqual(rc,0,out)
            return out


class ControllerFixture:
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gfctl-controller-unit-"))).resolve()
        self.proofs={h:sample(h) for h in ("lab-a","lab-b")};self.hit=[]
        self.peer=InstalledCLI(self)
        self.proofs["lab-b"]["backup_manifest_sha256"]=self.peer.selection["manifest"]
        for h,p in self.proofs.items():
            folder=mkdir(self.root,h);atomic_json(folder/"proof.json",p)
        self.configure_authority()
        self.argv=["migrate","--from","lab-a","--to","lab-b","--controller-dir",str(self.root)]
        self.plan=make(parser().parse_args(self.argv));self.rid="test-move"
        self.pin=self.plan["consent"]["review_digest"]
        self.change=None

    def exchange(self,request):
        i=len(self.hit);self.hit.append(request["action"]);stage=fence.STAGES[i]
        self.assertEqual(request["stage"],stage)
        installed=request["installed_restore"];point=request["final_point"]
        manifest=point.get("backup_manifest_sha256")
        facts=fence.baseline_gates(manifest)[i]
        if i==0: facts.update(source_receipt_sha256=request["source_receipt_sha256"],destination_receipt_sha256=request["destination_receipt_sha256"],
                  hardware_fence_ready=True,restore_role_enrolled=True,rehearsal_backup_id=self.peer.selection["backup_id"])
        if i==1:facts.update(storage_fence=fence.FENCE,delivery_fence=fence.FENCE,old_reboot_delivery=False)
        if i==2:
            fresh=self.peer.capture()
            facts.update({k:fresh[k] for k in ("backup_id","snapshot","repository_id","captured_at","source_disk_uuid",
                                               "storage_vm_uuid","storage_disk_uuid","source_instance")})
            facts.update(backup_manifest_sha256=fresh["manifest"],source_disk_fenced=True,capture_source="physically-fenced-source",
                         cold_snapshot_verified=True)
        if i==3:facts.update(installed,target_writable=False,target_delivery=False,selected_volume_is_staged_primary=True,app_private_smoke=True,outbox_held=True)
        if i==4:facts.update(reboot_delivery=False,old_boot_fenced=True,storage_fence=fence.FENCE,delivery_fence=fence.FENCE)
        if i==5:facts.update(old_writable=False,old_delivery=False,old_boot_fenced=True,target_delivery=False,storage_fence=fence.FENCE,
                             delivery_fence=fence.FENCE,restore_event_sha256=installed["restore_event_sha256"])
        if i==6:facts.update(old_delivery=False,old_boot_fenced=True,only_destination_has_writer_lease=True,restore_event_sha256=installed["restore_event_sha256"])
        if i==7:facts.update(old_route_delivery=False,source_remains_physically_fenced=True,reboot_delivery=False,delivery_sink="isolated-receipt-only",
                             restore_event_sha256=installed["restore_event_sha256"])
        doc={k:request[k] for k in ("request_id","plan_digest","source_uuid","destination_uuid","source_volume","destination_volume",
                                    "fence_authority","authority_epoch","previous_evidence_sha256","stage")}
        doc.update(observations=facts,observed_at=now())
        return self.attest(i,doc)

    def apply(self):
        # Public approval and durable host claims are real; replace only Linux site admission/physical dispatch.
        def dispatch(root,doc,rid,*,recheck):
            return hosts.once(self.root,rid,self.pin,["lab-a","lab-b"],recheck,
                              lambda:driver.drive(self.root,rid,doc,self.peer,exchange=self.exchange))
        with patch.object(hosts,"apply",side_effect=dispatch),patch("sys.stdin",StringIO(json.dumps(self.plan))):
            return execute(parser().parse_args([*self.argv,"--apply","--request-id",self.rid,"--confirm",self.pin]))[0]


class Controller(ControllerFixture,unittest.TestCase):
    def configure_authority(self):
        self.adm={"authority_epoch":"1"*32,"authority_key_sha256":"a"*64,"admission_sha256":"c"*64,
                  "expires_at":(datetime.now(timezone.utc)+timedelta(seconds=150)).isoformat()}
        self.enterContext(patch.object(hosts,"move_admission",return_value=self.adm))
        self.enterContext(patch.object(cutover_authority,"verify_stage",side_effect=self.verify))

    def verify(self,raw,sig,adm):
        self.assertEqual(adm,self.adm)
        if sig!=b"s"*64: raise Blocked("no independent signature")

    def attest(self,i,doc):
        sig=b"s"*64
        if self.change: sig=self.change(i,doc,sig)
        return canonical(doc),sig

    def test_public_move_drives_actual_installed_restore_role_and_materializes_wal_and_media(self):
        ans=self.apply()
        self.assertEqual(ans["status"],"migrated");self.assertEqual(self.hit,list(fence.ACTIONS))
        self.assertEqual(self.peer.calls.count("submit"),1);self.assertEqual(self.peer.calls.count("plan"),2)
        evidence=self.root/"host-evidence"/self.rid
        info=json.loads((evidence/"installed-restore.json").read_text())
        restored=self.peer.root/"work"/"installed-restores"/info["restored_private_volume"]
        with closing(sqlite3.connect((restored/backup.DB).as_uri()+"?mode=ro",uri=True)) as db:
            self.assertEqual(db.execute("SELECT value FROM marker").fetchone()[0],"synthetic-committed-in-WAL")
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0],"ok")
        self.assertEqual((restored/backup.MEDIA/(KEY+".gif")).read_bytes(),GIF)
        self.assertEqual(len(ans["checkpoints"]),8)
        self.assertEqual(self.apply(),ans);self.assertEqual(len(self.hit),8)
        self.assertEqual(self.peer.repo._exec.call_count,1)
        with patch.object(hosts,"observe",side_effect=AssertionError("reattach must not request a new plan")):
            out,rc=execute(parser().parse_args([*self.argv,"--request-id",self.rid]))
            self.assertEqual(rc,0);self.assertEqual(out["state"],"VERIFIED_COMPLETED")
            self.assertEqual(len(out["verified_checkpoints"]),8)
            self.assertEqual(out["locked_hosts"],[])
        self.assertEqual(host_dispatch.finish(self.root,self.plan,self.rid,ans),ans)
        with self.assertRaises(Blocked):host_dispatch.status(self.root,self.rid,"lab-b","lab-a")

    def test_unreachable_real_installed_restore_role_stops_before_source_fence(self):
        with patch.object(self.peer,"call",side_effect=ConnectionRefusedError()):
            with self.assertRaises(Recovery): self.apply()
        self.assertEqual(self.hit,[fence.ACTIONS[0]])

    def test_false_source_fence_never_attempts_restore_or_target_release(self):
        def change(i,d,s):
            if i==1:d["observations"]["old_delivery"]=True
            return s
        self.change=change
        with self.assertRaises(Recovery):self.apply()
        self.assertEqual(self.hit,list(fence.ACTIONS[:2]));self.assertNotIn("submit",self.peer.calls)
        with self.assertRaises(Recovery):self.apply()
        self.assertEqual(len(self.hit),2)
        out,rc=execute(parser().parse_args([*self.argv,"--request-id",self.rid]))
        self.assertEqual((rc,out["state"],out["locked_hosts"]),(7,"RECONCILE_OR_STILL_RUNNING",["lab-a","lab-b"]))
        self.assertEqual(out["last_local_intent"],fence.STAGES[1]);self.assertEqual(out["verified_checkpoints"],[])

    def test_bad_prelease_signature_cannot_release_b(self):
        self.change=lambda i,d,s: b"n"*64 if i==5 else s
        with self.assertRaises(Recovery):self.apply()
        self.assertEqual(self.hit,list(fence.ACTIONS[:6]));self.assertEqual(self.peer.calls.count("submit"),1)

    def test_expired_prelease_observation_never_releases_b(self):
        def change(i,d,s):
            if i==5:d["observed_at"]=(datetime.now(timezone.utc)-timedelta(seconds=31)).isoformat()
            return s
        self.change=change
        with self.assertRaises(Recovery): self.apply()
        self.assertEqual(self.hit,list(fence.ACTIONS[:6]));self.assertEqual(self.peer.calls.count("submit"),1)

    def test_absent_reconnect_does_not_create_ledger_or_contact_a_host(self):
        with patch.object(hosts,"observe",side_effect=AssertionError("must not contact host")):
            result,rc=execute(parser().parse_args([*self.argv,"--request-id","missing"]))
        self.assertEqual((rc,result["state"]),(7,"UNKNOWN"))
        self.assertFalse((self.root/"host-requests.sqlite").exists())

    def test_lost_restore_ack_never_retries_or_releases_b(self):
        call=self.peer.call
        def drop(verb,**kw):
            out=call(verb,**kw)
            if verb=="submit": raise ConnectionResetError("synthetic lost acceptance")
            return out
        with patch.object(self.peer,"call",side_effect=drop),self.assertRaises(Recovery):self.apply()
        with self.assertRaises(Recovery):self.apply()
        self.assertEqual(self.peer.calls.count("submit"),1);self.assertEqual(self.hit,list(fence.ACTIONS[:3]))
        self.peer.service.close() # finish queued private restore before closing its temporary directory

    def test_stale_final_point_not_used_or_replayed(self):
        def change(i,d,s):
            if i==2:d["observations"]["captured_at"]="2000-01-01T00:00:00Z"
            return s
        self.change=change
        with self.assertRaises(Recovery):self.apply()
        self.assertEqual(self.hit,list(fence.ACTIONS[:3]));self.assertNotIn("submit",self.peer.calls)

    def test_incomplete_installed_job_or_wrong_source_selection_never_unlocks_writer(self):
        orig=self.peer.call
        def wrong(verb,**kw):
            out=orig(verb,**kw)
            if verb=="plan" and self.hit[-1]==fence.ACTIONS[2]:
                out["plan"]["target"]["selection"]["source_disk_uuid"]=str(uuid.uuid4());out["digest"]=digest(out["plan"])
            return out
        with patch.object(self.peer,"call",side_effect=wrong),self.assertRaises(Recovery):self.apply()
        self.assertEqual(self.hit,list(fence.ACTIONS[:3]));self.assertNotIn("submit",self.peer.calls)

    def test_new_run_rejects_reuse_and_fixed_remote_commands_never_accept_host_or_shell_arguments(self):
        driver.new_run(self.root,self.rid)
        with self.assertRaises(Recovery):driver.new_run(self.root,self.rid)
        for verb,kwargs in (("app-start",{}),("plan",dict(copy="../wrong")),("submit",dict(copy="gf-"+"a"*32,request="invalid",pin="f"*64)),
                            ("show",dict(request="x y")),("shell",{})):
            with self.assertRaises(Blocked):peer.command(verb,**kwargs)


class MoveStatus(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gfctl-status-unit-"))).resolve()
        self.rid="status-test"
        self.pin="a"*64

    def status(self):
        return host_dispatch.status(self.root,self.rid,"lab-a","lab-b")

    def test_completion_between_ledger_reads_keeps_pending_pair_from_one_snapshot(self):
        with closing(hosts.ledger(self.root)) as writer:
            self.assertEqual(writer.execute("PRAGMA journal_mode=WAL").fetchone()[0],"wal")
            with writer:
                writer.execute("INSERT INTO operations (id,digest) VALUES (?,?)",(self.rid,self.pin))
                writer.executemany("INSERT INTO active_hosts VALUES (?,?)",[(h,self.rid) for h in ("lab-a","lab-b")])
            commits=[]
            rid=self.rid

            class InterleavedReader(sqlite3.Connection):
                def execute(self,sql,parameters=()):
                    if "FROM active_hosts" in sql:
                        with writer:
                            writer.execute("UPDATE operations SET result=? WHERE id=?",("{}",rid))
                            writer.execute("DELETE FROM active_hosts WHERE id=?",(rid,))
                        commits.append(writer.execute("SELECT COUNT(*) FROM active_hosts").fetchone()[0])
                    return super().execute(sql,parameters)

            connect=sqlite3.connect
            with patch.object(sqlite3,"connect",side_effect=lambda *a,**kw:connect(*a,factory=InterleavedReader,**kw)):
                outcome=self.status()
        self.assertEqual(commits,[0])
        self.assertEqual(outcome["state"],"RECONCILE_OR_STILL_RUNNING")
        self.assertEqual(outcome["locked_hosts"],["lab-a","lab-b"])

    def test_missing_or_unexpected_pending_claims_require_reconciliation(self):
        with closing(hosts.ledger(self.root)) as ledger:
            with ledger:
                ledger.execute("INSERT INTO operations (id,digest) VALUES (?,?)",(self.rid,self.pin))
            for claims in ([],["lab-a"],["lab-b","lab-c"],["lab-a","lab-b","lab-c"]):
                with self.subTest(claims=claims):
                    with ledger:
                        ledger.execute("DELETE FROM active_hosts")
                        ledger.executemany("INSERT INTO active_hosts VALUES (?,?)",[(h,self.rid) for h in claims])
                    with self.assertRaisesRegex(Recovery,"inconsistent move claims"):
                        self.status()

    def test_orphan_claim_and_request_folder_require_reconciliation(self):
        with closing(hosts.ledger(self.root)) as ledger:
            with ledger:
                ledger.execute("INSERT INTO active_hosts VALUES (?,?)",("lab-a",self.rid))
            with self.assertRaisesRegex(Recovery,"orphan move evidence"):
                self.status()
            with ledger:
                ledger.execute("DELETE FROM active_hosts")
            driver.new_run(self.root,self.rid)
            with self.assertRaisesRegex(Recovery,"orphan move evidence"):
                self.status()

    def test_terminal_row_requires_released_pair_and_reviewed_evidence(self):
        with closing(hosts.ledger(self.root)) as ledger:
            with ledger:
                ledger.execute("INSERT INTO operations VALUES (?,?,?)",(self.rid,self.pin,"{}"))
                ledger.execute("INSERT INTO active_hosts VALUES (?,?)",("lab-a",self.rid))
            with self.assertRaisesRegex(Recovery,"outstanding claims"):
                self.status()
            with ledger:
                ledger.execute("DELETE FROM active_hosts")
            with self.assertRaisesRegex(Recovery,"missing reviewed move evidence"):
                self.status()


class Detachment(unittest.TestCase):
    @unittest.skipUnless(sys.platform.startswith("linux") and getattr(os,"geteuid",lambda:0)()!=0,
                         "native Linux nonroot SO_PEERCRED required")
    def test_worker_outlives_client_disconnect_without_issuing_another_effect(self):
        # Actual Unix socket + peer credentials + abrupt operator process death; no VM or hardware.
        import socket,threading
        root=Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gfctl-detach-unit-"))).resolve()
        left,right=socket.socketpair();self.addCleanup(left.close);self.addCleanup(right.close)
        cmd=("import socket,sys,struct,json,time;from pathlib import Path;"
             "s=socket.socket(fileno=int(sys.argv[1])); s.sendall(struct.pack('!I',2)+b'{}');"
             "n=struct.unpack('!I',s.recv(4))[0];d=json.loads(s.recv(n));"
             "assert d['status']=='accepted';Path(sys.argv[2]).write_text('accepted');time.sleep(30)")
        ack=root/"client-ack";client=subprocess.Popen([sys.executable,"-I","-c",cmd,str(right.fileno()),str(ack)],
                    stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,pass_fds=(right.fileno(),))
        right.close();go=threading.Event();errors=[];results=[]
        doc={"consent":{"review_digest":"a"*64},"current":{"vms":[{},{}]}}
        def effect(*args,**kw):
            if not go.wait(8):raise TimeoutError("test")
            return {"completed":"inert single effect"}
        def serve():
            try:results.append(driver.serve(left))
            except Exception as exc:errors.append(str(exc))
        with patch.object(host_dispatch,"worker_endpoint"),patch.object(driver,"reviewed",return_value=(root,"r",doc)), \
                patch.object(driver,"drive",side_effect=effect) as call,patch.object(host_dispatch,"finish",side_effect=lambda r,p,i,v:v):
            thread=threading.Thread(target=serve);thread.start()
            try:
                for _ in range(250):
                    if ack.exists():break
                    time.sleep(.02)
                self.assertTrue(ack.exists(),errors)
                client.terminate();client.wait(timeout=5);go.set();thread.join(8)
                self.assertFalse(thread.is_alive());self.assertEqual(errors,[])
                self.assertEqual(results,[{"completed":"inert single effect"}]);call.assert_called_once()
            finally:
                go.set();thread.join(8)
                if client.poll() is None:client.terminate();client.wait(timeout=5)


class Package(unittest.TestCase):
    def test_reproducible_qualified_executable_runs_in_isolated_python_without_checkout(self):
        with tempfile.TemporaryDirectory(prefix="gfctl-driver-wheel-") as temp:
            root=Path(temp).resolve();wheel=root/wheel_backend.build_wheel(root);pin=hashlib.sha256(wheel.read_bytes()).hexdigest()
            a=mkdir(root,"a");b=mkdir(root,"b")
            with self.assertRaises(ValueError):build(wheel,"b"*64,a)
            x=build(wheel,pin,a);y=build(wheel,pin,b)
            self.assertEqual(x,y);self.assertEqual((a/x["artifact"]).read_bytes(),(b/y["artifact"]).read_bytes())
            with self.assertRaises(FileExistsError):build(wheel,pin,a)
            env={k:v for k,v in os.environ.items() if k not in ("PYTHONPATH","PYTHONHOME")}
            p=subprocess.run([sys.executable,"-I",str(a/x["artifact"]),"--self-check"],capture_output=True,env=env,cwd=b,timeout=10)
            self.assertEqual(p.returncode,0,p.stderr);self.assertEqual(json.loads(p.stdout)["writer_authority"],"external-only")
            for mode,data,rc in (("apply-reviewed-move",b"{}",3),("reboot",b"",2)):
                p=subprocess.run([sys.executable,"-I",str(a/x["artifact"]),mode],input=data,capture_output=True,env=env,cwd=b,timeout=10)
                self.assertEqual(p.returncode,rc,p.stderr);self.assertFalse(p.stdout)
