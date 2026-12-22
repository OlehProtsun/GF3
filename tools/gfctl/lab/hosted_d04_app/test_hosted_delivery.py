"""Dormant-by-default public LAB authorization. No artifact or network I/O."""
from contextlib import redirect_stdout
from copy import deepcopy
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import hosted_delivery as h

HEAD = "a"*40
PARENT = "b"*40
NONCE = "c"*32
T0 = "2026-12-22T11:20:55Z"
T1 = "2026-12-22T12:10:55Z"
NOW = datetime(2026,12,22,11,45,tzinfo=timezone.utc)
ENROLLMENT = b'{"public":"test only"}'
PEM = b"test only; not a certificate"
CHANGES = [("A",h.LOCATION+n) for n in h.FILENAMES]
WORKSPACE = Path.cwd()


def intent():
    return {"format":h.ARM,"public_synthetic_approval":h.APPROVAL,"product_sha":h.TOOL,"parent_sha":PARENT,
            "nonce":NONCE,"approved_utc":T0,"expires_utc":T1,"recipient_json_sha256":h.sha(ENROLLMENT),
            "recipient_pem_sha256":h.sha(PEM),"b_custody_receipt_sha256":"d"*64}


def matchbytes(p):
    return json.dumps(p,sort_keys=True).encode()


def env():
    return {"GITHUB_ACTIONS":"true","RUNNER_ENVIRONMENT":"github-hosted","GITHUB_REPOSITORY":h.REPO,
            "GITHUB_REF":h.BRANCH,"GITHUB_WORKFLOW_REF":h.REPO+"/"+h.WORKFLOW+"@"+h.BRANCH,
            "GITHUB_EVENT_NAME":"push","GITHUB_RUN_ATTEMPT":"1","GITHUB_RUN_ID":"557700",
            "GITHUB_SHA":HEAD,"GITHUB_ACTOR":"OlehProtsun","GITHUB_TRIGGERING_ACTOR":"OlehProtsun","GITHUB_ACTOR_ID":"123"}


def event():
    who={"login":"OlehProtsun","id":123}
    return {"repository":{"id":h.REPO_ID,"private":False,"owner":who},"sender":dict(who),"ref":h.BRANCH,
            "created":False,"deleted":False,"forced":False,"before":PARENT,"after":HEAD,
            "head_commit":{"id":HEAD},"commits":[{"id":HEAD}]}


def put(repo,rel,data):
    p=repo/rel
    p.parent.mkdir(parents=True,exist_ok=True)
    p.write_bytes(data)


def commit(repo,subject):
    h.git(repo,"add","-A")
    h.git(repo,"-c","user.name=D04 sandbox","-c","user.email=d04@example.invalid",
          "-c","commit.gpgsign=false","-c","core.hooksPath=/dev/null","commit","-qm",subject)
    return h.git(repo,"rev-parse","HEAD").decode().strip()


def checkout_evidence(head,parent):
    e={**{k:h.os.environ[k] for k in ("PATH","SYSTEMROOT") if k in h.os.environ},**env()}
    e["GITHUB_SHA"]=head
    v=event()
    v.update(before=parent,after=head,head_commit={"id":head},commits=[{"id":head}])
    return e,v


