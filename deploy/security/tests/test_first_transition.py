"""Focused stock first-transition regressions. All grants, keys and files here are disposable."""
from contextlib import contextmanager, ExitStack, nullcontext
from copy import deepcopy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parents[1]
def load(name, file):
    spec = importlib.util.spec_from_file_location(name, HERE/file)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m

p = load("_first_preparer", "gf3_prepare_release.py")
r = p.release
c = load("_first_control", "gf3_same_host_control.py") if sys.platform=="linux" else None
TARGET, TREE, CI, NOW = "c"*40, "b"*40, (313, 2), 1800000000

class GitRows:
    def __init__(self):
        self.target, self.migrations, self.tree = TARGET, p.FIRST_MIGRATIONS, TREE
        self.rows={}
        for path in {*p.FIRST_PINNED, *p.FIRST_HOOKS.values(), p.FIRST_TEST}:
            old = "a"*40 if path in (p.ENGINE_PATH,p.HELPER_PATH) else "0"*40
            nb = p.FIRST_PINNED.get(path,"b"*40)
            self.rows[path] = [":100644" if old!="0"*40 else ":000000","100644",old,nb,"M" if old!="0"*40 else "A"]
        self.raw=None
    def __call__(self,*args):
        if args[:2]==("merge-base","--is-ancestor"): return ""
        if args[0]=="rev-parse":return self.tree if args[-1].endswith("^{tree}") else self.migrations
        if args[0]=="cat-file":return "hook"
        if args[0]=="diff" and "--name-only" in args:return p.FIRST_HOOKS["control"]+"\0"
        if args[0]=="diff":return self.raw if self.raw is not None else "".join(" ".join(row)+"\0"+name+"\0" for name,row in self.rows.items())
        raise AssertionError(args)

class ContextTest(unittest.TestCase):
    def enterContext(self, ctx):
        value=ctx.__enter__()
        self.addCleanup(ctx.__exit__, None,None,None)
        return value

