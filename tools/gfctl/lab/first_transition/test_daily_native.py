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


class EarlyStore(unittest.TestCase):
    def exercise(self,mode):
        import contextlib,json,os,subprocess
        n=d.n;actual_pub=d.publisher()
        with tempfile.TemporaryDirectory() as td, ExitStack() as st:
            root=Path(td);a,b=(root/"primary.sock",root/"secondary.sock");a.touch();b.touch();calls=[]
            class Daemon:
                def __init__(self,sock,data_root):
                    self.secondary=str(sock).endswith("secondary.sock")
                    self.socket=b if self.secondary else a
                    self.root=root/("secondary" if self.secondary else "primary")
                def doc(self,*args,**kw):return {"ServerVersion":"synthetic"}
                def command(self,*args):
                    calls.append((self.secondary,args))
                    kind=args[0];value=""
                    if not self.secondary:
                        if kind=="image":value="builder"
                        if kind=="container":value="builder-container"
                        if mode=="drift" and len(calls)>8 and kind=="image":value="changed"
                    elif mode=="shared" and kind=="image":value="old-primary"
                    return subprocess.CompletedProcess(args,0,value.encode()+ (b"\n" if value else b""),b"")
            @contextlib.contextmanager
            def fresh(parent):
                if mode=="unavailable":raise ValueError("new Docker engine is not empty")
                config=root/"containerd.toml";config.write_bytes(b"synthetic config proof only")
                doc={"kind":"gf3-private-containerd-effective-config/1","config_version":3 if mode=="ok-v3" else 4,
                     "root_state_endpoints_exact_private":mode!="global-proof","tcp_debug_metrics_cri_nri_disabled":mode!="listener-proof",
                     "config_sha256":n.digest(config.read_bytes()) if mode!="wrong-config" else "0"*64,
                     "effective_dump_sha256":"b"*64}
                if mode=="wrong-version":doc["config_version"]=2
                if mode=="extra-field":doc["unexpected"]="private source paths not allowed"
                if mode!="missing-proof":(root/"containerd-effective.json").write_bytes(actual_pub.canonical(doc))
                yield b,root/"secondary"
            st.enter_context(patch.object(n,"runtime_source",lambda:None))
            st.enter_context(patch.object(d,"publisher",lambda:types.SimpleNamespace(Daemon=Daemon,fresh_daemon=fresh,
                canonical_file=actual_pub.canonical_file,file_sha=actual_pub.file_sha)))
            st.enter_context(patch.object(d,"private_containerd_inventory",lambda *args:{"containerd_socket_distinct":True,"containerd_roots_distinct":True,"containerd_namespace_proven":True,"containerd_namespace_count":1,"containerd_objects":0}))
            if os.name=="nt":
                st.enter_context(patch.object(os,"O_NOFOLLOW",0,create=True))
                st.enter_context(patch.object(os,"O_CLOEXEC",0,create=True))
            path=root/"early-daemon.json"
            positive=mode in ("ok","ok-v3")
            if positive:d.early_clean_daemon(path)
            else:
                with self.assertRaises((ValueError,FileNotFoundError)):d.early_clean_daemon(path)
            data=json.loads(path.read_bytes());self.assertEqual(data["result"],"qualified" if positive else "refused")
            self.assertTrue(data["primary_nonempty"])
            if positive:
                self.assertEqual(data["secondary_image_rows"],0);self.assertEqual(data["secondary_containers"],0)
                self.assertTrue(data["primary_unchanged_during"] and data["primary_unchanged_after"])
                self.assertEqual(data["effective_containerd_config"]["config_version"],3 if mode=="ok-v3" else 4)
                self.assertEqual(data["effective_containerd_config"]["config_sha256"],n.digest((root/"containerd.toml").read_bytes()))
            if mode=="drift":self.assertFalse(data["primary_unchanged_after"])
            if mode in ("missing-proof","global-proof","listener-proof","wrong-config","wrong-version","extra-field"):
                self.assertTrue(data["primary_unchanged_after"]);self.assertNotIn("effective_containerd_config",data)
    def test_exact_ctr_namespace_and_no_global_endpoint_fallback(self):
        import stat
        with tempfile.TemporaryDirectory() as td:
            h=Path(td);sock=h/"docker.sock";ct=h/"ct.sock";root=h/"data"
            sock.touch();ct.touch()
            for z in (root,h/"ct-root",h/"ct-state"):z.mkdir()
            name="gf3-pub-"+"a"*12;seen=[];orig=Path.lstat;foreign=[False]
            def lstat(p,*a,**kw):
                if p==ct:return types.SimpleNamespace(st_mode=stat.S_IFSOCK|0o600)
                return orig(p,*a,**kw)
            def ctr(*args,**kw):
                self.assertEqual(args[:3],("/usr/bin/ctr","--address",str(ct)));seen.append(args[3:])
                if args[3:]==("namespaces","list","-q"):return (name+"\n"+name+"-plugins\n").encode()
                self.assertIn(args[4],(name,name+"-plugins"))
                if foreign[0] and args[-3:]==("images","ls","-q"):return b"unexpected\n"
                return b""
            with patch.object(Path,"lstat",lstat),patch.object(d.n,"cmd",side_effect=ctr):
                result=d.private_containerd_inventory(sock,root)
                self.assertEqual(result["containerd_objects"],0);self.assertEqual(result["containerd_namespace_count"],2);self.assertEqual(len(seen),5)
                foreign[0]=True
                with self.assertRaisesRegex(ValueError,"contain objects"):d.private_containerd_inventory(sock,root)
    def test_isolated_empty_secondary_and_stable_primary(self):self.exercise("ok")
    def test_v3_effective_config_positive(self):self.exercise("ok-v3")
    def test_effective_config_proof_refusals(self):
        for case in ("missing-proof","global-proof","listener-proof","wrong-config","wrong-version","extra-field"):
            with self.subTest(case=case):self.exercise(case)
    def test_shared_or_unavailable_secondary_refuses(self):
        for case in ("shared","unavailable","drift"):
            with self.subTest(case=case):self.exercise(case)

if __name__=="__main__":unittest.main(verbosity=2)
