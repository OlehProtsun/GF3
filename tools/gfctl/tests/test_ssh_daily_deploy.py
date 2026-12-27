"""Targeted Daily [11] contracts. Real released SQLite/backup + flock/ledger; Docker/CI fakes are marked."""
from __future__ import annotations

from contextlib import contextmanager, closing
import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from gfctl.adapters import ssh_daily_deploy as daily, ssh_daily_site as site, single_host_deploy as stock
from gfctl.core.lab import Blocked

ROOT=Path(__file__).resolve().parents[3]
SEC=ROOT/"deploy"/"security"
def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
native=load("daily_stock_release",SEC/"gf3_release.py")
maint=load("daily_stock_maintenance",SEC/"gf3_maintenance.py")
gate=load("daily_stock_gate",SEC/"gf3_same_host_control.py")
ctl_fixture=load("daily_stock_fixture",SEC/"tests"/"test_gf3_same_host_control.py")
I="20250101000000_Initial";I2="20250102000000_Note"
def make_db(directory):
    db=directory/"SQLite.db"
    with closing(sqlite3.connect(db)) as c:
        c.executescript('CREATE TABLE "__EFMigrationsHistory" (MigrationId TEXT PRIMARY KEY, ProductVersion TEXT);'
                        'CREATE TABLE invoices (id INTEGER PRIMARY KEY, units INTEGER);'
                        'CREATE TABLE communication_message (id INTEGER PRIMARY KEY, gif_attachment_json TEXT);')
        c.execute('INSERT INTO "__EFMigrationsHistory" VALUES (?,?)',(I,"10.0"))
        c.execute('INSERT INTO invoices VALUES (1,7)')
        c.execute('INSERT INTO communication_message VALUES(1,?)',(json.dumps({"key":"1"*32,"size":4}),));c.commit()
    (directory/"communication-gifs").mkdir()
    for c,v in (("1",b"GIF1"),("2",b"GIF2")):(directory/"communication-gifs"/(c*32+".gif")).write_bytes(v)
    return db