class FirstTests(ContextTest):
    def setUp(self):
        self.git = GitRows()
    def delta(self):
        return p.first_transition_delta(self.git,p.FIRST_SOURCE,TARGET)
    def test_exact_canonical_delta_is_total_and_sorted(self):
        d=self.delta()
        self.assertEqual(len(d["changes"]),13)
        self.assertEqual([x["path"] for x in d["changes"]],sorted(self.git.rows))
        self.assertEqual((d["before"],d["target"],d["migrations_tree"]),(p.FIRST_SOURCE,TARGET,p.FIRST_MIGRATIONS))
        for x in d["changes"]:
            self.assertEqual(set(x),{"path","old_blob","new_blob","status","old_mode","new_mode"})
    def test_wrong_source_and_tree_refused(self):
        for source,target in [("a"*40,TARGET),(p.FIRST_SOURCE,p.FIRST_SOURCE),(p.FIRST_SOURCE,"tip")]:
            with self.assertRaises(r.ReleaseError): p.first_transition_delta(self.git,source,target)
        self.git.migrations="a"*40
        with self.assertRaises(r.ReleaseError): self.delta()
    def test_no_extra_missing_renamed_link_or_gitlink(self):
        for mode,facility in [("120000","M"),("160000","M"),("100755","M"),("100644","R100"),("100644","D")]:
            g=GitRows(); g.rows[p.FIRST_TEST][1]=mode; g.rows[p.FIRST_TEST][4]=facility
            with self.assertRaises(r.ReleaseError): p.first_transition_delta(g,p.FIRST_SOURCE,TARGET)
        self.git.rows.pop(p.FIRST_TEST)
        with self.assertRaises(r.ReleaseError):self.delta()
        self.git.rows["deploy/security/extra.py"]=[":000000","100644","0"*40,"f"*40,"A"]
        with self.assertRaises(r.ReleaseError):self.delta()
    def test_only_exact_historical_ci_rehearsal_is_admitted(self):
        path = "deploy/security/tests/rehearse_release.py"
        self.assertEqual(p.FIRST_PINNED[path], "3a66ed9308ba6f3be9b0be586045feea6664da33")
        for changed in ("different-blob", "missing", "extra-sibling"):
            git = GitRows()
            if changed == "different-blob": git.rows[path][3] = "f"*40
            elif changed == "missing": del git.rows[path]
            else: git.rows[path+".other"] = list(git.rows[path])
            with self.subTest(changed=changed), self.assertRaises(r.ReleaseError):
                p.first_transition_delta(git, p.FIRST_SOURCE, TARGET)
    def test_wrong_qualified_blob_or_partial_z_input_refused(self):
        self.git.rows[next(iter(p.FIRST_PINNED))][3]="8"*40
        with self.assertRaises(r.ReleaseError):self.delta()
        self.git.raw=":000000 100644 "+"0"*40+" "+"c"*40+" A\0unterminated"
        with self.assertRaises(r.ReleaseError):self.delta()
    def test_other_sources_dont_enable_bridge(self):
        with patch.object(r,"git",side_effect=AssertionError):
            for old,new in [(TARGET,"d"*40),(p.FIRST_SOURCE,p.FIRST_SOURCE)]:
                self.assertFalse(p.first_transition_required(old,new))
        with patch.object(r,"git",return_value=""):
            self.assertFalse(p.first_transition_required(p.FIRST_SOURCE,TARGET))
    def test_first_prepare_fails_without_installed_control(self):
        with patch.object(p,"_CONTROL_SESSION",None), patch.object(r,"lock") as lock:
            with self.assertRaises(r.ReleaseError):p.first_transition_prepare(p.FIRST_SOURCE,TARGET,CI)
            lock.assert_not_called()
    def test_engine_no_profile_refuses_without_effect(self):
        with patch.object(r,"same_host_module",return_value=None), patch.object(r,"first_consume") as spend:
            with self.assertRaises(r.ReleaseError):r.first_transition_deploy(Path("/invalid"),TARGET,"a"*64,{})
            spend.assert_not_called()
    def test_engine_refuses_changed_schema_or_ef_before_grant(self):
        for schema,hist in [("different","h"),("s","different")]:
            with patch.object(r,"startup_proof",return_value=dict(target=TARGET,schema="s",before_schema=schema,
                      before_history=hist,expected_history="h")),patch.object(r,"same_host_module",return_value=object()),patch.object(r,"first_consume") as spend:
                with self.assertRaises(r.ReleaseError):r.first_transition_deploy(Path("/invalid"),TARGET,"a"*64,{})
                spend.assert_not_called()
    def test_installed_route_preflights_confirms_once_then_invokes_fenced_engine(self):
        with tempfile.TemporaryDirectory() as root, ExitStack() as stack:
            store=Path(root);held=Mock();held.fileno.return_value=6;control=Mock(now=lambda:NOW)
            s=(p.FIRST_SOURCE,"active","manifest","approval",b"env",None,("net","cidr","volume"),CI)
            for mod, key, mock in [(p,"_CONTROL_SESSION",(control,object(),"1"*32,7)),(r,"STATE",store),
                    (r,"lock",lambda *a,**kw:nullcontext(held)),(p,"maintenance_state",lambda *a,**kw:s),
                    (p,"first_transition_grant",lambda *a:("3"*64,NOW+37)),(r,"maintenance_tool",Mock()),
                    (p,"candidate",lambda *a:nullcontext(store)),(p,"sync_directory",lambda path:None)]:
                stack.enter_context(patch.object(mod,key,mock))
            engine=stack.enter_context(patch.object(p,"engine",return_value=0))
            confirm=stack.enter_context(patch.object(p,"confirm",return_value=True))
            no_approve=stack.enter_context(patch.object(p,"approve",side_effect=AssertionError))
            self.assertEqual(p.first_transition_prepare(p.FIRST_SOURCE,TARGET,CI),0)
            self.assertEqual(len(engine.call_args_list),2)
            self.assertEqual(engine.call_args_list[0].args,("preflight",store,TARGET))
            action,bundle,target,nonce=engine.call_args_list[1].args
            self.assertEqual((action,target),("maintenance-deploy",TARGET))
            permit=json.loads((bundle/"capability.json").read_bytes())
            self.assertEqual((permit["nonce"],permit["target"],permit["grant"]),(nonce,TARGET,"3"*64))
            self.assertEqual(permit["expires"],NOW+37)  # signed approval expires before the normal 180-second cap
            confirm.assert_called_once_with(TARGET);no_approve.assert_not_called()
            control.effect.assert_called_once_with("1"*32,6,TARGET,prepare_fd=7)
    def test_ordinary_next_release_does_not_read_first_transition_approval(self):
        next_target="d"*40
        with ExitStack() as stack:
            for mod,key,fn in [(r,"lock",lambda *_:nullcontext()),(r,"no_active_maintenance",lambda:None),
                    (p,"check_checkout",lambda:TARGET),(p,"fetch_tip",lambda:next_target),(r,"git",lambda *a:"")]:
                stack.enter_context(patch.object(mod,key,fn))
            first=stack.enter_context(patch.object(p,"first_transition_prepare",side_effect=AssertionError))
            ordinary=stack.enter_context(patch.object(p,"prepare_ordinary",return_value=0))
            self.assertEqual(p.prepare(False,next_target,CI),0)
            ordinary.assert_called_once_with(False,TARGET,next_target,expected_ci=CI)
            first.assert_not_called()
    def test_slow_staging_expires_capability_before_spend_or_live_approval(self):
        self.refuses_at_expiry(cap=180,signed=900,advance="clone",expected="expired before spend")
    def test_signed_approval_expires_during_final_site_proof_before_spend(self):
        self.refuses_at_expiry(cap=37,signed=37,advance="final-proof",expected="expired before spend")
    def test_capability_cannot_extend_a_still_valid_shorter_signed_grant(self):
        self.refuses_at_expiry(cap=180,signed=37,advance=None,expected="exceeds its signed deadline")
    def refuses_at_expiry(self, *, cap, signed, advance, expected):
        with tempfile.TemporaryDirectory() as root, ExitStack() as stack:
            store=Path(root);bundle=store/"request";bundle.mkdir();request="2"*32;nonce="1"*64
            clock=[NOW];control=Mock(now=lambda:clock[0]);mod=SimpleNamespace(Control=lambda:control,REQ_ENV="FIRST_FIXTURE")
            ci=(313,1);baseline=("net","cidr","volume")
            s=(p.FIRST_SOURCE,"active","manifest",("approval",None,"pin"),b"env",None,baseline,ci)
            helper=SimpleNamespace(__file__=str(HERE/"gf3_prepare_release.py"), FIRST_KIND=p.FIRST_KIND,
                FIRST_SOURCE=p.FIRST_SOURCE,FIRST_USED=p.FIRST_USED,maintenance_state=lambda *a,**kw:s,
                first_transition_grant=lambda *a:("3"*64,NOW+signed),review_digest=lambda x:"review",candidate=lambda *a:nullcontext(store),
                approve=Mock(side_effect=AssertionError))
            control.stock_preparer.return_value=helper
            profile=dict(target=TARGET,schema="a",before_schema="a",expected_history="b",before_history="b",release_image_id="image")
            tool=Mock();tool.migration_ids.return_value=("example",);tool.MEDIA_DIRECTORY="communication-gifs"
            proof_calls=[]
            def proof(stage):
                proof_calls.append(stage)
                if advance=="final-proof" and len(proof_calls)==2:clock[0]=NOW+signed
                return profile
            for key,fn in [("same_host_module",lambda:mod),("startup_proof",proof),("STATE",store),
                    ("maintenance_tool",lambda *a:tool),("maintenance_database",lambda v:store/"data"/"SQLite.db"),
                    ("verify_profile_image",lambda *_:None),("first_restore_clone",lambda *a:clock.__setitem__(0,NOW+cap) if advance=="clone" else None),
                    ("preflight",lambda *a:None),("stage_bundle",lambda *a:None),("snapshot",lambda *a:None),
                    ("maintenance_cutover",Mock(side_effect=AssertionError))]:
                stack.enter_context(patch.object(r,key,fn))
            stack.enter_context(patch.dict(sys.modules,{r.__name__:r}))
            stack.enter_context(patch.dict(os.environ,{"FIRST_FIXTURE":request}))
            spend=stack.enter_context(patch.object(r,"first_consume",side_effect=AssertionError))
            permit=dict(kind=p.FIRST_KIND,nonce=nonce,target=TARGET,before=p.FIRST_SOURCE,request=request,
                        grant="3"*64,review="review",expires=NOW+cap)
            with self.assertRaisesRegex(r.ReleaseError,expected):r.first_transition_deploy(bundle,TARGET,nonce,permit)
            self.assertFalse((store/p.FIRST_USED).exists())
            spend.assert_not_called();helper.approve.assert_not_called()
    def test_journal_requires_exact_old_release_before_stopping_anything(self):
        with patch.object(r,"maintenance_database",side_effect=AssertionError), patch.object(r,"maintenance_compose") as compose:
            with self.assertRaises(AssertionError):
                r.maintenance_cutover(None,None,None,None,"b"*40,TARGET,("n","c","v"),(),(),(),first_same_schema=True)
            compose.assert_not_called()


