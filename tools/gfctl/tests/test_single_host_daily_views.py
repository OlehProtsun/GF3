"""SSH compositor, post-boot checks and filtered history; no broader read or write grant."""
from unittest.mock import Mock, patch
from types import SimpleNamespace
import unittest

from gfctl.adapters import single_host_deploy as stock
from gfctl.contracts.production_observation import SCOPE
from gfctl.monitor_signals import utc
from gfctl.tui import single_host as reader
from gfctl.tui.review import visible
from gfctl.tui.single_host_deploy import ManagedConsole, MonitorGuide

NOW=1_798_000_000
IDLE={"kind":stock.KIND,"owner":"v2","active":None,"generation":1,"operation_state":"idle"}
def rec(v,now=NOW):
    return {"value":v,"observed_at":utc(now)}
def state():
    return {"kind":"ProductionObservation","environment":"production","scope":SCOPE,"host_id":"single-01",
            "state":"partial","mutation_authorized":False,"timestamp":utc(NOW),"signals":{}}
def events():
    d=state()
    values={"guard_details":{"journal":"available","systemd_result":"success","scan":None,
          "runs":[{"at":utc(NOW-1),"outcome":"completed","error":None,"reloaded":False},
                  {"at":utc(NOW-6),"outcome":"failed","error":"nginx-command","reloaded":None}]},
            "auto_backup_history":{"state":"present","retained_count":1,"rows":[
                {"created_at":utc(NOW-4),"db_bytes":25165824,"gif_count":3,"gif_bytes":96}]}}
    d["signals"]={k:rec(v) for k,v in values.items()}
    return d

class Reads(unittest.TestCase):
    def test_postboot_counts_kernels_ssh_socket_and_first_guard_before_due(self):
        d=state();signals=d["signals"]
        for k,v in {"kernel_active":"7.0.0-48-generic","kernel_installed_count":2,
                    "kernel_installed":["7.0.0-22-generic","7.0.0-48-generic"],
                    "systemd_failed_count":2,"systemd_failed_units":["cloud-init-hotplugd.service","private-ID.service"],
                    "ssh_socket_boot":"enabled","ssh_service_boot":"disabled","guard_cycle":"first_scheduled",
                    "guard_next_at":utc(NOW+240),"swap_total_bytes":0}.items():
            signals[k]=rec(v)
        frame=reader.display("Діагностика після reboot",d,now=NOW).plain
        for text in ("Активне ядро  7.0.0-48-generic","7.0.0-22-generic, 7.0.0-48-generic",
                     "cloud-init-hotplugd.service; інші служби: 1","Автозапуск SSH socket  enabled",
                     "Автозапуск SSH service  disabled","Перший запуск ще очікується (не помилка)",
                     "Swap усього  0.0 MiB","БД  Невідомо",utc(NOW+240)):
            self.assertIn(text,frame)
        self.assertNotIn("private-ID",frame)
        signals["systemd_failed_count"]=rec(0)
        self.assertIn("Неузгоджені дані",reader.display("Діагностика після reboot",d,now=NOW).plain)
        signals["guard_cycle"]=rec("first_scheduled",NOW-30)
        self.assertNotIn("Перший запуск ще очікується",reader.display("Діагностика після reboot",d,now=NOW).plain)
        signals["systemd_failed_units"]=rec([])
        self.assertIn("Служби у стані failed  Немає",reader.display("Діагностика після reboot",d,now=NOW).plain)

    def test_two_real_signal_types_sorted_without_implying_restore(self):
        d=events(); text=reader.display("Журнали",d,now=NOW).plain
        expected=["Guard · "+utc(NOW-1),"Backup v1 · "+utc(NOW-4),"Guard · "+utc(NOW-6)]
        self.assertEqual(sorted(expected,key=text.index),expected)
        for word in ("Завершено","Помилка команди Nginx","24.00 MiB БД · GIF: 3","не підтверджує"):
            self.assertIn(word,text)

    def test_unavailable_stale_untrusted_or_impossible_data_do_not_turn_into_logs(self):
        for kind,bad in (("future",utc(NOW+5)),("calendar","2026-99-99T99:99:99Z"),
                         ("raw","/home/raw-secret")):
            d=events()
            row=d["signals"]["guard_details"]["value"]["runs"][0]
            row["error" if kind=="raw" else "at"]=bad
            d["signals"]["auto_backup_history"]["observed_at"]=utc(NOW-60)
            d["signals"]["unbounded_raw_journal"]=rec("UNEXPECTED-RAW-SECRET")
            text=reader.display("Журнали",d,now=NOW).plain
            self.assertIn("Журнал Guard недоступний",text); self.assertIn("Історія копій v1 недоступна",text)
            self.assertNotIn("Guard · "+utc(NOW-6),text); self.assertNotIn("Backup v1 ·",text)
            self.assertNotIn(bad,text); self.assertNotIn("UNEXPECTED",text)
        for change in ({"environment":"lab"},{"timestamp":utc(NOW-30)},{"mutation_authorized":True}):
            d=events();d.update(change)
            self.assertIn(reader.WAIT,reader.display("Журнали",d,now=NOW).plain)

class Rendered(unittest.IsolatedAsyncioTestCase):
    async def test_real_cells_navigate_observer_and_do_not_retain_stale_history(self):
        for size in ((80,24),(120,36)):
            d=events();d["signals"]["kernel_active"]=rec("7.0.0-48-generic")
            with patch.object(reader,"time",SimpleNamespace(time=lambda:NOW)):
                app=reader.SingleHostConsole(first=d,read=lambda:None,tick=3600)
                async with app.run_test(size=size) as pilot:
                    self.assertIn("[6] Журнали",visible(app))
                    await pilot.press("5")
                    self.assertIn("Активне ядро  7.0.0-48-generic",visible(app))
                    await pilot.press("6")
                    self.assertIn("24.00 MiB БД · GIF: 3",visible(app))
                    await pilot.press("r")
                    for _ in range(50):
                        if reader.WAIT in visible(app): break
                        await pilot.pause(.02)
                    self.assertIn(reader.WAIT,visible(app))
                    self.assertNotIn("24.00 MiB",visible(app))

    async def test_operator_guide_only_even_during_an_unresolved_request(self):
        for size in ((80,24),(120,36)):
            admit=Mock(); app=ManagedConsole({**IDLE,"active":"a"*32},admit)
            with patch.object(stock,"status") as stock_state,patch.object(reader,"observe") as observer, \
                 patch.object(stock,"apply") as apply:
                async with app.run_test(size=size) as pilot:
                    self.assertIn("[M] Моніторинг",visible(app)); await pilot.press("m")
                    self.assertIsInstance(app.screen,MonitorGuide)
                    text=visible(app)
                    for x in ("/opt/gfctl-v2-live-tool/current/gfctl production dashboard",
                              "[5] Діагностика після reboot","[6] Журнали","не root"): self.assertIn(x,text)
                    await pilot.press("1","1","enter")
                    self.assertNotIsInstance(app.screen,MonitorGuide)
                    self.assertIn("Запит потребує перевірки",visible(app))
            observer.assert_not_called();stock_state.assert_not_called();apply.assert_not_called();admit.assert_not_called()
