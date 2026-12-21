"""New installed collector, actual WAL, bounded operator protocol/CLI and Textual (not an enrolled VM)."""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import socket
import sqlite3
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from gfctl import PROTOCOL
from gfctl import cli
from gfctl.adapters import channel, installed_identity, installed_monitor as mon, monitor_sources as src
from gfctl.adapters.linux_lab import handle
from gfctl.contracts import canonical
from gfctl.core.lab import atomic_json, Blocked
from gfctl.core.service_jobs import DurableService
from gfctl.tui.installed import InstalledConsoleAdapter

BOOT="11111111-2222-4333-8444-555555555555"
NOW=1800000000
CID="a"*32


class Rig:
    """Host counters in deterministic clock; isolated application data. No implicit OS/VM setup."""
    def __init__(self, path):
        self.base=Path(path).resolve()
        self.conf={"host_id":"lab-a","instance":"b"*32,"machine_id":"c"*32,"run_id":CID,"root":str(self.base)}
        self.cache=self.base/"cache.json"
        self.writer=mon.Collector(self.conf,BOOT,self.cache)
        self.n=0

    @contextlib.contextmanager
    def sources(self, *, cpu=23.5):
        def host(now,mono):
            self.n+=1
            return {"cpu_percent":src.reading(cpu,now),"swap_total_bytes":src.reading(0,now)}
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(self.writer,"host",side_effect=host))
            for fn in ("resolve_volume","app_signals","backups","system_signals","kernel_signals","reboot_signals","proxy_signals","cert_signals"):
                stack.enter_context(patch.object(mon,fn,side_effect=Blocked("no proof")))
            yield

    def view(self, **kw):
        return mon.cached_snapshot(self.conf,BOOT,cache=self.cache,**kw)


class CacheTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.r=Rig(tmp.name)

    def test_one_writer_with_zero_then_one_then_three_immutable_readers(self):
        with self.r.sources():
            self.assertEqual(self.r.view(now=NOW,mono=10)["collector_state"],"unavailable")
            self.r.writer.tick(now=NOW,mono=10)  # zero viewers
            self.r.writer.tick(now=NOW+2,mono=12)
            self.assertEqual(self.r.view(now=NOW+2,mono=12)["collector_tick"],2)  # one viewer
            self.r.writer.tick(now=NOW+4,mono=14)
            marker=self.r.cache.stat().st_mtime_ns,self.r.cache.read_bytes()
            for _ in range(3):
                result=self.r.view(now=NOW+4,mono=14)
                self.assertEqual((result["collector_tick"],result["collector_state"]),(3,"live"))
                self.assertIsNone(result["signals"]["restore_age_s"]["value"])
                self.assertEqual(result["signals"]["swap_total_bytes"]["value"],0)
            self.assertEqual(marker,(self.r.cache.stat().st_mtime_ns,self.r.cache.read_bytes()))
            self.assertEqual(self.r.n,3)
            self.assertLess(len(canonical(result)),channel.MAX)

    def test_stopped_clock_change_wrong_boot_and_replacement(self):
        with self.r.sources():self.r.writer.tick(now=NOW,mono=10)
        older=self.r.view(now=NOW+15,mono=25)
        self.assertEqual(older["collector_state"],"stale")
        self.assertEqual(older["signals"]["cpu_percent"]["quality"],"stale")
        self.assertEqual(self.r.view(now=NOW-50,mono=11)["collector_state"],"unavailable")
        other=mon.cached_snapshot(self.r.conf,"different",cache=self.r.cache,now=NOW,mono=10)
        self.assertIsNone(other["signals"]["cpu_percent"]["value"])
        for bad in ([],{"invalid":"x"},"x"*25000):
            atomic_json(self.r.cache,bad)
            self.assertEqual(self.r.view(now=NOW,mono=10)["collector_state"],"unavailable")

    def test_source_disappearing_preserves_original_age_and_never_claims_zero(self):
        with self.r.sources():self.r.writer.tick(now=NOW,mono=10)
        with patch.object(self.r.writer,"host",side_effect=Blocked("unavailable")):
            self.r.writer.tick(now=NOW+2,mono=12)
        signal=self.r.view(now=NOW+2,mono=12)["signals"]["cpu_percent"]
        self.assertEqual((signal["quality"],signal["value"],signal["observed_at"]),("stale",23.5,src.utc(NOW)))

    def test_unauthorized_or_changed_grant_is_not_served(self):
        conf={**self.r.conf,"roles":{"17":["view"]}}
        with patch.object(installed_identity,"_current_registry",return_value=conf) as registry,patch.object(installed_identity,"boot_id",return_value=BOOT):
            self.assertTrue(installed_identity.current_view_grant(conf,17,BOOT))
            registry.assert_called_once_with(verify_vm=False)
            self.assertFalse(installed_identity.current_view_grant(conf,18,BOOT))
            self.assertFalse(installed_identity.current_view_grant(conf,17,"reboot"))
            registry.return_value={**conf,"roles":{}}
            self.assertFalse(installed_identity.current_view_grant(conf,17,BOOT))

    def test_cli_framed_actual_service_and_tui_read_same_tick_without_capability_queries(self):
        now=int(time.time());mono=time.monotonic()
        with self.r.sources():self.r.writer.tick(now=now,mono=mono)
        verbs=[]
        service=DurableService(self.r.base,factory=None,identity=None,boot_id=BOOT,
                snapshot=lambda:self.r.view(now=now,mono=mono),authorize=lambda uid,role: uid==17 and role=="view")
        self.addCleanup(service.close)
        def framed(verb,payload=None):
            verbs.append(verb)
            left,right=socket.socketpair();left.settimeout(4)
            # Windows/portable profile: this one boundary stands in for Linux SO_PEERCRED.
            with left,patch("gfctl.adapters.linux_lab.peer_uid",return_value=17):
                worker=threading.Thread(target=handle,args=(right,service,{17}))
                worker.start()
                try:
                    channel.send_frame(left,{"protocol":PROTOCOL,"verb":verb,"payload":payload or {}})
                    reply=channel.read_frame(left)
                finally:worker.join(5)
                self.assertFalse(worker.is_alive())
                self.assertEqual(reply["code"],0)
                return reply["value"]
        with patch.object(cli,"service_call",side_effect=framed),patch("gfctl.monitoring.time.time", return_value=now),contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main(["--service","--json","monitor"]),7)
        response=json.loads(output.getvalue())
        self.assertEqual((response["collector_tick"],response["collector_state"],response["state"]),(1,"live","partial"))
        a=InstalledConsoleAdapter(framed);a.select("monitor");a.refresh()
        row=next(x for x in a.page("monitor").rows if x.key=="cpu_percent")
        self.assertIn("23.5",row.value);self.assertIn("proc.stat",row.detail)
        self.assertIn("Age:",row.detail)
        self.assertEqual(verbs,["snapshot","snapshot"])


