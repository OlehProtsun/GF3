"""Stock-v1 metadata through the installed cache and real Textual UI, without a writer."""

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from textual.widgets import Static

from gfctl.adapters import app_backup_metadata as meta
from gfctl.adapters import single_host_observation as source
from gfctl.adapters.monitor_sources import reading
from gfctl.contracts.production_observation import SCOPE
from gfctl.core.lab import Blocked
from gfctl.monitor_signals import utc
from gfctl.tui import single_host as ui

NOW = 1_798_000_000
KEY = "4" * 32 + ".gif"
SIGNAL = "auto_backup_history"
MACHINE = "a" * 64
BOOT = "bbbbbbbb-1111-4111-8111-333333333333"
NS = 5 * 10**11


def entry(when=NOW-30, *, db_bytes=65536, gif_count=1, gif_bytes=42):
    return {"created_at": utc(when), "db_bytes": db_bytes, "gif_count": gif_count, "gif_bytes": gif_bytes}


def history(*rows, state="present", retained_count=None):
    if retained_count is None and state in ("present", "empty"):
        retained_count = len(rows)
    return {"state": state, "retained_count": retained_count, "rows": list(rows)}


def observation(signal=None, *, now=NOW):
    return {"kind":"ProductionObservation","environment":"production","scope":SCOPE,"host_id":"single-01",
            "state":"partial","mutation_authorized":False,"timestamp":utc(now),
            "signals":({SIGNAL:signal} if signal is not None else {})}


class Wire(unittest.TestCase):
    def checked(self, value, *, now=NOW):
        body = json.dumps({"kind":source.KIND,"machine":MACHINE,"boot":BOOT,"wall":NOW,"mono_ns":NS,
                           "signals":{SIGNAL:reading(value,NOW)}}).encode()
        return source.checked(body,now=now,mono_ns=NS+round((now-NOW)*1e9),machine=MACHINE,boot=BOOT)

    def test_same_boot_readback_accepts_complete_partial_and_empty(self):
        for value in (history(entry()),history(entry(),state="partial"),history(state="empty")):
            with self.subTest(value=value):
                self.assertEqual(self.checked(value)[SIGNAL]["value"],value)
        with self.assertRaises(Blocked):
            self.checked(history(entry()),now=NOW+21)

    def test_rejects_malformed_future_or_wrong_scope_rows_at_readback(self):
        valid = history(entry())
        malformed = (
            valid | {"secret":"/live/SQLite.db"},
            valid | {"retained_count":True},
            valid | {"retained_count":12},
            valid | {"retained_count":49},
            history(entry(),state="empty",retained_count=0),
            history(entry(),state="partial",retained_count=1),
            history(*(entry(NOW-i) for i in range(11))),
            history(entry(NOW-1800),entry(NOW-5)),
            history(entry(NOW+1)),
            history(entry()|{"created_at":"2026-02-31T12:00:00Z"}),
            history(entry()|{"db_bytes":True}),
            history(entry()|{"gif_count":0}),
            history(entry()|{"gif_bytes":(3<<20)+1}),
            history(entry()|{"path":"/live/SQLite.db"}),
        )
        for value in malformed:
            with self.subTest(value=value), self.assertRaises(Blocked):
                self.checked(value)
        # No history in a previous package's collector, and never an empty claim.
        self.assertIn("Історія копій недоступна",ui.display("Локальні копії",observation(),now=NOW).plain)

    def test_tui_does_not_conflate_current_metadata_with_verification(self):
        panel = "Локальні копії"
        value = history(entry(),state="partial")
        current = ui.display(panel,observation(reading(value,NOW)),now=NOW).plain
        self.assertIn("Неповна інвентаризація",current)
        self.assertIn(utc(NOW-30),current)
        self.assertIn("GIF 1",current)
        self.assertIn("Ручний Backup недоступний",current)
        self.assertIn("Цілісність і відновлення не перевірялись",current)
        self.assertIn("BX11 тут не перевіряється",current)
        stale = ui.display(panel,observation(reading(value,NOW-21)),now=NOW).plain
        self.assertIn("Історія копій недоступна",stale)
        self.assertNotIn(utc(NOW-30),stale)
        empty = ui.display(panel,observation(reading(history(state="empty"),NOW)),now=NOW).plain
        self.assertIn("Автоматичних копій немає",empty)
        future = ui.display(panel,observation(reading(history(entry(NOW+1)),NOW)),now=NOW).plain
        self.assertIn("Історія копій недоступна",future)

    def test_maximum_history_and_guard_fit_installed_root_cache(self):
        guard = {"journal":"available","systemd_result":"success",
                 "runs":[{"at":utc(NOW-i),"outcome":"skipped","error":"docker-unavailable","reloaded":None}
                         for i in range(16)],
                 "scan":{"at":utc(NOW-16),"reloaded":True,
                         "totals":{key:10**9 for key in ("blocked","allowed","auto","manual","events","malformed","auto_bans")},
                         "feeds":{key:{"age_at_scan_s":10**9,"active_at_scan":10**9,
                                       "state_at_scan":"unknown","error":"feed-refresh-failed"}
                                  for key in ("spamhaus-v4","spamhaus-v6","blocklist-strongips")}}}
        h=history(*(entry(NOW-i,db_bytes=2**53,gif_count=300,gif_bytes=300*(3<<20)) for i in range(10)),retained_count=48)
        signals={SIGNAL:reading(h,NOW),"guard_details":reading(guard,NOW)}
        values={"app_container_health":"healthy","nginx_container_state":"restarting","app_state":"running",
                "app_restart_policy":"unless-stopped","app_restart_count":999999999,"containers_running":2,
                "https_reachable":"ok","private_health":"ok","gf3_db_health":"ok","tls_remaining_days":365,
                "auto_backup_count":48,"auto_backup_age_s":2**53,"auto_backup_latest_at":utc(NOW),
                "auto_backup_inventory":"present","guard_last_completed_at":utc(NOW)}
        signals.update({key:reading(val,NOW) for key,val in values.items()})
        self.assertEqual(set(signals),set(source.FLAGS))
        raw=json.dumps({"kind":source.KIND,"machine":MACHINE,"boot":BOOT,"wall":NOW,"mono_ns":NS,"signals":signals},
                       sort_keys=True,separators=(",",":")).encode()
        self.assertLess(len(raw),source.MAX_CACHE)
        self.assertEqual(source.checked(raw,now=NOW,mono_ns=NS,machine=MACHINE,boot=BOOT),signals)

    def test_stopped_container_still_attests_its_snapshot_shelf_without_tls(self):
        a=("1"*64,"/"+source.APP,"exited","unless-stopped","0","none","bound")
        p=("2"*64,"/"+source.NGINX,"running","unless-stopped","0","none","")
        volume=SimpleNamespace(identity={"mount_device":2,"mount_inode":3})
        value=history(entry())
        with (patch.object(source,"inventory",return_value=(a,p)),
              patch.object(source,"tls_health") as tls,
              patch.object(source,"volume",return_value=volume),
              patch.object(source,"automatic_backup_signals",return_value={SIGNAL:reading(value,NOW)}),
              patch.object(source.time,"time",return_value=NOW)):
            out=source.capture()
        tls.assert_not_called()
        self.assertEqual(out["app_state"]["value"],"stopped")
        self.assertEqual(out[SIGNAL]["value"],value)
        self.assertNotIn("gf3_db_health",out)


