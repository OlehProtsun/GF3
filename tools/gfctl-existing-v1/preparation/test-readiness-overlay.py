#!/usr/bin/python3 -ISB
"""Local-only release tests. Pass a new output from augment-preparation.py. Never connects to a server."""
import argparse, ast, base64, contextlib, copy, fcntl, hashlib, importlib.util, io, json, os, re, runpy, shutil, stat, struct, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest.mock import patch
args=argparse.ArgumentParser(allow_abbrev=False);args.add_argument("--overlay",required=True,type=Path);args.add_argument("--install",required=True,type=Path);a=args.parse_args()
out=a.overlay.absolute();base=a.install.absolute();prep=out/"preparation-preview";receipt=json.loads((out/"READINESS-DELTA.json").read_bytes());tool=receipt["tool_source"]
pre=prep/("gf3-prod-preflight-"+tool[:7]+".py")
def module(path,name):
    s=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
p=module(pre,"preflight");d=module(prep/"draft-install.py","draft");f=module(prep/"first-transition/first-transition-owner.py","first")
root=Path(__file__).absolute().parent;A=module(root/"augment-preparation.py","augment")
def canon(x):return (json.dumps(x,ensure_ascii=True,sort_keys=True,separators=(",",":"))+"\n").encode()
def cli(script,*args,ok):
    r=subprocess.run(["/usr/bin/python3","-I","-S","-B",script,*map(str,args)],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=12)
    if (r.returncode==0)!=ok:raise AssertionError((r.returncode,r.stderr))
    return r
