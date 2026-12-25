"""Nonproductive site-import parser, role and authorization tests; real openssh, synthetic OCI; no Docker effects."""
import base64,contextlib,hashlib,io,json,os,subprocess,tarfile,tempfile,types,unittest
from pathlib import Path
import site_image_import as s
import publisher_image as p
TOOL=Path(os.environ.get("GF3_PUBLISHER_TOOL_ROOT",str(Path(__file__).resolve().parents[1]/"first-bridge-linux-76e48eb/tree-wal")))
class Case(unittest.TestCase):
 def setUp(self):
  self.t=tempfile.TemporaryDirectory(dir=str(Path.home()));self.addCleanup(self.t.cleanup)
  self.r=Path(self.t.name);self.c=p.stock(TOOL,"deploy/security/gf3_same_host_control.py");self.ctl=types.SimpleNamespace(uid=os.geteuid())
 def signed(self,role,ns,body):
  key=self.r/role+".key" if False else self.r/(role+".key")
  subprocess.run(("ssh-keygen","-q","-t","ed25519","-N","","-f",str(key)),check=True,capture_output=True)
  pub=key.with_suffix(".key.pub").read_bytes().split()[1]
  # Exact enrolled role string accepted by the genuine stock c003 first-transition verifier.
  anchor={"publisher":"gf3-same-host-managed-hooks-publisher-v1","site":"gf3-same-host-managed-hooks-site-v1","approval":"gf3-same-host-managed-hooks-stage-approval-v1"}[role]
  (self.r/role).write_bytes((f'gf3-hook-{role} namespaces="{anchor}" ssh-ed25519 ').encode()+pub+b"\n")
  result=subprocess.run(("ssh-keygen","-Y","sign","-n",ns,"-f",str(key)),input=body,capture_output=True,check=True)
  return result.stdout,"SHA256:"+base64.b64encode(hashlib.sha256(base64.b64decode(pub)).digest()).decode().rstrip("=")
 def test_01_real_three_separate_role_signatures(self):
  raw=b'{"fixture":true}\n'
  self.signed("site","unused",raw)
  psig,f=self.signed("publisher",s.PUBLISHER_NAMESPACE,raw)
  asig,_=self.signed("approval",s.APPROVAL_NAMESPACE,raw)
  self.assertEqual(s.verify_role(self.c,self.ctl,self.r,raw,psig,"publisher",s.PUBLISHER_PRINCIPAL,s.PUBLISHER_NAMESPACE),f)
  s.verify_role(self.c,self.ctl,self.r,raw,asig,"approval",s.APPROVAL_PRINCIPAL,s.APPROVAL_NAMESPACE)
  # Genuine stock first approval parser verifies the exact SAME enrolled approval line/role.
  # Only test isolation changes the trust directory; namespace/verification bytes remain stock.
  original_key=self.c.STARTUP_KEY
  self.c.STARTUP_KEY=self.r/"startup-profile"
  try:
   key=self.r/"approval.key"
   stocksig=subprocess.run(("ssh-keygen","-Y","sign","-n","gf3-single-host-first-transition-v1","-f",str(key)),input=raw,check=True,capture_output=True).stdout
   self.c.verify_first_approval(raw,stocksig,uid=self.ctl.uid)
   wrong=self.r/"approval";good=wrong.read_bytes()
   wrong.write_bytes(good.replace(b"hooks-stage-approval-v1",b"hooks-approval-stage-approval-v1"))
   with self.assertRaises((ValueError,self.c.Refused)):s.verify_role(self.c,self.ctl,self.r,raw,asig,"approval",s.APPROVAL_PRINCIPAL,s.APPROVAL_NAMESPACE)
   with self.assertRaises(self.c.Refused):self.c.verify_first_approval(raw,stocksig,uid=self.ctl.uid)
   wrong.write_bytes(good)
  finally:self.c.STARTUP_KEY=original_key

  for altered,sig,role,pr,ns in ((raw+b"x",asig,"approval",s.APPROVAL_PRINCIPAL,s.APPROVAL_NAMESPACE),
      (raw,psig,"approval",s.APPROVAL_PRINCIPAL,s.APPROVAL_NAMESPACE),
      (raw,asig,"approval",s.APPROVAL_PRINCIPAL,"bad-purpose")):
   with self.assertRaises((ValueError,self.c.Refused)):s.verify_role(self.c,self.ctl,self.r,altered,sig,role,pr,ns)
 def test_02_plan_expiry_and_exact_inventory(self):
  subj={"machine":"fixture","generation":2,"image":"x"};plan=s.make_plan(subj,100)
  s.check_plan(plan,subj,399)
  for state,now in ((subj,400),(subj,99),({**subj,"generation":3},110)):
   with self.assertRaises(ValueError):s.check_plan(plan,state,now)
 def test_03_old_inventory_preserved(self):
  old={"images":[{"ID":"sha256:"+"a"*64}],"containers":["c"],"volumes":["v"],"networks":["n"]}
  row={"platform_digest":"sha256:"+"b"*64}
  s.preserved(old,{**old,"images":old["images"]+[{"ID":row["platform_digest"]}]},row)
  for after in ({**old,"volumes":[]},{**old,"images":[]},{**old,"images":old["images"]+[{"ID":"sha256:"+"c"*64}]}):
   with self.assertRaises(ValueError):s.preserved(old,after,row)
 def make_index(self,ann,extra=False,foreign_manifest=False):
  tgt="a"*40;platform="sha256:"+"b"*64;cfg="sha256:"+"c"*64;layer="sha256:"+"d"*64
  item={"mediaType":"application/vnd.oci.image.manifest.v1+json","digest":platform,"annotations":ann}
  idx={"manifests":[item]+([item] if extra else [])};manifest={"config":{"digest":cfg},"layers":[{"digest":layer}]}
  docs={"index.json":idx,"blobs/sha256/"+platform[7:]:manifest}
  if foreign_manifest:docs["manifest.json"]=[{"Config":"blobs/sha256/"+cfg[7:],"Layers":["blobs/sha256/"+layer[7:]],"RepoTags":["gf3-web:latest"]}]
  with tarfile.open(self.r/"image.oci.tar","w") as ar:
   for n,obj in docs.items():
    b=p.canonical(obj);m=tarfile.TarInfo(n);m.size=len(b);ar.addfile(m,io.BytesIO(b))
  return {"target":tgt,"platform_digest":platform,"config_digest":cfg}
 def test_04_tag_scope(self):
  tgt="a"*40;ann={"io.containerd.image.name":"docker.io/library/gf3-publisher-local:"+tgt,"org.opencontainers.image.ref.name":tgt}
  row=self.make_index(ann);self.assertEqual(len(s.only_safe_names(self.r,row)),2)
  for bad in ({"io.containerd.image.name":"docker.io/library/gf3-web:latest"},{"org.opencontainers.image.ref.name":tgt}):
   row=self.make_index(bad)
   with self.assertRaises(ValueError):s.only_safe_names(self.r,row)
  for kw in ({"extra":True},{"foreign_manifest":True}):
   row=self.make_index(ann,**kw)
   with self.assertRaises(ValueError):s.only_safe_names(self.r,row)
if __name__=="__main__":unittest.main(verbosity=2)
