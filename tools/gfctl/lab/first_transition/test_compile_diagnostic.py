"""Exact LAB diagnostic proxy regressions. No Docker or real network execution."""
import contextlib, io, os, re, subprocess, sys, tempfile, types, unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
import compile_diagnostic as d

ID={"release_image_id":"sha256:"+"a"*64,"config_digest":"sha256:"+"b"*64,"platform_digest":"sha256:"+"c"*64,
    "rootfs_sha256":"d"*64,"id_semantics":"descriptor-platform-id"}
ENV={"GITHUB_REPOSITORY":"OlehProtsun/GF3","RUNNER_ENVIRONMENT":"github-hosted","GITHUB_EVENT_NAME":"push","GITHUB_REF":d.REF}
def exact_context(phase):
    parent=Path(tempfile.gettempdir())/("gf3ds-test" if phase=="first-clean-import" else "gf3dn-test")/"gf3-pub-00000000"
    return dict(sock=parent/"docker.sock",data_root=parent/"data",identity=ID,phase=phase,slot="next",work=Path(tempfile.gettempdir())/"first-physical")

class ProxyTests(unittest.TestCase):
    def exercise(self,phase,rc,*,raised=False,timeout=False,writer_failure=False):
        ctx=exact_context(phase);record=[];calls=[];snap=[]
        argv=list(d.expected_argv(ctx["sock"],ID["release_image_id"]))
        out=b"catalog stdout credentials=NEVER_EXPORT_RAW_TEST"
        err=b"OCI runtime create failed: failed to create shim task: operation not permitted: no space left on device TOKEN=NEVER_EXPORT_RAW_TEST"
        result=subprocess.CompletedProcess(argv,rc,out,err if phase=="daily-normal" else None)
        exc=subprocess.TimeoutExpired(argv,120,output=out,stderr=err) if timeout else subprocess.CalledProcessError(rc,argv,output=out,stderr=err)
        def run(a,*args,**kwargs):
            calls.append((a,args,kwargs))
            if a!=argv:return other
            if raised:raise exc
            return result
        other=subprocess.CompletedProcess(["unrelated"],0,b"",None)
        original=types.SimpleNamespace(run=run,PIPE=subprocess.PIPE)
        owner=types.SimpleNamespace(sp=original)
        def snapshot(sock,root):
            self.assertEqual((sock,root),(ctx["sock"],ctx["data_root"]));snap.append("metadata")
            return {"private_socket":True}
        def emit(path,doc):
            self.assertEqual(path,ctx["work"]/d.RECEIPT)
            if writer_failure:raise OSError("test failure")
            record.append(doc)
        kwargs={"input":None,"timeout":120,"stdout":subprocess.PIPE,"check":phase=="first-clean-import"}
        if phase=="daily-normal":kwargs.update(stderr=subprocess.PIPE,env={"HOME":"/secret-test","PATH":"/opaque-test"})
        with patch.dict(os.environ,ENV,clear=True),patch.object(d,"available_snapshot",snapshot),patch.object(d,"write_record",emit),contextlib.redirect_stderr(io.StringIO()):
            with d.observe_compile(owner,"sp",**ctx):
                self.assertIsNot(owner.sp,original)
                self.assertIs(owner.sp.run(["unrelated"],check=False),other)
                wrong=argv[:-1]+["--other"]
                self.assertIs(owner.sp.run(wrong,timeout=10),other)
                if raised:
                    try:owner.sp.run(argv,**kwargs)
                    except (subprocess.CalledProcessError,subprocess.TimeoutExpired) as e:self.assertIs(e,exc)
                    else:self.fail("original exception swallowed")
                else:self.assertIs(owner.sp.run(argv,**kwargs),result)
            self.assertIs(owner.sp,original)
        self.assertEqual(len(calls),3);self.assertIs(calls[-1][0],argv);self.assertEqual(calls[-1][1],());self.assertEqual(calls[-1][2],kwargs)
        self.assertEqual(len(snap),2)
        if writer_failure:self.assertEqual(record,[]);return None
        self.assertEqual(len(record),1);doc=record[0];self.assertEqual(doc["ordinal"],1)
        self.assertEqual(doc["argv_sha256"],d.argv_identity(argv));self.assertEqual(doc["release_image_id"],ID["release_image_id"])
        self.assertEqual(doc["context"]["environment_explicit"],phase=="daily-normal")
        self.assertEqual(doc["context"]["check_requested"],phase=="first-clean-import")
        self.assertEqual(doc["result"]["returncode"],None if timeout else rc)
        encoded=d.canon(doc);self.assertNotIn(b"NEVER_EXPORT_RAW_TEST",encoded);self.assertNotIn(b"/secret-test",encoded);self.assertNotIn(b"/opaque-test",encoded)
        if phase=="daily-normal" or raised:
            self.assertIn("permission",doc["result"]["stderr_markers"])
            self.assertIn("oci-runtime",doc["result"]["stderr_markers"]);self.assertIn("containerd-shim",doc["result"]["stderr_markers"])
            self.assertIn("disk-space",doc["result"]["stderr_markers"])
        else:self.assertIsNone(doc["result"]["stderr_bytes_or_chars"])
        return doc
    def test_exact_early_and_later_return_same_and_hash_matches(self):
        earlier=self.exercise("first-clean-import",0)
        later=self.exercise("daily-normal",125)
        self.assertEqual(earlier["argv_sha256"],later["argv_sha256"])
        self.assertEqual(later["result"]["docker_cli_status"],"engine-run-error")
    def test_original_check_exception_and_timeout_identity(self):
        e=self.exercise("first-clean-import",126,raised=True)
        self.assertEqual(e["result"]["exception"],"CalledProcessError")
        self.assertEqual(e["result"]["docker_cli_status"],"command-cannot-invoke")
        t=self.exercise("daily-normal",0,raised=True,timeout=True)
        self.assertEqual(t["result"]["exception"],"TimeoutExpired");self.assertIsNone(t["result"]["returncode"])
    def test_observer_failure_does_not_replace_result_or_exception(self):
        self.exercise("daily-normal",125,writer_failure=True)
        self.exercise("first-clean-import",126,raised=True,writer_failure=True)
    def test_unknown_scope_and_argv_do_not_observe_or_execute_more(self):
        ctx=exact_context("daily-normal");result=object();calls=[]
        original=types.SimpleNamespace(run=lambda *a,**k:(calls.append((a,k)),result)[1]);owner=types.SimpleNamespace(sp=original)
        with patch.dict(os.environ,{**ENV,"GITHUB_REF":"refs/heads/PROD2"},clear=True),patch.object(d,"write_record",side_effect=AssertionError):
            with d.observe_compile(owner,"sp",**ctx):
                self.assertIs(owner.sp,original)
                self.assertIs(owner.sp.run(list(d.expected_argv(ctx["sock"],ID["release_image_id"]))),result)
        self.assertEqual(len(calls),1)
    def test_signals_and_fixed_categories_no_freeform(self):
        e=d.process_result(137,b"secret",b"failed to start shim; permission denied",exception=None)
        self.assertEqual(e["container_signal_hint"],9);self.assertIsNone(e["direct_signal"])
        e=d.process_result(-15,None,None,exception="CalledProcessError");self.assertEqual(e["direct_signal"],15)
        self.assertEqual(d.known_failure(b"unrelated secret/path/credential"),[])
        self.assertEqual(d.kv_numbers(b"MemAvailable: 100 kB\nSwapFree: 0 kB\nsecret: value\n",{"MemAvailable","SwapFree"}),{"MemAvailable":100,"SwapFree":0})
        self.assertEqual(d.numeric("max"),"max");self.assertIsNone(d.numeric("not-a-number"))

class WriterTests(unittest.TestCase):
    @unittest.skipUnless(os.name=="posix","Linux file mode and no-follow semantics")
    def test_bounded_private_record_no_symlink_no_overflow(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)/"first-physical";root.mkdir(mode=0o700);target=root/d.RECEIPT
            for i in range(2):d.write_record(target,{"n":i})
            self.assertEqual(target.read_bytes(),b'{"n":0}\n{"n":1}\n')
            self.assertEqual(target.stat().st_mode&0o777,0o600)
            with self.assertRaises(ValueError):d.write_record(target,{"oversized":"x"*16384})
            self.assertEqual(target.read_bytes(),b'{"n":0}\n{"n":1}\n')
            target.unlink();real=root/"sentinel";real.write_bytes(b"untouched");target.symlink_to(real)
            with self.assertRaises(OSError):d.write_record(target,{"n":2})
            self.assertEqual(real.read_bytes(),b"untouched")

if __name__=="__main__":unittest.main(verbosity=2)
