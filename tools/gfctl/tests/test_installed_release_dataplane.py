"""Installed release data plane: real committed WAL+GIFs, backup/materialization and migration projection.
Only the Docker, UID and host attestation boundary is substituted in this portable test.
"""
from contextlib import closing, nullcontext
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, call, patch

from gfctl.adapters.release_runtime import Runtime, prepare_readonly_verification
from gfctl.adapters.release_broker import Controller
from gfctl.contracts import digest
from gfctl.core import backup, migrations
from gfctl.core.backup_fs import mkdir
from gfctl.core.dr_lab import DB, KEY, MEDIA, HISTORY, IMAGE, fixture
from gfctl.core.lab import Blocked,create_lab,open_lab
from gfctl.core.service_jobs import DurableService
from gfctl.adapters.installed_release import InstalledRelease


class ReleaseData(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.dir=Path(tmp.name).absolute()
        if os.name=="posix":self.dir.chmod(0o700)
        self.src,self.vault,self.jobs=(mkdir(self.dir,n) for n in ("primary","vault","jobs"))
        with fixture(self.src):pass
        # A real decodable 1x1 GIF, for both referenced and unreferenced media.
        b=bytes.fromhex("47494638396101000100800000000000ffffff21f90401000000002c00000000010001000002024401003b")
        for entry in (self.src/MEDIA).iterdir():entry.write_bytes(b)
        obj={"Key":KEY,"Size":len(b)}
        with closing(sqlite3.connect(self.src/DB)) as db:
            db.execute("UPDATE communication_message SET gif_attachment_json=?,photo_attachment_json=?,content_blocks_json=?",
                       (json.dumps(obj),json.dumps(obj),json.dumps([{"Type":"photo","Media":obj}])));db.commit()
        self.gif=b
        self.cat={"format":migrations.FORMAT,"provider":migrations.PROVIDER,"providerVersion":"10.0.9.0",
                  "efVersion":"10.0.9.0","nativeSqlite":"3.50.4","hasRuntimeSeed":False,
                  "migrations":[{"id":i,"operations":[],"commands":[]} for i,_ in HISTORY]}
        with closing(migrations._open(self.src/DB)) as db:self.schema=migrations.schema_stamp(db)
        self.rt=Runtime.__new__(Runtime);self.rt.h=Mock();h=self.rt.h
        h.datadir.return_value=self.src
        h.emit=lambda p,b:p.write_bytes(b)
        self.old={"release":"a"*40,"image_digest":IMAGE,"schema_sha256":self.schema}
        self.new={**self.old,"release":"b"*40}
        self.rt.slots=[self.old,self.new];self.rt.active=lambda:self.old
        self.rt.base=self.old;self.rt.signed=lambda slot:slot;self.rt.catalog_from_image=lambda _:self.cat
        self.rt.root=self.jobs;self.rt.vault=self.vault;self.rt.inflight=self.dir/"inflight.json"
        self.rt.boot="test-boot";self.rt.checksum="c"*64
        self.t={"component":"gf3-release","state":"serving","action":"deploy","from_container":"a"*64,"release":self.new["release"],
                "from_release":self.old["release"],"before_schema":self.schema,"before_history":migrations.history_stamp([x[0] for x in HISTORY]),
                "schema_sha256":self.schema,"platform_digest":IMAGE,"volume_id":"vol-test","risk":"N","pending":[]}
        self.modes=[];self.corrupt=None
        def app_run(slot,d,marker,mode,target):
            self.modes.append((d,mode))
            if mode=="verify" and ((self.corrupt=="private" and d!=self.src) or (self.corrupt=="volume" and d==self.src)):
                path=d/MEDIA/(KEY+".gif");b=path.read_bytes();path.write_bytes(b[:-1]+bytes([b[-1]^1]))
        self.rt.app_run=app_run;self.rt.fenced=lambda _:True
        self.rt.peek=lambda _:{"current":{"app":"running"},"target":dict(self.t),"preconditions":{}}
        def put(p,data,*_):p.write_text(json.dumps(data),encoding="utf-8")
        def create(p,data):
            with p.open("x",encoding="utf-8") as f:json.dump(data,f)
        h.creation=create;h.publish=put;h.doc=lambda p:json.loads(p.read_bytes())
        h.ETC=self.dir
        # The portable SQLite test has no installed host authority. Substitute only that OS
        # boundary; keep controller phase order, real bytes, release consent and journal checks.
        self.peer=self.enterContext(patch("gfctl.adapters.release_broker.prove_peer_policy",autospec=True,return_value=None))
        self.ctrl=Controller(self.rt);self.starts=[]
        self.ctrl.exchange_container=lambda *args:None
        self.ctrl.start=lambda *args:self.starts.append(args) or self.t["from_container"]
        self.patch=patch("gfctl.adapters.release_runtime.os.chown",create=True)
        self.patch.start();self.addCleanup(self.patch.stop)

    def plan(self):
        r=create_lab(mkdir(self.dir,"coord"));self.t.update(host_id="lab-a",instance=open_lab(r)["instance"])
        def call(q):
            assert q["verb"]=="peek";return self.rt.peek(q["action"])
        svc=DurableService(r,factory=lambda a,s:InstalledRelease(a,call),identity=open_lab,boot_id=self.rt.boot,
                           authorize=lambda u,role:u==17,snapshot=lambda:None)
        self.addCleanup(svc.close);return svc.plan(17,"deploy")

    def apply_in_synthetic_volume(self,p):
        # Exercise the actual controller phases, backup capture, migrations and both comparisons.
        # Neither systemd, Docker start/stop, nor production is involved.
        from types import SimpleNamespace
        def remove(h,p):p.unlink()
        with patch("gfctl.adapters.release_broker.shared_lock",lambda _:nullcontext()), \
             patch("gfctl.adapters.release_broker.role",lambda *_:None), \
             patch("gfctl.adapters.release_broker.os.statvfs",create=True,return_value=SimpleNamespace(f_favail=1000000)), \
             patch("gfctl.adapters.release_broker.shutil.disk_usage",return_value=SimpleNamespace(free=5<<30)), \
             patch("gfctl.adapters.release_broker.synced_remove",remove), \
             patch("gfctl.adapters.release_broker.profile_catalog",return_value=self.cat):
            return self.ctrl.apply("deploy","f"*32,p,digest(p))

    def test_readonly_verification_after_last_wal_close_preserves_committed_frames(self):
        path=self.dir/"probe.db"
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode=WAL").fetchone(),("wal",))
            db.execute("CREATE TABLE witness(id INTEGER)")
        wal=self.dir/"probe.db-wal";shm=self.dir/"probe.db-shm"
        self.assertFalse(wal.exists() or shm.exists())
        original=path.read_bytes()
        prepare_readonly_verification(path)
        self.assertTrue(wal.is_file() and shm.is_file())
        self.assertEqual(original,path.read_bytes())
        with closing(sqlite3.connect(path)) as db:
            db.execute("INSERT INTO witness VALUES (73)");db.commit()
            committed=wal.read_bytes()
            self.assertTrue(committed)
            prepare_readonly_verification(path)
            self.assertEqual(wal.read_bytes(),committed)
            with closing(migrations._open(path)) as ro:
                self.assertEqual(ro.execute("SELECT id FROM witness").fetchall(),[(73,)])

    def test_nonempty_reference_plus_orphan_pass_private_and_final_projection(self):
        p=self.plan();result=self.apply_in_synthetic_volume(p)
        self.assertEqual(len(self.starts),1)
        self.peer.assert_called_once_with("f"*32,digest(p),self.rt.boot,"preflight") # start is stubbed here
        self.assertTrue(result["writes_may_resume_recorded"])
        self.assertFalse(result["rollback_database_restored"])
        bundle=self.vault/result["pre_release"]["backup_id"]
        listed=backup.verify(bundle,result["pre_release"]["manifest_sha256"])["files"]
        media=[e for e in listed if e["name"].endswith(".gif")]
        self.assertEqual(len(media),2)
        self.assertEqual({e["sha256"] for e in media},{hashlib.sha256(self.gif).hexdigest()})
        self.assertEqual((self.src/MEDIA/(KEY+".gif")).read_bytes(),self.gif)
        self.assertEqual([x for d,x in self.modes if d==self.src],["verify"])
        self.assertEqual([x for d,x in self.modes if d!=self.src],["migrate","verify","ordinary"]*2)

    def test_apply_never_clears_fence_before_durable_terminal_pointer(self):
        p=self.plan();h=self.rt.h;work=self.jobs/("f"*32);saved=h.publish
        def fail_pointer(path,data,mode):
            if path.name=="state.json" and data["phase"]=="COMPLETED":raise OSError("blocked terminal fsync")
            return saved(path,data,mode)
        with patch.object(h,"publish",side_effect=fail_pointer),self.assertRaisesRegex(OSError,"terminal fsync"):
            self.apply_in_synthetic_volume(p)
        self.assertTrue((work/"complete.json").is_file());self.assertTrue((work/"checkpoint-09-completed.json").is_file())
        self.assertNotEqual(h.doc(work/"state.json")["phase"],"COMPLETED")
        self.assertTrue(self.rt.inflight.is_file());self.assertEqual(h.doc(self.rt.inflight)["operation"],"f"*32)
        self.assertEqual(len(self.starts),1)

    def test_same_size_corruption_on_private_copy_rejects_before_stopping(self):
        self.corrupt="private";p=self.plan()
        with self.assertRaisesRegex(migrations.Blocked,"Media inventory missing or changed"):self.apply_in_synthetic_volume(p)
        self.assertEqual(self.ctrl.status("f"*32)["phase"],"REHEARSING_PRIVATE_COPY")
        self.assertFalse(self.rt.inflight.exists());self.assertEqual(self.starts,[])
        self.assertEqual((self.src/MEDIA/(KEY+".gif")).read_bytes(),self.gif)

    def test_same_size_corruption_on_fenced_volume_never_starts_writer(self):
        self.corrupt="volume";p=self.plan()
        with self.assertRaisesRegex(migrations.Blocked,"Media inventory missing or changed"):self.apply_in_synthetic_volume(p)
        self.assertEqual(self.ctrl.status("f"*32)["phase"],"VERIFYING_CURRENT_VOLUME")
        self.assertTrue(self.rt.inflight.exists());self.assertEqual(self.starts,[])
        self.assertEqual(len((self.src/MEDIA/(KEY+".gif")).read_bytes()),len(self.gif))

    def test_post_start_503_then_readback_preserves_real_post_write(self):
        from types import SimpleNamespace
        from gfctl.core.lab import Recovery
        h=self.rt.h
        h.RUN=mkdir(self.dir,"volatile")
        self.rt.maintenance=self.dir/"maintenance.json"
        h.writer_identity=lambda m,boot,approved:{"release":m["release"],"boot":boot,"approved":approved}
        def grant(m,*,approve):
            for f in (h.ETC/"writer-boundary.json",h.RUN/"writer-permit.json"):
                with f.open("x") as output:json.dump(h.writer_identity(m,self.rt.boot,approve),output)
        grant(self.old,approve="1"*64)
        h.enrolled_writer=grant
        self.t.update(runtime_image_id="sha256:"+"4"*64,set_sha256=self.rt.checksum,from_image=IMAGE,
                      boot_id=self.rt.boot,qualification_lane="test-only")
        ident={"runtime_image_id":self.t["runtime_image_id"],"platform_digest":self.t["platform_digest"]}
        rid="4"*64;h.c_id.return_value=rid;h.image.return_value=ident
        h.observed_row.return_value={"State":{"Running":False}}
        self.running=False;self.healthy=False;self.serial=0
        self.slot=self.old;self.rt.active=lambda:self.slot
        self.ctrl.exchange_container=lambda *a:setattr(self,"slot",self.new)
        def docker(verb,*args,**kwargs):
            if verb=="ps":return SimpleNamespace(stdout=(rid.encode() if self.running else b""))
            if verb!="start":return
            self.assertEqual(args,(rid,));self.assertFalse(self.running)
            self.running=True;self.serial+=1
            with closing(sqlite3.connect(self.src/DB)) as db:
                db.execute("INSERT INTO marker VALUES(2, 'unique-post-boundary-value')");db.commit()
            (self.src/MEDIA/("b"*32+".gif")).write_bytes(self.gif)
        h.dock.side_effect=docker
        self.rt.live=lambda s:(rid,ident,self.running,self.healthy)
        self.ctrl.start=Controller.start.__get__(self.ctrl,Controller)
        self.clock=0
        def sleep(_):self.clock+=110
        paused_clock=SimpleNamespace(monotonic=lambda:self.clock,sleep=sleep)
        p=self.plan();op="f"*32;target=p["target"]
        with patch("gfctl.adapters.release_broker.time",paused_clock):
            with self.assertRaisesRegex(Recovery,"writer may have run"):self.apply_in_synthetic_volume(p)
        self.assertEqual(self.peer.call_args_list,[call(op,digest(p),self.rt.boot,"preflight"),
                                                  call(op,digest(p),self.rt.boot,"grant")])
        self.assertEqual(self.ctrl.status(op)["phase"],"WRITES_MAY_RESUME")
        self.assertTrue(self.rt.inflight.exists())
        self.assertFalse((self.jobs/op/"complete.json").exists())
        def reviewed():
            with patch("gfctl.adapters.release_broker.profile_catalog",return_value=self.cat), \
                 patch("gfctl.adapters.installed_ci.verify_slot",return_value="test-only"), \
                 patch("gfctl.adapters.release_broker.synced_remove",lambda _,f:f.unlink()):
                return self.ctrl.review("deploy",op,target)
        self.assertEqual(reviewed(),"unknown") # HTTP still 503
        self.healthy=True
        intent=h.doc(self.jobs/op/"start-intent.json")
        for field in ("container_id","approved","target_sha256","boot_id"):
            h.publish(self.jobs/op/"start-intent.json",{**intent,field:"mismatch"})
            self.assertEqual(reviewed(),"unknown");self.assertTrue(self.rt.inflight.exists())
            self.assertFalse((self.jobs/op/"complete.json").exists())
        h.publish(self.jobs/op/"start-intent.json",intent)
        latch=h.doc(self.rt.inflight)
        h.publish(self.rt.inflight,{**latch,"operation":"b"*32});self.assertEqual(reviewed(),"unknown")
        h.publish(self.rt.inflight,latch)
        self.rt.boot="after-reboot";self.assertEqual(reviewed(),"unknown");self.rt.boot=target["boot_id"]
        with patch.object(self.rt,"live",return_value=(rid,{**ident,"runtime_image_id":"other"},True,True)):
            self.assertEqual(reviewed(),"unknown")
        with patch.object(self.rt,"schema",return_value=("0"*64,[])):self.assertEqual(reviewed(),"unknown")
        self.assertTrue(self.rt.inflight.exists())
        # Power loss after the immutable terminal checkpoint but before its state pointer:
        # only completing the journal is retryable, and must not invoke the application.
        printless_publish=h.publish
        def once(f,data,mode):
            if f.name=="state.json" and data["phase"]=="COMPLETED":raise OSError("test: state pointer not published")
            return printless_publish(f,data,mode)
        with patch.object(h,"publish",side_effect=once),self.assertRaises(OSError):reviewed()
        self.assertTrue(self.rt.inflight.exists())
        self.assertEqual(reviewed(),"completed");self.assertEqual(reviewed(),"completed")
        self.assertFalse(self.rt.inflight.exists());self.assertEqual(self.ctrl.status(op)["phase"],"COMPLETED")
        self.assertEqual(self.serial,1)
        with closing(sqlite3.connect((self.src/DB).as_uri()+"?mode=ro",uri=True)) as db:
            self.assertEqual(db.execute("SELECT value FROM marker WHERE id=2").fetchall(),[("unique-post-boundary-value",)])
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchall(),[("ok",)])
        self.assertEqual((self.src/MEDIA/("b"*32+".gif")).read_bytes(),self.gif)
        complete=h.doc(self.jobs/op/"complete.json")["result"]
        self.assertFalse(complete["rollback_database_restored"])
        bundle=self.vault/complete["pre_release"]["backup_id"]
        self.assertFalse((bundle/MEDIA/("b"*32+".gif")).exists())
        def automatic():
            with patch("gfctl.adapters.release_broker.profile_catalog",return_value=self.cat),patch("gfctl.adapters.installed_ci.verify_slot",return_value="test-only"):
                return self.ctrl.reconcile("deploy",op,target)
        self.assertTrue(automatic())
        work=self.jobs/op
        # The latch is already removed. Neither a plausible terminal marker nor current healthy
        # service alone is sufficient to bless this exact caller's previous attempt.
        for path,fields in (
            (work/"approved.json",{"approval_digest":"0"*64}),
            (self.jobs/("consent-"+p["id"]+".json"),{"operation":"e"*32}),
            (h.ETC/"writer-boundary.json",{"approved":"1"*64}),
            (h.RUN/"writer-permit.json",{"approved":"1"*64}),
            (work/"start-intent.json",{"boot_id":"some-other-boot"}),
            (work/"pre-release.json",{"manifest_sha256":"0"*64}),
            (work/"checkpoint-09-completed.json",{"utc":"2000-01-01T00:00:00Z"}),
            (work/"state.json",{"phase":"WRITES_MAY_RESUME"}),
            (work/"complete.json",{"result":{**complete,"writes_may_resume_recorded":1}}),
        ):
            with self.subTest(path=path.name):
                saved=path.read_bytes()
                try:
                    h.publish(path,{**h.doc(path),**fields})
                    self.assertFalse(automatic());self.assertEqual(reviewed(),"unknown");self.assertEqual(self.serial,1)
                finally:path.write_bytes(saved)
        photo=bundle/MEDIA/(KEY+".gif");saved=photo.read_bytes()
        try:
            photo.write_bytes(saved[:-1]+bytes([saved[-1]^1]))
            self.assertFalse(automatic());self.assertEqual(reviewed(),"unknown")
        finally:photo.write_bytes(saved)
        self.assertTrue(automatic());self.assertEqual(self.serial,1)

    def test_private_refusal_requires_single_use_receipt_and_same_plan(self):
        self.corrupt="private";p=self.plan();op="f"*32
        with self.assertRaises(migrations.Blocked):self.apply_in_synthetic_volume(p)
        self.assertTrue(self.ctrl.failed_without_live_effect("deploy",op,p["target"]))
        with patch.object(self.rt,"peek",return_value={"current":{"app":"unhealthy"},"target":p["target"],"preconditions":{}}):
            self.assertFalse(self.ctrl.failed_without_live_effect("deploy",op,p["target"]))
        self.rt.h.publish(self.jobs/("consent-"+p["id"]+".json"),{"operation":"e"*32,"approved":digest(p)})
        with self.assertRaises(Blocked):self.ctrl.failed_without_live_effect("deploy",op,p["target"])