class RealGitDirection(unittest.TestCase):
    def test_shallow_checkout_accepts_additions_not_descendant_or_modified_intent(self):
        with tempfile.TemporaryDirectory() as td:
            repo=Path(td)/"source"
            repo.mkdir()
            h.git(repo,"init","-q")
            put(repo,"kept.txt",b"initial\n")
            put(repo,"retired.txt",b"initial\n")
            parent=commit(repo,"Synthetic fixture base")
            doc={**intent(),"parent_sha":parent}
            for name,data in zip(h.FILENAMES,(matchbytes(doc),ENROLLMENT,PEM)):
                put(repo,h.LOCATION+name,data)
            head=commit(repo,h.TITLE+NONCE)
            shallow=Path(td)/"lane"
            h.git(Path(td),"-c","protocol.file.allow=always","clone","-q","--depth=2",
                  repo.as_uri(),str(shallow))
            self.assertEqual(h.git(shallow,"rev-parse","--is-shallow-repository").strip(),b"true")
            self.assertEqual(h.git(shallow,"rev-list","--count","HEAD").strip(),b"2")
            actual_head,actual_parent,changes=h.fresh_intent(shallow)
            self.assertEqual((actual_head,actual_parent),(head,parent))
            self.assertCountEqual(changes,CHANGES)
            e,v=checkout_evidence(head,parent)
            subject=h.git(shallow,"show","-s","--format=%s","HEAD").decode().strip()
            verified=h.audit_intent((shallow/(h.LOCATION+"intent.json")).read_bytes(),ENROLLMENT,PEM,NOW)
            h.audit_event(e,v,verified,actual_head,actual_parent,subject,changes)
            put(repo,"kept.txt",b"modified\n")
            put(repo,"added.txt",b"new\n")
            put(repo,h.LOCATION+"intent.json",matchbytes(doc)+b"\n")
            (repo/"retired.txt").unlink()
            descendant=commit(repo,h.TITLE+NONCE)
            self.assertCountEqual(h.head_diff(repo)[2],[("A","added.txt"),("M","kept.txt"),
              ("D","retired.txt"),("M",h.LOCATION+"intent.json")])
            self.assertIsNone(h.fresh_intent(repo))
            e,v=checkout_evidence(descendant,head)
            with self.assertRaises(ValueError):
                h.audit_event(e,v,verified,descendant,head,subject,h.head_diff(repo)[2])

    def test_actual_landing_and_follow_on_inventories_are_preflight_only(self):
        with tempfile.TemporaryDirectory() as td:
            repo=Path(td)
            h.git(repo,"init","-q")
            for status,rel in h.LANDING_FILES:
                if status=="M":
                    put(repo,rel,b"prior\n")
            parent=commit(repo,"Synthetic fixture base")
            for _,rel in h.LANDING_FILES:
                put(repo,rel,b"landing\n")
            landed=commit(repo,h.LANDING_TITLE)
            e,v=checkout_evidence(landed,parent)
            with patch.object(h,"push_event",return_value=v),patch.dict(h.os.environ,e,clear=True):
                self.assertTrue(h.code_landing(repo))
            self.assertIsNone(h.fresh_intent(repo))
            for _,rel in h.CORRECTION_FILES:
                put(repo,rel,b"corrected\n")
            fixed=commit(repo,h.CORRECTION_TITLE)
            e,v=checkout_evidence(fixed,landed)
            with patch.object(h,"push_event",return_value=v),patch.dict(h.os.environ,e,clear=True):
                self.assertFalse(h.code_landing(repo))  # synthetic parent is not the fixed hosted parent
                with patch.object(h,"CORRECTION_PARENT",landed):
                    self.assertTrue(h.code_landing(repo))
            self.assertIsNone(h.fresh_intent(repo))
            for _,rel in h.CORRECTION_FILES:
                put(repo,rel,b"different\n")
            put(repo,"unrelated.txt",b"not a code-only follow-on\n")
            extra=commit(repo,h.CORRECTION_TITLE)
            e,v=checkout_evidence(extra,fixed)
            with patch.object(h,"push_event",return_value=v),patch.dict(h.os.environ,e,clear=True), \
                 patch.object(h,"CORRECTION_PARENT",fixed):
                self.assertFalse(h.code_landing(repo))


