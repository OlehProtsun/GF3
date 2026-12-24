"""Entry point validation only; mocked physical boundaries do not qualify any actual Docker result."""
import contextlib, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import prepare_images as subject

class StopBeforeOci(Exception):
    pass

class NativeEntry(unittest.TestCase):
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
                if path==app and args==("merge-base",subject.BASE,target):return subject.BASE
                if path==app and args[0]=="rev-parse" and args[1].endswith(":DataAccessLayer/Migrations"):return subject.MIGRATIONS
                if path in (app,tool) and args[0]=="rev-parse" and args[1].endswith(":GF3.WebApi/Infrastructure/GfctlEfCatalog.cs"):return "c"*40
                self.fail(f"unexpected Git request {path.name} {args}")
            def stub(f,**kw):return stack.enter_context(patch.object(subject,f,**kw))
            host=stub("check_host");stub("git",side_effect=checked_git)
            fixture=stub("fixture");child=stub("make_child",return_value="d"*40)
            image=stub("image",side_effect=StopBeforeOci)
            argv=["prepare_images.py","--product",str(app),"--tool",str(tool),"--old",str(old),"--out",str(out),
                  "--fixture",str(fx),"--target",target,"--tool-sha",toolsha]
            stack.enter_context(patch.object(sys,"argv",argv))
            if bad_sha or changed_checkout:
                with self.assertRaisesRegex(ValueError,"wrong/dirty fixed checkout"):subject.main()
                fixture.assert_not_called();child.assert_not_called();image.assert_not_called()
            else:
                with self.assertRaises(StopBeforeOci):subject.main()
                self.assertEqual(heads,[old,app,tool]);self.assertEqual(clean,[old,app,tool])
                fixture.assert_called_once_with(fx.read_bytes(),out)
                child.assert_called_once_with(app,out/"child-src");image.assert_called_once_with("v1",old,subject.BASE,out)
            host.assert_called_once_with()

    def test_exact_arguments_reach_physical_build_boundary(self):self.exercise()
    def test_changed_tool_stops_before_oci(self):self.exercise(changed_checkout=True)
    def test_short_source_stops_before_oci(self):self.exercise(bad_sha=True)

if __name__=="__main__":unittest.main()