class Test(unittest.TestCase):
 def test_01_snapshotter_canonical_metadata_only(self):
    raw=json.dumps([["driver-type","io.containerd.snapshotter.v1"],["Other","PRIVATE-SENTINEL"]])
    with patch.object(p,"docker",return_value=raw) as cmd:
        self.assertEqual(p.daily_docker_store(),{"driver_type":"io.containerd.snapshotter.v1","target_descriptor_verified":False})
        cmd.assert_called_once_with("info","--format","{{json .DriverStatus}}")
 def test_02_store_classic_ambiguous_malformed_missing(self):
    yes=["driver-type","io.containerd.snapshotter.v1"]
    for raw in ([],None,{"driver-type":"io.containerd.snapshotter.v1"},[["Backing Filesystem","extfs"]],["io.containerd.snapshotter.v1"],[["note","io.containerd.snapshotter.v1"]],[[None,"io.containerd.snapshotter.v1"]],[yes,yes],[yes,["driver-type","classic"]]):
        with self.subTest(raw=raw),patch.object(p,"docker",return_value=json.dumps(raw)),self.assertRaises((p.Mismatch,p.Opaque)):p.daily_docker_store()
    with patch.object(p,"docker",return_value="PRIVATE-SENTINEL"),self.assertRaises(ValueError):p.daily_docker_store()
 def test_03_idle_real_files_untouched_never_locked(self):
    with tempfile.TemporaryDirectory() as td,patch.object(p,"_lock_parents"),patch.object(p,"_held_lock_ids",return_value=set()):
        v=[Path(td)/x for x in ("prepare","deploy")]
        for n in v:n.write_bytes(b"fixture");n.chmod(0o600)
        stamp=lambda n:(p.attrs(n.lstat()),n.lstat().st_atime_ns)
        before=list(map(stamp,v))
        with patch("fcntl.flock",side_effect=AssertionError("must not acquire any flock")):
            r=p._observed_lock_pair(v,os.geteuid(),os.getegid())
        self.assertEqual(list(map(stamp,v)),before);self.assertEqual(r["trusted_inodes"],2);self.assertTrue(r["observed_idle"] and r["not_a_fence"])
 def test_04_missing_each_file_never_created(self):
    for i in (0,1):
        with self.subTest(missing=i),tempfile.TemporaryDirectory() as td,patch.object(p,"_lock_parents"),patch.object(p,"_held_lock_ids",return_value=set()):
            v=[Path(td)/x for x in ("prepare","deploy")];v[i-1].touch()
            with self.assertRaisesRegex(p.Mismatch,"absent"):p._observed_lock_pair(v,os.geteuid(),os.getegid())
            self.assertFalse(os.path.lexists(v[i]))
 def test_05_insecure_mode_owner_gid_link_type(self):
    with tempfile.TemporaryDirectory() as td,patch.object(p,"_lock_parents"),patch.object(p,"_held_lock_ids",return_value=set()):
        a=Path(td)/"prepare";b=Path(td)/"deploy";a.touch();b.touch();u=os.geteuid();g=os.getegid()
        for uid,gid in ((u+1,g),(u,g+1)):
            with self.assertRaises(p.Mismatch):p._observed_lock_pair([a,b],uid,gid)
        for bits in (0o622,0o660):
            b.chmod(bits)
            with self.assertRaises(p.Mismatch):p._observed_lock_pair([a,b],u,g)
        b.unlink();b.symlink_to(a)
        with self.assertRaises(p.Mismatch):p._observed_lock_pair([a,b],u,g)
        b.unlink();os.link(a,b)
        with self.assertRaises(p.Mismatch):p._observed_lock_pair([a,b],u,g)
        b.unlink();os.mkfifo(b)
        with self.assertRaises(p.Mismatch):p._observed_lock_pair([a,b],u,g)
 def test_06_acl_changed_or_denied_refuses(self):
    with tempfile.TemporaryDirectory() as td,patch.object(p,"_lock_parents"),patch.object(p,"_held_lock_ids",return_value=set()):
        a=Path(td)/"prepare";b=Path(td)/"deploy";a.touch(mode=0o600);b.touch(mode=0o600);u=os.geteuid();g=os.getegid()
        with patch.object(p.os,"listxattr",return_value=["system.posix_acl_access"]),self.assertRaisesRegex(p.Mismatch,"acl"):p._observed_lock_pair([a,b],u,g)
        with patch.object(p.os,"listxattr",side_effect=PermissionError),self.assertRaises(PermissionError):p._observed_lock_pair([a,b],u,g)
        def replaced(fd):
            if a.lstat().st_ino==os.fstat(fd).st_ino:a.rename(a.with_name("old"));a.touch(mode=0o600)
            return []
        with patch.object(p.os,"listxattr",side_effect=replaced),self.assertRaisesRegex(p.Mismatch,"changed"):p._observed_lock_pair([a,b],u,g)
 def test_07_observed_held_and_waiting_lock(self):
    with tempfile.TemporaryDirectory() as td,patch.object(p,"_lock_parents"):
        a=Path(td)/"prepare";b=Path(td)/"deploy";a.touch();b.touch()
        st=b.lstat();j=f"{os.major(st.st_dev):02x}:{os.minor(st.st_dev):02x}:{st.st_ino}"
        for times in ((0,1),(1,0)):
            for typ in ("", "-> "):
                rows=[f"101: {typ}FLOCK ADVISORY WRITE 123 {j} 0 EOF\n".encode() if x else b"" for x in times]
                with self.subTest(times=times,typ=typ),patch.object(p,"read",side_effect=rows),self.assertRaisesRegex(p.Mismatch,"held-or-waiting"):p._observed_lock_pair([a,b],os.geteuid(),os.getegid())
        with b.open("rb") as fd:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            # /proc/locks includes real kernel lock when caller's view exposes it; do not silently pass a hidden namespace.
            with patch.object(p,"read",side_effect=lambda n,*_:Path(n).read_bytes()):
                self.assertIn((os.major(st.st_dev),os.minor(st.st_dev),st.st_ino),p._held_lock_ids())
                with self.assertRaisesRegex(p.Mismatch,"held"):p._observed_lock_pair([a,b],os.geteuid(),os.getegid())
 def test_08_bounded_kernel_format_unknown(self):
    with patch.object(p,"read",return_value=b"unrecognized kernel row"),self.assertRaises(p.Opaque):p._held_lock_ids()
 def test_09_gate_cannot_promote_old_or_claim_target(self):
    good=A.receipt_fixture()
    for function in (d.checked_readiness_inputs,f.checked_readiness_inputs):
        function({"checks":good})
        for check in good:
            for replacement in (None,{"state":"UNKNOWN"}, {"state":"MISMATCH"},False):
                x=copy.deepcopy(good)
                if replacement is None:x.pop(check)
                else:x[check]=replacement
                with self.subTest(fn=function.__name__,key=check),self.assertRaises(ValueError):function({"checks":x})
        for name,key,bad in (("daily_docker_store","target_descriptor_verified",0),("daily_docker_store","target_descriptor_verified",True),("stock_lock_pair","trusted_inodes",True),("stock_lock_pair","trusted_inodes",1),("stock_lock_pair","observed_idle",1),("stock_lock_pair","identity_sha256","0"*64),("stock_lock_pair","not_a_fence",False),("install_parent_acl","access_acl_absent",1)):
            x=copy.deepcopy(good);x[name]["value"][key]=bad
            with self.assertRaises(ValueError):function({"checks":x})
 def test_10_cross_group_public_identity_rejected_before_output(self):
    with tempfile.TemporaryDirectory() as td:
        tmp=Path(td);pubs=tmp/"keys";pubs.mkdir();roster={}
        # Only synthesize valid OpenSSH public *serialization*; no private key involved.
        for i,k in enumerate(d.ROLES):
            raw=b"\0\0\0\x0bssh-ed25519\0\0\0\x20"+bytes([i+1])*32;path=pubs/(k+".pub");path.write_bytes(b"ssh-ed25519 "+base64.b64encode(raw)+b"\n");roster[k]=d.H["public_bytes"](path)[1]
        bad=copy.deepcopy(roster);k="managed-site";old="passive-release"
        (pubs/(k+".pub")).write_bytes((pubs/(old+".pub")).read_bytes());bad[k]=bad[old];pins=pubs/"pins.json";pins.write_bytes(canon(bad));dest=tmp/"must-remain-absent"
        r=cli(prep/"draft-install.py","roles","--directory",pubs,"--pins",pins,"--out",dest,ok=False)
        self.assertIn(b"Reused public identity",r.stderr);self.assertFalse(dest.exists())
        with self.assertRaisesRegex(ValueError,"reused"):f.enrollment(f.common(),tmp,pubs,f.seal())
 def test_11_first_owner_rejects_historical_identity_even_with_new_sections(self):
    with tempfile.TemporaryDirectory() as td:
        base=Path(td);keys=base/"keys";keys.mkdir();roster={}
        for i,k in enumerate(d.ROLES):
            raw=b"\0\0\0\x0bssh-ed25519\0\0\0\x20"+bytes([i+1])*32;public=keys/(k+".pub");public.write_bytes(b"ssh-ed25519 "+base64.b64encode(raw)+b"\n");roster[k]=d.H["public_bytes"](public)[1]
        (keys/"pins.json").write_bytes(canon(roster));h="f"*64
        r={"kind":"GF3_HOST_OBSERVATION_ONLY_V1","candidate":f.OLD_TOOL,"result":"OBSERVED_SUBSET_OK_NOT_INSTALL_PERMISSION","production_install_authorized":False,"activation_authorized":False,"checks":{**A.receipt_fixture(),"identity":{"state":"PASS","value":{"host":"gf-prod-01","managed":{"machine_sha256":h}}},"active_release_and_checkout":{"state":"PASS","value":f.BASE}},"stage_inputs":{"host":{"machine_sha256":h}}}
        pf=base/"preflight.json";pf.write_bytes(canon(r))
        with self.assertRaisesRegex(ValueError,"initial accepted preflight"):f.enrollment(f.common(),base,keys,f.seal())
        r["candidate"]=tool;pf.write_bytes(canon(r));self.assertEqual(f.enrollment(f.common(),base,keys,f.seal())[2],h)
 def test_12_runbook_uses_actual_exposed_verbs_and_names(self):
    doc=(prep/"CLEAN-V1-RUNBOOK.uk.md").read_text()
    for n in ("gfctl-v2-offsite.timer","gfctl-offsite-backup.timer","/opt/gfctl-v2-live-tool","/opt/gfctl-v2-operator","COLD_PUBLICATION_COMPLETE_V1_ONLY","COLD_STOCK_V1_UNTOUCHED","SHA256","canonical","weekly","SSH_EXIT","StrictHostKeyChecking","не створює lock-файлів","DriverStatus"):self.assertIn(n,doc)
    for n in ("build-canonical","verify-canonical","import-canonical","observe-canonical"):
        self.assertIn("publisher_image.py "+n,doc);cli(base/"OWNER/publisher_image.py",n,"--help",ok=True)
    for path,args in ((base/"OWNER/daily-admission.py",["prepare-release","--help"]),(prep/"draft-install.py",["roles","--help"]),(prep/"owner-sign.py",["document","--help"]),(prep/"first-transition/first-transition-owner.py",["sign","--help"])):
        cli(path,*args,ok=True)
 def test_13_deterministic_checksum_roster(self):
    sums={}
    for line in (prep/"SHA256SUMS.txt").read_text().splitlines():
        h,n=line.split("  ",1);self.assertNotIn(n,sums);sums[n]=h
    self.assertEqual(set(sums),{str(p.relative_to(prep)) for p in prep.rglob("*") if p.is_file()}-{"SHA256SUMS.txt"})
    for n,pin in sums.items():self.assertEqual(hashlib.sha256((prep/n).read_bytes()).hexdigest(),pin)
    self.assertTrue(receipt["do_not_install"] and receipt["unchanged_inner_zip"]);self.assertFalse(receipt["production_install_authorized"])
 def test_14_generated_role_alias_bytes_match_purpose_and_registered_keys(self):
    with tempfile.TemporaryDirectory() as td:
        tmp=Path(td);pubs=tmp/"keys";pubs.mkdir();roster={}
        for i,k in enumerate(d.ROLES):
            raw=b"\0\0\0\x0bssh-ed25519\0\0\0\x20"+bytes([i+1])*32;path=pubs/(k+".pub");path.write_bytes(b"ssh-ed25519 "+base64.b64encode(raw)+b"\n");roster[k]=d.H["public_bytes"](path)[1]
        pins=pubs/"pins.json";pins.write_bytes(canon(roster));dest=tmp/"lines"
        cli(prep/"draft-install.py","roles","--directory",pubs,"--pins",pins,"--out",dest,ok=True)
        for k,r,who,ns in (("operator-cold","site","gf3-operator-cold","gf3-same-host-operator-commission-v1"),
                            ("startup-profile","site","gf3-managed-startup-site","gf3-single-host-managed-startup-v1"),
                            ("startup-qualification","publisher","gf3-managed-startup-publisher","gf3-single-host-startup-qualification-v1")):
            got=(dest/"managed"/k).read_bytes();self.assertEqual(got,(who+' namespaces="'+ns+'" ').encode()+(pubs/("managed-"+r+".pub")).read_bytes())
            self.assertEqual(len(got.splitlines()),1)
        self.assertEqual({x.name for x in (dest/"managed").iterdir()},{"site","publisher","approval","operator-cold","startup-qualification","startup-profile"})
 def test_15_unknown_helper_template_and_multiple_patch_anchors_refused(self):
    with self.assertRaisesRegex(ValueError,"unreviewed"):A.normalized("changed helper",tool,"first")
    with self.assertRaisesRegex(ValueError,"anchor"):A.one("aaa","a","b")
 def test_16_mount_fence_covers_new_destinations(self):
    base=b"1 0 0:1 / / rw - ext4 /dev/x rw\n"
    for dest in (b"/opt/gfctl-v2-live-tool",b"/opt/gfctl-v2-operator"):
        with self.subTest(dest=dest),patch.object(p,"read",return_value=base+b"2 1 0:21 / "+dest+b" rw - autofs fake rw\n"),self.assertRaises(p.Mismatch):p.mount_fence()
if __name__=="__main__":unittest.main(argv=[sys.argv[0]],verbosity=2)
