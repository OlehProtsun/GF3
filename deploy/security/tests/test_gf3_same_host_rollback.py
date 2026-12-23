"""Real clean local Git/SQLite/WAL/GIF/ledger/fds/atomic current pointer. Fake container backend, not a VM rehearsal."""
from contextlib import contextmanager, closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_gf3_same_host_control as base
import test_gf3_same_host_backup as bp
sys.path.insert(0,str(Path(__file__).resolve().parents[3]/"tools/gfctl"))
from gfctl.adapters import single_host_rollback as rb
from gfctl.adapters import single_host_rollback_data as rows
from gfctl.core import backup_fs as fs


class Physical:
    """The test never sees a running Docker daemon: these two service transitions are explicitly projected."""
    def __init__(self,test):
        self.test=test; self.root=test.root; self.ctrl=test.control
        self.repo=self.root/"standalone-git"; self.repo.mkdir()
        self.git("init","-b","PROD2"); self.git("config","user.name","Synthetic LAB")
        self.git("config","user.email","lab@example.invalid")
        app=self.repo/"FrontEnd"; app.mkdir()
        (app/"version.txt").write_text("1")
        self.git("add","FrontEnd"); self.git("commit","-m","Previous fixture")
        self.prior=self.check(); self.t_tree=self.git("rev-parse","HEAD^{tree}").strip()
        (app/"version.txt").write_text("2")
        self.git("add","FrontEnd"); self.git("commit","-m","Current fixture")
        self.head=self.check(); self.s_tree=self.git("rev-parse","HEAD^{tree}").strip()
        self.old=self.root/("release-"+self.head[:12]+"-test")
        self.old.mkdir(mode=0o700); (self.root/"active").symlink_to(self.old,target_is_directory=True)
        self.cid="4"*64; self.oldid="sha256:"+"4"*64; self.priorid="sha256:"+"5"*64
        self.phase="source"; self.calls=[]; self.interrupt=None; self.drift=None
        self.data=test.src
        self.control=test.control
        self.expected=rows.proof(self.data)
        self.guard_file=self.root/"guard-sentinel"; self.guard_file.write_text("active/admitted")
        self.nginx_file=self.root/"nginx-sentinel"; self.nginx_file.write_text("healthy")
    def git(self,*a):
        p=subprocess.run(["git",*a],cwd=self.repo,stdin=subprocess.DEVNULL,stderr=subprocess.PIPE,stdout=subprocess.PIPE,check=False)
        if p.returncode: raise ValueError("fixture Git operation refused")
        return p.stdout.decode()
    def check(self):
        if self.git("symbolic-ref","HEAD").strip()!="refs/heads/PROD2" or self.git("status","--porcelain","--untracked-files=all"):
            raise ValueError("fixture Git not clean")
        return self.git("rev-parse","HEAD").strip()
    @contextmanager
    def guard(self):
        with base.c.locked(self.test.control.entry,self.test.uid): yield
    def protected(self):
        return {p.name:[p.stat().st_ino,p.read_text()] for p in (self.guard_file,self.nginx_file)}
    def plan(self,request):
        rb.git_pair(self.git,self.head,self.prior,self.s_tree,self.t_tree)
        rb.need(self.phase=="source" and self.placements(None)==(self.head,self.old) and self.drift!="schema")
        checked=rows.proof(self.data); rb.need(checked==self.expected)
        return {"source":self.head,"target":self.prior,"request":request,"source_container":self.cid,
                "source_id":self.oldid,"target_id":self.priorid,"qualification":"a"*64,"data":checked,"protected":self.protected()}
    def static(self,n):
        rb.need(n["qualification"]=="a"*64 and n["protected"]==self.protected() and self.drift!="grant")
        rb.git_pair(self.git,self.head,self.prior,self.s_tree,self.t_tree)
    def source(self,n): return self.old
    def candidate(self,n): return self.root/("candidate-"+n["request"])
    def placements(self,n): return self.check(),(self.root/"active").resolve(strict=True)
    def prepare(self,n):
        p=self.candidate(n)
        if p.exists(): self.verify_candidate(n); return
        p.mkdir(mode=0o700)
        fs.write_json(p/"manifest.json",{"sha":self.prior,"image":self.priorid}); fs.sync_dir(p)
    def verify_candidate(self,n):
        rb.need(fs.read_json(fs.private(self.candidate(n)/"manifest.json"))=={"sha":self.prior,"image":self.priorid})
    def fail(self,step):
        self.calls.append(step)
        if self.interrupt==step: raise RuntimeError("interrupted "+step)
    def source_still_serving(self,n):
        rb.need(self.phase=="source" and self.placements(n)==(self.head,self.old) and self.protected()==n["protected"])
    def stop(self,n):
        self.phase="stopped"
        self.fail("stop")
    def quiet(self,n):
        rb.need(self.phase=="stopped" and rows.proof(self.data,frozen=True)==n["data"]
                and self.protected()==n["protected"])
    def select_git(self,n):
        rb.select_git(self.git,self.check,n["source"],n["target"])
        self.fail("git")
    def select_manifest(self,n):
        l=self.root/"next"; l.symlink_to(self.candidate(n),target_is_directory=True)
        os.replace(l,self.root/"active"); fs.sync_dir(self.root); self.fail("manifest")
    def start(self,n):
        self.fail("start-before"); self.phase="target"; self.fail("start-after")
    def verified(self,n):
        self.verify_candidate(n)
        rb.need(self.phase=="target" and self.placements(n)==(self.prior,self.candidate(n))
                and self.protected()==n["protected"] and self.drift!="health" and rows.proof(self.data)==n["data"])
        return {"request":n["request"],"state":"verified","source":self.head,"target":self.prior,
                "git_head":self.check(),"active_manifest":self.prior,"image_id":self.priorid,"container_id":"6"*64,
                "data_proof_sha256":rb.backup.digest(n["data"]),"protected_sha256":rb.backup.digest(n["protected"]),
                "qualification_sha256":n["qualification"],"restored_database":False,"replay_allowed":False}


