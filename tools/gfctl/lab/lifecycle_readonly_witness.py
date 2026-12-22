#!/usr/bin/env python3
"""Root-mapped, isolated fixture. Real ro WAL/PIDs/signatures, neither Docker nor a production grant."""
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess as sp
import sys
import tempfile
import time
from unittest.mock import patch

TOP=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(TOP/"tools/gfctl"),str(TOP/"tools/gfctl/tests"),str(TOP/"deploy/security/tests")]
from gfctl.adapters import single_host_lifecycle_workload as w
from gfctl.contracts.production_observation import machine_binding
from gfctl.core.lab import Blocked
from test_gf3_same_host_control import ControlTest
from test_single_host_lifecycle_workload import MID, REV, Source

SQL=('CREATE TABLE "__EFMigrationsHistory" ("MigrationId" TEXT PRIMARY KEY NOT NULL, "ProductVersion" TEXT NOT NULL)',
     'CREATE TABLE "fixture_table" ("id" INTEGER PRIMARY KEY)')
ENV={"PATH":"/usr/bin:/bin","LC_ALL":"C","HOME":"/nonexistent"}


def mount(*args):
    sp.run(["/usr/bin/mount",*map(str,args)],env=ENV,check=True,stdin=sp.DEVNULL)


def snapshot(path):
    out={}
    for name in w.DB_FILES:
        p=path/name
        if p.exists():
            s=p.stat()
            out[name]=(s.st_dev,s.st_ino,s.st_size,s.st_ctime_ns,s.st_mtime_ns,hashlib.sha256(p.read_bytes()).hexdigest())
    return out


def schema(db):
    for sql in SQL: db.execute(sql)
    db.execute('INSERT INTO "__EFMigrationsHistory" VALUES(?, ?)',(MID,"10.0.0"))
    db.commit()


@contextmanager
def separate_writer(path):
    script=("import sqlite3,sys; p=sqlite3.connect(sys.argv[1]); "
            "assert p.execute('PRAGMA journal_mode=WAL').fetchone()==('wal',); "
            "p.execute('PRAGMA wal_autocheckpoint=0'); "
            f"[p.execute(s) for s in {SQL!r}]; "
            f"p.execute('INSERT INTO \"__EFMigrationsHistory\" VALUES(?, ?)',({MID!r},'10.0.0')); "
            "p.commit(); print('ready',flush=True); sys.stdin.readline(); p.close()")
    with sp.Popen(["/usr/bin/python3","-ISB","-c",script,str(path)],
                  env=ENV,stdin=sp.PIPE,stdout=sp.PIPE,text=True) as p:
        try:
            assert p.stdout.readline().strip()=="ready","separate test writer did not initialize"
            yield p.pid
        finally:
            p.stdin.write("\n");p.stdin.flush()
            assert p.wait(timeout=4)==0


@contextmanager
def foreign(path):
    # A real alternative mount namespace holding a fixture FD. Opens no live data.
    script="import os,sys; x=os.open(sys.argv[1],os.O_RDWR); print('ready',flush=True); sys.stdin.readline(); os.close(x)"
    with sp.Popen(["/usr/bin/unshare","--mount","--propagation","private","/usr/bin/python3","-ISB","-c",script,str(path)],
                  env=ENV,stdin=sp.PIPE,stdout=sp.PIPE,text=True) as p:
        try:
            assert p.stdout.readline().strip()=="ready", "foreign fixture did not open the test DB"
            yield
        finally:
            p.stdin.write("\n");p.stdin.flush()
            assert p.wait(timeout=4)==0


