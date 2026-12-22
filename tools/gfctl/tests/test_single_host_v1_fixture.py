"""Synthetic tests of the single-host fixture contract, not evidence that a guest booted."""
from pathlib import Path
import copy
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"lab/single_host"))
import accept,lock_probe

SHA="8d0bb090a0275b424115034d98c6fbdf98572b46"
TRIAL="1"*32;MACHINE="d"*64
VM="00000000-0000-0000-0000-000000000001"
BOOT="00000000-0000-0000-0000-000000000002"
POST="00000000-0000-0000-0000-000000000003"

def h(i,n=64):return f"{i:0{n}x}"

def fixture():
    anchors={k:{"sha256":v,"device":5,"inode":i+1,"uid":0,"gid":0,"mode":0o600}
             for i,(k,v) in enumerate({**accept.GUARD_PINS,"menu":accept.MENU,"active-manifest":h(40)}.items())}
    base={"legacy":anchors,"locks":{"prepare":{"device":2,"inode":90},"deploy":{"device":3,"inode":89},
                    "order":["prepare","deploy"],"external_contention_test":False},
          "data":{"database_device":5,"database_inode":89,"restored_ef_history_sha256":h(78),"recovery_manifest_sha256":h(79),
                  "original_gif_sha256":accept.GIF,"active_business_row_sha256":h(80)},
          "app":{"id":h(81),"image":"sha256:"+h(85),"restart":"unless-stopped"},
          "proxy":{"id":h(82),"image":"sha256:"+h(86),"restart":"unless-stopped"},
          "https_db":True,"one_data_writer":True,"guard":{"timer_active":True,"timer_enabled":True,
                  "boot":BOOT,"run_id":h(89,32),"age":2,"pending_next_s":None},
          "owner":"v1","tool_sha":None,"worker_running":False}
    steps=[]
    for i,phase in enumerate(accept.PHASES):
        boot=POST if i==5 else BOOT
        obs=copy.deepcopy(base);obs["owner"]=accept.OWNERS[i]
        receipt={"action":accept.ACTIONS[i],"source":SHA,"request_id":h(i,32) if i in (1,2,3,4) else None,
                 "plan_sha256":h(i+200) if i in (1,2,3,4) else None,
                 "receipt_sha256":h(i+300) if i in (1,2,3,4) else None,
                 "boot":boot,"same_request_readback":True if i in (1,2,3,4) else None,
                 "denials":sorted(accept.MANDATORY_DENIES.get(phase,{})),"disposable_only":True,
                 "engine_sha256":accept.GUARD_PINS["gf3_release.py"] if i in (2,3) else None,
                 "ownership_receipt_sha256":h(i+400) if i in (2,3) else None,
                 "exact_operation_verified":i in (2,3)}
        if i in (1,2,3):obs["tool_sha"]=h(99)
        if i==2:obs["locks"]["external_contention_test"]=True
        if i==5:
            obs["guard"].update(boot=boot,run_id=h(990,32))
            obs["locks"]["deploy"]["inode"]+=44
        steps.append({"phase":phase,"boot":boot,"observed":1797000000+i,
                      "active_row_evidence":{"source":"fresh-online-capture","observed":1797000000+i,"sha256":h(i+600)},
                      "evidence_sha256":h(i+500),"action":receipt,"observation":obs})
    return {"kind":"gfctl-single-host-acceptance/1","scope":accept.SCOPE,"candidate":SHA,"trial":TRIAL,"vm":VM,
            "machine_sha256":MACHINE,"topology":{"vm_uuid":VM,"phase":"single-host-v1-adoption","offsite":False,"vcpus":2,
               "guest_ram_mib":3940,"shared_mounts":0,"default_routes":0,"qmp_attested":True,"private_loopback_only":True},
            "test_issuer_only":True,"stages":steps}

