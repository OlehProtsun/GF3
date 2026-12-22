"""Synthetic-only scheduler, observation, retention, full-media, and public protocol boundaries."""
from __future__ import annotations
from datetime import datetime,timezone,timedelta
from pathlib import Path
import copy, json, os, tempfile, unittest, uuid
from unittest.mock import patch
from gfctl.adapters import hourly_offsite as h, offsite_observations as o
from gfctl.adapters import channel
from gfctl.core import backup,dr_lab
from gfctl.core.backup_fs import mkdir
from gfctl.core.lab import Blocked,atomic_json
from gfctl.core.service_jobs import DurableService
from gfctl import PROTOCOL
NOW=datetime(2026,1,1,12,tzinfo=timezone.utc)
def t(n):return (NOW+timedelta(seconds=n)).isoformat()
BID="gf-"+"a"*32;PIN="b"*64;SID="c"*64;REPO="d"*64
class Suite(unittest.TestCase):
 def setUp(self):
    self.home=Path(self.enterContext(tempfile.TemporaryDirectory()));self.home.chmod(0o700)
    self.m={k:uuid.uuid4().hex for k in h.FIELDS};self.m.update(host_id="lab-a",scenario="new")
    self.c={"offsite_network_sha256":"a"*64,"offsite_legacy_scope_sha256":"f"*64};self.p={"kind":"gfctl-hourly-complete/1","binding":{k:self.m[k] for k in h.FIELDS},
      "repository_id":REPO,"network_grant_sha256":"a"*64,"cadence_seconds":3600,"capture":"full-dr","legacy_scope_sha256":"f"*64,"retention":h.DEFAULT.copy(),"allow_automatic_deletion":False}
    self.cap={"action":"backup","backup":BID,"stage":"CREATED","full_media":True,"manifest_digest":PIN,"captured_at":t(-7300)}
    self.upl={"action":"offsite-upload","verification":"VERIFIED","backup":BID,"snapshot":SID,"manifest":PIN,"full_media":True,"captured_at":t(-7300)}
    self.restore={"action":"offsite-restore","stage":"VERIFIED","backup":BID,"snapshot":SID,"manifest":PIN,"private_volume":"independent-"+"4"*32,"full_media":True,"duration_seconds":3.2}
 def ev(self,r,when):return {"phase":"succeeded","checkpoint":"observed-effect","timestamp":t(when),"result":r}
 def policy(self,p):return h.schedule_policy(p,self.m,self.c,{"repository_id":REPO})
 def test_a_separate_subfolder_and_operator_statement_do_not_isolate_a_delete_capable_v1(self):
    binding=self.p["binding"];x={"kind":"gfctl-legacy-scope/1","binding":binding,"legacy_repository_id":"2"*64,"new_repository_id":REPO,
        "observed_utc":t(-100),"legacy_backup_utc":t(-7200),"legacy_principal":"scoped-subaccount","v1_new_namespace_rejected":True,
        "v1_backup_read_verified":True,"v1_schedule_preserved":True,"primary_has_provider_main_credentials":False,
        "primary_has_new_writable_sftp":False,"transition":"separately-approved-credential-change","approval_id":"9"*64}
    review={"approval_id":x["approval_id"],"new_repository_id":REPO,"legacy_repository_id":x["legacy_repository_id"],"transition":x["transition"],
            "main_account_absent_on_primary":True,"legacy_schedule_preserved":True}
    c={"legacy_scope_owner_review":review};self.assertEqual(h.legacy_boundary(x,c,binding,REPO,NOW),x)
    for k,bad in (("primary_has_provider_main_credentials",True),("v1_new_namespace_rejected",False),("v1_schedule_preserved",False),
       ("v1_backup_read_verified",False),("legacy_repository_id",REPO),("legacy_principal","main"),("observed_utc",t(-32*86400)),
       ("legacy_backup_utc",t(-2*86400)),("approval_id","0"*64),("transition","unapproved")):
        with self.subTest(field=k),self.assertRaises(Blocked):h.legacy_boundary({**x,k:bad},c,binding,REPO,NOW)
    with self.assertRaises(Blocked):h.legacy_boundary(x,{},binding,REPO,NOW)
 def test_provider_broker_never_accepts_main_account_wildcard_or_legacy_path(self):
    from gfctl.adapters.storage_broker import render
    base=dict(host='u123456.your-storagebox.de',port=23,user='u123456-sub7',identity='/secure/provider.key',known_hosts='/secure/known_hosts',
              root='gfctl-v2',listen='192.0.2.13:8443',cert='/secure/tls.crt',key='/secure/tls.key',htpasswd='/secure/http.auth',config='/secure/rclone.conf',binary='/usr/bin/rclone')
    config,cmd=render(**base)
    self.assertIn('known_hosts_file = /secure/known_hosts',config);self.assertEqual(cmd[-2:],['--append-only','--private-repos']);self.assertIn('tls1.3',cmd)
    for k,bad in (('user','u123456'),('user','u990000-sub1'),('listen','0.0.0.0:8443'),('root','legacy'),('root','gfctl-v2/../legacy'),
                  ('port',443),('host','127.0.0.1'),('identity','/secure/../unreviewed')):
        with self.subTest(field=k),self.assertRaises(ValueError):render(**{**base,k:bad})
 def test_hourly_peer_can_validate_policy_but_never_impersonate_runner(self):
    from gfctl.adapters import installed_identity as identity
    from types import SimpleNamespace
    import sys
    peer=SimpleNamespace(pw_name="gfctl-backup-operator")
    profile={"roles":{"82":["view","backup"]}}
    with patch.dict(sys.modules,{"pwd":SimpleNamespace(getpwuid=lambda uid:peer)}),patch.object(sys,"platform","linux"), \
         patch.object(os,"geteuid",return_value=82,create=True),patch.object(identity,"_verified_registry",return_value=profile) as verify:
        self.assertEqual(identity.hourly_registry(),profile)
        verify.assert_called_once_with(verify_vm=True)
        with self.assertRaises(Blocked):identity.guest()
        profile["roles"]["82"]=["view"]
        with self.assertRaises(Blocked):identity.hourly_registry()
        peer.pw_name="gfctl-viewer";profile["roles"]["82"].append("backup")
        with self.assertRaises(Blocked):identity.hourly_registry()
 def test_exact_signed_policy_only(self):
    self.assertEqual(self.policy(self.p),self.p)
    for k,value in (("allow_automatic_deletion",True),("repository_id","e"*64),("cadence_seconds",600),("capture","regular-dr"),
                    ("extra",True),("retention",dict(h.DEFAULT,week=3))):
        with self.subTest(k=k),self.assertRaises(Blocked):self.policy({**self.p,k:value})
    self.m["host_id"]="lab-b"
    with self.assertRaises(Blocked):self.policy(self.p)
 def client(self,*,drop=False,suppress=False,wrong=None):
    calls=[];jobs={};inst=self.m["instance"]
    def f(verb,x):
      calls.append((verb,x))
      if verb=="plan":
        action=x["action"];tar=dict(instance=inst,host_id="lab-a",component="installed-gf3",state="capture-identified-gf3")
        if action=="offsite-upload":tar.update(component="append-only-lab-storage",repository=REPO,backup_id=BID,manifest=PIN)
        if wrong:tar.update(wrong)
        return {"action":action,"target":tar,"host_id":"lab-a"}
      if verb=="apply":
        self.assertEqual(h.digest(x["plan"]),x["confirm"])
        id=uuid.uuid4().hex;rid=x["request_id"];action=x["plan"]["action"]
        if not suppress:jobs[rid]={"operation_id":id,"request_id":rid,"state":"SUCCEEDED","terminal":True,"event":self.ev(self.cap if action=="backup" else self.upl,0)}
        if drop:raise ConnectionResetError("lost only the acknowledgement")
        return {"operation_id":id,"request_id":rid}
      self.assertEqual(verb,"show");return jobs.get(x["id"],{"operation_id":None,"state":"UNKNOWN","terminal":False})
    return f,calls
 def test_hourly_chain_exact_idempotent_current_hour_and_next(self):
    f,calls=self.client();p=self.policy(self.p)
    self.assertEqual([h.tick(self.home,p,f,NOW)["status"] for _ in range(5)],["accepted","captured","accepted","complete","already-verified"])
    self.assertEqual(len([v for v,_ in calls if v=="apply"]),2)
    self.assertEqual(h.tick(self.home,p,f,NOW+timedelta(hours=1))["status"],"accepted")
    self.assertEqual(len({x["request_id"] for v,x in calls if v=="apply"}),3)
 def test_ambiguous_submissions_never_replay_even_in_new_hour(self):
    f,calls=self.client(drop=True,suppress=True)
    with self.assertRaises(ConnectionResetError):h.tick(self.home,self.p,f,NOW)
    for hr in (0,1,2):self.assertEqual(h.tick(self.home,self.p,f,NOW+timedelta(hours=hr))["status"],"unknown-acceptance-no-replay")
    self.assertEqual([v for v,_ in calls].count("apply"),1)
 def test_accepted_despite_dropped_ack_attaches_to_original(self):
    f,calls=self.client(drop=True)
    with self.assertRaises(ConnectionResetError):h.tick(self.home,self.p,f,NOW)
    self.assertEqual(h.tick(self.home,self.p,f,NOW)["status"],"captured")
    self.assertEqual([v for v,_ in calls],["plan","apply","show"])
 def test_foreign_target_refused_before_any_submit(self):
    f,calls=self.client(wrong={"instance":"bad"})
    with self.assertRaises(Blocked):h.tick(self.home,self.p,f,NOW)
    self.assertNotIn("apply",[v for v,_ in calls])
 def test_full_media_no_final_fence_claim_and_legacy_format_unchanged(self):
    src=mkdir(self.home,"source");vault=mkdir(self.home,"vault")
    with dr_lab.fixture(src):
        arg=dict(release="a"*40,image_digest="sha256:"+"b"*64)
        regular=backup.verify(backup.capture(vault,src/backup.DB,**arg))
        full=backup.verify(backup.capture(vault,src/backup.DB,kind="full-dr",**arg))
        self.assertEqual((len(regular["files"]),len(full["files"])),(2,3));self.assertEqual(full["backup_type"],"full-dr")
        with self.assertRaisesRegex(ValueError,"fence"):backup.capture(vault,src/backup.DB,kind="pre-release",**arg)
 def test_verified_age_not_recent_transfer_time_and_data_only_rto(self):
    ev=[self.ev(self.cap,-7290),self.ev(self.upl,-100),self.ev(self.restore,-50),{**self.ev(self.upl,-10),"phase":"started"}]
    d=o.observe(ev,NOW,scheduled=True)
    self.assertIsNone(d["rpo"]["verified_capture_age_seconds"]);self.assertEqual(d["history"]["missed_hours"],1)
    self.assertEqual(d["history"]["verified_upload_count"],1);self.assertIn("missed-hourly-backup",d["alerts"]);self.assertEqual(d["usage"]["used_bytes"],None)
    self.assertEqual(d["rto"],{"scope":"private-data-restore","measured_seconds":3.2})
    self.assertEqual(d["verification"]["stage"],"private-restore-verified");self.assertIsNone(d["verification"]["writer_cannot_delete"])
    self.assertEqual(d["history"]["snapshot_count"],None);self.assertIs(d["source"]["physical_offsite_verified"],False)
 def test_sqlite_only_or_referenced_cannot_satisfy_complete_hour(self):
    d=o.observe([self.ev({**self.upl,"full_media":False},-100)],NOW,scheduled=True)
    self.assertEqual(d["history"]["verified_upload_count"],1);self.assertIsNone(d["rpo"]["verified_capture_age_seconds"])
    self.assertIn("no-verified-hourly-backup",d["alerts"])
 def test_empty_known_journal_distinguished_from_unenrolled_or_absent_cache(self):
    self.assertIsNone(o.cached(self.home,NOW)["history"]["capture_count"])
    self.assertEqual(o.observe([],NOW)["history"]["capture_count"],0)
 def test_refresh_blocks_when_enrolled_policy_disappears_or_is_invalid(self):
    conf={"run_id":self.m["run_id"]}
    policy_path=self.home/"offsite-hourly.json"
    for pinned,present,state,alert in (
      (False,False,"observed","hourly-not-enrolled"),
      (True,False,"blocked","hourly-policy-invalid"),
      (False,True,"blocked","hourly-policy-invalid"),
    ):
        with self.subTest(pinned=pinned,present=present):
            if present:policy_path.touch()
            witness={"offsite_hourly_sha256":PIN} if pinned else {}
            with patch.object(h,"POLICY",policy_path),patch.object(h,"installed_policy",side_effect=Blocked("invalid policy")), \
                 patch.object(o,"trusted_file",return_value=json.dumps(witness).encode()), \
                 patch("gfctl.core.journal.connect") as journal,patch.object(o,"atomic_json") as write:
                journal.return_value.__enter__.return_value.execute.return_value=[(json.dumps(self.ev(self.upl,-100)),)]
                report=o.refresh(conf,self.home,NOW)
                self.assertEqual(len(write.call_args_list),3)
                legacy_path,legacy=write.call_args_list[0].args
                self.assertEqual(legacy_path,self.home/"work"/o.LEGACY_CACHE);self.assertNotIn("entries",legacy["history"])
                self.assertEqual(write.call_args_list[1].args[0],self.home/"work"/o.V2_CACHE)
                write.assert_called_with(self.home/"work"/o.CACHE,report)
            self.assertEqual(report["state"],state)
            self.assertIn(alert,report["alerts"])
            self.assertEqual("hourly-not-enrolled" in report["alerts"],state=="observed")
 def test_safe_retention_keeps_held_and_unverified_while_never_deleting(self):
    row=lambda i:{"snapshot":f"{i:064x}","captured_at":t(-i*3600),"verified":True,"held":False,"restore_tested":i==51}
    docs=[row(i) for i in range(55)];docs[45]["held"]=True;docs[46]["verified"]=False
    d=o.retention_audit(docs,h.DEFAULT,True);self.assertEqual(d["state"],"audited-no-deletion");self.assertFalse(d["eligible_for_deletion"])
    self.assertGreater(d["would_expire"],0);self.assertEqual(d["would_keep"]+d["would_expire"],55)
    self.assertEqual(o.retention_audit(docs[:1],h.DEFAULT,True)["state"],"insufficient")
    self.assertEqual(o.retention_audit(docs,h.DEFAULT,False)["state"],"insufficient")
    for x in docs:x["restore_tested"]=False
    self.assertEqual(o.retention_audit(docs,h.DEFAULT,True)["state"],"insufficient")
 def test_backup_history_is_recent_bounded_sanitized_and_displays_only_supported_success(self):
    from gfctl.tui.storage_offsite import offsite_view
    cap={**self.cap,"captured_at":t(-250)}
    upload={**self.upl,"captured_at":t(-250)}
    check={**self.restore,"action":"offsite-verify","full_media":False}
    readback={**self.restore,"full_media":True}
    events=[self.ev({**cap,"private_note":"never-output-me"},-200+i) for i in range(40)]
    events.extend((self.ev(upload,-5),self.ev(check,-4),self.ev(readback,-3),
                   {**self.ev(cap,-2),"phase":"failed"},
                   {**self.ev(cap,-2),"checkpoint":"intent"},
                   self.ev({**upload,"verification":"UPLOADED"},-1),
                   self.ev({**readback,"private_volume":"unproven"},-1),
                   self.ev({**cap,"action":"backup-other"},-1),
                   self.ev({**cap,"captured_at":t(0)},-1)))
    # Tests do not depend on natural timestamp order; the journal ordinal breaks timestamp ties.
    doc=o.observe(list(reversed(events)),NOW)
    rows=doc["history"]["entries"]
    self.assertEqual(len(rows),24)
    self.assertEqual([r["kind"] for r in rows[:4]],["offsite-restore","offsite-verify","offsite-upload","backup"])
    self.assertEqual([r["state"] for r in rows[:4]],["private-data-verified","repository-verified","repository-verified","created"])
    self.assertEqual([r["at_utc"] for r in rows[:4]],[t(-3),t(-4),t(-5),t(-161)])
    self.assertEqual(rows[1]["full_media"],False)
    self.assertTrue(all(set(r)=={"kind","state","at_utc","full_media"} for r in rows))
    for label in (BID,PIN,SID,"never-output-me","unproven"):
        self.assertNotIn(label,json.dumps(rows))
    ui=offsite_view(doc,"Backup History","lab-a")
    visible=[r for r in ui.rows if r.key.startswith("offsite-event-")]
    self.assertEqual(len(visible),24)
    self.assertEqual(visible[0].caption,"Private restore");self.assertEqual(visible[0].value,t(-3))
    self.assertIn("full media",visible[0].detail)
    self.assertEqual(visible[1].caption,"Repository check");self.assertIn("not full media",visible[1].detail)
    self.assertEqual(visible[2].caption,"Offsite upload")
    self.assertEqual(visible[3].caption,"Local backup")
 def test_old_report_cache_and_malformed_history_do_not_publish_unvalidated_entries(self):
    work=self.home/"work";work.mkdir(mode=0o700)
    doc=o.observe([self.ev(self.cap,-7290),self.ev(self.upl,-100)],NOW)
    legacy=o.older_report(doc,entries=False)
    atomic_json(work/o.LEGACY_CACHE,legacy)
    res=o.cached(self.home,NOW)
    self.assertEqual(res["history"]["entries"],[]);self.assertEqual(res["history"]["capture_count"],1)
    for mutate in (lambda r:r.update(state="secret-label"),lambda r:r.update(kind="secret-action"),
                   lambda r:r.update(kind="backup",state="private-data-verified"),
                   lambda r:r.update(at_utc=t(100)),lambda r:r.update(full_media=1),
                   lambda r:r.update(hidden_path="/private/host"),lambda r:r.update(at_utc="secret-date")):
        bad=copy.deepcopy(doc);mutate(bad["history"]["entries"][0]);atomic_json(work/o.CACHE,bad)
        self.assertEqual(o.cached(self.home,NOW)["state"],"unknown")
        self.assertEqual(o.cached(self.home,NOW)["history"]["entries"],[])
    bad=copy.deepcopy(doc);bad["history"]["entries"]*=13;atomic_json(work/o.CACHE,bad)
    self.assertEqual(o.cached(self.home,NOW)["state"],"unknown")
 def test_separate_meter_gives_growth_not_provider_duration_or_authority(self):
    d={"observed_utc":t(-60),"used_bytes":4,"capacity_bytes":50,"free_bytes":43,"snapshot_count":3,"reachable":True,"complete_inventory":False,"snapshots":[]}
    v=o.observe([],NOW,provider=d,prior_samples=[{"observed_utc":t(-86400),"used_bytes":3}])
    self.assertEqual([x["used_bytes"] for x in v["usage"]["growth_samples"]],[3,4]);self.assertEqual(v["history"]["snapshot_count"],3)
    self.assertIsNone(v["rto"]["measured_seconds"])
    for delta,name in ((-5000,"storage-observation-stale"),(-60,"storage-unreachable")):
        bad=o.observe([],NOW,provider={**d,"observed_utc":t(delta),"reachable":False})
        self.assertIn(name,bad["alerts"]);self.assertIsNone(bad["usage"]["used_bytes"])
 def test_reporter_keeps_measured_growth_through_outage_without_displaying_live_capacity(self):
    from gfctl.tui.storage_offsite import _forecast, offsite_view
    conf={"run_id":self.m["run_id"]}
    w=self.home/"work";w.mkdir(mode=0o700)
    identity={"repository_id":REPO,"storage_vm_uuid":str(uuid.uuid4()),"storage_disk_uuid":str(uuid.uuid4())}
    witness={"offsite":identity,"offsite_observer_fingerprint":"A"*40,"offsite_observer_key_sha256":"a"*64}
    report={"reachable":True,"used_bytes":10,"capacity_bytes":100,"free_bytes":90,
            "snapshot_count":0,"complete_inventory":True,"snapshots":[]}
    def at(day):return NOW+timedelta(days=day)
    def observed(day,used):
        return {**report,"observed_utc":at(day).isoformat(),"used_bytes":used,"free_bytes":100-used}
    with patch.object(h,"POLICY",self.home/"unenrolled"),patch.object(h,"installed_policy",return_value=None), \
         patch.object(o,"trusted_file",side_effect=lambda *_:json.dumps(witness).encode()), \
         patch("gfctl.core.journal.connect") as journal,patch.object(o,"provider_observation") as meter:
        journal.return_value.__enter__.return_value.execute.return_value=[]
        def run(when,reading):
            meter.return_value=reading
            o.refresh(conf,self.home,when)
            return o.cached(self.home,when)
        def amounts(r):return [x["used_bytes"] for x in r["usage"]["growth_samples"]]
        for day,used in enumerate((10,20,30)):
            d=run(at(day),observed(day,used))
        self.assertIn("~",_forecast(d["usage"],d["state"]))
        for when,reading,expected in ((at(2)+timedelta(minutes=1),{**observed(2,30),"reachable":False},"unreachable"),
                                      (at(2)+timedelta(hours=2),observed(2,30),"stale"),
                                      (at(3),None,"unknown")):
            d=run(when,reading)
            self.assertEqual(d["availability"]["state"],expected)
            self.assertEqual(amounts(d),[10,20,30])
            self.assertTrue(all(d["usage"][f] is None for f in ("used_bytes","free_bytes","capacity_bytes")))
            self.assertEqual(_forecast(d["usage"],d["state"]),"Unavailable")
        meter.side_effect=Blocked("invalid independent report")
        o.refresh(conf,self.home,at(3));d=o.cached(self.home,at(3))
        self.assertEqual(d["state"],"blocked");self.assertEqual(amounts(d),[10,20,30])
        self.assertIsNone(d["usage"]["used_bytes"]);self.assertEqual(_forecast(d["usage"],d["state"]),"Unavailable")
        meter.side_effect=None
        d=run(at(4),observed(4,40))
        self.assertEqual(amounts(d),[10,20,30,40]);self.assertEqual(d["usage"]["used_bytes"],40)
        self.assertIn("~",_forecast(d["usage"],d["state"]))
        # A stopped reporter must not make the last measurement look live.
        stale=o.cached(self.home,at(4)+timedelta(seconds=901))
        self.assertEqual(stale["state"],"stale");self.assertEqual(stale["availability"]["state"],"stale")
        self.assertEqual(amounts(stale),[10,20,30,40]);self.assertIsNotNone(stale["usage"]["observed_utc"])
        self.assertTrue(all(stale["usage"][f] is None for f in ("used_bytes","free_bytes","capacity_bytes")))
        self.assertEqual(_forecast(stale["usage"],stale["state"]),"Unavailable")
        rows={r.key:r for r in offsite_view(stale,"Offsite Storage","lab-a").rows}
        self.assertEqual(rows["offsite-used_bytes"].value,"Unknown")
        self.assertEqual(rows["offsite-free_bytes"].value,"Unknown")
        self.assertEqual(rows["offsite-forecast"].value,"Unavailable")
        history=offsite_view(stale,"Backup History","lab-a").rows
        self.assertEqual([r.value for r in history if r.key.startswith("offsite-growth-")],["10 B","20 B","30 B","40 B"])
        self.assertEqual(o.cached(self.home,at(4),require_fresh=False)["usage"]["used_bytes"],40)
        # Re-enrolling another destination in the same workspace must not merge unrelated usage.
        witness["offsite"]={**identity,"storage_disk_uuid":str(uuid.uuid4())}
        d=run(at(5),observed(5,9))
        self.assertEqual(amounts(d),[9]);self.assertEqual(_forecast(d["usage"],d["state"]),"Unavailable")
        self.assertEqual(amounts(run(at(37),None)),[])
        # A malformed *local* sample must not mask a newly verified independent reading.
        record=json.loads((w/o.GROWTH).read_bytes());record["samples"]=[{"used_bytes":7,"observed_utc":None}]
        atomic_json(w/o.GROWTH,record)
        self.assertEqual(amounts(run(at(38),observed(38,12))),[12])
 def test_independent_signed_observer_can_supply_B_data_RTO_without_claiming_cutover(self):
    report={"reachable":True,"observed_utc":t(-1),"used_bytes":42,"capacity_bytes":1024,"free_bytes":950,
     "snapshot_count":1,"complete_inventory":True,"snapshots":[{"snapshot":SID,"captured_at":t(-89),"verified":True,"restore_tested":True,"held":False}],
     "private_drill":{"snapshot":SID,"completed_utc":t(-10),"duration_seconds":3.4,"scope":"new-private-data-destination","full_media":True,
                      "independent_key_used":True,"source_unavailable":True},
     "credential_exercise":{"scope":"isolated-sftp-broker-canary","completed_utc":t(-11),"reader_new_file_refused":True,"producer_raw_sftp_absent":True,
                      "producer_overwrite_refused":True,"producer_delete_absent_canary_refused":True}}
    d=o.observe([],NOW,provider=report)
    self.assertEqual(d["availability"]["state"],"reachable");self.assertEqual(d["verification"]["last_private_restore_utc"],t(-10))
    self.assertEqual(d["rto"],{"scope":"private-data-restore","measured_seconds":3.4});self.assertIsNone(d["verification"]["independent_read_credentials"])
    self.assertIsNone(d["verification"]["writer_cannot_delete"]);self.assertFalse(d["source"]["physical_offsite_verified"])
    bad=copy.deepcopy(report);bad["private_drill"]["snapshot"]="9"*64
    with self.assertRaises(Blocked):o.observe([],NOW,provider=bad)
    bad=copy.deepcopy(report);bad["private_drill"]["scope"]="production_rto"
    with self.assertRaises(Blocked):o.observe([],NOW,provider=bad)
 def test_public_read_is_cache_only_fixed_shape_or_safe_unknown(self):
    root=self.home;w=root/"work";w.mkdir(mode=0o700)
    data=o.observe([self.ev(self.cap,-7290),self.ev(self.upl,-100)],NOW,scheduled=True)
    atomic_json(w/o.CACHE,data)
    eng=object.__new__(DurableService);eng.root=root;eng.permit=lambda uid:None
    with patch.object(o,"provider_observation",side_effect=AssertionError("viewer must not probe")),patch("gfctl.core.journal.connect",side_effect=AssertionError("viewer must not scan")):
        with patch("gfctl.adapters.offsite_observations.datetime",wraps=datetime) as tm:
            tm.now.return_value=NOW
            result=channel.dispatch(eng,{"protocol":PROTOCOL,"verb":"offsite-observations","payload":{}},5,{5})
            self.assertEqual(result,data)
    self.assertEqual(o.cached(root,NOW+timedelta(seconds=1000))["state"],"stale")
    with self.assertRaises(Blocked):channel.dispatch(eng,{"protocol":PROTOCOL,"verb":"offsite-observations","payload":{"host":"foreign"}},5,{5})
    atomic_json(w/o.CACHE,{**data,"secret":"no-leak"})
    self.assertNotIn("no-leak",json.dumps(o.cached(root,NOW)));self.assertEqual(o.cached(root,NOW)["state"],"unknown")
if __name__=="__main__":unittest.main()
