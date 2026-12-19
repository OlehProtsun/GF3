import json
import sqlite3
import socket
import subprocess
import unittest
from unittest.mock import patch

from gfctl.tui.lab import LabAdapter
from gfctl.tui.model import DemoAdapter, PAGES, STATES, graph


class PresentationModel(unittest.TestCase):
    def test_pure_views_are_deterministic_and_do_not_create_plans_or_jobs(self):
        def run():
            d=DemoAdapter()
            initial=[d.page(k) for k in PAGES]
            self.assertIsNone(d.plan)
            self.assertEqual(d.jobs,[])
            return initial
        with patch("builtins.open",side_effect=AssertionError), patch.object(sqlite3,"connect",side_effect=AssertionError), \
             patch.object(socket.socket,"connect",side_effect=AssertionError), patch.object(subprocess,"Popen",side_effect=AssertionError):
            self.assertEqual(run(),run())

    def test_guarded_plans_are_single_use_and_match_case_environment_exact_target(self):
        d=DemoAdapter()
        self.assertIsNone(d.request_plan("arbitrary"))
        self.assertIsNone(d.request_plan("restart","incidental-host"))
        p=d.request_plan()
        for bad in (p.key, p.phrase.lower(), p.phrase+" ", "PROD "+p.target+" "+p.key):
            self.assertIsNone(d.apply(bad))
        job=d.apply(p.phrase)
        self.assertEqual(job.key,"J001")
        self.assertIsNone(d.apply(p.phrase))
        self.assertIsNone(d.request_plan())
        self.assertEqual(len(d.jobs),1)

    def test_stale_expired_disconnected_or_changed_plan_blocked(self):
        for state in STATES[1:]:
            with self.subTest(state=state):
                d=DemoAdapter()
                p=d.request_plan()
                d.state=state
                self.assertIsNone(d.apply(p.phrase))
                self.assertIsNone(d.request_plan())
        for kind in ("expired","changed","superseded"):
            d=DemoAdapter()
            p=d.request_plan()
            if kind=="expired":
                d.tick(120)
            elif kind=="changed":
                d.generation+=1
            else:
                d.request_plan()
            self.assertIsNone(d.apply(p.phrase),kind)

    def test_phase_failure_evidence_and_write_boundary(self):
        for phase in ("final_backup","ingress_open"):
            with self.subTest(phase=phase):
                d=DemoAdapter()
                j=d.apply(d.request_plan().phrase)
                d.until(j,phase)
                j.fail_next=True
                d.tick(4)
                view=d.page("failure")
                self.assertEqual(d.job,None)
                self.assertEqual(j.outcome,"Failed")
                possible=phase=="ingress_open"
                self.assertEqual(j.writes,possible)
                self.assertEqual(next(r.value for r in view.rows if r.key=="boundary"),"Yes" if possible else "No")
                self.assertEqual(next(r.value for r in view.rows if r.key=="gate"),"No")

    def test_disconnected_view_no_zeros_and_monitors_show_gaps(self):
        d=DemoAdapter()
        d.state="Disconnected"
        self.assertEqual(d.page("dashboard").rows[-1].value,"Unknown")
        self.assertEqual(graph([None,None]),"Unknown (no samples)")
        self.assertIn(" ",graph([0,None,1],True))

    def test_backups_distinguish_inventory_from_restore_proof(self):
        view=DemoAdapter().page("backups")
        r={x.key:x for x in view.rows}
        self.assertIn("B16",r["restore"].value)
        self.assertNotEqual(r["B17"].detail,r["B16"].detail)
        self.assertIn("INCOMPLETE",r["I18"].value)

    def test_log_bounds_and_follow_do_not_control_job(self):
        d=DemoAdapter()
        j=d.apply(d.request_plan().phrase)
        d.attached=None
        d.tick(1200)
        self.assertEqual(j.outcome,"Succeeded")
        self.assertEqual(len(d.events),160)
        self.assertGreater(d.dropped,0)
        self.assertEqual(d.page("logs",log_source="guard",query="no-such").rows,())
        self.assertTrue(all("guard" in r.caption for r in d.page("logs",log_source="guard").rows))
        self.assertIn("b222222",d.page("success").rows[0].value)

    def test_lab_no_discovery_no_fabricated_data_and_no_real_actions(self):
        adapter=LabAdapter()
        for k in PAGES:
            self.assertNotIn("b222222",str(adapter.page(k)))
        self.assertFalse(hasattr(adapter,"apply"))
        snap={"environment":"lab","schema_version":2,"kind":"StatusSnapshot","host_id":"lab-one","timestamp":"2026-01-02T03:04:05Z",
              "signals":{"cpu_percent":{"quality":"stale","source":"fixture","value":17,"unit":"%","observed_at":None}}}
        adapter=LabAdapter(lambda:snap)
        adapter.refresh()
        self.assertIn("17 % [stale]",adapter.page("dashboard").rows[0].value)
        snap["signals"]["cpu_percent"]["quality"]="unavailable"
        adapter.refresh()
        self.assertIn("Unknown",adapter.page("dashboard").rows[0].value)
        snap["environment"]="prod"
        adapter.refresh()
        self.assertEqual(adapter.state,"Denied")
        self.assertNotIn("17 %",str(adapter.page("dashboard")))

    def test_lab_redacts_raw_provider_exception_and_bad_version(self):
        adapter=LabAdapter(lambda:(_ for _ in ()).throw(ValueError("do-not-disclose-123")))
        adapter.refresh()
        self.assertEqual(adapter.state,"Disconnected")
        self.assertNotIn("do-not-disclose-123",str(adapter.page("dashboard")))
        adapter.provider=lambda:{"environment":"lab","schema_version":5}
        adapter.refresh()
        self.assertEqual(adapter.state,"Unknown")
