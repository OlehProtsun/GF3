"""Final integration archive contract: isolated test fixtures, no project Git writes or network."""
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

PKG=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(PKG/"pipeline"))
import final_review as pack
import review_integrity as v


class IntegrationArchive(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(prefix="gfctl-pack-unit-")
        self.addCleanup(tmp.cleanup)
        self.tmp=Path(tmp.name)
        self.zip=self.tmp/"synthetic.zip"

    def test_sizes_and_hashes_match_and_existing_zip_not_overwritten(self):
        data={"README.md":b"synthetic"}
        pack.zip_to(self.zip,data)
        old=self.zip.read_bytes()
        manifest=v.obj(v.read_zip(self.zip)["MANIFEST.json"])
        self.assertEqual(manifest,{"README.md":{"bytes":9,"sha256":v.sha(b"synthetic")}})
        with self.assertRaises(FileExistsError):
            pack.zip_to(self.zip,{"README.md":b"changed"})
        self.assertEqual(self.zip.read_bytes(),old)
        self.assertEqual(pack.destination(self.tmp,"1"*40).name,pack.FINAL_NAME)
        (self.tmp/pack.FINAL_NAME).touch()
        alt=pack.destination(self.tmp,"1"*40)
        self.assertIn("1"*12,alt.name)
        alt.touch()
        with self.assertRaisesRegex(ValueError,"refusing overwrite"):
            pack.destination(self.tmp,"1"*40)

    def test_unmanifested_entry_or_wrong_size_rejected(self):
        import warnings
        for seq, manifest in enumerate(({}, {"README.md":{"sha256":v.sha(b"x"),"bytes":20}})):
            p=self.tmp/f"manifest{seq}.zip"
            with zipfile.ZipFile(p,"w") as z:
                z.writestr("README.md",b"x")
                z.writestr("MANIFEST.json",v.json_bytes(manifest))
            with self.assertRaisesRegex(ValueError,"mismatch"):
                v.read_zip(p)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore",UserWarning)
            with zipfile.ZipFile(self.zip,"w") as z:
                z.writestr("README.md",b"x")
                z.writestr("README.md",b"y")
        with self.assertRaisesRegex(ValueError,"alias"):
            v.read_zip(self.zip)

    def test_alias_or_link_is_never_extracted(self):
        with zipfile.ZipFile(self.zip,"w") as z:
            item=zipfile.ZipInfo("README.md")
            item.create_system=3
            item.external_attr=(stat.S_IFLNK|0o777)<<16
            z.writestr(item,"no-path-is-followed")
        with self.assertRaisesRegex(ValueError,"link"):
            v.read_zip(self.zip)
        for n in ("A/../B","C:abc","ab\\cd","a/b.","a/COM1.py","abc/.env.demo","a//b","a/nul","a/sshkey. "):
            with self.subTest(n=n), self.assertRaises(ValueError):
                v.clean_path(n)
        p=self.tmp/"case.zip"
        with zipfile.ZipFile(p,"w") as z:
            for n in ("source/tools/gfctl/a.py","source/tools/gfctl/A.py"):
                z.writestr(n,b"x")
        with self.assertRaisesRegex(ValueError,"collision"):
            v.read_zip(p)

    def test_scope_and_redaction(self):
        self.assertTrue(v.allowed_replay("deploy/security/gf3_maintenance.py"))
        self.assertTrue(v.allowed_replay(".github/workflows/ci.yml"))
        self.assertFalse(v.allowed_source("deploy/security/gf3_maintenance.py"))
        self.assertFalse(v.allowed_replay("deploy/security/other.py"))
        for n in ("source/tools/gfctl/results.zip","replay/deploy/security/store.db","replay/FrontEnd/user.txt",
                  "custody/session.log"):
            with self.subTest(n=n), self.assertRaisesRegex(ValueError,"unapproved"):
                v.classify(n)
        with self.assertRaisesRegex(ValueError,"sensitive"):
            v.content_ok("README.md", b"-----BEGIN "+b"OPENSSH PRIVATE "+b"KEY-----")

    def test_css_html_links_are_offline_and_docs_are_resolved(self):
        files={"gallery/index.html":b'<a href="x.txt">one</a>',"gallery/x.txt":b"x",
               "source/a.md":b"[local](b.md) and [docs](https://example.invalid/docs)","source/b.md":b"ok"}
        v.check_links(files)
        for html in (b'<img src="m.txt">',b'<style>h1{background:url(https://example.invalid/a)}</style>',
                     b'<base href="https://example.invalid/">',b'<script>example()</script>',
                     b'<p onclick="example()">s</p>', b'<iframe src="x.txt"></iframe>'):
            with self.subTest(html=html), self.assertRaises(ValueError):
                v.check_links({**files,"gallery/index.html":html})
        with self.assertRaisesRegex(ValueError,"unresolved"):
            v.check_links({**files,"source/a.md":b"[d](../missing.md)"})

    def test_matrix_requires_all_ids_command_context_and_honest_nonpasses(self):
        row={"status":"BLOCKED","detail":"no disposable VM","evidence":[]}
        mp={group:{f"{prefix}{i:02}":dict(row) for i in range(1,n+1)}
            for group,prefix,n in (("packages","",10),("findings","F",10),("requirements","R",9),
                                   ("tests","T",15),("demos","D",5))}
        mp["commands"]={"status":{**row,"mode":"read-only","source":"fixture","executor":"none","observation":"not run"}}
        dest="source/"+v.FINAL_DOC+"matrix.json"
        number=b"GROUPS={'app':'start'}\nSINGLES={'status'}"
        mp["commands"]["app start"]=dict(mp["commands"]["status"])
        self.assertEqual(set(v.matrix_skeleton(number)["commands"]),{"app start","status"})
        def val():v.validate_matrix({dest:v.json_bytes(mp),"replay/tools/gfctl/gfctl/cli/__init__.py":number})
        val()
        del mp["commands"]["app start"]
        with self.assertRaisesRegex(ValueError,"operator command mismatch"):val()
        mp["commands"]["app start"]=dict(mp["commands"]["status"])
        mp["demos"]["D01"]["status"]="PASS"
        with self.assertRaisesRegex(ValueError,"without evidence"):val()
        mp["demos"]["D01"]["evidence"]=[v.FINAL_DOC+"absent.json"]
        with self.assertRaisesRegex(ValueError,"missing local"):val()
        mp["demos"]["D01"]=dict(row)
        del mp["tests"]["T15"]
        with self.assertRaisesRegex(ValueError,"incomplete"):val()

    def test_svg_text_revision_and_record_dimensions(self):
        tested="1"*40
        files={"gallery/revision.json":v.json_bytes({"revision":tested,"state":"verified clean checkout","worktree_dirty":False})}
        items=[]
        for w,h,n in ((120,36,32),(80,24,3)):
            for i in range(n):
                base=f"{w}x{h}-case-{i}"
                svg,txt=b"<svg/>",b"GF DEMO"
                files["gallery/"+base+".svg"]=svg
                files["gallery/"+base+".txt"]=txt
                items.append({"file":base+".svg","sha256":v.sha(svg),"text_sha256":v.sha(txt),
                              "size":[w,h],"revision":tested})
        files["gallery/index.json"]=v.json_bytes(items)
        self.assertEqual(len(v.render_specs(files,tested)),70)
        items[0]["size"]=[80,24]
        files["gallery/index.json"]=v.json_bytes(items)
        with self.assertRaisesRegex(ValueError,"size"):v.render_specs(files,tested)

    def test_both_patches_reconstruct_modified_added_and_deleted_git_index(self):
        n1,n2,n3=("tools/gfctl/"+x+".py" for x in ("keep","added","removed"))
        old,now,new,lost=b"first\n",b"next\n",b"placed\n",b"removed\n"
        def spec(data):return ["100644",v.blob_id(data)]
        rows=[{"path":n1,"before":spec(old),"after":spec(now)},{"path":n2,"before":None,"after":spec(new)},
              {"path":n3,"before":spec(lost),"after":None}]
        zeros="0"*40
        full=(f"diff --git a/{n1} b/{n1}\nindex {v.blob_id(old)}..{v.blob_id(now)} 100644\n--- a/{n1}\n+++ b/{n1}\n"
              f"@@ -1 +1 @@\n-first\n+next\n"
              f"diff --git a/{n2} b/{n2}\nnew file mode 100644\nindex {zeros}..{v.blob_id(new)}\n--- /dev/null\n+++ b/{n2}\n"
              f"@@ -0,0 +1 @@\n+placed\n"
              f"diff --git a/{n3} b/{n3}\ndeleted file mode 100644\nindex {v.blob_id(lost)}..{zeros}\n--- a/{n3}\n+++ /dev/null\n"
              f"@@ -1 +0,0 @@\n-removed\n").encode()
        revision={"base":v.BASE,"previous":v.PREVIOUS,"initial":v.PREVIOUS,"tested":"a"*40,"final":"b"*40,
                  "tested_tree":"c"*40,"final_tree":"d"*40, "branch":"gfctl-v2","clean":True,
                  "previous_zip_sha256":v.OLD_ZIP_SHA,"changes":{"full":rows,"previous":rows,"tested":[]}}
        files={"source/"+n1:now,"source/"+n2:new,"changes.patch":full,"since-previous-review.patch":full,
               "tested-to-final.patch":b"","custody/revisions.json":v.json_bytes(revision)}
        okay=self.tmp/"ok";okay.mkdir()
        self.assertEqual(v.check_patches(files,okay)["final"],"b"*40)
        bad=self.tmp/"bad";bad.mkdir()
        with self.assertRaises(ValueError):
            v.check_patches({**files,"changes.patch":full.replace(b"-removed\n",b"-altered\n")},bad)
        with self.assertRaisesRegex(ValueError,"final Git snapshot"):
            v.check_patches({**files,"source/"+n2:b"injected"},bad)

    def test_runner_uses_only_unpacked_tree_even_with_ambient_pythonpath(self):
        probe=b"""import os, unittest
from pathlib import Path
import gfctl
class Probe(unittest.TestCase):
    def test_tree(self):
        assert Path(gfctl.__file__).resolve().is_relative_to(Path.cwd())
        assert not os.environ.get('PYTHONPATH')
        assert (Path.cwd() / '.github/workflows/ci.yml').is_file()
"""
        files={"replay/"+v.REPLAY_SCRIPT:(PKG/"pipeline/replay_python.py").read_bytes(),
               "replay/.github/workflows/ci.yml":b"fixture","replay/deploy/security/gf3_maintenance.py":b"# fixture",
               "replay/tools/gfctl/gfctl/__init__.py":b'"""Synthetic package."""',
               "replay/tools/gfctl/tests/test_probe.py":probe,"custody/replay-inventory.json":b"{}"}
        pack.zip_to(self.zip,files)
        with patch.dict(os.environ,{"PYTHONPATH":str(self.tmp/"not-a-checkout")}):
            result=pack.replay_from_zip(self.zip,Path(sys.executable),self.tmp)
        self.assertEqual((result["status"],result["tests"],result["errors"]),("PASS",1,[]))
        self.assertTrue(result["gfctl_imports_within_staged_package"])
        self.assertEqual(result["replay_inventory_sha256"],v.sha(b"{}"))


if __name__=="__main__":
    unittest.main()