def main():
    uidmap=Path("/proc/self/uid_map").read_text().split()
    if not (os.geteuid()==0 and len(uidmap)==3 and uidmap[0]=="0" and int(uidmap[1])>0 and uidmap[2]=="1"
            and Path("/proc/net/dev").read_text().count(":")==1 and os.getpid()==1):
        raise SystemExit("requires an unprivileged --user --map-root-user --mount --pid --fork --net fixture")
    mount("--make-rprivate","/")
    mount("-t","tmpfs","-o","mode=0755,nosuid,nodev","tmpfs","/tmp")
    mount("-t","proc","-o","nosuid,nodev,noexec,ro","proc","/proc")
    with tempfile.TemporaryDirectory(prefix="gfctl-workload-") as directory, \
            closing(sqlite3.connect(":memory:")) as reference:
        root=Path(directory); live=root/"live";ro=root/"mirror"
        live.mkdir();ro.mkdir()
        schema(reference)
        signed_schema=w.ef.schema_stamp(reference)
        file=live/w.DB
        with separate_writer(file) as writer_pid:
            assert os.stat(live/(w.DB+"-wal")).st_size>0
            mount("--bind",live,ro)
            mount("-o","remount,bind,ro",ro)
            known=w._data_nodes(live)
            mirrored_db=ro/w.DB
            try:
                unsafe=os.open(mirrored_db,os.O_WRONLY)
            except OSError as exc:
                assert exc.errno==30,exc
            else:
                os.close(unsafe); raise AssertionError("mirror permits writes")
            baseline=snapshot(live)
            assert w._ro_schema(live,ro,known,time.monotonic()+3)==(w.ef.history_stamp([MID]),signed_schema)
            assert snapshot(live)==baseline
            with closing(sqlite3.connect(file.as_uri()+"?mode=ro",uri=True)) as nested:
                nested.execute("SELECT COUNT(*) FROM sqlite_schema").fetchone()
                try:
                    w._ro_schema(live,ro,known,time.monotonic()+3)
                except Blocked as exc:
                    assert "observer already holds" in str(exc),exc
                else:
                    raise AssertionError("an observer with an inherited SQLite VFS view was accepted")
            baseline=snapshot(live)
            try:
                w._ro_schema(live,live,known,time.monotonic()+3)
            except Blocked:
                pass
            else:
                raise AssertionError("writable volume was mistaken for a read-only mirror")

            fixture=ControlTest()
            signed=Source()
            try:
                fixture.setUp()
                fixture.enter_v2()
                ctrl=fixture.control
                ledger=ctrl.state.read_bytes()
                signed.setUp()
                now=int(time.time())
                machine=b"e"*32+b"\n"
                disk=live.stat()
                signed.q.update(machine=machine_binding(machine),control_review=ctrl.load()["review"],
                                issued=now-20,expires=now+120,schema_sha256=signed_schema,
                                data_inodes=[disk.st_dev,disk.st_ino,*known[w.DB]])
                signed.seal()
                current={"boot":ctrl.boot_id(),"container":signed.q["container"],"image":signed.image["runtime_image_id"],
                         "revision":REV,"mount_dev":disk.st_dev,"mount_ino":disk.st_ino,"db_dev":known[w.DB][0],
                         "db_ino":known[w.DB][1],"restart_policy":"unless-stopped","state":"running",
                         "started_at":"2026-12-22T13:00:00.123456789Z"}
                plan=w.native.review("restart","a"*32,current,now=now)
                raw={w.TRUST:signed.trust,w.PUBLISHER:signed.publisher,w.MACHINE:machine,
                     **{w.ROOT/k:v for k,v in signed.files.items()}}
                projection=[current["image"],"linux","amd64","layers",["sha256:"+"1"*64],REV,
                            ["local/gf3@"+signed.image["platform_digest"]],None]
                pid=writer_pid
                proc=w._proc_identity(w.PROC/str(pid))
                def access(nodes,init,container,until):
                    assert init==pid and w._exclusive_users(nodes,pid,proc,until)=={pid}
                    return [container]
                with patch.object(w,"trusted_file",side_effect=lambda p,n:raw[p]), \
                        patch.object(w.images,"_projection",return_value=projection), \
                        patch.object(w.obs,"DATA",live),patch.object(w,"RO_VOLUME",ro), \
                        patch.object(w.native,"read_current",return_value=current), \
                        patch.object(w,"_installed_runtime",return_value=(pid,"static-nginx",root)), \
                        patch.object(w,"_writer_probe",side_effect=access):
                    with ctrl.app_locks() as fds:
                        result=w.read_restart_workload(ctrl,plan,current,"before",fds=fds)
                        p,s=w.lifecycle.workload_hash(plan,current,"before",lambda *_:result,time.time)
                        assert w.lifecycle.sha(p) and w.lifecycle.sha(s)
                        assert result["writer_ids"]==[current["container"]] and result["actual_schema"]==signed_schema
                        with foreign(file):
                            try:
                                w.read_restart_workload(ctrl,plan,current,"before",fds=fds)
                            except Blocked as exc:
                                assert "foreign host process" in str(exc),exc
                            else:
                                raise AssertionError("foreign SQLite FD was treated as the enrolled writer")
                    assert ctrl.state.read_bytes()==ledger
                final=snapshot(live)
                assert final==baseline, {k:[i for i,(a,b) in enumerate(zip(baseline[k],final[k])) if a!=b]
                                         for k in baseline.keys()&final.keys() if baseline[k]!=final[k]}
            finally:
                fixture.doCleanups()
                signed.doCleanups()
                sp.run(["/usr/bin/umount","--",str(ro)],env=ENV,check=True)
    print(json.dumps({"result":"PASS","scope":"owned, isolated Linux fixture; not a Docker or production admission",
        "real":["publisher signature","actual SQLite WAL/SHM bytes through kernel ro mount",
                "actual old Control lock pair","actual independent Linux PID/FD/maps"],
        "fixtures":["CI source","OCI/Docker runtime projection","systemd Docker cgroup membership"],
        "foreign_namespace_sqlite_fd_refused":True,"writable_mirror_refused":True,
        "observer_with_existing_sqlite_view_refused":True,
        "workload_bridge_typed":True,"protected_db_and_ledger_unchanged":True,"writes_admitted":False}))


if __name__=="__main__":
    main()
