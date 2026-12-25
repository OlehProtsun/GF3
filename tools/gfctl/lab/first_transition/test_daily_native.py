"""Focused source and mismatch orchestration tests; physical Docker is only the native workflow."""
import importlib.util
import sys
import tempfile
import types
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
if importlib.util.find_spec("fcntl") is None:sys.modules["fcntl"]=types.ModuleType("fcntl")
import daily_native as d
import primary_network as pn

class ChildContract(unittest.TestCase):
    def test_exact_git_successors_only(self):
        with tempfile.TemporaryDirectory() as t:
            repo=Path(t)/"repository";repo.mkdir();p=d.p
            d.n.cmd("git","init",repo)
            def git(*args):return d.n.cmd("git","-C",repo,"-c","user.name=LAB","-c","user.email=lab@example.invalid",*args)
            (repo/"DataAccessLayer/Migrations").mkdir(parents=True)
            (repo/"DataAccessLayer/Migrations/test.txt").write_text("unchanged")
            (repo/"FrontEnd/public").mkdir(parents=True)
            (repo/"FrontEnd/public/.gitkeep").write_text("")
            git("add",".");git("commit","--no-gpg-sign","-m","synthetic baseline")
            before=p.git(repo,"rev-parse","HEAD");m=p.git(repo,"rev-parse","HEAD:DataAccessLayer/Migrations")
            (repo/d.ASSETS["next"]).write_text("synthetic A");git("add","--",d.ASSETS["next"]);git("commit","--no-gpg-sign","-m","synthetic A")
            a=p.git(repo,"rev-parse","HEAD")
            with patch.object(p,"MIGRATIONS",m):
                self.assertEqual(d.exact_ordinary(repo,before,a,"next"),p.git(repo,"rev-parse",a+"^{tree}"))
                with self.assertRaisesRegex(ValueError,"exactly one new inert asset"):d.exact_ordinary(repo,before,a,"next2")
                child=Path(t)/"child";b=d.make_second(repo,a,child)
                self.assertEqual(d.exact_ordinary(child,a,b,"next2"),p.git(child,"rev-parse",b+"^{tree}"))
                with self.assertRaisesRegex(ValueError,"exactly one new inert asset"):d.exact_ordinary(child,before,b,"next2")
                self.assertEqual(p.git(repo,"rev-parse","HEAD"),a)
                with self.assertRaisesRegex(ValueError,"unique second child"):d.make_second(repo,a,child)


class RestoredFixture(unittest.TestCase):
    def test_actual_stock_snapshot_manifest_restore(self):
        import contextlib,json,os,sqlite3
        if os.name!="posix":self.skipTest("actual stock Linux no-follow/no-atime SQLite catalog; hosted test is mandatory")
        from hashlib import sha256
        from unittest.mock import patch
        fixture=Path(os.environ["GFCTL_DAILY_FIXTURE"])
        stock=Path(os.environ["GF3_PUBLISHER_TOOL_ROOT"])/"deploy/security"
        n=d.n
        self.assertEqual(sha256(fixture.read_bytes()).hexdigest(),d.p.FIXTURE_DIGEST)
        tool=n.mod("daily_restore_fixture_stock",stock/"gf3_maintenance.py")
        catalog=n.mod("daily_restore_fixture_control",stock/"gf3_same_host_control.py")
        with tempfile.TemporaryDirectory() as td, ExitStack() as st:
            root=Path(td).resolve();src=root/"site";src.mkdir();d.p.fixture(fixture.read_bytes(),src)
            media=src/"communication-gifs";media.mkdir()
            (src/"aabbccddeeff00112233445566778899.gif").replace(media/"aabbccddeeff00112233445566778899.gif")
            app="a"*40;meta=root/"inputs.json"
            with contextlib.closing(sqlite3.connect(src/"SQLite.db")) as c:ids=[row[0] for row in c.execute("SELECT MigrationId FROM __EFMigrationsHistory ORDER BY MigrationId")]
            self.assertEqual(len(ids),90);meta.write_text(json.dumps({"ids":ids}))
            def setv(obj,key,val):return st.enter_context(patch.object(obj,key,val,create=True))
            for key,val in {"R":root,"META":meta,"BIN":root/"bin","volume":lambda:src,
                 "runtime_source":lambda:None,"localgit":lambda *q:app,"subject":lambda slot:{"revision":app,"image":"synthetic"},
                 "modules":lambda:(types.SimpleNamespace(maintenance_tool=lambda *q:tool),None,catalog)}.items():setv(n,key,val)
            # Only synthetic GIF ownership setup in an unprivileged private test fixture.
            with patch.object(os,"chown",lambda *q:None,create=True):n.create_canary("first",src)
            events=[];setv(n,"append",lambda stage,**doc:events.append((stage,doc)))
            saved=n.database_basis()
            if os.name=="nt":setv(os,"chown",lambda *q:None)
            out=d.restore_fixture("next",root/"copy")
            self.assertEqual(n.database_basis(),saved)
            self.assertTrue((out/"backup-manifest.json").is_file())
            self.assertNotEqual(n.describe(out/"SQLite.db"),n.describe(src/"SQLite.db"))
            self.assertEqual(len(events),1)
            self.assertTrue(events[0][1]["backup_verified"] and events[0][1]["restore_verified"] and events[0][1]["source_unchanged"])
            with self.assertRaises((ValueError,tool.MaintenanceError)):
                d.restore_fixture("next",root/"copy")