class FencedTests(ContextTest):
    """Real SQLite, media, full backup verification and durable journal; Docker/nft/systemd represented explicitly."""
    def setUp(self):
        import sqlite3
        self.m = load("_first_maintenance","gf3_maintenance.py")
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.db = self.base/"data"/"SQLite.db"; self.db.parent.mkdir()
        self.ids = ("20261201000000_One",)
        with sqlite3.connect(self.db) as con:
            con.executescript('CREATE TABLE __EFMigrationsHistory(MigrationId TEXT PRIMARY KEY, ProductVersion TEXT);'
                              'CREATE TABLE entry(id INTEGER PRIMARY KEY, value TEXT); INSERT INTO entry VALUES (1,"preserved");')
            con.execute("INSERT INTO __EFMigrationsHistory VALUES (?, '10.0.0')", self.ids)
        con.close()
        media = self.db.parent/self.m.MEDIA_DIRECTORY; media.mkdir()
        self.gif = media/("1"*32+".gif");self.gif.write_bytes(b"GIF89a-test")
        self.candidate, self.prior, self.log = (self.base/s for s in ("candidate","old","journal"))
        for path in (self.candidate,self.prior,self.log):
            path.mkdir()
            (path/"compose.json").write_text(json.dumps({"services": {s:{"restart":"unless-stopped"} for s in ["gf3-app","nginx"]}}))
        self.journal=self.m.Journal(self.base,self.log,r.store)
        self.journal.begin({"before":p.FIRST_SOURCE,"target":TARGET,"mode":p.FIRST_KIND})
        self.baseline=("n","172.30.0.0/24","gf3-data")
        self.head=p.FIRST_SOURCE
        self.owner=self.prior
        self.failpoint=None
        def private(bundle,baseline):
            if self.failpoint=="health":raise r.ReleaseError("private health unavailable")
            if self.failpoint=="media":
                self.gif.write_bytes(b"changed")
                raise r.ReleaseError("data not proven")
            return "127.0.0.1"
        def finalize(bundle,target):
            self.head=target
            if self.failpoint=="after-git":raise r.ReleaseError("interrupted after Git activation")
        def mk(path,mode):
            self.assertNotEqual(mode,"migrate")
            out=path/mode;out.mkdir();return out
        self.patch("maintenance_database",return_value=self.db)
        self.patch("verify_startup_bundle",return_value={"verified":True})
        self.patch("startup_proof",return_value={"schema":"1","before_schema":"1","expected_history":"2","before_history":"2"})
        self.patch("maintenance_compose",side_effect=mk)
        self.patch("active_bundle",side_effect=lambda:self.owner)
        self.patch("activate",side_effect=lambda b:setattr(self,"owner",b))
        self.patch("timer_state",return_value=(True,True))
        self.patch("fence_rules",return_value="fixture")
        self.patch("command",return_value="")
        self.patch("install_fence",return_value="fence")
        self.patch("verify_fence")
        self.patch("docker_data_users");self.patch("host_database_users")
        self.patch("container",side_effect=lambda n: {"Id":n,"State":{"Running":False,"Restarting":False},
                                                        "HostConfig":{"RestartPolicy":{"Name":"no"}}})
        self.patch("lock",side_effect=lambda *a,**kw:nullcontext())
        for name in ("stop_maintenance_stack","verify_guard_quiet","approve_guard","verify_web","backend","start_nginx",
                     "verify_backend_env","restore_timer"):
            self.patch(name)
        self.patch("run_initial_guard",return_value="guard");self.patch("private_health",side_effect=private)
        self.patch("topology",return_value=self.baseline);self.patch("git",side_effect=lambda *a:self.head)
        self.patch("finalize_git",side_effect=finalize)
        self.never_migrate=self.patch("migrate_fenced",side_effect=AssertionError("live EF is forbidden"))
        self.never_restore=self.enterContext(patch.object(self.m,"restore_database",side_effect=AssertionError("DB replacement is forbidden")))
    def patch(self,name,**kw):
        return self.enterContext(patch.object(r,name,**kw))
    def cutover(self):
        return r.maintenance_cutover(self.m,self.journal,self.candidate,self.prior,p.FIRST_SOURCE,TARGET,self.baseline,
                                     self.ids,self.ids,(),first_same_schema=True)
    def test_completed_without_live_migrate(self):
        self.cutover()
        self.assertEqual(self.owner,self.candidate)
        log=json.loads((self.log/"transaction.json").read_text())
        self.assertEqual(log["phase"],"COMPLETED");self.assertFalse(log["live_migration"])
        self.assertEqual(self.m.verify_backup_bundle(self.log),self.log/"final.db")
        self.assertEqual(self.gif.read_bytes(),b"GIF89a-test")
        self.never_migrate.assert_not_called();self.never_restore.assert_not_called()
    def test_lost_private_health_recovers_unchanged_source(self):
        self.failpoint="health"
        with self.assertRaisesRegex(r.ReleaseError,"unchanged original database"):self.cutover()
        self.assertEqual(self.owner,self.prior)
        log=json.loads((self.log/"transaction.json").read_text())
        self.assertEqual(log["phase"],"RECOVERED");self.assertFalse(log["database_restored"])
        self.assertEqual(self.gif.read_bytes(),b"GIF89a-test")
        self.never_migrate.assert_not_called();self.never_restore.assert_not_called()
    def test_media_drift_never_replaces_database_or_reopens(self):
        self.failpoint="media"
        with self.assertRaisesRegex(r.ReleaseError,"needs intervention"):self.cutover()
        self.assertEqual(self.journal.read()["phase"],"RECOVERY_REQUIRED")
        self.assertFalse(self.journal.read()["writes_may_resume"])
        self.never_migrate.assert_not_called();self.never_restore.assert_not_called()
    def test_git_advanced_never_recovers_to_old_or_replaces_db(self):
        self.failpoint="after-git"
        with self.assertRaisesRegex(r.ReleaseError,"needs intervention"):self.cutover()
        self.assertEqual(self.head,TARGET)
        self.assertEqual(self.journal.read()["phase"],"RECOVERY_REQUIRED")
        self.never_migrate.assert_not_called();self.never_restore.assert_not_called()


