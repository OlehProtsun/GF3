#!/usr/bin/env python3
"""Real installer + real mapped-root PTY. Signed fixture stock status/CI only, never a deployment."""
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import pty
import re
import select
import shutil
import signal
import stat
import struct
import subprocess as sp
import sys
import tempfile
import termios
import time
import zipfile

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parents[1]
NS = "gf3-same-host-operator-entry-v2"
HASH = lambda b: hashlib.sha256(b).hexdigest()
SOURCE = "3"*40  # deliberately a fixture, not a released commit
GP, SLOT, TARGET = "5"*64, "6"*64, "a"*40
MACHINE = "2"*32
ENV = {"PATH":"/usr/bin:/bin", "LC_ALL":"C.UTF-8", "TERM":"xterm-256color", "HOME":"/nonexistent"}
GATE = '''import hashlib,json,sys,time
from pathlib import Path
w=Path("/run/witness")
k="gf3-same-host-control-v1"
if sys.argv[1:]==["status"]:
    print(json.dumps({"kind":k,"owner":(w/"owner").read_text(),"generation":7,"active":None,"operation_state":"idle"}))
elif len(sys.argv)==5 and sys.argv[1:4]==["plan","deploy","--request"]:
    t=int(time.time())
    d={"kind":k+"-plan","request":sys.argv[4],"action":"deploy","owner":"v2","generation":7,"review":"b"*64,
       "ledger_sha256":"c"*64,"boot":"11111111-2222-3333-4444-555555555555","workload_sha256":"d"*64,
       "target":"a"*40,"issued":t,"expires":t+300,"ci":{"run":101,"attempt":2}}
    print(json.dumps({"plan":d,"confirmation":hashlib.sha256(json.dumps(d,sort_keys=True,separators=(",",":")).encode()).hexdigest()}))
else:
    raise SystemExit(4)
with (w/"gateway-calls").open("a") as out: print(sys.argv[1], file=out)
'''.encode()
PREP = b'from pathlib import Path\nPath("/run/witness/UNEXPECTED-APPLY").touch()\nraise SystemExit(94)\n'


def run(cmd, **kw):
    return sp.run(cmd, check=True, **kw)


def raw(obj):
    return json.dumps(obj, separators=(",", ":"), sort_keys=True).encode()


def write(path, data, mode=0o644):
    path.parent.mkdir(parents=True, mode=0o755, exist_ok=True)
    path.write_bytes(data)
    path.chmod(mode)


def mount(args):
    run(["/usr/bin/mount", *args], stdout=sp.DEVNULL)


def pty_command(root, argv, script=(), *, progress=False, size=(80,24)):
    pid, fd = pty.fork()
    if pid == 0:
        fcntl.ioctl(0,termios.TIOCSWINSZ,struct.pack("HHHH", size[1], size[0], 0, 0))
        os.chroot(root)
        os.chdir("/")
        os.execve(argv[0], argv, {**ENV, "PATH":"/usr/local/bin:/usr/bin:/bin",
                                   "PYTHONPATH":"/run/witness/not-authorized","TEXTUAL_PRESS":"enter"})
    seen, cursor = b"", 0
    try:
        # Match only complete observed application frames before issuing the next key.
        for marker, keys in [*script, (None, b"")]:
            until=time.monotonic()+14
            while marker is None or marker not in seen[cursor:]:
                t=until-time.monotonic()
                if t <= 0:
                    raise RuntimeError("PTY state timed out: "+repr(marker)+" tail="+repr(seen[-900:]))
                if select.select([fd],[],[],min(t,.3))[0]:
                    try: chunk=os.read(fd,65536)
                    except OSError as e:
                        if e.errno != errno.EIO: raise
                        chunk=b""
                    if not chunk:
                        _,status=os.waitpid(pid,0)
                        pid=0
                        if marker is not None:
                            raise RuntimeError("PTY exited before expected frame: "+repr(marker)+" tail="+repr(seen[-900:]))
                        return os.waitstatus_to_exitcode(status),seen
                    seen+=chunk
            if progress:
                cursor = seen.index(marker,cursor)+len(marker)
            if keys:
                os.write(fd,keys)
        raise AssertionError("unexpected PTY state")
    finally:
        if pid:
            try: os.kill(pid,signal.SIGKILL)
            except ProcessLookupError: pass
            os.waitpid(pid,0)
        os.close(fd)


