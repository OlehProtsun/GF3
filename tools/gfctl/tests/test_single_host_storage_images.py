"""Real OpenSSH signatures over ordered, independently pinned OCI subjects; synthetic Docker projections."""
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

if sys.platform=="linux":
    from gfctl.adapters import single_host_storage_images as si
    from gfctl.adapters import same_host_cache_cleanup as cache
    from gfctl.contracts import canonical
    from gfctl.core.lab import Blocked


@unittest.skipUnless(sys.platform=="linux" and Path("/usr/bin/ssh-keygen").exists(),"Linux/OpenSSH receipts")
class SignedImages(unittest.TestCase):
    def setUp(self):
        self.home=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.key=self.home/"id"
        self.sign("-q","-t","ed25519","-N","","-f",str(self.key))
        pub=(self.home/"id.pub").read_text().split()[:2]
        self.keys=(si.PRINCIPAL+' namespaces="'+si.NS+'" '+" ".join(pub)+"\n").encode()
        self.boot="11111111-2222-3333-4444-555555555555"
        self.b=cache.RegisteredCache(self.home,(1,2,3),"c"*64,self.boot,"d"*32,101,2,"e"*64,"synthetic-only")
        self.state={"owner":"v2","active":None,"generation":2,"review":"f"*64}
        self.ctrl=SimpleNamespace(load=lambda:dict(self.state),boot_id=lambda:self.boot)
        self.doc={"kind":si.KIND,"realm":"isolated-synthetic","machine":self.b.machine,"instance":self.b.instance,
                  "admission_sha256":self.b.admission_sha256,"control_review":self.state["review"],
                  "issued":100,"expires":160,"slots":{}}
        self.files={};self.local={};self.resolved=[]
        for index,k in enumerate(si.SLOTS):
            char=str(index+1); rev=char*40
            dif=["sha256:"+char*64]
            cfg=canonical({"os":"linux","architecture":"amd64","rootfs":{"type":"layers","diff_ids":dif},
                           "config":{"Labels":{"org.opencontainers.image.revision":rev}}})
            cfgid=si.sha(cfg)
            m=canonical({"mediaType":si.MAN,"schemaVersion":2,"config":{"digest":cfgid,"size":len(cfg),"mediaType":si.CONFIG},
                       "layers":[{"digest":"sha256:"+str(index+3)*64,"size":23,"mediaType":si.OCI+"layer.v1.tar"}]})
            plat=si.sha(m)
            runtime=cfgid if index==0 else plat
            self.doc["slots"][k]={"release":rev,"platform_digest":plat,"config_digest":cfgid,"runtime_image_id":runtime,
                                  "id_semantics":"config-id-match" if index==0 else "descriptor-platform-id",
                                  "rootfs_chain_sha256":si.sha(canonical(dif))}
            self.files[k+"-manifest.json"]=m;self.files[k+"-config.json"]=cfg
            ref=runtime if index==0 else "gf3-gf3-app:rollback-testid"
            self.resolved.append((rev,ref))
            self.local[ref]=[runtime,"linux","amd64","layers",dif,rev,["local/gf3@"+plat],
                             None if index==0 else {"digest":plat,"size":len(m),"mediaType":si.MAN}]
        self.seal()

    def sign(self,*argv):
        p=subprocess.run(["/usr/bin/ssh-keygen",*argv],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=False)
        self.assertEqual(p.returncode,0)

    def seal(self,ns=None):
        f=self.home/("subject-"+str(len(list(self.home.iterdir()))))
        raw=canonical(self.doc); f.write_bytes(raw)
        self.sign("-q","-Y","sign","-n",ns or si.NS,"-f",str(self.key),str(f))
        self.files["release-set.json"]=raw; self.signature=f.with_suffix(".sig").read_bytes()

    def read(self):
        return si._read(self.ctrl,self.b,"a"*64,blob=lambda n,size:self.files[n],
                        verify=lambda raw:si._signed_bytes(raw,self.keys,self.signature,si.NS,si.PRINCIPAL),
                        release=lambda c:tuple(self.resolved),projection=lambda ref:self.local[ref],wall=lambda:135)

    def test_two_different_store_contracts_real_signatures_and_platforms(self):
        r=self.read()
        self.assertEqual(r.current_platform,self.doc["slots"]["current"]["platform_digest"])
        self.assertEqual(r.prior_image,self.doc["slots"]["prior"]["runtime_image_id"])
        self.assertNotEqual(r.current_platform,r.current_image)
        self.assertEqual(r.signed_set_sha256,hashlib.sha256(self.files["release-set.json"]).hexdigest())

    def test_foreign_purpose_grant_order_scope_or_tampered_signature(self):
        self.seal("unrelated-role")
        with self.assertRaises(Blocked): self.read()
        self.seal(); self.files["release-set.json"]+=b" "
        with self.assertRaises(Blocked): self.read()
        self.seal(); self.b=replace(self.b,admission_sha256="b"*64)
        with self.assertRaises(Blocked): self.read()
        self.b=replace(self.b,admission_sha256="e"*64); self.resolved.reverse()
        with self.assertRaises(Blocked): self.read()

    def test_tag_layer_and_wrong_manifest_never_satisfy_local_adapter(self):
        ref=self.resolved[0][1]
        old=self.local[ref][6]
        self.local[ref][6]=[]
        with self.assertRaises(Blocked):self.read()
        self.local[ref][6]=old
        self.local[ref][4]=["sha256:"+"7"*64]
        with self.assertRaises(Blocked):self.read()
        self.local[ref][4]=["sha256:"+"1"*64]
        self.files["prior-manifest.json"]+=b" "
        with self.assertRaises(Blocked):self.read()

    def test_current_owner_wrong_boot_expiry_and_untrusted_authority_never_accepted(self):
        self.state["owner"]="v1"
        with self.assertRaises(Blocked):self.read()
        self.state["owner"]="v2"; self.b=replace(self.b,boot="different")
        with self.assertRaises(Blocked):self.read()
        self.b=replace(self.b,boot=self.boot); self.doc["expires"]=120; self.seal()
        with self.assertRaises(Blocked):self.read()
        self.doc["expires"]=160; self.seal()
        self.keys=self.keys.replace(si.PRINCIPAL.encode(),b"*")
        with self.assertRaises(Blocked):self.read()

    def test_new_role_file_must_explicitly_authorize_the_same_previously_pinned_key(self):
        old=self.keys.replace(si.PRINCIPAL.encode(),b"gf3-hook-publisher").replace(si.NS.encode(),b"gf3-same-host-managed-hooks-publisher-v1")
        si._match_existing_key(self.keys,old,si.PRINCIPAL,si.NS,"gf3-hook-publisher","gf3-same-host-managed-hooks-publisher-v1")
        with self.assertRaises(Blocked):
            si._match_existing_key(old,old,si.PRINCIPAL,si.NS,"gf3-hook-publisher","gf3-same-host-managed-hooks-publisher-v1")
        parts=old.split(b" "); wrong=parts[-1]
        parts[-1]=bytes([ord("A") if wrong[0]!=ord("A") else ord("B")])+wrong[1:]
        with self.assertRaises(Blocked):
            si._match_existing_key(self.keys,b" ".join(parts),si.PRINCIPAL,si.NS,"gf3-hook-publisher","gf3-same-host-managed-hooks-publisher-v1")
