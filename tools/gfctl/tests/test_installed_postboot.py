"""Current-boot boundary tests. No production, Docker, real launch, or customer data."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from gfctl import PROTOCOL, cli
from gfctl.adapters import channel, installed_monitor as mon, postboot_sources as src
from gfctl.adapters.app_backup_metadata import automatic_backup_signals
from gfctl.core import guard_telemetry as g
from gfctl.core.lab import Blocked,atomic_json
from gfctl.core.service_jobs import DurableService
from gfctl.monitor_signals import sample,snapshot,utc
from gfctl.postboot import postboot_report,guard_report
from gfctl.tui.installed import InstalledConsoleAdapter

ROOT=Path(__file__).resolve().parents[3]
BOOT="dec21c01-0123-4abc-8123-aaaaaaaaaaaa"
CONF={"host_id":"lab-a","run_id":"a"*32,"instance":"b"*32,"machine_id":"c"*32}
M=1_000_000
T={"LoadState":"loaded","ActiveState":"active","SubState":"waiting"}
IDLE={"LoadState":"loaded","ActiveState":"inactive","SubState":"dead","Result":"success"}
SCHED=(10*M,310*M,0,60*M,True)
def tick(x,**kw):
    d=dict(timer=T,service=IDLE,now_us=x*M,schedule=SCHED,execution=(0,0))
    return g.assess(**(d|kw))
def host():
    p=ROOT/"deploy/bootstrap/roles/gfctl_installed/files/installed_host.py"
    spec=importlib.util.spec_from_file_location("postboot_observer_test",p)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


class GuardState(unittest.TestCase):
    def test_initial_pending_requires_genuine_deadline(self):
        for now,outcome in ((10,"first_scheduled"),(309,"first_scheduled"),(310,"first_dispatch"),(360,"first_dispatch"),(376,"missed")):
            with self.subTest(now=now):self.assertEqual(tick(now),outcome)
        for sched,now,outcome in (((10*M,0,0,60*M,True),50,"unverified"),((10*M,0,0,60*M,True),380,"missed"),
          ((10*M,7920*M,0,60*M,True),300,"unverified"),((10*M,7920*M,0,60*M,True),400,"missed"),
          ((10*M,310*M,0,60*M,False),250,"unverified")):
            self.assertEqual(tick(now,schedule=sched),outcome)
        self.assertEqual(tick(25,schedule=None),"unverified")
        self.assertEqual(tick(25,execution=None),"unverified")
        self.assertEqual(tick(25,timer=T|{"ActiveState":"inactive"}),"not_scheduled")
        self.assertEqual(tick(25,timer=T|{"LoadState":"not-found"}),"not_installed")
        self.assertEqual(tick(25,service=IDLE|{"Result":"exit-code"}),"failed")
        self.assertEqual(tick(25,service=IDLE|{"ActiveState":"failed"}),"failed")
        self.assertEqual(tick(25,timer=T|{"ActiveState":"failed"}),"failed")

    def test_real_completion_or_running_never_silent_success(self):
        start,exit_=310*M,315*M
        done={"monotonic_usec":313*M,"outcome":"completed"}
        due=(10*M,615*M,start,60*M,True); exec_=(start,exit_)
        self.assertEqual(tick(316,last=done,latest=done,schedule=due,execution=exec_),"completed")
        self.assertEqual(tick(619,last=done,schedule=due,execution=exec_),"completed")
        self.assertEqual(tick(621,last=done,latest=done,schedule=due,execution=exec_),"completed")
        self.assertEqual(tick(681,last=done,latest=done,schedule=due,execution=exec_),"missed")
        self.assertEqual(tick(316,latest=done,schedule=due,execution=exec_),"unverified")
        self.assertEqual(tick(316,service=IDLE|{"ActiveState":"activating"},schedule=(10*M,0,start,60*M,True),execution=(start,0)),"running")
        self.assertEqual(tick(680,service=IDLE|{"ActiveState":"activating"},schedule=(10*M,0,start,60*M,True),execution=(start,0)),"missed")
        later=(10*M,918*M,615*M,60*M,True)
        self.assertEqual(tick(620,last=done,schedule=later,execution=(615*M,618*M)),"unverified")
        self.assertEqual(tick(920,last=done,schedule=later,execution=(615*M,618*M)),"unverified")
        self.assertEqual(tick(924,last=done,schedule=later,execution=(615*M,618*M)),"unverified")
        self.assertEqual(tick(984,last=done,schedule=later,execution=(615*M,618*M)),"missed")
        skip={"monotonic_usec":617*M,"outcome":"skipped"}
        self.assertEqual(tick(620,last=done,latest=skip,schedule=later,execution=(615*M,618*M)),"skipped")
        self.assertEqual(tick(620,last=done,schedule=later,execution=(0,0),service=IDLE|{"Result":"exec-condition"}),"skipped")


class SourceTests(unittest.TestCase):
    def test_dbus_raw_offsets_exact_typed_read_only_fixed_targets(self):
        responses=[["t 10000000"],['t 310000000','t 0','t 60000000','t 0','b false','t 0',
                'a(stt) 2 "OnUnitInactiveUSec" 300000000 18446744073709551615 "OnActiveUSec" 300000000 310000000',
                's "gf3-guard.service"']]
        with patch.object(src,"props",side_effect=responses):
            self.assertEqual(src.guard_schedule(),SCHED)
        changed=list(responses[1]);changed[3]="t 2000000"
        with patch.object(src,"props",side_effect=[responses[0],changed]):
            self.assertIs(src.guard_schedule()[-1],False)
        changed[4]="b true"
        with patch.object(src,"props",side_effect=[responses[0],changed]),self.assertRaises(Blocked):
            src.guard_schedule()
        with patch.object(src,"run",return_value="t 0\n") as runner:
            src.props(src.G_TIMER,"Timer",("LastTriggerUSecMonotonic",))
            args=runner.call_args.args[0]
            self.assertIn("get-property",args);self.assertIn("--auto-start=no",args)
            self.assertIn("/org/freedesktop/systemd1/unit/gf3_2dguard_2etimer",args)
        with patch.object(src,"run") as runner,self.assertRaises(Blocked):
            src.props("prod-app.service","Timer",("LastTriggerUSecMonotonic",))
        runner.assert_not_called()

    def test_global_zero_exact_and_bounded_fixed_failed_inventory(self):
        self.assertEqual(src.failed_units(""),(0,[]))
        self.assertEqual(src.failed_units("cloud-init-hotplugd.service loaded failed failed not exported\n"),
                         (1,["cloud-init-hotplugd.service"]))
        for bad in ("unsure\n","nope loaded not-failed dead\n","SECRET@INFO\x00.service loaded failed failed\n"):
            with self.assertRaises(Blocked):src.failed_units(bad)
        raw="Id=gf3-guard.timer\nLoadState=loaded\nActiveState=active\n\nId=gf3-guard.service\nResult=success\n"
        self.assertEqual(len(src.unit_fields(raw)),2)
        with self.assertRaises(Blocked):src.unit_fields(raw+"Id=nginx-foreign.service\nLoadState=loaded\n")
        with patch.object(src,"run",side_effect=["degraded\n","example.service loaded failed failed\n"]) as cmd:
            out=src.state_signals(1_800_000_000)
        self.assertEqual(out["systemd_failed_count"]["value"],1)
        self.assertEqual(out["systemd_state"]["value"],"degraded")
        self.assertEqual([x.args[0][-1] for x in cmd.call_args_list],["is-system-running","--state=failed"])

    def test_kernel_only_installed_and_reboot_marker_absence_is_verified(self):
        text=("ii \tlinux-image-7.0.0-48-generic\nhi \tlinux-image-7.0.0-22-generic\n"
              "ii \tlinux-image-generic\nrc \tlinux-image-7.0.0-21-generic\niU \tlinux-image-7.0.0-50-generic\n")
        with patch.object(src,"run",return_value=text) as cmd:
            s=src.kernel_signals(1_800_000_000)
        self.assertEqual(s["kernel_installed"]["value"],["7.0.0-22-generic","7.0.0-48-generic"])
        self.assertIn("linux-image-*",cmd.call_args.args[0])
        self.assertEqual(s["kernel_installed_count"]["value"],2)
        with patch.object(src,"run",side_effect=PermissionError()):
            self.assertNotIn("kernel_installed",src.kernel_signals(1_800_000_000))
        base=SimpleNamespace(st_mode=0o40755,st_uid=0)
        marker=SimpleNamespace(st_mode=0o100644,st_uid=0,st_nlink=1)
        with patch.object(Path,"lstat",side_effect=[base,FileNotFoundError()]):
            self.assertEqual(src.reboot_signals(1_800_000_000)["reboot_required"]["value"],"not_requested")
        with patch.object(Path,"lstat",side_effect=[base,marker]):
            self.assertEqual(src.reboot_signals(1_800_000_000)["reboot_required"]["value"],"required")
        for seq in ([SimpleNamespace(st_mode=0o40777,st_uid=0)], [base,PermissionError()], [base,SimpleNamespace(st_mode=0o120777,st_uid=0,st_nlink=1)]):
            with patch.object(Path,"lstat",side_effect=seq):
                self.assertEqual(src.reboot_signals(1_800_000_000),{})

    def test_privileged_journal_current_boot_sanitized_and_qualified(self):
        h=host();now=1_800_000_000; ns=600_000_000_000;secret="192.0.2.99 secret private URL"
        counts={k:i for i,k in enumerate(g.TOTALS)}
        feed={"active":25,"age_seconds":5,"stale":False,"last_error":"feed refresh failed (example "+secret+")"}
        completed={"outcome":"completed","last_run_id":"d"*32,"reloaded":False,"last_error":None,**counts,
                   "sources":{g.FEEDS[0]:feed,secret:feed},"raw":secret}
        def log(stamp, data, boot=BOOT):
            line={"__REALTIME_TIMESTAMP":str((now-60+stamp)*10**6),"__MONOTONIC_TIMESTAMP":str((520+stamp)*M),
                  "_BOOT_ID":boot.replace("-",""),"MESSAGE":data}
            return json.dumps(line).encode()
        raw=b"\n".join([log(18,"GF3 guard: Nginx command failed "+secret),
              log(17,json.dumps({"status":"another guard run holds the lock"})),
              log(16,json.dumps(completed)),log(15,json.dumps(completed)),
              log(14,json.dumps(completed|{"last_run_id":"b"*32}),boot="other"),log(13,"{}")])
        with (patch.object(h,"doc",side_effect=FileNotFoundError),patch.object(h,"publish") as pub,patch.object(h,"execute",
             return_value=SimpleNamespace(returncode=0,stdout=raw)) as journal,patch.object(h.time,"time",return_value=now),patch.object(h.time,"monotonic_ns",return_value=ns)):
            d=h.guard_completion(BOOT,CONF)
        self.assertEqual([v["outcome"] for v in d["history"]],["failed","skipped","completed"])
        self.assertEqual(d["summary"]["totals"],counts)
        self.assertEqual(d["summary"]["feeds"][g.FEEDS[0]]["error"],"feed-refresh-failed")
        self.assertNotIn(secret,json.dumps(d));self.assertNotIn(completed["last_run_id"],json.dumps(d))
        self.assertEqual(pub.call_args.args[1],d)
        a=journal.call_args.args[0]
        self.assertTrue({"--boot","_SYSTEMD_UNIT=gf3-guard.service","_UID=0","_TRANSPORT=stdout"}<=set(a))
        with patch.object(src,"trusted_file",return_value=json.dumps(d).encode()):
            details,last,latest=src.runtime_guard(CONF,BOOT,now,ns/1e9)
            self.assertEqual(last["outcome"],"completed");self.assertEqual(latest["outcome"],"failed")
            self.assertTrue(g.wire_details(details))
            with self.assertRaises(Blocked):src.runtime_guard(CONF,BOOT,now+25,ns/1e9+25)
            with self.assertRaises(Blocked):src.runtime_guard(CONF,"another-boot",now,ns/1e9)
            with self.assertRaises(Blocked):src.runtime_guard(CONF|{"run_id":"other"},BOOT,now,ns/1e9)

    def test_periodic_observer_records_guard_without_touching_stopped_docker_socket(self):
        h=host()
        with (patch.object(h,"guest",return_value=CONF),patch.object(h,"guard_completion") as journal,
                patch.object(h.Path,"read_text",return_value=BOOT),patch.object(h,"execute",return_value=SimpleNamespace(returncode=3)) as cmd,
                patch.object(h,"dock") as docker,patch.object(h,"active_manifest") as manifest):
            self.assertEqual(h.main(["observe-periodic"]),{"status":"docker-inactive","runtime_observed":False})
        journal.assert_called_once_with(BOOT,CONF)
        manifest.assert_not_called();docker.assert_not_called()
        self.assertEqual(cmd.call_args.args[0],["/usr/bin/systemctl","is-active","--quiet","docker.service"])

    def test_https_transport_separate_from_health_and_no_db_inference(self):
        h=host()
        from unittest.mock import MagicMock
        conn=MagicMock();res=conn.getresponse.return_value;res.status=503
        res.getheader.return_value="application/json";res.read.return_value=b'{"status":"unavailable","canConnect":false}'
        with patch.object(h.ssl,"create_default_context"),patch.object(h.http.client,"HTTPSConnection",return_value=conn) as new:
            self.assertEqual(h.health_evidence(True),{"healthy":False,"database":False,"reachable":True})
            self.assertEqual(new.call_args.args[:2],("127.0.0.1",18443))
            res.read.return_value=b'{"status":"ok","canConnect":true}'
            self.assertIsNone(h.health_evidence(True)["database"])
            conn.getresponse.side_effect=TimeoutError()
            self.assertEqual(h.health_evidence(True),{"healthy":False,"database":None,"reachable":False})


@unittest.skipUnless(os.name=="posix","real dirfd/no-follow POSIX inventory only")
class BackupMetadata(unittest.TestCase):
    def test_actual_committed_backup_without_opening_payload_and_reject_links(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);d=root/"backups";d.mkdir(0o700)
            name="SQLite-auto-20261221-130752590-"+"1"*32
            bundle=d/name;bundle.mkdir(0o700);gifs=bundle/"communication-gifs";gifs.mkdir(0o700)
            db=bundle/"SQLite.db";db.write_bytes(b"synthetic-database-layout" * 7)
            k="a"*32+".gif";(gifs/k).write_bytes(b"synthetic GIF")
            m=bundle/"backup-manifest.json";now=1_800_000_000
            manifest={"version":1,"mode":"referenced","createdAtUtc":utc(now-30),
                      "database":{"name":"SQLite.db","size":db.stat().st_size,"sha256":"a"*64},
                      "media":[{"name":k,"size":len(b"synthetic GIF"),"sha256":"b"*64}]}
            m.write_text(json.dumps(manifest))
            v=SimpleNamespace(path=root,identity={"mount_device":root.stat().st_dev,"mount_inode":root.stat().st_ino})
            reads=[];opens=os.open
            def safe(path,*a,**kw):
                reads.append(str(path));return opens(path,*a,**kw)
            with patch("gfctl.adapters.app_backup_metadata.os.open",side_effect=safe):
                found=automatic_backup_signals(v,now)
            self.assertEqual(found["auto_backup_age_s"]["value"],30)
            self.assertEqual(found["auto_backup_count"]["value"],1)
            self.assertNotIn("SQLite.db",reads);self.assertNotIn(k,reads)
            self.assertNotIn("restore_age_s",found)
            (gifs/k).unlink();(gifs/k).symlink_to(db)
            self.assertEqual(automatic_backup_signals(v,now)["auto_backup_inventory"]["value"],"partial")
            self.assertNotIn("auto_backup_age_s",automatic_backup_signals(v,now))
            link=root/"elsewhere";link.symlink_to(d,target_is_directory=True)
            with self.assertRaises(OSError):automatic_backup_signals(SimpleNamespace(path=link,identity=v.identity),now)


def synthetic_snapshot(now, **overrides):
    pending={"guard_cycle":"first_scheduled","guard_timer_state":"active","guard_timer_boot":"enabled","guard_service_state":"inactive",
             "guard_next_at":utc(now+240),"guard_due_by":utc(now+305),"guard_details":{"journal":"unavailable","runs":[],"scan":None,"systemd_result":"success"},
             "kernel_active":"7.0.0-48-generic","kernel_installed_count":2,"kernel_installed":["7.0.0-22-generic","7.0.0-48-generic"],
             "reboot_required":"not_requested","systemd_state":"running","systemd_failed_count":0,"systemd_failed_units":[],
             "docker_state":"active","docker_boot":"enabled","containerd_state":"active","nginx_unit_state":"active",
             "gf3_unit_boot":"enabled","app_state":"running","app_restart_policy":"unless-stopped","private_health":"ok",
             "https_reachable":"ok","proxy_health":"ok","gf3_db_health":"ok","db_connectivity":"ok","containers_running":1,
             "auto_backup_inventory":"present","auto_backup_count":1,"auto_backup_age_s":100,"cpu_percent":1,"ram_available_bytes":2,
             "swap_total_bytes":0,"disk_available_bytes":1,"disk_free_percent":100}
    return snapshot("lab-a",{k:src.reading(v,now) for k,v in (pending|overrides).items()},now)|{"collector_state":"live"}


class ReportTests(unittest.TestCase):
    def test_guard_pending_and_unknown_without_gold_fallback(self):
        n=time.time();a=synthetic_snapshot(n);p=postboot_report(a,now=n)
        self.assertEqual(p["state"],"pending");self.assertEqual(p["guard"]["cycle"],"first_scheduled")
        self.assertEqual(p["failures"],[]);self.assertIsNone(p["guard"]["guard_last_completed_at"]["value"])
        self.assertEqual(p["signals"]["systemd_failed_units"]["value"],[])
        self.assertEqual(p["signals"]["swap_total_bytes"]["value"],0)
        boundary=synthetic_snapshot(n,guard_next_at=utc(n),guard_due_by=utc(n+65))
        self.assertEqual(guard_report(boundary,now=n)["cycle"],"first_dispatch")
        self.assertEqual(guard_report(boundary,now=n+7)["cycle"],"first_dispatch")
        closed=synthetic_snapshot(n,guard_next_at=utc(n-60),guard_due_by=utc(n+5))
        self.assertEqual(guard_report(closed,now=n+9)["cycle"],"unverified")
        self.assertEqual(guard_report(synthetic_snapshot(n,guard_next_at=None),now=n)["cycle"],"unverified")
        self.assertEqual(postboot_report(a|{"collector_state":"stale"},now=n)["state"],"unknown")
        self.assertEqual(postboot_report(a|{"collector_state":None},now=n)["state"],"unknown")
        self.assertEqual(postboot_report(synthetic_snapshot(n,guard_cycle="missed"),now=n)["state"],"failed")
        self.assertEqual(postboot_report(synthetic_snapshot(n,systemd_failed_count=1),now=n)["state"],"failed")
        self.assertEqual(postboot_report(synthetic_snapshot(n,reboot_required="required"),now=n)["state"],"attention")
        self.assertEqual(postboot_report(synthetic_snapshot(n,app_restart_policy="no",gf3_unit_boot="disabled",app_state="stopped",
                 private_health="fail",proxy_health="fail",https_reachable="fail"),now=n)["state"],"attention")

    def test_sources_age_out_and_wire_refuses_raw_error_or_nonapproved_label(self):
        n=time.time();when=utc(n-12);feed={"age_at_scan_s":g.FEED_TTL-10,"active_at_scan":25,"state_at_scan":"fresh","error":None}
        details={"journal":"available","systemd_result":"success",
            "scan":{"at":when,"reloaded":False,"totals":dict.fromkeys(g.TOTALS,4),"feeds":dict.fromkeys(g.FEEDS,feed)},
            "runs":[{"at":when,"outcome":"completed","error":None,"reloaded":False}]}
        s=synthetic_snapshot(n,guard_details=details,guard_cycle="completed");v=guard_report(s,now=n)
        self.assertEqual(v["state"],"attention");self.assertEqual(v["sources"][g.FEEDS[0]]["state"],"stale")
        self.assertEqual(v["last_scan"]["totals"]["blocked"],4)
        self.assertEqual(v["history"][0]["outcome"],"completed")
        secret={"at":when,"outcome":"failed","error":"private 192.0.2.1","reloaded":None}
        bad=src.reading(details|{"runs":[secret]},n)
        self.assertIsNone(sample("guard_details",bad,n)["value"])
        self.assertNotIn("192.0.2.1",json.dumps(sample("guard_details",bad,n)))
        self.assertEqual(guard_report(s|{"collector_state":"stale"},now=n)["history"],[])

    def test_cli_uses_one_snapshot_no_mutation_and_obeys_view_role(self):
        snap=synthetic_snapshot(time.time());calls=[]
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);engine=DurableService(root,factory=None,identity=None,boot_id=BOOT,
                authorize=lambda u,role: u==701 and role=="view",snapshot=lambda:snap)
            try:
                def request(verb,payload=None):
                    calls.append(verb)
                    v=channel.dispatch(engine,{"protocol":PROTOCOL,"verb":verb,"payload":payload or {}},701,{701,702})
                    return {"code":0,"value":v}
                with patch.object(channel,"request",side_effect=request),patch.object(mon,"system_signals",side_effect=AssertionError()):
                    for command,kind in (("postboot","PostbootReport"),("guard","GuardReport")):
                        buf=io.StringIO()
                        with contextlib.redirect_stdout(buf):
                            self.assertEqual(cli.main(["--service",command,"--json"]),0)
                        self.assertEqual(json.loads(buf.getvalue())["kind"],kind)
                self.assertEqual(calls,["snapshot","snapshot"]);self.assertEqual(list(root.iterdir()),[])
                with self.assertRaises(Blocked):channel.dispatch(engine,{"protocol":PROTOCOL,"verb":"snapshot","payload":{}},702,{701,702})
                with self.assertRaises(Blocked):channel.dispatch(engine,{"protocol":PROTOCOL,"verb":"plan","payload":{"action":"app-restart"}},701,{701})
            finally:engine.close()

    def test_cache_pairs_new_boot_and_keeps_framing_bounded(self):
        n=time.time();m=time.monotonic();snap=synthetic_snapshot(n);ctx=CONF
        with tempfile.TemporaryDirectory() as tmp:
            cache=Path(tmp)/"cache.json"
            atomic_json(cache,{"format":1,"boot":BOOT,"binding":ctx,"tick":3,"mono_ns":int(m*1e9),
                "observed_at":utc(n),"signals":snap["signals"]})
            before=cache.read_bytes()
            p=mon.cached_snapshot(ctx,BOOT,cache=cache,now=n,mono=m)
            self.assertEqual(postboot_report(p,now=n)["state"],"pending")
            bad=mon.cached_snapshot(ctx,"other",cache=cache,now=n,mono=m)
            self.assertEqual(postboot_report(bad,now=n)["state"],"unknown")
            self.assertEqual(cache.read_bytes(),before)
            class Socket:
                def sendall(_,data):
                    self.assertLess(len(data),channel.MAX)
            channel.send_frame(Socket(),{"code":0,"value":p})


@unittest.skipUnless(importlib.util.find_spec("textual"),"optional Textual")
class LiveTUI(unittest.IsolatedAsyncioTestCase):
    async def test_real_keys_dashboard_reports_and_live_failure_transition(self):
        from gfctl.tui.app import GFConsole
        n=time.time();obs=[synthetic_snapshot(n)];reads=[]
        def one(verb):
            reads.append(verb)
            self.assertEqual(verb,"snapshot")
            return obs[0]
        a=InstalledConsoleAdapter(one);app=GFConsole(a,ticking=False)
        async with app.run_test(size=(104,34)) as pilot:
            for _ in range(50):
                if a.snapshot:break
                await pilot.pause(.05)
            self.assertTrue(any("First run scheduled" in r.value for r in app.view.rows))
            await pilot.press("b");await pilot.pause(.05)
            self.assertEqual(app.page,"postboot")
            self.assertTrue(any(r.key=="kernel_active" and "7.0.0-48" in r.value for r in app.view.rows))
            await pilot.press("g");await pilot.pause(.05)
            self.assertEqual(app.page,"guard")
            self.assertTrue(any(r.key=="guard-summary" and "First run scheduled" in r.value for r in app.view.rows))
            obs[0]=synthetic_snapshot(n,guard_cycle="failed")
            await pilot.press("r")
            for _ in range(50):
                if any(r.key=="guard-summary" and "Guard failed" in r.value for r in app.view.rows):break
                await pilot.pause(.05)
            self.assertTrue(any(r.key=="guard-summary" and "Guard failed" in r.value for r in app.view.rows))
            self.assertTrue(reads and all(v=="snapshot" for v in reads))
