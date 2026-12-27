#!/usr/bin/env python3
"""Offline focused tests of the exact generated first-transition helper. Private ephemeral fixture keys only."""
import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

path=Path(sys.argv.pop(1)).absolute()
m=types.ModuleType("checked_generated_first");m.__file__=str(path)
exec(compile(path.read_bytes(),str(path),"exec"),m.__dict__)
now=1999999999

class SignedFirst(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory()
        cls.base=Path(cls.tmp.name)
        cls.binary=m.kg()
        cls.keys={}
        for name in ("approval","site","publisher"):
            private=cls.base/name
            p=subprocess.run([cls.binary,"-q","-t","ed25519","-N","","-f",str(private)],capture_output=True,timeout=15)
            assert p.returncode==0
            cls.keys[name]=m.public_bytes(private.with_suffix(".pub"))[0]

    @classmethod
    def tearDownClass(cls):cls.tmp.cleanup()

    def test_windows_agent_only(self):
        for name in (r"\\box\key",r"Z:\keys\secret","/tmp/local-test"):
            with self.assertRaises(ValueError):m.windows_agent_only(name,"nt")
        m.windows_agent_only(None,"nt");m.windows_agent_only("/owner/.ssh/key","posix")

    def setUp(self):
        self.home=Path(self.enterContext(tempfile.TemporaryDirectory(dir=self.base)))
        self.machine="a"*64;self.fw="b"*64
        self.stock={"menu":"1"*64};legacy=m.sha(m.canon(self.stock))
        self.rep={"checks":{"identity":{"value":{"managed":{"machine_sha256":self.machine,"firmware_sha256":self.fw}}}},
                  "stage_inputs":{"stock":self.stock},"legacy_sha256":legacy}
        self.doc={"kind":"gf3-existing-v1-startup-identity/1","scope":"record-existing-gf3-data-only;no-deploy-no-migration-no-control",
             "request":"8"*32,"issued":now-5000,"expires":now-4700,"already_present":[None]*3,"initial_sha256":None,"token":"9"*32,
             "base":{"kit":m.PINS["kit_sha256"],"source":m.PINS["tool_source"],"machine":self.machine,"firmware":self.fw,
                     "volume":"gf3-data","database":"SQLite.db","local":{"database_owner":[1000,1000],"volume_owner":[1000,1000],
                     "volume_inode":[4,35],"database_inode":[4,39]},"stock":legacy,"trusted_parent_inode":[3,4],
                     "passive_generation":"gen-"+"c"*64,"passive_slot":m.PINS["passive_sha256"]},
             "live":{"boot":"d"*64,"scheduler":"e"*64,"docker":{"container":"f"*64,
                     "image":"sha256:845321b12de76c3c96e680caacdf73894db44484e9f980de5003398764577f81",
                     "socket_inode":[8,15],"started":"2026-12-27T09:38:00Z"}}}
        (self.home/"preflight.json").write_bytes(m.canon(self.rep))

    def signed(self,doc=None,*,role="site",ns=m.START_NS):
        raw=m.canon(self.doc if doc is None else doc)
        sig=m.sshsig(self.binary,self.keys[role],"gf3-hook-site",ns,raw,str(self.base/role))
        (self.home/"initial.json").write_bytes(raw);(self.home/"initial.json.sig").write_bytes(sig);return raw

    def verify(self):return m.initial_identity(self.home,self.keys,m.PINS,self.machine,self.binary,now)

    def test_real_openssh_site_signature_and_separate_approval_role(self):
        raw=self.signed();self.assertEqual(self.verify(),m.sha(raw))
        body=m.grant({"before":m.BASE,"target":m.PINS["target"]},self.machine,{"run":1,"attempt":2},now,now+1800)
        sig=m.sshsig(self.binary,self.keys["approval"],m.WHO,m.NS,body,str(self.base/"approval"))
        m.check_sig(self.binary,self.keys["approval"],m.WHO,m.NS,body,sig)
        with self.assertRaises(ValueError):m.check_sig(self.binary,self.keys["site"],m.WHO,m.NS,body,sig)

    def test_expired_creation_lease_is_not_new_permission(self):
        self.signed();self.assertEqual(len(self.verify()),64)  # historical identity witness only
        self.doc["issued"]=now+30;self.doc["expires"]=now+330;self.signed()
        with self.assertRaises(ValueError):self.verify()

    def test_no_self_site_or_wrong_namespace_or_byte_change(self):
        self.signed(role="approval")
        with self.assertRaises(ValueError):self.verify()
        self.signed(ns=m.NS)
        with self.assertRaises(ValueError):self.verify()
        self.signed()
        (self.home/"initial.json").write_bytes(m.canon(dict(self.doc,token="2"*32)))
        with self.assertRaises(ValueError):self.verify()

    def test_correct_signature_wrong_binding_is_still_refused(self):
        for key,value in (("source","0"*40),("kit","0"*64),("machine","c"*64),("firmware","9"*64),("volume","other"),
                          ("database","other.db"),("passive_slot","0"*64),("stock","0"*64),
                          ("trusted_parent_inode",[1,False])):
            with self.subTest(key=key):
                doc=copy.deepcopy(self.doc);doc["base"][key]=value;self.signed(doc)
                with self.assertRaises(ValueError):self.verify()
        doc=copy.deepcopy(self.doc);doc["base"]["local"]["database_inode"]=doc["base"]["local"]["volume_inode"]
        self.signed(doc)
        with self.assertRaises(ValueError):self.verify()

    def test_no_fabricated_renewal(self):
        self.doc["initial_sha256"]="9"*64;self.doc["already_present"]=[[1,3],None,None];self.signed()
        with self.assertRaises(ValueError):self.verify()

    def test_canonical_ci_not_pr_or_unprotected_or_substituted_target(self):
        def response(protected=True,sha=m.PINS["target"],repo_id=1086715477):
            return [{"id":repo_id,"full_name":m.REPO},{"name":"PROD2","protected":protected,
                    "commit":{"sha":sha,"commit":{"tree":{"sha":m.PINS["target_tree"]}}}}]
        with mock.patch.object(m,"gh",side_effect=response()),mock.patch.object(m,"ci",return_value={"run":22,"attempt":2}) as ci:
            self.assertEqual(m.source_ci(),{"run":22,"attempt":2});ci.assert_called_once_with(m.PINS["target"])
        for args in ({"protected":False},{"sha":"7"*40},{"repo_id":None}):
            with mock.patch.object(m,"gh",side_effect=response(**args)),mock.patch.object(m,"ci") as ci,self.assertRaises(ValueError):m.source_ci()
            ci.assert_not_called()

    def test_canonical_ci_refused_never_signs_or_writes(self):
        # Error is checked on the actual sign path before any local key use.
        out=self.home/"never"
        with mock.patch.object(m,"owner_tty"),mock.patch.object(m,"evidence",side_effect=ValueError("not a canonical push")),\
             mock.patch.object(m,"sshsig") as sign,mock.patch.object(sys,"argv",["first","sign","--kit",str(self.home),
             "--evidence",str(self.home),"--keys",str(self.home),"--out",str(out)]),self.assertRaises(ValueError):
            m.main()
        sign.assert_not_called();self.assertFalse(out.exists())

if __name__=="__main__":unittest.main()
