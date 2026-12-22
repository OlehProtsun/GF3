"""Private same-host lab. Genuine double-purpose OpenSSH signatures, real files/GF-style WAL/leases; no production."""
from contextlib import closing
from copy import deepcopy
import hashlib
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import unittest
from unittest.mock import patch
import test_gf3_same_host_control as base
sys.path.insert(0,str(Path(__file__).resolve().parents[3]/"tools/gfctl"))
from gfctl.core.migrations import schema_stamp,history_stamp,read_history
c=base.c
r=base.load("managed_profile_release","gf3_release.py") if sys.platform=="linux" else None


@unittest.skipUnless(c and Path("/usr/bin/ssh-keygen").is_file(),"Linux/OpenSSH")
class Profile(unittest.TestCase):
    setUp=base.ControlTest.setUp
    write_private=staticmethod(base.ControlTest.write_private)
    plan=base.ControlTest.plan
    switch=base.ControlTest.switch
    enter_v2=base.ControlTest.enter_v2
    begin=base.ControlTest.begin
    def mkdir(self,*names):
        p=self.root.joinpath(*names);p.mkdir(mode=0o700,parents=True,exist_ok=True);return p
    def enroll(self):
        self.enter_v2(); self.plan_d=self.plan("deploy",2,base.TARGET)
        self.req=self.plan_d["request"]; self.fds=self.enterContext(self.control.app_locks()); self.begin(self.plan_d,*self.fds)
        self.reg=self.mkdir("site"); self.trust=self.mkdir("trust")
        self.before="c"*40; self.db=self.mkdir("volumes","gf3-data","_data")/"SQLite.db"
        self.cn=sqlite3.connect(self.db);self.addCleanup(self.cn.close)
        self.cn.execute("PRAGMA journal_mode=WAL")
        self.cn.executescript('CREATE TABLE "__EFMigrationsHistory" (MigrationId TEXT PRIMARY KEY,ProductVersion TEXT);'
            'CREATE TABLE words (t TEXT); INSERT INTO words VALUES ("kept");'
            'INSERT INTO "__EFMigrationsHistory" VALUES ("20261222000000_Change","10.0.0");')
        self.cn.commit(); self.gen=self.reg/"enrolled-generation"; self.stamp=self.reg/"enrolled-volume"
        self.marker=self.db.parent/".gfctl-volume-id"; self.gen.write_bytes(b"v2\n"); self.stamp.write_bytes(b"9"*32+b"\n")
        self.marker.write_bytes(self.stamp.read_bytes())
        for p in (self.gen,self.stamp,self.marker): p.chmod(0o644)
        self.same=c._startup_catalog(self.db)
        self.assertEqual(self.same,(schema_stamp(self.cn),history_stamp(read_history(self.cn))))
        self.q={"kind":"gf3-startup-observed-qualification/1","before":self.before,"target":base.TARGET,"before_schema":self.same[0],
            "expected_schema":self.same[0],"before_history":self.same[1],"expected_history":self.same[1],
            "normal":"observed-existing-enrolled-volume-verify-only","release_tree":"f"*40,"release_image_id":"sha256:"+"e"*64,
            "platform_digest":"sha256:"+"f"*64,"config_digest":"sha256:"+"e"*64,"id_semantics":"config-id-match",
            "rootfs_sha256":hashlib.sha256(c.canonical(["sha256:"+"7"*64])).hexdigest()}
        def node(p): x=p.lstat();return [x.st_dev,x.st_ino]
        self.doc={"kind":c.STARTUP_NS+"/1","scope":c.STARTUP_SCOPE,"machine_sha256":hashlib.sha256(("gf3-same-host-release-v1:"+"b"*32).encode()).hexdigest(),
            "boot":base.BOOT,"owner":"v2","generation":1,"review":self.control.load()["review"],"before":self.before,"target":base.TARGET,
            "volume":"gf3-data","before_schema":self.same[0],"expected_schema":self.same[0],"before_history":self.same[1],"expected_history":self.same[1],
            "stamp_sha256":hashlib.sha256(b"9"*32).hexdigest(),"qualification_sha256":"0"*64,"volume_uid":self.uid,
            "volume_inode":node(self.db.parent),"database_inode":node(self.db),"marker_inode":node(self.marker),
            "generation_file_inode":node(self.gen),"volume_file_inode":node(self.stamp),"issued":self.now-1,"expires":self.now+300}
        self.signers={}
        for role,specific,pr,ns in (("site","startup-profile",c.STARTUP_ID,c.STARTUP_NS),
            ("publisher","startup-qualification","gf3-managed-startup-publisher","gf3-single-host-startup-qualification-v1")):
            key=self.root/("test-"+role)
            subprocess.run(["ssh-keygen","-q","-t","ed25519","-N","","-f",str(key)],check=True)
            pub=" ".join(key.with_suffix(".pub").read_text().split()[:2])
            (self.trust/role).write_text(f'gf3-hook-{role} namespaces="gf3-same-host-managed-hooks-{role}-v1" {pub}\n')
            (self.trust/specific).write_text(f'{pr} namespaces="{ns}" {pub}\n')
            self.signers[role]=(key,ns)
        self.seal()
    def sign(self,file,role,ns=None):
        sig=Path(str(file)+".sig")
        if sig.exists():sig.unlink()
        key,namespace=self.signers[role]
        subprocess.run(["ssh-keygen","-q","-Y","sign","-n",ns or namespace,"-f",str(key),str(file)],check=True)
    def seal(self,wrong_ns=None):
        p=self.reg/"qualification.json";self.write_private(p,self.q);self.sign(p,"publisher")
        self.doc["qualification_sha256"]=hashlib.sha256(p.read_bytes()).hexdigest()
        p=self.reg/"profile.json"; self.write_private(p,self.doc);self.sign(p,"site",wrong_ns)
    def read(self,stage="before"):
        return c.read_startup_site(self.control,self.req,base.TARGET,self.db,"gf3-data",fds=self.fds,
            before=self.before,stage=stage,root=self.reg,key=self.trust/"startup-profile",fixed_db=self.db)
    def config(self):
        return {"services":{"gf3-app":{"environment":{"DatabaseStartup__RequireExistingDatabase":"true",
            "DatabaseStartup__BackupBeforeMigrate":"true","ConnectionStrings__Default":"Data Source=/data/SQLite.db",
            "GF3_CONNECTION_STRING":"Data Source=/data/SQLite.db"},"volumes":[{"type":"volume","source":"gf3-data","target":"/data"}]}}}
    def test_signed_exact_two_readonly_noncreating_binds_and_legacy_one_mount(self):
        self.enroll(); profile=self.read(); a=self.config(); legacy=deepcopy(a)
        r.check_startup_mounts(legacy["services"]["gf3-app"],None)
        r.project_startup(a,profile); app=a["services"]["gf3-app"]; r.check_startup_mounts(app,profile)
        self.assertEqual(app["volumes"][1:],r.startup_binds())
        self.assertEqual(app["environment"]["DatabaseStartup__ExpectedSchemaSha256"],schema_stamp(self.cn))
        with self.assertRaises(r.ReleaseError):r.check_startup_mounts(app,None)
        for change in ({"source":"/tmp/elsewhere"},{"read_only":False},{"bind":{"create_host_path":True}},{"target":"/etc/passwd"}):
            tam=deepcopy(app);tam["volumes"][1].update(change)
            with self.assertRaises(r.ReleaseError):r.check_startup_mounts(tam,profile)
        with self.assertRaises(r.ReleaseError):r.project_startup(a,profile)
        self.assertEqual(self.cn.execute("SELECT * FROM words").fetchall(),[("kept",)])
        self.assertEqual(set(self.reg.iterdir()),{self.gen,self.stamp,*(self.reg/p for p in (
            "profile.json","profile.json.sig","qualification.json","qualification.json.sig"))})
    def test_physical_marker_identity_schema_and_site_release_authorities_are_independent(self):
        self.enroll(); self.seal(wrong_ns="wrong-namespace")
        with self.assertRaises(c.Refused):self.read()
        self.seal(); self.sign(self.reg/"qualification.json","site",ns="gf3-single-host-startup-qualification-v1")
        with self.assertRaises(c.Refused):self.read()
        self.seal(); self.marker.rename(self.marker.with_name("old-marker")); self.marker.write_bytes(b"9"*32+b"\n")
        with self.assertRaises(c.Refused):self.read()
        self.marker.unlink(); self.marker.with_name("old-marker").rename(self.marker)
        with self.cn:self.cn.execute("CREATE TABLE surprise (n)")
        with self.assertRaisesRegex(c.Refused,"schema/EF"):self.read()
    def test_reboot_wrong_generation_expiry_and_revocation_are_not_writable(self):
        self.enroll()
        for k,v in (("boot","22222222-2222-3333-4444-555555555555"),("generation",3),("before","d"*40),
                    ("target","f"*40),("expires",self.now-1)):
            old=self.doc[k]; self.doc[k]=v; self.seal()
            with self.assertRaises(c.Refused): self.read()
            self.doc[k]=old
        self.seal(); self.control.ingress=lambda:"f"*64
        with self.assertRaises(c.Refused):self.read()
    def test_runtime_accepts_only_qualified_immutable_image_and_never_any_extra_mount(self):
        self.enroll();p=self.read(); samples={k:k for k in ("Id",)}
        samples={"Id":p["release_image_id"],"Os":"linux","Architecture":"amd64","Config":{"Labels":{"org.opencontainers.image.revision":p["target"]}},
             "RootFS":{"Type":"layers","Layers":["sha256:"+"7"*64]},"RepoDigests":["local/verified@"+p["platform_digest"]]}
        with patch.object(r,"docker_json",return_value=[samples]):r.verify_profile_image(p)
        with patch.object(r,"docker_json",return_value=[{**samples,"RepoDigests":[] }]):
            with self.assertRaises(r.ReleaseError):r.verify_profile_image(p)
        app={"Image":p["release_image_id"],"Mounts":[{"Destination":"/data","Type":"volume","Name":"gf3-data"},
             *[{"Destination":v["target"],"Type":"bind","RW":False,"Source":v["source"]} for v in r.startup_binds()]]}
        self.assertEqual(r.checked_data_mount(app,p)["Destination"],"/data")
        app["Mounts"][1]["RW"]=True
        with self.assertRaises(r.ReleaseError):r.checked_data_mount(app,p)
        with self.assertRaises(r.ReleaseError):r.checked_data_mount(app,None)
    def test_scoped_real_preflight_to_stage_rejects_unqualified_then_uses_exact_local_image(self):
        from types import SimpleNamespace
        self.enroll()
        scope=SimpleNamespace(REQ_ENV=c.REQ_ENV,FD_ENV=c.FD_ENV,read_startup_site=
            lambda ctl,req,target,db,vol,**kwargs:c.read_startup_site(ctl,req,target,db,vol,root=self.reg,
                key=self.trust/"startup-profile",fixed_db=self.db,**kwargs))
        git=lambda *a:self.q["release_tree"] if a[-1].endswith("^{tree}") else self.before
        cfg=self.config(); cfg["services"]["nginx"]={}; cfg["networks"]={}; cfg["volumes"]={}
        folder=self.mkdir("site-stage"); work=self.mkdir("workspace");(work/"deploy").mkdir()
        (work/"deploy/.env").write_text("PRIVATE_TEST_FIXTURE_ONLY=1")
        template=self.root/"template"; template.write_text("test-only")
        sources={r.TEMPLATE:{"source":str(template)},r.GEO:{"source":str(self.root)},r.LOG:{"source":str(self.root)}}
        values={"Id":self.q["release_image_id"],"Os":"linux","Architecture":"amd64","Config":{"Labels":{"org.opencontainers.image.revision":self.q["target"]}},
            "RootFS":{"Type":"layers","Layers":["sha256:"+"7"*64]},"RepoDigests":["local/verified@"+self.q["platform_digest"]]}
        def validate(scope_config, cidr, vol, **kw):
            self.assertEqual(vol,"gf3-data"); r.check_startup_mounts(scope_config["services"]["gf3-app"],kw["managed"])
            self.assertEqual(kw["managed"]["schema"],self.same[0])
            return deepcopy(sources)
        with patch.object(r,"STARTUP_ROOT",self.reg),patch.object(r,"maintenance_database",return_value=self.db),patch.object(r,"git",side_effect=git),\
            patch.object(r,"docker_json",return_value=[values]),patch.object(r,"render",side_effect=lambda _:deepcopy(cfg)),\
            patch.object(r,"validate",side_effect=validate),patch.object(r,"command",return_value="") as command,patch.object(r,"nginx_test"),\
            patch.object(r,"safe_path"),patch.object(r,"verify_ipv6"),patch.object(r,"verify_ssh_and_certbot"),patch.object(r,"verify_tooling"),\
            patch.object(r,"verified_checkout"),patch.object(r,"check_git_target"),patch.object(r,"check_git_write_ready"):
            args=SimpleNamespace(action="deploy",sha=base.TARGET)
            env={c.REQ_ENV:self.req,c.FD_ENV:str(self.fds[0])}
            self.assertIsNone(r.startup_proof())
            with r.startup_scope(scope,self.control,args,self.fds[1],env):
                # Full stock preflight uses actual profile projection; the network/git IO is fixture-scoped.
                with patch.object(r,"git",side_effect=lambda *v:base.TARGET if v[-1]=="refs/remotes/origin/PROD2" else git(*v)):
                    r.preflight(work,base.TARGET,("network","10.20.0.0/24","gf3-data"))
                staged=r.stage_bundle(folder,work,"10.20.0.0/24","gf3-data","nginx@sha256:"+"1"*64,"unqualified-tag",build=True)
                observed=base.json.loads((staged/"compose.json").read_text())
                app=observed["services"]["gf3-app"]
                self.assertEqual(app["image"],self.q["release_image_id"]);self.assertEqual(app["volumes"][1:],r.startup_binds())
                self.assertFalse(any(c.args[:2]==("docker","build") for c in command.call_args_list))
                self.assertFalse(any(c.args[:2]==("docker","pull") for c in command.call_args_list))
                self.marker.rename(self.marker.with_name("temporarily-missing"))
                with self.assertRaises((ValueError,OSError,r.ReleaseError)):r.startup_proof()
                self.assertFalse(self.marker.exists(),"profile reader must never create a missing marker")
            self.assertIsNone(r.startup_proof(),"scope cannot leak into v1 calls, another operation or a receipt")