class EarlyStore(unittest.TestCase):
    def exercise(self,mode):
        import contextlib,json,os,subprocess
        n=d.n;actual_pub=d.publisher()
        with tempfile.TemporaryDirectory() as td, ExitStack() as st:
            root=Path(td);a,b=(root/"primary.sock",root/"secondary.sock");a.touch();b.touch();calls=[]
            class Daemon:
                def __init__(self,sock,data_root):
                    self.secondary=str(sock).endswith("secondary.sock")
                    self.socket=b if self.secondary else a
                    self.root=root/("secondary" if self.secondary else "primary")
                def doc(self,*args,**kw):return {"ServerVersion":"synthetic"}
                def command(self,*args):
                    calls.append((self.secondary,args))
                    kind=args[0];value=""
                    if not self.secondary:
                        if kind=="image":value="builder"
                        if kind=="container":value="builder-container"
                        if mode=="drift" and len(calls)>8 and kind=="image":value="changed"
                    elif mode=="shared" and kind=="image":value="old-primary"
                    return subprocess.CompletedProcess(args,0,value.encode()+ (b"\n" if value else b""),b"")
            netcalls=[]
            def network(pub,primary):
                netcalls.append("read")
                if mode=="dns-failure":raise ValueError("primary builder registry DNS query failed")
                if mode=="tls-failure":raise ValueError("primary builder registry HTTPS transport failed")
                changed=(mode=="bridge-during-drift" and len(netcalls)==2) or (mode=="bridge-after-drift" and len(netcalls)==3)
                return {"kernel_sha256":("c" if changed else "a")*64,"builder_dns_global_ipv4":True,
                        "registry_https_401_bearer_challenge":True}
            @contextlib.contextmanager
            def fresh(parent):
                if mode=="unavailable":raise ValueError("new Docker engine is not empty")
                config=root/"containerd.toml";config.write_bytes(b"synthetic config proof only")
                doc={"kind":"gf3-private-containerd-effective-config/1","config_version":3 if mode=="ok-v3" else 4,
                     "root_state_endpoints_exact_private":mode!="global-proof","tcp_debug_metrics_cri_nri_disabled":mode!="listener-proof",
                     "config_sha256":n.digest(config.read_bytes()) if mode!="wrong-config" else "0"*64,
                     "effective_dump_sha256":"b"*64}
                if mode=="wrong-version":doc["config_version"]=2
                if mode=="extra-field":doc["unexpected"]="private source paths not allowed"
                if mode!="missing-proof":(root/"containerd-effective.json").write_bytes(actual_pub.canonical(doc))
                isolation={"kind":"gf3-private-daemon-network-isolation/1","private_namespace_distinct":mode!="shared-netns",
                           "containerd_dockerd_same_namespace":True}
                for stage in ("checked_before_dockerd","containerd_after_start","dockerd_after_start"):
                    isolation[stage]={"only_loopback":True,"no_ipv4_routes":True,"no_nonloopback_ipv6_routes":True}
                if mode=="private-route":isolation["dockerd_after_start"]["no_ipv4_routes"]=False
                if mode!="missing-netns":(root/"containerd-network-isolation.json").write_bytes(actual_pub.canonical(isolation))
                masks={"kind":"gf3-private-containerd-child-umask/1","containerd_umask":"0077" if mode=="wrong-child-mask" else "0022",
                       "parent_umask_before":"0022" if mode=="wrong-parent-mask" else "0077",
                       "parent_umask_after":"0022" if mode in ("changed-parent-mask","wrong-parent-mask") else "0077",
                       "private_root_dirs_mode_0700":mode!="root-mask","private_config_files_mode_0600":mode!="config-mask"}
                if mode=="extra-mask-field":masks["unexpected"]="private source paths not allowed"
                if mode!="missing-mask":
                    maskfile=root/"containerd-umask.json";maskfile.write_bytes(actual_pub.canonical(masks))
                    maskfile.chmod(0o644 if mode=="unsafe-mask-mode" else 0o600)
                yield b,root/"secondary"
            st.enter_context(patch.object(n,"runtime_source",lambda:None))
            st.enter_context(patch.object(d,"primary_network_witness",network))
            st.enter_context(patch.object(d,"publisher",lambda:types.SimpleNamespace(Daemon=Daemon,fresh_daemon=fresh,
                canonical_file=actual_pub.canonical_file,file_sha=actual_pub.file_sha,
                distinct=actual_pub.distinct,stkey=actual_pub.stkey)))
            st.enter_context(patch.object(d,"private_containerd_inventory",lambda *args:{"containerd_socket_distinct":True,"containerd_roots_distinct":True,"containerd_namespace_proven":True,"containerd_namespace_count":1,"containerd_objects":0}))
            if os.name=="nt":
                st.enter_context(patch.object(os,"O_NOFOLLOW",0,create=True))
                st.enter_context(patch.object(os,"O_CLOEXEC",0,create=True))
                # Only this test seam replaces the POSIX ownership/mode predicate on Windows.
                def portable_mask(pub,sock):
                    q=sock.parent/"containerd-umask.json"
                    n.need(q.exists() and not q.is_symlink(),"private containerd umask proof absent or mismatching")
                    return d.private_umask_document(pub.canonical_file(q,16384)[0])
                st.enter_context(patch.object(d,"private_umask_receipt",portable_mask))
            path=root/"early-daemon.json"
            positive=mode in ("ok","ok-v3")
            if positive:d.early_clean_daemon(path)
            else:
                with self.assertRaises((ValueError,FileNotFoundError)):d.early_clean_daemon(path)
            data=json.loads(path.read_bytes());self.assertEqual(data["result"],"qualified" if positive else "refused")
            self.assertTrue(data["primary_nonempty"])
            if positive:
                self.assertEqual(data["secondary_image_rows"],0);self.assertEqual(data["secondary_containers"],0)
                self.assertTrue(data["primary_unchanged_during"] and data["primary_unchanged_after"])
                self.assertEqual(data["effective_containerd_config"]["config_version"],3 if mode=="ok-v3" else 4)
                self.assertEqual(data["effective_containerd_config"]["config_sha256"],n.digest((root/"containerd.toml").read_bytes()))
                self.assertTrue(data["private_daemon_network_isolation"]["private_namespace_distinct"])
                self.assertEqual(data["containerd_child_umask"],{"kind":"gf3-private-containerd-child-umask/1",
                    "containerd_umask":"0022","parent_umask_before":"0077","parent_umask_after":"0077",
                    "private_root_dirs_mode_0700":True,"private_config_files_mode_0600":True})
                self.assertTrue(data["primary_network_unchanged_during"] and data["primary_network_unchanged_after"])
                self.assertEqual(data["primary_network_before"],data["primary_network_during"])
                self.assertEqual(data["primary_network_before"],data["primary_network_after"])
                self.assertEqual(len(netcalls),3)
            if mode=="drift":self.assertFalse(data["primary_unchanged_after"])
            if mode in ("missing-netns","shared-netns","private-route"):
                self.assertTrue(data["primary_unchanged_after"]);self.assertNotIn("private_daemon_network_isolation",data)
            if mode in ("missing-mask","wrong-child-mask","changed-parent-mask","root-mask","config-mask","extra-mask-field","unsafe-mask-mode"):
                self.assertTrue(data["primary_unchanged_after"]);self.assertNotIn("containerd_child_umask",data)
            if mode=="wrong-parent-mask":
                self.assertTrue(data["primary_unchanged_after"])
                self.assertEqual(data["category"],"native LAB parent umask is not unchanged 0077")
            if mode=="bridge-during-drift":self.assertFalse(data["primary_network_unchanged_during"])
            if mode=="bridge-after-drift":self.assertFalse(data["primary_network_unchanged_after"])
            if mode in ("dns-failure","tls-failure"):
                self.assertTrue(data["primary_unchanged_after"]);self.assertNotIn("primary_network_before",data);self.assertEqual(len(netcalls),1)
            if mode in ("missing-proof","global-proof","listener-proof","wrong-config","wrong-version","extra-field"):
                self.assertTrue(data["primary_unchanged_after"]);self.assertNotIn("effective_containerd_config",data)
    def test_exact_ctr_namespace_and_no_global_endpoint_fallback(self):
        import stat
        with tempfile.TemporaryDirectory() as td:
            h=Path(td);sock=h/"docker.sock";ct=h/"ct.sock";root=h/"data"
            sock.touch();ct.touch()
            for z in (root,h/"ct-root",h/"ct-state"):z.mkdir()
            name="gf3-pub-"+"a"*12;seen=[];orig=Path.lstat;foreign=[False]
            def lstat(p,*a,**kw):
                if p==ct:return types.SimpleNamespace(st_mode=stat.S_IFSOCK|0o600)
                return orig(p,*a,**kw)
            def ctr(*args,**kw):
                self.assertEqual(args[:3],("/usr/bin/ctr","--address",str(ct)));seen.append(args[3:])
                if args[3:]==("namespaces","list","-q"):return (name+"\n"+name+"-plugins\n").encode()
                self.assertIn(args[4],(name,name+"-plugins"))
                if foreign[0] and args[-3:]==("images","ls","-q"):return b"unexpected\n"
                return b""
            with patch.object(Path,"lstat",lstat),patch.object(d.n,"cmd",side_effect=ctr):
                result=d.private_containerd_inventory(sock,root)
                self.assertEqual(result["containerd_objects"],0);self.assertEqual(result["containerd_namespace_count"],2);self.assertEqual(len(seen),5)
                foreign[0]=True
                with self.assertRaisesRegex(ValueError,"contain objects"):d.private_containerd_inventory(sock,root)
    def test_isolated_empty_secondary_and_stable_primary(self):self.exercise("ok")
    def test_v3_effective_config_positive(self):self.exercise("ok-v3")
    def test_effective_config_proof_refusals(self):
        for case in ("missing-proof","global-proof","listener-proof","wrong-config","wrong-version","extra-field"):
            with self.subTest(case=case):self.exercise(case)
    def test_shared_or_unavailable_secondary_refuses(self):
        for case in ("shared","unavailable","drift"):
            with self.subTest(case=case):self.exercise(case)

    def test_private_umask_refusals(self):
        for case in ("missing-mask","wrong-child-mask","changed-parent-mask","wrong-parent-mask","root-mask","config-mask","extra-mask-field"):
            with self.subTest(case=case):self.exercise(case)

    def test_private_umask_receipt_permissions(self):
        import os
        if os.name!="posix":self.skipTest("actual POSIX owner and file permissions; hosted test is mandatory")
        self.exercise("unsafe-mask-mode")

    def test_private_namespace_and_primary_network_refusals(self):
        for case in ("missing-netns","shared-netns","private-route","bridge-during-drift","bridge-after-drift","dns-failure","tls-failure"):
            with self.subTest(case=case):self.exercise(case)


