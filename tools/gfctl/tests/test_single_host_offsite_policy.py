from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from gfctl.adapters import offsite_point as p, offsite_restic as transport, single_host_offsite as job
from gfctl.core import backup_fs as fs, single_host_retention as r

REPO="a"*64
T=datetime(2027,1,1,3,tzinfo=timezone.utc)

def ID(i):return f"{i:064x}"
def fixtures(n=50):
    raw=[];known={};drills={}
    for i in range(1,n+1):
        cs=sorted({"hourly"}|({"nightly"} if i%2 else set())|({"weekly"} if i<=3 else set())|({"pre-deploy"} if i==4 else set()))
        stamp=r.stamp(T+timedelta(hours=i));key=ID(i);pin=ID(i+100)
        known[key]=dict(repo=REPO,snapshot=key,manifest=pin,classes=cs,captured_utc=stamp,status="complete")
        raw.append(dict(id=key,hostname="gfctl-one-host",tags=r.labels(cs,pin)))
        if i in (3,5):drills[key]=dict(repo=REPO,snapshot=key,manifest=pin,restored_utc=stamp,rto_seconds=.3)
    return raw,known,drills


class Policy(unittest.TestCase):
    def setUp(self):self.raw,self.known,self.drills=fixtures()
    def plan(self,**changes):
        args=dict(raw=self.raw,repo=REPO,ledger=self.known,drills=self.drills,config=r.DEFAULT);args.update(changes)
        return r.plan(**args)
    def test_exact_retention(self):
        plan=self.plan();keep={ID(k) for k in (1,2,3,4,5,*range(27,51))}
        self.assertEqual(set(plan["protected"]),keep)
        self.assertEqual(set(plan["remove"]),set(self.known)-keep)
    def test_weekly_not_kept_by_bucket(self):
        self.assertTrue({ID(1),ID(2),ID(3),ID(4),ID(5)} <= set(self.plan(config=r.DEFAULT|{"hourly":1,"nightly":1})["protected"]))
    def test_foreign_impersonation_held(self):
        row=self.raw[0]|{"id":ID(999)}
        self.assertIn(row["id"],self.plan(raw=self.raw+[row])["protected"])
    def test_retagged_known_blocks(self):
        self.raw[0]["tags"]=["class:hourly"]
        with self.assertRaises(ValueError):self.plan()
    def test_missing_known_blocks(self):
        with self.assertRaises(ValueError):self.plan(raw=self.raw[1:])
    def test_duplicate_inventory_blocks(self):
        with self.assertRaises(ValueError):self.plan(raw=self.raw*2)
    def test_wrong_repository_blocks(self):
        with self.assertRaises(ValueError):self.plan(repo=ID(76))
    def test_empty_drills_block(self):
        with self.assertRaises(ValueError):self.plan(drills={})
    def test_foreign_drill_blocks(self):
        with self.assertRaises(ValueError):self.plan(drills={ID(999): self.drills[ID(3)]})
    def test_restore_hash_bound(self):
        self.drills[ID(3)]["manifest"]=ID(1)
        with self.assertRaises(ValueError):self.plan()
    def test_zero_and_bool_not_accepted(self):
        for v in (0,-1,True,10**18):
            with self.assertRaises(ValueError):self.plan(config=r.DEFAULT|{"hourly":v})
    def test_weekly_cannot_be_finite(self):
        with self.assertRaises(ValueError):self.plan(config=r.DEFAULT|{"weekly":10000})
    def test_week_sunday_year_boundary(self):
        now="2027-01-03T03:00:00Z";self.assertIn("weekly",r.classes_at(now,r.DEFAULT))
        self.assertNotIn("weekly",r.classes_at(now,r.DEFAULT,completed=[{"classes":["weekly"],"captured_utc":"2026-12-30T03:00:00Z"}]))
        self.assertIn("weekly",r.classes_at("2027-01-10T03:00:00Z",r.DEFAULT,completed=[{"classes":["weekly"],"captured_utc":now}]))
    def test_late_timer(self):
        self.assertEqual(r.classes_at("2027-01-03T10:00:00Z",r.DEFAULT),["hourly","nightly","weekly"])
        self.assertEqual(r.classes_at("2027-01-03T02:00:00Z",r.DEFAULT),["hourly"])
    def test_capacity_hold(self):
        with self.assertRaises(ValueError):r.reserve(100,10000,1000)
        self.assertTrue(r.reserve(10<<20,100<<20,512))
    def test_sftp_capacity_unit(self):
        self.assertEqual(transport.available(b"sftp> df x\n Size Used Avail (root) %Capacity\n 100 2 97 98 2%\n"),(2048,99328,102400))
    def test_sftp_capacity_invalid(self):
        for text in (b"",b"sftp> df .\nSize Used Avail (root) %Capacity\n100 25 95 95 25%\n"):
            with self.assertRaises(ValueError):transport.available(text)
    def test_absence_not_zero(self):
        value=job.read_status(T);self.assertEqual(value["state"],"unknown")
        self.assertIsNone(value["snapshots"]);self.assertIsNone(value["rto_seconds"])
    def test_unknown_text_never_projected(self):
        for k,v in (("reason","private data"),("history",[{"x":"email password"}]),("rto_seconds",float("nan"))):
            with self.assertRaises((ValueError,TypeError)):job._project_status(job.unknown()|{k:v},T)
    def test_stale_readback(self):
        out=job._project_status(job.unknown()|{"state":"ok","reason":None,"observed_utc":"2027-01-01T00:00:00Z",
                           "last_success_utc":"2027-01-01T00:00:00Z","snapshots":12},T)
        self.assertEqual((out["state"],out["rpo_seconds"],out["missed_hours"],out["snapshots"]),("warning",10800,3,None))
    def test_no_destructive_writer_api(self):
        w=transport.Writer(lambda _:None,lambda _:None,REPO)
        self.assertFalse(hasattr(w,"forget"));self.assertFalse(hasattr(w,"prune"))
    def test_maintenance_stale_ledger_and_quota(self):
        class Fake:
            maintenance_authority=True
            def identity(t):return REPO
            def inventory(t):return self.raw
            def capacity(t):return 100,0,100
            def check(t):self.fail("must not perform maintenance")
        with tempfile.TemporaryDirectory() as td:
            home=Path(td);d=job._state(home,REPO);d.update(points=self.known,drills=self.drills);job._save(home,d)
            plan=job.maintenance(home,Fake(),r.DEFAULT)
            with self.assertRaisesRegex(ValueError,"reserve"):job.maintenance(home,Fake(),r.DEFAULT,approval=r.digest(r.canonical(plan)))
            d["pending"]={"op":"backup"};job._save(home,d)
            with self.assertRaisesRegex(ValueError,"unresolved"):job.maintenance(home,Fake(),r.DEFAULT)
    def test_dead_process_lock_never_auto_broken(self):
        with tempfile.TemporaryDirectory() as td:
            home=Path(td);p.write(home,".gfctl-mutation",b"old")
            with self.assertRaisesRegex(ValueError,"interrupted"):job.maintenance(home,None,r.DEFAULT)
    def test_no_untrusted_template(self):
        with self.assertRaises(ValueError):p.release_context({"release": "x"})
    def test_transport_no_current_recovery_guess(self):
        class Unavailable:
            def identity(self):raise ValueError("SFTP offline")
        with tempfile.TemporaryDirectory() as td:
            home=Path(td)
            with self.assertRaises(ValueError):job.tick(home,Unavailable(),r.DEFAULT,None,None,T)
            out=fs.read_json(home/"status.json")
            self.assertEqual((out["state"],out["reason"],out["rto_seconds"]),("hold","offsite-unavailable",None))

