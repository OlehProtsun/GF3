"""Transport evidence and refusal tests. Native component test uses real PTYs and local sshd
on stdin/stdout only. The observations in that test are fixtures, NOT native GF3 or management.
To enable the native case, provide the checked-out product path on sys.path together with its
nine pinned TUI dependencies and the official pyte test dependency; no network endpoint is used.
"""
import json
import os
import pwd
import stat
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime,timezone
from pathlib import Path

SRC=Path(__file__).resolve().parents[1]/"lab/single_host"
sys.path.insert(0,str(SRC))
import hosted_dashboard as controller

STAGES=["host","app","guard","backup","postboot","logs","app-again","second-sample"]


class ReceiptTests(unittest.TestCase):
    def one(self,change=None):
        stamps=iter(tuple("2026-12-22T13:00:"+str(n).zfill(2)+"Z" for n in range(10,18)))
        def cap():return {"sampled_at":next(stamps)}
        def session(first,geom):
            d={"cols":geom[0],"rows":geom[1],"samples":[first["sampled_at"],cap()["sampled_at"]],
               "received_bytes":16,"milestones":STAGES}
            return change(d) if change else d
        return controller.verify_viewports(cap,lambda action,t: self.assertEqual(action,"status"),session,wait_between=lambda _:None)
    def test_requires_every_size_including_old_reference(self):
        rows=self.one()
        self.assertEqual([(r["cols"],r["rows"]) for r in rows],[(80,24),(120,36),(142,44)])
    def test_rejects_relabelled_shape_missing_terminal_checks_and_missing_observations(self):
        for changed in (lambda d:{**d,"cols":142},lambda d:{**d,"received_bytes":0},
                        lambda d:{**d,"received_bytes":2<<20},lambda d:{**d,"received_bytes":True},
                        lambda d:{**d,"milestones":STAGES[:-1]},lambda d:{**d,"samples":d["samples"][:1]*2},
                        lambda d:{**d,"samples":[*d["samples"][:1],"next hour"]},lambda d:{**d,"user_data":"not allowed"}):
            with self.subTest(changed=changed), self.assertRaisesRegex(ValueError,"incomplete-ssh-viewport-evidence"):
                self.one(changed)
    def test_unreviewed_dimensions_fail_before_subprocess(self):
        for geom in ((80,80),(120,24),[80,24]):
            with self.assertRaisesRegex(ValueError,"unreviewed-ssh-terminal-geometry"):
                controller.foreground({},[],None,None,None,geom)


def now():return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00","Z")


def serve(directory):
    # This fixture is never installed. It can only read the one private synthetic observation
    # file, behind an ephemeral forced-command public key. SSH supplies its PTY.
    from hosted_dashboard_guest import lab_console,MASK,SCOPE
    if os.getuid()==0 or not os.isatty(0) or os.getenv("SSH_ORIGINAL_COMMAND")!="dashboard":
        raise RuntimeError("native-component-private-tty-required")
    p=directory/"sample.json"
    if directory.stat().st_uid!=os.getuid() or stat.S_IMODE(directory.stat().st_mode)!=0o700:raise ValueError("private-component-only")
    def snapshot():
        stamp=json.loads(p.read_bytes())["sampled_at"]
        data={**MASK,"cpu_percent":2,"ram_available_bytes":16777216,"disk_available_bytes":33554432,"docker_state":"active"}
        return {"kind":"LAB_DASHBOARD_STATUS","scope":SCOPE,"host_id":"gf3ev-component","timestamp":now(),
                "production_authorized":False,"mutation_authorized":False,"state":"partial",
                "signals":{k:{"value":v,"observed_at":stamp,"quality":"fresh"} for k,v in data.items()}}
    lab_console()(first=snapshot(),read=snapshot).run()


@unittest.skipUnless(os.getenv("GFCTL_TEST_PINNED_CONTROL"),"native stock marker test needs reviewed checkout")
class NativeStockMarker(unittest.TestCase):
    def test_exact_status_refusal_with_only_disposable_marker_and_no_policy_or_live_state(self):
        import hashlib
        from hosted_dashboard_guest import MANAGED_CONTROL_SHA,MANAGED_DENIED
        stock=Path(os.environ["GFCTL_TEST_PINNED_CONTROL"]).resolve(strict=True)
        self.assertEqual(hashlib.sha256(stock.read_bytes()).hexdigest(),MANAGED_CONTROL_SHA)
        with tempfile.TemporaryDirectory(prefix="gfctl-stock-deny-") as name:
            marker=Path(name,"marker");marker.write_bytes(b'{"kind":"disposable-component"}')
            args=["/usr/bin/unshare","--user","--map-root-user","--net","/usr/bin/bwrap","--die-with-parent",
                  "--ro-bind","/usr","/usr","--symlink","usr/bin","/bin","--symlink","usr/lib","/lib","--symlink","usr/lib64","/lib64",
                  "--tmpfs","/etc","--dir","/var","--proc","/proc","--dev","/dev","--ro-bind",str(marker),"/etc/gfctl-disposable.json",
                  "--ro-bind",str(stock),"/stock.py","--","/usr/bin/python3","-I","-S","-B","/stock.py","status"]
            r=subprocess.run(args,capture_output=True,timeout=15,check=False,stdin=subprocess.DEVNULL,env={"PATH":"/usr/bin:/bin","LC_ALL":"C","HOME":"/nonexistent"})
            self.assertEqual((r.returncode,r.stdout,r.stderr),(3,b"",MANAGED_DENIED))


