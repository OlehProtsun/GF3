"""Fast entry/argv regressions only. The physical experiment also requires a real Docker runner."""
import copy,sys,unittest
from contextlib import ExitStack
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
import bridge_probe as p
import bridge_scope as b
OK={"rc":0,"http":200};NO={"rc":7,"http":0}
WANT={f"{n}/tcp":[{"HostIp":"127.0.0.1","HostPort":str(n)}] for n in (80,443)}
CID="b"*64

class Probe(unittest.TestCase):
    def test_tls_and_static_token_no_proxy_or_insecure(self):
        with patch.object(b,"run",return_value=CompletedProcess([],0,b"200",b"")) as rr:
            self.assertEqual(p.curl("127.0.0.1","https"),OK)
            a=list(map(str,rr.call_args.args));self.assertIn("--fail",a)
            self.assertEqual(a[a.index("--noproxy")+1],"*");self.assertIn("--cacert",a)
            self.assertEqual(a[a.index("--resolve")+1],p.NAME+":443:127.0.0.1");self.assertNotIn("-k",a);self.assertNotIn("--insecure",a)
        for data,exact in ((p.ACME,True),(p.ACME+b"x",False),(b"",False)):
            with patch.object(b,"run",return_value=CompletedProcess([],0,data+b"\n200",b"")) as rr:
                self.assertEqual(p.acme("127.0.0.1"),dict(OK,exact_bytes=exact))
                self.assertTrue(str(rr.call_args.args[-1]).endswith("/.well-known/acme-challenge/"+p.TOKEN))

    def phase(self,internal,effective=None,host_status=None,token_valid=True):
        network="synthetic-probe"; label={p.LABEL:"yes"}; direct="172.24.0.3"
        endpoint={"Id":CID,"NetworkSettings":{"Networks":{network:{"IPAddress":direct}},
            "Ports":({"80/tcp":None,"443/tcp":None} if internal else WANT) if effective is None else effective},
            "HostConfig":{"PortBindings":WANT},"Config":{"Labels":label}}
        net={"Internal":internal,"IPAM":{"Config":[{"Subnet":"172.24.0.0/16"}]},"Labels":label,"Containers":{}}
        host_status=host_status or (NO if internal else OK);report={}
        def fake_curl(addr,scheme):
            self.assertIn(scheme,("https","http"));self.assertIn(addr,(direct,"127.0.0.1"));return OK if addr==direct else host_status
        def fake_acme(addr):
            status=fake_curl(addr,"http");return dict(status,exact_bytes=status==OK and (addr==direct or token_valid))
        with ExitStack() as st:
            def patcher(obj,k,**kwargs):return st.enter_context(patch.object(obj,k,**kwargs))
            patcher(b,"run",side_effect=lambda *a,**kw:CompletedProcess(a,1 if a[:3]==("docker","network","inspect") else 0,b"",b""))
            patcher(b,"j",side_effect=lambda *a: [endpoint] if a[:2]==("docker","inspect") else [net])
            patcher(b,"out",return_value=CID); create=patcher(b,"create",return_value="sealed");patcher(b,"seal",return_value="sealed")
            egress=patcher(b,"egress_test",return_value={"outdrop":{"dropped_packets":1},"hostdrop":{"dropped_packets":1}})
            patcher(p,"save");patcher(p,"curl",side_effect=fake_curl);patcher(p,"acme",side_effect=fake_acme)
            p.phase(network,internal,report);self.assertEqual(create.called,not internal);self.assertEqual(egress.called,not internal)
        return report["internal" if internal else "ordinary_fenced"]

    def test_expected_internal_and_closed_ordinary(self):
        self.assertTrue(self.phase(True)["no_effective_bindings"])
        r=self.phase(False);self.assertEqual(r["direct_acme"],r["loopback_acme"]);self.assertIn("denied_local_dummy_flows",r)

    def test_negative_published_wildcard(self):
        wide=copy.deepcopy(WANT);wide["443/tcp"][0]["HostIp"]="0.0.0.0"
        with self.assertRaisesRegex(ValueError,"not physically reachable"):self.phase(False,effective=wide)

    def test_negative_internal_no_mechanism(self):
        with self.assertRaisesRegex(ValueError,"not reproduced"):self.phase(True,effective=WANT,host_status=OK)

    def test_negative_token_and_bad_tls(self):
        with self.assertRaisesRegex(ValueError,"not physically reachable"):self.phase(False,token_valid=False)
        with self.assertRaisesRegex(ValueError,"not physically reachable"):self.phase(False,host_status={"rc":60,"http":0})

    def test_actual_rule_names_and_fail_closed_typed_diagnostics(self):
        rules=b.rules("br-123456abcdef").splitlines()
        self.assertEqual([r.split()[4] for r in rules if r.startswith(b"add chain ")],[b"host",b"gf3_lab_fwd"])
        self.assertEqual([r.split()[4] for r in rules if r.startswith(b"add rule ")],[b"host",b"host",b"gf3_lab_fwd",b"gf3_lab_fwd"])
        for stage,rc,diagnostic,msg in (("check",1,b"/dev/stdin:6:45-47: Error: syntax error, unexpected fwd\nSECRET",
                "nft check refused syntax rule 6 exit 1"),("apply",2,b"Error: operation not permitted\nSECRET",
                "nft apply refused permission rule 0 exit 2")):
            calls=[]
            def run(*a,**kw):
                calls.append(a)
                if a[0]=="nft":
                    self.assertEqual(kw["data"],b.rules("br-123456abcdef"));self.assertFalse(kw["check"])
                    if ("-c" in a)==(stage=="check"):return CompletedProcess(a,rc,b"",diagnostic)
                return CompletedProcess(a,0,b"",b"")
            with ExitStack() as st:
                for k,v in (("host",None),("dummy_ready",None),("out",""),("bridge_rows",({"Containers":{}}, "br-123456abcdef"))):
                    st.enter_context(patch.object(b,k,return_value=v))
                st.enter_context(patch.object(b,"run",side_effect=run));seal=st.enter_context(patch.object(b,"seal"))
                with self.assertRaises(ValueError) as err:b.create("synthetic")
                self.assertEqual(str(err.exception),msg);seal.assert_not_called()
            self.assertEqual(sum(a[0]=="nft" for a in calls),1 if stage=="check" else 2)

    def test_scoped_host_and_forward_policy(self):
        name="br-123456abcdef";rules=b.rules(name).decode().splitlines();affected=[s for s in rules if s.startswith("add rule")]
        self.assertEqual(len(affected),4);self.assertTrue(all(name in s for s in affected));self.assertNotIn("flush",b.rules(name).decode())
        self.assertTrue(any("iifname" in s and "established, related" in s and s.endswith("accept") for s in affected))
        for key in ("hostdrop","outdrop","indrop"):self.assertEqual(sum(f"counter name {key} drop" in s for s in affected),1)
        self.assertEqual(b.OPT["com.docker.network.bridge.host_binding_ipv4"],"127.0.0.1")
        self.assertEqual(b.OPT["com.docker.network.bridge.enable_ip_masquerade"],"false")