@unittest.skipUnless(c and Path("/usr/bin/ssh-keygen").is_file(),"Linux with stock OpenSSH")
class SignedTests(ContextTest):
    def setUp(self):
        # Trust walks to /; use only this real private checkout, never /etc or production.
        self.tmp=Path(self.enterContext(tempfile.TemporaryDirectory(dir=HERE)))
        self.trust=self.tmp/"trust"; self.trust.mkdir(mode=0o700)
        self.site=self.tmp/"start"; self.site.mkdir(mode=0o700)
        self.state=self.tmp/"state";self.state.mkdir(mode=0o700)
        self.enterContext(patch.object(c,"STARTUP_KEY",self.trust/"startup-profile"))
        self.enterContext(patch.object(r,"STARTUP_ROOT",self.site))
        self.enterContext(patch.object(r,"STATE",self.state))
        self.g=GitRows();self.enterContext(patch.object(r,"git",side_effect=self.g))
        self.m=self.tmp/"machine"; self.m.write_text("b"*32+"\n")
        self.control=Mock(uid=os.geteuid(),machine=self.m)
        self.control.now.return_value=NOW;self.control._owned.return_value=(
            {"owner":"v2","generation":1},{"action":"deploy","target":TARGET,"generation":1,"status":"running","ingress_sha256":"a"*64})
        self.control.current_v2_ingress.return_value="a"*64
        self.control.reviewed_tools.return_value=(None,{r:b"hook" for r in p.FIRST_HOOKS})
        self.raw=self.site/"first-transition.json"
        self.key=self.tmp/"owner-key"
        self.run_ssh("-q","-t","ed25519","-N","","-f",str(self.key))
        pub=(self.tmp/"owner-key.pub").read_bytes().split()[:2]
        self.pub=b" ".join(pub)
        self.trust_file=self.trust/"approval"
        self.trust_file.write_bytes(b'gf3-hook-approval namespaces="gf3-same-host-managed-hooks-stage-approval-v1" '+self.pub+b"\n")
        for role in ["site","publisher"]:
            k=self.tmp/(role+"-key");self.run_ssh("-q","-t","ed25519","-N","","-f",str(k))
            pub=b" ".join(k.with_suffix(".pub").read_bytes().split()[:2])
            (self.trust/role).write_bytes((f'gf3-hook-{role} namespaces="gf3-same-host-managed-hooks-{role}-v1" ').encode()+pub+b"\n")
        self.doc={**p.first_transition_delta(self.g,p.FIRST_SOURCE,TARGET),"ci":{"run":CI[0],"attempt":CI[1]},
            "machine_sha256":hashlib.sha256(("gf3-same-host-release-v1:"+"b"*32).encode()).hexdigest(),"issued":NOW-20,"expires":NOW+900}
    def run_ssh(self,*args):
        subprocess.run(["/usr/bin/ssh-keygen",*args],check=True,capture_output=True,timeout=10)
    def sign(self,doc=None,namespace="gf3-single-host-first-transition-v1",key=None):
        self.raw.write_bytes(c.canonical(self.doc if doc is None else doc)+b"\n");self.raw.chmod(0o600)
        self.raw.with_suffix(".json.sig").unlink(missing_ok=True)
        self.run_ssh("-Y","sign","-n",namespace,"-f",str(key or self.key),str(self.raw))
    def check(self,ci=CI):
        return p.first_transition_grant(p.FIRST_SOURCE,TARGET,ci,self.control,c,"f"*32)
    def test_genuine_detached_approval_and_single_use_file(self):
        self.sign();self.assertEqual(self.check(),(hashlib.sha256(self.raw.read_bytes()).hexdigest(),self.doc["expires"]))
        # Actual O_EXCL and fsync. Host ownership check is exercised on root runs.
        with patch.object(r,"safe_path",side_effect=lambda path,private: self.assertEqual(path,self.state)):
            r.first_consume(self.state/p.FIRST_USED,{"test":"consumed"})
            with self.assertRaises(FileExistsError):r.first_consume(self.state/p.FIRST_USED,{"test":"again"})
        with self.assertRaises(r.ReleaseError):self.check()
    def test_wrong_namespace_and_non_approval_signer(self):
        self.sign(namespace="gf3-same-host-managed-hooks-stage-approval-v1")
        with self.assertRaises(c.Refused):self.check()
        self.sign(key=self.tmp/"site-key")
        with self.assertRaises(c.Refused):self.check()
    def test_signed_but_stale_expanded_or_retargeted_record(self):
        for mutate in [lambda d:d.update(expires=NOW), lambda d:d.update(expires=NOW+86401),lambda d:d.update(issued=NOW+1),
                lambda d:d.update(machine_sha256="7"*64),lambda d:d.update(extra=True),lambda d:d.update(target="e"*40),
                lambda d:d["changes"][0].update(new_blob="3"*40),lambda d:d["changes"].pop(),
                lambda d:d["ci"].update(attempt=1),lambda d:d.update(issued=True)]:
            doc=deepcopy(self.doc);mutate(doc);self.sign(doc)
            with self.assertRaises(r.ReleaseError):self.check()
    def test_wrong_role_reuse_and_altered_installed_hook(self):
        self.sign()
        self.control.reviewed_tools.return_value=(None,{r:b"changed" for r in p.FIRST_HOOKS})
        with self.assertRaises(r.ReleaseError):self.check()
        self.control.reviewed_tools.return_value=(None,{r:b"hook" for r in p.FIRST_HOOKS})
        (self.trust/"site").write_bytes(b"site "+self.pub+b"\n")
        with self.assertRaises(c.Refused):self.check()
    def test_v1_inactive_or_different_request_cannot_spend(self):
        self.sign()
        state,row=self.control._owned.return_value
        for change in [{"action":"maintenance"},{"status":"release-completed"},{"target":"a"*40},{"ingress_sha256":"b"*64}]:
            self.control._owned.return_value=(state,{**row,**change})
            with self.assertRaises(r.ReleaseError):self.check()
        self.control._owned.return_value=({**state,"owner":"v1"},row)
        with self.assertRaises(r.ReleaseError):self.check()