class NormalObservation(unittest.TestCase):
    def test_only_exact_fixed_refusals_and_bounded_docker_returncode(self):
        import subprocess
        cases=(
            (ValueError("actual normal verify-only app did not return healthy SQLite"),"ValueError","normal-health-refused",None),
            (ValueError("normal container command, user or network differs"),"ValueError","container-command-user-network-mismatch",None),
            (ValueError("synthetic enrollment marker identity or mode differs"),"ValueError","marker-identity-mode-mismatch",None),
            (ValueError("docker --host failed (rc=127); no positive observation"),"ValueError","docker-command-refused",127),
            (ValueError("docker --host failed (rc=999); no positive observation"),"ValueError","other-normal-refusal",None),
            (ValueError("actual normal verify-only app did not return healthy SQLite secret=do-not-export"),"ValueError","other-normal-refusal",None),
            (KeyError("unsafe-raw-field"),"KeyError","required-inspection-field-missing",None),
            (subprocess.TimeoutExpired(["private-argv","secret"],1),"TimeoutExpired","command-timeout",None),
            (RuntimeError("private-source-path"),"other","other-normal-refusal",None))
        for exc,kind,category,rc in cases:
            with self.subTest(category=category):
                self.assertEqual(d.publisher_normal_refusal(exc),dict(exception=kind,category=category,returncode=rc))
    def test_exact_normal_positive_and_no_loose_truth_or_any_extra_field(self):
        good={"argv_count":0,"network":"none","actual_exit_code":0,"http_status":200,"can_connect":True,
              "integrity_ok":True,"foreign_key_errors":0,"source_unchanged":True,"db_inode_unchanged":True,"media_unchanged":True}
        got=d.publisher_normal_readiness({"normal":good})
        self.assertEqual(got,good);self.assertIsNot(got,good)
        for modified in ({**good,"can_connect":1},{**good,"argv_count":False},{**good,"raw":"private"},
                         {k:v for k,v in good.items() if k!="media_unchanged"},{**good,"http_status":503}):
            with self.assertRaisesRegex(ValueError,"actual normal evidence incomplete"):
                d.publisher_normal_readiness({"normal":modified})