@unittest.skipUnless(sys.platform=="linux","Linux locks, real Git and WAL")
class Rollback(unittest.TestCase):
    setUp=base.ControlTest.setUp
    write_private=staticmethod(base.ControlTest.write_private)
    plan_switch=base.ControlTest.plan
    switch=base.ControlTest.switch
    def start(self):
        bp.Backup.init(self); self.rt=Physical(self); self.runtime=lambda _:self.rt
        self.review=rb.plan(self.control,runtime=self.runtime)
        self.req=self.review["control"]["request"]
    def apply(self,token=None):
        return rb.apply(self.control,self.review,token or "ROLLBACK "+self.rt.prior,runtime=self.runtime)
    def inspect(self,typed=""):
        return rb.inspect_request(self.control,self.req,typed=typed,runtime=self.runtime)
    def test_completed_and_reconnected_returns_original_no_db_or_guard_change(self):
        self.start(); before=self.rt.expected; protected=self.rt.protected()
        result=self.apply()
        self.assertTrue(result["committed"]); self.assertFalse(result["restored_database"])
        self.assertEqual(self.rt.calls,["stop","git","manifest","start-before","start-after"])
        self.assertEqual(self.rt.check(),self.rt.prior)
        self.assertEqual(self.control.load()["active"],None)
        self.assertEqual(self.control.load()["requests"][self.req]["result_sha256"],result["result_sha256"])
        self.assertEqual(rows.proof(self.src),before); self.assertEqual(self.rt.protected(),protected)
        self.assertTrue(self.inspect()["historical"])
        with patch.object(self.rt,"start",side_effect=AssertionError("replayed")):
            self.assertEqual(self.apply()["result_sha256"],result["result_sha256"])
        self.live.execute("UPDATE records SET token='new business data after successful operation'");self.live.commit()
        self.control.ingress=lambda:(_ for _ in ()).throw(ValueError("revoked"))
        self.assertTrue(self.inspect()["historical"],"later data is not mistaken for loss of historical proof")
    def test_interrupted_git_can_only_finish_semantically_known_missing_stages(self):
        self.start(); self.rt.interrupt="git"
        with self.assertRaises(RuntimeError): self.apply()
        self.assertEqual(self.rt.placements(None),(self.rt.prior,self.rt.old))
        self.assertEqual(self.inspect()["phase"],"git-intent")
        with self.assertRaises((ValueError,RuntimeError)): self.apply()
        with self.assertRaises((ValueError,RuntimeError)): self.switch(self.plan_switch("return-v1",2))
        self.rt.interrupt=None
        out=self.inspect("RESUME "+self.req)
        self.assertTrue(out["committed"]); self.assertEqual(self.rt.calls.count("git"),1)
        self.assertEqual((self.repo_version(),rows.proof(self.src)),("1",self.rt.expected))
    def repo_version(self): return (self.rt.repo/"FrontEnd/version.txt").read_text()
    def test_business_write_can_cancel_only_confirmed_undispatched_stop(self):
        self.start(); original=self.rt.verify_candidate
        def wrote(n):
            original(n)
            with self.live:self.live.execute("UPDATE records SET token='new committed employee entry'")
        with patch.object(self.rt,"verify_candidate",side_effect=wrote):
            with self.assertRaises((ValueError,RuntimeError)): self.apply()
        self.assertEqual(self.inspect()["phase"],"staged"); self.assertTrue(self.inspect()["cancel_before_stop"])
        self.assertEqual(self.rt.calls,[])
        self.control.ingress=lambda:(_ for _ in ()).throw(ValueError("revoked"))
        out=self.inspect("CANCEL "+self.req); self.assertTrue(out["committed"]); self.assertFalse(out["stop_or_writer_dispatched"])
        self.assertEqual(self.control.load()["active"],None); self.assertEqual(self.inspect()["state"],"no-live-effect")
        self.assertEqual(self.live.execute("SELECT token FROM records").fetchone()[0],"new committed employee entry")
        with self.assertRaises((ValueError,RuntimeError)): self.apply()
    def test_after_first_possible_stop_cancellation_is_never_an_unlock(self):
        self.start();self.rt.interrupt="stop"
        with self.assertRaises(RuntimeError): self.apply()
        self.assertEqual(self.inspect()["phase"],"stop-intent"); self.assertFalse(self.inspect()["cancel_before_stop"])
        with self.assertRaises((ValueError,RuntimeError)): self.inspect("CANCEL "+self.req)
        self.assertEqual(self.control.load()["active"],self.req)
    def test_writer_boundary_never_starts_twice_or_unblocks_on_old_state(self):
        self.start(); self.rt.interrupt="start-before"
        with self.assertRaises(RuntimeError): self.apply()
        self.assertEqual(self.inspect()["state"],"unresolved-writer-boundary")
        with self.assertRaises((ValueError,RuntimeError)): self.inspect("RESUME "+self.req)
        with self.assertRaises((ValueError,RuntimeError)): self.inspect("RECONCILE "+self.req)
        self.assertEqual(self.rt.calls.count("start-before"),1)
        self.assertEqual(self.control.load()["active"],self.req)
    def test_successful_effect_without_reply_is_readback_only(self):
        self.start(); self.rt.interrupt="start-after"
        with self.assertRaises(RuntimeError): self.apply()
        self.control.ingress=lambda:(_ for _ in ()).throw(ValueError("revoked"))
        self.assertFalse(self.inspect()["committed"])
        done=self.inspect("RECONCILE "+self.req)
        self.assertTrue(done["committed"]); self.assertEqual(self.rt.calls.count("start-after"),1)
    def test_health_or_ef_or_data_or_media_change_never_a_success(self):
        self.start(); self.rt.interrupt="start-after"
        with self.assertRaises(RuntimeError): self.apply()
        self.rt.interrupt=None; self.rt.drift="health"
        self.assertEqual(self.inspect()["state"],"unresolved-writer-boundary")
        self.rt.drift=None
        with self.live:self.live.execute("UPDATE records SET token='different, integrity still ok'")
        self.assertEqual(self.live.execute("PRAGMA integrity_check").fetchone()[0],"ok")
        self.assertEqual(self.inspect()["state"],"unresolved-writer-boundary")
        with self.live:self.live.execute("UPDATE records SET token='committed-wal-row'")
        (self.media/self.spare).write_bytes(b"XX")
        self.assertEqual(self.inspect()["state"],"unresolved-writer-boundary")
        (self.media/self.spare).write_bytes(self.payload)
        with self.live:self.live.execute('UPDATE "__EFMigrationsHistory" SET ProductVersion=?',("different",))
        self.assertEqual(self.inspect()["state"],"unresolved-writer-boundary")
        self.assertEqual(self.control.load()["active"],self.req)
    def test_before_effect_wrong_sha_stale_ingress_schema_and_dirty_git_all_refused(self):
        self.start()
        with self.assertRaises((ValueError,RuntimeError)): self.apply("ROLLBACK "+self.rt.head)
        self.rt.drift="schema"
        with self.assertRaises((ValueError,RuntimeError)): self.apply()
        self.rt.drift=None
        p=self.rt.repo/"FrontEnd/version.txt"; p.write_text("dirty")
        with self.assertRaises((ValueError,RuntimeError)): self.apply()
        p.write_text("2"); self.control.ingress=lambda:"f"*64
        with self.assertRaises((ValueError,RuntimeError)): self.apply()
        self.assertEqual(self.rt.calls,[]); self.assertEqual(self.control.load()["active"],None)
        self.assertEqual(self.rt.placements(None),(self.rt.head,self.rt.old))
    def test_inspection_no_replay_after_reboot_or_source_manifest_drift(self):
        self.start(); self.rt.interrupt="manifest"
        with self.assertRaises(RuntimeError): self.apply()
        self.boot.write_text("22222222-2222-3333-4444-555555555555\n"); self.rt.interrupt=None
        self.assertEqual(self.inspect()["phase"],"select-intent")
        with self.assertRaises((ValueError,RuntimeError)): self.inspect("RESUME "+self.req)
        self.assertNotIn("start-before",self.rt.calls)
    def test_pending_guards_and_signed_inputs_are_checked_before_resume(self):
        self.start(); self.rt.interrupt="stop"
        with self.assertRaises(RuntimeError): self.apply()
        self.rt.interrupt=None
        self.rt.nginx_file.write_text("changed")
        with self.assertRaises((ValueError,RuntimeError)): self.inspect("RESUME "+self.req)
        self.assertEqual(self.rt.calls,["stop"])
    def test_git_refuses_ignored_workstation_file_without_moving_the_branch(self):
        self.start(); repo=self.rt.repo; g=self.rt.git
        (repo/".gitignore").write_text("FrontEnd/ignored.txt\n"); g("add",".gitignore")
        kept=repo/"FrontEnd/ignored.txt"; kept.write_bytes(b"old tracked fixture");g("add","-f","FrontEnd/ignored.txt")
        g("commit","-m","Retained fixture"); target=self.rt.check(); targettree=g("rev-parse","HEAD^{tree}").strip()
        g("rm","FrontEnd/ignored.txt");g("commit","-m","Current fixture")
        head=self.rt.check(); srctree=g("rev-parse","HEAD^{tree}").strip()
        kept.write_bytes(b"new unmanaged bytes"); self.assertEqual(self.rt.check(),head)
        rb.git_pair(g,head,target,srctree,targettree)
        with self.assertRaises((ValueError,RuntimeError)): rb.select_git(g,self.rt.check,head,target)
        self.assertEqual(self.rt.check(),head); self.assertEqual(kept.read_bytes(),b"new unmanaged bytes")
    def test_cannot_tamper_completed_receipt_or_unqualified_market(self):
        self.start(); self.apply()
        p=rb._area(self.control,self.req); last=p/"10-verified.json"
        doc=fs.read_json(last); doc["payload"]["image_id"]="sha256:"+"8"*64
        self.write_private(last,doc)
        with self.assertRaises((ValueError,RuntimeError)): self.inspect()