class NativeBound(unittest.TestCase):
    def test_native_baseline_network_receipt(self):
        # Only the injectable observation boundaries are synthetic here; the hosted native run
        # must still start the actual GF3 pair, check physical counters and execute stock verify_web.
        import importlib.util
        from types import ModuleType,SimpleNamespace
        from unittest.mock import Mock
        with ExitStack() as st:
            if importlib.util.find_spec("fcntl") is None:st.enter_context(patch.dict(sys.modules,{"fcntl":ModuleType("fcntl")}))
            import native as n
        info={"Id":"n","HostConfig":{"PortBindings":WANT},"NetworkSettings":{"Ports":WANT,"Networks":{n.NET:{"IPAddress":"172.23.0.3"}}}}
        app={"Id":"a","HostConfig":{"PortBindings":{}},"NetworkSettings":{"Ports":{"8080/tcp":None},"Networks":{n.NET:{"IPAddress":"172.23.0.4"}}}}
        network={"Containers":{"a":{},"n":{}},"IPAM":{"Config":[{"Subnet":"172.23.0.0/16"}]}}
        for case in ("ok","wildcard","extra-net","bad-tls","backend-publish"):
            ng=copy.deepcopy(info);backend=copy.deepcopy(app)
            if case=="wildcard":ng["NetworkSettings"]["Ports"]={"443/tcp":[{"HostIp":"0.0.0.0","HostPort":"443"}]}
            if case=="extra-net":ng["NetworkSettings"]["Networks"]["foreign"]={}
            if case=="backend-publish":backend["NetworkSettings"]["Ports"]={"8080/tcp":[{"HostIp":"127.0.0.1","HostPort":"8999"}]}
            mod=SimpleNamespace(verify_ipv6=Mock(),container=lambda x:ng if x=="nginx" else backend)
            with ExitStack() as st:
                def m(obj,k,**kw):return st.enter_context(patch.object(obj,k,**kw))
                ev=m(n,"append");m(b,"bridge_rows",return_value=(network,"unused"));m(b,"out",return_value="fixture")
                queries=m(b,"run",return_value=CompletedProcess([],60 if case=="bad-tls" else 0,b"000" if case=="bad-tls" else b"200",b""))
                closure=m(b,"egress_test",return_value={"outdrop":{"dropped_packets":1},"hostdrop":{"dropped_packets":1}})
                if case!="ok":
                    with self.assertRaises(ValueError):n.network_receipt(mod)
                    closure.assert_not_called();continue
                n.network_receipt(mod);closure.assert_called_once_with(n.NET,"n");self.assertEqual(mod.verify_ipv6.call_count,2)
                self.assertEqual([x.args[0] for x in ev.call_args_list],["loopback-map","loopback-transport","synthetic-egress-denial"])
                self.assertEqual(len(queries.call_args_list),2)
                for call,addr in zip(queries.call_args_list,("172.23.0.3","127.0.0.1")):
                    args=call.args;self.assertIn("--noproxy",args);self.assertEqual(args[args.index("--resolve")+1],n.DOMAIN+":443:"+addr)
                    self.assertIn("--cacert",args);self.assertIn("--fail",args);self.assertNotIn("--insecure",args)