class PrimaryNetwork(unittest.TestCase):
    def test_exact_builder_dns_and_trusted_registry_challenge(self):
        good=b"Server: 168.63.129.16\nAddress: 168.63.129.16:53\n\nNon-authoritative answer:\nName: registry-1.docker.io\nAddress: 54.123.45.67\nName: registry-1.docker.io\nAddress: 54.123.45.68\n"
        self.assertEqual(pn.registry_dns_ipv4(good),"54.123.45.67")
        for raw in (good.split(b"Non-authoritative")[0],good.replace(b"registry-1.docker.io",b"unknown.invalid"),
                    good.replace(b"54.123.45.67",b"172.17.0.2").replace(b"54.123.45.68",b"127.0.0.1")):
            with self.assertRaises(ValueError):pn.registry_dns_ipv4(raw)
        challenge=b'HTTP/2 401\r\nwww-authenticate: Bearer realm="https://auth.docker.io/token",service="registry.docker.io"\r\n\r\n\nGF3_HTTP_CODE:401\n'
        pn.registry_challenge(challenge)
        for raw in (challenge.replace(b"401",b"200"),challenge.replace(b"auth.docker.io",b"wrong.invalid"),
                    challenge.replace(b"registry.docker.io",b"wrong.invalid"),challenge.replace(b"https://",b"http://")):
            with self.assertRaises(ValueError):pn.registry_challenge(raw)
    def test_actual_kernel_shape_and_mutated_peer_route_address_refusals(self):
        import copy
        b=pn.selected_builder({"Id":"a"*64,"Name":"/"+pn.BUILDER,"State":{"Running":True,"Pid":123},
            "HostConfig":{"NetworkMode":"default"},"NetworkSettings":{"Networks":{"bridge":{"IPAddress":"172.17.0.2",
            "Gateway":"172.17.0.1","IPPrefixLen":16,"EndpointID":"b"*64}}}})
        def link(i,name,kind,peer=None):
            data={"ifindex":i,"ifname":name,"operstate":"UP","mtu":1500,"address":"02:11:12:34:56:78",
                  "flags":["UP","LOWER_UP","BROADCAST"],"linkinfo":{"info_kind":kind}}
            if peer is not None:data["link_index"]=peer
            return data
        def addresses(name,ip):
            return [{"ifname":name,"addr_info":[{"family":"inet","local":ip,"prefixlen":16,"scope":"global"}]}]
        args=[b,[link(7,"docker0","bridge")],[link(8,"vethabcd","veth",2)],[link(2,"eth0","veth",8)],
              addresses("docker0","172.17.0.1"),addresses("eth0","172.17.0.2"),
              [{"dst":"172.17.0.2","dev":"docker0","prefsrc":"172.17.0.1"}],
              [{"dst":"default","dev":"eth0","gateway":"172.17.0.1"}],[1,2],[1,3]]
        got=pn.kernel_basis(*copy.deepcopy(args));self.assertEqual(got["bridge"]["ifindex"],7);self.assertEqual(got["host_peer"]["ifindex"],8)
        mutations=[(1,lambda a:a.clear()),(2,lambda a:a[0].update(link_index=3)),
                   (4,lambda a:a[0]["addr_info"][0].update(local="172.18.0.1")),
                   (6,lambda a:a[0].update(dev="ens33")),(7,lambda a:a[0].update(gateway="172.18.0.1")),
                   (9,lambda a:a.__setitem__(1,2))]
        for idx,mutate in mutations:
            other=copy.deepcopy(args);mutate(other[idx])
            with self.subTest(idx=idx),self.assertRaises(ValueError):pn.kernel_basis(*other)


    def test_exact_primary_namespace_commands_and_no_fallback(self):
        import json,subprocess
        from types import SimpleNamespace
        def row(i,name,kind,peer=None):
            data={"ifindex":i,"ifname":name,"operstate":"UP","mtu":1500,"address":"02:11:12:34:56:78",
                  "flags":["UP","LOWER_UP"],"linkinfo":{"info_kind":kind}}
            if peer is not None:data["link_index"]=peer
            return data
        def addresses(name,ip):
            return [{"ifname":name,"addr_info":[{"family":"inet","local":ip,"prefixlen":16,"scope":"global"}]}]
        doc={"Id":"a"*64,"Name":"/"+pn.BUILDER,"State":{"Running":True,"Pid":123},
            "HostConfig":{"NetworkMode":"default"},"NetworkSettings":{"Networks":{"bridge":{"IPAddress":"172.17.0.2",
            "Gateway":"172.17.0.1","IPPrefixLen":16,"EndpointID":"b"*64}}}}
        host={("-details","link","show","dev","docker0"):[row(7,"docker0","bridge")],
              ("-details","link","show","master","docker0"):[row(8,"vethabcd","veth",2)],
              ("-4","addr","show","dev","docker0"):addresses("docker0","172.17.0.1"),
              ("-4","route","get","172.17.0.2"):[{"dst":"172.17.0.2","dev":"docker0","prefsrc":"172.17.0.1"}]}
        guest={("-details","link","show","dev","eth0"):[row(2,"eth0","veth",8)],
               ("-4","addr","show","dev","eth0"):addresses("eth0","172.17.0.2"),
               ("-4","route","show","default"):[{"dst":"default","dev":"eth0","gateway":"172.17.0.1"}]}
        seen=[];same=[False];fd=987
        def done(args,raw):return subprocess.CompletedProcess(args,0,raw,b"")
        def inspect(*args,**kw):
            self.assertEqual(args,("container","inspect",pn.BUILDER,"--format","{{json .}}"));seen.append("inspect")
            return doc
        def dns(*args,**kw):
            self.assertEqual(args,("exec",doc["Id"],"/bin/busybox","nslookup","-type=A",pn.REGISTRY))
            self.assertFalse(kw["check"]);seen.append("dns")
            return done(args,b"Server: 168.63.129.16\nAddress: 168.63.129.16:53\nName: registry-1.docker.io\nAddress: 54.123.45.67\n")
        def run(args,**kw):
            self.assertEqual((args[0].replace(chr(92),"/"),args[1]),("/usr/sbin/ip","-j"));seen.append("host")
            return done(args,json.dumps(host[tuple(args[2:])]).encode())
        def subrun(args,**kw):
            self.assertEqual(args[:3],["/usr/bin/nsenter","--net=/proc/self/fd/987","--"])
            self.assertEqual(kw["pass_fds"],(fd,));self.assertEqual(kw["env"],{"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C"})
            v=args[3:]
            if len(v)>1 and [v[0].replace(chr(92),"/"),v[1]]==["/usr/sbin/ip","-j"]:
                seen.append("guest");return done(args,json.dumps(guest[tuple(v[2:])]).encode())
            self.assertEqual(v[0:2],["/usr/bin/curl","-q"]);self.assertIn("--noproxy",v);self.assertEqual(v[v.index("--noproxy")+1],"*")
            self.assertEqual(v[v.index("--resolve")+1],"registry-1.docker.io:443:54.123.45.67")
            self.assertEqual(v[-1],"https://registry-1.docker.io/v2/");self.assertNotIn("-k",v);self.assertNotIn("--insecure",v)
            seen.append("tls")
            return done(args,b'HTTP/2 401\r\nwww-authenticate: Bearer realm="https://auth.docker.io/token",service="registry.docker.io"\r\n\r\n\nGF3_HTTP_CODE:401\n')
        def stat(path,*args,**kw):
            p=str(path).replace("\\","/")
            self.assertIn(p,("/proc/self/ns/net","/proc/123/ns/net"))
            return SimpleNamespace(st_dev=1,st_ino=2 if p=="/proc/self/ns/net" or same[0] else 3)
        def openfd(path,*args):self.assertEqual(str(path).replace("\\","/"),"/proc/123/ns/net");return fd
        def readfd(given):self.assertEqual(given,fd);return SimpleNamespace(st_dev=1,st_ino=2 if same[0] else 3)
        def closefd(given):self.assertEqual(given,fd);seen.append("closed")
        with ExitStack() as st:
            st.enter_context(patch.object(Path,"is_file",lambda *_:True))
            st.enter_context(patch.object(pn.os,"O_CLOEXEC",0,create=True))
            for k,v in (("open",openfd),("fstat",readfd),("stat",stat),("close",closefd)):
                st.enter_context(patch.object(pn.os,k,v))
            st.enter_context(patch.object(pn.subprocess,"run",subrun))
            pub=SimpleNamespace(run=run);primary=SimpleNamespace(doc=inspect,command=dns)
            proof=pn.primary_network_witness(pub,primary)
            self.assertTrue(proof["builder_dns_global_ipv4"] and proof["registry_https_401_bearer_challenge"])
            self.assertRegex(proof["kernel_sha256"],r"^[a-f0-9]{64}$")
            self.assertEqual(seen.count("host"),4);self.assertEqual(seen.count("guest"),3)
            self.assertEqual(seen.count("dns"),1);self.assertEqual(seen.count("tls"),1);self.assertEqual(seen.count("closed"),1)
            seen.clear();same[0]=True
            with self.assertRaisesRegex(ValueError,"not independently pinned"):pn.primary_network_witness(pub,primary)
            self.assertEqual(seen,["inspect","closed"])


if __name__=="__main__":unittest.main(verbosity=2)
