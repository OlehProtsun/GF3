"""Private filesystem/mount-namespace test. Never touches Docker, physical host volumes, or systemd."""
import errno
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SRC=Path(__file__).resolve().parents[1]/"mirror.py"
spec=importlib.util.spec_from_file_location("fixed_mirror_test",SRC);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)


class Contract(unittest.TestCase):
    def test_unit_never_required_by_host_or_gf3(self):
        for text in (b"WantedBy=multi-user.target",b"After=local-fs.target",b"NoNewPrivileges=yes",b"RemainAfterExit=yes"):
            self.assertIn(text,m.UNIT)
        for text in (b"RequiredBy=",b"Requires=",b"docker.service",b"ExecStop=",b"PrivateMounts=",b"Environment="):
            self.assertNotIn(text,m.UNIT)
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/m.SERVICE;p.write_bytes(m.UNIT)
            subprocess.run(("/usr/bin/systemd-analyze","verify",str(p)),check=True,timeout=30)
    def test_unbound_volume_and_incorrect_input_refused(self):
        for val in ("x","..","gf3-data/../other","gf3-analogue-000",None):
            with self.assertRaises((ValueError,TypeError)):m.location(val)


@unittest.skipUnless(os.environ.get("GFCTL_MIRROR_PRIVATE_NAMESPACE")=="1","requires private user+mount namespace")
class Kernel(unittest.TestCase):
    def setUp(self):
        self.assertEqual(os.getuid(),0)
        self.assertRegex(os.environ["GFCTL_MIRROR_PARENT_NS"],r"^mnt:\[[0-9]+\]$");self.assertNotEqual(os.environ["GFCTL_MIRROR_PARENT_NS"],os.readlink("/proc/self/ns/mnt"))
        self.t=tempfile.TemporaryDirectory(dir=Path.cwd());self.addCleanup(self.t.cleanup)
        d=Path(self.t.name)
        opts={"MACHINE":d/"machine","VOLUMES":d/"volumes","ENROLLED":d/"startup"/"enrolled-volume",
              "ROOT":d/"runtime","TARGET":d/"runtime"/"data","RECEIPT":d/"runtime"/"boot.json","SYSTEM":d/"system",
              "UNITFILE":d/"system"/m.SERVICE,"LINK":d/"system"/"multi-user.target.wants"/m.SERVICE,
              "HELPER":d/"bin"/"helper","CONFIG":d/"stage"/"workload-mirror"}
        self.ctx=patch.multiple(m,**opts);self.ctx.start();self.addCleanup(self.ctx.stop)
        self.src=m.location("gf3-data");self.src.mkdir(parents=True,mode=0o755)
        for p in (m.ENROLLED.parent,m.CONFIG.parent,m.LINK.parent,m.HELPER.parent):p.mkdir(parents=True)
        for p in (m.ENROLLED,self.src/".gfctl-volume-id",m.MACHINE):p.write_bytes(b"a"*32+b"\n")
        self.protected=self.src/"SQLite.db";self.protected.write_bytes(b"fixture database canary")
        self.before=(self.protected.stat().st_ino,self.protected.stat().st_ctime_ns,self.protected.read_bytes())
        self.h=SRC.read_bytes();self.doc=m.enrollment("gf3-data",self.h)
        self.addCleanup(self.finish)
    def finish(self):
        # Synthetic sandbox teardown only. Skip removal of underlying canary through mounted target.
        if m.mounts_at(m.ROOT):
            subprocess.run(("/usr/bin/umount","--",str(m.TARGET)),check=True,timeout=8)
        self.assertEqual(self.before,(self.protected.stat().st_ino,self.protected.stat().st_ctime_ns,self.protected.read_bytes()))
    def test_live_kernel_readonly_and_clean_withdraw(self):
        m._place_files(self.doc,self.h);got=m.boot();self.assertEqual(got,m.verify_view(self.doc));self.assertEqual(got,m.boot())
        self.assertTrue(os.path.samestat((m.TARGET/"SQLite.db").stat(),self.protected.stat()))
        with self.assertRaises(OSError) as exc:os.open(m.TARGET/"SQLite.db",os.O_WRONLY|os.O_NOFOLLOW)
        self.assertEqual(exc.exception.errno,errno.EROFS)
        m._withdraw_files(self.doc,self.h)
        self.assertFalse(any(os.path.lexists(p) for p in (m.LINK,m.UNITFILE,m.ROOT,m.CONFIG,m.HELPER)))
    def test_fresh_runtime_without_previous_mount(self):
        m._place_files(self.doc,self.h);m._withdraw_files(self.doc,self.h)
        self.assertFalse(os.path.lexists(m.ROOT))
    def test_foreign_readonly_bind_never_adopted_or_unmounted(self):
        m._place_files(self.doc,self.h);m.ROOT.mkdir(mode=0o700);m.TARGET.mkdir(mode=0o700)
        subprocess.run(("/usr/bin/mount","--bind",str(self.src),str(m.TARGET)),check=True)
        subprocess.run(("/usr/bin/mount","-o","remount,bind,ro,nosuid,nodev,noexec",str(m.TARGET)),check=True)
        for op in (m.boot,lambda:m._withdraw_files(self.doc,self.h)):
            with self.assertRaises((OSError,ValueError)):op()
            self.assertTrue(os.path.ismount(m.TARGET) or m.mounts_at(m.ROOT))
    def test_changed_source_slot_and_symlink_refused(self):
        m._place_files(self.doc,self.h);old=self.src;renamed=old.with_name("old");old.rename(renamed)
        try:
            old.symlink_to(renamed,target_is_directory=True)
            with self.assertRaises((OSError,ValueError)):m.boot()
            old.unlink();old.mkdir();(old/".gfctl-volume-id").write_bytes(b"a"*32+b"\n")
            with self.assertRaises((OSError,ValueError)):m.boot()
            self.assertFalse(m.mounts_at(m.ROOT))
            (old/".gfctl-volume-id").unlink();old.rmdir()
        finally:renamed.rename(old)
    def test_no_write_to_wrong_or_populated_runtime(self):
        m._place_files(self.doc,self.h);m.ROOT.mkdir(mode=0o700);m.TARGET.mkdir(mode=0o700)
        sentinel=m.TARGET/"unmanaged";sentinel.write_text("unchanged")
        with self.assertRaises(ValueError):m.boot()
        self.assertEqual(sentinel.read_text(),"unchanged")
    def test_missing_source_never_created(self):
        m._place_files(self.doc,self.h)
        old=self.src.with_name("old");self.src.rename(old)
        try:
            with self.assertRaises((OSError,ValueError)):m.boot()
            self.assertFalse(os.path.lexists(self.src));self.assertFalse(m.mounts_at(m.ROOT))
        finally:old.rename(self.src)


if __name__=="__main__":unittest.main()
