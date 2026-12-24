"""Signed, isolated publisher crash and owner proof; kernel lifecycle/health is not synthesized as a native VM pass.

Actual staged publisher/site/approval signatures, original historical menu and source bytes, kernel file locks,
atomic placement, home-site SSHSIG, boot-bound plan and return use private file paths in a mapped UID namespace.
Only the *fixture* host facts/rescue supervisor/scheduler and application readback replace real machine services.
"""
from pathlib import Path
import gzip
import fcntl
import pty
import select
import shutil
import shlex
import sqlite3
import signal
import termios
import time
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import test_stage as prior
import commission as publish
import manifest
import stage as s

HERE=Path(__file__).resolve().parents[3]
BOOT1="11111111-2222-3333-4444-555555555555"
BOOT2="99999999-2222-3333-4444-555555555555"
BOOT3="33333333-2222-3333-4444-555555555555"
RID=prior.RID
NOW=prior.NOW


@unittest.skipUnless(sys.platform=="linux" and os.geteuid()==0,"isolated mapped-root Linux required")
class CommissionTest(unittest.TestCase):
    def setUp(self):
        # Secure stage path chains on Debian/Ubuntu deliberately reject world-writable /tmp ancestors.
        self.enterContext(patch.object(tempfile,"tempdir",str(Path(__file__).resolve().parent)))
        self.fx=prior.StagingTest("test_real_signatures_and_stock_locks_stage_exact_nonactive_payload")
        self.fx.setUp();self.addCleanup(self.fx.doCleanups)
        h=self.fx;p=h.p
        self.signer=h.private/"site"; self.alias=p/"gfctl";self.alias.symlink_to(h.leg["menu"])
        self.enterContext(patch.object(publish,"ALIAS",self.alias))
        self.etc=p/"etc";self.var=p/"state";self.etc.mkdir();self.var.mkdir()
        self.machine=p/"machine";self.machine.write_text("b"*32+"\n")
        self.boot=p/"boot";self.boot.write_text(BOOT1+"\n")
        self.scheduler=p/"scheduler";self.scheduler.mkdir();self.q=p/"at";self.q.mkdir()
        (self.scheduler/"offsite.service").write_text("[Service]\nExecStart=/bin/true\n")
        self.native_scheduler_calls=[]
        self.host_machine=s.sha(("gf3-same-host-release-v1:"+"b"*32).encode())
        def host():
            return {**h.host,"machine_sha256":self.host_machine,
                    "boot_sha256":s.sha(("gf3-managed-hook-commissioning-boot-v1:"+self.boot.read_text().strip()).encode())}
        self.enterContext(patch.object(s,"site_facts",host))
        self.original=gzip.decompress((HERE/"deploy/security/tests/fixtures/gfctl-v1-menu-582200f6.gz").read_bytes())
        h.leg["menu"].write_bytes(self.original)
        self.enterContext(patch.object(s,"MENU",{s.sha(self.original)}))
        self.t=NOW
        # The publisher must sign the exact *current* product core, not the historic predecessor used by the stage-only suite.
        repo=p/"source";repo.mkdir();prefix=repo/"deploy/security";prefix.mkdir(parents=True)
        for name,_ in {**s.PAYLOAD,**s.PRESERVED}.values():(prefix/name).write_bytes((HERE/"deploy/security"/name).read_bytes())
        def git(*args):
            return subprocess.check_output(("/usr/bin/git","-C",str(repo),*args),cwd="/",
                    env={"PATH":os.defpath,"LC_ALL":"C","HOME":str(p),"GIT_CONFIG_NOSYSTEM":"1"},stderr=subprocess.DEVNULL)
        git("init","-q");git("add","deploy");git("-c","user.name=LAB","-c","user.email=lab@localhost.invalid",
                "-c","commit.gpgsign=false","commit","-qm","Pin one-host LAB fixture sources")
        src=git("rev-parse","HEAD").decode().strip();b=manifest.source_material(repo,src)
        publisher=h.seal("manifest.json",b,"publisher")
        for role,(name,_) in s.PAYLOAD.items():(h.inbox/name).write_bytes((prefix/name).read_bytes())
        before=s.stock()
        site={"schema":1,"engine":"gf3-stock-same-host-release-v1","machine_sha256":self.host_machine,"source":src,
              "sha256":{"menu":before["menu"],"maintenance":before["maintenance"],**{k:v["sha256"] for k,v in b["payload"].items()}}}
        signed_site=h.seal("review.json",site,"site")
        h.op={**h.op,**host(),"source":src,"package_sha256":s.sha(publisher),"review_sha256":s.sha(signed_site),
                    "legacy_sha256":s.sha(s.canonical(before))}
        h.approve=h.seal("approval.json",h.op,"approval");h.do()
        self.guard={k:(path.stat().st_ino,path.read_bytes()) for k,path in h.leg.items() if k in s.PRESERVED}
        self.data={path:(path.stat().st_ino,path.read_bytes()) for path in h.runtime.iterdir()}
        self.key=h.trust/"operator-cold"
        pub=(h.trust/"site").read_bytes().split()[-1]
        self.key.write_bytes(b'gf3-operator-cold namespaces="gf3-same-host-operator-commission-v1" ssh-ed25519 '+pub+b'\n')
        native_load=publish.load_reviewed_control
        def bound(raw,origin):
            c=native_load(raw,origin)
            control=c.Control; collect=c.scheduler_inventory
            c.LEGACY_ALIAS=self.alias;c.COLD_KEY=self.key
            def scan(**kwargs):
                self.native_scheduler_calls.append(kwargs.get("rescue",False))
                return collect(uid=0,roots=(self.scheduler,),at_spools=(self.q,),jobs=("/usr/bin/true",),**{
                         "rescue":kwargs.get("rescue",False)})
            c.scheduler_inventory=scan
            c.Control=lambda:control(policy=self.etc/"review",state=self.var/"state.json",prepare=h.locks[0],deploy=h.locks[1],
                       files={name:h.leg[name] for name in c.FILES},labs=(self.etc/"lab-deny",),machine=self.machine,
                       boot=self.boot,workload=lambda:"d"*64, now=lambda:self.t, candidate=lambda _:None)
            self.c=c;return c
        self.enterContext(patch.object(publish,"load_reviewed_control",side_effect=bound))
        self.enterContext(patch.object(publish,"rescue",return_value=None))

    def issue(self,key=None):
        return self.seal_cold(publish.challenge(RID,self.t),key)

    def seal_cold(self,d,key=None):
        raw=s.canonical(d);out=self.fx.inbox/"operator-cold.json"
        out.write_bytes(raw)
        sig=subprocess.check_output(("/usr/bin/ssh-keygen","-Y","sign","-n",self.c.COLD_NAMESPACE,
                                     "-f",str(key or self.signer),"-"),input=raw,stderr=subprocess.DEVNULL,timeout=10)
        out.with_suffix(".json.sig").write_bytes(sig);return s.sha(raw)

    def test_signed_obsolete_schema_and_old_raw_inventory_cannot_publish(self):
        plan=publish.challenge(RID,self.t);c=self.c;ctl=c.Control()
        rows=c._scheduler_inventory_rows(roots=(self.scheduler,),at_spools=(self.q,),jobs=("/usr/bin/true",),rescue=True)
        old={**plan,"kind":"gf3-same-host-cold-commission/1"};old_raw=c.digest(rows)
        old_v2=c.digest(["gf3-same-host-scheduler/2",rows])
        old2={**plan,"kind":"gf3-same-host-cold-commission/2","scheduler_sha256":old_v2}
        self.assertEqual(plan["kind"],"gf3-same-host-cold-commission/3")
        self.assertEqual(plan["scheduler_sha256"],c.scheduler_profile_digest(rows))
        self.assertNotEqual(plan["scheduler_sha256"],old_raw);self.assertNotEqual(plan["scheduler_sha256"],old_v2)
        for discarded in (old,old2,{**plan,"scheduler_sha256":old_v2},{**plan,"kind":old2["kind"]},
                          {**plan,"scheduler_sha256":old_raw},{**old,"scheduler_sha256":old_raw}):
            confirm=self.seal_cold(discarded)
            proof=self.fx.inbox/"operator-cold.json"
            c.verify_cold_signature(proof.read_bytes(),proof.with_suffix(".json.sig").read_bytes(),self.key,uid=0)
            with self.assertRaisesRegex(s.Refused,"exact-host-and-scheduler-review-required"):
                publish.apply(RID,confirm,clock=lambda:self.t)
            self.assertFalse(any(os.path.lexists(p) for p in (ctl.incomplete,ctl.state,ctl.original_menu,
                                     self.fx.leg["control"],*(ctl.state.parent/n for n in publish.BINDINGS))))
            self.assertEqual(self.fx.leg["menu"].read_bytes(),self.original)
        self.verify_unchanged()

    def test_validly_signed_legacy_grant_in_retained_hold_is_not_resealed_or_replayed(self):
        # A real process has fsynced the intent and exited. Correct site signatures for /1 or /2 are not /3.
        self.interrupted("hold");c=self.c;ctl=c.Control();path=ctl.incomplete
        partial=s.decode(path.read_bytes());self.assertEqual(len(partial["grants"]),1)
        original=partial["grants"][0]["cold"]
        rows=c._scheduler_inventory_rows(roots=(self.scheduler,),at_spools=(self.q,),jobs=("/usr/bin/true",),rescue=True)
        for version,old_digest in ((1,c.digest(rows)),(2,c.digest(["gf3-same-host-scheduler/2",rows]))):
            old={**original,"kind":f"gf3-same-host-cold-commission/{version}","scheduler_sha256":old_digest}
            self.seal_cold(old);proof=self.fx.inbox/"operator-cold.json";sig=proof.with_suffix(".json.sig").read_bytes()
            c.verify_cold_signature(s.canonical(old),sig,self.key,uid=0)
            partial["grants"]=[{"cold":old,"signature":sig.decode("ascii")}]
            path.write_bytes(s.canonical(partial));before=(path.stat().st_ino,path.stat().st_mtime_ns,path.read_bytes())
            with self.assertRaisesRegex(s.Refused,"unknown-prior-cold-grant"):publish.challenge(RID,self.t)
            with self.assertRaisesRegex(s.Refused,"keep-rescue"):publish.cold_status(RID)
            self.assertEqual(before,(path.stat().st_ino,path.stat().st_mtime_ns,path.read_bytes()))
        self.assertEqual(self.fx.leg["menu"].read_bytes(),self.original)
        self.assertFalse(any(os.path.lexists(p) for p in (ctl.state,ctl.original_menu,self.fx.leg["control"],
                                                            *(ctl.state.parent/n for n in publish.BINDINGS))))
        self.verify_unchanged()

    def test_current_standalone_publisher_refuses_an_older_staged_control_for_challenge_and_exit(self):
        # Mixed installer/stage is not compatibility. Keep the fixture stock slots untouched, including in readback.
        load=publish.load_reviewed_control
        for version,profile in ((1,1),(2,2),(3,2)):
            def obsolete(raw,origin):
                c=load(raw,origin);c.COLD_KIND=f"gf3-same-host-cold-commission/{version}"
                c.SCHEDULER_PROFILE=f"gf3-same-host-scheduler/{profile}";return c
            with patch.object(publish,"load_reviewed_control",side_effect=obsolete):
                with self.assertRaisesRegex(s.Refused,"staged-control-lacks-current-scheduler-profile"):
                    publish.challenge(RID,self.t)
                with self.assertRaisesRegex(s.Refused,"staged-control-lacks-current-scheduler-profile"):
                    publish.cold_status(RID)
        self.assertFalse(os.path.lexists(self.c.Control().incomplete));self.verify_unchanged()

    def verify_unchanged(self):
        for role,(ino,raw) in self.guard.items():
            f=self.fx.leg[role];self.assertEqual((f.stat().st_ino,f.read_bytes()),(ino,raw))
        for f,(ino,raw) in self.data.items():self.assertEqual((f.stat().st_ino,f.read_bytes()),(ino,raw))

    def test_explicit_cold_publication_then_boot_exclusion_real_owner_and_return_with_stock_bytes_intact(self):
        confirm=self.issue();r=publish.apply(RID,confirm,clock=lambda:self.t)
        self.assertEqual((r["owner"],r["generation"],r["activation_authorized"]),("v1",0,False))
        c=self.c;ctl=c.Control()
        rid="7"*32
        with self.assertRaisesRegex(c.Refused,"cold boot"):
            with ctl.both_locks(switching=True):ctl.plan(ctl.load(),"activate-v2",rid)
        self.boot.write_text(BOOT2+"\n")
        with ctl.both_locks(switching=True):p=ctl.plan(ctl.load(),"activate-v2",rid)
        self.assertTrue(ctl.apply("activate-v2",rid,p["issued"],c.digest(p))[0])
        self.assertEqual((ctl.load()["owner"],ctl.load()["generation"]),("v2",1))
        self.boot.write_text(BOOT3+"\n")
        self.assertEqual((ctl.load()["owner"],ctl.load()["generation"]),("v2",1))
        with ctl.both_locks(switching=True):back=ctl.plan(ctl.load(),"return-v1","8"*32)
        self.assertTrue(ctl.apply("return-v1",back["request"],back["issued"],c.digest(back))[0])
        self.assertEqual((ctl.load()["owner"],ctl.load()["generation"],ctl.load()["active"]),("v1",2,None))
        self.assertEqual(ctl.original_menu.read_bytes(),self.original)
        self.assertEqual(self.alias.read_bytes(),c.MENU_WRAPPER)
        self.assertIn(True,self.native_scheduler_calls);self.assertIn(False,self.native_scheduler_calls)
        self.verify_unchanged()

    def test_actual_returned_v1_menu_lost_before_first_selection_can_reconcile_without_replay(self):
        confirm=self.issue();publish.apply(RID,confirm,clock=lambda:self.t);c=self.c;ctl=c.Control()
        self.boot.write_text(BOOT2+"\n")
        for action,rid in (("activate-v2","6"*32),("return-v1","7"*32)):
            with ctl.both_locks(switching=True):p=ctl.plan(ctl.load(),action,rid)
            ctl.apply(action,rid,p["issued"],c.digest(p))
        self.assertEqual((ctl.load()["owner"],ctl.load()["generation"]),("v1",2))
        baseline=tuple(self.fx.p/x for x in ("protected-backup-dir","protected-v1-state"))
        for path in baseline:path.mkdir(mode=0o700)
        c.V1_BEFORE_WRITE_DIRS=baseline
        master,slave=pty.openpty();pid=os.fork()
        if pid==0:
            try:
                os.setsid();fcntl.ioctl(slave,termios.TIOCSCTTY,0)
                for n in (0,1,2):os.dup2(slave,n)
                os.close(master);os.close(slave)
                os.unshare(os.CLONE_NEWNS|os.CLONE_NEWNET)
                subprocess.run(("/usr/bin/mount","--make-rprivate","/"),check=True)
                subprocess.run(("/usr/bin/mount","-t","tmpfs","-o","nosuid,nodev,mode=755","tmpfs","/var"),check=True)
                assert any(" /var " in l and " - tmpfs " in l for l in Path("/proc/self/mountinfo").read_text().splitlines())
                Path("/var/backups/gf3").mkdir(parents=True);Path("/var/lib/gfctl").mkdir(parents=True)
                os.environ["TERM"]="xterm"
                # Actual exact pinned Bash/Linux help, then the original interactive menu in the returned v1 generation.
                assert ctl.legacy_menu(["help"])==0
                os._exit(ctl.legacy_menu([]))
            except BaseException:
                import traceback
                traceback.print_exc();os._exit(9)
        os.close(slave);out=b""
        try:
            until=time.monotonic()+15
            while b"Select operation:" not in out and time.monotonic()<until:
                if select.select([master],[],[],.2)[0]:
                    try:out+=os.read(master,65536)
                    except OSError:break
            self.assertIn(b"gfctl offsite-backup",out,out[-900:])
            self.assertIn(b"Select operation:",out,out[-900:])
            row=ctl.menu_record();self.assertEqual(row["result"],"no-command")
            with self.assertRaisesRegex(c.Refused,"busy"):ctl.reconcile_no_command(row["request"])
        finally:
            try:os.killpg(pid,signal.SIGHUP)
            except ProcessLookupError:pass
            os.close(master);os.waitpid(pid,0)
        for _ in range(100):
            try:r=ctl.reconcile_no_command(row["request"]);break
            except c.Refused as exc:
                self.assertIn("busy",str(exc));time.sleep(.02)
        else:self.fail("real legacy session did not release its inherited file description")
        self.assertFalse(r["replayed_readback"]);self.assertEqual(r["result"],"reconciled-no-command")
        self.assertTrue(ctl.reconcile_no_command(row["request"])["replayed_readback"])
        self.assertEqual((ctl.load()["owner"],ctl.load()["generation"]),("v1",2))
        self.verify_unchanged()

    def test_command_may_have_run_receipt_cannot_be_reconciled_even_with_healthy_workload_and_free_locks(self):
        confirm=self.issue();publish.apply(RID,confirm,clock=lambda:self.t);c=self.c;ctl=c.Control()
        self.boot.write_text(BOOT2+"\n");rid="5"*32
        with ctl.legacy_session({},terminal=True) as (fd,ticket):
            state=ctl.load();d={"kind":"gf3-v1-operator-session/2","generation":0,"boot":BOOT2,"request":rid,
                "result":"no-command","before":ctl.workload(),"review":state["review"],"ingress":ctl.ingress()}
            c.write_state(ctl.menu_journal,d)
            ctl.mark_v1_selection({c.ENTRY_ENV:str(fd),c.TICKET_ENV:ticket,c.V1_SESSION_ENV:rid})
        self.assertEqual(ctl.menu_record()["result"],"command-possible")
        with self.assertRaisesRegex(c.Refused,"may have run"):ctl.reconcile_no_command(rid)
        self.boot.write_text(BOOT3+"\n")
        with self.assertRaisesRegex(c.Refused,"may have run"):ctl.reconcile_no_command(rid)
        with self.assertRaisesRegex(c.Refused,"uncertain"):ctl.menu_idle()
        self.verify_unchanged()

    @unittest.skipUnless(os.environ.get("GFCTL_TEST_NOBLE_SQLITE_ROOT"),"optional signed Ubuntu Noble SQLite fixture")
    def test_returned_v1_real_sqlite_backup_reopens_same_wal_rows_and_media_stays_untouched(self):
        # This opt-in selects only the two EXACT approved binaries, not a command, address, or host path to mutate.
        pkg=Path(os.environ["GFCTL_TEST_NOBLE_SQLITE_ROOT"])
        exe=pkg/"usr/bin/sqlite3";library=pkg/"usr/lib/x86_64-linux-gnu/libsqlite3.so.0.8.6"
        pins=("9df15b6603ac0b6a7255ee89424ca6379b5e89d78ba8a8b2090a8f7bf3f05eff",
              "e28687d6bcda2a6075718526349f902dbafacc14d71d0724f15979fd1509c973")
        bins=(exe.read_bytes(),library.read_bytes())
        self.assertEqual(tuple(s.sha(raw) for raw in bins),pins)
        confirm=self.issue();publish.apply(RID,confirm,clock=lambda:self.t);c=self.c;ctl=c.Control()
        self.boot.write_text(BOOT2+"\n")
        for action,rid in (("activate-v2","6"*32),("return-v1","7"*32)):
            with ctl.both_locks(switching=True):p=ctl.plan(ctl.load(),action,rid)
            ctl.apply(action,rid,p["issued"],c.digest(p))
        self.assertEqual((ctl.load()["owner"],ctl.load()["generation"]),("v1",2))
        area=self.fx.runtime/"test-volume";area.mkdir();db=area/"SQLite.db"
        gif=area/"communication-gifs";gif.mkdir();g=gif/"retained.gif";g.write_bytes(b"GIF89a-qualification")
        cn=sqlite3.connect(db);self.addCleanup(cn.close)
        cn.execute("CREATE TABLE history(id INTEGER PRIMARY KEY, label TEXT NOT NULL)")
        cn.execute("INSERT INTO history(label) VALUES ('before-wal')");cn.commit()
        self.assertEqual(cn.execute("PRAGMA journal_mode=WAL").fetchone()[0],"wal")
        cn.execute("PRAGMA wal_autocheckpoint=0")
        cn.executemany("INSERT INTO history(label) VALUES (?)",[("wal-two",),("wal-three",)]);cn.commit()
        rows=cn.execute("select id,label from history order by id").fetchall()
        before={p:(p.stat().st_ino,s.sha(p.read_bytes())) for p in (db,area/"SQLite.db-wal",g)}
        result=self.fx.p/"reopened-v1-backup.sqlite"
        master,slave=pty.openpty();pid=os.fork()
        if pid==0:
            try:
                os.setsid();fcntl.ioctl(slave,termios.TIOCSCTTY,0)
                for n in (0,1,2):os.dup2(slave,n)
                os.close(master);os.close(slave);os.unshare(os.CLONE_NEWNS|os.CLONE_NEWNET)
                subprocess.run(("/usr/bin/mount","--make-rprivate","/"),check=True)
                for path in ("/var","/usr/local"):
                    subprocess.run(("/usr/bin/mount","-t","tmpfs","-o","nosuid,nodev,mode=755","tmpfs",path),check=True)
                mountinfo=Path("/proc/self/mountinfo").read_text().splitlines()
                assert all(any((" "+p+" ") in row and " - tmpfs " in row for row in mountinfo) for p in ("/var","/usr/local"))
                cmd=Path("/usr/local/bin");cmd.mkdir();bl=Path("/usr/local/lib/fixture");bl.mkdir(parents=True)
                for dest,raw,pin in zip((bl/"sqlite3",bl/"libsqlite3.so.0"),bins,pins):
                    dest.write_bytes(raw);dest.chmod(0o755);assert s.sha(dest.read_bytes())==pin
                sql=cmd/"sqlite3";sql.write_text('#!/bin/sh\nLD_LIBRARY_PATH=/usr/local/lib/fixture exec /usr/local/lib/fixture/sqlite3 "$@"\n')
                sql.chmod(0o755)
                # The sole mocked read is the native Docker mount lookup; unknown argv and mutations fail.
                docker=cmd/"docker";docker.write_text('#!/bin/sh\n[ "$#" = 4 ] && [ "$1" = inspect ] && '
                     '[ "$2" = gf3-gf3-app-1 ] && [ "$3" = --format ] && [ "$4" = '+shlex.quote(
                     '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Source}}{{end}}{{end}}')+' ] || exit 97\n'
                     +'printf "%s\\n" '+shlex.quote(str(area))+'\n');docker.chmod(0o755)
                assert ctl.legacy_menu(["backup"])==0
                copies=list(Path("/var/backups/gf3").glob("gf3-*.sqlite"));assert len(copies)==1
                shutil.copyfile(copies[0],result);os._exit(0)
            except BaseException:
                import traceback
                traceback.print_exc();os._exit(9)
        os.close(slave);out=b""
        try:
            until=time.monotonic()+15
            while time.monotonic()<until:
                if select.select([master],[],[],.3)[0]:
                    try:out+=os.read(master,65536)
                    except OSError:break
            _,st=os.waitpid(pid,0);self.assertEqual(os.waitstatus_to_exitcode(st),0,out[-1200:])
        finally:os.close(master)
        self.assertIn(b"Backup created and verified",out)
        with sqlite3.connect("file:"+str(result)+"?mode=ro",uri=True) as restored:
            self.assertEqual(restored.execute("PRAGMA integrity_check").fetchall(),[("ok",)])
            self.assertEqual(restored.execute("select id,label from history order by id").fetchall(),rows)
        restored.close()
        self.assertGreater(result.stat().st_size,0)
        # The historic v1 sqlite3 CLI opens its source normally; SQLite may checkpoint the WAL on close.
        # Compare *committed contents* on independent reopen, not an invalid promise of a fixed WAL inode/size.
        with sqlite3.connect("file:"+str(db)+"?mode=ro",uri=True) as reopened:
            self.assertEqual(reopened.execute("PRAGMA integrity_check").fetchall(),[("ok",)])
            self.assertEqual(reopened.execute("select id,label from history order by id").fetchall(),rows)
        reopened.close()
        self.assertEqual(db.stat().st_ino,before[db][0])
        self.assertEqual((g.stat().st_ino,s.sha(g.read_bytes())),before[g])
        print("V1_RETURN_SQLITE_BACKUP bytes=%d reopened_rows=%d integrity=ok source_rows=%d media_hash_equal=true wal_present_after=%s" %
              (result.stat().st_size,len(rows),len(rows),(area/"SQLite.db-wal").exists()),flush=True)
        self.assertEqual(ctl.menu_record()["result"],"terminal-exit")
        self.verify_unchanged()

    def test_interrupted_publication_in_rescue_refuses_both_and_recovers_requiring_new_boot(self):
        confirm=self.issue()
        def interrupted(phase):
            if phase=="menu":raise ConnectionError("isolated loss of commissioning console")
        with self.assertRaises(ConnectionError):publish.apply(RID,confirm,clock=lambda:self.t,checkpoint=interrupted)
        ctl=self.c.Control();self.assertTrue(ctl.incomplete.is_file())
        with self.assertRaisesRegex(self.c.Refused,"commissioning is incomplete"):ctl.load()
        self.boot.write_text(BOOT2+"\n")
        with self.assertRaisesRegex(s.Refused,"exact-host-and-scheduler"):publish.apply(RID,confirm,clock=lambda:self.t)
        self.t+=10;confirm=self.issue()
        self.assertEqual(publish.apply(RID,confirm,clock=lambda:self.t)["generation"],0)
        c=self.c;ctl=c.Control()
        with self.assertRaisesRegex(c.Refused,"cold boot"):ctl.ingress()
        self.boot.write_text(BOOT3+"\n")
        self.assertRegex(ctl.ingress(),r"^[0-9a-f]{64}$")
        self.verify_unchanged()

    def interrupted(self,phase):
        # Actual process loss; no Python cleanup/finally in the dying publisher.
        original=self.issue()
        p=os.fork()
        if p==0:
            try:publish.apply(RID,original,clock=lambda:self.t,checkpoint=lambda x:os._exit(89) if x==phase else None)
            finally:os._exit(90)
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(p,0)[1]),89)
        with self.assertRaisesRegex(s.Refused,"keep-rescue"):publish.cold_status(RID)
        self.boot.write_text(BOOT2+"\n");self.t+=360
        with self.assertRaisesRegex(s.Refused,"fresh-cold-publication"):publish.apply(RID,original,clock=lambda:self.t)

    def cut_and_resume(self,phase):
        self.assertEqual(publish.cold_status(RID)["result"],"COLD_STOCK_V1_UNTOUCHED")
        self.interrupted(phase);fresh=self.issue();publish.apply(RID,fresh,clock=lambda:self.t)
        ctl=self.c.Control()
        with self.assertRaisesRegex(self.c.Refused,"cold boot"):ctl.ingress()
        one=publish.cold_status(RID)
        self.assertEqual(one["result"],"COLD_PUBLICATION_COMPLETE_V1_ONLY");self.assertFalse(one["writes"])
        self.assertEqual(publish.cold_status(RID),one)
        self.assertEqual(ctl.load()["owner"],"v1")
        self.verify_unchanged()

    def test_real_loss_after_hold_then_fresh_cold_recovery(self):self.cut_and_resume("hold")
    def test_real_loss_after_cold_record_then_fresh_cold_recovery(self):self.cut_and_resume("cold-record")
    def test_real_loss_after_signature_then_fresh_cold_recovery(self):self.cut_and_resume("cold-signature")
    def test_real_loss_after_final_receipt_then_fresh_cold_recovery(self):self.cut_and_resume("publication-receipt")

    def test_unknown_predecessor_cannot_be_replaced_during_renewal(self):
        self.interrupted("publication-receipt")
        sig=self.var/publish.BINDINGS[1];sig.write_bytes(b"fixture unknown")
        with self.assertRaisesRegex(s.Refused,"unknown-prior-publication"):self.issue()
        self.assertEqual(sig.read_bytes(),b"fixture unknown")
        with self.assertRaisesRegex(s.Refused,"keep-rescue"):publish.cold_status(RID)
        self.verify_unchanged()

    def test_unclaimed_operator_entry_or_v1_session_cannot_start_cold_publication(self):
        self.issue()  # Capture the real reviewed Control module before injecting an orphan.
        for path in (self.c.Control().entry,self.c.Control().menu_journal):
            with self.subTest(path=path):
                path.write_bytes(b"pre-existing");path.chmod(0o600)
                with self.assertRaisesRegex(s.Refused,"unclaimed-operator-state-keep-rescue"):
                    self.issue()
                self.assertEqual(path.read_bytes(),b"pre-existing")
                self.assertFalse(os.path.lexists(self.c.Control().incomplete))
                path.unlink()
        self.verify_unchanged()

    def test_completed_readback_refuses_missing_receipt_and_cannot_reexecute(self):
        confirm=self.issue();publish.apply(RID,confirm,clock=lambda:self.t)
        self.assertEqual(publish.cold_status(RID)["owner"],"v1")
        with self.assertRaises(ValueError):publish.apply(RID,confirm,clock=lambda:self.t)
        (self.var/publish.BINDINGS[2]).unlink()
        with self.assertRaises((ValueError,FileNotFoundError)):publish.cold_status(RID)

    def test_forged_or_expired_consent_and_real_pending_job_never_begin_publication(self):
        wrong=self.issue(key=self.fx.private/"publisher")
        with self.assertRaisesRegex(ValueError,"not authorized"):publish.apply(RID,wrong,clock=lambda:self.t)
        self.assertFalse(self.c.Control().incomplete.exists())
        confirm=self.issue();self.t+=301
        with self.assertRaisesRegex(s.Refused,"fresh-cold"):publish.apply(RID,confirm,clock=lambda:self.t)
        self.t-=301;(self.q/"a001234567").write_text("delayed dummy")
        with self.assertRaisesRegex(ValueError,"pending"):publish.apply(RID,confirm,clock=lambda:self.t)
        self.assertFalse(self.c.Control().incomplete.exists())
        self.verify_unchanged()

    def test_changed_schedule_or_alias_or_lost_receipt_denies_after_qualifying_boot(self):
        confirm=self.issue();publish.apply(RID,confirm,clock=lambda:self.t);c=self.c;ctl=c.Control()
        self.boot.write_text(BOOT2+"\n")
        (self.scheduler/"unknown.timer").write_text("[Timer]\nOnBootSec=240\n")
        with self.assertRaisesRegex(c.Refused,"inventory differs"):ctl.ingress()
        (self.scheduler/"unknown.timer").unlink()
        self.alias.unlink();self.alias.write_bytes(b"#!/bin/false\n")
        with self.assertRaisesRegex(c.Refused,"alternate"):ctl.ingress()
        self.alias.unlink();middle=self.fx.p/"mutable-route";middle.symlink_to(self.fx.leg["menu"]);self.alias.symlink_to(middle)
        with self.assertRaisesRegex(c.Refused,"alternate"):ctl.ingress()
        self.alias.unlink();self.alias.symlink_to(self.fx.leg["menu"])
        (self.var/"gfctl-operator-publication.json").unlink()
        with self.assertRaises(OSError):ctl.ingress()


if __name__=="__main__":unittest.main()
