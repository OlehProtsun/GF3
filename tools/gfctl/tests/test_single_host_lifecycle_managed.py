"""One-host lifecycle proof/entry tests; no fake successful Docker effects."""
from __future__ import annotations

from contextlib import closing
import copy
from pathlib import Path
import sqlite3
import struct
import tempfile
import unittest
from unittest.mock import patch, Mock
import sys
import time

if sys.platform=="linux":
    from gfctl.adapters import single_host_lifecycle as native, single_host_lifecycle_control as ctl
    from gfctl.adapters import single_host_lifecycle_cold as cold, single_host_lifecycle_admission as a
    from gfctl.adapters import single_host_lifecycle_operator as op
    from gfctl.core.lab import Blocked
    from gfctl.core import migrations as ef

MID="20261219010101_CatalogFixture"
REQ="1"*32;REV="a"*40;SHA="b"*64
BOOT="11111111-2222-3333-4444-555555555555"


@unittest.skipUnless(sys.platform=="linux","single-host Linux entry")
class Entry(unittest.TestCase):
    def setUp(self):
        self.c=Mock(); self.enterContext(patch.object(op.backup,"open_controller",return_value=self.c))
        self.c.load.return_value={"owner":"v2","active":None,"generation":1,"requests":{}}
        self.c.boot_id.return_value=BOOT

    def test_operator_availability_is_only_structural_and_fail_closed_when_busy(self):
        with patch.object(native,"read_current",return_value={"boot":BOOT,"state":"running"}) as read:
            self.assertEqual(op.status()["can_review_actions"],["app-stop","app-restart"])
            self.c.load.return_value["active"]=REQ
            self.assertEqual(op.status()["can_review_actions"],[])
            read.assert_called_once()
            self.c.load.return_value.update(owner="v1",active=None)
            self.assertEqual(op.status()["state"],"unavailable")
            read.assert_called_once()

    def test_operator_exact_prompt_and_readback_do_not_reinvoke(self):
        p={"plan":{"action":"app-start"},"native":{}}
        with patch.object(ctl,"apply_operation",return_value={"receipt":{}}) as apply:
            for no in ("start","STOP","yes","START ",None):
                with self.assertRaises(Blocked):op.apply(p,no)
            apply.assert_not_called()
            self.assertEqual(op.apply(p,"START"),{"receipt":{}})
            apply.assert_called_once_with(self.c,p,native.digest(p["plan"]))
            self.assertEqual(op.inspect_request(REQ),{"request":REQ,"status":"not-admitted"})
            self.c.load.return_value["requests"][REQ]={"action":"app-start","status":"live-intent"}
            self.assertEqual(op.inspect_request(REQ),{"request":REQ,"action":"app-start","status":"live-intent"})
            self.c.load.return_value["requests"][REQ]["action"]="backup-local"
            with self.assertRaises(Blocked):op.inspect_request(REQ)
            apply.assert_called_once()

    def test_stopped_receipt_requires_same_clean_stop_and_generation(self):
        row={"action":"app-stop","generation":1,"approval":"5"*64,"status":"lifecycle-completed"}
        row["result_sha256"]=ctl.stop_receipt(REQ,row["approval"],SHA)
        root={"generation":1,"requests":{REQ:row}}
        ctl.require_stop_origin(root,SHA)
        for key,bad in (("approval","6"*64),("status","live-intent"),("result_sha256","c"*64),
                        ("action","app-restart"),("generation",3)):
            with self.subTest(key=key):
                altered=copy.deepcopy(root);altered["requests"][REQ][key]=bad
                with self.assertRaises(Blocked): ctl.require_stop_origin(altered,SHA)
        with self.assertRaises(Blocked):ctl.require_stop_origin(root,"8"*64)
        # Missing or ambiguous origins are not a starting permit.
        two=copy.deepcopy(root);two["requests"]["b"*32]={**row,"result_sha256":ctl.stop_receipt("b"*32,row["approval"],SHA)}
        with self.assertRaises(Blocked):ctl.require_stop_origin(two,SHA)

    def test_clean_exit_indications_never_accept_external_signal_kill_oom_or_error(self):
        state={"Status":"exited","Pid":0,"Running":False,"FinishedAt":"2026-12-23T12:09:59.001Z",
               "StartedAt":"2026-12-23T12:01:59.001Z","ExitCode":0,"Error":"",
               "OOMKilled":False,"Paused":False,"Dead":False,"Restarting":False}
        self.assertEqual(a.exit_stamp({"State":state}),state["FinishedAt"])
        for k,bad in (("ExitCode",137),("ExitCode",False),("Error","bad"),("Dead",True),("OOMKilled",True),
                      ("Running",True),("Pid",12),("FinishedAt",state["StartedAt"])):
            with self.subTest(k=k),self.assertRaises(Blocked):
                a.exit_stamp({"State":{**state,k:bad}})

    def test_persisted_noncreating_docker_mounts_cannot_come_from_binds_or_an_automkdir(self):
        rows=[{"Type":"bind","Source":str(a.STARTUP/n),"Target":"/run/gfctl/"+n,"ReadOnly":True}
              for n in a.rollback.ENROLLED]
        good={"Mounts":rows,"Binds":["gf3-data:/data:rw"]}
        a._persisted_marker_mounts(good)
        for key,bad in (("Mounts",rows[:1]),("Mounts",rows+rows[:1]),("Binds",["/other:"+rows[0]["Target"]+":ro"])):
            with self.subTest(key=key),self.assertRaises(Blocked):
                a._persisted_marker_mounts({**good,key:bad})
        for it in ({"BindOptions":{"CreateMountpoint":True}},{"ReadOnly":False},{"Source":"/tmp/some-copy"},
                   {"BindOptions":{"Propagation":"rshared"}}):
            with self.subTest(it=it),self.assertRaises(Blocked):
                a._persisted_marker_mounts({**good,"Mounts":[{**rows[0],**it},rows[1]]})

    def test_stopped_policy_is_not_a_running_or_rollback_shortcut(self):
        n1,n2=a.rollback.ENROLLED; source=Path("/fixed/volume")
        dest=lambda n: {"Source":str(a.STARTUP/n),"Destination":"/run/gfctl/"+n,"RW":False}
        row={"Path":"dotnet","Args":["WebApi.dll"],"Config":{"Entrypoint":["dotnet","WebApi.dll"],
             "Cmd":None,"WorkingDir":"/app","User":"app"},"HostConfig":{"AutoRemove":False,"Mounts":[
             {"Type":"bind","Source":str(a.STARTUP/n),"Target":"/run/gfctl/"+n,"ReadOnly":True} for n in (n1,n2)]},
             "Mounts":[dest(n1),dest(n2),{"Destination":"/data","Source":str(source)}],
             "State":{"Running":False,"Status":"exited","Pid":0,"ExitCode":0,"OOMKilled":False,"Error":"",
             "Dead":False,"Restarting":False,"Paused":False,"StartedAt":"2026-12-23T12:01:59.01Z",
             "FinishedAt":"2026-12-23T12:02:59.02Z"}}
        config={"services":{"gf3-app":{"volumes":[{"type":"volume","source":"gf3-data","target":"/data"},
             *[{"type":"bind","source":str(a.STARTUP/n),"target":"/run/gfctl/"+n,"read_only":True,
                "bind":{"create_host_path":False}} for n in (n1,n2)]]}}}
        calc=lambda: a.runtime_policy(row,SHA,"gf3-data",source,a.STARTUP,compose=config)
        with patch.object(a.rollback,"_recorded_app_policy",return_value=SHA),patch.object(a.rollback,
                  "_live_startup_mounts",side_effect=Blocked("no live kernel namespace")) as live:
            self.assertEqual(calc(),SHA);live.assert_not_called()
            with self.assertRaises(Blocked):a.rollback._app_policy(row,SHA,"gf3-data")
            live.assert_called_once();live.reset_mock()
            row["State"]["ExitCode"]=137
            with self.assertRaises(Blocked):calc()
            live.assert_not_called();row["State"].update(Running=True,Status="running",Pid=444,ExitCode=0)
            with self.assertRaises(Blocked):calc()
            live.assert_called_once()
            config["services"]["gf3-app"]["volumes"][1]["bind"]["create_host_path"]=True
            for running in (False,True):
                row["State"]["Running"]=running
                with self.assertRaises(Blocked):calc()

    def test_stopped_topology_requires_original_bridge_and_no_live_app_or_foreign_peer(self):
        net="gf3_gf3-internal";ng="c"*64;ap="d"*64;ep="e"*64
        nginx={"Id":ng,"NetworkSettings":{"Networks":{net:{"NetworkID":SHA,"EndpointID":ep,"IPAddress":"172.23.0.2"}}}}
        app={"Id":ap,"HostConfig":{"NetworkMode":net},"NetworkSettings":{"Networks":{net:{"NetworkID":"","EndpointID":"","IPAddress":""}}}}
        b={"Id":SHA,"Name":net,"Driver":"bridge","Containers":{ng:{"EndpointID":ep}},"IPAM":{"Config":[{"Subnet":"172.23.0.0/24"}]}}
        a.read_topology(app,nginx,b,[SHA,"172.23.0.0/24","gf3-data"],net,False)
        for other in (ap,"f"*64):
            d=copy.deepcopy(b);d["Containers"][other]={"EndpointID":"a"*64}
            with self.assertRaises(Blocked): a.read_topology(app,nginx,d,[SHA,"172.23.0.0/24","gf3-data"],net,False)
        app["NetworkSettings"]["Networks"][net]["IPAddress"]="172.23.0.10"
        with self.assertRaises(Blocked): a.read_topology(app,nginx,b,[SHA,"172.23.0.0/24","gf3-data"],net,False)