class StartupMountPolicy(unittest.TestCase):
    """Fixed persisted and live mount identity, with projected Docker process metadata."""
    def setUp(self):
        import tempfile
        self.home=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source=self.home/'trusted-startup'; self.source.mkdir()
        self.proc=self.home/'proc'; self.visible=self.proc/'42/root/run/gfctl'; self.visible.mkdir(parents=True)
        self.app={'Id':'a'*64,'State':{'Pid':42,'Running':True}}
        self.view=(b'1',b'0::/system.slice/docker-'+b'a'*64+b'.scope\n','pid:[1]','mnt:[2]')
        self.enterContext(patch.object(rb,'STARTUP_ROOT',self.source))
        self.enterContext(patch.object(rb.workload,'PROC',self.proc))
        self.enterContext(patch.object(rb.workload,'_host_kernel_views'))
        self.identity=self.enterContext(patch.object(rb.workload,'_proc_identity',return_value=self.view))
        self.enterContext(patch.object(rb,'trusted_file',side_effect=lambda p,_:p.read_bytes()))
        for name in rb.ENROLLED:
            (self.source/name).write_bytes(b'exact')
            (self.visible/name).write_bytes(b'exact')
        self.config={'services':{'gf3-app':{'volumes':[{'type':'volume','source':'gf3-data','target':'/data'}, *[
            {'type':'bind','source':str(self.source/name),'target':'/run/gfctl/'+name,'read_only':True,
             'bind':{'create_host_path':False}} for name in rb.ENROLLED]]}}}

    def test_exact_persisted_noncreating_mounts(self):
        rb._compose_mounts(self.config,'gf3-data')
        bind=self.config['services']['gf3-app']['volumes'][1]
        for change in ({'source':str(self.home/'wrong')},{'read_only':False},{'bind':{}},
                       {'bind':{'create_host_path':True}}):
            old=dict(bind);bind.update(change)
            with self.assertRaises(rb.Blocked):rb._compose_mounts(self.config,'gf3-data')
            bind.clear();bind.update(old)

    def test_same_bytes_are_not_same_inode_and_control_refuses(self):
        from types import SimpleNamespace
        original=Path.lstat
        def root_record(path):
            s=original(path)
            return SimpleNamespace(st_mode=s.st_mode,st_uid=0,st_nlink=s.st_nlink,st_dev=s.st_dev,st_ino=s.st_ino)
        with patch.object(Path,'lstat',root_record), patch.object(rb.os,'statvfs',return_value=SimpleNamespace(f_flag=os.ST_RDONLY)):
            with self.assertRaises(rb.Blocked):rb._live_startup_mounts(self.app)
        # Nothing was written by the authorization check, despite identical contents.
        for name in rb.ENROLLED:
            self.assertEqual((self.source/name).read_bytes(),(self.visible/name).read_bytes())

    def test_live_mount_readonly_and_pid_identity_required(self):
        from types import SimpleNamespace
        original=Path.lstat
        def mapped_record(path):
            if path.parent==self.visible:path=self.source/path.name
            s=original(path)
            return SimpleNamespace(st_mode=s.st_mode,st_uid=0,st_nlink=s.st_nlink,st_dev=s.st_dev,st_ino=s.st_ino)
        with patch.object(Path,'lstat',mapped_record), patch.object(rb.os,'statvfs',return_value=SimpleNamespace(f_flag=os.ST_RDONLY)) as opts:
            rb._live_startup_mounts(self.app)
            opts.return_value=SimpleNamespace(f_flag=0)
            with self.assertRaises(rb.Blocked):rb._live_startup_mounts(self.app)
            opts.return_value=SimpleNamespace(f_flag=os.ST_RDONLY)
            self.identity.side_effect=[self.view,(b'2',*self.view[1:])]
            with self.assertRaises(rb.Blocked):rb._live_startup_mounts(self.app)


