"""Short diagnostic pure source/regression tests; no Docker or network execution."""
import copy, gzip, hashlib, io, json, os, struct, subprocess, sys, tarfile, tempfile, types, unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
import probe_umask_ab as p

def fake_elf(interp=False):
    data=bytearray(120);data[:6]=b"\x7fELF\x02\x01"
    struct.pack_into("<HH",data,16,2,62);struct.pack_into("<Q",data,32,64);struct.pack_into("<HH",data,54,56,1)
    struct.pack_into("<I",data,64,3 if interp else 1);return bytes(data)
def tar_bytes(files):
    out=io.BytesIO()
    with tarfile.open(fileobj=out,mode="w") as t:
        for name,raw,mode,uid in files:
            i=tarfile.TarInfo(name);i.mode=mode;i.uid=i.gid=uid;i.size=len(raw);t.addfile(i,io.BytesIO(raw))
    return out.getvalue()
def make_oci(elf,wrong_user=False,wrong_binary=False,wrong_mode=False):
    layer=tar_bytes([("bin/probe",b"wrong" if wrong_binary else elf,0o700 if wrong_mode else 0o755,0)])
    compressed=gzip.compress(layer,mtime=0);blobs={}
    def blob(b,media):
        d=p.sha(b);blobs["blobs/sha256/"+d]=b;return {"digest":"sha256:"+d,"size":len(b),"mediaType":media}
    cfg=p.canon({"architecture":"amd64","os":"linux","config":{"User":"0:0" if wrong_user else "1654:1654","Entrypoint":["probe"],"Env":["PATH=/bin"]},
                 "rootfs":{"type":"layers","diff_ids":["sha256:"+p.sha(layer)]}})
    c=blob(cfg,"application/vnd.oci.image.config.v1+json");l=blob(compressed,"application/vnd.oci.image.layer.v1.tar+gzip")
    m=blob(p.canon({"schemaVersion":2,"config":c,"layers":[l]}),"application/vnd.oci.image.manifest.v1+json")
    m["platform"]={"os":"linux","architecture":"amd64"}
    index=p.canon({"schemaVersion":2,"manifests":[m]})
    return tar_bytes([("index.json",index,0o644,0),*((n,b,0o644,0) for n,b in blobs.items())])

