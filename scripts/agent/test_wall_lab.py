"""Negative controls for the hosted wall-clock experiment; no Docker/credentials."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import wall_lab as wall


class WallLabTest(unittest.TestCase):
    def setUp(self):
        self.stamp = ["a"*40, "1234", "1", "docker", "optimized"]
        self.env = dict(GITHUB_ACTIONS="true", GITHUB_REPOSITORY_ID="1086715477", GITHUB_REF=wall.REF,
          GITHUB_EVENT_NAME="workflow_dispatch", GF3_WALL_LAB="optimized", GITHUB_JOB="docker", GF3_FULL="true",
          GITHUB_SHA=self.stamp[0], GITHUB_RUN_ID="1234", GITHUB_RUN_ATTEMPT="1")

    def get(self, env):
        with mock.patch.object(sys,"platform","linux"), mock.patch.object(wall.subprocess,"check_output",return_value=self.stamp[0]+"\n"):
            return wall.identity(env, wall.SOURCE)

    def test_export_only_small_resolved_digests_not_full_build_provenance(self):
        image_uri = "pkg:docker/node@22-alpine?platform=linux%2Famd64"
        metadata = {"buildx.build.provenance":{"materials":[{"uri":image_uri,"digest":{"sha256":"a"*64}}],
                      "buildConfig":{"llbDefinition":["x"*229956]}}}
        projected = wall.materials_only(metadata["buildx.build.provenance"]["materials"])
        self.assertGreater(len(json.dumps(metadata)),131072)
        self.assertLess(len(json.dumps(projected)),1024)
        src = (wall.SOURCE / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        self.assertIn("toJSON(fromJSON(steps.candidate_build.outputs.metadata)['buildx.build.provenance'].materials)",src)
        self.assertNotIn("GF3_R4_CANDIDATE_METADATA:",src)
        for bad in ([], [{"uri":image_uri,"digest":{"sha256":"tag"}}], projected+projected):
            with self.subTest(bad=bad), self.assertRaises(ValueError):wall.materials_only(bad)

    def test_strict_scope(self):
        self.assertEqual(self.get(self.env), self.stamp)
        for k,v in (("GITHUB_REF","refs/heads/PROD2"), ("GITHUB_EVENT_NAME","push"),("GITHUB_JOB","other"),
                    ("GITHUB_REPOSITORY_ID","10"), ("GF3_WALL_LAB","off"), ("GF3_FULL","false"),
                    ("GITHUB_SHA","b"*40), ("GITHUB_RUN_ATTEMPT","01")):
            with self.subTest(field=k),self.assertRaises(ValueError): self.get(dict(self.env, **{k:v}))

    def test_fail_closed_on_stale_error_or_incomplete_producer(self):
        good={"identity":self.stamp,"returncode":0,"duration_ns":42}
        wall.validated(good,self.stamp)
        for changes in ({"identity":[*self.stamp[:2],"2",*self.stamp[3:]]},{"returncode":1},{"returncode":False},{"duration_ns":0}):
            with self.subTest(changes=changes),self.assertRaises(ValueError): wall.validated(dict(good, **changes),self.stamp)

    def test_control_and_optimized_cannot_cross(self):
        other = self.get(dict(self.env,GF3_WALL_LAB="control"))
        with self.assertRaises(ValueError):
            wall.validated({"identity":other,"returncode":0,"duration_ns":425},self.stamp)

    def test_reject_reusing_producer_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(FileExistsError): wall.start(Path(directory), self.stamp)
