"""SSH routing unit tests and small native login-PTY witness; never contacts any host."""
import contextlib
import errno
import os
from pathlib import Path
import pty
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from types import ModuleType, SimpleNamespace
from unittest import mock

HERE=Path(__file__).resolve().parents[1]
ROOT=HERE.parents[1]
I=ROOT/"tools/gfctl-operator/install.py"
O=I.with_name("gfctl")


def module(name,source):
    mod=ModuleType(name);mod.__file__=str(source)
    exec(compile(source.read_bytes(),str(source),"exec"),mod.__dict__);return mod


k=module("tested_ssh_setup",HERE/"preflight.py")
ins=module("tested_ssh_installer",I)
native=module("tested_ssh_operator",O)
c=module("tested_ssh_controller",ROOT/"deploy/security/gf3_same_host_control.py")


class Routing(unittest.TestCase):
    def setUp(self):
        self.parts={r:Path(ROOT/k.PARTS[r][1]).read_bytes() for r in ("operator-entry","hooks-control","hooks-prepare","hooks-engine")}
        self.files={r:self.parts["hooks-"+r] for r in ("control","prepare","engine")}
        self.files["menu"]=c.MENU_WRAPPER
        self.state={"owner":"v2","active":None}
        self.ctrl=mock.Mock(files={"menu":c.FILES["menu"]},uid=0)
        self.ctrl.load.side_effect=lambda:self.state.copy()
        self.ctrl.reviewed_tools.side_effect=lambda:("review",self.files.copy())
        self.gate=SimpleNamespace(MENU_WRAPPER=c.MENU_WRAPPER,LEGACY_ALIAS=c.LEGACY_ALIAS,
                                  checked_alias=mock.Mock(),Control=lambda:self.ctrl)
        self.op=mock.Mock(ALIAS=native.ALIAS,ENTRY=native.ENTRY,ENV=native.ENV)
        self.op.checked_command.return_value=True;self.op.read.return_value=self.parts["operator-entry"]
        self.setup=SimpleNamespace(need=k.need,captured_modules=lambda _:contextlib.nullcontext((self.gate,self.op)))

    def select(self,mode):return ins.ssh_target(self.setup,self.gate,self.op,self.ctrl,self.parts,mode)

    def test_signed_setup_and_all_member_bounds(self):
        self.assertEqual(k.TOOL_TX,k.sha(k.canonical({r:k.sha((ROOT/k.PARTS[r][1]).read_bytes()) for r in k.TOOL_PINS})))
        for _,(name,path,cap) in k.PARTS.items():
            if path is not None:self.assertLessEqual((ROOT/path).stat().st_size,cap,name)

    def test_no_owner_permission_from_alias(self):
        self.assertEqual(self.select("auto"),"v2")
        with self.assertRaisesRegex(k.Stop,"not-current-owner"):self.select("v1")
        self.state["owner"]="v1"
        for mode in ("v1","auto"):self.assertEqual(self.select(mode),"v1")
        with self.assertRaisesRegex(k.Stop,"not-current-owner"):self.select("enable")
        self.state["owner"]="unknown"
        with self.assertRaises(k.Stop):self.select("auto")
        self.gate.checked_alias.assert_called_with(c.LEGACY_ALIAS,c.FILES["menu"],0,(c.MENU_WRAPPER,))

    def test_active_v2_can_observe_not_enable_or_v1(self):
        self.state["active"]="f"*32
        self.assertEqual(self.select("auto"),"v2")  # opening TUI is not an approval/replay.
        for mode in ("enable","v1"):
            with self.assertRaises(k.Stop):self.select(mode)
        self.state["owner"]="v1"
        with self.assertRaisesRegex(k.Stop,"busy"):self.select("auto")

    def test_drift_never_selects_old_endpoint(self):
        for role in (*self.files.keys(),):
            with self.subTest(role=role),mock.patch.dict(self.files,{role:b"not the verified bytes"}),self.assertRaises(k.Stop):
                self.select("auto")
        self.op.read.return_value=b"different"
        with self.assertRaisesRegex(k.Stop,"differs"):self.select("auto")
        self.op.checked_command.return_value=False
        with self.assertRaises(k.Stop):self.select("auto")
        self.gate.checked_alias.side_effect=ValueError("not native alias")
        self.state["owner"]="v1"
        with self.assertRaises(ValueError):self.select("auto")

    def test_reconnect_return_reboot_and_no_legacy_replay(self):
        with mock.patch.object(ins,"ssh_console_tty",return_value=True),mock.patch.object(ins,"ssh_profile"),\
                mock.patch.object(ins.os,"execve") as exe:
            self.ctrl.legacy_menu.return_value=0
            self.state["owner"]="v1"
            self.assertEqual(ins.ssh_entry(self.setup,"ssh-menu",self.parts),0)
            self.state["owner"]="v2";self.state["active"]="b"*32
            ins.ssh_entry(self.setup,"ssh-menu",self.parts)
            self.assertEqual(exe.call_args.args[1],["/usr/bin/python3","-I","-S","-B",str(native.ALIAS)])
            with self.assertRaises(k.Stop):ins.ssh_entry(self.setup,"ssh-v1",self.parts)
            self.state["active"]=None
            self.state["owner"]="v1"
            self.assertEqual(ins.ssh_entry(self.setup,"ssh-v1",self.parts),0)
            self.assertEqual(self.ctrl.legacy_menu.call_args_list,[mock.call([]),mock.call([])])
            self.assertEqual(self.ctrl.load.call_count,4)
            self.ctrl.legacy_menu.side_effect=c.Refused("generation just changed")
            with self.assertRaises(c.Refused):ins.ssh_entry(self.setup,"ssh-menu",self.parts)
            self.assertEqual(exe.call_count,1)  # no retry as the other writer.

    def test_no_tty_no_inferred_owner_no_registration(self):
        with mock.patch.object(ins,"ssh_console_tty",return_value=False),mock.patch.object(ins,"ssh_profile") as profile:
            for action in ("ssh-menu","ssh-enable","ssh-disable","ssh-v1"):
                with self.assertRaisesRegex(k.Stop,"root-tty"):ins.ssh_entry(self.setup,action,self.parts)
            profile.assert_not_called();self.ctrl.load.assert_not_called()
        with mock.patch.object(ins,"ssh_console_tty",return_value=True),mock.patch.object(ins,"ssh_profile") as profile,\
                mock.patch.object(ins,"ssh_release_enrollment",side_effect=k.Stop("missing trust")):
            self.ctrl.both_locks.return_value=contextlib.nullcontext()
            with self.assertRaisesRegex(k.Stop,"missing trust"):ins.ssh_entry(self.setup,"ssh-enable",self.parts)
            self.ctrl.both_locks.assert_called_once_with(switching=True)
            self.ctrl.current_v2_ingress.assert_called_once();profile.assert_not_called()

    def test_enable_requires_actual_signed_slot_consumer(self):
        self.op.view_lease.return_value=contextlib.nullcontext()
        self.op.active_binding.return_value=(None,None,(Path("/slot"),{"library_hashes":{}}))
        with self.assertRaisesRegex(k.Stop,"not-in-signed-slot"):ins.ssh_release_enrollment(k,self.op,self.parts)
        self.op.verified_runtime.assert_not_called()

    @unittest.skipUnless(sys.platform=="linux" and shutil.which("unshare") and os.getuid()!=0,"requires a private user/mount/network namespace")
    def test_real_bash_login_and_fixed_files(self):
        r=subprocess.run(["unshare","--user","--map-root-user","--mount","--net","--pid","--fork",sys.executable,
                          str(Path(__file__).resolve()),"native"],capture_output=True,timeout=30)
        if r.returncode!=0 and r.stderr.startswith(b"unshare: unshare failed: Operation not permitted"):
            self.skipTest("local kernel prohibits private user/mount namespace")
        self.assertEqual(r.returncode,0,r.stderr.decode()[-1500:])
        self.assertIn(b"real-login-pty pass",r.stdout)


