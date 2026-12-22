"""Opt-in branch protections and bounded output of the real native-readiness carrier."""
from pathlib import Path
import ast
import json
import sys
import unittest

H=Path(__file__).resolve().parent
LAB=H.parent
sys.path.insert(0,str(LAB/"kvm_staging"))
import qualification as q
import test_qualification as old
import wire as w
sys.path.insert(0,str(H))
import qualification_readiness as rr

STOCK=old.MARKERS
PHASES=b"".join(rr.STEP+p.encode()+b"\n" for p in rr.STEPS)
RESULT=rr.EXPECTED|{"stock_private_f_sha256":old.GOOD["receipt_sha256"],"inactive_receipt_sha256":"a"*64}


def outcome(document=RESULT):
    return rr.RESULT+json.dumps(document).encode()+b"\n"


def load(*items,reported=None):
    f=rr.follow_transcript(q.PublicTranscript)(None,None,(reported if reported is not None else []).append)
    for p in items:f.feed(p)
    return f


class Wire(unittest.TestCase):
    def env(self):
        return {"GITHUB_ACTIONS":"true","GITHUB_REPOSITORY":w.REPO,"GITHUB_REF":w.BRANCH,
                "RUNNER_ENVIRONMENT":"github-hosted","RUNNER_TEMP":w.RUNNER,"GF3_PLANNED_MOVE":"1",
                "CANDIDATE_SHA":w.CANDIDATE,"CANDIDATE_WHEEL_SHA256":w.WHEEL,
                "GITHUB_EVENT_NAME":"push","GITHUB_RUN_ATTEMPT":"1","GITHUB_RUN_ID":"123456789",
                "GITHUB_SHA":"6"*40}

    def test_explicit_new_branch_no_old_gate_broadening(self):
        oldenv=self.env()
        new=oldenv|{"GITHUB_REF":w.INACTIVE_BRANCH,"GF3_D05_INACTIVE_READINESS":"1"}
        self.assertTrue(w.admissible(oldenv))
        self.assertTrue(w.admissible(new,inactive=True))
        self.assertFalse(w.admissible(oldenv,inactive=True))
        self.assertFalse(w.admissible(new))
        self.assertFalse(w.admissible(new|{"GITHUB_REF":w.BRANCH},inactive=True))
        self.assertFalse(w.admissible(new|{"GF3_D05_INACTIVE_READINESS":""},inactive=True))
        self.assertFalse(w.admissible(new|{"GITHUB_RUN_ATTEMPT":"2"},inactive=True))
        self.assertFalse(w.admissible(new|{"GITHUB_EVENT_NAME":"workflow_dispatch"},inactive=True))

    def test_offline_media_uses_only_exact_reviewed_new_helpers(self):
        src=(LAB/"kvm_disk_loss"/"prepare.sh").read_bytes()
        new=w.prelude(src,inactive=True)
        self.assertEqual(new.count(w.ADD+w.ADD_INACTIVE+w.ISO),1)
        self.assertNotIn(w.ADD_INACTIVE,w.prelude(src))
        self.assertNotIn(w.BRANCH.encode(),new)
        self.assertEqual(new.count(w.INACTIVE_BRANCH.encode()),3)
        x=(LAB/"kvm_disk_loss"/"stock_inputs.py").read_bytes()
        self.assertNotIn(w.INACTIVE_BRANCH.encode(),w.collector(x))
        self.assertIn(w.INACTIVE_BRANCH.encode(),w.collector(x,inactive=True))
        self.assertIn(w.BRANCH.encode(),w.collector(x))

    def test_native_fixed_verb_not_available_to_old_lane(self):
        a,b,c="1"*32,"11111111-1111-1111-1111-111111111111","22222222-2222-2222-2222-222222222222"
        for verb,role in w.GUEST_INACTIVE.items():
            cmd=w.guest(role,verb,a,b,c,inactive=True)
            self.assertTrue(cmd.startswith("sudo -n python3 -IB /mnt/gfctl-dr-input/native_guest.py inactive-"))
            with self.assertRaises(ValueError):w.guest(role,verb,a,b,c)
        for role,verb in (("a","inactive-probe"),("storage","inactive-history"),("b","release-writer"),("b","inactive-probe;id")):
            with self.assertRaises(ValueError): w.guest(role,verb,a,b,c,inactive=True)

    def test_all_new_python_payloads_parse_under_isolation(self):
        for name in ("guest_readiness.py","controller_readiness.py","readiness.py","qualification_readiness.py"):
            code=ast.parse((H/name).read_bytes())
            for node in code.body:
                if isinstance(node,ast.Assign) and any(isinstance(v,ast.Name) and v.id in {"WORKER_VIEW","ROOT_CUSTODY","MOUNT"} for v in node.targets):
                    compile(ast.literal_eval(node.value),name+" internal fixed payload","exec")
        for name in ("wire.py","prepare_stage.py","native_stage.py","native_guest.py","qualification.py"):
            compile((LAB/"kvm_staging"/name).read_bytes(),name,"exec")


class Publication(unittest.TestCase):
    def test_valid_bound_stock_and_inactive_receipts(self):
        published=[]
        x=rr.follow_transcript(q.PublicTranscript)(None,None,published.append)
        raw=b"fake-never-log=Secret\n"+STOCK+PHASES+outcome()+old.line()
        for i in range(0,len(raw),13):x.feed(raw[i:i+13])
        self.assertEqual(x.done(0),RESULT|{"signed_physical_stages":old.GOOD["signed_physical_stages"]})
        self.assertEqual(published,list(rr.STEPS));self.assertIsNone(x.done(3))

    def test_no_inactive_receipt_on_mismatch_partial_or_forbidden_claim(self):
        cases=[
            (STOCK,old.line()),(STOCK,PHASES,outcome()),(STOCK,PHASES,outcome(),outcome(),old.line()),
            (STOCK,rr.STEP+b"root key fake-secret\n",PHASES,outcome(),old.line()),
            (STOCK,PHASES,outcome(),old.line(old.GOOD|{"receipt_sha256":"1"*64})),
            (STOCK,PHASES,outcome(RESULT|{"stock_stage3":True}),old.line()),
            (STOCK,PHASES,outcome(RESULT|{"writer_lease":True}),old.line()),
            (STOCK,PHASES,outcome(RESULT|{"application_activated":True}),old.line()),
            (STOCK,PHASES,outcome(RESULT|{"private_key":"never-publish"}),old.line()),
            (STOCK,PHASES,rr.RESULT+b" "*(q.MAX_LINE+2)+b"\n",outcome(),old.line()),
            (STOCK,PHASES,rr.RESULT+b" ",old.line()),
            (STOCK,PHASES,outcome()[:-2]+b',"route_released":true}\n',old.line()),
        ]
        for i,parts in enumerate(cases):
            with self.subTest(case=i):self.assertIsNone(load(*parts).done(0))


if __name__=="__main__":
    unittest.main()
