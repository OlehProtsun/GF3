"""Entry point validation only; mocked physical boundaries do not qualify any actual Docker result."""
import contextlib, os, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import prepare_images as subject
import importlib.util
from types import ModuleType
if importlib.util.find_spec("fcntl") is None:sys.modules["fcntl"]=ModuleType("fcntl")
import daily_native as daily

class StopBeforeOci(Exception):
    pass

class NativeEntry(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # The checked-out application is read-only. Derive the *real* raw diff, never a self-approved digest.
        tree=Path(os.environ["GFCTL_FIRST_TEST_APP"]).resolve();target=subject.git(tree,"rev-parse","HEAD")
        cls.raw=subject.git(tree,*subject.roster_args(target))
        if subject.checked_roster(cls.raw)["paths"] != 13:raise ValueError("actual thirteen-path projection missing")

    def test_extra_or_missing_product_path_refused(self):
        parts=self.raw.split("\0"); extra=":000000 100644 "+"0"*40+" "+"8"*40+" A\0not-approved.txt\0"
        for raw in (self.raw+extra,"\0".join(parts[2:])):
            with self.assertRaisesRegex(ValueError,"exactly thirteen"):subject.checked_roster(raw)

    def test_wrong_ci_or_other_blob_refused(self):
        changed=self.raw.replace(subject.HERO_ROW,subject.HERO_ROW.replace("3a66ed9","1a66ed9"),1)
        with self.assertRaisesRegex(ValueError,"historical CI-only"):subject.checked_roster(changed)
        other=self.raw.replace("1714c115cb6d6b448ed5ff050a5bc9362e18e913","2"*40,1)
        with self.assertRaisesRegex(ValueError,"path, mode or Git blob"):subject.checked_roster(other)

    def exercise(self, *, changed_checkout=False, bad_sha=False):
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            root=Path(tmp).resolve()
            app,tool,old,out,fx=[root/x for x in ("application","tool","legacy","output","synthetic.zip")]
            fx.write_bytes(b"fixture read boundary")
            target="a"*40 if not bad_sha else "not-a-full-revision"; toolsha="b"*40
            pins={old:subject.BASE,app:target,tool:toolsha}; heads=[];clean=[]
            def checked_git(path,*args):
                if args==("rev-parse","HEAD"):
                    heads.append(path)
                    return ("f"*40 if changed_checkout and path==tool else pins[path])
                if args==("status","--porcelain"):clean.append(path);return ""
                if path==app and args==subject.roster_args(target):return self.raw
                if path==app and args==("merge-base",subject.BASE,target):return subject.BASE
                if path==app and args[0]=="rev-parse" and args[1].endswith(":DataAccessLayer/Migrations"):return subject.MIGRATIONS
                if path in (app,tool) and args[0]=="rev-parse" and args[1].endswith(":GF3.WebApi/Infrastructure/GfctlEfCatalog.cs"):return "c"*40
                self.fail(f"unexpected Git request {path.name} {args}")
            def stub(f,**kw):return stack.enter_context(patch.object(subject,f,**kw))
            host=stub("check_host");stub("git",side_effect=checked_git)
            fixture=stub("fixture");child=stub("make_child",return_value="d"*40)
            next2=stack.enter_context(patch.object(daily,"make_second",return_value="e"*40))
            exact=stack.enter_context(patch.object(daily,"exact_ordinary"))
            deliver=stack.enter_context(patch.object(daily,"stage_publisher_subject"))
            image=stub("image",side_effect=StopBeforeOci)
            argv=["prepare_images.py","--product",str(app),"--tool",str(tool),"--old",str(old),"--out",str(out),
                  "--fixture",str(fx),"--target",target,"--tool-sha",toolsha]
            stack.enter_context(patch.object(sys,"argv",argv))
            if bad_sha or changed_checkout:
                with self.assertRaisesRegex(ValueError,"wrong/dirty fixed checkout"):subject.main()
                fixture.assert_not_called();child.assert_not_called();next2.assert_not_called();exact.assert_not_called();deliver.assert_not_called();image.assert_not_called()
            else:
                with self.assertRaises(StopBeforeOci):subject.main()
                self.assertEqual(heads,[old,app,tool]);self.assertEqual(clean,[old,app,tool])
                fixture.assert_called_once_with(fx.read_bytes(),out)
                child.assert_called_once_with(app,out/"child-src")
                next2.assert_called_once_with(app,"d"*40,out/"child2-src")
                exact.assert_called_once_with(out/"child-src",target,"d"*40,"next")
                deliver.assert_not_called();image.assert_called_once_with("v1",old,subject.BASE,out)
            host.assert_called_once_with()

    def test_exact_arguments_reach_physical_build_boundary(self):self.exercise()
    def test_changed_tool_stops_before_oci(self):self.exercise(changed_checkout=True)
    def test_short_source_stops_before_oci(self):self.exercise(bad_sha=True)

if __name__=="__main__":unittest.main()
