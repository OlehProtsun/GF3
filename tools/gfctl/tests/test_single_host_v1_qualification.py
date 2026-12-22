"""Cryptographic and identity fixtures only: does not start a guest, GF3 or any service."""
import io
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
import zipimport
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"lab/single_host"))
import qualification as q
import qualification_witness as qw

NOW=1797946000
KEY_SOURCE=Path('/usr/bin/openssl')


def records():
    seen={"vm_uuid":"01000000-0000-0000-0000-000000000001","machine_sha256":"1"*64,"firmware_sha256":"2"*64,
       "boot_sha256":"3"*64,"hostname":"gf3ev-adoption-ce12bf39","inventory_sha256":"4"*64,"runner_sha256":"5"*64}
    w={"kind":"gfctl-v1-qualification-hypervisor/1","scope":q.SCOPE,"test_issuer_only":True,"production_authorized":False,
       "issued":NOW-2,"expires":NOW+90,**seen,"source_sha":q.SOURCE,"bundle_sha256":q.BUNDLE,"slot":str(q.SLOT),
       "qmp_proof_sha256":"6"*64,"serial_host_key_sha256":"7"*64,"kvm":True,"restricted_network":True,"shared_mounts":0,"default_routes":0}
    a={"kind":"gfctl-v1-qualification-approval/1","scope":q.SCOPE,"test_issuer_only":True,"production_authorized":False,
       "writer_authorized":False,"activation_authorized":False,"issued":NOW-1,"expires":NOW+65,"witness_sha256":q.sha(q.canon(w)),
       "verb":"apply","action":"place","request_id":"a"*32,"placement_expires":NOW+60,"plan_sha256":"a"*64}
    return w,a,seen


@unittest.skipUnless(KEY_SOURCE.is_file() and hasattr(os,"memfd_create"),"Linux memfd and OpenSSL required")
class SeparateSyntheticAuthority(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup);self.home=Path(td.name)
        self.key={}
        for role in ("hypervisor","operator"):
            disk=self.home/role
            self.openssl("genpkey","-algorithm","ED25519","-out",str(disk))
            self.key[role]=self.openssl("pkey","-in",str(disk),"-pubout")
    def openssl(self,*args):
        return subprocess.run([str(KEY_SOURCE),*args],check=True,cwd=self.home,stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=q.ENV,timeout=8).stdout
    def sign(self,role,body):
        (self.home/"body").write_bytes(body)
        return self.openssl("pkeyutl","-sign","-rawin","-inkey",role,"-in","body")
    def check(self,w,a,seen,*,actor="operator",now=NOW,replace_witness_sig=False):
        wr=q.canon(w);ar=q.canon(a)
        return q.bound(wr,self.sign("operator" if replace_witness_sig else "hypervisor",wr),self.key["hypervisor"],
                       ar,self.sign(actor,ar),self.key[actor],seen,now)
    def test_exact_place_and_withdraw_require_independent_actual_signatures(self):
        w,a,seen=records();self.assertEqual(self.check(w,a,seen),(w,a))
        a['action']='withdraw';a["request_id"]="b"*32;self.assertEqual(self.check(w,a,seen)[1]["action"],"withdraw")
        with self.assertRaisesRegex(ValueError,"nonindependent"):self.check(w,a,seen,actor="hypervisor")
        with self.assertRaisesRegex(ValueError,"signature-refused"):self.check(w,a,seen,replace_witness_sig=True)
    def test_all_cross_host_scope_from_other_boot_and_no_egress_bypass(self):
        for field,bad_value in (("vm_uuid","00000000-0000-0000-0000-000000000010"),("boot_sha256","0"*64),
                                ("hostname","gf-prod-01"),("runner_sha256","0"*64),("inventory_sha256","0"*64)):
            w,a,seen=records();seen[field]=bad_value
            with self.subTest(field=field),self.assertRaisesRegex(ValueError,"foreign-or-unattested"):self.check(w,a,seen)
        for field,bad_value in (("slot","/opt/gfctl-v2-live-tool"),("default_routes",1),("production_authorized",True),
                               ("restricted_network",False),("test_issuer_only",False),("bundle_sha256","0"*64)):
            w,a,seen=records();w[field]=bad_value;a['witness_sha256']=q.sha(q.canon(w))
            with self.subTest(field=field),self.assertRaisesRegex(ValueError,"foreign-or-unattested"):self.check(w,a,seen)
    def test_expired_or_non_exact_plan_cannot_enter_stock_transaction(self):
        w,a,seen=records()
        with self.assertRaisesRegex(ValueError,"expired"):self.check(w,a,seen,now=NOW+91)
        for field,bad_value in (("action","deploy"),("plan_sha256",None),("request_id","0"*32),("placement_expires",NOW+99)):
            w,a,seen=records();a[field]=bad_value
            with self.subTest(field=field),self.assertRaisesRegex(ValueError,"unbound-lab-command"):self.check(w,a,seen)
        w,a,seen=records();a["writer_authorized"]=True
        with self.assertRaisesRegex(ValueError,"promoted-lab-approval"):self.check(w,a,seen)
    def test_noncanonical_replay_or_missing_synthetic_scope_fails_closed(self):
        w,a,seen=records();w["serial_host_key_sha256"]="8"*64
        with self.assertRaisesRegex(ValueError,"promoted-lab-approval"):self.check(w,a,seen)
        blob=q.canon(w)+b"\n"
        with self.assertRaisesRegex(ValueError,"noncanonical"):q.verify(blob,self.sign("hypervisor",blob),self.key["hypervisor"])
        with self.assertRaisesRegex(ValueError,"duplicate"):q.record(b'{"kind":1,"kind":2}')
    def test_sealed_zip_module_passes_same_bound_file_without_reopen(self):
        output=io.BytesIO()
        with zipfile.ZipFile(output,"w") as z:z.writestr("__main__.py", "scope = 'lab-only'\n")
        with q.sealed(output.getvalue()) as (fd,):
            with self.assertRaises(PermissionError):os.pwrite(fd,b'x',0)
            result={}
            exec(zipimport.zipimporter(f"/proc/self/fd/{fd}").get_code("__main__"),result)
            self.assertEqual(result["scope"],"lab-only")
    def test_no_qmp_attestation_code_from_unreviewed_bytes(self):
        with self.assertRaisesRegex(ValueError,"wrong-reviewed-qmp-attestor"):
            qw.attest_hypervisor(b"raise Exception('not reviewed')",{},10022)


if __name__=="__main__":unittest.main()
