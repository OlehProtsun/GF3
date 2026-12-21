"""A generic nonzero exit never proves ordinary-startup refusal."""
import importlib.util
import json
from pathlib import Path
import unittest
PATH=Path(__file__).resolve().parents[3]/"deploy/security/tests/gfctl_v2_mode_probe.py"
SPEC=importlib.util.spec_from_file_location("gfctl_mode_probe",PATH)
probe=importlib.util.module_from_spec(SPEC);SPEC.loader.exec_module(probe)

class Receipts(unittest.TestCase):
    def test_single_file_logs_are_bounded_and_uncompressed(self):
        opts={"max-file":"1","max-size":"1m","compress":"false"}
        probe.check_logging({"Type":"local","Config":opts})
        for change in ({"compress":"true"},{"compress":None},{"max-size":"2m"},{"max-file":"2"}):
            with self.subTest(change=change),self.assertRaises(RuntimeError):
                probe.check_logging({"Type":"local","Config":{**opts,**change}})
        with self.assertRaises(RuntimeError):
            probe.check_logging({"Type":"none","Config":opts})

    def test_installed_private_runs_preserve_two_mib_limit(self):
        from gfctl.adapters.release_runtime import Runtime
        args=Runtime.run_options()
        self.assertEqual(args[args.index("--log-driver")+1],"local")
        self.assertEqual([args[i+1] for i,v in enumerate(args) if v=="--log-opt"],
                         ["max-size=2m","max-file=1","compress=false"])

    def test_nonzero_alone_wrong_reason_double_receipt_and_environment_errors_never_pass(self):
        want="MIGRATIONS_PENDING";line="GFCTL_V2_REFUSED "+want
        for code,text in [(125,"docker not found"),(1,line),(78,"user not permitted"),(78,"GFCTL_V2_REFUSED SCHEMA_MISMATCH"),(78,line+"\n"+line)]:
            with self.subTest(code=code,text=text),self.assertRaises(RuntimeError):probe.check_refusal(code,text,want)
        probe.check_refusal(78,"unrelated logs\n"+line+"\r\n",want)
    def test_only_one_correct_workerless_private_receipt_passes(self):
        doc={"gfctl":"v2","mode":"restore","schemaVerified":True,"workersStarted":False}
        probe.check_private("0",json.dumps(doc),"restore")
        for code,row in [(78,doc),(0,{**doc,"mode":"migrate"}),(0,{**doc,"schemaVerified":False}),(0,{**doc,"workersStarted":True}),(0,{"status":"ok"})]:
            with self.subTest(row=row),self.assertRaises(RuntimeError):probe.check_private(code,json.dumps(row),"restore")