class IndependentData(unittest.TestCase):
    def setUp(self):
        self.home=Path(self.enterContext(tempfile.TemporaryDirectory()));self.db=make_db(self.home)
    def test_exact_fenced_full_backup_includes_new_committed_business_row_and_unreferenced_media(self):
        pre=self.home/"first";pre.mkdir()
        native.backup(pre,"gf3-data",self.db,maint)
        self.assertEqual(len(list((pre/maint.MEDIA_DIRECTORY).iterdir())),1)
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("INSERT INTO invoices VALUES(2,42)");conn.commit()
        (self.home/"communication-gifs"/("3"*32+".gif")).write_bytes(b"new")
        final=self.home/"final";final.mkdir()
        record=[];meta=maint.final_backup(self.db,final,(I,),lambda:None,record.append)
        maint.verify_final_backup(final,meta)
        self.assertEqual(record,[meta]);self.assertEqual(len(list((final/maint.MEDIA_DIRECTORY).iterdir())),3)
        with closing(sqlite3.connect(final/"final.db")) as restored:
            self.assertEqual(restored.execute("SELECT units FROM invoices ORDER BY id").fetchall(),[(7,),(42,)])
        self.assertEqual(json.loads((final/maint.BACKUP_MANIFEST).read_text())["mode"],"fenced-full")
    def test_real_native_preflight_copy_rejects_missing_referenced_gif(self):
        (self.home/"communication-gifs"/("1"*32+".gif")).unlink()
        dst=self.home/"snapshot";dst.mkdir()
        with self.assertRaises(maint.MaintenanceError):native.backup(dst,"gf3-data",self.db,maint)
        self.assertFalse((dst/"backup-manifest.json").exists())
        with closing(sqlite3.connect(self.db)) as c:self.assertEqual(c.execute("select units from invoices").fetchone(),(7,))
    def test_no_schema_recovery_cannot_replace_db(self):
        t=daily._NoDbReplacement(maint);node=self.db.stat().st_ino
        with self.assertRaisesRegex(maint.MaintenanceError,"may not replace"):
            t.restore_database(self.db)
        self.assertEqual(self.db.stat().st_ino,node)
    def test_corrupted_restore_is_a_hold_and_source_is_unchanged(self):
        checkpoint=self.home/"restored";checkpoint.mkdir()
        native.backup(checkpoint,"gf3-data",self.db,maint); dbcopy=checkpoint/"SQLite.db"
        with closing(sqlite3.connect(dbcopy)) as c:c.execute("UPDATE invoices SET units=0");c.commit()
        with self.assertRaises(maint.MaintenanceError):maint.verify_backup_bundle(checkpoint)
        with self.assertRaises(maint.MaintenanceError):maint.verify_migration(self.db,dbcopy,(I,),(I,),())
        with closing(sqlite3.connect(self.db)) as c:self.assertEqual(c.execute("select units from invoices").fetchone(),(7,))
    def test_capacity_is_checked_on_source_and_state_not_only_stdout(self):
        with patch.object(site.shutil,"disk_usage",return_value=SimpleNamespace(free=1000)) as cap, self.assertRaises(Blocked):
            site.reserve(SimpleNamespace(STATE=self.home),self.db,maint)
        cap.assert_called_once_with(self.home)
    def test_a_real_permitted_nullable_migration_preserves_rows_and_wrong_rows_fail(self):
        snapshot=self.home/"original.db";maint.snapshot(self.db,snapshot,(I,))
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute('ALTER TABLE invoices ADD COLUMN "Note" TEXT NULL')
            conn.execute('INSERT INTO "__EFMigrationsHistory" VALUES (?,?)',(I2,"10.0"));conn.commit()
        # Native checker expects EF's exact quoted ADD COLUMN clause; its SOURCE allowlist is separate.
        # Use the actual normal form returned by EF for this fixture.
        cols=(("invoices","Note","TEXT"),)
        maint.verify_migration(snapshot,self.db,(I,),(I,I2),cols)
        with closing(sqlite3.connect(self.db)) as conn:conn.execute('UPDATE invoices SET units=9');conn.commit()
        with self.assertRaises(maint.MaintenanceError):maint.verify_migration(snapshot,self.db,(I,),(I,I2),cols)


class GateSurface(unittest.TestCase):
    def test_enabled_no_symlink_follow_or_legacy_fallback_when_trust_invalid(self):
        with tempfile.TemporaryDirectory() as td, patch.object(daily,"TRUST",Path(td)/"trust"),patch.object(daily,"ENTRY",Path(td)/"entry"):
            self.assertIs(daily.enabled(),False)
            daily.TRUST.symlink_to(Path(td)/"absent");self.assertIs(daily.enabled(),True)
            daily.TRUST.unlink();daily.ENTRY.write_text("");self.assertIs(daily.enabled(),True)
    def test_red_or_different_native_ci_or_tip_cannot_match(self):
        d={"target":"1"*40,"ci":{"run":41,"attempt":2}}
        e={"target_sha":"1"*40,"ci_run_id":41,"ci_attempt":2}
        self.assertEqual(daily._evidence(e,d),e)
        for bad in ({"ci_attempt":1},{"ci_run_id":42},{"target_sha":"2"*40}):
            with self.subTest(bad=bad), self.assertRaises(Blocked):daily._evidence(e|bad,d)
    def test_health_notifications_have_no_remote_raw_data(self):
        with self.assertRaises(daily.DailyHold) as caught:
            with daily._at("registry"): raise RuntimeError("sensitive raw stdout")
        self.assertEqual(str(caught.exception),"registry")
    def test_changed_layer_chain_or_wrong_entry_fails_closed(self):
        item={"Id":"sha256:"+"a"*64,"Config":{"Entrypoint":["wrong"]},"RootFS":{"Layers":[]}}
        r=Mock();r.docker_json.return_value=[item]
        with self.assertRaises(Blocked):site.image_profile(r,{"image_ref":"fake"})
        r.verify_profile_image.assert_not_called()
    def test_unsupported_ef_catalog_and_seed_refuse(self):
        r=Mock()
        for row in ({"hasRuntimeSeed":True,"migrations":[{"id":I}]},{"hasRuntimeSeed":False,"migrations":[{"id":I2}]}):
            r.command.return_value=json.dumps(row)
            with self.assertRaises(Blocked):site.catalog(r,"sha256:"+"a"*64,(I,),"a"*32)
    def test_untrusted_or_missing_github_fails_before_any_docker_or_snapshot(self):
        consumer=Mock();consumer.inspect_verified_release.side_effect=RuntimeError("unavailable")
        with patch.object(daily,"_controller"),patch.object(stock,"_retained_view"),patch.object(daily,"_consumer",return_value=consumer),patch.object(daily,"_rehearse") as run:
            with self.assertRaisesRegex(daily.DailyHold,"release"):daily.plan("a"*32)
            consumer.stage_verified_image.assert_not_called();run.assert_not_called()


