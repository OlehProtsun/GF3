"""Sanitizer tests: no child shell, GitHub call or local environment dependency."""
import json
import unittest
from unittest.mock import patch

import qualification as q

GOOD=q.EXPECTED|{"signed_physical_stages":[x*64 for x in "abc"],"receipt_sha256":"d"*64}
MARKERS=b"".join(q.PHASE_TAG+p.encode()+b"\n" for p in q.PHASES)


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

    def test_only_the_input_step_can_receive_a_read_token(self):
        with patch.dict(q.os.environ,{"PATH":"/usr/bin","GH_TOKEN":"synth","GITHUB_TOKEN":"synth",
                                      "ANOTHER_SECRET":"synth","GITHUB_SHA":"1"*40},clear=True):
            self.assertEqual(q.child_env(),{"PATH":"/usr/bin","GITHUB_SHA":"1"*40})
            self.assertEqual(q.child_env(for_inputs=True),{"PATH":"/usr/bin","GITHUB_SHA":"1"*40,"GH_TOKEN":"synth"})


if __name__=="__main__":
    unittest.main()
