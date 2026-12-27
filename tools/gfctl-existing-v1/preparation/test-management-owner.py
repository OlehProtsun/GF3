"""Purpose-separated real offline SSHSIG proof; no production/remote calls and no owner keys."""
import contextlib, io, json, os, subprocess, sys, tempfile, types, unittest
from pathlib import Path
from unittest import mock

p=Path(sys.argv.pop(1));m=types.ModuleType("test_generated_management");m.__file__=str(p);exec(compile(p.read_bytes(),str(p),"exec"),m.__dict__)
class Tests(unittest.TestCase):
    def setUp(self):
        self.home=Path(self.enterContext(tempfile.TemporaryDirectory()));self.keys={};self.fps={};self.bin=m.kg()
        for role in ("site","publisher"):
            private=self.home/role
            subprocess.run([self.bin,"-q","-t","ed25519","-N","","-f",str(private)],check=True,timeout=10)
            pub,fp=m.public_bytes(private.with_suffix(".pub"))
            self.keys[role]=pub;self.fps[role]=fp
        self.out=self.home/"new";self.fields=("review","machine","site_anchor_sha256","policy_sha256","tool_slot_sha256","issuer_kernel_sha256","sigstore_root_sha256")
        self.roots=b"DISPOSABLE_OFL_TEST_ONLY\n"
        self.pins={k:m.sha(k.encode()) for k in self.fields};self.pins["sigstore_root_sha256"]=m.sha(self.roots)
        self.args=["check","--kit",str(self.home),"--evidence",str(self.home),"--keys",str(self.home),"--issuer-policy",str(self.home/"policy"),
            "--trusted-root",str(self.home/"root"),"--trusted-root-sha256",self.pins["sigstore_root_sha256"],"--out",str(self.out)]
    def execute(self,action,decision="ТАК",bad=False):
        self.args[0]=action
        key=lambda r: str(self.home/("site" if bad and r=="publisher" else r))
        argv=["helper",*self.args,"--site-key-file",key("site"),"--publisher-key-file",key("publisher")]
        # Operation test only; independent input gathering is tested separately by exact original enrollment tests.
        with mock.patch.object(sys,"argv",argv),mock.patch.object(m,"owner_tty"),mock.patch.object(m,"management_inputs",
            return_value=(self.pins,self.keys,self.fps,self.roots)),mock.patch("builtins.input",return_value=decision),contextlib.redirect_stdout(io.StringIO()):
            m.main()
    def test_check_does_not_create_grants(self):
        self.execute("check");self.assertFalse(self.out.exists())
    @unittest.skipIf(os.name=="nt","offline private-key fallback is POSIX only; Windows requires the enrolled local agent")
    def test_real_signatures_and_scopes(self):
        self.execute("sign");raw=(self.out/"management.json").read_bytes()
        doc=m.obj(raw,True);self.assertEqual({k:doc[k] for k in self.fields},self.pins);self.assertEqual(doc["scope"],["rollback-retained-same-schema"])
        self.assertEqual(set(x.name for x in self.out.iterdir()),{"management.json","management.site.sig","management.publisher.sig","trusted-root.jsonl"})
        self.assertEqual((self.out/"trusted-root.jsonl").read_bytes(),self.roots)
        for role in ("site","publisher"):
            who="gfctl-ssh-management-"+role;ns=who+"-v1";sig=(self.out/(f"management.{role}.sig")).read_bytes()
            m.check_sig(self.bin,self.keys[role],who,ns,raw,sig)
            for pub,scope,content in ((self.keys[role],m.NS,raw),(self.keys[role],ns,raw+b" "),(self.keys["site" if role=="publisher" else "publisher"],ns,raw)):
                with self.assertRaises((ValueError,subprocess.SubprocessError)):m.check_sig(self.bin,pub,who,scope,content,sig)
    @unittest.skipIf(os.name=="nt","no Windows private-key pathname accepted")
    def test_cancel_or_key_reuse_never_places_partial_grant(self):
        for decision,bad in (("NO",False),("ТАК",True)):
            with self.assertRaises((ValueError,subprocess.SubprocessError)):self.execute("sign",decision=decision,bad=bad)
            self.assertFalse(self.out.exists())
if __name__=="__main__":unittest.main()
