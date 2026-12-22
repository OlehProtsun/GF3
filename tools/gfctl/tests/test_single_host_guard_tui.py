"""Read-only Guard rendering of bounded typed facts, never raw system journal retrieval."""
from __future__ import annotations

import importlib.util
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from gfctl.contracts.production_observation import SCOPE
from gfctl.core import guard_telemetry as gd
from gfctl.monitor_signals import utc
HAS_TUI = importlib.util.find_spec("textual") is not None
if HAS_TUI:
    from gfctl.tui import single_host as view
    from textual.containers import VerticalScroll


NOW = 1_798_000_000
DETAILS = "guard_details"
GUARD = view.AREAS[2][0] if HAS_TUI else None
LATEST = utc(NOW-1)


def rec(value, when=NOW):
    return {"value":value,"observed_at":utc(when)}


def wire(runs, *, available=True, with_scan=True):
    scan = {"at":utc(NOW-10),"reloaded":False,
            "totals":{key:1937+i for i,key in enumerate(gd.TOTALS)},
            "feeds":{"spamhaus-v4":{"age_at_scan_s":211,"active_at_scan":73,
                                   "state_at_scan":"stale","error":"feed-refresh-failed"}}}
    return {"journal":"available" if available else "unavailable","runs":runs,
            "scan":scan if with_scan else None,"systemd_result":"success"}


def observation(details=None, *, measured=NOW, first=False):
    signals={"guard_cycle":rec("first_scheduled" if first else "completed"),
             "guard_next_at":rec(utc(NOW+77))}
    if details is not None:
        signals[DETAILS]=rec(details,measured)
    return {"schema_version":2,"kind":"ProductionObservation","environment":"production","scope":SCOPE,
            "state":"partial","mutation_authorized":False,"host_id":"gf3-fixture-one",
            "timestamp":utc(NOW),"signals":signals}


def run(i, outcome="failed", error="feed-refresh-failed"):
    return {"at":utc(NOW-i),"outcome":outcome,"error":error,"reloaded":False if outcome=="completed" else None}


@unittest.skipUnless(HAS_TUI, "optional Textual UI required")
class Rendering(unittest.TestCase):
    def test_completed_and_error_history_use_static_safe_labels(self):
        value=wire([run(1,"completed",None),run(2,"skipped","lock-contended"),run(3,"failed","nginx-command")])
        self.assertTrue(gd.wire_details(value))
        text=view.display(GUARD,observation(value),now=NOW).plain
        for expected in (LATEST,"Завершено","правила без змін","Пропущено","Блокування зайняте",
                         "Помилка команди Nginx","Останнє успішне сканування","Заблоковано  1937",
                         "spamhaus-v4","застаріле","мереж: 73","вік: 3 хв","Не оновлено список"):
            self.assertIn(expected,text)
        self.assertEqual(set(view.GUARD_ERROR_LABELS),set(gd.ERRORS))

    def test_unavailable_stale_and_rejected_receipts_never_claim_empty_or_raw_errors(self):
        for result in (observation(),observation(wire([],available=False,with_scan=False)),
                       observation(wire([run(1)]),measured=NOW-30),
                       observation(wire([run(1,error="/root/token-FIXTURE-DO-NOT-RENDER")]))):
            with self.subTest(result=result):
                text=view.display(GUARD,result,now=NOW).plain
                self.assertIn("недоступна",text)
                self.assertNotIn("немає підтверджених запусків",text)
                self.assertNotIn("/root/token",text)
                self.assertNotIn("1937",text)

    def test_first_scheduled_distinguishes_empty_filtered_history_from_success(self):
        value=wire([],with_scan=False)
        text=view.display(GUARD,observation(value,first=True),now=NOW).plain
        for expected in ("first_scheduled",utc(NOW+77),"У доступній вибірці",
                         "успіх (не доказ сканування)"):
            self.assertIn(expected,text)
        self.assertNotIn("Останнє успішне сканування",text)
        self.assertNotIn("1937",text)

    def test_guard_does_not_render_over_bound_or_unknown_result_shapes(self):
        oversized=wire([run(i) for i in range(1,gd.MAX_RUNS+2)])
        text=view.display(GUARD,observation(oversized),now=NOW).plain
        self.assertIn("Історія запусків недоступна",text)
        self.assertNotIn(LATEST,text)


@unittest.skipUnless(HAS_TUI, "optional Textual UI required")
class Scroll(unittest.IsolatedAsyncioTestCase):
    async def test_real_textual_page_down_reaches_oldest_of_all_bounded_rows(self):
        data=observation(wire([run(i) for i in range(1,gd.MAX_RUNS+1)]))
        oldest=utc(NOW-gd.MAX_RUNS)
        for size in ((80,24),(120,36)):
            with self.subTest(size=size), patch.object(view,"time",SimpleNamespace(time=lambda:NOW)):
                app=view.SingleHostConsole(first=data,read=lambda:data,tick=1e6)
                async with app.run_test(size=size) as pilot:
                    await pilot.press("3")
                    await pilot.pause(.15)
                    before=app.export_screenshot(title="FIXTURE")
                    self.assertIn(LATEST,before)
                    scroll=app.query_one("#live-scroll",VerticalScroll)
                    self.assertGreater(scroll.max_scroll_y,0)
                    for _ in range(4):
                        await pilot.press("pagedown")
                        await pilot.pause(.12)
                    self.assertGreater(scroll.scroll_y,0)
                    self.assertIn(oldest,app.export_screenshot(title="FIXTURE"))