class AdmissionAndOutcomes(unittest.TestCase):
    def test_running_descriptor_and_untrusted_tag_only(self):
        from gfctl.adapters.offsite_enrolled import running_digest
        pin="sha256:"+"a"*64;c={"Image":"sha256:"+"b"*64}
        self.assertEqual(running_digest({"Id":c["Image"],"Descriptor":{"mediaType":"application/vnd.oci.image.manifest.v1+json",
                         "digest":pin}},c),pin)
        self.assertEqual(running_digest({"Id":c["Image"],"RepoDigests":["example@"+pin]},c),pin)
        with self.assertRaises(ValueError):running_digest({"Id":c["Image"],"RepoTags":["mutable:latest"]},c)
        with self.assertRaises(ValueError):running_digest({"Id":c["Image"],"Descriptor":{"mediaType":"application/index","digest":pin}},c)
        with self.assertRaises(ValueError):running_digest({"Id":"sha256:"+"9"*64,"RepoDigests":["example@"+pin]},c)
    def test_reentry_while_worker_held(self):
        from gfctl.core.lab import Blocked
        with tempfile.TemporaryDirectory() as td:
            home=Path(td)
            with job.worker_lock(home):
                with self.assertRaises(Blocked):
                    with job.worker_lock(home):self.fail("parallel work")
            with job.worker_lock(home):self.assertTrue((home/"worker.lock").exists())
    def test_still_present_point_not_confirmed_if_stock_context_refuses_on_exit(self):
        from contextlib import contextmanager
        class Repo:
            def identity(t):return REPO
            def inventory(t):return []
            def upload(t,*args):self.fail("source exit did not authorize bytes")
        with tempfile.TemporaryDirectory() as td:
            home=Path(td);source=fs.mkdir(home,"fake");fs.write_json(source/p.META,{"createdAtUtc":r.stamp(T)})
            p.write(source,p.db.DB,b"test");fs.mkdir(source,p.db.MEDIA)
            @contextmanager
            def view():
                yield source,{}, {},source/p.db.MEDIA
                raise ValueError("stock release changed")
            with patch.object(p,"seal",return_value={"files":{}}),self.assertRaisesRegex(ValueError,"stock release changed"):
                job.tick(home,Repo(),r.DEFAULT,view,home/"dst",T)
            self.assertFalse((home/"ledger.json").exists())
            self.assertEqual(fs.read_json(home/"status.json")["reason"],"backup-failed")
    def test_zero_snapshot_matching_unresolved_intent_no_replay(self):
        class Repo:
            def identity(t):return REPO
            def inventory(t):return []
            def upload(t,*args):self.fail("must not replay")
        with tempfile.TemporaryDirectory() as td:
            home=Path(td);d=job._state(home,REPO)
            d["pending"]=dict(op="backup",repo=REPO,captured_utc=r.stamp(T),classes=["hourly"],manifest=ID(1));job._save(home,d)
            with self.assertRaisesRegex(ValueError,"unconfirmed"):
                job.tick(home,Repo(),r.DEFAULT,None,None,T)
            self.assertEqual(fs.read_json(home/"status.json")["reason"],"unresolved-operation")
            self.assertEqual(job._state(home,REPO)["pending"],d["pending"])
    def test_absence_of_admin_credential_is_not_false_prune_success(self):
        raw,known,drills=fixtures()
        class Repo:
            def identity(t):return REPO
            def inventory(t):return raw
        with tempfile.TemporaryDirectory() as td:
            home=Path(td);d=job._state(home,REPO);d.update(points=known,drills=drills);job._save(home,d)
            plan=job.maintenance(home,Repo(),r.DEFAULT)
            with self.assertRaisesRegex(ValueError,"separate authenticated"):
                job.maintenance(home,Repo(),r.DEFAULT,approval=r.digest(r.canonical(plan)))
    def test_tui_false_boolean_counter_rejected(self):
        with self.assertRaises(ValueError):job._project_status(job.unknown()|{"weekly":False},T)