class EqualSchemaNativeFailure(unittest.TestCase):
    """The actual stock cutover, Journal, media and SQLite; Docker/nft/systemd represented explicitly."""
    def setUp(self):
        self.ft=load("daily_first_test",SEC/"tests"/"test_first_transition.py")
        f=self.fx=self.ft.FencedTests("test_completed_without_live_migrate");f.setUp();self.addCleanup(f.doCleanups)
        self.r=self.ft.r;self.before="b"*40
        f.head=self.before
        f.journal.write({**f.journal.read(),"mode":"gf3-ssh-equal-schema/1","before":self.before,"volume":"gf3-data"})
        def compose(path,mode):
            out=path/mode;out.mkdir();return out
        self.r.maintenance_compose.side_effect=compose
        self.r.migrate_fenced.side_effect=None # Docker/GF3 verify-only process is represented.
        self.clean=self.enterContext(patch.object(self.r,"restore_geo"))
        self.land=daily._EqualSchemaRecovery(f.m,f.journal,self.r,self.before,f.prior,f.ids)
        self.proxy=daily._NoDbReplacement(f.m,self.land)
    def run_cut(self):
        f=self.fx
        return self.r.maintenance_cutover(self.proxy,self.land,f.candidate,f.prior,self.before,self.ft.TARGET,
                                          f.baseline,f.ids,f.ids,(),first_same_schema=False)
    def test_bad_private_health_reopens_previous_with_the_original_live_database(self):
        f=self.fx;ino=f.db.stat().st_ino;f.failpoint="health"
        with self.assertRaisesRegex(self.r.ReleaseError,"recovered"):self.run_cut()
        receipt=json.loads((f.log/"transaction.json").read_text())
        self.assertEqual((receipt["phase"],receipt["database_restored"]),("RECOVERED",False))
        self.assertEqual((f.owner,f.db.stat().st_ino),(f.prior,ino))
        with closing(sqlite3.connect(f.db)) as conn:self.assertEqual(conn.execute("SELECT value FROM entry").fetchall(),[("preserved",)])
        self.assertEqual(f.gif.read_bytes(),b"GIF89a-test");f.never_restore.assert_not_called()
        self.assertGreater(self.r.backend.call_count,0);self.assertGreater(self.r.verify_web.call_count,0)
    def test_drifted_media_never_rewinds_or_reopens(self):
        f=self.fx;f.failpoint="media";ino=f.db.stat().st_ino
        with self.assertRaisesRegex(self.r.ReleaseError,"needs intervention"):self.run_cut()
        self.assertEqual(f.journal.read()["phase"],"RECOVERY_REQUIRED")
        self.assertEqual(f.db.stat().st_ino,ino);f.never_restore.assert_not_called()
    def test_changed_git_is_a_hold_never_an_automatic_db_restore(self):
        f=self.fx;f.failpoint="after-git"
        with self.assertRaisesRegex(self.r.ReleaseError,"needs intervention"):self.run_cut()
        self.assertEqual(f.journal.read()["phase"],"RECOVERY_REQUIRED");f.never_restore.assert_not_called()
    def test_after_writes_may_resume_there_is_no_restore_even_if_health_fails(self):
        f=self.fx;self.r.backend.side_effect=self.r.ReleaseError("startup after potential writer")
        with self.assertRaisesRegex(self.r.ReleaseError,"needs intervention"):self.run_cut()
        state=f.journal.read();self.assertEqual((state["phase"],state["writes_may_resume"]),("RECOVERY_REQUIRED",True))
        self.assertFalse((f.log/"transaction.json").exists());f.never_restore.assert_not_called()


