"""Policy, packaging and actual Linux file-transaction tests; system facts are labeled synthetic."""
import hashlib
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(SRC), str(SRC.parent / "gfctl")]
import build
import observer
import compatibility as compat
import placement
from gfctl.contracts import canonical, digest

H = "a"*64
S = "b"*40
NOW = 1829999990


def facts():
    return {"host":{"machine":H,"boot":"c"*64},"checkout":S,
            "active":{"sha":S,"manifest_sha256":"d"*64,"guard_marker":True},
            "app":{"container":"c"*64,"image":"sha256:"+"d"*64,"state":"running","health":"healthy"},
            "db_epoch":"8"*64,"guard":{k:{"sha256":v, "active":True,"enabled":True} for k,v in compat.V1_UNITS.items()},
            "menu":{"placement":"system","sha256":compat.V1_MENUS[0]}, "capacity":{p:"sufficient" for p in compat.MOUNTS},
            "helpers":dict(compat.V1_HELPERS),"proxy":{"approved_repo_digest":"nginx@sha256:"+H},
            "maintenance_clear":True}


def receipt():
    return {"kind":"gf3-v1-observations-v1","binding":digest(facts()),"issued":NOW-10,
            "expires":NOW+100,"schema":"20261219160000_AddEmployeeHeroThemes","writer":"v1-only",
            "backup":"lab-test-copy","restore_tested":True,"proxy_tls_health":True,"backup_time":NOW-300}


