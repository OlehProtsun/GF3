"""Escaping the foreground process is not escaping the exact managed-view lock. Linux fixture only."""
import fcntl
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

LIB=Path(__file__).resolve().parents[2]/"gfctl";sys.path.insert(0,str(LIB))
from gfctl.adapters import single_host_deploy as stock
from gfctl.core.lab import Blocked

@unittest.skipUnless(sys.platform=="linux" and os.geteuid()==0,"requires disposable mapped root")
class ViewLease(unittest.TestCase):
    def setUp(self):
        uidmap=Path("/proc/self/uid_map").read_text().split();self.assertEqual((uidmap[0],uidmap[-1]),("0","1"));self.assertGreater(int(uidmap[1]),0)
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()));self.enterContext(patch.object(stock,"VIEW_HOME",self.root))
        self.enterContext(patch.object(stock,"_tool_lease",None))
    def fd(self):
        fd=os.open(self.root,os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC);self.addCleanup(os.close,fd);return fd
    def test_exact_fd_owner_and_supported_entry(self):
        a,b=self.fd(),self.fd();fcntl.flock(a,fcntl.LOCK_SH|fcntl.LOCK_NB)
        for fd in (b,):
            with self.assertRaises(Blocked):stock.bind_tool_lease(fd,lambda:None)
        fcntl.flock(a,fcntl.LOCK_UN);fcntl.flock(a,fcntl.LOCK_EX|fcntl.LOCK_NB)
        with self.assertRaises(Blocked):stock.bind_tool_lease(a,lambda:None)
        fcntl.flock(a,fcntl.LOCK_SH|fcntl.LOCK_NB)
        stock.bind_tool_lease(a,lambda:None);self.assertEqual(stock._retained_view(),a)
        fcntl.flock(a,fcntl.LOCK_UN)
        with self.assertRaises(Blocked):stock._retained_view()
    def test_unqualified_and_expired_tool_sessions_do_not_spawn(self):
        with patch.object(stock.subprocess,"Popen",side_effect=AssertionError("not a supported launcher")):
            with self.assertRaises(Blocked):stock._terminal_prepare({"target":"a"*40,"request":"d"*32,"issued":1},"a"*64)
            a=self.fd();fcntl.flock(a,fcntl.LOCK_SH|fcntl.LOCK_NB)
            checks=iter((True,False));stock.bind_tool_lease(a,lambda:stock.need(next(checks)))
            with self.assertRaises(Blocked):stock._terminal_prepare({"target":"a"*40,"request":"d"*32,"issued":1},"a"*64)
        from gfctl.cli import execute,parser
        with patch.object(sys.stdin,"isatty",return_value=True),patch.object(sys.stdout,"isatty",return_value=True):
            with self.assertRaisesRegex(Blocked,"separately admitted"):execute(parser().parse_args(["production","deploy"]))
    def test_child_keeps_exact_lease_after_terminal_parent_dies_before_durable_admission(self):
        # The child represents the exact Popen boundary and waits before its first ledger/native lock.
        # It never executes a deploy. Native prepare -> durable receipt is a separate stock check.
        root=self.root;child=root/"delayed-prepare.py"
        child.write_text('from pathlib import Path\nimport time,os\np=Path(__file__).parent\n(p/"started").write_text(str(os.getpid()))\n'
                         'for _ in range(500):\n if (p/"release").exists():break\n time.sleep(.02)\n(p/"finished").touch()\n')
        harness=root/"pty-parent.py"
        harness.write_text('import os,sys,fcntl\nfrom pathlib import Path\nsys.path.insert(0,sys.argv[1])\n'
            'from gfctl.adapters import single_host_deploy as x\nroot=Path(__file__).parent\nx.VIEW_HOME=root\nx.PREPARER=root/"delayed-prepare.py"\n'
            'fd=os.open(root,os.O_DIRECTORY|os.O_CLOEXEC);fcntl.flock(fd,fcntl.LOCK_SH|fcntl.LOCK_NB);x.bind_tool_lease(fd,lambda:None)\n'
            'x._terminal_prepare({"target":"f"*40,"request":"c"*32,"issued":1},"a"*64)\n')
        p=sp.Popen([sys.executable,"-ISB",str(harness),str(LIB)],stdin=sp.DEVNULL,stdout=sp.DEVNULL,stderr=sp.DEVNULL)
        def until(predicate):
            for _ in range(300):
                if predicate():return True
                time.sleep(.015)
            return False
        d=self.fd()
        try:
            self.assertTrue(until(lambda:(root/"started").exists()))
            p.terminate();self.assertLess(p.wait(timeout=3),0)
            with self.assertRaises(BlockingIOError):fcntl.flock(d,fcntl.LOCK_EX|fcntl.LOCK_NB)
            (root/"release").touch()
            self.assertTrue(until(lambda:(root/"finished").exists()))
            def free():
                try:fcntl.flock(d,fcntl.LOCK_EX|fcntl.LOCK_NB);return True
                except BlockingIOError:return False
            self.assertTrue(until(free))
        finally:
            (root/"release").touch(exist_ok=True)
            if p.poll() is None:p.terminate();p.wait(timeout=4)

if __name__=="__main__":unittest.main()