def native_witness():
    uidmap=Path("/proc/self/uid_map").read_text().split()
    assert os.geteuid()==0 and len(uidmap)==3 and uidmap[0]=="0" and int(uidmap[1])!=0 and uidmap[2]=="1"
    assert Path("/proc/net/dev").read_text().count(":")==1 and "lo:" in Path("/proc/net/dev").read_text()
    subprocess.run(["mount","--make-rprivate","/"],check=True)
    subprocess.run(["mount","-t","tmpfs","-o","mode=0700,nosuid,nodev","tmpfs","/tmp"],check=True)
    root=Path(tempfile.mkdtemp())
    for name in ("etc/profile.d","root","tmp","dev","usr/local/libexec","usr/local/bin","usr/bin","usr/lib"):
        (root/name).mkdir(parents=True,exist_ok=True)
    for name in ("usr/bin","usr/lib","usr/lib64"):
        if not Path("/"+name).exists():continue
        (root/name).mkdir(exist_ok=True)
        subprocess.run(["mount","--bind","/"+name,str(root/name)],check=True)
        subprocess.run(["mount","-o","remount,bind,ro",str(root/name)],check=True)
    for name in ("bin","lib","lib64"):
        (root/name).symlink_to("usr/"+name)
    subprocess.run(["mount","--rbind","/dev",str(root/"dev")],check=True)
    (root/"etc/profile").write_bytes(Path("/etc/profile").read_bytes())
    # No host SSH, daemon, production data or signing keys. The two tiny
    # stand-ins assert the exact argv selected by a real Bash login+PTY.
    (root/"usr/local/libexec/gfctl-v2-setup").write_text('#!/bin/sh\nprintf "WITNESS_SELECTED=%s\\n" "$1"\n')
    (root/"usr/local/libexec/gfctl-v2-setup").chmod(0o755)
    (root/"usr/local/bin/gfctl").write_text('#!/bin/sh\necho WITNESS_STOCK\n')
    (root/"usr/local/bin/gfctl").chmod(0o755)
    os.chroot(root);os.chdir("/")
    def login(statement,ssh=True):
        pid,fd=pty.fork()
        if pid==0:
            try:
                env={"PATH":"/usr/bin:/bin","HOME":"/root","TERM":"xterm","LC_ALL":"C"}
                if ssh:env.update(SSH_CONNECTION="127.0.0.1 1234 127.0.0.1 22",SSH_TTY=os.ttyname(0))
                os.environ.clear();os.environ.update(env)
                assert ins.ssh_console_tty() is ssh
                os.execve("/bin/bash",["bash","--login","-i","-c",statement],env)
            except BaseException:os._exit(5)
        out=b""
        try:
            while True:
                try:chunk=os.read(fd,4096)
                except OSError as err:
                    if err.errno==errno.EIO:break
                    raise
                if not chunk:break
                out+=chunk
        finally:os.close(fd)
        _,status=os.waitpid(pid,0)
        assert os.waitstatus_to_exitcode(status)==0,out
        return out
    file=ins.SSH_PROFILE
    stock=Path("/usr/local/bin/gfctl")
    identity=(stock.stat().st_ino,stock.read_bytes())
    assert b"WITNESS_STOCK" in login("gfctl")
    ins.ssh_profile(native,"enable");ins.ssh_profile(native,"check")
    first=file.stat()
    ins.ssh_profile(native,"enable")  # idempotent and does not change inode
    assert stat.S_IMODE(first.st_mode)==0o644 and os.path.samestat(first,file.stat()) and file.read_bytes()==ins.SSH_ALIASES
    assert b"WITNESS_SELECTED=ssh-menu" in login("gfctl")
    assert b"WITNESS_SELECTED=ssh-v1" in login("gfctl-v1")
    assert b"WITNESS_STOCK" in login("gfctl",ssh=False)
    ins.ssh_profile(native,"disable");ins.ssh_profile(native,"disable")
    assert b"WITNESS_STOCK" in login("gfctl")
    try:ins.ssh_profile(native,"check")
    except ValueError:pass
    else:raise AssertionError("an old profile was accepted")
    for occupied in ("foreign","link","wrong-mode"):
        if occupied=="link":file.symlink_to(stock)
        elif occupied=="wrong-mode":file.write_bytes(ins.SSH_ALIASES);file.chmod(0o666)
        else:file.write_bytes(b"foreign");file.chmod(0o644)
        for act in ("enable","check","disable"):
            try:ins.ssh_profile(native,act)
            except (OSError,ValueError):pass
            else:raise AssertionError((act,occupied))
        assert os.path.lexists(file)
        file.unlink()
    assert (stock.stat().st_ino,stock.read_bytes())==identity
    print("real-login-pty pass (no sshd, reboot, CI, application or production operation)")


if __name__=="__main__":
    if sys.argv[1:]==["native"]:native_witness()
    else:unittest.main()
