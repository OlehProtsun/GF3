import copy
import hashlib
import io
import unittest
from contextlib import contextmanager
from pathlib import Path
import tempfile
from unittest.mock import patch
import audit

def good():
    jobs = {n: dict(id=i+1,name=n,conclusion="success",started_at="t0",completed_at="t1") for i,n in enumerate(audit.ASSETS)}
    jobs[audit.AUDIT] = {"conclusion":"failure","steps":[{"name":"Require all three real upstream gates","conclusion":"success"},
                                                           {"name":audit.INCIDENT,"conclusion":"failure"}]}
    return jobs,copy.deepcopy(jobs)

def asset():
    data = b"native producer bytes"
    digest = "sha256:"+hashlib.sha256(data).hexdigest()
    d = {"id":87001,"name":"producer","digest":digest,"expired":False,"size_in_bytes":len(data),
         "workflow_run":{"id":75,"repository_id":audit.REPO_ID,"head_repository_id":audit.REPO_ID,"head_sha":"abc","head_branch":audit.HEAD}}
    return d,(87001,digest),data

class Gate(unittest.TestCase):
    def test_exact_native_scope(self):
        a,b=good()
        # GitHub mirror IDs aren't fresh work; the original IDs are used for logs.
        for n in audit.ASSETS: b[n]["id"]+=50000
        audit.checkjobs(a,b)
        self.assertEqual(len(audit.ASSETS),22)
        self.assertEqual(len(audit.SHARDS),12)
    def test_failures_block_even_if_job_was_green(self):
        for role in ("Backend tests","Critical browser smoke","Browser regression (chromium-2)","Playwright smoke","Docker image"):
            for side in (0,1):
                with self.subTest(role=role,side=side):
                    j=good();j[side][role]["conclusion"]="failure"
                    with self.assertRaises(ValueError):audit.checkjobs(*j)
    def test_mixed_execution(self):
        a,b=good();b["Docker image"]["completed_at"]="later"
        with self.assertRaises(ValueError):audit.checkjobs(a,b)
    def test_missing_extra_duplicate(self):
        a,b=good();b.pop("Host Guard tests")
        with self.assertRaises(ValueError):audit.checkjobs(a,b)
        a,b=good();b["Other job"]=b["Docker image"]
        with self.assertRaises(ValueError):audit.checkjobs(a,b)
        with self.assertRaises(ValueError):audit.index([{"name":"x"},{"name":"x"}],"name")
    def test_unclassified_failures_and_lost_write_never_replay(self):
        for name in ("Lost POST acknowledgement","Incomplete artifact","Actual business assertion","Infrastructure timeout"):
            a,b=good();a[audit.AUDIT]["steps"][1]["name"]=name
            with self.assertRaises(ValueError):audit.checkjobs(a,b)
    def test_artifact_origin(self):
        a,r,_=asset();audit.artifact(a,r,75,"abc")
        for field in ("id","repository_id","head_repository_id","head_sha","head_branch"):
            bad=copy.deepcopy(a);bad["workflow_run"][field]="other"
            with self.assertRaises(ValueError):audit.artifact(bad,r,75,"abc")
        for field,value in (("id",1),("digest","sha256:"+"0"*64),("size_in_bytes",0),("expired",True)):
            bad=dict(a);bad[field]=value
            with self.assertRaises(ValueError):audit.artifact(bad,r,75,"abc")
    def test_tampered_bytes(self):
        a,_,data=asset()
        for content,ok in ((data,True),(data[:-1],False),(b"x"*len(data),False)):
            with tempfile.TemporaryDirectory() as d,patch.object(audit,"stream",return_value=io.BytesIO(content)):
                if ok:
                    self.assertEqual(audit.archive(a,Path(d)).read_bytes(),data)
                else:
                    with self.assertRaises(ValueError):audit.archive(a,Path(d))
    def test_deny_other_event_head_ref_or_repository(self):
        p={"number":99,"base":{"sha":"base","ref":audit.BASE,"repo":{"id":audit.REPO_ID}},
           "head":{"sha":"head","ref":audit.HEAD,"repo":{"id":audit.REPO_ID}}}
        d={"id":123,"event":"pull_request","repository":{"full_name":audit.REPO},"head_repository":{"full_name":audit.REPO},
           "path":".github/workflows/gf3-ci-matrix-lab.yml","head_branch":audit.HEAD,"head_sha":"head","pull_requests":[p]}
        self.assertEqual(audit.runmeta(d,123,"head",99),"base")
        for field,val in (("id",124),("event","push"),("event","pull_request_target"),("head_sha","other"),("head_branch","PROD2"),
                          ("head_repository",{"full_name":"another/repository"}),("pull_requests",[]),("path","untrusted.yml")):
            with self.assertRaises(ValueError):audit.runmeta({**d,field:val},123,"head",99)
if __name__=="__main__":
    unittest.main()
