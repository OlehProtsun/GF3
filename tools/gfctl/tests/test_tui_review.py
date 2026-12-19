"""Review regressions R01-R09; no network, system services, credentials or application data."""
import importlib.util
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gfctl.core.release_sequence import RELEASE_PHASES
from gfctl.tui.model import DemoAdapter, Row, phase_label


def fields(adapter,page):
    return {row.key:row for row in adapter.page(page).rows}


class ReviewEvidence(unittest.TestCase):
    def assert_restore(self,d,reference):
        for page in ("dashboard","backups","diagnostics"):
            self.assertEqual(fields(d,page)["restore"].value,reference,page)
        self.assertIn(reference,d.page("history").note)
        self.assertIn(reference,d.page("logs").note)
        newest=[event for event in d.events if "Last verified restore:" in event[3]][-1]
        self.assertIn(reference,newest[3])

    def test_existing_newer_failed_and_successful_restore_are_different(self):
        d=DemoAdapter()
        self.assertEqual(d.ledger.regular.key,"B17")
        self.assert_restore(d,"R16 / B16")
        d.ledger.capture("B18",0)
        self.assertEqual(d.ledger.regular.key,"B18")
        self.assert_restore(d,"R16 / B16")
        d.tick()
        d.note_restore("R17","B18",False)
        self.assertIn("FAILED",fields(d,"history")["R17"].value)
        self.assert_restore(d,"R16 / B16")
        d.tick()
        d.note_restore("R18","B18",True)
        self.assert_restore(d,"R18 / B18")
        self.assertNotEqual(fields(d,"history")["R16"].detail,fields(d,"history")["R18"].detail)

    def test_post_cutover_uses_active_schema_operation_scoped_copy_and_no_db_rollback(self):
        for case,expected in (("unknown-compatibility","UNKNOWN"),("rollback-after","INCOMPATIBLE")):
            with self.subTest(case=case):
                d=DemoAdapter()
                d.fixture("rollback",case)
                r=fields(d,"rollback")
                self.assertEqual(r["schema"].value,"090")
                self.assertIn("090",r["compat"].caption)
                self.assertIn(expected,r["compat"].value)
                self.assertIn("BLOCKED",r["compat"].value)
                self.assertIn("F42 / pre-release full / J001",r["copy"].value)
                self.assertIn("B17",r["regular"].value)
                self.assertIn("BLOCKED",r["reverse"].value)
                self.assertEqual(d.ledger.rpo(d.now)[1].key,"B17")
                self.assertEqual(fields(d,"success")["backup"].value,"F42")

    def test_current_fence_history_marker_and_rows_are_independent(self):
        for case,past,marker,rows,proof,recover in (
            ("early-failure","No","No","0","verified-unchanged","Yes"),
            ("after-write","Yes","Yes","1","positive-row","No"),
            ("uncertain-journal","Unknown","Unknown","0","missing","No"),
        ):
            with self.subTest(case=case):
                d=DemoAdapter()
                d.fixture("failure",case)
                r=fields(d,"failure")
                self.assertEqual((r["gate"].value,r["boundary"].value,r["marker"].value,r["rows"].value),
                    ("No",past,marker,rows))
                self.assertTrue(r["proof"].value.startswith(proof))
                self.assertEqual(r["return"].value,recover)
                if case=="after-write":
                    self.assertEqual(r["phase"].value,"Final public health")
                    self.assertIn("Core phase: healthy",r["phase"].detail)
                self.assertIn("BLOCKED",r["reverse"].value)
                self.assertFalse(d.recovery_job.facts()["rollback_allowed"])

    def test_phase_card_order_and_positive_write_guard(self):
        d=DemoAdapter()
        j=d.apply(d.request_plan().phrase)
        self.assertIs(d.phase_names(j),RELEASE_PHASES)
        required=("final_backup","migrated","schema_data_verified","private_healthy","WRITES_MAY_RESUME",
            "activated","ingress_open","healthy","completed")
        indexes=[RELEASE_PHASES.index(key) for key in required]
        self.assertEqual(indexes,sorted(indexes))
        labels=[r.caption for r in d.page("progress").rows if r.key.startswith("p")]
        self.assertEqual(labels,[phase_label(p) for p in RELEASE_PHASES])
        d.until(j,"private_healthy")
        self.assertFalse(j.facts()["durable_write_boundary"])
        with self.assertRaises(ValueError):
            d.insert_test_row(j)
        d.until(j,"WRITES_MAY_RESUME")
        self.assertTrue(j.facts()["durable_write_boundary"])
        with self.assertRaises(ValueError):
            d.insert_test_row(j)
        d.until(j,"activated")
        self.assertNotIn("ingress_open",j.facts()["completed_phases"])
        d.insert_test_row(j)
        self.assertEqual(j.facts()["synthetic_new_rows"],1)

    def test_consent_describes_actual_copy_and_revalidates_user_input_against_identity(self):
        for mut in ("host","env","artifact","clock","new-plan","typo"):
            with self.subTest(mut=mut):
                d=DemoAdapter()
                p=d.request_plan()
                r=fields(d,"confirm")
                self.assertEqual(r["artifact"].detail,p.artifact)
                self.assertIn(p.key,d.page("confirm").subtitle)
                self.assertEqual(r["env"].value,p.host+" / "+p.env)
                self.assertEqual(r["target"].value,p.target)
                self.assertIn("B17",r["current"].value)
                self.assertIn("Not yet created",r["return"].value)
                self.assertIn("UTC",r["expires"].value)
                phrase=p.phrase
                if mut=="host": d.host="demo-other"
                elif mut=="env": d.env="wrong-profile"
                elif mut=="artifact": d.candidate_digest="sha256:"+"c"*64
                elif mut=="clock": d.tick(120)
                elif mut=="new-plan": d.request_plan()
                else: phrase+=" "
                self.assertIsNone(d.apply(phrase))
                self.assertFalse(d.jobs)

    def test_dashboard_scope_and_quality_are_not_combined(self):
        d=DemoAdapter()
        for active in (True,False):
            d.ledger.io_gap=active
            d.ledger.power_console=not active
            r=fields(d,"dashboard")
            findings=fields(d,"diagnostics")
            n=sum(row.value=="WARN" for row in findings.values())
            self.assertEqual(int(r["warning"].value.split()[0]),n)
            self.assertEqual(r["freshness"].value,"Fresh")
            self.assertEqual(r["coverage"].value.startswith("Partial"),active)
            self.assertEqual(fields(d,"monitor")["alert"].value.startswith("Partial"),active)
            self.assertEqual(r["overall"].value,"Warning" if active else "OK")
            self.assertTrue(findings["drift"].value.startswith("OK"))
        d.state="Stale"
        d.tick(45)
        self.assertIn("45s",fields(d,"dashboard")["freshness"].value)

    def test_rpo_is_age_of_verified_remote_full_not_schedule_or_partial(self):
        for case,goal,target in (("baseline","MET","120 min / profile: lab-standard"),
            ("strict-rpo","MET","60 min / profile: lab-strict"),("offsite-lost","UNKNOWN","120 min / profile: lab-standard"),
            ("offsite-expired","BREACH","120 min / profile: lab-standard")):
            with self.subTest(case=case):
                d=DemoAdapter(); d.fixture("backups",case)
                r=fields(d,"backups")
                self.assertIn("30 min",r["cadence"].value)
                self.assertEqual(r["rpo"].value,target)
                self.assertTrue(r["goal"].value.startswith(goal))
                self.assertNotIn("I18",r["remote"].value)
                self.assertIn("Unknown" if case=="offsite-lost" else "B17",r["remote"].value)
                self.assertEqual(int(fields(d,"dashboard")["warning"].value.split()[0]),
                    sum(row.value=="WARN" for row in fields(d,"diagnostics").values()))


