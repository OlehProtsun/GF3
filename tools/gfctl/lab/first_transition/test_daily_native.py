"""Focused source and mismatch orchestration tests; physical Docker is only the native workflow."""
import importlib.util
import sys
import tempfile
import types
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
if importlib.util.find_spec("fcntl") is None:sys.modules["fcntl"]=types.ModuleType("fcntl")
import daily_native as d

class ChildContract(unittest.TestCase):
    def test_exact_git_successors_only(self):
        with tempfile.TemporaryDirectory() as t:
            repo=Path(t)/"repository";repo.mkdir();p=d.p
            d.n.cmd("git","init",repo)
            def git(*args):return d.n.cmd("git","-C",repo,"-c","user.name=LAB","-c","user.email=lab@example.invalid",*args)
            (repo/"DataAccessLayer/Migrations").mkdir(parents=True)
            (repo/"DataAccessLayer/Migrations/test.txt").write_text("unchanged")
            (repo/"FrontEnd/public").mkdir(parents=True)
            (repo/"FrontEnd/public/.gitkeep").write_text("")
            git("add",".");git("commit","--no-gpg-sign","-m","synthetic baseline")
            before=p.git(repo,"rev-parse","HEAD");m=p.git(repo,"rev-parse","HEAD:DataAccessLayer/Migrations")
            (repo/d.ASSETS["next"]).write_text("synthetic A");git("add","--",d.ASSETS["next"]);git("commit","--no-gpg-sign","-m","synthetic A")
            a=p.git(repo,"rev-parse","HEAD")
            with patch.object(p,"MIGRATIONS",m):
                self.assertEqual(d.exact_ordinary(repo,before,a,"next"),p.git(repo,"rev-parse",a+"^{tree}"))
                with self.assertRaisesRegex(ValueError,"exactly one new inert asset"):d.exact_ordinary(repo,before,a,"next2")
                child=Path(t)/"child";b=d.make_second(repo,a,child)
                self.assertEqual(d.exact_ordinary(child,a,b,"next2"),p.git(child,"rev-parse",b+"^{tree}"))
                with self.assertRaisesRegex(ValueError,"exactly one new inert asset"):d.exact_ordinary(child,before,b,"next2")
                self.assertEqual(p.git(repo,"rev-parse","HEAD"),a)
                with self.assertRaisesRegex(ValueError,"unique second child"):d.make_second(repo,a,child)


class RestoredFixture(unittest.TestCase):
    def test_actual_stock_snapshot_manifest_restore(self):
        import contextlib,json,os,sqlite3
        if os.name!="posix":self.skipTest("actual stock Linux no-follow/no-atime SQLite catalog; hosted test is mandatory")
        from hashlib import sha256
        from unittest.mock import patch
        fixture=Path(os.environ["GFCTL_DAILY_FIXTURE"])
        stock=Path(os.environ["GF3_PUBLISHER_TOOL_ROOT"])/"deploy/security"
        n=d.n
        self.assertEqual(sha256(fixture.read_bytes()).hexdigest(),d.p.FIXTURE_DIGEST)
        tool=n.mod("daily_restore_fixture_stock",stock/"gf3_maintenance.py")
        catalog=n.mod("daily_restore_fixture_control",stock/"gf3_same_host_control.py")
        with tempfile.TemporaryDirectory() as td, ExitStack() as st:
            root=Path(td).resolve();src=root/"site";src.mkdir();d.p.fixture(fixture.read_bytes(),src)
            media=src/"communication-gifs";media.mkdir()
            (src/"aabbccddeeff00112233445566778899.gif").replace(media/"aabbccddeeff00112233445566778899.gif")
            app="a"*40;meta=root/"inputs.json"
            with contextlib.closing(sqlite3.connect(src/"SQLite.db")) as c:ids=[row[0] for row in c.execute("SELECT MigrationId FROM __EFMigrationsHistory ORDER BY MigrationId")]
            self.assertEqual(len(ids),90);meta.write_text(json.dumps({"ids":ids}))
            def setv(obj,key,val):return st.enter_context(patch.object(obj,key,val,create=True))
            for key,val in {"R":root,"META":meta,"BIN":root/"bin","volume":lambda:src,
                 "runtime_source":lambda:None,"localgit":lambda *q:app,"subject":lambda slot:{"revision":app,"image":"synthetic"},
                 "modules":lambda:(types.SimpleNamespace(maintenance_tool=lambda *q:tool),None,catalog)}.items():setv(n,key,val)
            # Only synthetic GIF ownership setup in an unprivileged private test fixture.
            with patch.object(os,"chown",lambda *q:None,create=True):n.create_canary("first",src)
            events=[];setv(n,"append",lambda stage,**doc:events.append((stage,doc)))
            saved=n.database_basis()
            if os.name=="nt":setv(os,"chown",lambda *q:None)
            out=d.restore_fixture("next",root/"copy")
            self.assertEqual(n.database_basis(),saved)
            self.assertTrue((out/"backup-manifest.json").is_file())
            self.assertNotEqual(n.describe(out/"SQLite.db"),n.describe(src/"SQLite.db"))
            self.assertEqual(len(events),1)
            self.assertTrue(events[0][1]["backup_verified"] and events[0][1]["restore_verified"] and events[0][1]["source_unchanged"])
            with self.assertRaises((ValueError,tool.MaintenanceError)):
                d.restore_fixture("next",root/"copy")

if __name__=="__main__":unittest.main(verbosity=2)
