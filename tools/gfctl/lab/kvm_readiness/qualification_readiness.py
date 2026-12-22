"""Additional strict sanitizer for the opt-in native LAB readiness episode."""
from __future__ import annotations

import json
import wire as w

STEP=b"GFCTL_D05_NATIVE_INACTIVE_STEP "
RESULT=b"GFCTL_D05_NATIVE_INACTIVE_RECEIPT "
STEPS=("stock-b-and-fence-reconfirmed","independent-inactive-grant-observed","historical-inactive-proof-reconnected")
EXPECTED={"status":"PASS","candidate":w.CANDIDATE,"wheel_sha256":w.WHEEL,
          "physical_host_count":1,"physically_fenced_A":True,"promotion_key_separate":True,"stock_B_restore_actor":True,
          "readonly_mount_and_no_retained_view":True,"immutable_H":True,"business_primary_unchanged":True,"delivery_count":0,
          "files":2,"root_baseline_descriptor_only":True,"historical_after_worker_restart":True,
          "wrong_grant_refused_before_latch":True,"application_activated":False,"writer_lease":False,
          "route_released":False,"stock_stage3":False,"complete_D05":False}
DIGESTS={"stock_private_f_sha256","inactive_receipt_sha256"}


def follow_transcript(base):
    class Transcript(base):
        tags=base.tags+(STEP,RESULT)

        def __init__(self,phase,detail,extra):
            super().__init__(phase,detail)
            self.extra=extra;self.position=0;self.inactive=None

        def line(self,data):
            if not data.startswith((STEP,RESULT)):
                return super().line(data)
            if self.bad or self.blocked or self.n!=6 or self.detail_n!=len(w.DETAILS) or self.result is not None:
                self.bad=True;return
            if data.startswith(STEP):
                i=self.position
                if i>=len(STEPS) or data[len(STEP):]!=STEPS[i].encode("ascii") or self.inactive is not None:
                    self.bad=True;return
                self.position+=1;self.extra(STEPS[i]);return
            try:
                def pairs(xs):
                    if len(dict(xs))!=len(xs):raise ValueError("duplicate typed field")
                    return dict(xs)
                obj=json.loads(data[len(RESULT):],object_pairs_hook=pairs)
                w.need(self.position==len(STEPS) and self.inactive is None and type(obj) is dict
                       and set(obj)==EXPECTED.keys()|DIGESTS
                       and all(type(obj[k]) is type(v) and obj[k]==v for k,v in EXPECTED.items())
                       and all(w.matches(w.HEX,obj[k]) for k in DIGESTS))
                self.inactive=EXPECTED|{k:obj[k] for k in DIGESTS}
            except (ValueError,TypeError,KeyError,UnicodeError,RecursionError):
                self.bad=True

        def done(self,rc):
            stock=super().done(rc)
            if not stock or not self.inactive or self.inactive["stock_private_f_sha256"]!=stock["receipt_sha256"]:
                return None
            return self.inactive | {"signed_physical_stages":stock["signed_physical_stages"]}

    return Transcript