@unittest.skipUnless(sys.platform=="linux","SQLite data specimen")
class Cold(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path=self.root/"SQLite.db"

    @staticmethod
    def fill(con):
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA wal_autocheckpoint=0")
        con.execute('CREATE TABLE "__EFMigrationsHistory" ("MigrationId" TEXT PRIMARY KEY NOT NULL,"ProductVersion" TEXT NOT NULL)')
        con.execute('INSERT INTO "__EFMigrationsHistory" VALUES(?,?)',(MID,"10.0.0"))
        con.commit()

    def cold(self,p,wal):
        return cold._cold_database(p,wal,{},time.monotonic()+3)

    def test_cleanly_closed_wal_header_and_no_sidecars(self):
        with closing(sqlite3.connect(self.path)) as db:
            self.fill(db);schema=ef.schema_stamp(db)
        self.assertEqual(self.path.read_bytes()[18:20],b"\x02\x02")
        self.assertFalse((self.root/"SQLite.db-wal").exists())
        self.assertEqual(self.cold(self.path,0),(ef.history_stamp([MID]),schema))

    def test_complete_real_wal_replayed_only_on_private_copy_rejects_bad_commit_or_trailing_bytes(self):
        # Keep the writer open while constructing specimens. Cold.inspect never
        # permits this on an original; this test targets only the private reader.
        with closing(sqlite3.connect(self.path)) as db:
            self.fill(db)
            db.execute("CREATE TABLE late_record (id INTEGER PRIMARY KEY, label TEXT)")
            db.execute("INSERT INTO late_record VALUES (1,'committed during close')")
            db.commit();schema=ef.schema_stamp(db)
            before=self.path.read_bytes();wal=(self.root/"SQLite.db-wal").read_bytes()
            for index,variant in enumerate((wal,wal[:-1],wal+b"\0"*4096,wal[:-1]+bytes([wal[-1]^127]))):
                sub=self.root/str(index);sub.mkdir(mode=0o700)
                path=sub/"SQLite.db";path.write_bytes(before);(sub/"SQLite.db-wal").write_bytes(variant)
                if index:
                    with self.assertRaises((Blocked,sqlite3.Error)):self.cold(path,len(variant))
                else:
                    self.assertEqual(self.cold(path,len(variant)),(ef.history_stamp([MID]),schema))
                    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as reader:
                        self.assertEqual(reader.execute("SELECT label FROM late_record WHERE id=1").fetchone(),
                                         ("committed during close",))
            self.assertEqual((self.root/"SQLite.db-wal").read_bytes(),wal)
            self.assertEqual(self.path.read_bytes(),before)


if __name__=="__main__": unittest.main()
