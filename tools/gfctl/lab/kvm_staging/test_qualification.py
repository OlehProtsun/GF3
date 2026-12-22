"""Sanitizer tests: no child shell, GitHub call or local environment dependency."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

H=Path(__file__).resolve().parent
# -I omits the script directory; admit only siblings from this fixed checkout.
sys.path.insert(0,str(H))
import qualification as q

GOOD=q.EXPECTED|{"signed_physical_stages":[x*64 for x in "abc"],"receipt_sha256":"d"*64}
def phase_lines(phases):
    return b"".join(q.PHASE_TAG+p.encode()+b"\n" for p in phases)


def detail(step,outcome):
    return q.DETAIL_TAG+step.encode()+b" "+outcome.encode()+b"\n"


BEFORE_DETAIL=phase_lines(q.PHASES[:5])
FULL_DETAIL=b"".join(detail(s,v) for s,v in zip(q.w.DETAILS,q.w.DETAIL_OK))
MARKERS=BEFORE_DETAIL+FULL_DETAIL+phase_lines(q.PHASES[5:])


def line(document=GOOD):
    return q.RESULT_TAG+json.dumps(document,sort_keys=True).encode()+b"\n"


def ingest(*parts):
    transcript=q.PublicTranscript()
    for part in parts:transcript.feed(part)
    return transcript


class Publication(unittest.TestCase):
    def test_fragmented_receipt_is_reconstructed_only_after_exact_success(self):
        phases=[]
        t=q.PublicTranscript(phases.append)
        raw=b"do not print not-even-test-pin=123456\n"+MARKERS+line()
        for i in range(0,len(raw),7):t.feed(raw[i:i+7])
        self.assertEqual(t.done(0),GOOD)
        self.assertEqual(phases,list(q.PHASES))
        self.assertIsNone(t.done(3))

    def test_never_echoes_a_guest_body_or_unexpected_receipt_field(self):
        phases=[]
        t=q.PublicTranscript(phases.append)
        t.feed(MARKERS+line(GOOD|{"private_key":"never-publish-MOCK-KEY"}))
        self.assertIsNone(t.done(0))
        self.assertEqual(phases,list(q.PHASES))
        t=ingest(MARKERS,q.BLOCKED_TAG+b"not-a-public-guest-message\n",line())
        self.assertIsNone(t.done(0))

    def test_damaged_repeated_or_premature_pass_cannot_publish(self):
        for inputs in ((line(),MARKERS),(MARKERS,line(),line()),(q.PHASE_TAG+b"fake\n",MARKERS,line()),
                       (MARKERS,line()[:-1]),(MARKERS,)):
            with self.subTest(inputs=len(inputs)):
                self.assertIsNone(ingest(*inputs).done(0))

    def test_bounded_discard_is_not_mistaken_for_a_new_line(self):
        t=ingest(b"a"*(q.MAX_LINE+10),line(),MARKERS)
        self.assertIsNone(t.done(0))
        self.assertLessEqual(len(t.partial),q.MAX_LINE)
        t=ingest(MARKERS,q.RESULT_TAG+b" "*q.MAX_LINE+b"\n",line())
        self.assertIsNone(t.done(0))

    def test_changed_candidate_or_positive_writer_flags_are_rejected(self):
        for update in ({"candidate":"1"*40},{"wheel_sha256":"0"*64},{"writer_lease":True},{"complete_D05":True},
                       {"full_installed_mover":True},{"PROD2":True},{"application_activated":True},{"delivery_count":1},
                       {"restored_private_files":True},{"receipt_sha256":"not-a-digest"},{"signed_physical_stages":["e"*64]*3}):
            with self.subTest(fields=tuple(update)):
                self.assertIsNone(ingest(MARKERS,line(GOOD|update)).done(0))

    def test_duplicate_json_field_cannot_override_publication(self):
        bad=line()[:-2]+b',"writer_lease":true}\n'
        self.assertIsNone(ingest(MARKERS,bad).done(0))

    def test_only_exact_inner_observation_codes_are_visible(self):
        published=[]
        t=q.PublicTranscript(report_detail=lambda *args:published.append(args))
        t.feed(BEFORE_DETAIL+detail("stage-submit","accepted")+detail("stage-status","worker-policy-refused"))
        self.assertEqual(published,[("stage-submit","accepted"),("stage-status","worker-policy-refused")])
        t.feed(detail("private-readback","verified")+line())
        self.assertIsNone(t.done(0))
        for bad in (detail("stage-status","staged"),detail("stage-submit","accepted SECRET"),
                    detail("stage-submit","accepted")+detail("stage-submit","accepted"),
                    detail("stage-submit","/private/fake-secret"),b""):
            with self.subTest(bad=bad):
                t=ingest(BEFORE_DETAIL,bad,phase_lines(q.PHASES[5:]),line())
                self.assertIsNone(t.done(0))

    def test_exact_isolated_entrypoints_refuse_non_hosted_use(self):
        with TemporaryDirectory() as d:
            for filename in ("wire.py","qualification.py"):
                (Path(d)/filename).write_text("raise SystemExit('untrusted sibling loaded')\n",encoding="ascii")
            env=os.environ|{"GITHUB_ACTIONS":"false","PYTHONPATH":d}
            for mode in ("inputs","input-child","stage"):
                with self.subTest(mode=mode):
                    p=subprocess.run([sys.executable,"-IBu",str(H/"qualification.py"),mode],
                                     cwd=d,env=env,capture_output=True,timeout=10)
                    self.assertEqual(p.returncode,3)
                    self.assertEqual(p.stderr,b"")
                    expected=b'GFCTL_D05_LAB_BLOCKED {"phase":"fixed-admission-or-local-preflight"}'
                    self.assertEqual(p.stdout.splitlines(),[] if mode=="input-child" else [expected])
            p=subprocess.run([sys.executable,"-IBu",str(H/"prepare_stage.py")],
                             cwd=d,env=env,capture_output=True,timeout=10)
            self.assertEqual(p.returncode,1)
            self.assertEqual(p.stdout,b"")
            self.assertEqual(p.stderr.splitlines(),[b"strict disposable hosted KVM lane required"])

    def test_only_the_input_step_can_receive_a_read_token(self):
        with patch.dict(q.os.environ,{"PATH":"/usr/bin","GH_TOKEN":"synth","GITHUB_TOKEN":"synth",
                                      "ANOTHER_SECRET":"synth","GITHUB_SHA":"1"*40},clear=True):
            self.assertEqual(q.child_env(),{"PATH":"/usr/bin","GITHUB_SHA":"1"*40})
            self.assertEqual(q.child_env(for_inputs=True),{"PATH":"/usr/bin","GITHUB_SHA":"1"*40,"GH_TOKEN":"synth"})


if __name__=="__main__":
    unittest.main()