@unittest.skipUnless(os.name=="posix", "actual dirfd/no-follow v1 shelf needs POSIX")
class Shelf(unittest.TestCase):
    def setUp(self):
        temp=self.enterContext(tempfile.TemporaryDirectory(prefix="gfctl-stock-backup-history-"))
        self.path=Path(temp).resolve()
        self.shelf=self.path/"backups"
        self.shelf.mkdir(mode=0o700)
        st=self.path.stat()
        self.volume=SimpleNamespace(path=self.path,identity={"mount_device":st.st_dev,"mount_inode":st.st_ino})

    def add(self, number, t, *, gifs=True, mode="referenced"):
        dest=self.shelf/("SQLite-auto-20261221-130752590-"+format(number,"032x"))
        dest.mkdir(mode=0o700)
        media=dest/"communication-gifs"
        media.mkdir(mode=0o700)
        db=dest/"SQLite.db"
        db.write_bytes(bytes([number])*max(100,number*100))
        data=b"GIF89a"+bytes([number])*36
        if gifs:
            (media/KEY).write_bytes(data)
        manifest={"version":1,"mode":mode,
                  "createdAtUtc":datetime.fromtimestamp(t,timezone.utc).isoformat(timespec="microseconds").replace("+00:00","7Z"),
                  "database":{"name":"SQLite.db","size":db.stat().st_size,"sha256":hashlib.sha256(db.read_bytes()).hexdigest()},
                  "media":[{"name":KEY,"size":len(data),"sha256":hashlib.sha256(data).hexdigest()}] if gifs else []}
        (dest/"backup-manifest.json").write_text(json.dumps(manifest),encoding="ascii")
        return dest

    def observe(self):
        return meta.automatic_backup_signals(self.volume,NOW)

    def test_latest_ten_real_directory_reads_no_payload_open_or_secrets_in_wire(self):
        for i in range(12,0,-1):
            self.add(i,NOW-(13-i)*3600-.123456,gifs=i!=12)
        (self.shelf/".SQLite-auto-pending-bundle.tmp").mkdir()
        (self.shelf/"old-restic-file.db").write_bytes(b"not a stock bundle")
        checked=[]; real=os.open
        def not_data(path,*args,**kwargs):
            checked.append(str(path))
            return real(path,*args,**kwargs)
        with patch.object(meta.os,"open",side_effect=not_data):
            got=self.observe()
        signal=got[SIGNAL]["value"]
        self.assertEqual(got["auto_backup_count"]["value"],12)
        self.assertEqual(len(signal["rows"]),10)
        self.assertEqual(signal["retained_count"],12)
        self.assertEqual([x["db_bytes"] for x in signal["rows"]],list(range(1200,200,-100)))
        self.assertEqual(signal["rows"][0],entry(NOW-3601,db_bytes=1200,gif_count=0,gif_bytes=0))
        self.assertEqual(signal["rows"][1]["gif_bytes"],42)
        self.assertNotIn("SQLite.db",checked)
        self.assertNotIn(KEY,checked)
        for private in (KEY,str(self.path),"manifest","SQLite-auto-"):
            self.assertNotIn(private,json.dumps(signal))

    def test_corrupt_link_partial_never_casts_count_or_age_as_complete(self):
        self.add(1,NOW-3600)
        broken=self.add(2,NOW-60)
        f=broken/"communication-gifs"/KEY
        f.unlink()
        f.symlink_to(broken/"SQLite.db")
        got=self.observe()
        self.assertEqual(got["auto_backup_inventory"]["value"],"partial")
        self.assertEqual(got[SIGNAL]["value"],history(entry(NOW-3600,db_bytes=100),state="partial"))
        self.assertNotIn("auto_backup_age_s",got)
        self.assertNotIn("auto_backup_count",got)
        self.assertNotIn("auto_backup_latest_at",got)

    def test_empty_missing_shelf_truncation_and_shelf_race_are_distinct(self):
        self.assertEqual(self.observe()[SIGNAL]["value"],history(state="empty"))
        self.shelf.rmdir()
        self.assertEqual(self.observe()[SIGNAL]["value"],history(state="empty"))
        self.shelf.mkdir()
        original=self.add(3,NOW-3600)
        # An application-side rotate/rename during the read cannot be "complete".
        inspect=meta.bundle
        def rotate(*args):
            result=inspect(*args)
            original.rename(self.path/"rotated")
            return result
        with patch.object(meta,"bundle",side_effect=rotate):
            self.assertEqual(self.observe()[SIGNAL]["value"],history(state="partial"))
        self.assertEqual(self.observe()[SIGNAL]["value"],history(state="empty"))
        for i in range(49):
            (self.shelf/(".staging-%s"%i)).mkdir()
        got=self.observe()
        self.assertEqual(got[SIGNAL]["value"],history(state="partial"))
        self.assertNotIn("auto_backup_count",got)

    def test_invalid_stock_member_or_future_manifest_is_not_reported_empty(self):
        self.add(2,NOW+3600)
        self.add(3,NOW-3600,mode="fenced-full")
        self.assertEqual(self.observe()[SIGNAL]["value"],history(state="partial"))
        self.assertNotIn("auto_backup_count",self.observe())


class Pilot(unittest.IsolatedAsyncioTestCase):
    async def test_keyboard_terminal_shows_actual_history_then_hides_on_expiry(self):
        now=time.time()
        row=entry(now-1800)
        doc=observation(reading(history(row),now),now=now)
        app=ui.SingleHostConsole(first=doc,read=lambda:None,tick=3600)
        async with app.run_test(size=(80,24)) as pilot:
            await pilot.press("4")
            body=app.query_one("#live-body",Static)
            self.assertIn(row["created_at"],body.content.plain)
            self.assertIn("Показано 1 із 1",body.content.plain)
            await pilot.press("r")
            await pilot.pause(.15)
            self.assertIn(ui.WAIT,body.content.plain)
            self.assertNotIn(row["created_at"],body.content.plain)


if __name__=="__main__":
    unittest.main()
