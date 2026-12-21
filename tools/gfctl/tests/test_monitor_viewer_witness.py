"""Bounded process witness tests. Controlled kernel-shaped fixture, not native VM commissioning."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sys
with patch.object(sys,"path",[str(Path(__file__).resolve().parents[1]/"lab"),*sys.path]):
    import monitor_viewer as mw
from gfctl.core.lab import Blocked

class Kernel:
    def __init__(self,home):
        self.home=Path(home);self.uid=b"1411";self.tty="/dev/pts/2";self.parent=190
        self.entry="fresh";self.fg=b"188";self.shell=b"188"
        self.exe=mw.FRESH;self.ssh="/usr/lib/openssh/sshd-session"
        self.args=None
    def bounded(self,p,limit):
        self.assert_within(p)
        if p.name=="cmdline":
            args=self.args if self.args is not None else mw.ROUTES[self.entry]
            return b"\0".join(v.encode() for v in args)+b"\0"
        if p.name=="status": return b"Uid:\t"+b"\t".join([self.uid]*4)+b"\n"
        if p.name=="stat":
            return b"188 (python quiet) S "+str(self.parent).encode()+b" "+self.shell+b" 188 42 "+self.fg+b" "+b"0 "*13+b"12345 0\n"
        raise AssertionError(str(p))
    def assert_within(self,p):
        assert self.home in p.parents
    def link(self,p):
        p=Path(p);self.assert_within(p)
        if p.name in ("0","1"):return self.tty
        if p.name=="exe" and p.parent.name=="190":return self.ssh
        raise AssertionError(str(p))
    def same(self,p1,p2):
        self.assert_within(Path(p1));return str(p2)==self.exe
    def go(self):
        with patch.object(mw,"bounded",side_effect=self.bounded),patch.object(mw.os,"readlink",side_effect=self.link),patch.object(os.path,"samefile",side_effect=self.same):
            return mw.witness(188,self.entry,{"1411":["view"]},self.home)

class WitnessTests(unittest.TestCase):
    def test_exact_fresh_and_side_by_side(self):
        with tempfile.TemporaryDirectory() as h:
            f=Kernel(h);self.assertEqual(f.go(),(188,12345,"/dev/pts/2"))
            f.entry="side-by-side";f.exe="/usr/bin/python3";self.assertEqual(f.go(),(188,12345,"/dev/pts/2"))
    def test_legacy_demo_redirected_or_command_line_only_deny(self):
        for args in [("/usr/local/bin/gfctl","dashboard"),(*mw.ROUTES["fresh"][:-1],"demo"),
                     (*mw.ROUTES["fresh"][:-1],"--json","status"),(*mw.ROUTES["fresh"],"--lab","/tmp/demo")]:
            with self.subTest(case=args[-1]), tempfile.TemporaryDirectory() as h:
                f=Kernel(h);f.args=args
                with self.assertRaises(Blocked):f.go()
    def test_no_root_other_user_background_or_nonterminal_support(self):
        for attr,value in [("uid",b"0"),("uid",b"1412"),("fg",b"987"),("tty","/dev/null"),("exe","other python")]:
            with self.subTest(attr=attr), tempfile.TemporaryDirectory() as h:
                f=Kernel(h);setattr(f,attr,value)
                with self.assertRaises(Blocked):f.go()
    def test_unrelated_or_cyclic_parent_not_ssh(self):
        with tempfile.TemporaryDirectory() as h:
            f=Kernel(h);f.ssh="/usr/bin/bash"
            with self.assertRaises(Blocked):f.go()
