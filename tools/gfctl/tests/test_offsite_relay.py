"""Policy, topology and packaging contracts; native SSH/TLS/restic proof is a separate workflow."""
import copy
import hashlib
import importlib.util
import pathlib
import unittest
from unittest.mock import patch
import uuid

from gfctl.adapters import independent_restic,offsite_relay
from gfctl.core.lab import Blocked

ROOT=pathlib.Path(__file__).resolve().parents[3]
ROLE=ROOT/"deploy/bootstrap/roles/gfctl_installed"
spec=importlib.util.spec_from_file_location("optional_restic_policy",ROLE/"files/offsite_network.py")
net=importlib.util.module_from_spec(spec);spec.loader.exec_module(net)

class Relay(unittest.TestCase):
    def setUp(self):
        ids=[str(uuid.uuid4()) for n in range(5)]
        self.m=dict(run_id="a"*32,host_id="lab-b",vm_uuid=ids[0],machine_id="b"*32,instance="c"*32,
                    installation_id=ids[1],volume_id="vol-"+"d"*32)
        self.w=dict(run_id="a"*32,host_id="lab-b",vm_uuid=ids[0],source_disk_uuid=ids[2],
                    storage_vm_uuid=ids[3],storage_disk_uuid=ids[4],repository_id="e"*64,ca_sha256="f"*64,
                    network_id="gfctl-final-aaaaaaaa",append_only=True)
        self.pin="0"*64;self.c={"offsite":self.w,"offsite_network_sha256":self.pin}
        self.g={"kind":"gfctl-offsite-network/1","policy":net.POLICY,"binding":self.m,"offsite":self.w}

    def test_exact_signed_host_and_console_only_disclose_scoped_nonsecret_policy(self):
        value=net.public(self.m,self.c,self.g,self.w,self.pin)
        self.assertEqual(value,{"policy":net.POLICY,"ca_sha256":"f"*64,"host_id":"lab-b","grant_sha256":self.pin})
        for comp in (dict(self.g,endpoint="https://elsewhere.invalid"),dict(self.g,policy="all-tcp"),
                     dict(self.g,binding=dict(self.m,volume_id="vol-"+"1"*32))):
            with self.assertRaises(ValueError):net.public(self.m,self.c,comp,self.w,self.pin)
        with self.assertRaises(ValueError):net.public(self.m,dict(self.c,offsite_network_sha256="1"*64),self.g,self.w,self.pin)
        for override in (dict(storage_disk_uuid=self.w["source_disk_uuid"]),dict(vm_uuid=self.w["storage_vm_uuid"]),
                dict(network_id="foreign"),dict(append_only=1),dict(other="unexpected")):
            witness={**self.w,**override}
            with self.assertRaises(ValueError):net.public(self.m,{**self.c,"offsite":witness},{**self.g,"offsite":witness},witness,self.pin)

    def test_missing_or_unproven_effective_kernel_filters_refuse(self):
        rows=[{"id":11,"attach_type":"cgroup_inet_ingress"},{"id":12,"attach_type":"cgroup_inet_egress"}]
        net.bpf_types(rows)
        for omitted in ([],rows[:1],rows[1:],[dict(id=False,attach_type="ingress"),rows[1]],["not-proven"]):
            with self.assertRaises(ValueError):net.bpf_types(omitted)

    def test_parent_worker_remains_unix_only_and_has_no_direct_http_fallback(self):
        s=(ROOT/"deploy/bootstrap/roles/gfctl/files/gfctl-lab.service").read_text()
        self.assertIn("RestrictAddressFamilies=AF_UNIX\n",s)
        self.assertIn("IPAddressDeny=any\n",s);self.assertNotIn("IPAddressAllow",s)
        t=(ROLE/"files/gfctl-lab-offsite@.service").read_text()
        self.assertIn("DynamicUser=yes",t);self.assertIn("IPAddressDeny=any",t)
        self.assertIn("IPAddressAllow=192.0.2.13/32",t)
        self.assertIn("offsite_network.py armed",t);self.assertNotIn("CapabilityBoundingSet=CAP_",t)
        import inspect
        source=inspect.getsource(independent_restic.IndependentRepository._exec)
        self.assertIn("http+unix:",source);self.assertNotIn("rest:https:",source)
        self.assertEqual((offsite_relay.IP,offsite_relay.PORT),("192.0.2.13",8443))
        self.assertNotIn("ssl._create_unverified_context",inspect.getsource(offsite_relay))

if __name__=="__main__":unittest.main()