class SingleHostEvidence(unittest.TestCase):
    def effect(self,doc=None):
        return accept.evaluate(fixture() if doc is None else doc,SHA)
    def test_explicit_partial_then_transcript_review_only(self):
        partial=fixture();partial["stages"]=partial["stages"][:2]
        self.assertEqual(self.effect(partial)["next"],"controlled-v2")
        out=self.effect()
        self.assertEqual(out["result"],"SIGNED_LAB_TRANSCRIPT_REVIEW_ONLY")
        self.assertIs(out["production_authority"],False)
        self.assertIs(out["native_acceptance_asserted_by_this_tool"],False)
        self.assertIs(out["writer_grant_issued"],False)
    def test_wrong_role_plan_and_request_replay_refuse(self):
        for field,value in (("engine_sha256",h(0)),("denials",[]),("request_id",h(1,32)),
                            ("same_request_readback",False),("exact_operation_verified",False)):
            doc=fixture();doc["stages"][2]["action"][field]=value
            with self.subTest(field=field),self.assertRaises(ValueError):self.effect(doc)
    def test_ownership_not_inferred_from_software_slot(self):
        doc=fixture();doc["stages"][1]["observation"]["owner"]="v2"
        with self.assertRaisesRegex(ValueError,"writer ownership"):self.effect(doc)
        doc=fixture();doc["stages"][3]["observation"]["worker_running"]=True
        with self.assertRaisesRegex(ValueError,"v1-owned mode"):self.effect(doc)
        doc=fixture();doc["stages"][2]["observation"]["locks"]["external_contention_test"]=False
        with self.assertRaisesRegex(ValueError,"lock contention"):self.effect(doc)
    def test_tool_only_phase_leaves_data_and_running_v1_unchanged(self):
        mod=[("app","id",h(0)),("database","database_inode",2),("legacy","menu","relayout")]
        for fields in mod:
            doc=fixture();obs=doc["stages"][1]["observation"]
            if fields[0]=="database":obs["data"][fields[1]]=fields[2]
            elif fields[0]=="legacy":obs["legacy"]["menu"]["inode"]+=1
            else:obs["app"]["id"]=h(0)
            with self.subTest(fields=fields),self.assertRaises(ValueError):self.effect(doc)
    def test_reboot_actual_guard_or_verified_pending_never_replay(self):
        doc=fixture();obs=doc["stages"][-1]["observation"]
        obs["guard"].update(run_id=None,age=None,pending_next_s=300)
        self.assertEqual(self.effect(doc)["result"],"PARTIAL_WAITING_FOR_GUARD")
        obs["guard"].update(run_id=h(89,32),age=2,pending_next_s=None)
        with self.assertRaisesRegex(ValueError,"Guard run replayed"):self.effect(doc)
    def test_single_guest_no_routes_no_duplicate_proof(self):
        doc=fixture();doc["topology"]["default_routes"]=1
        with self.assertRaisesRegex(ValueError,"topology"):self.effect(doc)
        doc=fixture();doc["stages"][1]["evidence_sha256"]=doc["stages"][0]["evidence_sha256"]
        with self.assertRaisesRegex(ValueError,"repeated"):self.effect(doc)
        doc=fixture();doc["test_issuer_only"]=False
        with self.assertRaisesRegex(ValueError,"foreign"):self.effect(doc)
    def test_not_reusing_empty_clone_or_old_readback_after_transition(self):
        for field,value in (("source","immutable-restored-clone"),("observed",1796999000),("sha256",h(600))):
            doc=fixture();doc["stages"][1]["active_row_evidence"][field]=value
            with self.subTest(field=field),self.assertRaisesRegex(ValueError,"fresh independent active"):
                self.effect(doc)
        doc=fixture();doc["stages"][2]["observation"]["data"]["active_business_row_sha256"]=h(700)
        with self.assertRaisesRegex(ValueError,"data identity drift"):self.effect(doc)
    def test_raw_receipts_hash_must_match_exact_fixed_stage_files(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);doc=fixture()
            for i,stage in enumerate(doc["stages"]):
                for suffix,target,field in (("observation",stage,"evidence_sha256"),
                                            ("active-row",stage["active_row_evidence"],"sha256")):
                    raw=accept.canon({"scope":"synthetic-only","i":i,"example":suffix})
                    p=root/f"{i:02d}-{stage['phase']}.{suffix}.json";p.write_bytes(raw);target[field]=accept.sha(raw)
            self.effect(doc);accept.match_evidence_files(root,doc)
            p.write_bytes(b"another proof")
            with self.assertRaisesRegex(ValueError,"differs from signed evidence"):
                accept.match_evidence_files(root,doc)
    @unittest.skipUnless(Path("/usr/bin/openssl").is_file(),"local test openssl needed")
    def test_real_test_only_signature_wrong_key_or_noncanonical_refused(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);payload=root/"bytes";key=root/"fixture-signing";pub=root/"fixture-public"
            def crypto(*args):
                return subprocess.run(["/usr/bin/openssl",*map(str,args)],check=True,stdin=subprocess.DEVNULL,
                                      stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=8).stdout
            crypto("genpkey","-algorithm","ED25519","-out",key)
            p=crypto("pkey","-in",key,"-pubout")
            raw=accept.canon(fixture());payload.write_bytes(raw)
            sig=crypto("pkeyutl","-sign","-rawin","-inkey",key,"-in",payload)
            doc=accept.verify_envelope(raw,sig,p,accept.sha(p))
            self.assertEqual(self.effect(doc)["stages"],list(accept.PHASES))
            with self.assertRaisesRegex(ValueError,"key pin"):accept.verify_envelope(raw,sig,p,h(0))
            with self.assertRaisesRegex(ValueError,"signature"):accept.verify_envelope(raw+b" ",sig,p,accept.sha(p))
            payload.write_bytes(raw+b" ")
            padded=crypto("pkeyutl","-sign","-rawin","-inkey",key,"-in",payload)
            with self.assertRaisesRegex(ValueError,"noncanonical"):accept.verify_envelope(raw+b" ",padded,p,accept.sha(p))

@unittest.skipUnless(os.name=="posix","real Linux flock fixture")
class LocalLockContention(unittest.TestCase):
    def test_real_independent_lock_contention_then_release(self):
        with tempfile.TemporaryDirectory() as p:
            a,b=(Path(p)/n for n in ("prepare","deploy"))
            a.write_bytes(b"fixture-a");b.write_bytes(b"fixture-b")
            before=[(x.stat().st_ino,x.read_bytes()) for x in (a,b)]
            result=lock_probe.run(a,b)
            self.assertTrue(result["external_contention_test"])
            self.assertEqual(result["order"],["prepare","deploy"])
            self.assertEqual(before,[(x.stat().st_ino,x.read_bytes()) for x in (a,b)])
    def test_probe_never_creates_missing_lock_or_uses_symlink(self):
        with tempfile.TemporaryDirectory() as p:
            a,b=(Path(p)/n for n in ("prepare","deploy"));a.touch()
            with self.assertRaises(OSError):lock_probe.run(a,b)
            self.assertFalse(b.exists())
            b.symlink_to(a)
            with self.assertRaises(ValueError):lock_probe.run(a,b)

if __name__=="__main__":unittest.main()
