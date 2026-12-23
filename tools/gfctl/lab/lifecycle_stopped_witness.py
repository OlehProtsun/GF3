#!/usr/bin/env python3
"""Real SQLite writer, SIGTERM, GIF and readonly-bind fixture; not a Docker/production use grant."""
from contextlib import closing,contextmanager
import hashlib
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess as sp
import sys
import tempfile
import time
from unittest.mock import patch

TOP=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(TOP/"tools/gfctl"))
from gfctl.adapters import single_host_lifecycle_cold as cold, single_host_lifecycle_workload as w
from gfctl.core import backup, migrations as ef
from gfctl.core.lab import Blocked

MID="20261219010101_CatalogFixture"
GIF_NAME="f"*32+".gif"
BYTES=b"GIF89a"+"a late graceful local fixture".encode("ascii")
ENV={"PATH":"/usr/bin:/bin","LC_ALL":"C","HOME":"/nonexistent"}


def mount(*opts):
    sp.run(["/usr/bin/mount",*map(str,opts)],env=ENV,stdin=sp.DEVNULL,check=True)


def stopped(root, received):
    path=root/"SQLite.db"
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute('CREATE TABLE "__EFMigrationsHistory" ("MigrationId" TEXT PRIMARY KEY NOT NULL,"ProductVersion" TEXT NOT NULL)')
        db.execute("INSERT INTO __EFMigrationsHistory VALUES (?,?)",(MID,"10.0.0"))
        db.execute("CREATE TABLE communication_message (id INTEGER PRIMARY KEY, gif_attachment_json TEXT)")
        db.commit()
        def shutdown(_sig,_frame): received.append(True)
        signal.signal(signal.SIGTERM,shutdown)
        print("ready",flush=True)
        while not received: signal.pause()
        # A true late write: NOT present at pre-stop review. The cold witness must
        # describe this commit, not a backup made before the termination signal.
        (root/backup.MEDIA/GIF_NAME).write_bytes(BYTES)
        db.execute("INSERT INTO communication_message VALUES(57,?)",
                   (json.dumps({"key":GIF_NAME[:-4],"size":len(BYTES)}),))
        db.commit()


def original_bytes(path):
    out={}
    for f in sorted(path.rglob("*")):
        if f.is_file():out[str(f.relative_to(path))]=(cold.stamp(f.stat()),hashlib.sha256(f.read_bytes()).hexdigest())
    return out


@contextmanager
def pid_writer(source):
    pid=os.fork()
    if pid==0:
        try:
            stopped(source,[])
        except BaseException:os._exit(3)
        os._exit(0)
    try:yield pid
    finally:
        try:os.kill(pid,signal.SIGTERM)
        except ProcessLookupError:pass
        try:os.waitpid(pid,0)
        except ChildProcessError:pass


def main():
    uidmap=Path("/proc/self/uid_map").read_text().split()
    if not(os.geteuid()==0 and len(uidmap)==3 and uidmap[0]=="0" and int(uidmap[1])>0 and uidmap[2]=="1" and
           Path("/proc/net/dev").read_text().count(":")==1 and os.getpid()==1):
        raise SystemExit("use a disposable restricted root-mapped mount/PID/network namespace")
    mount("--make-rprivate","/"); mount("-t","tmpfs","-o","mode=0755,nosuid,nodev","tmpfs","/tmp")
    mount("-t","proc","-o","nosuid,nodev,noexec,ro","proc","/proc")
    with tempfile.TemporaryDirectory(prefix="gfctl-stop-proof-") as top:
        folder=Path(top); data=folder/"data";ro=folder/"read-only";stage=folder/"scratch"
        for p in (data,ro,stage):p.mkdir(mode=0o700)
        (data/backup.MEDIA).mkdir()
        mount("-t","tmpfs","-o","size=180m,mode=0700,nosuid,nodev,noexec","tmpfs",stage)
        mount("--bind",data,ro);mount("-o","remount,bind,ro",ro)
        # Container cannot supply real host /sys/fs/cgroup + PID1=systemd; only
        # its mounting check is isolated here, never proc/FD/maps/file witnesses.
        with patch.object(w,"_host_kernel_views",return_value=None):
            with pid_writer(data) as pid:
                # Wait until the writer has installed the signal handler and
                # all required descriptors exist without opening the test DB.
                for _ in range(500):
                    if (data/"SQLite.db-shm").exists() and int(next(
                        x.split()[1] for x in Path(f"/proc/{pid}/status").read_text().splitlines() if x.startswith("SigCgt:")),16)&(1<<(signal.SIGTERM-1)):break
                    time.sleep(.01)
                else: raise AssertionError("SQLite writer unavailable")
                try: cold.inspect(data,ro,time.monotonic()+8,root=stage)
                except Blocked: pass
                else: raise AssertionError("accepted a writer before shutdown")
                os.kill(pid,signal.SIGTERM); got,status=os.waitpid(pid,0)
                assert got==pid and os.waitstatus_to_exitcode(status)==0
            before=original_bytes(data)
            assert (data/"SQLite.db").read_bytes()[18:20]==b"\x02\x02"
            assert set(before)=={"SQLite.db",backup.MEDIA+"/"+GIF_NAME}
            stamped=cold.inspect(data,ro,time.monotonic()+15,root=stage)
            assert stamped[0]==ef.history_stamp([MID])
            assert stamped==cold.inspect(data,ro,time.monotonic()+12,root=stage)
            assert original_bytes(data)==before and list(stage.iterdir())==[]
            alt=folder/"untrusted";alt.mkdir()
            try:cold.inspect(data,alt,time.monotonic()+8,root=stage)
            except Blocked:pass
            else:raise AssertionError("unbound source accepted")
            # Verify the committed late marker by opening an immutable *separate*
            # copy only. Neither restoration nor a re-issued Start is being claimed.
            copied=folder/"independent.sqlite";copied.write_bytes((ro/w.DB).read_bytes())
            with closing(sqlite3.connect(copied.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
                row=db.execute("SELECT id,gif_attachment_json FROM communication_message").fetchone()
                assert row[0]==57 and json.loads(row[1])["key"]==GIF_NAME[:-4]
            assert (ro/backup.MEDIA/GIF_NAME).read_bytes()==BYTES
            (data/backup.MEDIA/GIF_NAME).write_bytes(b"X"*len(BYTES))
            assert stamped[2]!=cold.inspect(data,ro,time.monotonic()+10,root=stage)[2]
            # Nested test-only mounts are not ours to rmtree. Drop the mounts
            # first; this unshare namespace disappears with its PID 1.
            for path in (ro,stage):
                sp.run(["/usr/bin/umount",str(path)],check=True,env=ENV)
    print(json.dumps({"actual_separate_pid":True,"signal":"SIGTERM","late_commit_and_gif":True,
          "live_writer_refused":True,"actual_readonly_mount":True,"closed_db_wal_header":[2,2],"no_source_sidecars":True,
          "unchanged_source_bytes_times_inodes":True,"stopped_digest_repeatable":True,"same_length_media_change_detected":True,
          "fake_host_cgroup_mount_check_only":True,"docker_or_production_run":False},sort_keys=True))


if __name__=="__main__":main()
