"""Public fixed-stage diagnostics are informative but do not grant release or restart authority."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock
from gfctl.adapters import qualified_hosts
from gfctl.core import install_attempt as attempt
from gfctl.core.lab import Blocked,Recovery

ROOT=Path(__file__).resolve().parents[3]
def callback():
    # Callback uses only the Ansible interface shown here. Real callback needs Linux qualification too.
    names=("ansible","ansible.plugins","ansible.plugins.callback")
    with patch.dict("sys.modules",{k:SimpleNamespace(CallbackBase=object) for k in names}):
        s=importlib.util.spec_from_file_location("attestation_under_test",ROOT/"deploy/bootstrap/callback_plugins/gfctl_attestation.py")
        mod=importlib.util.module_from_spec(s);s.loader.exec_module(mod);return mod.CallbackModule()

class AttemptTests(unittest.TestCase):
    def extract(self,stage,raw,*,rc=3,other={},no_log=False,unreachable=False,host="lab-a",task_name=None):
        task=next((k for k,v in attempt.STAGES.items() if v==stage),"unknown-secret-stage") if task_name is None else task_name
        res=SimpleNamespace(_host=SimpleNamespace(get_name=lambda:host),_task=SimpleNamespace(name=task,no_log=no_log),
                            _result={"stdout":raw,"rc":rc,"stderr":"do-not-return","invocation":{"password":"secret"},**other})
        with tempfile.TemporaryDirectory() as t:
            out=Path(t)/"attestation"
            with patch.dict(os.environ,GFCTL_ATTEST_PATH=str(out),GFCTL_ATTEST_HOST="lab-a",
                            GFCTL_FAILURE_VOCAB=json.dumps({"stages":attempt.STAGES,"units":attempt.UNITS,"reasons":attempt.REASONS})):
                cb=callback()
                if unreachable:cb.v2_runner_on_unreachable(res)
                else:cb.v2_runner_on_failed(res)
                cb.v2_runner_on_unreachable(res) # first error remains first
                f=Path(str(out)+".failure");self.assertFalse(out.exists())
                if not f.exists():return None
                if os.name!="nt":self.assertEqual(f.stat().st_mode&0o777,0o600)
                return json.loads(f.read_text())
    def test_exact_native_reason_redacted_never_a_success_receipt(self):
        raw=json.dumps({"format":1,"status":"BLOCKED","reason":"fixed local tool returned failure: docker"})
        doc=self.extract("provision",raw)
        self.assertEqual(doc,{"stage":"provision","rc":3,"reason":"tool-docker","event":"failed","unit":None})
        self.assertEqual(attempt.summary(doc),"stage=provision event=failed rc=3 reason=tool-docker")
        self.assertIsNone(self.extract("provision",raw,host="somebody-else"))
        self.assertIsNone(self.extract("provision",raw,no_log=True)["reason"])
        self.assertIsNone(self.extract("provision",raw+'hidden')["reason"])
        self.assertIsNone(self.extract("provision",'{"format":1,"status":"BLOCKED","reason":"arbitrary raw user or key"}')["reason"])
        self.assertIsNone(self.extract("ready",raw,rc=True,no_log=True)["rc"])
        self.assertEqual(self.extract("other","sensitive",task_name="secret user",unreachable=True),
                         {"stage":"unclassified","rc":3,"reason":None,"event":"unreachable","unit":None})
    def test_peer_preflight_precedes_permit_and_rechecks_after_start(self):
        role=(ROOT/"deploy/bootstrap/roles/gfctl_installed/tasks/main.yml").read_text(encoding="utf-8")
        first,=[i for i,line in enumerate(role.splitlines()) if "verify-peers]" in line]
        grant,=[i for i,line in enumerate(role.splitlines()) if "enroll-writer," in line]
        last,=[i for i,line in enumerate(role.splitlines()) if "verify-writer," in line]
        self.assertTrue(first<grant<last)
        for i in (grant,last):
            self.assertIn('"{{ gfctl_approved_plan_sha256 }}"',role.splitlines()[i])
        for stage in ("peer-preflight","verify-peers"):
            for reason,label in attempt.REASONS.items():
                if label.startswith("peer-"):
                    raw=json.dumps({"format":1,"status":"BLOCKED","reason":reason})
                    self.assertEqual(self.extract(stage,raw)["reason"],label)
                    self.assertIsNone(self.extract(stage,raw,no_log=True)["reason"])
    def test_only_exact_unit_for_only_known_loop(self):
        self.assertEqual(self.extract("start-services","private",other={"item":"gfctl-lab-app.service"})["unit"],"gfctl-lab-app.service")
        self.assertIsNone(self.extract("start-services","private",other={"item":"sensitive path"})["unit"])
        self.assertIsNone(self.extract("provision","private",other={"item":"gfctl-lab-app.service"})["unit"])
    def test_no_lock_released_no_result_written_no_double_dispatch(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);d="a"*64;rid="first-test"
            detail={"stage":"ready","event":"failed","rc":3,"unit":None,"reason":"endpoint-live"}
            run=Mock(side_effect=attempt.AttemptFailure(detail))
            with self.assertRaisesRegex(Recovery,"stage=ready"):
                qualified_hosts.once(root,rid,d,["lab-a"],lambda:None,run)
            with self.assertRaisesRegex(Recovery,"never replay; stage=ready"):
                qualified_hosts.once(root,rid,d,["lab-a"],lambda:None,run)
            with self.assertRaises(Blocked):
                qualified_hosts.once(root,"other",d,["lab-a"],lambda:None,run)
            c=qualified_hosts.ledger(root)
            try:
                self.assertEqual(c.execute("SELECT id,digest,result FROM operations").fetchall(),[(rid,d,None)])
                self.assertEqual(c.execute("SELECT * FROM active_hosts").fetchall(),[("lab-a",rid)])
                self.assertEqual(json.loads(c.execute("SELECT detail FROM attempt_diagnostics").fetchone()[0]),detail)
            finally:c.close()
            run.assert_called_once()
    def test_untrusted_fields_never_materialize_and_rehearsal_ids_unique(self):
        base={"stage":"ready","event":"failed","rc":3,"unit":None,"reason":None}
        for change in ({"reason":"pw:private"},{"rc":True},{"rc":-1},{"rc":256},{"stage":42},{"event":"success"},
                       {"unit":"gfctl-lab-app.service"},{"data":"secret"}):
            self.assertIsNone(attempt.validated({**base,**change}))
        self.assertEqual(len(attempt.STAGES),len(set(attempt.STAGES.values())))
