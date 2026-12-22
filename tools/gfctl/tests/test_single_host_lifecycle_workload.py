"""Existing publisher signature and Linux process/OCI/schema evidence, never operation consent."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

if sys.platform=="linux":
    from gfctl.adapters import single_host_lifecycle_workload as w
    from gfctl.adapters import single_host_storage_images as si
    from gfctl.contracts import canonical
    from gfctl.core.release import JOBS, REPO, WORKFLOW, WORKFLOW_ID
    from gfctl.core import migrations as ef
    from gfctl.core.lab import Blocked

REV="a"*40
MID="20261219010101_CatalogFixture"
BOOT="11111111-2222-3333-4444-555555555555"


@unittest.skipUnless(sys.platform=="linux" and shutil.which("ssh-keygen"),"Linux/OpenSSH")
class Source(unittest.TestCase):
    def setUp(self):
        self.home=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.key=self.home/"id"
        subprocess.run(["/usr/bin/ssh-keygen","-q","-t","ed25519","-N","","-f",str(self.key)],check=True)
        pub=b" ".join(self.key.with_suffix(".pub").read_bytes().split()[:2])
        self.publisher=b'gf3-hook-publisher namespaces="gf3-same-host-managed-hooks-publisher-v1" '+pub+b"\n"
        self.trust=(w.PRINCIPAL+' namespaces="'+w.NS+'" ').encode()+pub+b"\n"
        chain=["sha256:"+"1"*64]
        cfg=canonical({"os":"linux","architecture":"amd64","rootfs":{"type":"layers","diff_ids":chain},
                       "config":{"Labels":{"org.opencontainers.image.revision":REV}}})
        form=canonical({"schemaVersion":2,"mediaType":si.MAN,"layers":[{"digest":"sha256:"+"2"*64,
            "size":49,"mediaType":si.OCI+"layer.v1.tar"}],
            "config":{"mediaType":si.CONFIG,"digest":si.sha(cfg),"size":len(cfg)}})
        self.image={"release":REV,"platform_digest":si.sha(form),"config_digest":si.sha(cfg),
                    "runtime_image_id":si.sha(cfg),"id_semantics":"config-id-match","rootfs_chain_sha256":si.sha(canonical(chain))}
        self.ci={"format":"gfctl-release-ci/1","repository":REPO,"head_repository":REPO,"ref":"refs/heads/PROD2",
                 "workflow":WORKFLOW,"workflow_id":WORKFLOW_ID,"event":"push","latest":True,"status":"completed",
                 "conclusion":"success","sha":REV,"run":501,"attempt":2,
                 "jobs":[{"name":n,"sha":REV,"run":501,"attempt":2,"status":"completed","conclusion":"success"}
                         for n in sorted(JOBS)]}
        self.catalog={"format":ef.FORMAT,"provider":ef.PROVIDER,"efVersion":"10.0.0",
                      "providerVersion":"10.0.0","nativeSqlite":"3.46","hasRuntimeSeed":False,
                      "migrations":[{"id":MID,"operations":[],"commands":[]}]}
        self.files={"configuration.json":cfg,"platform.json":form}
        self.q={**w.SPEC,"machine":"3"*64,"control_review":"4"*64,"issued":100,"expires":301,
                "source_tree":"f"*40,"image":self.image,"ci_run":501,"ci_attempt":2,
                "schema_sha256":"5"*64,"compose_sha256":"6"*64,"guard_sha256":"7"*64,
                "container":"8"*64,"nginx_id":"9"*64,"nginx_image":"sha256:"+"0"*64,
                "network_id":"e"*64,"data_inodes":[3,4,3,5]}
        self.seal()

    def seal(self, namespace=None):
        self.files["ci-proof.json"]=canonical(self.ci)
        self.files["compiled-ef.json"]=canonical(self.catalog)
        self.q["ci_sha256"]=w.sha(self.files["ci-proof.json"])
        self.q["compiled_ef_sha256"]=w.sha(self.files["compiled-ef.json"])
        self.files["source.json"]=canonical(self.q)
        self.files["source.json.sig"]=subprocess.run(
            ["/usr/bin/ssh-keygen","-q","-Y","sign","-n",namespace or w.NS,"-f",str(self.key),"-"],
            input=self.files["source.json"],stdout=subprocess.PIPE,check=True).stdout

    def checked(self,now=200):
        return w._signed_source("4"*64,blob=lambda name,cap:self.files[name],key=self.trust,publisher=self.publisher,now=now)

    def test_existing_signature_checks_exact_canonical_release_and_compiled_history(self):
        q, history, size, chain, _, _=self.checked()
        self.assertEqual(q,self.q)
        self.assertIs(q["write_authorized"],False)
        self.assertEqual(history,ef.history_stamp([MID]))
        self.assertEqual(size,len(self.files["platform.json"]))
        self.assertEqual(chain,["sha256:"+"1"*64])

    def test_refuses_cross_scope_mutation_claim_expired_or_witness_drift(self):
        self.seal(si.NS)
        with self.assertRaises(Blocked): self.checked()
        self.seal()
        with self.assertRaises(Blocked): self.checked(now=301)
        self.files["compiled-ef.json"]+=b" "
        with self.assertRaises(Blocked): self.checked()
        for field,value in (("write_authorized",True),("control_review","e"*64),("scope","disposable-lab-only")):
            with self.subTest(field=field):
                old=self.q[field];self.q[field]=value;self.seal()
                with self.assertRaises(Blocked): self.checked()
                self.q[field]=old
        self.seal(); self.files["configuration.json"]+=b" "
        with self.assertRaises(Blocked): self.checked()

    def test_no_laboratory_or_incomplete_ci_even_when_independently_signed(self):
        for key,value in (("ref","refs/heads/codex/gf3-test-case"),
                          ("event","workflow_dispatch"),("jobs",self.ci["jobs"][1:]),("latest",False)):
            with self.subTest(key=key):
                old=self.ci[key];self.ci[key]=value;self.seal()
                with self.assertRaises(Blocked): self.checked()
                self.ci[key]=old
        self.catalog["hasRuntimeSeed"]=True;self.seal()
        with self.assertRaises(Blocked): self.checked()

    def test_wrong_boot_or_missing_signed_inputs_never_reach_local_docker(self):
        # This is no injection option in the installed interface. A stand-in
        # only checks that the fixed producer fails before any Docker reader.
        before={"boot":BOOT,"container":"8"*64,"image":self.image["runtime_image_id"],"revision":REV,
                "mount_dev":3,"mount_ino":4,"db_dev":3,"db_ino":5,"restart_policy":"unless-stopped",
                "state":"running","started_at":"2026-12-22T13:00:00.123456789Z"}
        plan=w.native.review("restart","a"*32,before,now=100)
        control=Mock()
        control.boot_id.return_value="a1111111-2222-3333-4444-555555555555"
        with patch.object(w,"os",SimpleNamespace(getuid=lambda:0,geteuid=lambda:0)), \
                patch.object(w.native,"read_current",return_value=before), \
                patch.object(w.time,"time",return_value=200-20), patch.object(w,"trusted_file",side_effect=FileNotFoundError), \
                patch.object(w.images,"_projection") as docker:
            with self.assertRaises(Blocked): w.read_restart_workload(control,plan,before,"before",fds=(10,11))
            control.load.assert_not_called(); docker.assert_not_called()
            control.boot_id.return_value=BOOT
            control.load.return_value={"owner":"v2","active":None,"requests":{}}
            control.current_v2_ingress.return_value="e"*64
            with self.assertRaises(Blocked): w.read_restart_workload(control,plan,before,"before",fds=(10,11))
            docker.assert_not_called()


@unittest.skipUnless(sys.platform=="linux","typed Linux process metadata")
class Proc(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db=self.root/"SQLite.db";self.db.write_bytes(b"fixture")
        s=self.db.stat(); self.node={(os.major(s.st_dev),os.minor(s.st_dev),s.st_ino)}
        self.group=b"0::/system.slice/docker-"+b"8"*64+b".scope\n"
        self.proc=self.root/"proc"; self.proc.mkdir()
        self.add("111",self.group)
        self.enterContext(patch.object(w,"PROC",self.proc))

    def add(self,pid,group,flags=b"0100002"):
        p=self.proc/pid
        for d in ("fd","fdinfo","ns"): (p/d).mkdir(parents=True,exist_ok=True)
        (p/"stat").write_bytes(pid.encode()+b" (not a command) R "+b"1 "*18+b"12345 2\n")
        (p/"cgroup").write_bytes(group); (p/"maps").write_bytes(b"")
        (p/"fdinfo/3").write_bytes(b"pos:\t0\nflags:\t"+flags+b"\n")
        (p/"fd/3").symlink_to(self.db)
        (p/"ns/pid").symlink_to("pid:[11111]");(p/"ns/mnt").symlink_to("mnt:[55555]")
        return p

    def users(self):
        return w._exclusive_users(self.node,111,w._proc_identity(self.proc/"111"),time.monotonic()+3)

    def test_positive_writable_descriptor_and_foreign_host_process_refusal(self):
        self.assertEqual(self.users(),{111})
        self.add("222",b"0::/user.slice/not-docker\n",flags=b"0100000")
        with self.assertRaisesRegex(Blocked,"foreign host process"): self.users()

    def test_not_a_zombie_pid_or_a_read_only_sqlite_holder(self):
        info=self.proc/"111/fdinfo/3"
        info.write_bytes(b"pos:\t0\nflags:\t0100000\n")
        with self.assertRaisesRegex(Blocked,"no exact positive"): self.users()
        self.add("222",self.group)
        n=self.proc/"222/ns/mnt";n.unlink();n.symlink_to("mnt:[999999]")
        with self.assertRaisesRegex(Blocked,"foreign host process"): self.users()


if __name__=="__main__":
    unittest.main()
