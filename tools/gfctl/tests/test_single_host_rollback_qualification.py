"""Private OpenSSH key and synthetic raw OCI for the release-qualification contract. No production trust or Docker."""
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

if sys.platform=="linux":
    from gfctl.adapters import single_host_rollback as r
    from gfctl.adapters import single_host_storage_images as si
    from gfctl.contracts import canonical
    from gfctl.contracts.production_observation import machine_binding
    from gfctl.tui import single_host_ops as ui


@unittest.skipUnless(sys.platform=="linux" and shutil.which("ssh-keygen"),"Linux/OpenSSH")
class Qualification(unittest.TestCase):
    def setUp(self):
        self.home=Path(self.enterContext(tempfile.TemporaryDirectory())); self.key=self.home/"id"
        self.sign("-t","ed25519","-N","","-f",str(self.key)); pub=" ".join(self.key.with_suffix(".pub").read_text().split()[:2])
        self.ctrl=SimpleNamespace(load=lambda:{"review":"b"*64})
        mid=b"e"*32+b"\n"
        self.files={r.TRUST:(r.PRINCIPAL+' namespaces="'+r.NS+'" '+pub+"\n").encode(),
          r.PUB:('gf3-hook-publisher namespaces="gf3-same-host-managed-hooks-publisher-v1" '+pub+"\n").encode(),
          Path("/etc/machine-id"):mid}
        self.q={"kind":r.NS+"/1","scope":"one-retained-prior;image-only;no-database-restore","machine":machine_binding(mid),
                "control_review":"b"*64,"issued":100,"expires":301,"source_tree":"f"*40,"target_tree":"e"*40,
                "migration_fingerprint":"4"*64,"schema":"3"*64,"history_sha256":"a"*64,"current_compose_sha256":"6"*64}
        d=self.d={"kind":"gfctl-verify-only-image-rollback-drill/1","checks":dict.fromkeys(r.HEALTH_FLAGS,True),"observations":{}}
        for k in ("source_tree","target_tree","migration_fingerprint","schema","history_sha256","current_compose_sha256"):
            d[k]=self.q[k]
        self.local={}
        for i,k in enumerate(("source","target"),1):
            ch=str(i); rev=ch*40; layers=["sha256:"+ch*64]
            cf=canonical({"os":"linux","architecture":"amd64","rootfs":{"type":"layers","diff_ids":layers},
                          "config":{"Labels":{"org.opencontainers.image.revision":rev}}})
            cfg=si.sha(cf)
            raw=canonical({"schemaVersion":2,"mediaType":si.MAN,"layers":[{"digest":"sha256:"+str(i+3)*64,
                      "size":41,"mediaType":si.OCI+"layer.v1.tar"}],"config":{"mediaType":si.CONFIG,"digest":cfg,"size":len(cf)}})
            plat=si.sha(raw); self.q[k]={"release":rev,"platform_digest":plat,"config_digest":cfg,"runtime_image_id":cfg,
               "id_semantics":"config-id-match","rootfs_chain_sha256":si.sha(canonical(layers))}
            d[k]=rev; d[k+"_id"]=cfg
            d["observations"]["before" if i==1 else "after"]={"release":rev,"git_tree":self.q[k+"_tree"],"image_id":cfg,
              "platform_digest":plat,"container_id":str(i+3)*64,"db_node":[10,20],"volume_node":[10,21],
              "schema":self.q["schema"],"history_sha256":self.q["history_sha256"],"logical_rows_sha256":"7"*64,
              "media_sha256":"8"*64,"ef_count":90,"pending_migrations":0,"https_status":200,"db_can_connect":True}
            self.files[r.ART/(k+"-platform.json")]=raw; self.files[r.ART/(k+"-config.json")]=cf
            self.local[cfg]=[cfg,"linux","amd64","layers",layers,rev,["local/gf3@"+plat],None]
        self.seal()
    def sign(self,*args):
        subprocess.run(["ssh-keygen","-q",*args],check=True,stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL,stdout=subprocess.DEVNULL)
    def seal(self,ns=None):
        d=canonical(self.d); self.files[r.ART/"restore-free-drill.json"]=d; self.q["drill_sha256"]=r._hash(d)
        raw=canonical(self.q); self.files[r.ART/"qualification.json"]=raw
        f=self.home/("subject"+str(len(list(self.home.iterdir())))); f.write_bytes(raw)
        self.sign("-Y","sign","-n",ns or r.NS,"-f",str(self.key),str(f))
        self.files[r.ART/"qualification.json.sig"]=Path(str(f)+".sig").read_bytes()
    def checked(self):
        with patch.object(si,"_projection",side_effect=lambda ref:self.local[ref]):
            return r._read_claim(self.ctrl,read=lambda f,limit:self.files[f],wall=lambda:200)
    def test_purpose_pinned_signature_and_real_raw_oci(self):
        q,sha=self.checked()
        self.assertEqual(q,self.q); self.assertEqual(sha,r._hash(self.files[r.ART/"qualification.json"]))
    def test_storage_grant_tag_only_substituted_drill_and_cross_schema_are_not_qualification(self):
        self.seal(si.NS)
        with self.assertRaises((ValueError,RuntimeError)): self.checked()
        self.seal()
        raw=self.files[r.ART/"restore-free-drill.json"]; self.files[r.ART/"restore-free-drill.json"]=raw+b" "
        with self.assertRaises((ValueError,RuntimeError)): self.checked()
        self.files[r.ART/"restore-free-drill.json"]=raw
        self.d["observations"]["after"]["schema"]="0"*64; self.seal()
        with self.assertRaises((ValueError,RuntimeError)): self.checked()
        self.d["observations"]["after"]["schema"]=self.q["schema"]; self.seal()
        self.local[self.q["target"]["runtime_image_id"]][6]=[]
        with self.assertRaises((ValueError,RuntimeError)): self.checked()
    def test_same_schema_different_business_rows_or_db_inode_is_rejected_even_when_signed(self):
        self.d["observations"]["after"]["logical_rows_sha256"]="0"*64; self.seal()
        with self.assertRaises((ValueError,RuntimeError)): self.checked()
        self.d["observations"]["after"]["logical_rows_sha256"]="7"*64
        self.d["observations"]["after"]["db_node"]=[10,999]; self.seal()
        with self.assertRaises((ValueError,RuntimeError)): self.checked()
    def test_ssh_dialog_does_not_execute_on_skim_or_wrong_sha(self):
        inp={"native":{"source":"a"*40,"target":"b"*40,"target_id":"sha256:"+"c"*64,"request":"1"*32,
                       "data":{"schema":"e"*64},"backup":{"request":"d"*32}}}
        with patch("gfctl.tui._require_plain_terminal"),patch.object(ui.backup,"open_controller",return_value=self.ctrl),\
             patch.object(r,"plan",return_value=inp),patch.object(r,"apply") as action,patch("builtins.input",return_value="ROLLBACK"),\
             redirect_stdout(StringIO()),redirect_stderr(StringIO()):
            self.assertEqual(ui.run_rollback(),1); action.assert_not_called()
