"""Public host CLI regression: run the real entry point; no fixture stands in for a VM cutover."""
import copy
from datetime import datetime, timedelta, timezone
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from gfctl.adapters import qualified_hosts as bridge
from gfctl.cli import execute, parser
from gfctl.cli.host_flow import check_approval, make, review_digest
from gfctl.contracts import validate
from gfctl.core.host_schema import SCENARIOS
from gfctl.core.lab import Blocked, Dependency, Recovery

ROOT = Path(__file__).resolve().parents[1]


def public(*args, stdin=""):
    p = subprocess.run([sys.executable, "-B", "-m", "gfctl", *args, "--json"],
                       input=stdin, text=True, capture_output=True, timeout=15,
                       cwd=ROOT, env={**os.environ,"PYTHONPATH":str(ROOT),"PYTHONDONTWRITEBYTECODE":"1"})
    return p.returncode, json.loads(p.stdout), p.stderr


def sample(host):
    x = "1" if host=="lab-a" else "2"
    return dict(kind="gfctl-disposable-vm",host=host,uuid=x*8+"-"+x*4+"-"+x*4+"-"+x*4+"-"+x*12,
                run=x*32,independent_console=True,block_external_egress=True,delivery_sinks="loopback-only",
                port=55110+int(x),ssh_user="gfctl-lab",host_key="ssh-ed25519 "+("A" if x=="1" else "B")*64,
                image_digest="sha256:"+"d"*64,policy_rc_sha256="b"*64,controller_sha256="a"*64,
                expires_at=(datetime.now(timezone.utc)+timedelta(minutes=20)).isoformat(),
                artifacts=[{"name":n,"sha256":"d"*64} for n in
                           ("gfctl-wheelhouse.tar","gfctl-guard.py","lab-tls.crt","lab-tls.key","installed-manifest.json")],
                installation_id="12345678-2222-2222-2222-"+x*12,volume_id="vol-"+x*32,
                backup_manifest_sha256="3"*64,host_driver_sha256="4"*64,fence_authority="fence-"+"e"*32)