class SourceTests(unittest.TestCase):
    def test_kernel_sources_cold_delta_zero_swap_and_no_ambiguous_interface(self):
        with tempfile.TemporaryDirectory() as x:
            root=Path(x); proc=root/"proc";sysfs=root/"sys";fs=SimpleNamespace(f_frsize=4096,f_blocks=500,f_bavail=400,f_files=1000,f_favail=999)
            entries={"stat":"cpu  10 0 0 90 0 0 0 0","meminfo":"MemTotal: 1024 kB\nMemAvailable: 256 kB\nSwapTotal: 0 kB\nSwapFree: 0 kB",
                     "pressure/memory":"some avg10=1.00 avg60=2.00 total=10","uptime":"100.0 0.0",
                     "diskstats":"8 1 sda1 0 0 2 0 0 0 7 0","net/dev":"ens3: 40 0 0 0 0 0 0 0 80 0 0 0 0 0 0 0",
                     "net/route":"Iface Destination Gateway Flags RefCnt Use Metric Mask\nens3 00000000 1 0003 0 0 0 00000000","sys/kernel/random/boot_id":BOOT}
            for p,s in entries.items():
                target=proc/p;target.parent.mkdir(parents=True,exist_ok=True);target.write_text(s)
            # NTFS cannot create Linux's sysfs "major:minor" component.
            original=Path.read_text
            def sysread(p,*args,**kwargs):
                return "DEVNAME=sda1\n" if p==sysfs/"dev/block/8:1/uevent" else original(p,*args,**kwargs)
            with patch.object(os,"major",return_value=8,create=True),patch.object(os,"minor",return_value=1,create=True),patch.object(Path,"read_text",sysread):
                def take(prior,offset):
                    return src.host_signals(root,NOW+offset,prior,mono=30+offset,proc=proc,sys=sysfs,statvfs=lambda _:fs)
                first,old=take({},0)
                self.assertNotIn("cpu_percent",first)
                self.assertEqual(first["swap_total_bytes"]["value"],0)
                self.assertEqual(first["ram_used_percent"]["value"],75)
                (proc/"stat").write_text("cpu  30 0 0 170 0 0 0 0")
                (proc/"diskstats").write_text("8 1 sda1 0 0 6 0 0 0 13 0")
                (proc/"net/dev").write_text("ens3: 50 0 0 0 0 0 0 0 100 0 0 0 0 0 0 0")
                second,old=take(old,2)
                for k,v in (("cpu_percent",20),("io_read_bps",1024),("net_tx_bps",10),("disk_available_bytes",4096*400)):
                    self.assertEqual(second[k]["value"],v,k)
                with (proc/"net/route").open("a") as f:f.write("\nens4 00000000 1 0003 0 0 0 00000000")
                (proc/"meminfo").write_text("MemTotal: 1024 kB")
                later,_=take(old,4)
                self.assertNotIn("net_rx_bps",later);self.assertNotIn("swap_total_bytes",later)

    def test_live_sqlite_reads_committed_wal_not_immutable_and_leaves_files_alone(self):
        with tempfile.TemporaryDirectory() as x:
            root=Path(x).resolve();p=root/"SQLite.db";newest="20261220220000_AddHero"
            with contextlib.closing(sqlite3.connect(p)) as w:
                self.assertEqual(w.execute("PRAGMA journal_mode=WAL").fetchone()[0],"wal")
                w.execute("PRAGMA wal_autocheckpoint=0")
                w.execute('CREATE TABLE "__EFMigrationsHistory" (MigrationId TEXT PRIMARY KEY)')
                w.execute("INSERT INTO __EFMigrationsHistory VALUES ('20261210110000_Initial')");w.commit()
                w.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
                w.execute("INSERT INTO __EFMigrationsHistory VALUES (?)",(newest,));w.commit()
                def fp():
                    return [hashlib.sha256((root/n).read_bytes()).digest() for n in ("SQLite.db","SQLite.db-wal")]
                before=fp();st=root.stat();db=p.stat()
                vol=SimpleNamespace(path=root,identity=dict(mount_device=st.st_dev,mount_inode=st.st_ino,db_device=db.st_dev,db_inode=db.st_ino))
                s=src.database_signals(vol,NOW)
                self.assertGreater(s["sqlite_wal_bytes"]["value"],0)
                self.assertEqual(s["db_connectivity"]["value"],"ok")
                self.assertEqual((s["ef_applied_count"]["value"],s["ef_applied_head"]["value"]),(2,newest))
                self.assertEqual(s["ef_lock"]["value"],"absent")
                self.assertEqual(before,fp())
                w.execute("CREATE TABLE __EFMigrationsLock (Id INTEGER PRIMARY KEY)");w.execute("INSERT INTO __EFMigrationsLock VALUES (1)");w.commit()
                self.assertEqual(src.database_signals(vol,NOW)["ef_lock"]["value"],"present_owner_unknown")
                self.assertEqual(w.execute("SELECT COUNT(*) FROM __EFMigrationsHistory").fetchone()[0],2)
                vol.identity["db_inode"]+=1
                with self.assertRaises(Blocked):src.database_signals(vol,NOW)
            self.assertFalse((root/"SQLite.db-wal").exists())

    def test_corrupt_database_not_ok_and_absent_wal_reported_only_after_identity(self):
        with tempfile.TemporaryDirectory() as x:
            root=Path(x).resolve();p=root/"SQLite.db";p.write_bytes(b"corrupt")
            st=root.stat();db=p.stat();v=SimpleNamespace(path=root,identity=dict(mount_device=st.st_dev,mount_inode=st.st_ino,db_device=db.st_dev,db_inode=db.st_ino))
            s=src.database_signals(v,NOW)
            self.assertNotIn("db_connectivity",s);self.assertNotIn("ef_applied_head",s);self.assertEqual(s["sqlite_wal_bytes"]["value"],0)

    def test_bounded_manifest_metadata_not_restore_or_remote_evidence(self):
        with tempfile.TemporaryDirectory() as x:
            r=Rig(x);work=r.base/"work";key="gf-"+CID;d=work/"installed-vault"/key
            d.mkdir(mode=0o700,parents=True);work.chmod(0o700)
            release="a"*40;image="sha256:"+"b"*64
            manifest={"kind":"BackupManifest","backup_id":key,"captured_at":src.utc(NOW-180),"compatibility":{"release":release,"image_digest":image}}
            atomic_json(d/"manifest.json",manifest)
            pin=hashlib.sha256((d/"manifest.json").read_bytes()).hexdigest()
            idx={"format":1,"host_id":r.conf["host_id"],"instance":r.conf["instance"],"copies":{key:pin},
                 "sources":{key:{"host_id":r.conf["host_id"],"instance":r.conf["instance"],"release":release,"image_digest":image}}}
            atomic_json(work/"installed-backups.json",idx)
            s=src.backups(r.base,r.conf,NOW);self.assertEqual(s["backup_age_s"]["value"],180)
            self.assertNotIn("restore_age_s",s)
            idx["sources"][key]=None;atomic_json(work/"installed-backups.json",idx)
            self.assertNotIn("backup_age_s",src.backups(r.base,r.conf,NOW))
            self.assertEqual(src.backups(r.base,{**r.conf,"instance":"z"*32},NOW),{})

    def test_container_usage_rates_require_two_monotonic_samples_from_same_lifecycle(self):
        conf={};prior={};boot=BOOT;tm=20_000_000_000
        def row(t,cpu,started,mem):
            return {"app":{"state":"running","healthy":True,"container_id":"a"*64,"started_at":started},
                    "observed_monotonic_ns":t,"proxy_healthy":False,"container_usage":{"cpu_usec":cpu,"memory_bytes":mem}}
        for i,(micros,started,expected) in enumerate(((1_000_000,"first",None),(3_000_000,"first",50.0),
                                                      (1_500_000,"second",None),(1,"second",None))):
            tick=tm+i*4_000_000_000
            with patch.object(mon,"observation",return_value=row(tick,micros,started,8192)),patch.object(mon.time,"monotonic_ns",return_value=tick):
                actual=mon.app_signals(conf,boot,NOW+i*4,prior)
                self.assertEqual(actual["app_memory_bytes"]["value"],8192)
                self.assertEqual(actual.get("app_cpu_one_core_percent",{}).get("value"),expected)

    def test_nginx_does_not_turn_missing_accounting_or_restart_into_zero(self):
        prior={}
        for i,(ident,cpu,mem,exp) in enumerate(((CID,1000000000,500,None),(CID,21000000000,400,200.0),
                ("c"*32,0,"[not set]",None),("c"*32,2**64-1,"[not set]",None))):
            fields=f"LoadState=loaded\nActiveState=active\nInvocationID={ident}\nCPUUsageNSec={cpu}\nMemoryCurrent={mem}\n"
            with patch.object(mon.subprocess,"run",return_value=SimpleNamespace(stdout=fields.encode())):
                result=mon.proxy_signals(NOW+i*10,20+i*10,prior)
                self.assertEqual(result.get("nginx_cpu_one_core_percent",{}).get("value"),exp)
                self.assertEqual(result.get("nginx_memory_bytes",{}).get("value"),mem if type(mem) is int else None)

    def test_root_guard_requires_completed_json_not_zero_exit_or_timer(self):
        path=Path(__file__).resolve().parents[3]/"deploy/bootstrap/roles/gfctl_installed/files/installed_host.py"
        spec=importlib.util.spec_from_file_location("enrolled_monitor_host_test",path);host=importlib.util.module_from_spec(spec);spec.loader.exec_module(host)
        record={"last_run_id":CID,"outcome":"completed","reloaded":False,"last_error":None}
        with patch.object(host,"doc",side_effect=FileNotFoundError),patch.object(host,"publish"),patch.object(host,"execute") as cmd,patch.object(host.time,"time",return_value=NOW),patch.object(host.time,"monotonic_ns",return_value=450_000_000_000):
            for r,qualifies in ((record,True),({**record,"outcome":"skipped"},False),({**record,"last_error":"error"},False),({},False)):
                cmd.return_value=SimpleNamespace(returncode=0,stdout=json.dumps({"__REALTIME_TIMESTAMP":str((int(NOW)-45)*1000000),"__MONOTONIC_TIMESTAMP":"405000000","_BOOT_ID":BOOT.replace("-",""),"MESSAGE":json.dumps(r)}).encode())
                ans=host.guard_completion(BOOT);self.assertEqual("completed_at" in ans,qualifies)
                self.assertIn("_SYSTEMD_UNIT=gf3-guard.service",cmd.call_args.args[0]);self.assertIn("_UID=0",cmd.call_args.args[0])
        with patch.object(host,"guest",return_value={}),patch.object(host,"sealed"),patch.object(host,"execute",return_value=SimpleNamespace(returncode=3)),patch.object(host,"dock") as docker:
            with self.assertRaisesRegex(host.Refused,"inactive"):host.main(["observe"])
            docker.assert_not_called()