def main(wheels):
    uidmap=Path("/proc/self/uid_map").read_text().split()
    if not (os.geteuid()==0 and len(uidmap)==3 and uidmap[0]=="0" and int(uidmap[1])>0 and uidmap[2]=="1"
            and Path("/proc/net/dev").read_text().count(":") == 1 and "\n    lo:" in Path("/proc/net/dev").read_text()):
        raise SystemExit("Requires unprivileged --user --map-root-user --mount --pid --fork --net; refuses host root")
    wheels, src=Path(wheels).resolve(), HERE
    mount(["--make-rprivate","/"])
    mount(["-t","tmpfs","-o","mode=0700,nosuid,nodev","tmpfs","/tmp"])
    root=Path(tempfile.mkdtemp(prefix="gfctl-operator-witness-"))
    root.chmod(0o755)
    for p in ("proc","dev","etc","run/witness","opt","usr/bin","usr/lib","usr/lib64","usr/share","usr/sbin","var/lib"):
        (root/p).mkdir(parents=True,mode=0o755,exist_ok=True)
    for p in ("usr/bin","usr/sbin","usr/lib","usr/lib64","usr/share"):
        mount(["--bind","/"+p,str(root/p)])
        mount(["-o","remount,bind,ro",str(root/p)])
    mount(["--rbind","/dev",str(root/"dev")])
    # The kernel still exposes real read-only /proc/self/fd for sealed sshsig verification.
    mount(["-t","proc","-o","nosuid,nodev,noexec,ro","proc",str(root/"proc")])
    for name in ("bin","lib","lib64","sbin"):
        (root/name).symlink_to("usr/"+name)
    kit=root/"usr/local/libexec/gfctl-operator-kit/1"
    for name in ("gfctl","install.py"):
        write(kit/name,(src/name).read_bytes(),0o700)
    write(root/"etc/passwd",b"root:x:0:0:fixture:/root:/bin/sh\n")
    write(root/"etc/group",b"root:x:0:\n")
    write(root/"etc/nsswitch.conf",b"passwd: files\ngroup: files\nhosts: files\n")
    write(root/"etc/machine-id",(MACHINE+"\n").encode())
    write(root/"usr/local/bin/gfctl", b"#!/bin/sh\necho ORIGINAL_V1_FIXTURE\n",0o755)
    legacy=root/"usr/local/bin/gfctl"
    old=(legacy.stat().st_ino,HASH(legacy.read_bytes()),stat.S_IMODE(legacy.stat().st_mode))
    libexec=root/"usr/local/libexec/gf3"
    write(libexec/"gf3_same_host_control.py",GATE)
    write(libexec/"gf3_prepare_release.py",PREP)
    review=raw({"engine":"gf3-stock-same-host-release-v1","schema":1,"source":SOURCE,
                "machine_sha256":HASH(("gf3-same-host-release-v1:"+MACHINE).encode()),
                "sha256":{"control":HASH(GATE),"prepare":HASH(PREP),"engine":"7"*64,"maintenance":"8"*64,"menu":"9"*64}})
    write(root/"etc/gfctl/same-host-release-review.json",review,0o600)
    write(root/"run/witness/owner",b"v2")
    for p in ("usr/local/bin","etc/gfctl"): (root/p).chmod(0o755)
    live=root/"opt/gfctl-v2-live-tool"
    slot=live/("slot-"+SLOT)
    lib=slot/"lib"
    for path in sorted((ROOT/"tools/gfctl/gfctl").rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts and path.suffix==".py":
            write(lib/path.relative_to(ROOT/"tools/gfctl"),path.read_bytes())
    # This deploy-entry proof does not provide/claim an operating Backup path.
    ops=lib/"gfctl/tui/single_host_ops.py"
    if not ops.exists():
        write(ops,b'raise ImportError("Backup deliberately unavailable in deploy-entry-only fixture")\n')
    lock=(ROOT/"tools/gfctl/requirements-tui.lock").read_text()
    pins=re.findall(r"^([A-Za-z0-9._-]+)==([0-9.]+) --hash=sha256:([a-f0-9]{64})$",lock,re.M)
    assert len(pins)==9
    for name,version,digest in pins:
        wheel=wheels/(re.sub(r"[-_.]+","_",name).lower()+"-"+version+"-py3-none-any.whl")
        assert HASH(wheel.read_bytes())==digest
        with zipfile.ZipFile(wheel) as z:
            for info in z.infolist():
                pp=PurePosixPath(info.filename)
                assert not pp.is_absolute() and ".." not in pp.parts
                if not info.is_dir(): write(lib/str(pp), z.read(info))
    hashes={p.relative_to(slot).as_posix():HASH(p.read_bytes()) for p in lib.rglob("*") if p.is_file()}
    meta=raw({"kind":"gfctl-live-passive-slot/1","source_sha":SOURCE,"bundle_sha256":SLOT,
              "library_hashes":hashes,"management_activation":False})
    write(slot/"package.json",meta)
    initial=raw({"request_id":"9"*32,"before":None});GP=HASH(initial)
    state=raw({"kind":"gfctl-live-passive-generation/1","action":"place","source_sha":SOURCE,
               "slot":SLOT,"slot_metadata_sha256":HASH(meta),"plan_sha256":GP,
               "writer_authorized":False,"activation_authorized":False})
    gen=live/("gen-"+GP)
    write(gen/"state.json",state)
    write(gen/"plan.json",initial,0o400)
    write(live/("claim-"+"9"*32+".json"),raw({"generation":"gen-"+GP,"request_id":"9"*32,"plan_sha256":GP}),0o400)
    (live/"current").symlink_to(gen.name)
    key=Path("/tmp/fixture-site")
    run(["/usr/bin/ssh-keygen","-q","-t","ed25519","-N","","-f",str(key)])
    pub=(key.with_suffix(".pub")).read_bytes().split()[1]
    write(root/"etc/gfctl-v2-managed-hooks/trust/site",
          b'gf3-hook-site namespaces="gf3-same-host-managed-hooks-site-v1" ssh-ed25519 '+pub+b'\n')
    inbox=root/"var/lib/gfctl-v2-managed-hooks/inbox/operator-console-v1"
    receipt=raw({"kind":"gf3-same-host-operator-entry/2","scope":"fixed-local-operator-tty","operator_command":"/usr/local/bin/gfctl-v2","grants_writer":False,
                 "source_sha":SOURCE,"machine_sha256":HASH(("gf3-same-host-release-v1:"+MACHINE).encode()),
                 "entry_sha256":HASH((kit/"gfctl").read_bytes()),"stock_review_sha256":HASH(review),
                 "generation_sha256":GP,"slot_sha256":SLOT,"slot_metadata_sha256":HASH(meta)})
    write(inbox/"admission.json",receipt,0o600)
    def sign(namespace,data):
        return run(["/usr/bin/ssh-keygen","-q","-Y","sign","-n",namespace,"-f",str(key),"-"],
                   input=data,stdout=sp.PIPE).stdout
    signfile=inbox/"admission.json.sig"
    signature=sign(NS,receipt)
    install=["/usr/sbin/chroot",str(root),"/usr/local/libexec/gfctl-operator-kit/1/install.py"]
    installed=root/"opt/gfctl-v2-operator"
    def installing(rc,label):
        p=sp.run(install,env=ENV,capture_output=True,timeout=15)
        if p.returncode != rc and rc == 0:
            run(["/usr/sbin/chroot",str(root),"/usr/bin/python3","-ISB","-c",
                 "import runpy;runpy.run_path('/usr/local/libexec/gfctl-operator-kit/1/install.py')['main']()"],env=ENV)
        assert p.returncode==rc and label.encode() in p.stdout+p.stderr,(rc,p)
    for namespace,payload in (("gf3-same-host-managed-hooks-site-v1",receipt),
                              (NS,raw({**json.loads(receipt),"source_sha":"8"*40}))):
        write(signfile,sign(namespace,payload),0o600)
        installing(3,"NOT_CONFIRMED")
        assert not installed.exists()
    write(signfile,signature,0o600)
    proposal=run([*install,"--propose"],env=ENV,capture_output=True,timeout=15)
    assert json.loads(proposal.stdout)==json.loads(receipt) and not installed.exists()
    alias=root/"usr/local/bin/gfctl-v2"
    # Refuse a pre-existing user command (even an empty valid file) without replacing either name.
    write(alias,b"foreign command retained",0o700)
    installing(3,"NOT_CONFIRMED")
    assert alias.read_bytes()==b"foreign command retained" and not installed.exists()
    alias.unlink()
    installing(0,"PLACED_NO_HANDOVER")
    assert os.readlink(alias)=="/opt/gfctl-v2-operator/bin/gfctl"
    # Equivalent persistent state to interruption between atomic slot and link publication.
    alias.unlink()
    entry_inode=(installed/"bin/gfctl").stat().st_ino
    installing(0,"ALREADY_PLACED_NO_HANDOVER")
    assert os.readlink(alias)=="/opt/gfctl-v2-operator/bin/gfctl" and (installed/"bin/gfctl").stat().st_ino==entry_inode
    installing(0,"ALREADY_PLACED_NO_HANDOVER")
    path="/usr/local/bin/gfctl-v2"
    shell=["/bin/sh","-c","command -v gfctl-v2; exec gfctl-v2"]
    deploy_marker=b"Deploy PROD2"
    cancel="Скасовано".encode()
    # Real installed entry in two terminal sizes, including hidden-by-markup
    # regression and both safe default exits. There is no positive live grant.
    for size, decline in (((80,24), b"\x1b"), ((120,36), b"\r")):
        code,guide=pty_command(root,shell,(("[M] Моніторинг".encode(),b"m"),
                                           ("[5] Після reboot".encode(),b"3"),(b"Guard",b"\x1b"),(b"GF3 Control",b"q")),
                               size=size,progress=True)
        assert code==0 and "[5] Після reboot".encode() in guide and b"Guard" in guide
        # A separate new session proves missing evidence cannot enable lifecycle.
        code,life=pty_command(root,shell,((b"Start / Stop / Restart: [A]",b"a"),
                                          ("Керування заблоковано".encode(),b"\x11")),size=size,progress=True)
        assert code==0 and b"[1] Start" in life and b"[2] Stop" in life and b"[3] Restart" in life
        code,screen=pty_command(root,shell,((deploy_marker,b"11"),(TARGET.encode(),decline),(cancel,b"q")),
                                size=size,progress=True)
        assert code==0 and path.encode() in screen
        for label in ("[11] Deploy PROD2","[X] Rollback","[A] Застосунок","[B] Backup","[S] Storage / очищення",
                      "[M] Моніторинг","[R] Квитанція Deploy","[I] Стан Backup","[V] Стан Rollback"):
            assert label.encode() in screen, (size,label)
    calls=(root/"run/witness/gateway-calls").read_text().splitlines()
    assert calls.count("plan")==2 and not (root/"run/witness/UNEXPECTED-APPLY").exists(),calls
    write(root/"run/witness/owner",b"v1")
    code,_=pty_command(root,shell)
    assert code==3
    # Exact readonly option still requires an authorized v2 operator. No virtual proof,
    # receipt, output signature or fallback, even when opened at a real installed PTY.
    blocked="Пропозицію не сформовано".encode()
    code,proposal_screen=pty_command(root,["/usr/local/bin/gfctl-v2","--lifecycle-proposal"])
    assert code==3 and blocked in proposal_screen and b"UNSIGNED_LIFECYCLE" not in proposal_screen
    for wrong in (["/bin/sh","-c","exec gfctl-v2 --deploy"],
                  ["/usr/local/bin/gfctl-v2","--lifecycle-proposal","--apply"],
                  ["/usr/local/bin/gfctl-v2","--lifecycle-proposal=/tmp/other"]):
        code,refused=pty_command(root,wrong)
        assert code==3 and blocked not in refused and b"GFCTL_OPERATOR_NOT_ADMITTED" in refused
    original=sp.run(["/usr/sbin/chroot",str(root),"/usr/local/bin/gfctl"],env=ENV,capture_output=True,check=True)
    assert b"ORIGINAL_V1_FIXTURE" in original.stdout
    write(root/"run/witness/owner",b"v2")
    extra=lib/"unexpected.py"
    write(extra,b"# not signed\n")
    code,_=pty_command(root,shell)
    assert code==3
    extra.unlink()
    realreceipt=installed/"admission.json"
    write(realreceipt,raw({**json.loads(receipt),"grants_writer":True}),0o600)
    code,_=pty_command(root,shell)
    assert code==3
    write(realreceipt,receipt,0o600)
    (live/"current").unlink()
    code,_=pty_command(root,shell)
    assert code==3
    assert (legacy.stat().st_ino,HASH(legacy.read_bytes()),stat.S_IMODE(legacy.stat().st_mode))==old
    assert not (root/"run/witness/UNEXPECTED-APPLY").exists()
    # New session and an independently sealed test profile. Run the exact
    # tracked Control's status verb against test-owned historical rows, not
    # against the limited fake CI gateway exercised by [11] above.
    from operator_reconnect_witness import exercise_receipts
    (live/"current").symlink_to(gen.name)
    (installed.parent/".first-fixture-only").mkdir(mode=0o700)
    installed.rename(installed.parent/".first-fixture-only/previous")
    # An unexpected dangling command is not evidence that a fresh target may be published.
    installing(3,"NOT_CONFIRMED")
    alias.unlink()
    def fresh_binding():
        proposal=run([*install,"--propose"],env=ENV,capture_output=True,timeout=15).stdout
        write(inbox/"admission.json",proposal,0o600)
        write(signfile,sign(NS,proposal),0o600)
        installing(0,"PLACED_NO_HANDOVER")
    reconnect=exercise_receipts(root,ROOT,legacy,SOURCE,MACHINE,write,raw,pty_command,shell,fresh_binding)
    print(json.dumps({"scope":"isolated-mounted-root-PTY; fixture stock/CI; no SSH or actual deployment",
        "result":"PASS","prefix":"gfctl-v2 then literal 11 then Escape or default Enter","short_command_bound":True,"interrupted_command_publication_recovered":True,"foreign_command_refused":True,"verified_runtime_files":len(hashes),
        "wheel_pins":len(pins),"typed_site_signature_verified":True,"idempotent_installer":True,
        "distinct_signature_namespace_enforced":True,"unknown_runtime_refused":True,"withdrawal_refused":True,
        "v1_kept":True,"argument_refused":True,"unsigned_proposal_option_no_v1_or_extra_arguments":True,"unproven_lifecycle_effect_refused":True,"review_calls":2,"stock_apply_calls":0,"visible_action_shortcuts":9,"readonly_observer_navigation":True,"sizes":["80x24","120x36"],"deploy_reconnect":reconnect}))


if __name__=="__main__":
    if len(sys.argv)!=2: raise SystemExit("Usage: unshare --user --map-root-user --mount --pid --fork --net python3 witness.py PINNED_WHEELHOUSE")
    main(sys.argv[1])
