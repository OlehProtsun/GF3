"""R02/R03/R04: verify the same released-state facts at runner and CLI boundaries."""
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from gfctl.adapters.release_cli import ReleaseAdapter, _open, stage
from gfctl.adapters.release_lab import LabRelease, M0, M1, connect, run_scenario
from gfctl.cli import execute, parser
from gfctl.contracts import digest
from gfctl.core.engine import Engine
from gfctl.core.lab import Recovery, create_lab
from gfctl.core.release_sequence import RELEASE_PHASES, WRITE_BOUNDARY, completed_trace, project_release


class ReleaseProjectionTests(unittest.TestCase):
    def test_only_ordered_acknowledged_phases_can_open_write_boundary(self):
        for trace in (["activated"], ["intent:activated","activated"], completed_trace("fenced")+["final_backup"],
                      completed_trace("private_healthy")+[WRITE_BOUNDARY], completed_trace("completed")+["completed"]):
            result=project_release(phases=trace,journal_verified=True,current_writes_allowed=False,synthetic_new_rows=0,
                                   no_unplanned_writes_proven=True,final_copy_verified=True)
            self.assertFalse(result["journal_verified"])
            self.assertIsNone(result["actual_phase"])
            self.assertIsNone(result["durable_write_boundary"])
            self.assertIsNone(result["historical_writes_possible"])
            self.assertFalse(result["rollback_allowed"])
        pending=project_release(phases=completed_trace("private_healthy")+["intent:"+WRITE_BOUNDARY],
                                journal_verified=True, current_writes_allowed=False, synthetic_new_rows=0,
                                no_unplanned_writes_proven=True,final_copy_verified=True)
        self.assertEqual(pending["actual_phase"],"private_healthy")
        self.assertEqual(pending["intent_phase"],WRITE_BOUNDARY)
        self.assertIsNone(pending["durable_write_boundary"])
        self.assertIsNone(pending["historical_writes_possible"])
        self.assertFalse(pending["pre_boundary_recovery_proven"])
        self.assertLess(RELEASE_PHASES.index("migrated"),RELEASE_PHASES.index("schema_data_verified"))
        self.assertLess(RELEASE_PHASES.index("schema_data_verified"),RELEASE_PHASES.index("private_healthy"))
        self.assertLess(RELEASE_PHASES.index(WRITE_BOUNDARY),RELEASE_PHASES.index("activated"))
        self.assertLess(RELEASE_PHASES.index("ingress_open"),RELEASE_PHASES.index("healthy"))

    def test_unknown_journal_independent_data_readback_and_live_fence_are_distinct(self):
        undecided=project_release(phases=["intent:"+WRITE_BOUNDARY],journal_verified=False,current_writes_allowed=False,
                                  synthetic_new_rows=0,no_unplanned_writes_proven=True)
        self.assertIs(undecided["current_writes_allowed"],False)
        self.assertIsNone(undecided["historical_writes_possible"])
        self.assertEqual(undecided["write_proof"],"missing")
        positive=project_release(phases=[],journal_verified=False,current_writes_allowed=False,synthetic_new_rows=1)
        self.assertIs(positive["historical_writes_possible"],True)
        self.assertIsNone(positive["durable_write_boundary"])
        self.assertEqual(positive["evidence_quality"],"unknown")
        self.assertEqual(positive["write_proof"],"positive-row")
        self.assertFalse(positive["rollback_allowed"] or positive["pre_boundary_recovery_proven"])


class ReleaseReceiptTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix="gfctl-release-readback-")
        self.addCleanup(self.temp.cleanup)
        self.parent=Path(self.temp.name)

    def cli(self,root,*args):
        return execute(parser().parse_args([*args,"--lab",str(root),"--json"]))

    def test_early_failure_proves_prior_copy_before_recover_then_reports_current_writer(self):
        r=run_scenario(self.parent,failure="before:private_healthy")
        self.assertEqual(r["outcome"],"OLD_ACTIVE")
        at=r["failure_evidence"]
        self.assertIs(at["current_writes_allowed"],False)
        self.assertIs(at["historical_writes_possible"],False)
        self.assertEqual(at["write_proof"],"verified-unchanged")
        self.assertEqual(at["actual_phase"],"schema_data_verified")
        self.assertEqual(at["failed_phase"],"private_healthy")
        self.assertTrue(at["pre_boundary_recovery_proven"])
        self.assertFalse(at["rollback_allowed"])
        self.assertEqual(at["final_copy"]["source_schema"],M0)
        self.assertEqual(at["active_schema"],M1)
        self.assertIs(r["release_evidence"]["current_writes_allowed"],True)  # old volume is online after recovery
        self.assertEqual(r["release_evidence"]["active_schema"],M0)

    def test_inspection_is_read_only_without_stage_and_retains_concrete_regular_and_final_points(self):
        root=create_lab(self.parent)
        before={p.name for p in root.iterdir()}
        empty=ReleaseAdapter(root).inspect_release()
        self.assertEqual(before,{p.name for p in root.iterdir()})
        self.assertEqual(empty["stage_state"],"not-prepared")
        self.assertEqual(empty["final_copy"]["state"],"not_created")
        stage(root)
        e=Engine(root,adapter=ReleaseAdapter(root))
        plan=e.make_plan("deploy")
        regular=plan["target"]["rehearsal_copy"]
        self.assertEqual(regular["state"],"verified")
        self.assertEqual(regular["kind"],"regular-dr")
        self.assertEqual(plan["target"]["final_copy"]["state"],"not_created")
        outcome=e.apply(plan,request_id="readback-success",consent_digest=digest(plan))
        facts=outcome["result"]["release_evidence"]
        self.assertEqual(facts["actual_phase"],"completed")
        cutoff=facts["completed_phases"][facts["completed_phases"].index("final_backup"):]
        self.assertEqual(cutoff,["final_backup","migrated","schema_data_verified","private_healthy",WRITE_BOUNDARY,
                                 "activated","ingress_open","healthy","completed"])
        self.assertEqual(facts["active_schema"],M1)
        self.assertEqual(facts["previous_image_compatibility_schema"],M1)
        self.assertIsNone(facts["previous_image_compatible_with_active_schema"])
        self.assertFalse(facts["rollback_allowed"] or facts["rollback_image_allowed"])
        final=facts["final_copy"]
        self.assertEqual((final["state"],final["kind"],final["source_schema"]),("verified","pre-release",M0))
        self.assertNotEqual(final["id"],regular["id"])
        self.assertEqual(final["manifest_digest"],outcome["result"]["backup"])
        for args in (("deploy","status"),("ops","attach","readback-success"),("rollback","plan")):
            answer,number=self.cli(root,*args)
            self.assertEqual(number,3 if args[0]=="rollback" else 0)
            from_cli=answer["release_evidence"]
            for key in ("final_copy","active_schema","completed_phases","historical_writes_possible","synthetic_user_rows"):
                self.assertEqual(from_cli[key],facts[key])

    def test_failed_public_health_preserves_real_row_and_all_read_routes_block_old_database(self):
        root=create_lab(self.parent)
        stage(root)
        e=Engine(root,adapter=ReleaseAdapter(root))
        plan=e.make_plan("deploy")
        actual=LabRelease.run
        def fail(lab, *, staged_consent):
            return actual(lab, failure="public-health-after-write",staged_consent=staged_consent)
        with patch.object(LabRelease,"run",fail),self.assertRaises(Recovery):
            e.apply(plan,request_id="readback-recovery",consent_digest=digest(plan))
        l=_open(root)
        with closing(connect(l.path,ro=True)) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM lab_notes WHERE message='synthetic-user-write'").fetchone(),(1,))
        for args in (("deploy","status"),("ops","attach","readback-recovery"),("rollback","plan")):
            evidence=self.cli(root,*args)[0]["release_evidence"]
            self.assertIs(evidence["current_writes_allowed"],False)
            self.assertIs(evidence["historical_writes_possible"],True)
            self.assertIs(evidence["durable_write_boundary"],True)
            self.assertEqual(evidence["write_proof"],"positive-row")
            self.assertEqual(evidence["synthetic_user_rows"],1)
            self.assertFalse(evidence["rollback_allowed"])
        self.assertEqual(self.cli(root,"rollback","plan")[0]["write_boundary"],"may_resume")

    def test_uncertain_anchor_never_becomes_no_previous_writes_or_rollback_allowed(self):
        r=run_scenario(self.parent,failure="checkpoint-uncertain")
        evidence=r["release_evidence"]
        self.assertEqual(r["outcome"],"RECOVERY_REQUIRED")
        self.assertIs(evidence["current_writes_allowed"],False)
        self.assertIsNone(evidence["historical_writes_possible"])
        self.assertIsNone(evidence["durable_write_boundary"])
        self.assertEqual(evidence["final_copy"]["state"],"unattested")
        self.assertFalse(evidence["rollback_allowed"] or evidence["pre_boundary_recovery_proven"])
        recovered=run_scenario(self.parent,failure="journal-lost-after-activation")["release_evidence"]
        self.assertIsNone(recovered["durable_write_boundary"])
        self.assertEqual(recovered["synthetic_startup_rows"],1)
        self.assertIs(recovered["historical_writes_possible"],True)
        self.assertFalse(recovered["rollback_allowed"])

    def test_actual_schema_drift_is_not_relabelled_from_history_tip(self):
        root=create_lab(self.parent)
        stage(root)
        l=_open(root)
        with closing(connect(l.path)) as c,c:
            c.execute("CREATE TABLE unrelated_drift (id INTEGER PRIMARY KEY)")
        evidence=ReleaseAdapter(root).inspect_release()
        self.assertEqual(evidence["active_history_tip"],M0)
        self.assertIsNone(evidence["active_schema"])
        self.assertIsNone(evidence["previous_image_compatibility_schema"])
        self.assertFalse(evidence["rollback_image_allowed"])