class PublicHostEntry(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        self.proofs={h:sample(h) for h in ("lab-a","lab-b")}
        for h in self.proofs:
            (self.root/h).mkdir(mode=0o700)
            self.write(h)

    def write(self,h):
        p=self.root/h/"proof.json"
        p.write_text(json.dumps(self.proofs[h]),encoding="utf-8")
        p.chmod(0o600)

    def move(self):
        return ["migrate","--from","lab-a","--to","lab-b","--controller-dir",str(self.root)]

    def test_bootstrap_lookup_never_dispatches_or_releases_an_uncertain_writer(self):
        from gfctl.core import install_attempt
        from unittest.mock import Mock
        args=["bootstrap","--host","lab-a","--controller-dir",str(self.root),"--request-id","first"]
        code,doc,_=public(*args)
        self.assertEqual((code,doc["request_id"],doc["host"],doc["state"],doc["writer_status"]),
                         (7,"first","lab-a","UNKNOWN","not inferred"))
        self.assertFalse((self.root/"host-requests.sqlite").exists())
        detail={"stage":"verify-peers","event":"failed","rc":3,"unit":None,"reason":"peer-lock"}
        run=Mock(side_effect=install_attempt.AttemptFailure(detail))
        with self.assertRaises(Recovery):bridge.once(self.root,"first","a"*64,["lab-a"],lambda:None,run)
        for _ in range(2):
            code,doc,_=public(*args)
            self.assertEqual((code,doc["state"],doc["diagnostic"],doc["locked_hosts"]),(6,"RECOVERY_REQUIRED",detail,["lab-a"]))
        with self.assertRaises(Blocked):bridge.once(self.root,"second","b"*64,["lab-a"],lambda:None,run)
        run.assert_called_once()

    def test_bootstrap_lookup_verifies_original_terminal_scope(self):
        proof=self.proofs["lab-a"]
        receipt=dict(host_id="lab-a",run_id=proof["run"],installation_id=proof["installation_id"],
            volume_id=proof["volume_id"],image_digest=proof["image_digest"],service="gfctl-lab.socket",
            generation="v2",approved_plan_sha256="a"*64,status="installed",private_healthy=True,proxy_healthy=True,container_id="b"*64)
        bridge.once(self.root,"done","a"*64,["lab-a"],lambda:None,lambda:receipt)
        args=["bootstrap","--host","lab-a","--controller-dir",str(self.root),"--request-id","done"]
        code,doc,_=public(*args)
        self.assertEqual((code,doc["state"],doc["receipt"]),(0,"VERIFIED_COMPLETED",receipt))
        proof["volume_id"]="vol-"+"c"*32;self.write("lab-a")
        self.assertNotEqual(public(*args)[0],0)

    def test_historical_bootstrap_reads_exact_binding_after_expiry_without_authorizing_apply(self):
        proof=self.proofs["lab-a"]
        proof["expires_at"]=(datetime.now(timezone.utc)-timedelta(seconds=30)).isoformat()
        self.write("lab-a")
        receipt=dict(host_id="lab-a",run_id=proof["run"],installation_id=proof["installation_id"],
            volume_id=proof["volume_id"],image_digest=proof["image_digest"],service="gfctl-lab.socket",
            generation="v2",approved_plan_sha256="a"*64,status="installed",private_healthy=True,proxy_healthy=True,container_id="b"*64)
        bridge.once(self.root,"prior","a"*64,["lab-a"],lambda:None,lambda:receipt,
                    bootstrap_binding=("lab-a","new",bridge.digest(proof)))
        result=bridge.bootstrap_status(self.root,"prior","lab-a","new")
        self.assertEqual((result["receipt"],result["writer_status"]),(receipt,"not inferred"))
        with self.assertRaises(Blocked):bridge.load_receipt(bridge.source_controller(),self.root,"lab-a","new")
        proof["host_key"]="ssh-ed25519 "+"C"*64;self.write("lab-a")
        with self.assertRaises(Recovery):bridge.bootstrap_status(self.root,"prior","lab-a","new")

    def test_readonly_attach_to_original_two_table_ledger(self):
        import sqlite3
        from contextlib import closing
        path=self.root/"host-requests.sqlite"
        with closing(sqlite3.connect(path)) as db:
            db.executescript("CREATE TABLE operations (id TEXT PRIMARY KEY, digest TEXT, result TEXT);"
                             "CREATE TABLE active_hosts (host TEXT PRIMARY KEY,id TEXT);"
                             "INSERT INTO active_hosts VALUES ('lab-a','old');")
            db.execute("INSERT INTO operations VALUES ('old',?,NULL)",("a"*64,));db.commit()
        path.chmod(0o600);before=path.read_bytes()
        self.assertEqual(bridge.bootstrap_status(self.root,"old","lab-a","new")["locked_hosts"],["lab-a"])
        self.assertEqual(before,path.read_bytes())

    def test_public_bootstrap_all_scenarios_are_valid_typed_plans(self):
        for scenario in SCENARIOS:
            with self.subTest(scenario=scenario):
                code,doc,_=public("bootstrap","--host","lab-b","--scenario",scenario)
                self.assertEqual(code,0)
                self.assertIs(validate(doc),doc)
                self.assertEqual(doc["target"]["scenario"],scenario)
                self.assertEqual(doc["consent"]["state"],"not_granted")
                self.assertEqual(doc["current"]["vms"][0]["uuid"],None)
                self.assertEqual(doc["consent"]["review_digest"],review_digest(doc))

    def test_public_wipe_existing_unknown_and_ambiguous_are_argument_errors(self):
        bad=[["bootstrap","--host","lab-a","--scenario",s] for s in ("wipe","existing","unknown")]
        bad.extend([["bootstrap","--host","lab-a","--target-host","lab-b"],
                    ["migrate","--from","lab-a","--to","lab-a"],
                    ["migrate","--host","lab-b","--from","lab-a","--to","lab-b"],
                    ["migrate","--host","lab-a","--to","lab-a","--target-host","lab-b"],
                    ["migrate","--from","lab-a","--from","lab-b","--to","lab-a"],
                    ["migrate","--from","lab-a"],["migrate","--from","lab-a","--to","lab-b","--scenario","new"],
                    ["migrate","--from","lab-a","--to","unknown"],["status","--to","lab-b"],
                    ["bootstrap","--host","lab-a","--service"],["migrate","--from","lab-a","--to","lab-b","--lab",str(self.root)]])
        for args in bad:
            with self.subTest(args=args):
                code,d,_=public(*args)
                self.assertEqual((code,d["code"]),(2,2))
        self.assertFalse((self.root/"host-requests.sqlite").exists())

    def test_public_new_and_legacy_aliases_same_targets(self):
        for opts in (["--from","lab-a","--to","lab-b"],["--host","lab-a","--target-host","lab-b"],
                     ["--from","lab-a","--host","lab-a","--to","lab-b","--target-host","lab-b"]):
            code,d,_=public("migrate",*opts)
            self.assertEqual(code,0)
            self.assertIs(validate(d),d)
            self.assertEqual((d["target"]["source"],d["target"]["destination"]),("lab-a","lab-b"))

    def test_private_receipts_alone_do_not_make_a_non_tty_move_executable(self):
        code,d,_=public(*self.move())
        self.assertEqual(code,0)
        self.assertTrue(d["policy"]["apply_blocks"])
        self.assertIsNone(d["target"]["controller"]["admission"])
        self.assertEqual(d["target"]["controller"]["mode"],"fenced-cutover-v1")
        self.assertEqual(d["current"]["vms"][0]["volume_id"],self.proofs["lab-a"]["volume_id"])
        self.assertNotIn("ssh-ed25519",json.dumps(d))
        self.assertFalse((self.root/"host-requests.sqlite").exists())

    def test_two_independent_vms_not_two_different_aliases_of_one(self):
        for k in ("uuid","installation_id","volume_id","port","host_key"):
            with self.subTest(k=k):
                self.proofs["lab-b"][k]=self.proofs["lab-a"][k]
                self.write("lab-b")
                self.assertEqual(public(*self.move())[0],3)
                self.proofs["lab-b"]=sample("lab-b")
                self.write("lab-b")

    def test_example_does_not_read_inventory_and_missing_approvals_do_not_dispatch(self):
        with patch.object(bridge,"source_controller",side_effect=AssertionError("read blocked example")):
            d,_=execute(parser().parse_args(["migrate","--from","production-example","--to","lab-b",
                                             "--controller-dir",str(self.root)]))
            self.assertTrue(d["policy"]["example_profile"])
        code,doc,_=public(*self.move())
        self.assertEqual(code,0)
        self.assertEqual(public(*self.move(),"--apply","--request-id","R")[0],2)
        self.assertEqual(public(*self.move(),"--confirm",doc["consent"]["review_digest"],"--request-id","R")[0],2)
        self.assertEqual(public(*self.move(),"--apply","--request-id","R","--confirm","0"*64,stdin=json.dumps(doc))[0],3)

    def test_host_time_backup_or_volume_changes_cancel_an_approval_before_dispatch(self):
        args=self.move()
        old=public(*args)[1]
        same=make(parser().parse_args(args))
        check_approval(old,same,old["consent"]["review_digest"])
        for key in ("volume_id","backup_manifest_sha256"):
            self.proofs["lab-b"][key]="vol-"+"9"*32 if key=="volume_id" else "9"*64
            self.write("lab-b")
            with self.subTest(key=key):
                self.assertEqual(public(*args,"--apply","--request-id","R","--confirm",old["consent"]["review_digest"],
                                        stdin=json.dumps(old))[0],3)
            self.proofs["lab-b"]=sample("lab-b")
            self.write("lab-b")
        edited=copy.deepcopy(old)
        edited["expires_at"]="2000-01-01T10:00:00Z"
        edited["consent"]["review_digest"]=review_digest(edited)
        with self.assertRaises(Blocked):
            check_approval(edited,same,edited["consent"]["review_digest"])
        reverse=make(parser().parse_args(["migrate","--from","lab-b","--to","lab-a","--controller-dir",str(self.root)]))
        with self.assertRaises(Blocked):
            check_approval(old,reverse,old["consent"]["review_digest"])
        self.assertFalse((self.root/"host-requests.sqlite").exists())

    def test_cannot_restore_or_activate_on_unbound_backup_or_fencing(self):
        del self.proofs["lab-b"]["backup_manifest_sha256"]
        self.proofs["lab-b"]["fence_authority"]="fence-"+"6"*32
        self.write("lab-b")
        _,d,_=public(*self.move())
        self.assertGreaterEqual(len(d["policy"]["apply_blocks"]),2)
        self.assertEqual(public(*self.move(),"--apply","--request-id","R","--confirm",d["consent"]["review_digest"],
                                stdin=json.dumps(d))[0],3)
        self.assertFalse((self.root/"host-requests.sqlite").exists())

    def test_tty_wizard_shows_named_evidence_redacts_keys_and_exact_confirmation(self):
        args=self.move()
        class Terminal(StringIO):
            def isatty(self): return True
        out=Terminal()
        user=Terminal("no\n")
        with patch("sys.stderr",out), patch("sys.stdin",user), patch.object(bridge,"apply") as action:
            execute(parser().parse_args(args))
            action.assert_not_called()
            with self.assertRaises(Blocked):
                execute(parser().parse_args([*args,"--apply","--request-id","R"]))
            action.assert_not_called()
        text=out.getvalue()
        for field in ("VM UUID","Disk","Backup manifest","Image","Expires UTC","Approval SHA-256","Risks","lab-a","lab-b"):
            self.assertIn(field,text)
        self.assertNotIn("ssh-ed25519",text)

    def test_correct_approval_hits_exact_driver_once_protocol_test_not_vm(self):
        args=self.move()
        # Protocol unit only: the fake capability is in test code, never a site installation.
        admission={"authority_key_sha256":"a"*64,"authority_epoch":"1"*32,"admission_sha256":"b"*64,
                   "expires_at":(datetime.now(timezone.utc)+timedelta(seconds=150)).isoformat()}
        with patch.object(bridge,"move_admission",return_value=admission):
            doc=make(parser().parse_args(args))
        argv=parser().parse_args([*args,"--apply","--request-id","RID-1","--confirm",doc["consent"]["review_digest"]])
        def adapter(root, approved, rid, *, recheck):
            recheck()
            self.assertEqual((Path(root),approved,rid),(self.root,doc,"RID-1"))
            return {"test":"dispatch only; no VM was contacted"}
        with patch("sys.stdin",StringIO(json.dumps(doc))), patch.object(bridge,"move_admission",return_value=admission), \
                patch.object(bridge,"apply",side_effect=adapter) as run:
            self.assertEqual(execute(argv)[0]["test"],"dispatch only; no VM was contacted")
            run.assert_called_once()
        # Real executable on this unqualified host must not dispatch; never set up a fake system executable.
        if not sys.platform.startswith("linux") or os.getuid()==0 or not bridge.CUTOVER.exists():
            actual=public(*args)[1]
            self.assertTrue(actual["policy"]["apply_blocks"])
            self.assertEqual(public(*args,"--apply","--request-id","RID-1","--confirm",actual["consent"]["review_digest"],
                                    stdin=json.dumps(actual))[0],3)
            self.assertFalse((self.root/"host-requests.sqlite").exists())

    def test_ledger_lost_reply_interlocks_both_hosts_and_never_blindly_replays(self):
        hits=[]
        def interrupted():
            hits.append(1)
            raise TimeoutError("synthetic transport loss")
        with self.assertRaises(Recovery):
            bridge.once(self.root,"R","f"*64,["lab-a","lab-b"],lambda:None,interrupted)
        with self.assertRaises(Recovery):
            bridge.once(self.root,"R","f"*64,["lab-a","lab-b"],lambda:None,interrupted)
        with self.assertRaises(Blocked):
            bridge.once(self.root,"new","e"*64,["lab-b"],lambda:None,interrupted)
        self.assertEqual(hits,[1])

    def test_completed_operation_replays_receipt_not_side_effect(self):
        hits=[]
        def execute_once():
            hits.append(1)
            return {"test":"fixture only"}
        self.assertEqual(bridge.once(self.root,"R","1"*64,["lab-a"],lambda:None,execute_once),
                         bridge.once(self.root,"R","1"*64,["lab-a"],lambda:None,execute_once))
        self.assertEqual(hits,[1])
        with self.assertRaises(Blocked):
            bridge.once(self.root,"R","2"*64,["lab-a"],lambda:None,execute_once)

    def test_prepare_or_disconnect_is_not_a_completed_migration(self):
        d=public(*self.move())[1]
        for doc in ({"status":"installed"}, {"status":"migrated","checkpoints":[]}, {"status":"source_unreachable"}):
            with self.assertRaises(Recovery):
                bridge.verified_move(doc,d,"R")

    def test_move_contract_reads_real_local_hashes_but_synthetic_records_are_not_vm_proof(self):
        import hashlib
        d=public(*self.move())[1]
        rid="fixture-only"
        d["target"]["controller"]["admission"]={"authority_epoch":"c"*32,"authority_key_sha256":"d"*64}
        d["consent"]["review_digest"]=review_digest(d)
        a,b=d["current"]["vms"]
        identities=dict(request_id=rid,plan_digest=d["consent"]["review_digest"],source_uuid=a["uuid"],
                        destination_uuid=b["uuid"],source_volume=a["volume_id"],destination_volume=b["volume_id"],
                        fence_authority=a["fence_authority"])
        final="8"*64
        checks=[]
        receipts=self.root/"host-evidence"
        receipts.mkdir(mode=0o700)
        folder=receipts/rid
        folder.mkdir(mode=0o700)
        gates=({"private_health":True,"target_writable":False,"target_delivery":False},
               {"old_writable":False,"old_delivery":False,"old_boot_fenced":True,"independent_fence":True},
               {"source_quiesced":True,"backup_manifest_sha256":final},
               {"backup_manifest_sha256":final,"database_verified":True,"media_verified":True},
               {"old_route_writable":False,"old_route_delivery":False,"reboot_writable":False},
               {"durable_boundary":"WRITES_MAY_RESUME","target_writable":False},
               {"writer":"destination","sender":"destination","old_writable":False},
               {"independent_commit_observed":True,"delivery_count":1,"old_route_writable":False})
        for stage,gate in zip(bridge.MOVE_STAGES,gates):
            file=folder/(stage+".json")
            data=json.dumps({**identities,"stage":stage,"observed_at":datetime.now(timezone.utc).isoformat(),
                             "authority_epoch":"c"*32,"previous_evidence_sha256":checks[-1]["evidence_sha256"] if checks else None,
                             "observations":gate}).encode()
            file.write_bytes(data); file.chmod(0o600)
            sig=folder/(stage+".sig")
            sig.write_bytes(b"x"*64); sig.chmod(0o600)
            checks.append({"stage":stage,"evidence_sha256":hashlib.sha256(data).hexdigest()})
        receipt={**identities,"action":"migrate","source":"lab-a","destination":"lab-b",
                 "status":"migrated","final_backup_sha256":final,"checkpoints":checks}
        # Exercise only record shape/chain here. No unsigned or self-issued fixture may qualify a real move.
        with patch.object(bridge.cutover_authority,"verify_stage",side_effect=Blocked("no site attestation")):
            with self.assertRaisesRegex(Recovery,"independent cutover stage attestation"):
                bridge.read_move_records(self.root,d,rid,bridge.verified_move(receipt,d,rid))
        check=patch.object(bridge.cutover_authority,"verify_stage")
        verifier=check.start()
        self.addCleanup(check.stop)
        self.assertEqual(bridge.read_move_records(self.root,d,rid,bridge.verified_move(receipt,d,rid)),receipt)
        self.assertEqual(verifier.call_count,8)
        corrupted=copy.deepcopy(receipt)
        corrupted["checkpoints"][1]["evidence_sha256"]="f"*64
        with self.assertRaises(Recovery):
            bridge.read_move_records(self.root,d,rid,bridge.verified_move(corrupted,d,rid))
        broken=folder/(bridge.MOVE_STAGES[-1]+".json")
        payload=json.loads(broken.read_bytes())
        payload["observations"]["independent_commit_observed"]=False
        b=json.dumps(payload).encode(); broken.write_bytes(b)
        receipt["checkpoints"][-1]["evidence_sha256"]=hashlib.sha256(b).hexdigest()
        with self.assertRaises(Recovery):
            bridge.read_move_records(self.root,d,rid,bridge.verified_move(receipt,d,rid))

    def test_invalid_or_duplicate_approval_is_rejected_without_writing(self):
        args=[*self.move(),"--apply","--request-id","R","--confirm","0"*64]
        for payload in ('{"id":"one","id":"two"}',"{" + "x"*32770, '{"value":NaN}'):
            with self.subTest(payload=payload[:20]):
                self.assertEqual(public(*args,stdin=payload)[0],2)
        self.assertFalse((self.root/"host-requests.sqlite").exists())

    def test_installed_dispatch_requires_exact_playbook_receipt_not_just_ansible_zero(self):
        # Script dispatch contract with an inert fake subprocess. Not installed-VM evidence.
        mod=bridge.source_controller()
        home=self.root/"isolated-code"
        home.mkdir()
        (home/"roles").mkdir()
        (home/"callback_plugins").mkdir()
        for filename in ("installed-lab.yml","controller.py","callback_plugins/gfctl_attestation.py"):
            (home/filename).write_text("# inert test input",encoding="utf-8")
        exe=self.root/"non-executable-synthetic-input"
        exe.write_text("test-only",encoding="utf-8")
        self.proofs["lab-a"]["controller_sha256"]=mod.sha(exe)
        self.write("lab-a")
        p=self.proofs["lab-a"]
        proofpath=self.root/"lab-a"/"proof.json"
        key=proofpath.parent/"id_gfctl_lab"
        key.write_text("not a real key",encoding="utf-8"); key.chmod(0o600)
        sha="9"*64
        want={"status":"installed","host_id":"lab-a","run_id":p["run"],"installation_id":p["installation_id"],
              "volume_id":p["volume_id"],"image_digest":p["image_digest"],"service":"gfctl-lab.socket",
              "generation":"v2","private_healthy":True,"proxy_healthy":True,"approved_plan_sha256":sha,
              "container_id":"c"*64}
        def runner(reply,rc,duplicate=False):
            def fake(argv,**kwargs):
                self.assertEqual(Path(argv[3]),home/"installed-lab.yml")
                self.assertFalse(kwargs["shell"])
                self.assertNotIn("SSH_AUTH_SOCK",kwargs["env"])
                self.assertNotIn("HTTPS_PROXY",kwargs["env"])
                args=json.loads(Path(argv[-1][1:]).read_text())
                self.assertEqual(args["gfctl_approved_plan_sha256"],sha)
                self.assertEqual(args["gfctl_volume_id"],p["volume_id"])
                path=Path(kwargs["env"]["GFCTL_ATTEST_PATH"])
                if reply is not None:
                    path.write_text(json.dumps(reply),encoding="utf-8");path.chmod(0o600)
                if duplicate:
                    Path(str(path)+".duplicate").touch()
                return subprocess.CompletedProcess(argv,rc)
            return fake
        with patch.object(mod,"HERE",home):
            bound=mod.plan("lab-a","new",p,installed=True)
            test_cases=((want,0,False,True),(None,0,False,False),(want,1,False,False),
                        ({**want,"approved_plan_sha256":"a"*64},0,False,False),({**want,"private_healthy":1},0,False,False),
                        ({**want,"container_id":"short"},0,False,False),(want,0,True,False))
            for receipt,rc,dup,ok in test_cases:
                with self.subTest(rc=rc,duplicate=dup,success=ok), patch.object(mod.sys,"platform","linux"), \
                     patch.object(mod.os,"geteuid",return_value=1001,create=True), \
                     patch.object(mod.subprocess,"run",side_effect=runner(receipt,rc,dup)):
                    call=lambda:mod._ansible("lab-a","new",proofpath,exe,bound,installed=True,request_id="R",approval=sha)
                    if ok:
                        self.assertEqual(call(),want)
                    else:
                        with self.assertRaises(Recovery): call()


    def test_staging_receipt_is_not_an_install_or_cutover_receipt(self):
        mod=bridge.source_controller()
        proof=sample("lab-b");plan="c"*64
        d={"host_id":"lab-b","run_id":proof["run"],"installation_id":proof["installation_id"],"volume_id":proof["volume_id"],
           "container_id":"e"*64,"service":"gfctl-lab.socket","image_digest":proof["image_digest"],"generation":"v2",
           "approved_plan_sha256":plan,"status":"staged-restore-only","scenario":"disk-loss","backup_manifest_sha256":proof["backup_manifest_sha256"],
           "application_started":False,"writer_enabled":False,"restore_completed":False}
        self.assertEqual(mod.verified_terminal(d,"lab-b","disk-loss",proof,plan),d)
        self.assertIn("stage private restore-only target",public("bootstrap","--host","lab-b","--scenario","disk-loss")[1]["target"]["effect"])
        for change in ({"status":"installed"},{"writer_enabled":0},{"restore_completed":True},{"application_started":True},{"private_healthy":True},
                       {"host_id":"lab-a"},{"approved_plan_sha256":"1"*64},{"backup_manifest_sha256":"a"*64}):
            with self.subTest(change=change),self.assertRaises(Recovery):mod.verified_terminal({**d,**change},"lab-b","disk-loss",proof,plan)
        for h,scope in (("lab-b","new"),("lab-a","new"),("lab-b","planned-move"),("lab-a","disk-loss")):
            with self.subTest(h=h,scope=scope),self.assertRaises(Recovery):mod.verified_terminal(d,h,scope,proof,plan)

    def test_mountinfo_decodes_escaped_path_before_considering_fallback_rootfs(self):
        info=("20 1 0:7 / / ro - ext4 local ro\n"
              "21 20 0:8 / /a\\040b ro - nfs remote ro\n"
              "22 21 0:9 / /a\\040b/private ro - tmpfs tmpfs ro\n")
        self.assertEqual(bridge.mount_type("/a b/proofs",info),"nfs")
        self.assertEqual(bridge.mount_type("/a b/private/proofs",info),"tmpfs")
        self.assertEqual(bridge.mount_type("/unrelated/local",info),"ext4")
        self.assertIsNone(bridge.mount_type("/a", "invalid"))

    def test_isolated_wheel_console_script_not_just_python_module(self):
        import venv
        import wheel_backend
        wheel=self.root/wheel_backend.build_wheel(self.root)
        env=self.root/"clean-env"
        venv.EnvBuilder(with_pip=True).create(env)
        bin=env/("Scripts" if os.name=="nt" else "bin")
        python=bin/("python.exe" if os.name=="nt" else "python")
        console=bin/("gfctl.exe" if os.name=="nt" else "gfctl")
        e={k:v for k,v in os.environ.items() if k not in ("PYTHONPATH","VIRTUAL_ENV")}
        e.update(PIP_CONFIG_FILE=os.devnull,PIP_NO_INDEX="1",PIP_DISABLE_PIP_VERSION_CHECK="1",
                 PYTHONDONTWRITEBYTECODE="1",PYTHONNOUSERSITE="1")
        subprocess.run([str(python),"-I","-m","pip","install","--no-deps","--no-index",str(wheel)],
                       env=e,cwd=self.root,check=True,capture_output=True,timeout=80)
        for args,want in ((["bootstrap","--host","lab-a","--scenario","new"],0),
                          (["bootstrap","--host","lab-b","--scenario","disk-loss"],0),
                          (["migrate","--from","lab-a","--to","lab-b"],0),
                          (["migrate","--host","lab-a","--target-host","lab-b"],0),
                          (["bootstrap","--host","lab-b","--scenario","wipe"],2),
                          (["migrate","--from","lab-a","--host","lab-b","--to","lab-b"],2)):
            with self.subTest(args=args):
                r=subprocess.run([str(console),*args,"--json"],env=e,cwd=self.root,stdin=subprocess.DEVNULL,
                                 capture_output=True,text=True,timeout=10)
                doc=json.loads(r.stdout)
                self.assertEqual(r.returncode,want)
                if want==0:
                    self.assertIs(validate(doc),doc)
                    self.assertEqual(doc["consent"]["state"],"not_granted")
                    self.assertTrue(doc["policy"]["apply_blocks"])
