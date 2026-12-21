"""Linux controller signature integration with ephemeral keys and simulated external effects."""
from datetime import datetime,timedelta,timezone
import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

from gfctl.adapters import cutover_authority as authority, host_dispatch, host_fence_channel as fence
from gfctl.adapters import qualified_hosts as hosts
from gfctl.cli import parser
from gfctl.cli.host_flow import make
from gfctl.core.lab import Blocked,Recovery
from tests.test_host_operations import ControllerFixture


@unittest.skipUnless(sys.platform.startswith("linux") and hasattr(os,"memfd_create") and authority.OPENSSL.is_file(),
                     "Linux sealed memfd and the system OpenSSL are required")
class SignedHandover(ControllerFixture,unittest.TestCase):
    def openssl(self,*args):
        return subprocess.run([str(authority.OPENSSL),*args],cwd=self.signing,check=True,
                              stdin=subprocess.DEVNULL,capture_output=True,timeout=8).stdout

    def sign(self,raw,key="authority.pem"):
        (self.signing/"message").write_bytes(raw)
        return self.openssl("pkeyutl","-sign","-rawin","-inkey",key,"-in","message")

    def configure_authority(self):
        self.signing=self.root/"signing"
        self.signing.mkdir(mode=0o700)
        for key in ("authority.pem","other.pem"):
            self.openssl("genpkey","-algorithm","ED25519","-out",key)
        self.public=self.openssl("pkey","-in","authority.pem","-pubout")
        instant=datetime.now(timezone.utc)
        source,destination=(self.proofs[h] for h in ("lab-a","lab-b"))
        self.driver_pin=source["host_driver_sha256"]
        grant={
            "kind":"gfctl-disposable-cutover-admission-v1",
            "scope":"dispatch-only-no-writer-rights",
            "driver_sha256":self.driver_pin,
            "authority":source["fence_authority"],
            "epoch":"f"*32,
            "source":{k:source[k] for k in authority.ROW},
            "destination":{k:destination[k] for k in authority.ROW},
            "controls":list(authority.GATES),
            "issued_at":instant.isoformat(),
            "expires_at":(instant+timedelta(seconds=150)).isoformat(),
        }
        self.admission_raw=json.dumps(grant,indent=2).encode()+b"\n"
        self.admission_sig=self.sign(self.admission_raw)
        protected=authority.protected

        def fixture_policy(path,limit=None):
            if path==authority.PUBLIC_KEY: return self.public
            if path==authority.ADMISSION: return self.admission_raw
            if path==authority.SIGNATURE: return self.admission_sig
            return protected(path,limit)

        # Substitute the policy source and installed-site prerequisites. The
        # protected OpenSSL executable, signature checks and grant binding are real.
        self.enterContext(patch.object(authority,"protected",side_effect=fixture_policy))
        self.enterContext(patch.object(hosts,"move_admission",
                          side_effect=lambda rows,pin,module,root:authority.read_admission(rows,pin)))
        self.stage_bytes=[]
        self.prelease_key="authority.pem"
        self.wrong_prelease_chain=False

    def attest(self,i,doc):
        if i==5 and self.wrong_prelease_chain:
            doc["previous_evidence_sha256"]="0"*64
        raw=json.dumps(doc,indent=2).encode()+b"\n"
        sig=self.sign(raw,self.prelease_key if i==5 else "authority.pem")
        self.stage_bytes.append((raw,sig))
        return raw,sig

    def status(self):
        return host_dispatch.status(self.root,self.rid,"lab-a","lab-b")

    def test_signed_admission_and_exact_stage_chain_reverify_after_completion(self):
        approved=self.plan["target"]["controller"]["admission"]
        self.assertEqual(approved["admission_sha256"],authority.sha(self.admission_raw))
        self.assertEqual(approved["authority_key_sha256"],authority.sha(self.public))
        result=self.apply()
        self.assertEqual(self.hit,list(fence.ACTIONS))
        evidence=self.root/"host-evidence"/self.rid
        previous=None
        for stage,(raw,sig),checkpoint in zip(fence.STAGES,self.stage_bytes,result["checkpoints"],strict=True):
            self.assertEqual((evidence/(stage+".json")).read_bytes(),raw)
            self.assertEqual((evidence/(stage+".sig")).read_bytes(),sig)
            self.assertEqual(json.loads(raw)["previous_evidence_sha256"],previous)
            previous=authority.sha(raw)
            self.assertEqual(checkpoint,{"stage":stage,"evidence_sha256":previous})
        self.assertEqual(host_dispatch.finish(self.root,self.plan,self.rid,result),result)
        self.assertEqual(self.status()["state"],"VERIFIED_COMPLETED")
        sig_path=evidence/(fence.STAGES[-1]+".sig")
        sig_path.write_bytes(self.sign(self.stage_bytes[-1][0],"other.pem"))
        with self.assertRaisesRegex(Recovery,"unverified independent cutover"):
            self.status()

    def test_admission_signature_binds_exact_bytes_before_claims(self):
        self.admission_raw+=b" "
        with self.assertRaisesRegex(Blocked,"independent signature was not verified"):
            authority.read_admission(self.plan["current"]["vms"],self.driver_pin)
        self.assertTrue(make(parser().parse_args(self.argv))["policy"]["apply_blocks"])
        with self.assertRaises(Blocked):
            self.apply()
        self.assertFalse((self.root/"host-requests.sqlite").exists())
        self.assertEqual(self.hit,[])

    def assert_prelease_refusal(self,error):
        with self.assertRaises(Recovery) as refused:
            self.apply()
        self.assertRegex(str(refused.exception.__cause__),error)
        outcome=self.status()
        self.assertEqual(outcome["locked_hosts"],["lab-a","lab-b"])
        self.assertEqual(outcome["last_local_intent"],fence.STAGES[5])
        self.assertEqual(outcome["verified_checkpoints"],[])
        evidence=self.root/"host-evidence"/self.rid
        self.assertFalse((evidence/(fence.STAGES[5]+".json")).exists())
        self.assertFalse((evidence/(fence.STAGES[6]+".intent.json")).exists())
        with self.assertRaisesRegex(Recovery,"never replay"):
            self.apply()
        self.assertEqual(self.hit,list(fence.ACTIONS[:6]))

    def test_other_ephemeral_signer_cannot_authorize_prelease(self):
        self.prelease_key="other.pem"
        self.assert_prelease_refusal("independent signature was not verified")

    def test_correctly_signed_prelease_with_wrong_chain_cannot_release(self):
        self.wrong_prelease_chain=True
        self.assert_prelease_refusal("unrelated independent stage")