class LeaseLoss(unittest.TestCase):
    def test_real_process_kill_before_consent_blocks_another_preview_even_across_a_new_process(self):
        import os, signal
        with tempfile.TemporaryDirectory() as d,patch.object(native,"safe_path"):
            r=SimpleNamespace(STATE=Path(d),first_consume=native.first_consume)
            rid,x="a"*32,{"target_sha":"b"*40}
            rd,wr=os.pipe();pid=os.fork()
            if pid==0:
                try:
                    os.close(rd)
                    with daily._proof_lease(r,rid,x):os.write(wr,b"1");signal.pause()
                finally:os._exit(3)
            os.close(wr)
            try:
                self.assertEqual(os.read(rd,1),b"1")
            finally:
                os.close(rd);os.kill(pid,signal.SIGKILL);os.waitpid(pid,0)
            marker=Path(d)/"daily-preview-pending.json"
            self.assertEqual(json.loads(marker.read_text())["container_label"],"gf3.daily-proof="+rid)
            with self.assertRaises(FileExistsError):
                with daily._proof_lease(r,"f"*32,x):self.fail("would start another clone")
            self.assertFalse((Path(d)/("daily-preview-"+"f"*32)).exists())


class RecoveredTerminal(unittest.TestCase):
    def setUp(self):
        f=self.f=ctl_fixture.ControlTest("test_enrollment_and_unknown_existing_maintenance_fail_closed")
        f.setUp();self.addCleanup(f.doCleanups);f.enter_v2()
        self.c=c=ctl_fixture.c;self.ctrl=x=f.control
        self.before="c"*40;target=ctl_fixture.TARGET
        self.n=f.plan("deploy",2,target);self.request=self.n["request"]
        self.fds=self.enterContext(x.app_locks())
        f.begin(self.n,*self.fds)
        x.effect(self.request,self.fds[1],target,prepare_fd=self.fds[0])
        b=self.bundle=f.root/("maintenance-"+target[:12]+"-test");b.mkdir(mode=0o700)
        db=self.db=make_db(f.root)
        prior=f.root/"original-release";prior.mkdir()
        catalog=c._startup_catalog(db)
        self.enterContext(patch.object(c,"STARTUP_DB",db))
        self.prep=Mock()
        self.prep.check_checkout.return_value=self.before
        self.prep.active_release.return_value=(prior,{"sha":self.before})
        self.prep.read_approval.return_value=("","",443)
        r=self.prep.release
        r.topology.return_value=(0,0,"gf3-data");r.maintenance_database.return_value=db
        image="sha256:"+"d"*64
        r.container.return_value={"Image":image}
        self.enterContext(patch.object(x,"stock_preparer",return_value=self.prep))
        f.write_private(b/"daily-review.json",{"kind":"gf3-ssh-daily-consent/1","native":c.digest(self.n),
                         "request":self.request,"before":self.before,"target":target,"details_sha256":"d"*64,
                         "restore_verified":True,"source_image":image,"source_bundle":str(prior),
                         "source_db":site.node(db),"before_schema":catalog[0],"before_history":catalog[1]})
        self.ended={"phase":"RECOVERED","failed_in":"VERIFYING","writes_may_resume":True,"before":self.before,
                    "target":target,"volume":"gf3-data","bundle":b.name,"database_restored":False}
        f.write_private(b/"transaction.json",self.ended)

    def test_exact_native_receipt_releases_corrected_sha_not_old_sha_or_repeat(self):
        # Writers may already have resumed on the incumbent. This new row must never be rewound.
        with closing(sqlite3.connect(self.db)) as conn:conn.execute("INSERT INTO invoices VALUES(2,45)");conn.commit()
        self.assertEqual(self.ctrl.finish_recovered(self.request,self.bundle,fds=self.fds)["status"],"deploy-recovered")
        state=self.ctrl.load();self.assertIsNone(state["active"]);self.assertEqual(state["requests"][self.request]["before"],self.before)
        self.assertEqual(self.prep.verify_health.call_count,2)
        again,row=self.f.begin(self.n,*self.fds);self.assertFalse(again);self.assertEqual(row["status"],"deploy-recovered")
        with self.assertRaisesRegex(self.c.Refused,"previously recovered"):
            self.ctrl.plan(state,"deploy","3"*32,ctl_fixture.TARGET)
        with patch.object(self.ctrl,"candidate",return_value=("e"*40,77,1)):
            self.assertEqual(self.ctrl.plan(state,"deploy","4"*32,"e"*40)["target"],"e"*40)
        with closing(sqlite3.connect(self.db)) as conn:self.assertEqual(conn.execute("SELECT units FROM invoices ORDER BY id").fetchall(),[(7,),(45,)])

    def test_ambiguous_marker_phase_new_inode_or_unhealthy_cannot_publish_terminal(self):
        for bad in ({"phase":"RECOVERY_REQUIRED"},{"writes_may_resume":False},{"database_restored":True},{"failed_in":"WRITES_MAY_RESUME"}):
            self.f.write_private(self.bundle/"transaction.json",self.ended|bad)
            with self.subTest(bad=bad), self.assertRaises(self.c.Refused):self.ctrl.finish_recovered(self.request,self.bundle,fds=self.fds)
        self.f.write_private(self.bundle/"transaction.json",self.ended)
        self.prep.verify_health.side_effect=RuntimeError("unhealthy")
        with self.assertRaises(RuntimeError):self.ctrl.finish_recovered(self.request,self.bundle,fds=self.fds)
        self.prep.verify_health.side_effect=None
        alt=self.db.with_name("new");alt.write_bytes(self.db.read_bytes());alt.replace(self.db)
        with self.assertRaises(self.c.Refused):self.ctrl.finish_recovered(self.request,self.bundle,fds=self.fds)
        self.assertEqual(self.ctrl.load()["active"],self.request)