class NorthboundReadback(unittest.TestCase):
    def test_real_post_write_health_failure_matches_cli_journal_and_fixture_console(self):
        # The real isolated release runner writes only to the temporary laboratory.
        from gfctl.adapters.release_cli import ReleaseAdapter, stage
        from gfctl.adapters.release_lab import LabRelease
        from gfctl.cli import execute,parser
        from gfctl.contracts import digest
        from gfctl.core.engine import Engine
        from gfctl.core.lab import create_lab,Recovery
        from gfctl.tui.fixture import FixtureConsoleAdapter
        with tempfile.TemporaryDirectory() as temp:
            root=create_lab(Path(temp)); stage(root)
            orig=LabRelease.run
            def inject(instance,*,staged_consent):
                return orig(instance,failure="public-health-after-write",staged_consent=staged_consent)
            writer=Engine(root,adapter=ReleaseAdapter(root))
            plan=writer.make_plan("deploy")
            with patch.object(LabRelease,"run",inject),self.assertRaises(Recovery):
                writer.apply(plan,request_id="tui-release-review",consent_digest=digest(plan))
            # The operator's adapter is read-only for a staged release; it cannot start or repeat it.
            op=writer.history()[0]["operation_id"]
            base=Engine(root); tui=FixtureConsoleAdapter(base.snapshot,base); tui.attached=op
            before=writer.events(op)
            doc,code=execute(parser().parse_args(["--lab",str(root),"--json","ops","attach",op]))
            actual=doc["release_evidence"]
            self.assertEqual(actual["synthetic_user_rows"],1)
            tui.select("failure")
            self.assertGreaterEqual(tui.release_facts["observed_at"],actual["observed_at"])
            self.assertEqual({k:v for k,v in tui.release_facts.items() if k!="observed_at"},
                             {k:v for k,v in actual.items() if k!="observed_at"})
            r=fields(tui,"failure")
            self.assertEqual((r["gate"].value,r["boundary"].value,r["userrows"].value),("No","Yes","1"))
            self.assertTrue(r["proof"].value.startswith("positive-row"))
            self.assertEqual(r["intent"].value,phase_label(actual["intent_phase"]))
            self.assertIn(actual["intent_phase"],r["intent"].detail)
            tui.select("progress")
            self.assertEqual([r.caption for r in tui.page("progress").rows],[phase_label(p) for p in RELEASE_PHASES])
            tui.select("rollback")
            rollback=fields(tui,"rollback")
            self.assertEqual(rollback["schema"].value,actual["active_schema"])
            self.assertIn("BLOCKED",rollback["image"].value)
            self.assertEqual(rollback["point"].value,actual["final_copy"]["id"])
            self.assertEqual(rollback["regular"].value,plan["target"]["rehearsal_copy"]["id"])
            self.assertEqual(writer.events(op),before)
            from contextlib import closing
            from gfctl.adapters.release_cli import _open
            from gfctl.adapters.release_lab import connect
            with closing(connect(_open(root).path,ro=True)) as db:
                n=db.execute("SELECT COUNT(*) FROM lab_notes WHERE message='synthetic-user-write'").fetchone()[0]
            self.assertEqual(n,actual["synthetic_user_rows"])

    def test_native_early_and_uncertain_cases_distinguish_failure_time_and_current_state(self):
        from gfctl.adapters.release_cli import ReleaseAdapter, stage
        from gfctl.adapters.release_lab import LabRelease
        from gfctl.cli import execute,parser
        from gfctl.contracts import digest
        from gfctl.core.engine import Engine
        from gfctl.core.lab import create_lab,Recovery
        from gfctl.tui.fixture import FixtureConsoleAdapter
        from gfctl.tui.model import recovery_view,truth
        for fault in ("before:private_healthy","checkpoint-uncertain"):
            with self.subTest(fault=fault),tempfile.TemporaryDirectory() as temp:
                root=create_lab(Path(temp)); stage(root)
                original=LabRelease.run; evidence={}
                def inject(instance,*,staged_consent):
                    report=original(instance,failure=fault,staged_consent=staged_consent)
                    evidence.update(report["failure_evidence"])
                    return report
                writer=Engine(root,adapter=ReleaseAdapter(root)); plan=writer.make_plan("deploy")
                with patch.object(LabRelease,"run",inject),self.assertRaises(Recovery):
                    writer.apply(plan,request_id="tui-recovery-review",consent_digest=digest(plan))
                op=writer.history()[0]["operation_id"]
                base=Engine(root); tui=FixtureConsoleAdapter(base.snapshot,base); tui.attached=op
                tui.select("failure")
                actual=execute(parser().parse_args(["--lab",str(root),"--json","ops","attach",op]))[0]["release_evidence"]
                now=fields(tui,"failure")
                at={r.key:r for r in recovery_view(evidence,"Captured at failure").rows}
                self.assertEqual(at["gate"].value,"No")
                self.assertEqual(now["gate"].value,truth(actual["current_writes_allowed"]))
                self.assertEqual(now["boundary"].value,truth(actual["historical_writes_possible"]))
                self.assertTrue(now["proof"].value.startswith(actual["write_proof"]))
                self.assertEqual(now["return"].value,truth(actual["pre_boundary_recovery_proven"]))
                self.assertIn("BLOCKED",now["reverse"].value)
                if fault=="before:private_healthy":
                    self.assertEqual((at["boundary"].value,at["return"].value,now["gate"].value),("No","Yes","Yes"))
                else:
                    self.assertEqual((now["gate"].value,now["boundary"].value,now["marker"].value),("No","Unknown","Unknown"))


