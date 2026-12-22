"""No hypervisor operation: verify the exact native component fixture admissions and wire scopes."""
import ast
from pathlib import Path
import stat
import sys
from types import SimpleNamespace
import unittest

H=Path(__file__).resolve().parent
# -I omits the script directory; admit only siblings from this fixed checkout.
sys.path.insert(0,str(H))
import wire as w

LAB=H.parent

class FixtureWire(unittest.TestCase):
    def setUp(self):
        self.rid="native-stage-"+"a"*32
        self.v="00000000-0000-0000-0000-000000000001"
        self.disk="00000000-0000-0000-0000-000000000002"
        self.env={"GITHUB_ACTIONS":"true","GITHUB_REPOSITORY":w.REPO,"GITHUB_REF":w.BRANCH,
                "RUNNER_ENVIRONMENT":"github-hosted","RUNNER_TEMP":w.RUNNER,"GF3_PLANNED_MOVE":"1",
                "CANDIDATE_SHA":w.CANDIDATE,"CANDIDATE_WHEEL_SHA256":w.WHEEL,
                "GITHUB_EVENT_NAME":"push","GITHUB_RUN_ATTEMPT":"1","GITHUB_RUN_ID":"123456789",
                "GITHUB_SHA":"6"*40}

    def test_only_exact_candidate_and_disposable_hosted_branch(self):
        self.assertTrue(w.admissible(self.env))
        for key in self.env:
            with self.subTest(key=key):
                self.assertFalse(w.admissible(self.env|{key:"other"}))

    def test_raw_dependencies_remain_established(self):
        self.assertEqual(len(w.SOURCE_FILES),15)
        for name,value in w.SOURCE_FILES.items():
            self.assertEqual(w.pin((LAB/name).read_bytes()),value,name)

    def test_journal_probe_is_exact_read_only_operation_on_B(self):
        op="2"*32
        self.assertEqual(w.stage_event(op),"/usr/local/bin/gfctl-v2 ops show "+op+" --json")
        for bad in (op+";x","../x",op+" --other",op.upper()+" "):
            with self.assertRaises(ValueError):w.stage_event(bad)

    def test_only_one_known_iso_hook_and_no_default_driver(self):
        original=(LAB/"kvm_disk_loss/prepare.sh").read_bytes()
        modified=w.prelude(original)
        self.assertEqual(modified,w.prelude(original))
        self.assertNotIn(w.BORROWED_BRANCH,modified)
        self.assertNotIn(w.BORROWED_MEDIA_GUARD,modified)
        self.assertEqual(modified.count(w.BRANCH.encode("ascii")),3)
        self.assertEqual(modified.count(w.ADD+w.ISO),1)
        self.assertNotIn(w.TAIL,modified)
        with self.assertRaises(ValueError):w.prelude(original.replace(w.ISO,w.ISO+b"echo changed\n"))

    def test_pinned_input_collector_is_restricted_to_the_new_branch(self):
        raw=(LAB/"kvm_disk_loss/stock_inputs.py").read_bytes()
        new=w.collector(raw)
        self.assertEqual(new.replace(w.BRANCH.encode("ascii"),w.BORROWED_BRANCH),raw)
        self.assertNotIn(w.BORROWED_BRANCH,new)
        with self.assertRaises(ValueError):w.collector(raw+b"# changed\n")
        env=self.env|{"GITHUB_REF":w.BORROWED_BRANCH.decode("ascii")}
        self.assertFalse(w.admissible(env))

    def test_operator_wire_cannot_name_selector_or_ship_code(self):
        self.assertEqual(w.operator("stage",self.rid,"7"*64).split(),
                         ["/usr/local/bin/gfctl-v2","offsite","stage-private-move","--request-id",self.rid,"--json","--confirm","7"*64])
        self.assertNotIn("--confirm",w.operator("status",self.rid))
        for bad in (("restore",self.rid,"7"*64),("stage","../else","7"*64),("stage",self.rid,"7"*64+" --backup-id x"),
                    ("claim",self.rid+"; x","7"*64),("status",self.rid,"7"*64)):
            with self.subTest(bad=bad),self.assertRaises(ValueError):w.operator(*bad)

    def test_console_actions_are_fixed_and_role_specific(self):
        self.assertEqual(w.guest("storage","storage-review","a"*32,self.v,self.disk).split(),
                         ["sudo","-n","python3","-IB","/mnt/gfctl-dr-input/native_guest.py","storage-review","a"*32,self.v,self.disk])
        for bad in (("a","reserve"),("b","cold-gate"),("storage","publish-grant"),("b","/usr/bin/bash"),("a","start")):
            with self.subTest(bad=bad),self.assertRaises(ValueError):w.guest(*bad,"a"*32,self.v,self.disk)

    def test_consumer_can_traverse_trust_dirs_even_with_private_umask(self):
        tree=ast.parse((Path(__file__).parent/"native_guest.py").read_bytes())
        node=next(x for x in tree.body if isinstance(x,ast.FunctionDef) and x.name=="fresh_public_trust")
        ns={"stat":stat,"require":self.assertTrue}
        exec(compile(ast.Module(body=[node],type_ignores=[]),"trusted-directory-unit","exec"),ns)
        class Dir:
            made=False
            permissions=None
            def mkdir(self,mode):
                if self.made:raise FileExistsError("independently existing trust path")
                self.made=True
                self.permissions=mode & ~0o077
            def chmod(self,mode):
                self.permissions=mode
            def lstat(self):
                return SimpleNamespace(st_mode=stat.S_IFDIR|self.permissions,st_uid=0)
        dst=Dir()
        ns["fresh_public_trust"](dst)
        self.assertEqual(dst.permissions,0o755)
        dst.permissions=0o700
        with self.assertRaises(FileExistsError):ns["fresh_public_trust"](dst)
        self.assertEqual(dst.permissions,0o700)

    def test_binary_frames_are_strict_and_bounded(self):
        self.assertEqual(w.decoded(w.encode(b"proof"),16),b"proof")
        for bad in ("A===",w.encode(b"x"*30),"file:///x",[],None):
            with self.subTest(bad=bad),self.assertRaises((ValueError,TypeError)):w.decoded(bad,16)


if __name__=="__main__":
    unittest.main()
