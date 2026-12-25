"""Exact-package mapped-root local integration; synthetic v1 inventory, no real host or network."""
from contextlib import contextmanager, closing
import fcntl
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_preflight as f
import preflight as k
import transactions as tx

NEXT=os.getenv("GFCTL_TEST_TOOL_SUCCESSOR")
SCOPE="gfctl-live-placement-{}-v1"
RID0,RID1,RID2=("2"*32,"3"*32,"4"*32)


@unittest.skipUnless(os.geteuid()==0 and f.MATERIAL and NEXT,"requires isolated mapped-root + two built compatible kits")
class SignedPassiveUpgrade(unittest.TestCase):
    def setUp(self):
        self.fx=x=f.KitPreflightTest(methodName="test_exact_signed_material_untouched_legacy_and_no_writes")
        x.setUp();self.addCleanup(x.doCleanups)
        x.seed_slot()
        self.previous=x.inbox.parent/"tool-previous";shutil.copytree(x.inbox,self.previous)
        self.old=k.captured_kit(self.previous)
        for p in Path(NEXT).iterdir():shutil.copyfile(p,x.inbox/p.name)
        for name,role,ns in (("kit.json","live-release",k.KIT_NS),("gfctl-live-r4.pyz","live-release",k.RELEASE_NS),
                             ("hooks-manifest.json","hooks-publisher","gf3-same-host-managed-hooks-publisher-v1")):
            x.sign(x.inbox/name,role,ns)
        self.new=k.captured_kit();x.index,_,x.parts=self.new;x.enroll()
        self.protected=x.home/"protected-data";self.protected.mkdir()
        self.db=self.protected/"SQLite.db"
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("CREATE TABLE messages(id INTEGER PRIMARY KEY, message TEXT)")
            db.execute("INSERT INTO messages(message) VALUES ('independent previous state')");db.commit()
        (self.protected/"communication.gif").write_bytes(b"GIF89a\x01\x00\x01\x00")
        self.base={"v1_profile":k.PROFILE,"sqlite_inode":self.db.lstat().st_ino,"fixture":"local-host-observation"}
        witness={"kind":"gfctl-live-v1-observation/1","scope":"existing-v1-tool-placement-only","host_id":f.HOST,
                 "machine_sha256":f.H["machine_sha256"],"boot_sha256":f.H["boot_sha256"],
                 "baseline_sha256":k.sha(k.canonical(self.base)),"v1_writer":"v1-only",
                 "schema":"20261123140000_AddCommunicationContentBlocks","backup_id":"test-local-backup",
                 "backup_manifest_sha256":"a"*64,"backup_created":f.NOW-60,"restore_verified":True,
                 "https_db_verified":True,"issued":f.NOW-10,"expires":f.NOW+120}
        wp=x.live/"observation.json";wp.write_bytes(k.canonical(witness));x.sign(wp,"live-observation",SCOPE.format("observation"))
        self.jobs="idle";self.enterContext(patch.object(k,"captured_modules",side_effect=self.capture))
        self.enterContext(patch.object(time,"time",return_value=f.NOW))
        self.before=self.protected_state()

    def protected_state(self):
        x=self.fx
        return {str(p):(p.lstat().st_ino,p.lstat().st_mtime_ns,k.sha(p.read_bytes())) for p in
                (*self.protected.iterdir(), *[v for v in x.files.values() if v.exists()],*x.locks)}

    @contextmanager
    def capture(self,items):
        with self.fx.captured(items) as modules:
            for (name,_),m in zip(items,modules):
                if name=="live_policy":
                    m.OBSERVATION=self.fx.live/"observation.json";m.APPROVAL=self.fx.live/"approval.json"
                    m.capture_baseline=lambda:self.base.copy() # fixture only, no CLI bypass
                if name=="gfctl_inspected_control":
                    def queue():
                        k.need(self.jobs=="idle","system-queue-busy-or-unknown");return "e"*64
                    m.scheduler_inventory=queue
            yield modules

    def phase(self,action,rid=RID0,confirm=None,checkpoint=lambda _:None):
        a=SimpleNamespace(action=action,request=rid,expires=f.NOW+75,confirm=confirm)
        return tx.tool_phase(k,a,k.captured_kit(self.previous),k.captured_kit(),clock=lambda:f.NOW,checkpoint=checkpoint)

    def signed(self,verb,rid=RID0,role="operation"):
        summary=self.phase(verb+"-plan",rid);p=summary["plan"];h=summary["plan_sha256"]
        self.assertEqual(h,k.sha(k.canonical(p)))
        doc={**{s:p[s] for s in ("scope","host_id","machine_sha256","boot_sha256","request_id","action","bundle_sha256","before","target","expires")},
                "kind":"gfctl-live-placement-approval/1","issued":f.NOW-1,"plan_sha256":h,
                "writer_authorized":False,"activation_authorized":False}
        path=self.fx.live/"approval.json";path.write_bytes(k.canonical(doc));self.fx.sign(path,"live-"+role,SCOPE.format("operation"))
        return h

    def installed_identity(self):
        # Real unchanged installed observer CLI from actual chosen immutable slot, in a private mount + network ns.
        script='''mount --make-rprivate /; mount -t tmpfs -o mode=755,nodev,nosuid tmpfs /opt
mkdir /opt/gfctl-v2-live-tool; mount --bind "$1" /opt/gfctl-v2-live-tool
exec /opt/gfctl-v2-live-tool/current/gfctl identity --json'''
        r=subprocess.run(["/usr/bin/unshare","--mount","--net","/bin/sh","-eu","-c",script,"fixture",str(self.fx.slots)],
                         capture_output=True,timeout=10)
        self.assertEqual(r.returncode,0,r.stderr.decode()[-350:]);return json.loads(r.stdout)

    def test_signed_installed_update_rollback_repeat_and_exact_protected_state(self):
        self.assertEqual(self.installed_identity()["source_sha"],self.old[0]["source"])
        for op,rid,src in (("self-update",RID0,self.new),("self-rollback",RID1,self.old),("self-update",RID2,self.new)):
            digest=self.signed(op,rid)
            r=self.phase(op,rid,digest)
            self.assertFalse(r["managed_console_updated"]);self.assertFalse(r["writer_authorized"])
            ident=self.installed_identity();self.assertEqual(ident["source_sha"],src[0]["source"]);self.assertFalse(ident["writer_authorized"])
            status=self.phase("self-status",rid);self.assertEqual(status["request_state"],"terminal")
            self.assertEqual(status["release"]["source"],src[0]["source"]);self.assertFalse(status["writes"])
            self.assertEqual(self.protected_state(),self.before)
            with self.assertRaisesRegex(k.Stop,"predecessor"):self.phase(op,rid,digest)
        with closing(sqlite3.connect(self.db.as_uri()+"?mode=ro",uri=True)) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone(),("ok",))
            self.assertEqual(db.execute("SELECT message FROM messages").fetchone(),("independent previous state",))

    def test_gate_conflicts_invalidated_or_unknown_do_not_switch(self):
        digest=self.signed("self-update")
        with self.assertRaisesRegex(k.Stop,"operator-digest"):self.phase("self-update",confirm="0"*64)
        self.signed("self-update",role="site")
        with self.assertRaisesRegex(ValueError,"signature-refused"):self.phase("self-update",confirm=digest)
        prev=self.fx.slots/"current";old=os.readlink(prev)
        self.jobs="queued"
        with self.assertRaisesRegex(k.Stop,"system-queue"):self.phase("self-update-plan")
        self.jobs="unknown"
        with self.assertRaisesRegex(k.Stop,"system-queue"):self.phase("self-update-plan")
        self.jobs="idle"
        with self.fx.locks[0].open("rb") as fd:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.assertRaisesRegex(ValueError,"lock-busy"):self.phase("self-update-plan")
        with patch.object(os,"statvfs",return_value=SimpleNamespace(f_bavail=1,f_frsize=4096,f_favail=4096)):
            with self.assertRaisesRegex(k.Stop,"space-or-inodes"):self.phase("self-update-plan")
        for path in (self.fx.owner/"maintenance-active.json",self.fx.hooks_inbox/"approval.json",self.fx.startup/"enrolled-volume"):
            path.write_bytes(b"unresolved fixture")
            with self.assertRaisesRegex(k.Stop,"commissioned-enrolled-or-pending"):self.phase("self-update-plan")
            path.unlink()
        self.fx.seed_control("v2",active=True)
        with self.assertRaisesRegex(k.Stop,"commissioned-enrolled-or-pending"):self.phase("self-update-plan")
        self.fx.seed_control("v1")
        with self.assertRaisesRegex(k.Stop,"commissioned-enrolled-or-pending"):self.phase("self-update-plan")
        self.assertEqual(os.readlink(prev),old)

    def test_interrupted_before_publish_no_new_transactions(self):
        digest=self.signed("self-update");old=self.installed_identity()
        def lost(phase):
            if phase=="before-pointer-publish":raise ConnectionError("isolated SSH fault")
        with self.assertRaises(ConnectionError):self.phase("self-update",confirm=digest,checkpoint=lost)
        self.assertEqual(self.installed_identity(),old)
        self.assertEqual(self.phase("self-status")["result"],"PENDING_DO_NOT_REPEAT")
        self.assertEqual(self.phase("self-status")["request_state"],"unresolved")
        with self.assertRaisesRegex(k.Stop,"unresolved"):self.phase("self-update-plan",RID1)
        self.assertEqual(self.protected_state(),self.before)

    def test_interrupted_after_publish_proves_completed_without_replay(self):
        digest=self.signed("self-update")
        def lost(phase):
            if phase=="after-pointer-publish":raise ConnectionError("isolated lost acknowledgement")
        with self.assertRaises(ConnectionError):self.phase("self-update",confirm=digest,checkpoint=lost)
        status=self.phase("self-status")
        self.assertEqual(status["request_state"],"terminal")
        self.assertEqual(status["release"]["source"],self.new[0]["source"])
        self.assertEqual(self.protected_state(),self.before)

    def test_changed_inbox_and_wrong_publisher_are_refused(self):
        proof=self.fx.inbox/"hooks-manifest.json"
        self.fx.sign(proof,"live-site","gf3-same-host-managed-hooks-publisher-v1")
        with self.assertRaisesRegex(k.Stop,"signature-refused"):self.phase("self-update-plan")
        blob=self.fx.inbox/"gfctl-live-r4.pyz";blob.write_bytes(blob.read_bytes()+b"changed")
        with self.assertRaisesRegex(k.Stop,"kit-member-byte-mismatch"):self.phase("self-update-plan")

    def test_incompatible_hook_or_changed_other_runtime_refuses(self):
        o,od,op=self.old;n,nd,np=self.new
        bad=dict(np);bad["hooks-control"]+=b"# changed control"
        a=SimpleNamespace(action="self-update-plan",request=RID0,expires=f.NOW+75)
        with self.assertRaisesRegex(k.Stop,"protected-hook"):tx.tool_phase(k,a,self.old,(n,nd,bad))
        import zipfile,io
        with zipfile.ZipFile(io.BytesIO(op["passive-package"])) as z:
            inputs=[(s,z.read(s+".py")) for s in ("live_wire","live_bundle")]
        with self.fx.native(inputs) as (_,bundle):
            original=bundle.unpack
            def mutated(p):
                m,r=original(p)
                if p is np["passive-package"]:r["lib/gfctl/package-info.json"]+=b" "
                return m,r
            with patch.object(bundle,"unpack",side_effect=mutated),self.assertRaisesRegex(k.Stop,"separate-qualification"):
                tx._tool_pair(k,self.old,self.new,bundle)

if __name__=="__main__":unittest.main()
