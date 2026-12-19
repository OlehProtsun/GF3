"""Offline release proof: no Docker/production, only owned fixtures and loopback."""
import copy
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from gfctl.adapters.oci_lab import Registry
from gfctl.adapters.release_lab import (LabRelease, M0, M1, MIGRATION, NEW_SHA, OLD_SHA, SPECIAL, STEPS,
                                       observation, run_scenario)
from gfctl.core.release import (Blocked, COST_STAGES, HostBinding, JOBS, REF, ReleasePlan,
                                canonical, capacity, ci_profile, content_digest, fingerprint, make_manifest,
                                protected_publication_eligible, sign_synthetic, verify_release)


class ProofTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="gfctl-pkg06-")
        self.addCleanup(self.temp.cleanup)
        self.reg = Registry(Path(self.temp.name))
        self.img = self.reg.build(NEW_SHA)
        self.m = make_manifest(NEW_SHA, 811, 1, self.img, fingerprint(MIGRATION))
        self.ci = observation(self.m)
        self.key = bytes(range(32))

    def verify(self, *, m=None, ci=None, signed=None, get=None, migration=None, protocol=2):
        return verify_release(sign_synthetic(m or self.m, self.key) if signed is None else signed,
                              self.ci if ci is None else ci, expected_sha=NEW_SHA, trusted_key=self.key,
                              get_blob=get or self.reg.get, migration_digest=migration or fingerprint(MIGRATION),
                              protocol=protocol)

    def test_exact_offline_subject_and_all_layers(self):
        with self.reg.serve() as get:
            self.assertEqual(self.verify(get=get)["platform_digest"], self.img)
            with self.assertRaises(Blocked):
                get("latest")
        self.assertEqual(self.reg.build_count, 1)
        self.assertEqual(len(JOBS), 22)

    def test_reject_manifest_identity_and_issuer(self):
        envelope = sign_synthetic(self.m, self.key)
        for key, value in (("issuer", "untrusted"), ("mac", "0"*64)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.verify(signed={**envelope, key:value})
        for key, value in (("repository", "local/untrusted"), ("sha", OLD_SHA), ("ref", "refs/heads/dev"),
                           ("workflow", ".github/workflows/diagnostic.yml"), ("workflow_id", 99),
                           ("run", 0), ("attempt", 2), ("protocol_range", [3, 5]),
                           ("platform_digest", "lab/gf3:latest"), ("provenance", {})):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.verify(m={**self.m, key: value})
        with self.assertRaises(Blocked):
            self.verify(migration="0"*64)
        with self.assertRaises(Blocked):
            self.verify(protocol=99)

    def test_external_sources_incomplete_runs_rerun_and_jobs(self):
        for key, value in (("attempt", 2), ("protected", False), ("latest", False), ("complete", False),
                           ("job_count", 1), ("source","form-input"), ("repository", "other/GF3"),
                           ("head_repository", "other/GF3"), ("ref", "refs/pull/42/merge"), ("event", "pull_request"),
                           ("status", "running"), ("conclusion","cancelled"),
                           ("qualified_digest", "sha256:"+"0"*64)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.verify(ci={**self.ci, key:value})
        for job in JOBS:  # every required job and every browser shard is independently mandatory
            for change in ({"conclusion":"failure"}, {"attempt":2}, {"sha":OLD_SHA}, {"status":"queued"},
                           {"run":999999}, {"name":"some different job"}):
                c = copy.deepcopy(self.ci)
                next(j for j in c["jobs"] if j["name"] == job).update(change)
                with self.subTest(job=job, change=change), self.assertRaises(ValueError):
                    self.verify(ci=c)
        c = copy.deepcopy(self.ci)
        c["jobs"].append(dict(c["jobs"][0]))
        c["job_count"] += 1
        with self.assertRaises(ValueError):
            self.verify(ci=c)
        # Exact new attempt *is* admissible when every observation was independently requalified.
        m = make_manifest(NEW_SHA, 811, 2, self.img, fingerprint(MIGRATION))
        self.assertEqual(self.verify(m=m, ci=observation(m))["attempt"],2)

    def test_corrupt_layer_wrong_platform_or_missing_registry_blocks(self):
        raw = self.reg.get(self.img)
        import json
        doc = json.loads(raw)
        for ident in (self.img, doc["config"]["digest"], doc["layers"][0]["digest"]):
            with self.subTest(digest=ident), self.assertRaises(ValueError):
                self.verify(get=lambda d: b"bad blob" if d == ident else self.reg.get(d))
        def gone(_):
            raise Blocked("offline")
        with self.assertRaises(Blocked):
            self.verify(get=gone)
        for wrong in ("arm64", "windows"):
            c = canonical({"os": "linux" if wrong == "arm64" else "windows", "architecture":wrong})
            altered = {**doc, "config": {**doc["config"], "digest":self.reg.put(c), "size":len(c)}}
            d = self.reg.put(canonical(altered))
            m = make_manifest(NEW_SHA, 811, 1, d, fingerprint(MIGRATION))
            with self.assertRaises(Blocked):
                self.verify(m=m, ci=observation(m))
        wrong_cfg = json.loads(self.reg.get(doc["config"]["digest"]))
        wrong_cfg["rootfs"]["diff_ids"] = ["sha256:" + "f"*64]
        cfg_raw = canonical(wrong_cfg)
        wrong_doc = {**doc, "config": {**doc["config"], "digest":self.reg.put(cfg_raw), "size":len(cfg_raw)}}
        wrong_image = make_manifest(NEW_SHA, 811, 1, self.reg.put(canonical(wrong_doc)), fingerprint(MIGRATION))
        with self.assertRaisesRegex(Blocked, "uncompressed layer/config"):
            self.verify(m=wrong_image, ci=observation(wrong_image))
        for alteration in ({"mediaType": "application/vnd.oci.image.index.v1+json"},
                           {"layers":[]}, {"layers":[{**doc["layers"][0],"urls":["not-used"]}]}):
            digest = self.reg.put(canonical({**doc, **alteration}))
            m = make_manifest(NEW_SHA, 811, 1, digest, fingerprint(MIGRATION))
            with self.assertRaises(Blocked):
                self.verify(m=m, ci=observation(m))


class PlanningTests(unittest.TestCase):
    def test_profile_matrix_and_explicit_publication_gate(self):
        fast = ci_profile("push", "refs/heads/dev", ["FrontEnd/src/a.ts"])
        self.assertEqual(fast["profile"], "dev-diff")
        for event, ref, paths, opts in (
            ("push", REF, ["docs/README.md"], {}), ("pull_request", "refs/pull/1/merge", ["FrontEnd/x"], {}),
            ("workflow_dispatch", REF, [], {}), ("push", "refs/heads/dev", None, {}),
            ("push", "refs/heads/dev", ["a/../b"], {}), ("push", "refs/heads/dev", ["new-subsystem/a"], {}),
            ("push", "refs/heads/hotfix", ["FrontEnd/x"], {"hotfix":True}),
        ):
            with self.subTest(event=event, ref=ref, paths=paths):
                p=ci_profile(event, ref, paths, **opts)
                self.assertEqual(set(p["required"]), JOBS)
                self.assertFalse(p["deploy"] or p["publication"])
        self.assertTrue(ci_profile("push", "refs/heads/dev", ["DataAccessLayer/Migrations/a.cs"])["ef"])
        self.assertTrue(ci_profile("push", "refs/heads/dev", ["deploy/security/x.py"])["infra"])
        self.assertEqual(ci_profile("schedule", REF, None)["profile"],"nightly")
        self.assertFalse(protected_publication_eligible("push",REF,protected=True,verified=True))
        for ev,ref,yes,protected,verified in (("push",REF,True,True,True),("pull_request",REF,True,True,True),
                ("workflow_dispatch",REF,True,True,True),("push","refs/heads/dev",True,True,True),
                ("push",REF,True,False,True),("push",REF,True,True,False),("push",REF,"true",True,True)):
            self.assertEqual(protected_publication_eligible(ev,ref,opted_in=yes,protected=protected,verified=verified),
                             ev=="push" and ref==REF and yes is True and protected is True and verified is True)

    def test_capacity_per_fs_peak_and_unknown_fail_closed(self):
        costs = {k: {"data":(10,1)} for k in COST_STAGES}
        costs["missing_layers"] = {"docker": (900, 12)}
        report = capacity({"data":(100,10), "docker":(900,12)}, costs)
        self.assertEqual(report["docker"]["peak"], [900,12])
        self.assertLess(report["data"]["peak"][0], 80)  # scopes never overlap in full
        for measured in ({"data":(1,10),"docker":(900,12)}, {"data":(100,1),"docker":(900,12)},
                         {"data":(100,None),"docker":(900,12)}, {"data":(100,10),"docker":(901,11)}):
            with self.assertRaises(Blocked):
                capacity(measured,costs)
        for v in ({"future_prune":{"data":(-100,0)}}, {"reserve":{}}, {"wal":{"remote":(1,1)}}):
            with self.assertRaises(Blocked):
                capacity({"data":(100,10),"docker":(900,12)}, {**costs, **v})

    def test_consent_exact_state_time_and_immutable_subject(self):
        m = {"migration_plan":"0"*64,"sha":NEW_SHA}
        b=HostBinding("lab:1","dev:ino","old","db","media","policy","lab","v2","cfg")
        p=ReleasePlan(fingerprint(m),m["migration_plan"],"rehearsal",b,10.0)
        consent={"accepted":True,"plan":p.seal(),"time":20.0}
        self.assertTrue(p.verify(m,b,consent,619.0))
        for field in vars(b):
            with self.subTest(field=field), self.assertRaises(Blocked):
                p.verify(m,replace(b, **{field:"different"}),consent,30.0)
        for now, approval in ((621.,consent),(19.,consent),(86411.,{**consent,"time":86410.}),
                              (22.,{**consent,"plan":"different"}),(22.,{**consent,"accepted":False})):
            with self.assertRaises(Blocked):
                p.verify(m,b,approval,now)
        with self.assertRaises(Blocked):
            p.verify({**m,"sha":OLD_SHA},b,consent,22.)


class TransitionTests(unittest.TestCase):
    def run_lab(self, failure=None):
        with tempfile.TemporaryDirectory(prefix="gfctl-isolated-release-") as p:
            lab = LabRelease(Path(p))
            result = lab.run(failure)
            self.assertEqual(result["target_builds"], 1)
            self.assertLessEqual(result["writer_count"], 1)
            if result["outcome"]=="OLD_ACTIVE":
                self.assertEqual(result["active_digest"], result["source_digest"])
                self.assertEqual([x[0] for x in result["history"]], [M0])
            return result

    def test_complete_real_fixture(self):
        r=self.run_lab()
        self.assertEqual(r["outcome"],"COMPLETE",r)
        self.assertEqual(r["active_digest"], r["target_digest"])
        self.assertEqual([x[0] for x in r["history"]], [M0, M1])
        self.assertEqual(r["old_rows"],[(1,"synthetic-old")])
        self.assertTrue(r["user_write_preserved"] and r["startup_write_preserved"] and r["journal_verified"])
        self.assertLess(r["phases"].index("WRITES_MAY_RESUME"),r["phases"].index("intent:activated"))
        self.assertEqual(r["phases"].count("single-runner"),1)
        self.assertEqual(len(r["copy_manifest"]),64)
        self.assertIsNone(r["timings_seconds"]["ci"])
        self.assertTrue(all(v is None or v >= 0 for v in r["timings_seconds"].values()))

    def test_dependency_or_consent_failures_leave_old_online(self):
        for f in ("legacy-owner","duplicate-apply","closed-registry","stale-db","no-inodes","foreign-writer",
                  "offline-ci","offline-daemon","missing-previous-image","changed-image-after-consent","new-ci-attempt"):
            with self.subTest(failure=f):
                r=self.run_lab(f)
                self.assertEqual(r["outcome"],"OLD_ACTIVE",r)
                self.assertNotIn("intent:maintenance",r["phases"])
                if f=="stale-db":
                    self.assertIn((2,"after-rehearsal"),r["old_rows"])

    def test_failed_migration_rolls_back_atomically_and_private_health_never_activates(self):
        for fault in ("migration-error","private-health-unavailable"):
            with self.subTest(fault=fault):
                r=self.run_lab(fault)
                self.assertEqual(r["outcome"],"OLD_ACTIVE",r)
                self.assertNotIn("WRITES_MAY_RESUME",r["phases"])
                self.assertFalse(r["user_write_preserved"] or r["startup_write_preserved"])
                self.assertTrue(r["copy_manifest"])

    def test_crash_before_and_after_every_step(self):
        checkpoint = STEPS.index("WRITES_MAY_RESUME")
        for i,phase in enumerate(STEPS):
            for side in ("before","after"):
                with self.subTest(phase=phase, side=side):
                    r=self.run_lab(side+":"+phase)
                    expected = ("COMPLETE" if (phase, side)==("completed","after") else
                                "RECOVERY_REQUIRED" if i>checkpoint or (i==checkpoint and side=="after") else "OLD_ACTIVE")
                    self.assertEqual(r["outcome"],expected,r)
                    self.assertEqual(r["journal_verified"],True)
                    if "healthy" in r["phases"]:
                        self.assertTrue(r["user_write_preserved"])

    def test_unknown_journal_writer_or_proxy_never_rolls_back_new_rows(self):
        for f in ("journal-lost-after-activation","public-health-after-write","checkpoint-uncertain","changed-volume",
                  "unexpected-write-pre-checkpoint", "ingress-open-error"):
            with self.subTest(failure=f):
                r=self.run_lab(f)
                self.assertEqual(r["outcome"],"RECOVERY_REQUIRED",r)
                if f in {"public-health-after-write","unexpected-write-pre-checkpoint"}:
                    self.assertTrue(r["user_write_preserved"])
                if f in {"journal-lost-after-activation","checkpoint-uncertain"}:
                    self.assertFalse(r["journal_verified"])
                if f=="journal-lost-after-activation":
                    self.assertTrue(r["startup_write_preserved"])
