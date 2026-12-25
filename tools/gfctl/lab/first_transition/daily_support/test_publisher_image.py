"""Non-effect checks with real Git trees, SQLite and stock OCI validation (no Docker mock counts as physical qualification)."""
import io,json,os,sqlite3,subprocess,sys,stat,tarfile,tempfile,types,unittest
from pathlib import Path
import publisher_image as p
TOOL=Path(os.environ.get("GF3_PUBLISHER_TOOL_ROOT",str(Path(__file__).resolve().parents[1]/"first-bridge-linux-76e48eb/tree-wal")))
class Case(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.r=Path(self.temp.name)
 def git(self,*a):
  e={**os.environ,"GIT_CONFIG_GLOBAL":"/dev/null","GIT_CONFIG_NOSYSTEM":"1"}
  return subprocess.run(("git","-C",str(self.r),*a),check=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=e).stdout.decode().strip()
 def source(self):
  self.git("init")
  (self.r/"Dockerfile").write_text("FROM scratch\n");(self.r/".dockerignore").write_text("example\n")
  (self.r/"script").write_text("#!/bin/sh\n");(self.r/"script").chmod(0o755)
  self.git("add","--all");self.git("-c","user.name=fixture","-c","user.email=fixture@example.invalid","commit","-m","fixture")
  return self.git("rev-parse","HEAD"),self.git("rev-parse","HEAD^{tree}")
 def fake_oci(self,revision,where):
  # Synthetic archive with actual correct OCI structure and byte/diff hashes; no actual Docker app.
  blobs={}
  def desc(data,kind):
   d="sha256:"+p.sha(data);blobs[d]=data;return {"mediaType":kind,"digest":d,"size":len(data)}
  d=desc(b"fixture layer bytes","application/vnd.oci.image.layer.v1.tar")
  cfg=desc(p.canonical({"architecture":"amd64","os":"linux","config":{"Labels":{"org.opencontainers.image.revision":revision,"io.gf3.publisher.build-id":"publisher-"+revision+"-"+"1"*24}},"rootfs":{"type":"layers","diff_ids":[d["digest"]]}}),"application/vnd.oci.image.config.v1+json")
  man=desc(p.canonical({"schemaVersion":2,"mediaType":"application/vnd.oci.image.manifest.v1+json","config":cfg,"layers":[d]}),"application/vnd.oci.image.manifest.v1+json")
  idx=p.canonical({"schemaVersion":2,"mediaType":"application/vnd.oci.image.index.v1+json","manifests":[{**man,"platform":{"architecture":"amd64","os":"linux"}}]})
  with tarfile.open(where/"image.oci.tar","w") as ar:
   for n,b in {"oci-layout":b'{"imageLayoutVersion":"1.0.0"}',"index.json":idx,**{"blobs/sha256/"+n[7:]:b for n,b in blobs.items()}}.items():
    t=tarfile.TarInfo(n);t.size=len(b);ar.addfile(t,io.BytesIO(b))
  q,raw=p.measured_archive(where,TOOL,revision)
  for n,b in raw.items():p.write_new(where/n,b)
  row={"kind":"gf3-publisher-oci/1","scope":"isolated-lab","release_tree":"b"*40,"git_source_file_count":3,
       "provenance":"independent-publisher-build-once",**q}
  p.write_new(where/"image.json",p.canonical(row))
  p.write_new(where/"canonical-ci.json",p.canonical(p.canonical_ci(revision,TOOL,"isolated-lab")))
  return row
 def test_01_reviewed_tool_pins(self):
  self.assertEqual(p.tool_pin(TOOL),TOOL.resolve())
 def test_02_git_source_blobs_and_modes(self):
  rev,tree=self.source();(self.r/"untracked-secret").write_text("fixture, never exported")
  out=self.r/"context";self.assertEqual(p.git_source(self.r,rev,tree,out),3)
  self.assertFalse((out/"untracked-secret").exists());self.assertEqual((out/"Dockerfile").read_text(),"FROM scratch\n")
  self.assertTrue((out/"script").stat().st_mode&0o111)
 def test_03_wrong_tree_refused(self):
  rev,tree=self.source()
  with self.assertRaises((ValueError,TypeError)):p.git_roster(self.r,rev,"0"*40)
 def test_04_symlink_git_refused(self):
  self.source();(self.r/"symlink").symlink_to("script")
  self.git("add","symlink");self.git("-c","user.name=fixture","-c","user.email=fixture@example.invalid","commit","-m","bad")
  with self.assertRaises(ValueError):p.git_roster(self.r,self.git("rev-parse","HEAD"),self.git("rev-parse","HEAD^{tree}"))
 def test_05_export_ignore_refused(self):
  self.source();(self.r/".gitattributes").write_text("script export-ignore\n")
  self.git("add",".gitattributes");self.git("-c","user.name=fixture","-c","user.email=fixture@example.invalid","commit","-m","bad")
  with self.assertRaises(ValueError):p.git_source(self.r,self.git("rev-parse","HEAD"),self.git("rev-parse","HEAD^{tree}"),self.r/"export")
 def test_06_archive_actual_stock_content_checks(self):
  row=self.fake_oci("a"*40,self.r);q,_,ci,_=p.verify_archive(self.r,TOOL);self.assertEqual(q,row);self.assertFalse(ci["canonical_push_verified"])
 def test_07_changed_archive_refused(self):
  self.fake_oci("a"*40,self.r);k=self.r/"image.oci.tar";b=bytearray(k.read_bytes());b[-1]=1;k.write_bytes(b)
  with self.assertRaises(ValueError):p.verify_archive(self.r,TOOL)
 def test_08_wrong_raw_config_refused(self):
  self.fake_oci("a"*40,self.r);k=self.r/"installed-oci-config.json";k.write_bytes(k.read_bytes()+b" ")
  with self.assertRaises(ValueError):p.verify_archive(self.r,TOOL)
 def test_09_lab_cannot_claim_canonical(self):
  self.fake_oci("a"*40,self.r);k=self.r/"canonical-ci.json";v=json.loads(k.read_bytes());v["canonical_push_verified"]=True;k.write_bytes(p.canonical(v))
  with self.assertRaisesRegex(ValueError,"scope mismatch"):p.verify_archive(self.r,TOOL)
 def test_10_ci_attempt_invalidation(self):
  a={"target":"a"*40,"attempt":1,"observed_utc":1};b={**a,"observed_utc":2};p.same_ci(a,b)
  with self.assertRaises(ValueError):p.same_ci(a,{**b,"attempt":2})
 def test_11_compiled_catalog_actual_format_validation(self):
  v={"hasRuntimeSeed":False,"migrations":[{"id":"20261123140000_Test"}]}
  self.assertEqual(p.compiled_ids(p.canonical(v))[1],["20261123140000_Test"])
  for v2 in ({**v,"hasRuntimeSeed":True},{**v,"migrations":v["migrations"]*2}):
   with self.assertRaises(ValueError):p.compiled_ids(p.canonical(v2))
 def test_12_restored_source_sqlite_real_and_independent_clone(self):
  s=self.r/"source";s.mkdir();(s/"communication-gifs").mkdir();(s/"communication-gifs"/"lab.gif").write_bytes(b"synthetic test")
  with sqlite3.connect(s/"SQLite.db") as db:
   db.execute('CREATE TABLE "__EFMigrationsHistory" ("MigrationId" text primary key, "ProductVersion" text)')
   db.execute('INSERT INTO "__EFMigrationsHistory" VALUES (?,?)',("20261123140000_Test","10.0.0"))
  db.close();ctl=p.stock(TOOL,"deploy/security/gf3_same_host_control.py")
  before,clone=p.clone_restore(s,self.r/"clone",ctl);self.assertEqual(before["db_sha256"],clone["db_sha256"]);self.assertNotEqual(before["db_inode"],clone["db_inode"])
  self.assertEqual(before["media"],clone["media"]);self.assertEqual(before["history"],clone["history"])
 def test_13_source_sidecar_refused(self):
  s=self.r/"source";s.mkdir();(s/"communication-gifs").mkdir()
  with sqlite3.connect(s/"SQLite.db") as db:db.execute("CREATE TABLE a(b)")
  (s/"SQLite.db-wal").touch()
  ctl=p.stock(TOOL,"deploy/security/gf3_same_host_control.py")
  with self.assertRaisesRegex(ValueError,"not a standalone"):p.clone_restore(s,self.r/"clone",ctl)
 def test_14_path_escape_duplicate_props_and_special_refused(self):
  for x in ("../a","a/../b","/x","a\\b","a/.git/x","a:1"):
   with self.assertRaises(ValueError):p.safe_name(x)
  with self.assertRaises(ValueError):p.json_doc(b'{"x":1,"x":2}')
  x=self.r/"one";p.write_new(x,b"original")
  with self.assertRaises(FileExistsError):p.write_new(x,b"replacement")
  self.assertEqual(x.read_bytes(),b"original")
 def test_15_vetted_local_builder_and_remote_or_multinode_refused(self):
  from unittest.mock import Mock
  sock=self.r/"dock.sock";sock.touch()
  d=Mock(socket=sock)
  def result(info):d.command.return_value=types.SimpleNamespace(stdout=info.encode())
  result("Name: test\nDriver: docker-container\nNodes:\nName: test0\nEndpoint: unix://"+str(sock)+"\n")
  self.assertEqual(p.verify_builder(d,"test"),("docker-container",str(sock)))
  result("Name: test\nDriver: docker\nEndpoint: default\n");d.doc.return_value=[{"Name":"default","Endpoints":{"docker":{"Host":"unix://"+str(sock)}}}]
  self.assertEqual(p.verify_builder(d,"test"),("docker",str(sock)))
  for bad in ("Driver: remote\nEndpoint: tcp://example.invalid:2376\n","Driver: docker-container\nEndpoint: unix://"+str(sock)+"\nEndpoint: default\n","Driver: docker-container\nEndpoint: tcp://example.invalid:2376\n"):
   result(bad)
   with self.assertRaises(ValueError):p.verify_builder(d,"test")
 def test_16_dedicated_private_containerd_and_namespaces(self):
  import tomllib
  h=self.r/"home";h.mkdir();ns="gf3-pub-123456abcdef"
  for version in (3,4):
   spec=p.isolated_daemon_spec(h,version,ns);doc=tomllib.loads(spec["config"].decode("ascii"));cmd=spec["dockerd"]
   self.assertEqual(doc["root"],str(h/"ct-root"));self.assertEqual(doc["state"],str(h/"ct-state"))
   if version==3:
    self.assertEqual(doc["grpc"]["address"],str(h/"ct.sock"));self.assertEqual(doc["ttrpc"]["address"],str(h/"ct.sock.ttrpc"))
    self.assertEqual(doc["grpc"]["tcp_address"],"");self.assertEqual(doc["debug"]["address"],"");self.assertEqual(doc["metrics"]["address"],"")
   else:
    self.assertNotIn("grpc",doc);self.assertNotIn("ttrpc",doc)
    listeners=doc["plugins"]
    self.assertEqual(listeners["io.containerd.server.v1.grpc"]["address"],str(h/"ct.sock"))
    self.assertEqual(listeners["io.containerd.server.v1.ttrpc"]["address"],str(h/"ct.sock.ttrpc"))
    for key in ("grpc-tcp","debug","metrics"):self.assertEqual(listeners["io.containerd.server.v1."+key]["address"],"")
   self.assertIn("io.containerd.grpc.v1.cri",doc["disabled_plugins"]);self.assertIn("io.containerd.nri.v1.nri",doc["disabled_plugins"])
   def value(flag):return cmd[cmd.index(flag)+1]
   self.assertEqual(value("--containerd"),str(h/"ct.sock"));self.assertEqual(value("--containerd-namespace"),ns)
   self.assertEqual(value("--containerd-plugins-namespace"),ns+"-plugins")
   self.assertEqual(value("--data-root"),str(h/"data"));self.assertNotEqual(doc["root"],value("--data-root"))
   for flag in ("--bridge=none","--iptables=false","--ip6tables=false","--ip-forward=false","--ip-masq=false"):
    self.assertIn(flag,cmd)
  for version,ns2 in ((1,ns),(2,ns),(3,"moby"),(True,ns)):
   with self.assertRaises(ValueError):p.isolated_daemon_spec(h,version,ns2)
  (h/"ct.sock").touch()
  with self.assertRaises(ValueError):p.isolated_daemon_spec(h,3,ns)
 def test_17_effective_config_actual_binary_call_and_strict_v3_v4(self):
  from unittest.mock import patch
  for version in (3,4):
   h=self.r/str(version);h.mkdir();plan=p.isolated_daemon_spec(h,version,"gf3-pub-123456abcdef");config=h/"containerd.toml";p.write_new(config,plan["config"])
   actual=plan["config"]
   with patch.object(p,"run",return_value=types.SimpleNamespace(stdout=actual)) as binary:
    receipt=p.verify_effective_containerd_config(config,plan)
    binary.assert_called_once_with(("/usr/bin/containerd","--config",str(config),"config","dump"),timeout=15)
    self.assertEqual(receipt["config_version"],version);self.assertTrue(receipt["root_state_endpoints_exact_private"]);self.assertTrue(receipt["tcp_debug_metrics_cri_nri_disabled"])
    self.assertEqual(receipt["config_sha256"],p.sha(actual));self.assertEqual(receipt["effective_dump_sha256"],p.sha(actual))
   bad=[actual.replace(str(plan["csock"]).encode()+b'"',b'/run/containerd/containerd.sock"'),
        actual.replace(str(plan["ttrpc"]).encode()+b'"',b'/run/containerd/containerd.sock.ttrpc"'),
        actual.replace(str(plan["ctroot"]).encode(),b'/var/lib/containerd'),
        actual.replace(str(plan["ctstate"]).encode(),b'/run/containerd'),
        actual.replace(b'io.containerd.nri.v1.nri',b'other.plugin'),
        actual.replace(b'io.containerd.cri.v1.images',b'other.plugin'),
        actual.replace(b'address = ""',b'address = "127.0.0.1:1234"',1),
        actual.replace(b'version = '+str(version).encode(),b'version = 2'),
        actual.replace((b'[ttrpc]' if version==3 else b'[plugins."io.containerd.server.v1.ttrpc"]'),b'[unknown_ttrpc]')]
   if version==4: # Exact shape physically observed: v4 with old legacy block and global plugin defaults.
    legacy=actual.split(b'[plugins.',1)[0]+b'[grpc]\naddress = '+json.dumps(str(plan["csock"])).encode()+b'\n[plugins."io.containerd.server.v1.grpc"]\naddress = "/run/containerd/containerd.sock"\n[plugins."io.containerd.server.v1.ttrpc"]\naddress = "/run/containerd/containerd.sock.ttrpc"\n'
    bad.append(legacy)
   for output in bad:
    self.assertNotEqual(output,actual)
    with patch.object(p,"run",return_value=types.SimpleNamespace(stdout=output)):
     with self.assertRaises((ValueError,TypeError)):p.verify_effective_containerd_config(config,plan)
   config.write_bytes(actual+b"# changed\n")
   with patch.object(p,"run") as binary:
    with self.assertRaisesRegex(ValueError,"config changed"):p.verify_effective_containerd_config(config,plan)
    binary.assert_not_called()
 def test_18_effective_v4_shared_refuses_fresh_daemon_before_popen(self):
  # The real context-manager control flow runs on scratch files, but no actual daemon starts in this test.
  from unittest.mock import patch
  def fake_run(args,**kw):
   if args==("/usr/bin/containerd","config","default"):return types.SimpleNamespace(stdout=b"version = 4\n")
   self.assertEqual(args[0],"/usr/bin/containerd");self.assertEqual(args[1],"--config");self.assertEqual(args[-2:],("config","dump"))
   config=Path(args[2]);actual=config.read_bytes();self.assertIn(b'[plugins."io.containerd.server.v1.grpc"]',actual)
   return types.SimpleNamespace(stdout=actual.replace(str(config.parent/"ct.sock").encode()+b'"',b'/run/containerd/containerd.sock"'))
  with patch.object(p,"scope_guard"),patch.object(p.os,"geteuid",return_value=0),patch.dict(p.os.environ,{"RUNNER_ENVIRONMENT":"github-hosted","GITHUB_REPOSITORY":"OlehProtsun/GF3"}),patch.object(p,"run",side_effect=fake_run),patch.object(p.subprocess,"Popen") as launch:
   with self.assertRaisesRegex(ValueError,"gRPC/TTRPC endpoint mismatch"):
    with p.fresh_daemon(self.r):self.fail("shared socket must not reach context body")
   launch.assert_not_called();self.assertEqual(len(list(self.r.glob("gf3-pub-*"))),1)
   self.assertFalse(any(self.r.glob("gf3-pub-*/containerd-effective.json")))
 def test_19_network_namespace_same_as_host_or_dead_process_refused(self):
  from unittest.mock import Mock
  host=p.netns_stamp(Path("/proc/self/ns/net").stat());proc=Mock(pid=os.getpid());proc.poll.return_value=None
  with self.assertRaisesRegex(ValueError,"namespace not distinct"):p.pin_owned_netns(proc,host)
  with self.assertRaisesRegex(ValueError,"did not join"):p.verify_private_netns(proc,host,host)
  proc.poll.return_value=1
  with self.assertRaisesRegex(ValueError,"exited before network isolation proof"):p.pin_owned_netns(proc,host)
 def test_20_fresh_daemon_never_starts_dockerd_in_host_network_namespace(self):
  # Real scratch config and actual host namespace identity, mocked socket readiness/containerd only.
  from unittest.mock import patch,Mock
  calls=[]
  proc=Mock(pid=os.getpid());proc.poll.return_value=None;proc.wait.return_value=0
  def fake_launch(args,**kw):
   calls.append(tuple(args));self.assertEqual(tuple(args[:4]),("/usr/bin/unshare","--net","--","/usr/bin/containerd"));self.assertEqual(kw.get("umask"),0o022)
   target=Path(args[-1]).parent/"ct.sock";target.touch();return proc
  def fake_run(args,**kw):
   if args==("/usr/bin/containerd","config","default"):return types.SimpleNamespace(stdout=b"version = 4\n",returncode=0)
   if args[0]=="/usr/bin/containerd":return types.SimpleNamespace(stdout=Path(args[2]).read_bytes(),returncode=0)
   self.assertEqual(args[0],"/usr/bin/ctr");return types.SimpleNamespace(stdout=b"",returncode=0)
  with patch.object(p,"scope_guard"),patch.object(p.os,"geteuid",return_value=0),patch.dict(p.os.environ,{"RUNNER_ENVIRONMENT":"github-hosted","GITHUB_REPOSITORY":"OlehProtsun/GF3"}),patch.object(p,"run",side_effect=fake_run),patch.object(p.stat,"S_ISSOCK",return_value=True),patch.object(p,"process_umask",return_value="0022"),patch.object(p.subprocess,"Popen",side_effect=fake_launch):
   with self.assertRaisesRegex(ValueError,"namespace not distinct"):
    with p.fresh_daemon(self.r):self.fail("same host network namespace reached context body")
  self.assertEqual(len(calls),1);proc.terminate.assert_called_once();self.assertFalse(any(self.r.glob("gf3-pub-*/containerd-network-isolation.json")))
 def test_21_private_network_inventory_refuses_any_extra_interface_or_route(self):
  from unittest.mock import patch
  dev=b"Inter-| Receive\n face |bytes\n lo: 0 0\n";route=b"Iface Destination Gateway Flags RefCnt Use Metric Mask MTU Window IRTT\n";v6=b"00000000000000000000000000000000 00 00000000000000000000000000000000 00 00000000000000000000000000000000 ffffffff 00000001 00000000 00200200 lo\n"
  def check(d,r,v):
   with patch.object(Path,"read_bytes",lambda x:{"dev":d,"route":r,"ipv6_route":v}[x.name]):return p.private_netns_inventory(123)
  self.assertEqual(check(dev,route,v6),{"only_loopback":True,"no_ipv4_routes":True,"no_nonloopback_ipv6_routes":True})
  for d,r,v in ((dev+b" eth0: 0 0\n",route,v6),(dev,route+b"eth0 00000000 01000001 0003\n",v6),(dev,route,v6.replace(b"lo\n",b"eth0\n"))):
   with self.assertRaisesRegex(ValueError,"unexpected interface or route"):check(d,r,v)
 def test_22_actual_child_umask_caller_077_and_private_modes(self):
  # Actual Linux child processes, actual /proc Umask, same child-only subprocess keyword; no Docker or network.
  script="""import pathlib,subprocess,sys,os,json
sys.path.insert(0,sys.argv[1]);import publisher_image as p
home=pathlib.Path(sys.argv[2]);home.mkdir(mode=0o700)
plan={k:home/k for k in ('root','ctroot','ctstate')}
for d in plan.values():d.mkdir(mode=0o700)
for n in ('daemon.json','containerd.toml','containerd-effective.json'):p.write_new(home/n,b'{}\\n')
mask=p.process_umask(os.getpid());assert mask=='0077'
with subprocess.Popen([sys.executable,'-c','import sys;sys.stdin.buffer.read()'],stdin=subprocess.PIPE,umask=0o022) as child:
 try:proof=p.verify_private_containerd_umask(child,mask,home,plan)
 finally:child.stdin.close();child.wait(timeout=10)
assert p.process_umask(os.getpid())=='0077'
p.write_new(home/'containerd-umask.json',p.canonical(proof));assert (home/'containerd-umask.json').stat().st_mode&0o777==0o600
print(json.dumps(proof))"""
  source=Path(p.__file__).resolve().parent;self.r.mkdir(parents=True,exist_ok=True)
  parent_before=p.process_umask(os.getpid())
  cp=subprocess.run([sys.executable,"-I","-S","-B","-c",script,str(source),str(self.r/"private")],umask=0o077,capture_output=True,check=True)
  self.assertEqual(p.process_umask(os.getpid()),parent_before)
  self.assertEqual(json.loads(cp.stdout),{"kind":"gf3-private-containerd-child-umask/1","containerd_umask":"0022",
    "parent_umask_before":"0077","parent_umask_after":"0077","private_root_dirs_mode_0700":True,"private_config_files_mode_0600":True})
 def test_23_unknown_or_mismatched_mask_and_private_modes_refused(self):
  from unittest.mock import patch,Mock
  for raw in (b"Name: foo\n",b"Umask: 0022\nUmask: 0077\n",b"Umask: 9999\n",b"Umask: 002\n",b"x"*32769):
   with patch.object(Path,"read_bytes",return_value=raw):
    with self.assertRaises(ValueError):p.process_umask(1)
  proc=Mock(pid=604);proc.poll.return_value=None
  home=self.r/"home";home.mkdir(mode=0o700);plan={k:home/k for k in ('root','ctroot','ctstate')}
  for d in plan.values():d.mkdir(mode=0o700)
  for n in ('daemon.json','containerd.toml','containerd-effective.json'):p.write_new(home/n,b'{}\n')
  for child,parent_after in (("0077","0077"),("0022","0022")):
   with patch.object(p,"process_umask",side_effect=(child,parent_after)):
    with self.assertRaisesRegex(ValueError,"umask mismatch"):p.verify_private_containerd_umask(proc,"0077",home,plan)
  (home/"daemon.json").chmod(0o644)
  with patch.object(p,"process_umask",side_effect=("0022","0077")):
   with self.assertRaisesRegex(ValueError,"file modes changed"):p.verify_private_containerd_umask(proc,"0077",home,plan)
  proc.poll.return_value=1
  with patch.object(p,"process_umask") as read:
   with self.assertRaisesRegex(ValueError,"exited before umask proof"):p.verify_private_containerd_umask(proc,"0077",home,plan)
   read.assert_not_called()
 def test_24_fresh_daemon_refuses_wrong_actual_umask_before_namespace_or_dockerd(self):
  from unittest.mock import patch,Mock
  proc=Mock(pid=604);proc.poll.return_value=None;proc.wait.return_value=0;calls=[]
  def fake_launch(args,**kw):
   self.assertEqual(kw.get("umask"),0o022);self.assertEqual(args[:4],("/usr/bin/unshare","--net","--","/usr/bin/containerd"))
   (Path(args[-1]).parent/"ct.sock").touch();return proc
  def fake_run(args,**kw):
   calls.append(args)
   if args==("/usr/bin/containerd","config","default"):return types.SimpleNamespace(stdout=b"version = 4\n",returncode=0)
   if args[0]=="/usr/bin/containerd":return types.SimpleNamespace(stdout=Path(args[2]).read_bytes(),returncode=0)
   self.assertEqual(args[0],"/usr/bin/ctr");self.assertEqual(args[-1],"version")
   return types.SimpleNamespace(stdout=b"",returncode=0)
  with patch.object(p,"scope_guard"),patch.object(p.os,"geteuid",return_value=0),patch.dict(p.os.environ,{"RUNNER_ENVIRONMENT":"github-hosted","GITHUB_REPOSITORY":"OlehProtsun/GF3"}),patch.object(p,"run",side_effect=fake_run),patch.object(p.stat,"S_ISSOCK",return_value=True),patch.object(p,"process_umask",side_effect=("0077","0077","0077")),patch.object(p.subprocess,"Popen",side_effect=fake_launch) as launch:
   with self.assertRaisesRegex(ValueError,"umask mismatch"):
    with p.fresh_daemon(self.r):self.fail("wrong child umask reached the context")
   launch.assert_called_once();proc.terminate.assert_called_once()
  self.assertFalse(any(self.r.glob("gf3-pub-*/containerd-umask.json")))
  self.assertEqual([x[-1] for x in calls if x[0]=="/usr/bin/ctr"],["version"])
 def test_25_entrypoint_only_oci_image_and_container_api_zero_cmd(self):
  import copy
  entry=["dotnet","WebApi.dll"]
  base={"Config":{"Entrypoint":entry,"User":"1654:1654","Cmd":None},"Path":"dotnet","Args":["WebApi.dll"],"HostConfig":{"NetworkMode":"none"}}
  # Actual Docker API asymmetry documented in v29.4.2: OCI image omits zero Cmd, container Config serializes null.
  for image_config in ({"Entrypoint":entry},{"Entrypoint":entry,"Cmd":None},{"Entrypoint":entry,"Cmd":[]}):
   image={"Config":image_config};p.verify_normal_image_command(image)
   for cmd in (None,[]):
    info=copy.deepcopy(base);info["Config"]["Cmd"]=cmd;p.verify_normal_command(image,info)
  for bad in (False,0,"",{},(),["--anything"],[""]):
   with self.assertRaises(ValueError):p.verify_normal_image_command({"Config":{"Entrypoint":entry,"Cmd":bad}})
   info=copy.deepcopy(base);info["Config"]["Cmd"]=bad
   with self.assertRaises(ValueError):p.verify_normal_command({"Config":{"Entrypoint":entry}},info)
  for bad in ({},None,{"Config":None},{"Config":{"Cmd":None}},{"Config":{"Entrypoint":["dotnet"]}}):
   with self.assertRaises(ValueError):p.verify_normal_image_command(bad)
  image={"Config":{"Entrypoint":entry}}
  for bad in (None,{}, {"Config":{},"HostConfig":{}}):
   with self.assertRaises(ValueError):p.verify_normal_command(image,bad)
  for field,val in (("Path","/bin/sh"),("Args",["WebApi.dll","--extra"]),("Args",None),("HostConfig",{"NetworkMode":"host"}),("HostConfig",{})):
   info=copy.deepcopy(base);info[field]=val
   with self.assertRaises(ValueError):p.verify_normal_command(image,info)
  for field,val in (("Entrypoint",["/bin/sh"]),("User","0:0"),("User",None),("User",1654)):
   info=copy.deepcopy(base);info["Config"][field]=val
   with self.assertRaises(ValueError):p.verify_normal_command(image,info)
  info=copy.deepcopy(base);del info["Config"]["Cmd"]
  with self.assertRaises(ValueError):p.verify_normal_command(image,info)
  info=copy.deepcopy(base);del info["Args"]
  with self.assertRaises(ValueError):p.verify_normal_command(image,info)
 def test_26_actual_child_umask_077_three_synthetic_marker_exact_0444(self):
  script="""import pathlib,sys,os,json,stat
sys.path.insert(0,sys.argv[1]);import publisher_image as p
probe=pathlib.Path(sys.argv[2]);probe.mkdir(mode=0o700);scratch=probe/'data';scratch.mkdir(mode=0o700)
other=probe/'private-evidence';p.write_new(other,b'fixture only');mask=p.process_umask(os.getpid());assert mask=='0077'
value='a'*32+'\\n';p.write_normal_probe_markers(probe,scratch,value)
markers=(scratch/'.gfctl-volume-id',probe/'enrolled-volume',probe/'enrolled-generation')
assert [x.read_bytes() for x in markers]==[value.encode(),value.encode(),b'v2\\n']
assert all(x.stat().st_uid==os.geteuid() and stat.S_ISREG(x.stat().st_mode) and x.stat().st_nlink==1 and stat.S_IMODE(x.stat().st_mode)==0o444 for x in markers)
assert stat.S_IMODE(probe.stat().st_mode)==stat.S_IMODE(scratch.stat().st_mode)==0o700
assert stat.S_IMODE(other.stat().st_mode)==0o600 and p.process_umask(os.getpid())=='0077'
print(json.dumps({'actual_umask_unchanged':True,'exact_marker_modes':['0444']*3,'private_dirs':['0700']*2,'other_file':'0600'}))"""
  before=p.process_umask(os.getpid());source=Path(p.__file__).resolve().parent
  cp=subprocess.run([sys.executable,"-I","-S","-B","-c",script,str(source),str(self.r/"probe")],umask=0o077,capture_output=True,check=True)
  self.assertEqual(p.process_umask(os.getpid()),before)
  self.assertEqual(json.loads(cp.stdout),{"actual_umask_unchanged":True,"exact_marker_modes":["0444"]*3,"private_dirs":["0700"]*2,"other_file":"0600"})
 def test_27_synthetic_marker_no_overwrite_symlink_or_other_scope(self):
  probe=self.r/"probe";probe.mkdir(mode=0o700);scratch=probe/"data";scratch.mkdir(mode=0o700);value="a"*32+"\n"
  for bad in ("", "v2\n", "a"*32, "A"*32+"\n", "a"*33+"\n", b"a"*32+b"\n"):
   with self.assertRaises(ValueError):p.write_normal_probe_markers(probe,scratch,bad)
  elsewhere=self.r/"other";elsewhere.mkdir()
  with self.assertRaises(ValueError):p.write_normal_probe_markers(probe,elsewhere,value)
  outside=self.r/"protected";outside.write_bytes(b"not a marker");outside.chmod(0o600);link=scratch/".gfctl-volume-id";link.symlink_to(outside)
  with self.assertRaises(FileExistsError):p.write_normal_probe_markers(probe,scratch,value)
  self.assertEqual(outside.read_bytes(),b"not a marker");self.assertEqual(outside.stat().st_mode&0o777,0o600);self.assertFalse((probe/"enrolled-volume").exists())
  link.unlink();link.write_bytes(b"prior marker");link.chmod(0o400)
  with self.assertRaises(FileExistsError):p.write_normal_probe_markers(probe,scratch,value)
  self.assertEqual(link.read_bytes(),b"prior marker");self.assertEqual(link.stat().st_mode&0o777,0o400)
if __name__=="__main__":unittest.main(verbosity=2)
