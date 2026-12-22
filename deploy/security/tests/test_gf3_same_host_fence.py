"""Kernel ownership regression using a real file description, fork/exec, a PTY and the reviewed legacy script.

No remote endpoints. To exercise the original menu, the standalone runner insists on a separate network
namespace and a private tmpfs mounted at /var; stock help may create its two historical directories.
"""
from pathlib import Path
import contextlib
import gzip
import hashlib
import json
import os
import pty
import select
import signal
import subprocess
import sys
import time
import unittest
from unittest.mock import patch
import test_gf3_same_host_control as prior

c=prior.c
HERE=Path(__file__).resolve().parent
ORIGINAL=HERE/"fixtures/gfctl-v1-menu-582200f6.gz"

@unittest.skipUnless(c is not None,"Linux file descriptions and PTY required")
class FenceTests(unittest.TestCase):
    def setUp(self):
        self.h=prior.ControlTest("test_owner_switch_is_atomic_idempotent_and_does_not_touch_workload_or_v1")
        self.h.setUp();self.addCleanup(self.h.doCleanups)
        self.ctl=self.h.control

    def test_one_v1_menu_or_held_child_blocks_transfer_without_waiting(self):
        plan=self.h.plan("activate-v2",201)
        child=("import fcntl,os,sys; f=int(sys.argv[1]); "
               "fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB); "
               "os.write(int(sys.argv[2]),b'held'); os.read(int(sys.argv[3]),1)")
        rd,wr=os.pipe();done,go=os.pipe()
        with contextlib.ExitStack() as stack:
            for fd in (rd,wr,done,go):stack.callback(os.close,fd)
            pid=os.fork()
            if pid==0:
                try:
                    with self.ctl.legacy_session({},terminal=True) as (lease,ticket):
                        holder=subprocess.Popen([sys.executable,"-ISB","-c",child,str(lease),str(wr),str(done)],
                                         cwd="/",stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                                         pass_fds=(lease,wr,done),start_new_session=True)
                        assert holder.pid>0
                        os._exit(0)  # eliminated command/SSH parent, independently surviving stock child
                except BaseException:os._exit(8)
            _,status=os.waitpid(pid,0);self.assertEqual(os.waitstatus_to_exitcode(status),0)
            self.assertTrue(select.select([rd],[],[],5)[0]);self.assertEqual(os.read(rd,4),b"held")
            t=time.monotonic()
            with self.assertRaisesRegex(c.Refused,"busy"):self.h.switch(plan)
            self.assertLess(time.monotonic()-t,1.)
            self.assertEqual(self.ctl.load()["owner"],"v1")
            os.write(go,b"x")
            for i in range(150):
                try:
                    self.assertTrue(self.h.switch(plan)[0]);break
                except c.Refused as exc:
                    self.assertIn("busy",str(exc));time.sleep(.02)
            else:self.fail("orphaned child did not drain its kernel lease")

    def test_saved_old_invocation_never_reenters_after_owner_round_trip_or_boot_change(self):
        with self.ctl.legacy_session({},terminal=True) as (fd,ticket):
            with self.ctl.legacy_session({c.ENTRY_ENV:str(fd),c.TICKET_ENV:ticket},terminal=False):pass
            borrowed=os.open(self.ctl.entry,os.O_RDONLY)
            try:
                with self.assertRaises(c.Refused):
                    with self.ctl.legacy_session({c.ENTRY_ENV:str(borrowed),c.TICKET_ENV:ticket},terminal=False):pass
            finally:os.close(borrowed)
        self.h.enter_v2(203)
        with self.assertRaisesRegex(c.Refused,"does not own"):
            with self.ctl.legacy_session({},terminal=True):pass
        self.h.switch(self.h.plan("return-v1",204))
        with self.ctl.legacy_session({},terminal=True) as (new_fd,new_ticket):
            self.assertNotEqual(ticket,new_ticket)
            with self.assertRaisesRegex(c.Refused,"different owner, generation or boot"):
                with self.ctl.legacy_session({c.ENTRY_ENV:str(new_fd),c.TICKET_ENV:ticket},terminal=False):pass
            self.h.boot.write_text("22222222-3333-4444-5555-666666666666\n")
            with self.assertRaisesRegex(c.Refused,"different owner, generation or boot"):
                self.ctl.verify_v1_fd(new_fd,new_ticket)
        with self.assertRaisesRegex(c.Refused,"scheduled/non-interactive"):
            with self.ctl.legacy_session({},terminal=False):pass

    def test_incomplete_or_uncertain_previous_operator_yields_no_transfer_even_after_boot(self):
        approval=self.h.plan("activate-v2",205)
        self.ctl.incomplete.touch()
        with self.assertRaisesRegex(c.Refused,"commissioning is incomplete"):self.h.switch(approval)
        self.ctl.incomplete.unlink()
        rec={"kind":"gf3-v1-operator-session/1","generation":0,"boot":self.ctl.boot_id(),
             "request":"a"*32,"result":"open"}
        c.write_state(self.ctl.menu_journal,rec)
        with self.assertRaisesRegex(c.Refused,"uncertain"):self.h.switch(approval)
        self.h.boot.write_text("99999999-2222-3333-4444-555555555555\n")
        with self.assertRaisesRegex(c.Refused,"uncertain"):self.h.plan("activate-v2",206)
        self.assertEqual((self.ctl.load()["owner"],self.ctl.load()["generation"]),("v1",0))

    def test_inventory_must_detect_pending_jobs_unknown_at_script_and_changed_script_target(self):
        root=self.h.root/"system";at=self.h.root/"queue";root.mkdir();at.mkdir()
        (root/"timer.service").write_text("[Service]\nExecStart=/bin/true\n")
        (root/"enabled.service").symlink_to(root/"timer.service")
        def collect(*jobs):
            return c.scheduler_inventory(uid=os.geteuid(),roots=(root,),at_spools=(at,),jobs=jobs or ("/usr/bin/true",))
        healthy=collect()
        with self.assertRaisesRegex(c.Refused,"scheduler transaction"):
            collect("/usr/bin/printf","4 legacy.service start waiting\n")
        (at/"a00000001").write_text("pending fixture")
        with self.assertRaisesRegex(c.Refused,"pending"):collect()
        (at/"a00000001").unlink()
        (root/"timer.service").write_text("[Service]\nExecStart=/bin/false\n")
        self.assertNotEqual(healthy,collect())
        (root/"enabled.service").unlink();(root/"enabled.service").symlink_to(root/"missing")
        with self.assertRaises(OSError):collect()

    def test_original_pinned_menu_help_runs_from_a_sealed_fd_on_real_pty(self):
        check=subprocess.run(("/usr/bin/unshare","--user","--map-root-user","--mount","--net","/bin/true"),
                             stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        if check.returncode: self.skipTest("disposable private UID/mount/network namespace unavailable")
        master,slave=pty.openpty()
        try:
            cmd=("/usr/bin/unshare","--user","--map-root-user","--mount","--net","/bin/sh","-eu","-c",
                 'mount --make-rprivate /; mount -t tmpfs -o nosuid,nodev tmpfs /var; '
                 'exec "$1" -B "$2" --pty-child "$3"', "gf3-test", "/usr/bin/python3", str(Path(__file__).resolve()),
                 str(os.readlink("/proc/self/ns/net")))
            with subprocess.Popen(cmd,stdin=slave,stdout=slave,stderr=slave) as child:
                os.close(slave);slave=-1; output=b"";end=time.monotonic()+15
                while time.monotonic()<end:
                    if select.select([master],[],[],.2)[0]:
                        try: output+=os.read(master,65536)
                        except OSError:break
                    if child.poll() is not None and not select.select([master],[],[],.1)[0]:break
                self.assertEqual(child.wait(timeout=2),0,output.decode(errors="replace")[-1500:])
                self.assertIn(b"gfctl offsite-backup",output)
                self.assertIn(b"PTY_STOCK_HELP_PASS",output)
        finally:
            os.close(master)
            if slave>=0:os.close(slave)

def pty_child(oldnet):
    # Never run the original menu against host /var or on the host network, even on an accidental invocation.
    assert os.readlink("/proc/self/ns/net")!=oldnet
    mounts=Path("/proc/self/mountinfo").read_text().splitlines()
    assert any(" /var " in l and " - tmpfs " in l for l in mounts)
    assert os.geteuid()==0 and all(os.isatty(fd) for fd in (0,1,2))
    t=prior.ControlTest("test_owner_switch_is_atomic_idempotent_and_does_not_touch_workload_or_v1")
    t.setUp()
    try:
        raw=gzip.decompress(ORIGINAL.read_bytes())
        assert len(raw)==28812 and hashlib.sha256(raw).hexdigest() in c.MENU_PINS
        t.paths["menu"].write_bytes(c.MENU_WRAPPER)
        review=c.decode(t.policy.read_bytes());review["sha256"]["menu"]=hashlib.sha256(c.MENU_WRAPPER).hexdigest()
        t.write_private(t.policy,review)
        row=c.decode(t.ledger.read_bytes());row["review"]=c.digest(review);t.write_private(t.ledger,row)
        t.control.original_menu.write_bytes(raw);t.control.original_menu.chmod(0o600)
        assert t.control.legacy_menu(["help"])==0
        assert c.decode(t.control.menu_journal.read_bytes())["result"]=="terminal-exit"
        assert Path("/var/backups/gf3").is_dir() and Path("/var/lib/gfctl").is_dir()
        print("PTY_STOCK_HELP_PASS",flush=True)
    finally:t.doCleanups()


if __name__=="__main__":
    if len(sys.argv)==3 and sys.argv[1]=="--pty-child":pty_child(sys.argv[2])
    else:unittest.main()
