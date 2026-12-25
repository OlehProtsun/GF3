"""Pure config classification and log redaction; never starts Docker/containerd."""
import pathlib,tempfile,unittest
import probe_private_containerd as d
class Probe(unittest.TestCase):
 def setUp(self):
  self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup)
  self.p=pathlib.Path(self.t.name)
  self.plan={"ctroot":self.p/"root","ctstate":self.p/"state","csock":self.p/"ct.sock"}
  self.disabled='disabled_plugins=["io.containerd.grpc.v1.cri","io.containerd.cri.v1.images","io.containerd.cri.v1.runtime","io.containerd.nri.v1.nri"]\n'
 def base(self,v):
  return f'version={v}\nroot="{self.plan["ctroot"]}"\nstate="{self.plan["ctstate"]}"\n'+self.disabled
 def test_v3_known_derived_private_ttrpc(self):
  text=self.base(3)+f'[grpc]\naddress="{self.plan["csock"]}"\ntcp_address=""\n[ttrpc]\naddress=""\n[debug]\naddress=""\n'
  proof=d.inspect_effective(text.encode(),self.plan);self.assertTrue(proof["all_effective_private"]);self.assertEqual(proof["ttrpc_endpoint"],"exact-private")
 def test_v4_legacy_grpc_ignored_global_default_refused(self):
  text=self.base(4)+f'[grpc]\naddress="{self.plan["csock"]}"\n[plugins."io.containerd.server.v1.grpc"]\naddress="/run/containerd/containerd.sock"\n[plugins."io.containerd.server.v1.ttrpc"]\naddress="/run/containerd/containerd.sock.ttrpc"\n'
  proof=d.inspect_effective(text.encode(),self.plan);self.assertFalse(proof["all_effective_private"]);self.assertEqual(proof["grpc_endpoint"],"system-default");self.assertEqual(proof["ttrpc_endpoint"],"system-default")
 def test_v4_explicit_two_private_plugins_and_nri(self):
  text=self.base(4)+f'[plugins."io.containerd.server.v1.grpc"]\naddress="{self.plan["csock"]}"\n[plugins."io.containerd.server.v1.ttrpc"]\naddress="{self.plan["csock"]}.ttrpc"\n'
  self.assertTrue(d.inspect_effective(text.encode(),self.plan)["all_effective_private"])
  self.assertFalse(d.inspect_effective(text.replace('io.containerd.nri.v1.nri','other').encode(),self.plan)["all_effective_private"])
  self.assertFalse(d.inspect_effective(text.replace(f'{self.plan["csock"]}.ttrpc','/run/containerd/containerd.sock.ttrpc').encode(),self.plan)["all_effective_private"])
 def test_bounded_sanitized_nonreproducing_safe_error(self):
  raw='level=error msg="failed to load plugin" error="permission denied /run/containerd/containerd.sock token=fixturesecret"\nctr: context deadline exceeded https://test.invalid/private'
  result=d.bounded_logs(raw,[self.p]);joined=str(result)
  self.assertTrue(result["categories"]["permission_or_security"]);self.assertTrue(result["categories"]["readiness_timeout"]);self.assertTrue(result["system_socket_mentioned"])
  for secret in ('fixturesecret','test.invalid','/run/containerd/containerd.sock'):self.assertNotIn(secret,joined)
if __name__=="__main__":unittest.main(verbosity=2)