class GitCIControl(unittest.TestCase):
    def setUp(self):
        import subprocess
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        def git(*args):
            return subprocess.check_output(["git","-C",str(self.root),"-c","user.name=Test","-c","user.email=test@example.invalid",*args]).decode()
        self.git=git;git("init","-q")
        self.ci=".github/workflows/release-gate.yml";f=self.root/self.ci;f.parent.mkdir(parents=True)
        f.write_text("unchanged independently attested workflow");(self.root/"app.txt").write_text("1")
        self.a=self.commit();self.prep=SimpleNamespace(release=SimpleNamespace(git=git))
    def commit(self):
        self.git("add","--all");self.git("commit","-qm","fixture");return self.git("rev-parse","HEAD").strip()
    def evidence(self,sha,entries=None):
        data={"target_sha":sha,"ci_path":self.ci,"ci_blob_sha":self.git("rev-parse",sha+":"+self.ci).strip()}
        if entries is not None:data["ci_paths"]={"version":1,"entries":entries}
        return data
    def test_unchanged_attested_gate_workflow_does_not_block_ordinary_app_delta(self):
        (self.root/"app.txt").write_text("2");new=self.commit()
        self.assertFalse(daily._ci_only(self.prep,self.a,self.evidence(new)))
    def test_only_exact_signed_old_and_new_regular_blobs_authorize_changed_ci_control(self):
        old=self.git("rev-parse",self.a+":"+self.ci).strip();(self.root/self.ci).write_text("reviewed CI");new=self.commit()
        row={"path":self.ci,"state":"present","mode":"100644","blob_sha":self.evidence(new)["ci_blob_sha"],"previous_blob_sha":old}
        self.assertEqual(daily._ci_only(self.prep,self.a,self.evidence(new,[row])),frozenset({self.ci}))
        for bad in ([],[row|{"previous_blob_sha":"e"*40}],[row|{"previous_blob_sha":None}]):
            with self.subTest(bad=bad),self.assertRaises(Blocked):daily._ci_only(self.prep,self.a,self.evidence(new,bad))
    def test_authority_change_without_explicit_separate_review_always_blocks(self):
        protected=self.root/".github/gfctl_publisher/controls.json";protected.parent.mkdir();protected.write_text("{}")
        new=self.commit()
        with self.assertRaises(Blocked):daily._ci_only(self.prep,self.a,self.evidence(new))

