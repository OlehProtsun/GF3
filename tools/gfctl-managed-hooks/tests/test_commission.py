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
        d=publish.challenge(RID,self.t);raw=s.canonical(d);out=self.fx.inbox/"operator-cold.json"
        out.write_bytes(raw)
        sig=subprocess.check_output(("/usr/bin/ssh-keygen","-Y","sign","-n",self.c.COLD_NAMESPACE,
                                     "-f",str(key or self.signer),"-"),input=raw,stderr=subprocess.DEVNULL,timeout=10)
        out.with_suffix(".json.sig").write_bytes(sig);return s.sha(raw)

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
        self.alias.unlink();self.alias.symlink_to(self.fx.leg["menu"])
        (self.var/"gfctl-operator-publication.json").unlink()
        with self.assertRaises(OSError):ctl.ingress()


if __name__=="__main__":unittest.main()