class EvidencePolicy(unittest.TestCase):
    def witness(self,data, f=None):
        with patch.object(observer,"signature"),patch.object(observer,"small",return_value=canonical(data)):
            return observer.witness(f or facts(),Path("/fixture/observations"),NOW)

    def test_exact_snapshot(self):
        self.assertEqual(self.witness(receipt())["schema"], "20261219160000_AddEmployeeHeroThemes")

    def test_drifted_observation(self):
        f=facts(); f["app"]["container"]="e"*64
        with self.assertRaisesRegex(observer.Blocked,"match this host"):
            self.witness(receipt(),f)

    def test_prior_backup_is_not_restore_proof(self):
        d=receipt();d["restore_tested"]=False
        with self.assertRaisesRegex(observer.Blocked,"restore evidence"): self.witness(d)

    def test_multiwriter_receipt_refused(self):
        d=receipt();d["writer"]="unknown"
        with self.assertRaisesRegex(observer.Blocked,"single-writer"): self.witness(d)

    def test_stale_backup(self):
        d=receipt();d["backup_time"]=NOW-7201
        with self.assertRaisesRegex(observer.Blocked,"stale"): self.witness(d)

    def test_expired_attestation(self):
        d=receipt();d["expires"]=NOW
        with self.assertRaisesRegex(observer.Blocked,"stale"): self.witness(d)

    def test_long_or_future_receipt(self):
        for k,v in (("expires",NOW+310),("issued",NOW+1),("backup_time",NOW+1),("backup_time",True)):
            with self.subTest(k=k,v=v):
                d=receipt();d[k]=v
                with self.assertRaisesRegex(observer.Blocked,"stale"):self.witness(d)

    def test_witness_not_extensible_via_arbitrary_fields(self):
        d=receipt();d["privileged"]=True
        with self.assertRaisesRegex(observer.Blocked,"fields"): self.witness(d)

    def test_unsigned_refused(self):
        with patch.object(observer,"signature",side_effect=observer.Blocked("independent signature")):
            with self.assertRaisesRegex(observer.Blocked,"signature"):observer.witness(facts(),Path("/f"),NOW)

    def test_incomplete_or_unhealthy_baseline_never_authorizes(self):
        for kind in ("missing","wrong-sha","unhealthy","paused","guard","active-transaction","helper"):
            with self.subTest(kind=kind):
                f=facts()
                if kind=="missing":f["host"]=None
                if kind=="wrong-sha":f["checkout"]="f"*40
                if kind=="unhealthy":f["app"]["health"]="starting"
                if kind=="paused":f["app"]["state"]="paused"
                if kind=="guard":f["guard"]=None
                if kind=="active-transaction":f["maintenance_clear"]=False
                if kind=="helper":f["helpers"]["gf3_release.py"]=None
                with self.assertRaisesRegex(observer.Blocked,"v1 host"):observer.check_baseline(f)

    def test_no_unknown_operation_or_unbounded_consent(self):
        for name,expiry in (("gf3-deploy",NOW+30),("place",NOW+121),("place",NOW)):
            with self.assertRaises(observer.Blocked):
                placement.plan(name,Path("p"),Path("w"),expiry,NOW)

    def test_v1_qualification_requires_all_reviewed_identities(self):
        for name in ("menu-hash","helper-hash","unit-hash","timer-disabled","marker","proxy","disk","inode"):
            with self.subTest(name=name):
                f=facts()
                if name=="menu-hash": f["menu"]["sha256"]="9"*64
                if name=="helper-hash":f["helpers"]["gf3_prepare_release.py"]="9"*64
                if name=="unit-hash":f["guard"]["gf3-guard.service"]["sha256"]="9"*64
                if name=="timer-disabled":f["guard"]["gf3-guard.timer"]["enabled"]=False
                if name=="marker":f["active"]["guard_marker"]=False
                if name=="proxy":f["proxy"]=None
                if name in ("disk","inode"):f["capacity"]["/opt"]="below-reserve"
                self.assertTrue(compat.blockers(f))
                with self.assertRaisesRegex(observer.Blocked,"qualification incomplete"):observer.check_baseline(f)
        self.assertEqual(compat.blockers(facts()),[])

    def test_capacity_binds_class_not_normal_free_space_fluctuation(self):
        from types import SimpleNamespace
        def value(byte_count,inodes):
            return SimpleNamespace(f_bavail=byte_count//4096,f_frsize=4096,f_favail=inodes)
        for x,y,expected in ((compat.RESERVE_BYTES,5000,"sufficient"),(compat.RESERVE_BYTES+4096,6000,"sufficient"),
                             (compat.RESERVE_BYTES-4096,5000,"below-reserve"),(compat.RESERVE_BYTES,4095,"below-reserve")):
            with patch.object(compat.os,"statvfs",return_value=value(x,y),create=True):
                self.assertEqual(set(compat.capacities().values()),{expected})
                self.assertEqual(compat.capacities(details=True)["/opt"]["available_bytes"],x)

    def test_independent_proxy_health_mandatory(self):
        d=receipt();d["proxy_tls_health"]=False
        with self.assertRaisesRegex(observer.Blocked,"HTTPS health"):self.witness(d)

    def test_unavailable_or_mismatched_runtime_nginx_pin(self):
        pin=b"NGINX_IMAGE=nginx@sha256:"+H.encode()
        response=H+"|sha256:"+H+"|running|gf3|nginx"
        with patch.object(observer,"small",return_value=pin),patch.object(observer,"fixed",side_effect=[response,"sha256:"+"b"*64]):
            with self.assertRaisesRegex(observer.Blocked,"pinned image"):compat.proxy()
        with patch.object(observer,"small",return_value=pin+b"\n"+pin):
            with self.assertRaisesRegex(observer.Blocked,"duplicate"):compat.proxy()


    def test_exact_v1_compose_identity(self):
        def read(args):
            if "systemctl" in args[0]:return "active"
            if "inspect" in args:
                self.assertEqual(args[-1],"gf3-gf3-app-1")
                return H+"|sha256:"+H+"|running|healthy|gf3|gf3-app|volume:gf3-data:/var/lib/docker/volumes/gf3-data/_data:true;"
            self.assertEqual(args[-1],"volume=gf3-data")
            return H
        with patch.object(observer,"fixed",read):
            self.assertEqual(observer.app_identity()["volume"],"gf3-data")

    def test_conflicting_running_volume_consumer(self):
        rows=["active",H+"|sha256:"+H+"|running|healthy|gf3|gf3-app|volume:gf3-data:/var/lib/docker/volumes/gf3-data/_data:true;",H+"\n"+"b"*64]
        with patch.object(observer,"fixed",side_effect=rows),self.assertRaisesRegex(observer.Blocked,"volume consumer"):
            observer.app_identity()

    def test_unrelated_mount_declined(self):
        rows=["active",H+"|sha256:"+H+"|running|healthy|gf3|gf3-app|volume:gf3-data:/unexpected/data:true;"]
        with patch.object(observer,"fixed",side_effect=rows),self.assertRaisesRegex(observer.Blocked,"volume path"):
            observer.app_identity()

    def test_new_database_epoch_invalidates_prior_attestation(self):
        f=facts();f["db_epoch"]="c"*64
        with self.assertRaisesRegex(observer.Blocked,"match this host"):self.witness(receipt(),f)


    def test_unknown_docker_does_not_contact_socket(self):
        calls=[]
        def fixed(args):
            calls.append(args[0])
            return "inactive"
        with patch.object(observer,"fixed",fixed),self.assertRaisesRegex(observer.Blocked,"not active"):
            observer.app_identity()
        self.assertEqual(calls,["/usr/bin/systemctl"])


@unittest.skipUnless(sys.platform=="linux" and os.geteuid()==0, "root filesystem transaction tests run in disposable Linux only")
class RealFilesystem(unittest.TestCase):
    """Actual package bytes, Ed25519 verification, fsync, flock, generations and rollback.
    The host facts and signed observation claims in this test are synthetic, NOT a v1 analogue.
    """
    def setUp(self):
        if not Path("/usr/bin/openssl").is_file(): self.skipTest("native OpenSSL absent")
        self.tmp=tempfile.TemporaryDirectory(prefix="gf3-observer-test-",dir="/root")
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()
        self.home=self.root/"placed";self.trust=self.root/"trust";self.trust.mkdir()
        for module in (observer,placement):
            for field,value in (("HOME",self.home),("TRUST",self.trust)):
                m=patch.object(module,field,value);m.start();self.addCleanup(m.stop)
        m=patch.object(placement,"inventory",side_effect=facts);m.start();self.addCleanup(m.stop)
        m=patch("time.time",return_value=NOW);m.start();self.addCleanup(m.stop)
        for k in ("release","observations"):
            self.ssl("genpkey","-algorithm","ED25519","-out",self.root/(k+".key"))
            self.ssl("pkey","-in",self.root/(k+".key"),"-pubout","-out",self.trust/(k+".pem"))
        self.one=self.root/"one.pyz"; self.two=self.root/"two.pyz"; self.w=self.root/"observation.json"
        # Full over-the-wire package qualification is separate; these are payloads for storage semantics only.
        for path,body,key in ((self.one,b"observer-fixture-one","release"),
                              (self.two,b"observer-fixture-two","release"),(self.w,canonical(receipt()),"observations")):
            self.sign(path,body,key)
    def ssl(self,*args):
        subprocess.run(["/usr/bin/openssl",*map(str,args)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    def sign(self,path,data,key):
        path.write_bytes(data)
        self.ssl("pkeyutl","-sign","-rawin","-inkey",self.root/(key+".key"),"-in",path,"-out",str(path)+".sig")
    def plan(self, action="place", package=None):
        return placement.plan(action,package or self.one,self.w,NOW+60,NOW)[0]
    def run_action(self,action="place",package=None):
        return placement.apply(action,package or self.one,self.w,NOW+60,digest(self.plan(action,package)))
    def test_clean_plan_has_zero_writes(self):
        before={p.name:(p.stat().st_size,p.stat().st_mtime_ns) for p in self.root.iterdir()}
        self.assertEqual(self.plan(),self.plan())
        self.assertEqual(before,{p.name:(p.stat().st_size,p.stat().st_mtime_ns) for p in self.root.iterdir()})
        self.assertFalse(self.home.exists())
    def test_install_register_upgrade_then_rollback_tool_only(self):
        self.assertEqual(self.run_action()["result"],"TOOL_ONLY_APPLIED")
        gen,_=placement.current()
        self.assertEqual(self.run_action()["result"],"NO_CHANGE");self.assertEqual(placement.current()[0],gen)
        self.run_action("register-observer");self.assertEqual(placement.current()[1]["registered"],H)
        self.run_action("place",self.two);self.assertIsNone(placement.current()[1]["registered"])
        self.assertEqual((self.home/"current"/placement.PKG).read_bytes(),self.two.read_bytes())
        self.run_action("tool-rollback",self.two)
        self.assertEqual((self.home/"current"/placement.PKG).read_bytes(),self.one.read_bytes())
        self.run_action("withdraw-observer")
        self.assertFalse((self.home/"current"/placement.PKG).exists())
        self.assertEqual(self.run_action("withdraw-observer")["result"],"NO_CHANGE")
    def test_invalid_confirmation_does_not_create_dir(self):
        with self.assertRaisesRegex(observer.Blocked,"reviewed plan"):
            placement.apply("place",self.one,self.w,NOW+60,"e"*64)
        self.assertFalse(self.home.exists())
    def test_changed_witness_cancels_confirmation(self):
        token=digest(self.plan())
        r=receipt(); r["schema"]="20261220170000_SyntheticNext"
        self.sign(self.w,canonical(r),"observations")
        with self.assertRaisesRegex(observer.Blocked,"reviewed plan"):placement.apply("place",self.one,self.w,NOW+60,token)
        self.assertFalse(self.home.exists())
    def test_collapsed_signing_roles_refused(self):
        self.trust.joinpath("observations.pem").write_bytes(self.trust.joinpath("release.pem").read_bytes())
        self.sign(self.w,canonical(receipt()),"release")
        with self.assertRaisesRegex(observer.Blocked,"separate release"):
            self.plan()
        self.assertFalse(self.home.exists())


    def test_key_rotation_cancels_confirmation(self):
        token=digest(self.plan())
        self.ssl("genpkey","-algorithm","ED25519","-out",self.root/"release.key")
        self.ssl("pkey","-in",self.root/"release.key","-pubout","-out",self.trust/"release.pem")
        self.sign(self.one,self.one.read_bytes(),"release")
        with self.assertRaisesRegex(observer.Blocked,"reviewed plan"):
            placement.apply("place",self.one,self.w,NOW+60,token)
    def test_broken_previous_or_signature_never_activates(self):
        self.run_action();self.run_action("place",self.two)
        g,s=placement.current()
        p=self.home/s["previous"]/placement.PKG
        p.write_bytes(b"fixture with accidental corruption")
        with self.assertRaisesRegex(observer.Blocked,"signature"):self.plan("tool-rollback",self.two)
        self.assertEqual(placement.current()[0],g)
    def test_unsigned_download_not_placed(self):
        self.two.write_bytes(b"changed payload")
        with self.assertRaisesRegex(observer.Blocked,"signature"):self.plan("place",self.two)
        self.assertFalse(self.home.exists())
    def test_unrelated_tree_preserved(self):
        self.home.mkdir();p=self.home/"existing.txt";p.write_text("unchanged")
        with self.assertRaisesRegex(observer.Blocked,"unknown observer placement"): self.plan()
        self.assertEqual(p.read_text(),"unchanged")
    def test_interruption_after_staging_preserves_previous(self):
        self.run_action();g,_=placement.current()
        token=digest(self.plan("place",self.two))
        with patch.object(placement.os,"replace",side_effect=OSError("planned fixture interruption")):
            with self.assertRaises(OSError): placement.apply("place",self.two,self.w,NOW+60,token)
        self.assertEqual(placement.current()[0],g)
        self.assertEqual((self.home/"current"/placement.PKG).read_bytes(),self.one.read_bytes())
        self.assertEqual(placement.apply("place",self.two,self.w,NOW+60,token)["result"],"TOOL_ONLY_APPLIED")
    def test_placement_lock_serializes_two_clients(self):
        import fcntl
        self.run_action()
        fd=os.open(self.home,os.O_RDONLY|os.O_DIRECTORY)
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.assertRaisesRegex(observer.Blocked,"another observer"):
                self.run_action("place",self.two)
        finally:os.close(fd)


if __name__=="__main__":
    unittest.main()