class ActualDailyMenu(unittest.IsolatedAsyncioTestCase):
    async def test_real_installed_menu_entry_one_choice_or_cancel_without_legacy_or_manual_sha(self):
        from textual.widgets import Button, Input
        from gfctl.tui.single_host_deploy import ManagedConsole, DeployConsole, ConfirmDaily
        fx=load("daily_stock_ui_fixture",Path(__file__).with_name("test_single_host_deploy_tui.py"))
        native_plan=stock.reviewed_plan(fx.document(),fx.REQUEST,fx.NOW)
        release={"ci_run_id":10034,"ci_attempt":2,"platform_digest":"sha256:"+"d"*64}
        val=daily.DailyReview(native_plan,stock.canonical({"before":"c"*40,"pending":[I2],"release":release}))
        for accepted in (False,True):
            app=ManagedConsole(fx.IDLE,lambda:None)
            with self.subTest(accepted=accepted),patch.object(DeployConsole,"suspend",new=fx.TextualDeploy.suspended), \
                    patch.object(daily,"enabled",return_value=True),patch.object(daily,"plan",return_value=val) as discover, \
                    patch.object(daily,"apply",return_value="deploy-recovered") as apply,patch.object(stock,"plan") as old_plan, \
                    patch.object(stock,"apply") as old_apply,patch.object(ManagedConsole,"_deploy_notification"):
                async with app.run_test(size=(80,24)) as pilot:
                    await pilot.pause();discover.assert_not_called();apply.assert_not_called()
                    await pilot.press("1","1")
                    for _ in range(25):
                        if isinstance(app.screen,ConfirmDaily):break
                        await pilot.pause(.02)
                    self.assertIsInstance(app.screen,ConfirmDaily);self.assertEqual(len(app.screen.query(Input)),0)
                    self.assertTrue(app.screen.query_one("#release-cancel",Button).has_focus)
                    self.assertIn(I2,fx.visible(app));self.assertIn(fx.SHA,fx.visible(app))
                    if accepted:await pilot.press("tab")
                    await pilot.press("enter");await pilot.pause()
                    self.assertNotIsInstance(app.screen,ConfirmDaily);discover.assert_called_once()
                    if accepted:
                        apply.assert_called_once_with(val);self.assertIn("Попередній реліз",app.note)
                    else:apply.assert_not_called()
                    old_plan.assert_not_called();old_apply.assert_not_called()

    async def test_real_entry_reports_only_safe_refusal_before_any_production_change(self):
        from gfctl.tui.single_host_deploy import ManagedConsole
        fx=load("daily_stock_ui_rejection",Path(__file__).with_name("test_single_host_deploy_tui.py"))
        app=ManagedConsole(fx.IDLE,lambda:None)
        with patch.object(daily,"enabled",return_value=True),patch.object(daily,"plan",side_effect=daily.DailyHold("backup")), \
                patch.object(daily,"apply") as apply:
            async with app.run_test(size=(80,24)) as pilot:
                await pilot.press("1","1")
                for _ in range(20):
                    if not app.busy:break
                    await pilot.pause(.025)
                self.assertIn("копію SQLite та GIF",app.note);self.assertIn("не перемикали",app.note)
                apply.assert_not_called()

if __name__=="__main__":unittest.main()