@unittest.skipUnless(importlib.util.find_spec("textual"),"Optional Textual 8.2.8 is not installed")
class ReviewedKeyboard(unittest.IsolatedAsyncioTestCase):
    async def test_long_plan_id_survives_resize_without_applying_and_expiry_stays_visible(self):
        from dataclasses import replace
        from textual.widgets import Input,Button
        from gfctl.tui.app import GFConsole
        from gfctl.tui.review import visible
        d=DemoAdapter(); d.host="lab-with-a-very-long-fully-qualified-instance-name"
        p=d.request_plan(); d.plan=replace(p,key="P0123456789-0123456789-0123456789")
        app=GFConsole(d,start="confirm",ticking=False)
        async with app.run_test(size=(120,36)) as pilot:
            self.assertEqual(app.focused.id,"cancel")
            self.assertEqual(app.selected().detail,d.plan.artifact)
            box=app.query_one("#phrase",Input); box.focus()
            partial=d.plan.phrase[:-1]; box.value=partial
            await pilot.resize_terminal(80,24); app.pulse(); await pilot.pause()
            self.assertIs(app.focused,box)
            self.assertEqual(box.value,partial)
            self.assertTrue(app.query_one("#apply",Button).disabled)
            self.assertIn("10:02:00 UTC",visible(app))
            self.assertIn(d.plan.key,visible(app))
            await pilot.resize_terminal(120,36)
            self.assertEqual(d.jobs,[])
    async def test_native_navigation_status_wrapping_and_contextual_history(self):
        from rich.console import Console
        from textual.widgets import OptionList
        from gfctl.tui.app import GFConsole,NAV
        from gfctl.tui.review import visible
        d=DemoAdapter(); d.fixture("progress","private-probe")
        d.host="isolated-laboratory-name-with-several-subdomains-0123456789"
        app=GFConsole(d,start="progress",ticking=False)
        async with app.run_test(size=(80,24)) as pilot:
            nav=app.query_one("#nav",OptionList)
            self.assertEqual(nav.option_count,len(NAV))
            self.assertTrue({"confirm","success","progress","failure"}.isdisjoint(NAV))
            out=visible(app)
            self.assertEqual("\n".join(out.splitlines()[:2]).count("DEMO"),1)
            self.assertIn("age 0s",out)
            self.assertIn("J001 / private health",out.splitlines()[-1])
            await pilot.press("n","n")
            self.assertFalse(nav.display)
            await pilot.press("n")
            self.assertTrue(nav.display)
            # Render native Rich cells at a smaller width than either translated item.
            row=Row("example","Lokalizowany bardzo dlugi opis"," ".join(["WRAPPEDVALUE"]*6))
            buf=io.StringIO()
            console=Console(width=40,file=buf,force_terminal=False)
            console.print(app.row_prompt(row))
            slots=[line.index("WRAPPEDVALUE") for line in buf.getvalue().splitlines() if "WRAPPEDVALUE" in line]
            self.assertEqual(len(slots),6)
            self.assertEqual(len(set(slots)),1)
            self.assertGreaterEqual(slots[0],17)
            d.until(d.job,"completed")
            app.activate("history")
            await pilot.pause()
            await pilot.press("enter")
            self.assertEqual(app.page,"success")
            app.activate("history")
            nav=app.query_one("#data",OptionList); nav.highlighted=nav.get_option_index("R16"); nav.focus()
            await pilot.press("enter")
            self.assertTrue(app.screen.has_class("detail-mode"))
            self.assertIn("Latest verified restore: R16 / B16",visible(app))
            await pilot.resize_terminal(120,36)
            await pilot.press("escape")