class CleanRollbackStop(unittest.TestCase):
    def test_only_exact_clean_exit_allows_next_phase(self):
        started="2026-12-23T09:00:00Z"
        state=dict(Running=False,Status="exited",Pid=0,ExitCode=0,OOMKilled=False,Error="",Dead=False,
                   Restarting=False,Paused=False,StartedAt=started,FinishedAt="2026-12-23T09:01:00Z")
        rb._clean_exit(state,started)
        for k,v in (("Running",True),("Status","restarting"),("Pid",1),("ExitCode",137),("ExitCode",False),
                    ("OOMKilled",True),("Error","failed"),("Dead",True),("Restarting",True),("Paused",True),
                    ("StartedAt","2026-12-23T09:00:01Z"),("FinishedAt",started),("FinishedAt","0001-01-01T00:00:00Z")):
            with self.subTest(field=k,value=v),self.assertRaises(rb.Blocked):
                rb._clean_exit({**state,k:v},started)

    def test_rollback_stop_has_only_graceful_fixed_command(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        n={"source":"a"*40,"source_container":"b"*64,"source_id":"sha256:"+"c"*64,
           "data":{"schema":"d"*64},"app_runtime_sha256":"e"*64}
        r=SimpleNamespace(container=Mock(return_value={"Id":n["source_container"],"Image":n["source_id"],"State":{"Running":True}}),
                          docker_data_users=Mock(),command=Mock())
        adapter=rb.Installed.__new__(rb.Installed);adapter.r=r;adapter.db=lambda:Path('/synthetic/db')
        adapter.source=lambda _:Path('/synthetic/source');adapter.placements=lambda _:(n['source'],adapter.source(n))
        with patch.object(rb,"_app_policy",return_value=n["app_runtime_sha256"]):adapter.stop(n)
        r.command.assert_called_once_with("docker","container","stop","--signal=SIGTERM","--timeout=-1","--",n["source_container"],timeout=75)