@unittest.skipUnless(importlib.util.find_spec("textual"),"optional Textual widgets not installed")
class MonitorPilot(unittest.IsolatedAsyncioTestCase):
    async def test_real_dashboard_navigation_manual_refresh_reads_new_published_tick(self):
        from gfctl.tui.app import GFConsole
        with tempfile.TemporaryDirectory() as tmp:
            r=Rig(tmp);verbs=[]
            def call(verb):
                verbs.append(verb)
                if verb!="snapshot":raise AssertionError(verb)
                return r.view()
            a=InstalledConsoleAdapter(call);app=GFConsole(a,ticking=False)
            with r.sources(cpu=19.25):
                r.writer.tick()
            async with app.run_test(size=(80,24)) as pilot:
                for _ in range(50):
                    if a.snapshot:break
                    await pilot.pause(.05)
                self.assertEqual(a.snapshot["collector_tick"],1)
                await pilot.press("m");await pilot.pause(.1)
                self.assertEqual(app.page,"monitor")
                self.assertTrue(app.view.subtitle.startswith("Shared measurements / "))
                self.assertTrue(any(row.key=="cpu_percent" and "19.25" in row.value for row in app.view.rows))
                with r.sources(cpu=41.5):
                    r.writer.next.clear();r.writer.tick()
                await pilot.press("r")
                for _ in range(50):
                    if a.snapshot.get("collector_tick")==2 and not app._service_busy:break
                    await pilot.pause(.05)
                self.assertTrue(any(row.key=="cpu_percent" and "41.5" in row.value for row in app.view.rows))
                from textual.widgets import OptionList, Input
                app.activate("settings");await pilot.pause(.05)
                self.assertEqual(app.interval,2)
                table=app.query_one("#data",OptionList)
                table.highlighted=next(i for i,row in enumerate(app.view.rows) if row.key=="interval")
                for expect in (5,10,2):
                    await pilot.press("enter")
                    self.assertEqual(app.interval,expect)
                    self.assertEqual(next(row.value for row in app.view.rows if row.key=="interval"),f"{expect} s")
                await pilot.press("r");await pilot.pause(.1)
                self.assertTrue(all(v=="snapshot" for v in verbs))
                # Typing m in a text box must not navigate away or lose an in-progress review.
                field=app.query_one("#search",Input);field.display=True;field.focus()
                await pilot.press("m");self.assertEqual(field.value,"m")
                self.assertEqual(app.page,"settings")
