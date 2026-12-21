import copy
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

import archived_case as a
from replay_case import Case, fingerprint


class ArchivedCaseTests(unittest.TestCase):
    def setUp(self):
        self.key=json.dumps(["webkit-laptop","e2e/example.spec.ts","sample"],separators=(",",":"))
        self.ref=Case("a"*40,"99","1","pull_request","webkit-laptop-2","webkit-laptop","true",fingerprint(self.key))
        repo={"id":a.REPO_ID,"full_name":a.REPO}
        self.run={"id":99,"repository":repo,"head_repository":repo,"event":"pull_request","path":".github/workflows/ci.yml",
                  "head_sha":"b"*40,"run_attempt":1}
        self.commit={"sha":self.ref.sha,"parents":[{"sha":"c"*40},{"sha":"b"*40}]}
        self.jobs=[{"id":i,"name":n,"run_attempt":1,"run_id":99,"conclusion":res} for i,n,res in [
            (20,"Browser regression (webkit-laptop-2)","failure"),(21,"Browser frontend build and inventory","success"),
            (22,"Browser API publish","success")]]
        self.art={"id":31,"workflow_run":{"id":99,"repository_id":a.REPO_ID,"head_repository_id":a.REPO_ID},
                  "name":"browser-api-1","size_in_bytes":123,"expired":False,"digest":"sha256:"+"d"*64}

    def test_native_upload_binds_exact_job_archive_id_and_digest(self):
        lines=("2026-01-01T00:00:00Z SHA256 digest of uploaded artifact zip is "+"d"*64+"\n"
               "2026-01-01T00:00:01Z Artifact browser-api-1.zip successfully finalized. Artifact ID 31")
        a.upload_match(lines,self.art)
        for bad in (lines.replace("ID 31","ID 32"),lines.replace("d"*64,"a"*64),lines+"\n"+lines,
                    lines.splitlines()[-1],lines.replace("browser-api-1","browser-api-2")):
            with self.assertRaises(ValueError): a.upload_match(bad,self.art)

    def test_exact_merge_and_original_failed_job_plus_both_producers(self):
        self.assertEqual(a.source_contract(self.ref,self.run,self.commit,self.jobs),{"failure":20,"frontend":21,"api":22})

    def test_expanded_diagnostic_is_bound_to_real_dispatched_branch_job_and_build(self):
        ref = replace(self.ref, event="workflow_dispatch", scope="webkit-laptop-5")
        job = dict(self.jobs[0],name="Browser regression (webkit-laptop-5)")
        run = dict(self.run,event="workflow_dispatch",head_branch=a.LAB_BRANCH,head_sha=ref.sha)
        self.assertEqual(a.source_contract(ref,run,self.commit,[job,*self.jobs[1:]])["failure"],20)
        for changes in ({"head_branch":"PROD2"}, {"head_branch":"codex/another-branch"}):
            with self.assertRaisesRegex(ValueError,"wall-clock experiment branch"):
                a.source_contract(ref,dict(run,**changes),self.commit,[job,*self.jobs[1:]])
        with self.assertRaisesRegex(ValueError,"Missing exact-attempt job"):
            a.source_contract(ref,run,self.commit,self.jobs)
        with self.assertRaises(ValueError):replace(ref,event="push").token()

    def test_changed_provenance_does_not_run(self):
        for field,value in (("id",101),("event","push"),("run_attempt",2),("path",".github/workflows/other.yml"),
                             ("head_sha","d"*40),("head_repository",{"id":1,"full_name":"another/repo"})):
            with self.subTest(field=field), self.assertRaises(ValueError):
                a.source_contract(self.ref,{**self.run,field:value},self.commit,self.jobs)

    def test_reused_job_wrong_attempt_skipped_or_wrong_conclusion_is_not_proof(self):
        for i,k,v in ((0,"conclusion","success"),(1,"run_attempt",2),(2,"conclusion","skipped"),(2,"run_id",29)):
            jobs=copy.deepcopy(self.jobs);jobs[i][k]=v
            with self.subTest(i=i,k=k),self.assertRaises(ValueError):
                a.source_contract(self.ref,self.run,self.commit,jobs)
        with self.assertRaises(ValueError):
            a.source_contract(self.ref,self.run,self.commit,self.jobs+self.jobs[:1])

    def test_shard_cannot_select_smoke_flavor(self):
        with self.assertRaises(ValueError): a.source_contract(replace(self.ref,full="false"),self.run,self.commit,self.jobs)

    def test_immutable_artifact_rejects_missing_expired_or_ambiguous(self):
        self.assertEqual(a.artifact_contract([self.art],self.ref,"browser-api-1")["id"],31)
        for arts in ([],[self.art,self.art],[{**self.art,"digest":None}],[{**self.art,"size_in_bytes":0}],
                     [{**self.art,"expired":True}],[{**self.art,"workflow_run":{**self.art["workflow_run"],"id":55}}]):
            with self.subTest(arts=arts),self.assertRaises((ValueError,TypeError)):
                a.artifact_contract(arts,self.ref,"browser-api-1")

    def test_original_failure_and_unique_selection_comes_from_archived_report(self):
        row={"projectName":"webkit-laptop","status":"unexpected","expectedStatus":"passed",
             "results":[{"status":"failed","duration":88,"attachments":[]}]}
        report={"suites":[{"specs":[{"title":"sample","file":"example.spec.ts","tests":[row]}]}],"errors":[]}
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"e.zip"
            def write(status):
                row["results"][0]["status"]=status
                with ZipFile(p,"w") as z:
                    z.writestr("identity.json",json.dumps({"identity":[self.ref.sha,self.ref.run,self.ref.attempt],"shard":self.ref.scope}))
                    z.writestr("results.json",json.dumps(report))
            write("failed");key,proof=a.origin_key(self.ref,p,a.file_sha(p))
            self.assertEqual(key,self.key);self.assertEqual(proof["firstFailure"],"failed")
            with self.assertRaises(ValueError): a.origin_key(self.ref,p,"0"*64)
            write("passed")
            with self.assertRaises(ValueError): a.origin_key(self.ref,p,a.file_sha(p))

    def test_fresh_unpack_preserves_both_build_stamps_and_refuses_mixed_build(self):
        with tempfile.TemporaryDirectory() as t:
            base=Path(t);stamp=f"{self.ref.sha}-{self.ref.run}-{self.ref.attempt}"
            def add(i,name,body):
                p=base/f"{i}.zip"
                with ZipFile(p,"w") as z: z.writestr(name,body)
                return {"id":i,"digest":"sha256:"+a.file_sha(p),"size_in_bytes":p.stat().st_size}
            frontend=add(1,"version.json",json.dumps({"buildId":stamp}))
            backend=add(2,"ci-build-id",stamp+"\n")
            self.assertEqual(a.bind_inputs(self.ref,{"frontend":frontend,"api":backend},base,base/"one"),stamp)
            p=base/"one/GF3.Tests/TestResults/e2e-web/wwwroot/version.json"
            self.assertEqual(json.loads(p.read_bytes())["buildId"],stamp)
            wrong=add(3,"ci-build-id","a different attempt")
            with self.assertRaisesRegex(ValueError,"API build identity"):
                a.bind_inputs(self.ref,{"frontend":frontend,"api":wrong},base,base/"two")
            with self.assertRaisesRegex(ValueError,"new unpopulated"):
                a.bind_inputs(self.ref,{"frontend":frontend,"api":backend},base,base/"one")


if __name__=="__main__":
    unittest.main()