class DiagnosticBound(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import importlib.util
        from types import ModuleType
        with ExitStack() as st:
            if "fcntl" not in sys.modules and importlib.util.find_spec("fcntl") is None:st.enter_context(patch.dict(sys.modules,{"fcntl":ModuleType("fcntl")}))
            import native
        cls.n=native

    def test_exact_private_child_result_only_and_original_failure(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        n=self.n;private=n.STATE/"release-cdf7182fbec1-known"/"health"/"compose.json";res=CompletedProcess([],1,"SECRET", "SECRET")
        raw=Mock();raw.run.return_value=res;r=SimpleNamespace(subprocess=raw);n.private_compose_observer(r)
        prefix=("docker","compose","-p","gf3","--env-file","/dev/null","-f")
        arg=(*prefix,str(private),"up","-d","gf3-app");kw={"input":object(),"env":object(),"capture_output":True,"timeout":120,"text":True}
        with patch.object(n,"private_compose_receipt") as diag:
            self.assertIs(r.subprocess.run(arg,**kw),res);raw.run.assert_called_once_with(arg,**kw);diag.assert_called_once_with(private,arg[8:],res)
            for outside in (n.STATE/"release-cdf7182fbec1-known"/"closed-public"/"compose.json",
                            n.STATE.parent/"foreign"/"release-cdf7182fbec1-known"/"health"/"compose.json",private.with_name("not-compose.json")):
                diag.reset_mock();other=(*prefix,str(outside),"up","gf3-app");self.assertIs(r.subprocess.run(other,**kw),res);diag.assert_not_called()
            diag.reset_mock();success=CompletedProcess([],0,"SECRET","SECRET");raw.run.return_value=success
            self.assertIs(r.subprocess.run(arg,**kw),success);diag.assert_not_called()
            raw.run.return_value=res;diag.side_effect=ValueError("SENSITIVE")
            with patch.object(n,"append",side_effect=RuntimeError("SENSITIVE")):self.assertIs(r.subprocess.run(arg,**kw),res)
            original=TimeoutError("unchanged original exception");raw.run.side_effect=original
            with self.assertRaises(TimeoutError) as err:r.subprocess.run(arg,**kw)
            self.assertIs(err.exception,original)

    def test_diag_redaction_owned_logs_and_no_database_operation(self):
        import json
        from types import SimpleNamespace
        n=self.n;path=n.STATE/"release-cdf7182fbec1-1bcd"/"health"/"compose.json";img="sha256:"+"2"*64
        unsafe="SENSITIVE-DO-NOT-EXPORT";seen=[];queries=[]
        def docker(argv,**kw):
            queries.append(argv)
            if argv[1]=="logs":
                self.assertEqual(argv[-1],"a"*64)
                return CompletedProcess(argv,0,b"",("SQLite Error 8: 'attempt to write a readonly database' "+unsafe).encode())
            self.assertEqual(argv[1],"inspect");svc="nginx" if argv[-1].endswith("nginx-1") else "gf3-app"
            fields=["a"*64 if svc=="gf3-app" else "b"*64,"gf3",svc,str(path) if svc=="gf3-app" else "/unrelated/"+unsafe,
                    img,"exited","1","false","unhealthy"]
            return CompletedProcess(argv,0,"|".join(fields).encode(),b"")
        with ExitStack() as st:
            def m(obj,k,**kw):return st.enter_context(patch.object(obj,k,**kw))
            m(n,"subject",return_value={"image":img,"revision":"cdf7182fbec1"+"f"*28});m(n,"phase",return_value="v2")
            m(n,"append",side_effect=lambda tag,**d:seen.append((tag,copy.deepcopy(d))))
            root=Path("/synthetic-only");m(n,"volume",return_value=root);m(n.sp,"run",side_effect=docker)
            m(n.os,"O_NOATIME",new=1<<18,create=True);m(n.os,"O_NOFOLLOW",new=1<<17,create=True)
            op=m(n.os,"open",return_value=9);m(n.os,"fstat",return_value=SimpleNamespace(st_mode=0o100600,st_nlink=1))
            rd=m(n.os,"pread",return_value=b"SQLite format 3\0"+bytes((16,0,2,2)),create=True);m(n.os,"close")
            m(Path,"lstat",side_effect=FileNotFoundError)
            n.private_compose_receipt(path,["up","--wait","gf3-app"],CompletedProcess([],1,"ignored "+unsafe,"container exited "+unsafe))
            op.assert_called_once_with(root/"SQLite.db",n.os.O_NOFOLLOW|n.os.O_NOATIME|n.os.O_RDONLY);rd.assert_called_once_with(9,20,0)
        self.assertNotIn(unsafe,json.dumps(seen));self.assertEqual([x[0] for x in seen],["private-compose-refused","private-compose-details"])
        d=seen[-1][1];self.assertEqual((d["verb"],d["service"],d["code"],d["compose"]),("up","gf3-app",1,"process-exited"))
        self.assertEqual(d["subjects"]["gf3-app"]["application_category"],"sqlite-readonly")
        self.assertFalse(d["subjects"]["nginx"]["owned_private_subject"]);self.assertEqual(len([v for v in queries if v[1]=="logs"]),1)
        self.assertEqual(d["sqlite_rw_format"],[2,2]);self.assertIsNone(d["wal_size"]);self.assertIsNone(d["shm_size"])

class BeforeSpending(unittest.TestCase):
    def exercise(self,wal_ok,spent=False):
        import contextlib,importlib.util,json,os,sqlite3,tempfile
        from types import ModuleType,SimpleNamespace
        with ExitStack() as st:
            if "fcntl" not in sys.modules and importlib.util.find_spec("fcntl") is None:st.enter_context(patch.dict(sys.modules,{"fcntl":ModuleType("fcntl")}))
            import native as n
        with tempfile.TemporaryDirectory() as temp,ExitStack() as st:
            root=Path(temp).resolve();normal=root/"normal-probe-v2";node=root/"enrolled";reg=root/"reg";state=root/"state";meta=root/"in.json"
            for d in (normal,node,reg,state):d.mkdir()
            ids=("20260401100000_Synthetic",)
            for d,mode in ((normal,"DELETE"),(node,"WAL")):
                (d/"communication-gifs").mkdir()
                with contextlib.closing(sqlite3.connect(d/"SQLite.db")) as db,db:
                    db.execute("PRAGMA journal_mode="+mode)
                    db.execute("CREATE TABLE __EFMigrationsHistory(MigrationId TEXT PRIMARY KEY, ProductVersion TEXT)")
                    db.execute("INSERT INTO __EFMigrationsHistory VALUES(?,?)",(ids[0],"10"))
            (reg/"enrolled-volume").write_bytes(b"synthetic\n")
            meta.write_text(json.dumps({"ids":ids}));(reg/"enrolled-generation").write_bytes(b"v2\n")
            if spent:(state/"first-transition-consumed.json").write_text("stopped")
            for k,val in (("R",root),("STATE",state),("REG",reg),("BIN",root),("META",meta)):
                st.enter_context(patch.object(n,k,val))
            def m(obj,k,**kw):return st.enter_context(patch.object(obj,k,**kw))
            m(n.os,"chown",new=lambda *a:None,create=True)
            if not hasattr(os,"O_NOATIME"):m(os,"O_NOATIME",new=0,create=True)
            if not hasattr(os,"O_NOFOLLOW"):m(os,"O_NOFOLLOW",new=0,create=True)
            if not hasattr(os,"pread"):
                def read(fd,count,offset):os.lseek(fd,offset,0);return os.read(fd,count)
                m(os,"pread",new=read,create=True)
            tool=n.mod("gfctl_synthetic_discriminator_stock_maintenance",Path(__file__).resolve().parents[4]/"deploy/security/gf3_maintenance.py")
            target={"image":"sha256:"+"a"*64,"revision":"c"*40};old={"image":"sha256:"+"b"*64};source_digest=n.digest((node/"SQLite.db").read_bytes());seen=[]
            catalog=lambda db,*,fenced: ("schema","history") if fenced else self.fail("unfenced scratch read")
            product=SimpleNamespace(maintenance_tool=lambda *a:tool,container=lambda *a:{"Image":old["image"],"Config":{"Env":[]}})
            m(n,"modules",return_value=(product,SimpleNamespace(FIRST_USED="first-transition-consumed.json"),SimpleNamespace(_startup_catalog=catalog)))
            m(n,"subject",side_effect=lambda key:target if key=="v2" else old);m(n,"volume",return_value=node);m(n,"localgit",return_value=n.BASE)
            m(n,"events",return_value=[{"stage":"per-release-startup-grant","slot":"v2","qualified":{"image_id":target["image"],"http_health":True},"schema":"schema","history":"history"}])
            m(n,"database_basis",side_effect=lambda:n.digest((node/"SQLite.db").read_bytes()))
            m(n,"append",side_effect=lambda tag,**d:seen.append({"stage":tag,**d}))
            states={};started=[]
            def docker(*args,**kw):
                if args[0]=="run":
                    mode=("delete","wal")[len(started)];ident=("d" if mode=="delete" else "e")*64;started.append(mode);scratch=root/("private-readonly-"+mode)
                    self.assertIn(f"type=bind,src={scratch},dst=/data,readonly",args);self.assertEqual(args[-2:],(target["image"],"--gf3-maintenance-health"))
                    self.assertEqual(args[args.index("--network")+1],"none");self.assertNotIn("-p",args)
                    states[ident]={"Image":target["image"],"HostConfig":{"NetworkMode":"none","PortBindings":None},
                        "Config":{"Labels":{n.LABEL:"yes"},"Cmd":["--gf3-maintenance-health"],"Entrypoint":["dotnet","WebApi.dll"]},
                        "Mounts":[{"Source":str(scratch),"Destination":"/data","RW":False}]+[{"Source":str(reg/f),"Destination":"/run/gfctl/"+f,"RW":False} for f in ("enrolled-generation","enrolled-volume")],
                        "State":{"Running":mode=="delete" or wal_ok,"ExitCode":0 if mode=="delete" or wal_ok else 134}}
                    return ident.encode()
                if args[0]=="inspect":return json.dumps([states[args[1]]]).encode()
                if args[0]=="stop":states[args[-1]]["State"]["Running"]=False;return b""
                if args[0]=="rm":del states[args[1]];return b""
                self.fail("unreviewed Docker test action")
            def cmd(args,**kw):
                if args[1]=="logs":return CompletedProcess(args,0,b"",b"SQLite Error 14: 'unable to open database file' SECRET")
                if args[1]=="exec":return CompletedProcess(args,0,b'{"canConnect":true}\n200',b"")
                self.fail("unreviewed process")
            m(n,"dk",side_effect=docker);m(n.sp,"run",side_effect=cmd)
            if spent:
                with self.assertRaisesRegex(ValueError,"before first grant"):n.readonly_discriminator()
                self.assertEqual(started,[]);return
            if wal_ok:n.readonly_discriminator()
            else:
                with self.assertRaisesRegex(ValueError,"failed before a grant"):n.readonly_discriminator()
            self.assertEqual(started,["delete","wal"]);self.assertEqual(states,{})
            self.assertEqual([x["stage"] for x in seen],["pre-spend-private-health","pre-spend-private-health","pre-spend-boundary"])
            self.assertEqual([x["healthy"] for x in seen[:2]],[True,wal_ok]);self.assertEqual(seen[-1]["source_db_format"],[2,2])
            self.assertFalse(seen[-1]["first_grant_created"]);self.assertFalse(seen[-1]["one_time_spent"])
            self.assertEqual(n.digest((node/"SQLite.db").read_bytes()),source_digest);self.assertNotIn("SECRET",json.dumps(seen))
            if not wal_ok:self.assertEqual(seen[1]["category"],"sqlite-cantopen")
    def test_exact_discriminator_scratch_positive(self):self.exercise(True)
    def test_negative_wal_app_stops_without_a_grant(self):self.exercise(False)
    def test_existing_spend_stops_before_an_endpoint(self):self.exercise(False,spent=True)

if __name__=="__main__":unittest.main(verbosity=2)