@unittest.skipUnless(os.getenv("GFCTL_TEST_STDIO_SSH_PTY")=="1","standalone SSH component exercise not requested")
class StdioSSH(unittest.TestCase):
    def test_real_openssh_forced_tty_three_sizes_six_fixture_observations(self):
        import pyte,textual,gfctl
        self.assertNotEqual(os.getuid(),0)
        baseenv={"PATH":"/usr/bin:/bin","LC_ALL":"C.UTF-8","HOME":"/nonexistent"}
        with tempfile.TemporaryDirectory(prefix="gfctl-pty-") as name:
            d=Path(name).resolve(strict=True)
            self.assertEqual(d.stat().st_mode&0o777,0o700)
            for k in ("host","reader"):
                subprocess.run(["/usr/bin/ssh-keygen","-q","-t","ed25519","-N","","-f",str(d/k)],stdin=subprocess.DEVNULL,check=True,env=baseenv,timeout=12)
            pub=lambda n:" ".join((d/(n+".pub")).read_text().split()[:2])
            (d/"known").write_text("gfctl-v1-pty-only "+pub("host")+"\n")
            (d/"authorized").write_text("restrict,pty "+pub("reader")+"\n");(d/"authorized").chmod(0o600)
            boot=d/"component.py"
            # Capture only public software import paths; do not inherit SSH, credential, service
            # or default repo configuration into the forced command.
            sw=[str(Path(gfctl.__file__).resolve().parents[1]),str(Path(textual.__file__).resolve().parents[1]),str(SRC)]
            boot.write_text("import sys,runpy\nsys.path[:0]="+repr(sw)+"\nfrom pathlib import Path\n"
                            "runpy.run_path("+repr(str(Path(__file__).resolve()))+")['serve'](Path("+repr(str(d))+"))\n")
            u=pwd.getpwuid(os.getuid()).pw_name
            config=(f"HostKey {d}/host\nAuthorizedKeysFile {d}/authorized\nAllowUsers {u}\n"
                    "PasswordAuthentication no\nKbdInteractiveAuthentication no\nAuthenticationMethods publickey\nUsePAM no\nPermitRootLogin no\n"
                    "AllowAgentForwarding no\nAllowTcpForwarding no\nDisableForwarding yes\nX11Forwarding no\nPermitTunnel no\n"
                    "PermitUserEnvironment no\nPermitUserRC no\nPermitTTY yes\nStrictModes yes\nLogLevel ERROR\n"
                    f"ForceCommand {sys.executable} -I -B {boot}\nPidFile {d}/sshd.pid\n")
            (d/"sshd_config").write_text(config)
            # In single-ID user namespaces the real PTY already belongs to this user and
            # primary group but OpenSSH's distro tty-group number is unmapped. Use an entirely
            # guest-local group table for this stdio child only. It grants no additional gids;
            # underlying UID/GID mappings, host /etc, PAM and host sshd are never modified.
            proxy="/usr/sbin/sshd -i -e -f "+str(d/"sshd_config")
            gidmap=Path("/proc/self/gid_map").read_text().split()
            if len(gidmap)==3 and gidmap[-1]=="1":
                self.assertEqual(int(gidmap[0]),os.getgid())
                fixture_group=d/"component.group"
                fixture_group.write_text("tty:x:"+str(os.getgid())+":\n")
                proxy="/usr/bin/unshare --user --map-current-user --net /usr/bin/bwrap --die-with-parent --ro-bind / / --dev-bind /dev /dev --ro-bind "+str(fixture_group)+" /etc/group -- "+proxy
            base=["/usr/bin/ssh","-tt","-F","/dev/null","-i",str(d/"reader"),"-oBatchMode=yes","-oIdentitiesOnly=yes","-oIdentityAgent=none",
                  "-oControlMaster=no","-oControlPath=none","-oEscapeChar=none","-oStrictHostKeyChecking=yes","-oGlobalKnownHostsFile=/dev/null",
                  "-oUserKnownHostsFile="+str(d/"known"),"-oHostKeyAlias=gfctl-v1-pty-only","-oClearAllForwardings=yes","-oProxyJump=none",
                  # sshd -i connects its two standard descriptors to this one private child;
                  # neither process opens a network listener or connects to an actual SSH host.
                  "-oProxyCommand="+proxy,u+"@127.0.0.1"]
            def cap():
                result={"sampled_at":now()}
                (d/"next").write_text(json.dumps(result));os.replace(d/"next",d/"sample.json");return result
            def check(verb,stamp):
                self.assertEqual(verb,"status");self.assertEqual(json.loads((d/"sample.json").read_text())["sampled_at"],stamp)
            reports=controller.verify_viewports(cap,check,lambda first,geom:controller.foreground(baseenv,base,cap,check,first,geom))
            self.assertTrue(all(i["received_bytes"]>0 for i in reports))


if __name__=="__main__":unittest.main()