class Contract(unittest.TestCase):
    def test_exact_synthetic_archive_and_negatives(self):
        elf=fake_elf();p.elf_static(elf)
        with self.assertRaises(ValueError):p.elf_static(fake_elf(interp=True))
        with tempfile.TemporaryDirectory() as td:
            out=Path(td)/"probe.oci.tar";out.write_bytes(make_oci(elf));d=p.verified_archive(out,elf)
            self.assertEqual(d["elf_sha256"],p.sha(elf));self.assertEqual(d["archive_sha256"],p.sha(out.read_bytes()))
            self.assertEqual(d["container_uid_gid"],"1654:1654")
            for changes in ({"wrong_user":True},{"wrong_binary":True},{"wrong_mode":True}):
                out.write_bytes(make_oci(elf,**changes))
                with self.assertRaises(ValueError):p.verified_archive(out,elf)
    def test_exact_ab_conclusion_rejects_weakened_or_mismatched_proof(self):
        common={"archive_sha256":"a"*64,"image_id":"sha256:"+"b"*64,"private_network_isolated":True,"secondary_empty":True,
                "private_effective_config":True,"daemon_exec_exact":True,"runtime_tools":{"runc":{"path":"/usr/bin/runc","sha256":"e"*64}},"primary_unchanged":True,"primary_after":{"kernel_sha256":"c"*64},
                "primary_before":{"kernel_sha256":"c"*64},"primary_inventory_after_sha256":"d"*64,"primary_inventory_before_sha256":"d"*64}
        a={**common,"mask":"0022","daemon_umasks":{"containerd":"0022","dockerd":"0022"},"active_fs_modes":["0755"],"run":{"rc":0,"stdout_exact":True,"failure_markers":[]}}
        b={**common,"mask":"0077","daemon_umasks":{"containerd":"0077","dockerd":"0022"},"active_fs_modes":["0700"],"run":{"rc":127,"stdout_exact":False,"failure_markers":["exec-probe-path-not-found"]}}
        self.assertEqual(p.classify(a,b),"umask-reproduced")
        for field,value in (("archive_sha256","x"),("image_id","x"),("active_fs_modes",["0755"]),("primary_unchanged",False),
                            ("daemon_umasks",{"containerd":"0022"}),("private_network_isolated",False),
                            ("run",{"rc":125,"stdout_exact":False,"failure_markers":["missing-path"]}),
                            ("run",{"rc":127,"stdout_exact":False,"failure_markers":["missing-path"]})):
            bad=copy.deepcopy(b);bad[field]=value
            with self.subTest(field=field):self.assertEqual(p.classify(a,bad),"not-reproduced")
    def test_closed_failure_markers(self):
        raw=b'OCI runtime create failed: runc create failed: exec: "probe": executable file not found in $PATH: unknown credential=not_exported'
        got=p.markers(raw);self.assertEqual(got,["exec-probe-path-not-found","missing-path","oci-runtime","runc"])
        self.assertNotIn("credential",p.canon(got).decode())
        self.assertNotIn("exec-probe-path-not-found",p.markers(raw.replace(b"probe",b"other")))
    def test_nonexecuted_snapshot_witness_and_exact_cleanup(self):
        cid="a"*64;ident="sha256:"+"b"*64;calls=[]
        info={"Id":cid,"Image":ident,"Config":{"Labels":{"gf3.umask.proof":"synthetic"},"User":"1654:1654"},
              "State":{"Status":"created"},"HostConfig":{"ReadonlyRootfs":True,"NetworkMode":"none"}}
        def cmd(*a,**kw):
            calls.append(a)
            if a[:1]==("create",):return types.SimpleNamespace(stdout=(cid+"\n").encode())
            self.assertEqual(a,("container","rm",cid));return types.SimpleNamespace(stdout=b"")
        d=types.SimpleNamespace(command=cmd,doc=lambda *a:[info])
        with patch.object(p,"mode_rows",side_effect=[{"1":"0755"},{"1":"0755","2":"0700"}]):
            self.assertEqual(p.observe_created(d,ident,Path("/tmp/owned/docker.sock")),["0700"])
        self.assertEqual(calls[0],("create","--label","gf3.umask.proof=synthetic","--name","gf3-umask-mode-probe",*p.FLAGS,ident,p.ARG))
        self.assertEqual(calls[1],("container","rm",cid))
        self.assertEqual(len(calls),2)
    def test_exact_owned_popen_no_changed_arguments(self):
        with tempfile.TemporaryDirectory() as td:
            parent=Path(td).resolve();home=parent/"gf3-pub-00000000";calls=[];objects=[object(),object()]
            def popen(args,*a,**kw):calls.append((args,a,kw));return objects[len(calls)-1]
            original=types.SimpleNamespace(Popen=popen);pub=types.SimpleNamespace(subprocess=original)
            a=("/usr/bin/unshare","--net","--","/usr/bin/containerd","--config",str(home/"containerd.toml"))
            b=("/usr/bin/nsenter","--net=/proc/self/fd/8","--","/usr/bin/dockerd","--config-file",str(home/"daemon.json"))
            with p.observe_owned(pub,parent) as seen:
                self.assertIs(pub.subprocess.Popen(a,env={"PATH":"/usr/bin"}),objects[0])
                self.assertIs(pub.subprocess.Popen(b,pass_fds=(8,)),objects[1])
                self.assertEqual(seen,{"containerd":objects[0],"dockerd":objects[1]})
            self.assertIs(pub.subprocess,original);self.assertEqual(calls,[(a,(),{"env":{"PATH":"/usr/bin"}}),(b,(),{"pass_fds":(8,)})])
    @unittest.skipUnless(os.name=="posix","actual Linux child process umask and binutils")
    def test_child_umask_and_static_assembly_no_docker(self):
        before=p.readmask(os.getpid())
        for mask in ("0022","0077"):
            cmd=[sys.executable,"-I","-S","-B","-c","import re;print(re.search(r'^Umask:\\s*([0-7]{4})',open('/proc/self/status').read(),re.M)[1])"]
            got=subprocess.check_output(cmd,umask=int(mask,8)).decode().strip()
            self.assertEqual(got,mask)
        self.assertEqual(p.readmask(os.getpid()),before)
        with tempfile.TemporaryDirectory() as td:
            q=Path(td);(q/"probe.S").write_bytes(p.SOURCE)
            subprocess.run(["/usr/bin/as","--64",str(q/"probe.S"),"-o",str(q/"probe.o")],check=True,capture_output=True)
            subprocess.run(["/usr/bin/ld","-static","-nostdlib",str(q/"probe.o"),"-o",str(q/"probe")],check=True,capture_output=True)
            p.elf_static((q/"probe").read_bytes());self.assertEqual(len(p.FIXED),17)

if __name__=="__main__":unittest.main(verbosity=2)
