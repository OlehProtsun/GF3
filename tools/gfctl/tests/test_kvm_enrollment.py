"""Policy boundary and immutable media tests. These never claim QEMU, root, GPG or a complete installation."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

LAB=Path(__file__).resolve().parents[1]/"lab"
def module(name):
    sp=importlib.util.spec_from_file_location(name,LAB/(name+".py"))
    mod=importlib.util.module_from_spec(sp);sp.loader.exec_module(mod);return mod

publisher=module("kvm_enrollment")
probe=module("kvm_guest_volume")
wrapper=module("kvm_installed_qualification")

def records():
    uid="fb195e13-17a4-4c0a-a608-936e486ed3e0"
    bid="c063a940-7184-46da-8a58-be40b6119667"
    ident={"run":"23"*16,"volume_id":"vol-"+"81"*16}
    net="user,id=g0,restrict=on,ipv6=off,net=192.0.2.0/24,host=192.0.2.2,dhcpstart=192.0.2.15,hostfwd=tcp:127.0.0.1:54911-192.0.2.15:22"
    q={"kind":"gf3-ephemeral-qemu/1","egress_denied":True,"serial_console":True,"firmware_console_independent":True,
       "shared_mounts":0,"accel":"KVM","guest_address":"192.0.2.15","port":54911,"host_netdev":net,
       "vm_uuid":uid,"boot_id":bid,"machine_id":"43"*16}
    f={"kind":"gfctl-native-fresh-volume/1","v1_disabled":True,"empty_docker":True,"delivery_sinks":"loopback-only",
       "policy_rc_sha256":publisher.POLICY,**{k:q[k] for k in ("vm_uuid","machine_id","boot_id")},**ident}
    return ident,q,f,net

class TestQemuEnrollment(unittest.TestCase):
    def test_exact_fresh_records_and_mutual_identity(self):
        id_,q,f,net=records()
        self.assertEqual(publisher.observed(q,f,id_),net)
        for k,bad in (("boot_id",q["vm_uuid"]),("vm_uuid",q["boot_id"]),("machine_id","55"*16),("volume_id","vol-"+"19"*16),
                      ("run","6"*32),("empty_docker",False),("v1_disabled",False),("delivery_sinks","all"),("policy_rc_sha256","8"*64)):
            with self.subTest(field=k),self.assertRaises(ValueError):publisher.observed(q,{**f,k:bad},id_)

    def test_rejects_routed_even_if_receipt_says_blocked(self):
        id_,q,f,net=records()
        for bad in (net.replace(",ipv6=off",""),net.replace("restrict=on","restrict=off"),net.replace("127.0.0.1","0.0.0.0"),
                    net.replace("54911","24911"),net+",hostfwd=tcp:127.0.0.1:50001-192.0.2.15:22"):
            with self.subTest(value=bad),self.assertRaises(ValueError): publisher.observed({**q,"host_netdev":bad},f,id_)
        for key,bad in (("port",24911),("accel","TCG"),("shared_mounts",1),("serial_console",False),("egress_denied",False),
                       ("firmware_console_independent",False),("guest_address","127.0.0.1"),("kind","gfctl-clean-oci-hosted-netns/1")):
            with self.subTest(key=key),self.assertRaises(ValueError):publisher.observed({**q,key:bad},f,id_)

    def test_exact_public_plan_and_wrong_fresh_source(self):
        from test_public_host_commands import sample, public
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp);h=path/"lab-a";h.mkdir();proof=h/"proof.json"
            doc=sample("lab-a");proof.write_text(json.dumps(doc));proof.chmod(0o600);h.chmod(0o700);path.chmod(0o700)
            code,plan,_=public("bootstrap","--host","lab-a","--scenario","new","--controller-dir",str(path))
            self.assertEqual(code,0)
            wrapper.eligible(plan,doc,{"oci_platform_digest":doc["image_digest"]})
            bad=deepcopy(plan);bad["current"]["vms"][0]["volume_id"]="vol-"+"e"*32
            with self.assertRaises(ValueError):wrapper.eligible(bad,doc,{"oci_platform_digest":doc["image_digest"]})
            with self.assertRaises(ValueError):wrapper.eligible(plan,doc,{"oci_platform_digest":"sha256:"+"e"*64})
            bad=deepcopy(plan);bad["consent"]["review_digest"]="e"*64
            with self.assertRaises(ValueError):wrapper.eligible(bad,doc,{"oci_platform_digest":doc["image_digest"]})

    def test_disconnected_session_is_an_actual_private_ssh_connection(self):
        self.assertEqual(wrapper.conn("CONN 192.0.2.2 55322 192.0.2.15 22"),["192.0.2.2","55322","192.0.2.15","22"])
        for src in ("CONN 203.0.113.1 55432 192.0.2.15 22","CONN 192.0.2.2 xx 192.0.2.15 22",
                    "CONN 192.0.2.2 42111 192.0.2.15 443","NO_SSH"):
            with self.subTest(src=src),self.assertRaises(ValueError):wrapper.conn(src)

    def test_raw_json_enrollment_rejects_duplicate_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"facts";p.write_bytes(b'{"kind":"a","kind":"b"}')
            with self.assertRaises(ValueError):publisher.readj(p)

    def test_no_nonrunner_or_nonowner_key_creation(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as temp,patch.dict("os.environ",{},clear=True):
            state=Path(temp)/"gf3-r4-issuer-fake"
            with self.assertRaises(ValueError): publisher.owned(state,new=True)
            self.assertFalse(state.exists())

    def test_unrelated_current_machine_not_a_fresh_identity(self):
        import argparse
        with self.assertRaises((ValueError,AttributeError)):
            probe.fresh(argparse.Namespace(vm_uuid="no",boot_id="no",run="0"*32,volume="vol-"+"1"*32,fixture_sha256="2"*64))

if __name__=="__main__":unittest.main()
