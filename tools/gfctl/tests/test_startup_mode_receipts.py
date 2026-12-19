"""A generic nonzero exit never proves ordinary-startup refusal."""
import importlib.util
import json
from pathlib import Path
import unittest
PATH=Path(__file__).resolve().parents[3]/"deploy/security/tests/gfctl_v2_mode_probe.py"
SPEC=importlib.util.spec_from_file_location("gfctl_mode_probe",PATH)
probe=importlib.util.module_from_spec(SPEC);SPEC.loader.exec_module(probe)

class Receipts(unittest.TestCase):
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