class ApprovalSafety(unittest.TestCase):
    def accept_event(self,e=None,v=None,subject=None,changed=None):
        h.audit_event(env() if e is None else e,event() if v is None else v,intent(),HEAD,PARENT,
                      h.TITLE+NONCE if subject is None else subject,CHANGES if changed is None else changed)

    def test_exact_fresh_single_owner_first_attempt(self):
        self.assertEqual(h.audit_intent(matchbytes(intent()),ENROLLMENT,PEM,NOW),intent())
        self.accept_event()

    def test_refuses_retention_scope_product_expiry_and_public_material_drift(self):
        for k,bad in (("public_synthetic_approval","never authorized"),("product_sha","e"*40),
                      ("approved_utc","2026-12-22T11:55:55Z"),("expires_utc","2026-12-22T11:45:00Z"),
                      ("expires_utc","2026-12-22T12:55:55Z"),("expires_utc","bad"),
                      ("b_custody_receipt_sha256",None),("recipient_json_sha256","e"*64),
                      ("recipient_pem_sha256","e"*64)):
            with self.subTest(field=k),self.assertRaises(ValueError):
                h.audit_intent(matchbytes({**intent(),k:bad}),ENROLLMENT,PEM,NOW)

    def test_wrong_owner_branch_trigger_and_attempt_refused(self):
        for k,bad in (("GITHUB_ACTOR","untrusted"),("GITHUB_ACTOR_ID","124"),
                      ("GITHUB_TRIGGERING_ACTOR","other"),("GITHUB_EVENT_NAME","workflow_dispatch"),
                      ("GITHUB_RUN_ATTEMPT","2"),("GITHUB_REF","refs/heads/PROD2"),
                      ("GITHUB_WORKFLOW_REF","different"),("RUNNER_ENVIRONMENT","self-hosted")):
            with self.subTest(field=k),self.assertRaises(ValueError):
                self.accept_event(e={**env(),k:bad})

    def test_refuses_force_non_single_commit_replay_or_extra_file(self):
        for k,bad in (("forced",True),("created",True),("deleted",True),("before","f"*40),
                      ("commits",[{"id":"f"*40},{"id":HEAD}]),("head_commit",{"id":"f"*40})):
            with self.subTest(field=k),self.assertRaises(ValueError):
                self.accept_event(v={**event(),k:bad})
        for subject in ("not the approval",h.TITLE+"b"*32):
            with self.assertRaises(ValueError):
                self.accept_event(subject=subject)
        for changed in (CHANGES+[("A","extra")],[(("M" if i==0 else "A"),n) for i,(_,n) in enumerate(CHANGES)]):
            with self.assertRaises(ValueError):
                self.accept_event(changed=changed)

    def test_normal_push_and_descendant_have_no_package_or_certs(self):
        with patch.object(h,"authorizing_checkout",return_value=None), \
             patch.object(h,"modules",side_effect=AssertionError("proof-only must not touch tools or certificates")), \
             redirect_stdout(io.StringIO()):
            self.assertIs(h.prepare(Path("unused-lane"),Path("unused-product")),False)
        with tempfile.TemporaryDirectory() as td:
            repo=Path(td)
            with patch.object(h,"git",side_effect=AssertionError("no local arming file")):
                self.assertIsNone(h.fresh_intent(repo))
            file=repo/(h.LOCATION+"intent.json")
            file.parent.mkdir(parents=True)
            file.write_bytes(matchbytes(intent()))
            encoded=(HEAD+" "+PARENT+"\n").encode()
            with patch.object(h,"git",side_effect=(encoded,b"M\x00README.md\x00")):
                self.assertIsNone(h.fresh_intent(repo))
            delta=("\0".join(v for row in CHANGES for v in row)+"\0").encode()
            with patch.object(h,"git",side_effect=(encoded,delta)):
                self.assertEqual(h.fresh_intent(repo),(HEAD,PARENT,CHANGES))

    def test_only_exact_validation_landing_skips_stock_a(self):
        title=(h.LANDING_TITLE+"\n").encode()
        with patch.object(h,"git",return_value=b"ordinary scoped source change\n"):
            self.assertFalse(h.code_landing(Path("unused")))
        with patch.object(h,"git",return_value=title),patch.object(h,"head_diff",return_value=(HEAD,PARENT,CHANGES)):
            self.assertFalse(h.code_landing(Path("unused")))
        with patch.object(h,"git",return_value=title), \
             patch.object(h,"head_diff",return_value=(HEAD,PARENT,list(h.LANDING_FILES))), \
             patch.object(h,"push_event",return_value=event()),patch.dict(h.os.environ,env(),clear=True):
            self.assertTrue(h.code_landing(Path("unused")))

    def test_workflow_publishes_only_two_separate_ciphertext_paths_if_ready(self):
        path=WORKSPACE/"lane"/h.WORKFLOW
        if not path.exists():
            path=WORKSPACE/h.WORKFLOW
        workflow=path.read_text()
        expected=("r4-d04-synthetic-ciphertext-","r4-d04-synthetic-b-wrapped-escrow-")
        for marker in expected:
            self.assertEqual(workflow.count(marker),1)
        self.assertEqual(workflow.count("retention-days: 1\n"),2)
        self.assertEqual(workflow.count("if: success() && steps.portable_gate.outputs.armed == 'true' && steps.portable_publish.outputs.ready == 'true'"),2)
        self.assertEqual(workflow.count("/gf3-r4-d04-portable-transport/portable-restic.zip\n"),1)
        self.assertEqual(workflow.count("/gf3-r4-d04-portable-escrow/recovery-key.cms\n"),1)
        self.assertNotIn("workflow_dispatch",workflow)
        self.assertNotIn("secrets.",workflow)
        self.assertEqual(workflow.count("if: steps.portable_gate.outputs.skip_a == 'false'"),5)
        self.assertNotIn("gf3-r4-d04-portable-work/",workflow)
        self.assertNotIn("portable-handoff-proof.json",workflow)
        self.assertIn("if: steps.portable_gate.outputs.skip_a == 'false' && steps.portable_gate.outputs.armed == 'false'",workflow)


if __name__=="__main__":
    unittest.main()
