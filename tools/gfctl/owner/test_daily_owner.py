"""Offline public entry/approval/receipt tests. Synthetic boundaries are explicit; no live routes."""
import contextlib, hashlib, importlib.util, io, json, os, shutil, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
def module(name, file):
    s = importlib.util.spec_from_file_location(name, file)
    m = importlib.util.module_from_spec(s); s.loader.exec_module(m); return m
d = module("launch",HERE/"daily.py")
ADMIT = HERE/"daily-admission.py"
if not ADMIT.exists(): ADMIT = HERE.parent/"lab/first_transition/daily_support/daily-admission.py"
a = module("stock_admission",ADMIT)
def raw(x): return (json.dumps(x,sort_keys=True,separators=(",",":"))+"\n").encode("ascii")
def put(p,b):
    p.parent.mkdir(parents=True,exist_ok=True)
    p.write_bytes(raw(b) if isinstance(b,dict) else b)
def hx(b): return hashlib.sha256(b).hexdigest()

class Case(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup); self.t=Path(tmp.name).resolve()
        self.home=self.t/"owner"; self.home.mkdir(mode=0o700); self.root=self.t/"issuer"; self.root.mkdir()
        self.cfg=self.home/"daily.json"; self.site=self.home/"site.json"
        self.q={"kind":"gf3-daily-site-incumbent/1","scope":"read-only-before-publisher-consent","owner":"v2",
                "before":"b"*40,"target":"a"*40,"machine_sha256":"e"*64,
                "ci":{"run":42,"attempt":2},"observed_utc":int(time.time())}
        put(self.cfg,{"publisher":"split","results":str(self.root)});put(self.site,{"host":"signed.invalid","machine_sha256":self.q["machine_sha256"]})
        self.calls=[]; self.deny=False;self.expired=False; self.mode="clean"
        self.evidence=self.root/self.q["target"]/"material"
    def seed(self):
        s=self.q;e=self.evidence
        ci={"kind":"gf3-publisher-ci-subject/1","scope":"publisher-canonical","target":s["target"],
            "canonical_push_verified":True,"repository":"OlehProtsun/GF3","branch":"PROD2","event":"push",
            "run_id":42,"attempt":2}
        ef=b'{"syntheticTestOnly":true}\n'
        o={"kind":"gf3-publisher-observation/1","scope":"publisher-canonical","canonical_push_verified":True,
           "target":s["target"],"before":s["before"],"canonical_ci_sha256":hx(raw(ci)),"compiled_sha256":hx(ef)}
        put(e/"canonical-ci.json",ci);put(e/"compiled-catalog.json",ef);put(e/"publisher-observation.json",o)
        for f in ("material.publisher-observation.sha256","ready.pin"):put(e.parent/f,(hx(raw(o))+"\n").encode())
    def fake_child(self, script, command, *args, **kw):
        # Only the three real outer commands can reach this offline provider. No SSH, key or Docker.
        self.assertEqual(script,"daily-admission.py"); self.calls.append(command)
        self.assertFalse(any(k in kw for k in ("input","stdin","shell")))
        def arg(n):return Path(args[args.index(n)+1])
        if command=="publisher-request": put(arg("--out"), self.q);return
        if command=="stage-status":
            self.assertIn("--profile",args);return
        self.assertEqual(command,"prepare-release")
        self.assertIn("--operator-console",args);self.assertEqual(arg("--site"),self.site)
        p=arg("--out");p.mkdir(mode=0o700)
        self.assertEqual(arg("--evidence"),self.evidence)
        self.assertEqual(arg("--observation-pin-file").read_bytes(),(self.evidence.parent/"ready.pin").read_bytes())
        if self.deny: raise subprocess.CalledProcessError(4 if self.deny == "before-transfer" else 2, "offline helper")
        signed={"target":self.q["target"],"before":self.q["before"],"machine_sha256":self.q["machine_sha256"],"expires":int(time.time())+(-1 if self.expired else 180)}
        for n,b in {"qualification.json":raw({"fixture":True}),"qualification.json.sig":b"fixture-pub","profile.json":raw(signed),"profile.json.sig":b"fixture-site"}.items(): put(p/"site"/n,b)
        pair={n:hx((p/"site"/n).read_bytes()) for n in ("qualification.json","qualification.json.sig","profile.json","profile.json.sig")}
        terms={"target":self.q["target"],"request":"c"*32}
        approval=dict(**terms,ci=self.q["ci"],machine_sha256=self.q["machine_sha256"],next=pair)
        put(p/"stage/stage-approval.json",approval)
        put(p/"stage/stage-result.json",{**terms,"kind":"gf3-daily-stage-result/1","approval_sha256":hx(raw(approval)),
            "installed_pair":pair,"deployment_performed":False,"installation_grants_other_than_profile":False})
        put(p/"stage/stage-status.json",{**terms,"kind":"gf3-daily-stage-status/1","state":"EXACT_COMPLETED_CURRENT_PAIR","pair":"exact-new",
            "pending":self.mode=="pending","ready":True,"completed_receipt":self.mode!="missing","deployment_performed":False})
    def exercise(self, status=False):
        # Only terminal/held issuer ownership, actual external children are replaced. Test the public CLI parser.
        with patch.object(d,"owner_terminal"),patch.object(d,"publisher_view",return_value=(self.root,None)),\
             patch.object(d,"anchor",side_effect=lambda p,*x,**k:p),patch.object(d,"invoke",side_effect=self.fake_child),\
             patch.object(sys,"argv",["daily.py","status" if status else "daily","--config",str(self.cfg)]),\
             contextlib.redirect_stdout(io.StringIO()) as out:
            d.main()
            return out.getvalue()
    def test_composed_public_entry_exact_readback_then_status(self):
        self.seed();out=self.exercise()
        self.assertIn("[11]",out);self.assertEqual(self.calls,["publisher-request","prepare-release"])
        self.assertFalse((self.home/"active-admission.json").exists())
        self.exercise(True);self.assertEqual(self.calls[-1],"stage-status")
        with self.assertRaises(ValueError):self.exercise()
        self.assertEqual(self.calls.count("prepare-release"),1)
    def test_missing_issuer_creates_only_local_read_only_request(self):
        with self.assertRaises(ValueError):self.exercise()
        self.assertEqual(self.calls,["publisher-request"]);self.assertTrue((self.home/"last-request.json").is_file());self.assertFalse((self.home/"active-admission.json").exists())
    def test_expired_request_never_exposes_material(self):
        self.seed();self.q["observed_utc"]-=182
        with self.assertRaises(ValueError):self.exercise()
        self.assertEqual(self.calls,["publisher-request"])
    def test_first_transition_not_ordinary(self):
        self.q["before"]=d.FIRST_SOURCE
        with self.assertRaises(ValueError):d.subject(raw(self.q))
    def test_wrong_tip_run_and_changed_catalog_never_signed(self):
        self.seed(); self.q["ci"]["attempt"]=4
        with self.assertRaises(ValueError):self.exercise()
        self.q["ci"]["attempt"]=2;(self.evidence/"compiled-catalog.json").write_bytes(b"changed")
        with self.assertRaises(ValueError):self.exercise()
        self.assertNotIn("prepare-release",self.calls)
    def test_pin_mismatch_precedes_admit(self):
        self.seed();put(self.evidence.parent/"ready.pin",("f"*64+"\n").encode())
        with self.assertRaises(ValueError):self.exercise()
        self.assertEqual(self.calls,["publisher-request"])
    def test_canceled_effect_never_replayed_even_for_new_target(self):
        self.seed();self.deny=True
        with self.assertRaises(subprocess.CalledProcessError):self.exercise()
        self.q["target"]="5"*40
        with self.assertRaises(ValueError):self.exercise()
        self.assertEqual(self.calls,["publisher-request","prepare-release"])
    def test_explicit_cancellation_before_first_effect_requires_a_new_operator_run(self):
        self.seed();self.deny="before-transfer"
        with self.assertRaises(SystemExit) as exc:self.exercise()
        self.assertEqual(exc.exception.code,4);self.assertFalse((self.home/"active-admission.json").exists())
        self.assertEqual(self.calls.count("prepare-release"),1)
        self.deny=False;self.exercise();self.assertEqual(self.calls.count("prepare-release"),2)
    def test_pending_stage_does_not_open_deploy(self):
        self.seed();self.mode="pending"
        with self.assertRaises(ValueError):self.exercise()
        self.assertTrue((self.home/"active-admission.json").is_file());self.exercise(True)
        self.assertEqual(self.calls.count("prepare-release"),1)
    def test_no_terminal_stage_receipt(self):
        self.seed();self.mode="missing"
        with self.assertRaises(ValueError):self.exercise()
    def test_expired_profile_no_go(self):
        self.seed();self.expired=True
        with self.assertRaises(ValueError):self.exercise()
    def test_individual_labels_defaults_and_cancellation(self):
        for verb,label in a.VERBS.items():
            token=a.OPERATOR_CONSOLE.set(True)
            try:
                for answer,ok in ((label,True),("",False),("yes",False),("TRANSFER",False)):
                    with self.subTest(verb=verb,answer=answer),patch("builtins.input",return_value=answer),contextlib.redirect_stdout(io.StringIO()):
                        if ok:a.confirm_label(verb,self.q["target"])
                        else:
                            with self.assertRaises(ValueError):a.confirm_label(verb,self.q["target"])
                with patch("builtins.input",return_value="TRANSFER"),contextlib.redirect_stdout(io.StringIO()):a.confirm_label("transfer",self.q["target"],transfer=True)
            finally:a.OPERATOR_CONSOLE.reset(token)
        with patch("builtins.input",return_value="PUBLISHER"),self.assertRaises(ValueError):a.confirm_label("publisher",self.q["target"])
        with patch("builtins.input",return_value="SIGN PUBLISHER "+self.q["target"][:12]):a.confirm_label("publisher",self.q["target"])
    def test_actual_no_tty_public_entry_never_reads_host_or_secrets(self):
        z=subprocess.run([sys.executable,"-ISB",str(HERE/"daily.py"),"--config",str(self.t/"nonexistent")],
                         input=b"",capture_output=True,timeout=10)
        self.assertEqual(z.returncode,2,z.stdout+z.stderr)
        self.assertIn(b"HOLD",z.stderr);self.assertFalse((self.home/"runs").exists())
    def test_actual_status_issuer_bounded_bad_input_no_writes(self):
        z=subprocess.run([sys.executable,"-ISB",str(HERE/"daily.py"),"issuer"],input=b"x"*18000,capture_output=True,timeout=10)
        self.assertEqual(z.returncode,2);self.assertEqual(z.stdout,b"");self.assertIn(b"HOLD",z.stderr)
    def test_actual_command_line_parse(self):
        for f,args in [(HERE/"daily.py",["--help"]),(ADMIT,["prepare-release","--help"])]:
            z=subprocess.run([sys.executable,"-ISB",str(f),*args],capture_output=True,timeout=10)
            self.assertEqual(z.returncode,0,z.stderr)
            if f==ADMIT:self.assertIn(b"--operator-console",z.stdout)
    @unittest.skipUnless(os.name=="nt","native Windows inventory, no distribution startup")
    def test_actual_windows_fixed_bridge_no_start_or_default(self):
        for value in ("docker-desktop","docker-desktop-data","bad/path","GF3-Not-Enrolled-Test-4f6371"):
            with self.subTest(value=value),self.assertRaises(ValueError):d.publisher_view({"publisher":"wsl2","distribution":value})

if __name__=="__main__":unittest.main(verbosity=2)
