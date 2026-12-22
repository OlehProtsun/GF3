"""POSIX effects on disposable current-user-owned scratch; no real service or authority."""

from contextlib import contextmanager, ExitStack
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from gfctl.adapters import same_host_cache_cleanup as c
from gfctl.adapters.existing_backup import ExistingBackup
from gfctl.contracts import canonical, digest
from gfctl.core.lab import Blocked, Recovery
from gfctl.core.locks import ORDER, file_lock
from gfctl.core.storage_objects import Catalog
import test_existing_backup as existing


REQ="1"*32
OTHER="2"*32
BOOT="12345678-9abc-4def-8123-456789ababab"
SCAN="b"*32


@unittest.skipUnless(os.name=="posix" and os.geteuid()>0, "disposable unprivileged Linux only")
class LocalCache(unittest.TestCase):
    def setUp(self):
        tmp=self.enterContext(tempfile.TemporaryDirectory(prefix="gfctl-cache-fixture-"))
        self.root=Path(tmp).resolve()
        self.locks=self.root/"locks"
        self.locks.mkdir(0o700)
        for name in (*ORDER,"stock-prepare","stock-deploy"):
            (self.locks/(name+".lock")).touch(mode=0o600)
        self.cat=Catalog(self.root)
        self.stale=self.cat.publish("a"*32,[b"test cache allocation"* (1<<15)],ttl=0)
        self.recent=self.cat.publish(SCAN,[canonical({"kind":"fixture analysis","synthetic":True})])
        self.obj=self.cat.objects/self.stale
        self.other=self.cat.objects/"not-registered"
        self.other.write_bytes(b"protected even insider private directory")
        self.other.chmod(0o600)
        self.protected=self.root/"outside-cache"
        self.protected.mkdir(0o700)
        for name in ("SQLite.db","gif-source","sealed-backup","current-release","prior-release","restic-config"):
            (self.protected/name).write_bytes(("protected "+name).encode())
        self.before=self.fingerprint()
        self.bind=c.RegisteredCache(self.root,c.anchor(self.root),"a"*64,BOOT,"b"*32,
                                    os.geteuid(),1,"c"*64,"synthetic-only")
        self.health="d"*64
        self.guard=self._guard
        self.op=c.CacheCleanup(registered=lambda:self.bind,host_locks=self.stock_locks,
                               observe=lambda b:self.guard(b),synthetic=True)

    def fingerprint(self):
        p=[self.cat.objects/self.recent,self.other,*(self.protected.iterdir())]
        return {f.name:(f.stat().st_ino,hashlib.sha256(f.read_bytes()).hexdigest()) for f in p}

    @contextmanager
    def stock_locks(self):
        with ExitStack() as stack:
            for name in ("stock-prepare","stock-deploy"):
                stack.enter_context(file_lock(self.locks/(name+".lock")))
            yield

    def _guard(self,b):
        return c.ProtectedState(digest(b.current()),time.monotonic_ns(),self.health,
               "SQLite-auto-20261221-130752590-"+"9"*32,"1"*64,"2"*64,"3"*64,
               "4"*40,"sha256:"+"5"*64,"6"*40,"sha256:"+"7"*64,"sha256:"+"8"*64,"sha256:"+"9"*64)

    def plan(self,request=REQ):
        review=self.op.plan(SCAN,self.stale,request)
        return review["plan"],review["approval"]

    def result(self,review):
        plan,approve=review
        return self.op.result(plan["request"],approve)

    def test_exact_effect_reconciles_no_replay_and_preserves_every_other_inode(self):
        proposal=self.plan()
        self.assertTrue(self.obj.is_file())
        expected=self.obj.stat().st_blocks*512
        r=self.op.apply(*proposal)
        self.assertEqual(r["state"],"complete")
        self.assertTrue(r["completed"])
        self.assertEqual(r["estimated_bytes"],expected)
        self.assertFalse(r["replay_allowed"])
        self.assertNotIn("private_before",r["object"])
        self.assertFalse(self.obj.exists())
        self.assertNotIn(self.stale,self.cat.read()["items"])
        self.assertEqual(self.fingerprint(),self.before)
        self.assertEqual(r,self.result(proposal))
        with self.assertRaises(Recovery):
            self.op.apply(*proposal)
        with self.assertRaises(Blocked):
            self.op.result(REQ,"e"*64)
        self.assertEqual(self.fingerprint(),self.before)

    def test_current_unregistered_expired_wrong_scan_and_nonportable_request_fail_closed(self):
        for scan,key,req in ((SCAN,self.recent,REQ),(SCAN,self.other.name,REQ),
                             ("9"*32,self.stale,REQ),(SCAN,self.stale,"../../cache")):
            with self.subTest(key=key),self.assertRaises((Blocked,OSError)):
                self.op.plan(scan,key,req)
        a,b=self.plan()
        out=a|{"monotonic_ns":None}
        with self.assertRaises(Blocked):
            self.op.apply(out,digest(out))
        with self.assertRaises(Blocked):
            self.op.apply(a,"d"*64)
        self.assertTrue(self.obj.exists())
        self.assertEqual(list(self.cat.receipts.iterdir()),[])

    def test_missing_stale_or_wrong_safety_evidence_is_not_assumed(self):
        for prove in (lambda b:None,lambda b:replace(self._guard(b),observed_ns=time.monotonic_ns()-21*10**9),
                      lambda b:replace(self._guard(b),prior_image="missing"),
                      lambda b:replace(self._guard(b),prior_platform="missing"),
                      lambda b:replace(self._guard(b),backup_id="SQLite.db"),
                      lambda b:replace(self._guard(b),binding_sha256="b"*64)):
            self.guard=prove
            with self.assertRaises(Blocked):
                self.plan()
        self.assertEqual(list(self.cat.receipts.iterdir()),[])
        self.assertTrue(self.obj.exists())

    def test_changed_approval_owner_or_catalog_inode_refuses_before_mutation(self):
        plan=self.plan()
        previous=self.bind
        self.bind=replace(self.bind,owner=self.bind.owner+1)
        with self.assertRaises(Blocked):
            self.op.apply(*plan)
        self.bind=replace(previous,generation=2)
        with self.assertRaises(Blocked):
            self.op.apply(*plan)
        self.bind=previous
        payload=self.obj.read_bytes()
        moved=self.root/"synthetic-old-original"
        self.obj.rename(moved)
        self.obj.write_bytes(payload)
        self.obj.chmod(0o600)
        with self.assertRaises(Blocked):
            self.op.apply(*plan)
        self.assertEqual(moved.read_bytes(),payload)
        self.assertTrue(self.obj.exists())
        self.assertEqual(list(self.cat.receipts.iterdir()),[])

    def test_shared_lock_contention_and_no_implicit_or_disposable_admission(self):
        with file_lock(self.locks/"stock-deploy.lock"),self.assertRaises(Blocked):
            self.plan()
        with file_lock(self.locks/"db-media.lock"),self.assertRaises(Blocked):
            self.plan()
        with self.assertRaises(Blocked):
            c.CacheCleanup(registered=None,host_locks=self.stock_locks,observe=self._guard)
        # Even a valid-looking fixture cannot use the installed path/authority.
        proposed=c.CacheCleanup(registered=lambda:self.bind,host_locks=self.stock_locks,
                                observe=c.StockProtection(None,None,None))
        with self.assertRaises(Blocked):
            proposed.plan(SCAN,self.stale,REQ)
        self.assertTrue(self.obj.exists())
        self.assertEqual(list(self.cat.receipts.iterdir()),[])

    def test_low_audit_headroom_and_special_unrelated_receipt_fail_closed(self):
        actual=c.filesystem
        def low(path):
            return actual(path)|{"available_bytes":(2<<20)-1}
        with patch.object(c,"filesystem",side_effect=low),self.assertRaises(Blocked):
            self.plan()
        self.assertEqual(list(self.cat.receipts.iterdir()),[])
        os.mkfifo(self.cat.receipts/(REQ+".op"),0o600)
        with self.assertRaises(Recovery):
            self.op.result(REQ,"e"*64)
        self.assertTrue(self.obj.is_file())

    def test_hardlinked_or_stale_scan_never_selectable(self):
        extra=self.root/"protected-hardlink"
        extra.hardlink_to(self.obj)
        with self.assertRaises(Blocked):self.plan()
        extra.unlink()
        self.cat.publish("c"*32,[b"a different accepted analysis"])
        with self.assertRaises(Blocked):self.plan()
        self.assertTrue(self.obj.exists())

    def test_final_guard_changes_in_hold_never_unlinks_or_replays(self):
        proposal=self.plan()
        expected=hashlib.sha256(self.obj.read_bytes()).hexdigest()
        def fails_in_hold(b):
            if tuple(self.cat.hold.iterdir()):
                raise Blocked("synthetic latest backup revoked during quarantine")
            return self._guard(b)
        self.guard=fails_in_hold
        with self.assertRaises(Recovery):
            self.op.apply(*proposal)
        held,=list(self.cat.hold.iterdir())
        self.assertEqual(hashlib.sha256(held.read_bytes()).hexdigest(),expected)
        result=self.result(proposal)
        self.assertEqual(result["object"]["readback"],"verified-original-in-private-hold")
        self.assertFalse(result["completed"])
        with self.assertRaises(Recovery):
            self.op.apply(*proposal)
        with self.assertRaises((Recovery,Blocked)):
            self.plan(OTHER)
        self.assertEqual(self.fingerprint(),self.before)

    def test_after_effect_guard_loss_retains_measurement_without_success(self):
        proposal=self.plan()
        def lost(b):
            if not self.obj.exists() and not tuple(self.cat.hold.iterdir()):
                raise Blocked("synthetic service evidence unavailable")
            return self._guard(b)
        self.guard=lost
        with self.assertRaises(Recovery):
            self.op.apply(*proposal)
        result=self.result(proposal)
        self.assertEqual(result["state"],"recovery-required")
        self.assertEqual(result["object"]["state"],"removed")
        self.assertIsInstance(result["free_bytes_delta"],int)
        self.assertFalse(result["completed"])
        self.assertEqual(self.fingerprint(),self.before)
        with self.assertRaises(Recovery):
            self.plan(OTHER)

    def test_real_process_exit_after_unlink_is_not_attributed_or_retried(self):
        proposal=self.plan()
        before=Catalog.remove_one
        pid=os.fork()
        if pid==0:
            try:
                def exit_after(cat,*args,**kw):
                    before(cat,*args,**kw)
                    os._exit(47)
                with patch.object(Catalog,"remove_one",exit_after):
                    self.op.apply(*proposal)
            except BaseException:
                os._exit(99)
            os._exit(98)
        _,status=os.waitpid(pid,0)
        self.assertEqual(os.waitstatus_to_exitcode(status),47)
        self.assertFalse(self.obj.exists())
        self.assertEqual(self.fingerprint(),self.before)
        result=self.result(proposal)
        self.assertEqual(result["state"],"recovery-required")
        self.assertEqual(result["object"]["state"],"intent")
        self.assertEqual(result["object"]["readback"],"absent-removal-not-attributed")
        with self.assertRaises(Recovery):
            self.plan(OTHER)
        with self.assertRaises(Recovery):
            self.op.apply(*proposal)

    @unittest.skipUnless(Path("/usr/bin/ssh-keygen").is_file(),"stock Ed25519 fixture verifier needed")
    def test_stock_backup_and_separately_signed_local_release_fixture_gate_real_disk_effect(self):
        # The authenticated release roster in this fixture is scoped to a
        # deliberately non-production OpenSSH principal and two synthetic image
        # files. The fake stock control models health only; the SQLite/GIF/
        # manifest review and the cache transaction read actual private files.
        case=existing.Existing("test_exact_v1_review_and_persistent_no_writer_copy")
        case.setUp()
        self.addCleanup(case.doCleanups)
        manifest=case.snap/"backup-manifest.json"
        m=json.loads(manifest.read_bytes())
        m["createdAtUtc"]=datetime.now(timezone.utc).isoformat().replace("+00:00","Z")
        manifest.write_bytes(canonical(m))
        backup=ExistingBackup(lambda:replace(case.binding,machine_sha256=self.bind.machine))
        proofsz=self.root/"signed-fixture"
        proofsz.mkdir(0o700)
        keys=proofsz/"proof-key"
        bin="/usr/bin/ssh-keygen"
        toolenv={"PATH":"/usr/bin:/bin","LC_ALL":"C","HOME":"/nonexistent"}
        def command(*argv, data=None):
            return subprocess.run([bin,*argv],input=data,capture_output=True,env=toolenv,cwd=proofsz,timeout=5)
        self.assertEqual(command("-q","-t","ed25519","-N","","-f",str(keys)).returncode,0)
        namespaced="gfctl-cache-test-only"
        allowed=proofsz/"allowed_signers"
        allowed.write_text('fixture-only namespaces="'+namespaced+'" '+(proofsz/"proof-key.pub").read_text().split()[0]+
                           " "+(proofsz/"proof-key.pub").read_text().split()[1]+"\n")
        active,prior=proofsz/"current-image",proofsz/"prior-image"
        active.write_bytes(b"fixture local OCI identity: current")
        prior.write_bytes(b"fixture local OCI identity: previous")
        def file_id(f):return "sha256:"+hashlib.sha256(f.read_bytes()).hexdigest()
        def platform_id(f):return "sha256:"+hashlib.sha256(b"test OCI platform document "+f.read_bytes()).hexdigest()
        pin={"kind":"only-synthetic-pinned-images","latest":["4"*40,file_id(active)],"prior":["6"*40,file_id(prior)],
             "platforms":[platform_id(active),platform_id(prior)]}
        accepted=proofsz/"accepted-images.json"
        accepted.write_bytes(canonical(pin))
        self.assertEqual(command("-Y","sign","-n",namespaced,"-f",str(keys),str(accepted)).returncode,0)
        stock_type=type("SyntheticStock",(),{"load":lambda _:{"owner":"v2","active":None,"generation":1},
                         "boot_id":lambda _:BOOT,"maintenance_idle":lambda _:None,"workload":lambda _:"a"*64})
        def signed_local(b,workload):
            raw=accepted.read_bytes()
            if (command("-Y","verify","-f",str(allowed),"-I","fixture-only","-n",namespaced,
                        "-s",str(accepted)+".sig",data=raw).returncode or json.loads(raw)!=pin
                or file_id(active)!=pin["latest"][1] or file_id(prior)!=pin["prior"][1]
                or [platform_id(active),platform_id(prior)]!=pin["platforms"]):
                raise Blocked("signed test image not retained")
            return c.VerifiedLocalImages(digest(b.current()),workload,time.monotonic_ns(),digest(pin),
                                         *pin["latest"],*pin["prior"],*pin["platforms"])
        self.guard=c.StockProtection(stock_type(),backup,c.VerifiedImageReader(signed_local))
        review=self.plan()
        old=prior.read_bytes()
        prior.write_bytes(b"unexpected altered local image")
        with self.assertRaises(Blocked):self.op.apply(*review)
        prior.write_bytes(old)
        copy=case.snap/"communication-gifs"/(existing.KEY+".gif")
        gif=copy.read_bytes()
        copy.write_bytes(b"x"*len(gif))
        with self.assertRaises(Blocked):self.op.apply(*review)
        copy.write_bytes(gif)
        self.assertEqual(list(self.cat.receipts.iterdir()),[])
        same_bytes=self.plan()
        twin=case.root/"same-bytes-new-inode"
        twin.write_bytes(gif)
        twin.chmod(0o600)
        old_inode=copy.stat().st_ino
        os.replace(twin,copy)
        self.assertNotEqual(old_inode,copy.stat().st_ino)
        with self.assertRaises(Blocked):self.op.apply(*same_bytes)
        # Re-register the actual committed stock fixture bytes before we review.
        expected=case.a.candidates()["snapshots"][0]["manifest_sha256"]
        self.assertEqual(backup.review(case.snap.name,expected)["plan"]["data"]["ef_count"],2)
        result=self.op.apply(*self.plan(OTHER))
        self.assertEqual(result["state"],"complete")
        self.assertGreater(result["free_bytes_delta"],0)
        self.assertEqual(self.fingerprint(),self.before)
        self.assertEqual(copy.read_bytes(),gif)
        self.assertEqual(prior.read_bytes(),old)
        self.assertEqual(list(case.vault.iterdir()),[])


if __name__=="__main__":
    unittest.main()
