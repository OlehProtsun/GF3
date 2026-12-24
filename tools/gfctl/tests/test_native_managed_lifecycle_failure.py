"""LAB diagnostic contract only; no Docker, SSH, worker mutation or synthetic qualification."""
import contextlib
import io
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"lab/single_host"))
import hosted_managed_lifecycle as life
import hosted_managed_lifecycle_driver as driver

LEASE="a"*32
PAIR=("app-stop","app-start")
RID=life.sid(LEASE,"app-stop")
BOOT="bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
GRANT={"action":"v2-lifecycle-pair","request":LEASE,"boot_sha256":life.q.local_binding("boot",BOOT)}

def failure(phase="apply",site="app-cold-118",status="live-intent"):
    return {"kind":"LAB_NATIVE_LIFECYCLE_REFUSAL/1","action":"app-stop","request":RID,
            "phase":phase,"site":site,"proof_phase":"unknown","cold_phase":"unknown","ledger":status,"complete":False,
            "production_authorized":False,"contains_raw_output":False}

def marker(doc):
    return b"LAB_LIFECYCLE_REFUSAL "+life.q.canon(doc)+b" END"

class Contracts(unittest.TestCase):
    def trace(self,row,active=None):
        root={"owner":"v2","generation":1,"active":active,"requests":{} if row is None else {RID:row}}
        ctl=SimpleNamespace(load=lambda:root,boot_id=lambda:BOOT)
        trace=life.FailureTrace(ctl,GRANT)
        trace.worker=SimpleNamespace(generation=1,applied=[])
        return trace

    def test_generic_checker_is_skipped_cause_bounded_no_secret(self):
        ns={}
        exec(compile("def check():\n raise ValueError('NEVER-OUTPUT-SECRET')\ndef caller():check()",
                     "single_host_lifecycle_cold.py","exec"),ns)
        try:ns["caller"]()
        except ValueError as exc:
            self.assertEqual(life.failure_site(exc),"app-cold-3")
            original=exc
        t=self.trace(dict(action="app-stop",generation=1,boot=BOOT,status="live-intent"),RID)
        def fail():raise original
        with self.assertRaises(ValueError) as result:t.call("apply",fail)
        self.assertIs(result.exception,original)
        dst=io.StringIO()
        with contextlib.redirect_stdout(dst):t.emit("review");t.emit("terminal")
        self.assertNotIn("NEVER-OUTPUT",dst.getvalue())
        report=life.parse_failure(dst.getvalue().encode(),LEASE,PAIR)
        self.assertEqual(report,failure(site="app-cold-3"))

    def test_stock_cold_and_proof_phase_are_finite(self):
        ns={}
        exec(compile("def source_view():raise ValueError('secret')",
                     "single_host_lifecycle_cold.py","exec"),ns)
        exec(compile("def evidence(phase):source_view()",
                     "hosted_managed_lifecycle.py","exec"),ns)
        try:ns["evidence"]("after")
        except ValueError as exc:
            self.assertEqual(life.failure_context(exc),("app-cold-1","after","source-view"))
        try:ns["evidence"]("secret")
        except ValueError as exc:
            self.assertEqual(life.failure_context(exc),("app-cold-1","unknown","source-view"))

    def test_ledger_only_exact_bound_row_or_unknown(self):
        row={"action":"app-stop","generation":1,"boot":BOOT,"status":"lifecycle-completed"}
        self.assertEqual(self.trace(row).ledger(),"lifecycle-completed")
        self.assertEqual(self.trace(row,active=RID).ledger(),"unknown")
        self.assertEqual(self.trace({**row,"status":"live-intent"}).ledger(),"unknown")
        self.assertEqual(self.trace({**row,"status":"live-intent"},active=RID).ledger(),"live-intent")
        self.assertEqual(self.trace(None).ledger(),"not-admitted")
        t=self.trace(None);t.ct.boot_id=lambda:"cccccccc-cccc-cccc-cccc-cccccccccccc"
        self.assertEqual(t.ledger(),"unknown")
        self.assertEqual(self.trace(None,active="c"*32).ledger(),"unknown")
        for changed in ({"boot":"c"*36},{"generation":2},{"action":"app-start"},{"status":"unreviewed"}):
            self.assertEqual(self.trace({**row,**changed}).ledger(),"unknown")
        t=self.trace(row);t.ct.load=lambda:(_ for _ in ()).throw(OSError("secret"))
        self.assertEqual(t.ledger(),"unknown")
        t.worker=None
        self.assertEqual(t.ledger(),"unknown")

    def test_parser_refuses_unknown_wrong_duplicate_or_extra(self):
        baseline=failure()
        self.assertEqual(life.parse_failure(marker(baseline),LEASE,PAIR),baseline)
        variants=({"site":"/etc/secret"},{"phase":"arbitrary"},{"ledger":"complete"},
                  {"request":"f"*32},{"proof_phase":"arbitrary"},{"cold_phase":"secret"},
                  {"complete":True},{"production_authorized":True},
                  {"contains_raw_output":True},{"unwanted":"secret"},{"action":"app-restart"})
        for change in variants:self.assertIsNone(life.parse_failure(marker({**baseline,**change}),LEASE,PAIR))
        self.assertIsNone(life.parse_failure(marker(baseline)+b" "+marker(baseline),LEASE,PAIR))
        self.assertIsNone(life.parse_failure(marker(baseline),"c"*32,PAIR))

    def test_status_tracks_actual_next_distinct_action(self):
        t=self.trace(None)
        t.worker.status=lambda: {"state":"exited"}
        t.begin("app-stop")
        t.worker.applied=["app-stop"]
        self.assertEqual(t.status(),{"state":"exited"})
        self.assertEqual(t.action,"app-stop") # do not advance during Stop receipt or terminal acknowledgement
        t.finish_review()
        self.assertEqual(t.status(),{"state":"exited"})
        self.assertEqual(t.action,"app-start")

    def test_pair_refusal_after_confirmation_stops_without_readback_or_replay(self):
        sent=[];stages=[];called=[]
        class Pty:
            raw=marker(failure())
            def __init__(self,*_):pass
            def __enter__(self):return self
            def __exit__(self,*_):pass
            def send(self,b):sent.append(b)
            def wait(self,*labels,**_):
                if "LAB_LIFECYCLE_ENTER_TO_CLOSE_APP-STOP" in labels:
                    raise ValueError("terminal-refused")
        before={"owner":"v2","active":None,"boot":BOOT,"workload":{"release":life.CLOSED,"https_db_ok":True}}
        def arm(g):called.append(("arm",g));return LEASE
        def ask(v):called.append(("ask",v));return before
        with patch.object(life,"RING",{"v2-lifecycle-pair":PAIR}):
            with self.assertRaisesRegex(ValueError,"terminal-refused"):
                driver.exercise(arm,{"boot_id":BOOT},None,Pty,lambda *_:[],lambda n,**fields:stages.append((n,fields)),
                                lambda:called.append(("refresh",None)),ask)
        self.assertEqual(sent,[b"a",b"2",b"STOP\n"])
        self.assertEqual(called,[("refresh",None),("ask","status"),("arm","v2-lifecycle-pair")])
        self.assertEqual([x[0] for x in stages],["v2-lifecycle-pair-armed","app-stop-confirmation-boundary","app-stop-confirmation-transmitted","v2-lifecycle-pair-refusal"])
        self.assertEqual(stages[-1][1]["diagnostic"]["ledger"],"live-intent")

if __name__=="__main__":unittest.main()
