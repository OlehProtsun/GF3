"""Offline candidate image handoff tests; do not activate any real workflow."""
import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(HERE/"pipeline"))
from ci_profile import choose
from compare_plans import compare
from inspect_oci import INDEX, MANIFEST, inspect_archive
from render_qualification import BASE, render
from gfctl.adapters.oci_lab import Registry
from gfctl.adapters.release_lab import NEW_SHA
from gfctl.core.release import canonical, content_digest


class PipelineTests(unittest.TestCase):
    def tar_bytes(self,out,name,payload):
        ent=tarfile.TarInfo(name)
        ent.size=len(payload)
        out.addfile(ent,io.BytesIO(payload))

    def image(self,p,*,mutate=lambda blobs,root,config:None):
        directory=p/"registry"
        directory.mkdir()
        r=Registry(directory)
        subject=r.build(NEW_SHA)
        raw=r.get(subject)
        image=json.loads(raw)
        roots=[{"mediaType":MANIFEST,"digest":subject,"size":len(raw),"platform":{"os":"linux","architecture":"amd64"}}]
        data={f"blobs/sha256/{path.name}":path.read_bytes() for path in r.directory.iterdir()}
        mutate(data,roots,image)
        root=canonical({"schemaVersion":2,"mediaType":INDEX,"manifests":roots})
        output=p/"qualification.tar"
        with tarfile.open(output,"w") as out:
            self.tar_bytes(out,"oci-layout",b'{"imageLayoutVersion":"1.0.0"}')
            self.tar_bytes(out,"index.json",root)
            self.tar_bytes(out,"manifest.json",b'[{"RepoTags":["untrusted:tag"],"Layers":[]}]')
            for k,v in data.items():
                self.tar_bytes(out,k,v)
        return output,subject

    def test_exact_oci_archive_verifies_platform_and_uncompressed_rootfs(self):
        with tempfile.TemporaryDirectory() as d:
            p,subject=self.image(Path(d))
            result=inspect_archive(p,NEW_SHA)
            self.assertEqual(result["platform_digest"],subject)
            self.assertEqual(result["layers"],1)
            self.assertGreater(result["verified_unpacked_bytes"],0)
            with self.assertRaises(ValueError):
                inspect_archive(p,"0"*40)

    def test_wrong_blob_removed_layer_and_ambiguous_platform_rejected(self):
        def changed(data,roots,doc):
            key="blobs/sha256/"+doc["layers"][0]["digest"][7:]
            data[key]=bytes(len(data[key]))
        def absent(data,roots,doc):
            data.pop("blobs/sha256/"+doc["config"]["digest"][7:])
        def external(data,roots,doc):
            roots[0]["urls"]=["never-used"]
        def duplicate(data,roots,doc):
            roots.append(dict(roots[0]))
        def wrong_platform(data,roots,doc):
            roots[0]["platform"]["architecture"]="arm64"
        def wrong_diffid(data,roots,doc):
            cfg=json.loads(data["blobs/sha256/"+doc["config"]["digest"][7:]])
            cfg["rootfs"]["diff_ids"]=["sha256:"+"f"*64]
            c=canonical(cfg)
            d=content_digest(c)
            doc["config"]["digest"],doc["config"]["size"]=d,len(c)
            data["blobs/sha256/"+d[7:]]=c
            m=canonical(doc)
            ident=content_digest(m)
            data["blobs/sha256/"+ident[7:]]=m
            roots[0]["digest"],roots[0]["size"]=ident,len(m)
        for f in (changed,absent,external,duplicate,wrong_platform,wrong_diffid):
            with tempfile.TemporaryDirectory() as d,self.subTest(case=f.__name__):
                p,_=self.image(Path(d),mutate=f)
                with self.assertRaises(ValueError):
                    inspect_archive(p,NEW_SHA)

    def test_proposed_pipeline_preserves_docker_qualification_and_one_candidate_build(self):
        original=BASE.read_text(encoding="utf-8")
        proposal=render(original)
        self.assertEqual(proposal.count("uses: docker/build-push-action@"),1)
        self.assertIn("docker pull --platform=linux/amd64",proposal)
        self.assertTrue(proposal.index("gfctl_qualified_image") < proposal.index("--rehearse-images"))
        self.assertTrue(proposal.index("--rehearse-images") < proposal.index("Store protected CI handoff"))
        for step in ("Verify complete test coverage and current attempt","Rehearse production cutover and rollback",
                     "Test isolated HTTP and HTTPS ingress"):
            self.assertEqual(original.count(step),proposal.count(step))
        self.assertNotIn("packages: write",proposal)
        self.assertNotIn("push: true",proposal)
        self.assertIn("github.ref_protected",proposal)
        self.assertNotIn("gfctl-image-handoff",original)
        with self.assertRaises(ValueError):
            render(original.replace("load: true","load: false"))

    def test_external_diff_ambiguity_hotfix_and_extensions(self):
        for changes in (None, {}, [{"status":"R","path":"x"}], [{"status":"M","path":"../x"}]):
            self.assertEqual(choose("push","refs/heads/dev-test",changes)["profile"],"full")
        self.assertEqual(choose("push","refs/heads/dev-test",[{"status":"M","path":"FrontEnd/a.ts"}])["profile"],"dev-diff")
        self.assertEqual(choose("push","refs/heads/hotfix/one",[{"status":"M","path":"docs/a"}])["profile"],"full")
        nightly=choose("schedule","refs/heads/PROD2",None)
        self.assertIn("independent restore",nightly["additional_checks"])
        self.assertIn("EF catalog",nightly["additional_checks"])

    def test_shadow_planners_never_both_write(self):
        r=compare()
        self.assertIn("complete, append-only EF migration pairs",r["old"])
        self.assertEqual(r["new_risk"],"A")
        self.assertTrue(r["new_normal_path_eligible"])
        self.assertFalse(r["production_authorized"])
        self.assertEqual(r["observers_with_write_authority"],0)
