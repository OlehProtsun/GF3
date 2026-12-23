"""Hosted adapter component checks; no apt, VM, fixture server or workflow is started."""
import ast
import inspect
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

R=Path(__file__).resolve().parents[1]/"lab/single_host";sys.path.insert(0,str(R))
import hosted
import hosted_r3_inputs as inputs
from hosted_scope import HOSTED_REF, OWNER_REF
import qualification as q

OLD=os.getenv("GFCTL_V1_TEST_REVIEWED_HISTORICAL_GIT")


class HostedOnly(unittest.TestCase):
    def test_explicit_new_ref_and_provider_preflight_never_reuse_old_ref(self):
        self.assertEqual(HOSTED_REF,"refs/heads/codex/gf3-v20-lab-existing-v1-data-1222")
        for draft in R.glob('*.workflow.example'):
            text=draft.read_text()
            self.assertIn(OWNER_REF if draft.name=="hosted-managed.workflow.example" else HOSTED_REF,text)
            self.assertNotIn("refs/heads/codex/gf3-r4-lab-1221-a7",text)
        res=subprocess.run([sys.executable,"-B",str(R/"hosted_r3_inputs.py"),"--history","/nonexistent"],
                           capture_output=True,env={**q.ENV,"GITHUB_REF":"refs/heads/codex/gf3-r4-lab-1221-a7"},timeout=10)
        self.assertEqual(res.returncode,3)
        self.assertIn(b"HOSTED_R3_INPUT_PROJECTION_BLOCKED",res.stdout)

    def test_pins_match_active_workflow_examples_current_exact_product_and_expected_receipt_name(self):
        import hosted_dashboard_guest as view
        import managed_target_entry as entry
        active=R.parents[3]/'.github/workflows/r4-single-host-v1-qualification.yml'
        self.assertEqual(active.read_bytes(),(R/'hosted-native.workflow.example').read_bytes())
        for draft in (active,R/'hosted-native.workflow.example',R/'hosted-prep.workflow.example',R/'hosted-managed.workflow.example'):
            raw=draft.read_text()
            self.assertEqual(raw.count(f'TOOL_SOURCE: {q.SOURCE}\n'),1)
            self.assertEqual(raw.count(f'ref: {q.SOURCE}\n'),1)
            self.assertIn(f' = {q.BUNDLE_BYTES}\n',raw)
            self.assertIn(f" {q.BUNDLE} ",raw)
        self.assertIn(f'name: r4-gfctl-existing-v1-lab-data-{q.SOURCE[:7]}-',active.read_text())
        if os.getenv('GFCTL_TEST_BACKUP_PRODUCT'):
            base=Path(os.environ['GFCTL_TEST_BACKUP_PRODUCT'])
            self.assertEqual(q.sha((base/'deploy/security/gf3_same_host_control.py').read_bytes()),view.MANAGED_CONTROL_SHA)
            self.assertEqual(q.sha((base/'tools/gfctl/gfctl/core/migrations.py').read_bytes()),entry.PINNED_SCHEMA_READER)
        if os.getenv('GFCTL_TEST_EXACT_PLACEMENT'):
            raw=Path(os.environ['GFCTL_TEST_EXACT_PLACEMENT']).read_bytes()
            self.assertEqual((len(raw),q.sha(raw)),(q.BUNDLE_BYTES,q.BUNDLE))

    def test_failed_ssh_readback_emits_only_fixed_stage_and_status(self):
        def result(doc, rc=3):
            return subprocess.CompletedProcess("private test argv",rc,q.canon(doc),b"private stderr")
        valid={"result":"BLOCKED","scope":"single-host-native-fixture",
               "detail":"no admitted fixture outcome","phase":"baseline-git"}
        with self.assertRaisesRegex(ValueError,r"^guest-baseline-setup-rc-3-baseline-git$"):
            hosted.guest_result("baseline-setup",result(valid))
        detail={**valid,"phase":"fixture-mirror-43-assert-stack-23-unknown"}
        with self.assertRaisesRegex(ValueError,r"^guest-baseline-setup-rc-3-fixture-mirror-43-assert-stack-23-unknown$"):
            hosted.guest_result("baseline-setup",result(detail))
        with self.assertRaisesRegex(ValueError,r"^guest-baseline-setup-rc-3-fixture-https-http-502$"):
            hosted.guest_result("baseline-setup",result({**valid,"phase":"fixture-https-http-502"}))
        for bad in ({**valid,"phase":"private-guest-value"},{**valid,"foreign":"private"},
                    {**valid,"detail":"odd"}):
            with self.assertRaisesRegex(ValueError,r"^guest-baseline-setup-rc-3$"):
                hosted.guest_result("baseline-setup",result(bad))
        refused={"result":"LAB_QUALIFICATION_BLOCKED","production_authorized":False,"writer_authorized":False,
                 "reason":"live-generation-receipt-differs"}
        with self.assertRaisesRegex(ValueError,r"^guest-qualify-status-rc-3-live-generation-receipt-differs$"):
            hosted.guest_result("qualify-status",result(refused))
        with self.assertRaisesRegex(ValueError,r"^guest-qualify-status-rc-3$"):
            hosted.guest_result("qualify-status",result({**refused,"reason":"unrecognized-potential-private-text"}))
        with self.assertRaisesRegex(ValueError,r"^guest-qualify-apply-rc-3$"):
            hosted.guest_result("qualify-apply",result(valid))
        with self.assertRaisesRegex(ValueError,r"^unknown-fixed-native-guest-step$"):
            hosted.guest_result("private-argv",result(valid))
        ok=result({},0)
        self.assertIs(hosted.guest_result("baseline-setup",ok),ok)

    def test_pinned_https_probe_retries_only_startup_connection_refusal(self):
        tree=ast.parse((R/"guest_tail.py").read_text())
        literal=next(n.value.value for n in tree.body if isinstance(n,ast.Assign)
                     and isinstance(n.targets[0],ast.Name) and n.targets[0].id=="HELPER_PROBE")
        helpers=ast.parse(literal).body
        ns={};exec(compile(ast.Module(body=helpers[:6],type_ignores=[]),"https-fixture-test","exec"),ns)
        ns["verified_port_inspect"]=lambda: None
        ok=subprocess.CompletedProcess([],0,b'{"status":"ok","canConnect":true}\n200',b"")
        conn=subprocess.CompletedProcess([],7,b'',b"")
        with patch("subprocess.run",side_effect=[conn,ok]) as run,patch("time.sleep"):
            self.assertTrue(ns["loopback_health"]("/fixture-ca")["canConnect"])
            self.assertEqual(run.call_count,2)
            self.assertIn("--cacert",run.call_args.args[0])
            self.assertNotIn("--insecure",run.call_args.args[0])
        for rc, stdout, result in [(22,b"\n502","http-502"),(60,b"","curl-60")]:
            with patch("subprocess.run",return_value=subprocess.CompletedProcess([],rc,stdout,b"")) as run:
                with self.assertRaises(ns["LabHttpsFailure"]) as exc:
                    ns["loopback_health"]("/fixture-ca")
                self.assertEqual(exc.exception.code,result)
                self.assertEqual(run.call_count,1)

    def test_fixture_bridge_preserves_internal_app_and_loopback_only_ingress(self):
        tree=ast.parse((R/"guest_tail.py").read_text())
        literal=next(n.value.value for n in tree.body if isinstance(n,ast.Assign)
                     and isinstance(n.targets[0],ast.Name) and n.targets[0].id=="HELPER_PROBE")
        helpers=ast.parse(literal).body
        ns={};exec(compile(ast.Module(body=helpers[:6],type_ignores=[]),"bridge-fixture-test","exec"),ns)
        from copy import deepcopy
        config={"services":{"gf3-app":{"networks":["gf3-internal"]},
                   "nginx":{"networks":["gf3-internal"],"ports":["127.0.0.1:18443:443"]}},
                 "networks":{"gf3-internal":{"internal":True}}}
        val=ns["lab_proxy_bridge"](deepcopy(config))
        self.assertEqual(val["services"]["gf3-app"],config["services"]["gf3-app"])
        self.assertEqual(val["services"]["nginx"]["ports"],config["services"]["nginx"]["ports"])
        self.assertEqual(val["networks"]["lab-loopback-ingress"]["driver_opts"],
                         {"com.docker.network.bridge.enable_ip_masquerade":"false"})
        unsafe=deepcopy(config);unsafe["services"]["nginx"]["ports"]=["18443:443"]
        with self.assertRaises(AssertionError):
            ns["lab_proxy_bridge"](unsafe)

    def test_waits_until_unchanged_signature_is_current_on_guest(self):
        def read(at):
            return subprocess.CompletedProcess([],0,str(at).encode(),b"")
        with patch("time.time",return_value=12345),patch("time.sleep"):
            with patch.object(hosted,"checked",side_effect=AssertionError("not a mutation")):
                from unittest.mock import Mock
                ssh=Mock(side_effect=[read(12344),read(12345)])
                hosted.witness_clock_ready(ssh,12345,12430)
                self.assertEqual(ssh.call_count,2)
                self.assertEqual(ssh.call_args.args,("/usr/bin/date -u +%s",))
        with patch("time.time",return_value=12345):
            from unittest.mock import Mock
            with self.assertRaisesRegex(ValueError,"lab-witness-clock-disagrees"):
                hosted.witness_clock_ready(Mock(return_value=read(12200)),12345,12430)
            with self.assertRaisesRegex(ValueError,"insufficient-signed-lab-window"):
                hosted.witness_clock_ready(Mock(return_value=read(12345)),12345,12347)

    def test_explicit_non_hosted_refusal_before_any_artifact_or_vm_operation(self):
        with tempfile.TemporaryDirectory() as td:
            out=Path(td)/"out"
            args=[sys.executable,"-B",str(R/"hosted.py"),"--history",str(out),"--prepared",str(out),"--bundle",str(out),"--out",str(out)]
            p=subprocess.run(args,capture_output=True,env=q.ENV,timeout=10)
            self.assertEqual(p.returncode,3)
            self.assertIn(b"requires-real-owner-hosted-lab-kvm",p.stdout)
            self.assertFalse(out.exists())
    def test_reviewed_launcher_tamper_refuses_without_executing_payload(self):
        with self.assertRaisesRegex(ValueError,"wrong-tested-hosted-boot-source"):
            hosted.boot_adapter(b"raise AssertionError('unreviewed execution')",Path("/invalid"))
    @unittest.skipUnless(OLD,"supply historical raw Git in independent scratch only")
    def test_only_exact_real_launcher_prefix_compiles_and_old_modes_are_not_loaded(self):
        raw=hosted.read_blob(Path(OLD),hosted.LEGACY_NATIVE,hosted.PILOT+"controller.py",512<<10)
        prepare,start=hosted.boot_adapter(raw,Path("/read-only-unit-test"))
        self.assertEqual(str(inspect.signature(start)),"(d, second, callback)")
        self.assertEqual(prepare.__name__,"inputs")
        strings=[s for s in start.__code__.co_consts if isinstance(s,str)]
        self.assertIn("single-host-v1-qualification",strings)
        self.assertIn("qemu-system-x86_64",strings)
        self.assertNotIn("side_by_side.py",strings)
        self.assertNotIn("kvm_installed_qualification.py",strings)
    @unittest.skipUnless(OLD,"supply historical raw Git in independent scratch only")
    def test_reviewed_r3_provider_and_all_exact_dependencies_compile_for_new_scope(self):
        home=Path(OLD)
        raw=inputs.read_blob(home,inputs.ORIGIN,inputs.BASE+"prepare.py",65536)
        code=inputs.projection(raw)
        self.assertIn("artifact",code.co_names)
        restored=inputs.projection(raw,restored=True)
        self.assertIn("restored_archive",restored.co_names)
        self.assertIn("artifact",restored.co_names)
        self.assertNotIn("GITHUB_REF",code.co_consts)
        for name,pin in inputs.PINS.items():
            self.assertEqual(q.sha(inputs.read_blob(home,inputs.ORIGIN,name,2<<20)),pin)
        with self.assertRaisesRegex(ValueError,"wrong-pinned-synthetic-artifact-code"):
            inputs.projection(raw+b"\n")
    @unittest.skipUnless(Path("/usr/bin/ssh-keygen").is_file() and hasattr(os,"memfd_create"),"OpenSSH and memfd")
    def test_real_test_role_signatures_in_stock_and_lab_formats(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td);a=p/"allowed";raw=b"disposable payload, not a permission"
            hosted.checked("/usr/bin/ssh-keygen","-q","-t","ed25519","-N","","-f",p/"release")
            ns="gfctl-live-placement-release-v1"
            key=(p/"release.pub").read_text().split()[1]
            a.write_text(f'gfctl-live-release namespaces="{ns}" ssh-ed25519 {key}\n')
            sig=p/"stock.sig";sig.write_bytes(hosted.stock_sign(p,"release",raw))
            hosted.checked("/usr/bin/ssh-keygen","-Y","verify","-I","gfctl-live-release","-n",ns,"-f",a,"-s",sig,body=raw)
            with self.assertRaises(subprocess.CalledProcessError):
                hosted.checked("/usr/bin/ssh-keygen","-Y","verify","-I","gfctl-live-release","-n",ns,"-f",a,"-s",sig,body=raw+b"x")
            hosted.checked("/usr/bin/openssl","genpkey","-algorithm","ED25519","-out",p/"hypervisor")
            pub=hosted.checked("/usr/bin/openssl","pkey","-in",p/"hypervisor","-pubout")
            self.assertEqual(q.verify(b"{}",hosted.lab_sign(p,"hypervisor",b"{}"),pub),{})


if __name__=="__main__":unittest.main()
