"""Portable admission and read-only hypervisor contracts; none of these qualify a cutover."""
import copy
from datetime import datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path, PureWindowsPath
import subprocess
import sys
import tempfile
import unittest

from gfctl.adapters import cutover_authority as a
from gfctl.core.lab import Blocked

spec = importlib.util.spec_from_file_location("vbox_fixture_witness", Path(__file__).resolve().parents[1] / "lab/vbox_fence_witness.py")
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)


class Admission(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.rows = []
        for j, host in enumerate(("lab-a", "lab-b"), start=1):
            c = str(j)
            uid = c*8+"-"+c*4+"-"+c*4+"-"+c*4+"-"+c*12
            self.rows.append(dict(host=host, uuid=uid, installation_id=uid, volume_id="vol-"+c*32, run=c*32,
                                  image_digest="sha256:"+"d"*64, backup_manifest_sha256="b"*64,
                                  fence_authority="fence-"+"c"*32))
        self.driver = "e"*64
        self.end = self.now + timedelta(seconds=90)
        self.doc = {"kind":"gfctl-disposable-cutover-admission-v1", "scope":"dispatch-only-no-writer-rights",
                    "epoch":"f"*32, "authority":self.rows[0]["fence_authority"], "driver_sha256":self.driver,
                    "controls":list(a.GATES), "issued_at":self.now.isoformat(),"expires_at":self.end.isoformat(),
                    **{k:{f:r[f] for f in a.ROW} for k,r in zip(("source","destination"), self.rows)}}

    def test_exact_pair_and_fresh_purpose(self):
        self.assertEqual(a.check_binding(self.doc, self.rows, self.driver, self.now),self.end)
        for key, value in (("scope","activate"), ("authority","fence-"+"a"*32),
                           ("epoch","not-an-epoch"), ("controls",list(a.GATES[:-1])), ("spare",True)):
            with self.subTest(field=key), self.assertRaises(Blocked):
                a.check_binding({**self.doc,key:value},self.rows,self.driver,self.now)

    def test_pair_direction_release_backup_and_driver_are_individually_bound(self):
        for key in a.ROW:
            rows=copy.deepcopy(self.rows)
            rows[1][key] = "2"*64 if key=="backup_manifest_sha256" else "different"
            with self.subTest(key=key), self.assertRaises(Blocked):
                a.check_binding(self.doc,rows,self.driver,self.now)
        for rows, driver in ((list(reversed(self.rows)),self.driver),(self.rows,"a"*64),([self.rows[0]],self.driver)):
            with self.subTest(rows=len(rows),driver=driver), self.assertRaises(Blocked):
                a.check_binding(self.doc,rows,driver,self.now)

    def test_short_lived_grant_and_strict_json(self):
        for now, delta in ((self.end,90),(self.now-timedelta(milliseconds=1),90),(self.now,301),(self.now,0)):
            with self.subTest(delta=delta,now=now), self.assertRaises(Blocked):
                a.check_binding({**self.doc,"expires_at":(self.now+timedelta(seconds=delta)).isoformat()},
                                self.rows,self.driver,now)
        for raw in (b'{"epoch":1,"epoch":1}',b'{"age":NaN}'):
            with self.assertRaises(ValueError):
                a.unique_json(raw)

    @unittest.skipUnless(sys.platform.startswith("linux") and Path("/usr/bin/openssl").is_file(), "native Linux OpenSSL required")
    def test_real_openssl_sealed_verification_exact_bytes(self):
        # Ephemeral test key / arbitrary text only. No site enrollment or stage receipt is created.
        with tempfile.TemporaryDirectory() as work:
            folder=Path(work)
            def openssl(*args):
                return subprocess.run([str(a.OPENSSL),*args],cwd=folder,check=True,stdin=subprocess.DEVNULL,
                                      capture_output=True,timeout=8).stdout
            openssl("genpkey","-algorithm","ED25519","-out","ephemeral.pem")
            pub=openssl("pkey","-in","ephemeral.pem","-pubout")
            raw=b"GF synthetic signature verifier input; never valid admission or proof\n"
            (folder/"text").write_bytes(raw)
            sig=openssl("pkeyutl","-sign","-rawin","-inkey","ephemeral.pem","-in","text")
            self.assertIsNone(a.verify_bytes(raw,sig,pub))
            with self.assertRaises(Blocked):
                a.verify_bytes(raw+b"X",sig,pub)
            with self.assertRaises(Blocked):
                a.verify_bytes(raw,sig[:63],pub)


class VBoxObservation(unittest.TestCase):
    def setUp(self):
        self.name="gf3ev-witness-01234567"
        self.root=PureWindowsPath(r"C:\fixture") / self.name
        self.e={"kind":"gfctl-disposable-observation-v1","vm_name":self.name,
                "vm_uuid":"11111111-1111-1111-1111-111111111111","medium_uuid":"22222222-2222-2222-2222-222222222222",
                "vbox_sha256":"a"*64}
        self.m={"name":self.name, "UUID":self.e["vm_uuid"], "hardwareuuid":self.e["vm_uuid"],
                "CfgFile":str(self.root/(self.name+".vbox")), "VMState":"poweroff", "autostart-enabled":"off",
                "storagecontrollername0":"GF3Witness","storagecontrollerportcount0":"1","storagecontrollertype0":"IntelAhci",
                **{"nic"+str(i):"none" for i in range(1,9)}, "GF3Witness-0-0":str(self.root/"witness.vdi"),
                "GF3Witness-ImageUUID-0-0":self.e["medium_uuid"]}
        self.medium={"State":"created","UUID":self.e["medium_uuid"],"Parent UUID":"base","Type":"normal (base)",
                     "Storage format":"VDI","Location":str(self.root/"witness.vdi"),
                     "In use by VMs":self.name+" (UUID: "+self.e["vm_uuid"]+")"}

    def machine(self, fields):
        return w.machine_state("\n".join(json.dumps(k)+"="+json.dumps(v) for k,v in fields.items()).encode(),self.e,self.root)

    def disk(self, fields, slot):
        return w.medium_state("\n".join(k+": "+v for k,v in fields.items()).encode(),self.e,self.root,slot)

    def test_enrollment_cannot_name_another_class(self):
        self.assertEqual(w.decode_enrollment(json.dumps(self.e),self.name),self.e)
        for name in ("lab-a","gf3ev-witness-1234",self.name+"/other"):
            with self.subTest(name=name), self.assertRaises(w.Unknown):
                w.decode_enrollment(json.dumps({**self.e,"vm_name":name}),name)

    def test_two_views_agree_only_for_identified_fixture(self):
        self.assertEqual(self.machine(self.m),"attached")
        self.assertEqual(self.disk(self.medium,"attached"),"fixture-reference-present")
        m={**self.m,"GF3Witness-0-0":"none"}
        del m["GF3Witness-ImageUUID-0-0"]
        self.assertEqual(self.machine(m),"slot-reported-empty")
        medium=dict(self.medium)
        del medium["In use by VMs"]
        self.assertEqual(self.disk(medium,"slot-reported-empty"),"no-reference-reported")
        with self.assertRaises(w.Unknown):
            self.disk(self.medium,"slot-reported-empty")
        with self.assertRaises(w.Unknown):
            self.disk(medium,"attached")

    def test_unreported_slot_or_different_topology_does_not_mean_fenced(self):
        for k, v in (("name","other"),("nic2","nat"),("VMState","running"),("autostart-enabled","on"),
                    ("storagecontrollername1","second"),("storagecontrollerportcount0","2"),
                    ("GF3Witness-0-0",""),("GF3Witness-ImageUUID-0-0","unknown")):
            with self.subTest(field=k), self.assertRaises(w.Unknown):
                self.machine({**self.m,k:v})
        with self.assertRaises(w.Unknown):
            self.machine({k:v for k,v in self.m.items() if not k.startswith("GF3Witness-")})
        with self.assertRaises(w.Unknown):
            self.disk({**self.medium,"Parent UUID":self.e["medium_uuid"]},"attached")


if __name__=="__main__":
    unittest.main()