class StandingExpiry(unittest.TestCase):
    def setUp(self):
        self.grant={"kind":"gfctl-expire-ordinary-only/1","repo":REPO,"issued_utc":r.stamp(T-timedelta(seconds=1)),
                    "expires_utc":r.stamp(T+timedelta(days=1)),"policy_sha256":r.digest(r.canonical(r.DEFAULT)),"max_ids":8}
        class Peer:
            def identity(t):return REPO
        self.peer=Peer()
    def test_expired_unsupported_foreign_block_before_plan(self):
        with patch.object(job,"maintenance",side_effect=AssertionError("not authorized")):
            for d in ({"expires_utc":r.stamp(T)},{"kind":"auto-prune"},{"repo":ID(4)},{"max_ids":0},{"policy_sha256":ID(0)}):
                with self.assertRaises(ValueError):job.authorized_expiry(None,self.peer,r.DEFAULT,lambda:self.grant|d,lambda:T)
    def test_standing_limit_and_different_plan(self):
        with patch.object(job,"maintenance",return_value={"remove":[ID(i) for i in range(10)]}):
            with self.assertRaisesRegex(ValueError,"bound"):job.authorized_expiry(None,self.peer,r.DEFAULT,lambda:self.grant,lambda:T)
    def test_noop_plan_never_prunes(self):
        with patch.object(job,"maintenance",return_value={"remove":[]}) as m:
            self.assertEqual(job.authorized_expiry(None,self.peer,r.DEFAULT,lambda:self.grant,lambda:T),{"remove":[]})
            m.assert_called_once_with(None,self.peer,r.DEFAULT)
