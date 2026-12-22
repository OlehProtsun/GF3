"""The CLI and installed Storage view must not overstate sampled backup permissions."""
import contextlib
import copy
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from gfctl import PROTOCOL, cli
from gfctl.adapters import channel, offsite_observations as o
from gfctl.core.lab import atomic_json
from gfctl.core.service_jobs import DurableService
from gfctl.tui.storage_offsite import offsite_view

N = datetime(2026, 2, 1, 12, tzinfo=timezone.utc)
def ts(n): return (N + timedelta(seconds=n)).isoformat()

RUN, REPO, WRITER, READER, NONCE, SNAP = "1"*32, "2"*64, "3"*64, "4"*64, "5"*32, "6"*64
VM = "d242301d-f842-4190-be84-5b06de06e3ad"
DISK = "d242301d-f842-4190-be84-5b06de06e3ae"
SCOPE = dict(run_id=RUN, repository_id=REPO, storage_vm_uuid=VM, storage_disk_uuid=DISK,
             writer_id=WRITER, reader_id=READER, canary_nonce=NONCE)
PAYLOAD = ("gfctl-disposable-access-canary-v2\n"+RUN+"\n"+REPO+"\n"+NONCE+"\n").encode("ascii")
OBJ = hashlib.sha256(PAYLOAD).hexdigest()
OLD = dict(scope="isolated-sftp-broker-canary",completed_utc=ts(-11),reader_new_file_refused=True,
           producer_raw_sftp_absent=True,producer_overwrite_refused=True,producer_delete_absent_canary_refused=True)
def proof(at=-10):
    def effect(principal, n, **result):
        return dict(principal_id=principal, object_id=OBJ, at_utc=ts(at+n), **result)
    return dict(kind="gfctl-disposable-access/2", scope=dict(SCOPE), completed_utc=ts(at),
                producer_raw_sftp_absent=True,
                created=effect(WRITER,-5,http_status=200),
                before=effect(READER,-4,sha256=OBJ),
                overwrite=effect(WRITER,-3,http_status=403),
                delete=effect(WRITER,-2,http_status=403),
                after=effect(READER,-1,sha256=OBJ),
                reader_write={**effect(READER,0,sftp_status=3), "object_id":hashlib.sha256(PAYLOAD+b"reader-create-exclusive\n").hexdigest(),
                              "before_sftp_status":2, "after_sftp_status":2})
def provider(access, *, observed=-1, drill=-10):
    s=dict(reachable=True, observed_utc=ts(observed), used_bytes=4, capacity_bytes=100, free_bytes=96,
           snapshot_count=1, complete_inventory=True, snapshots=[dict(snapshot=SNAP,captured_at=ts(-100000),verified=True,restore_tested=True,held=False)],
           kind="gfctl-storage-observer/1", **{k:SCOPE[k] for k in ("run_id","repository_id","storage_vm_uuid","storage_disk_uuid")})
    if drill is not None:
        s["private_drill"]=dict(snapshot=SNAP,reader_id=READER,completed_utc=ts(drill),duration_seconds=3.0,scope="new-private-data-destination",
                                full_media=True,independent_key_used=True,source_unavailable=True)
    s["credential_exercise"]=access
    return s

class AccessEvidence(unittest.TestCase):
    def setUp(self):
        self.home=Path(self.enterContext(tempfile.TemporaryDirectory()));self.home.chmod(0o700)
        self.work=self.home/"work";self.work.mkdir(mode=0o700)
    def cli_view(self, doc, delta=0):
        atomic_json(self.work/o.CACHE,doc)
        eng=object.__new__(DurableService);eng.root=self.home;eng.permit=lambda uid:None
        def call(verb,data=None):
            self.assertEqual(verb,"offsite-observations")
            return {"code":0,"value":channel.dispatch(eng,{"protocol":PROTOCOL,"verb":verb,"payload":data or {}},17,{17})}
        out=io.StringIO()
        with patch.object(channel,"request",side_effect=call), patch.object(o,"provider_observation",side_effect=AssertionError("viewer performed I/O")), \
             patch.object(o,"datetime",wraps=datetime) as clock, contextlib.redirect_stdout(out):
            clock.now.return_value=N+timedelta(seconds=delta)
            rc=cli.main(["offsite","observations","--service","--json"])
        self.assertIn(rc,(0,7))
        public=json.loads(out.getvalue()); rows={r.key:r for r in offsite_view(public,"Restore Verification","LAB",now=N+timedelta(seconds=delta)).rows}
        return public,rows
    def projected(self, access, *, scope=SCOPE, **kwargs):
        return o.observe([],N,provider=provider(access,**kwargs),access_scope=scope)
    def test_old_absent_object_proof_and_its_stale_view_are_unknown(self):
        # The previous public proof causes two Yes values in the exact audit reproduction.
        doc=o.observe([],N,provider=provider(OLD))
        p,rows=self.cli_view(doc)
        self.assertIsNone(p["verification"]["writer_cannot_delete"])
        self.assertIsNone(p["verification"]["independent_read_credentials"])
        self.assertEqual(rows["verify-delete"].value,"Unknown")
        p,rows=self.cli_view(doc,48*3600)
        self.assertEqual(p["state"],"stale")
        self.assertEqual((rows["verify-read"].value,rows["verify-delete"].value),("Unknown","Unknown"))
    def test_exact_48h_audit_reproduction_independently_of_positive_receipt(self):
        doc=o.observe([],N,provider=provider(OLD))
        p,rows=self.cli_view(doc,48*3600)
        self.assertEqual(p["state"],"stale")
        self.assertEqual((rows["verify-read"].value, rows["verify-delete"].value),("Unknown","Unknown"))
    def test_existing_object_exact_permission_denial_and_independent_digest_only(self):
        doc=self.projected(proof());v,rows=self.cli_view(doc)
        self.assertEqual((rows["verify-read"].value,rows["verify-delete"].value),("Yes","Yes"))
        self.assertIn("LAB",rows["verify-delete"].detail)
        self.assertEqual(rows["verify-legacy-delete"].value,"Unknown")
        self.assertIsNone(v["verification"]["legacy_writer_cannot_delete"])
        for sensitive in (WRITER,READER,REPO,OBJ,NONCE):
            self.assertNotIn(sensitive,json.dumps(v))
        samples=[
            ("different writer", lambda x:x["delete"].update(principal_id="8"*64)),
            ("self reader",lambda x:x["after"].update(principal_id=WRITER)),
            ("wrong repo",lambda x:x["scope"].update(repository_id="8"*64)),
            ("wrong site",lambda x:x["scope"].update(storage_disk_uuid=VM)),
            ("wrong run",lambda x:x["scope"].update(run_id="e"*32)),
            ("missing before", lambda x:x.pop("before")),
            ("absent", lambda x:x["delete"].update(http_status=404)),
            ("not authorized account",lambda x:x["delete"].update(http_status=401)),
            ("timeout",lambda x:x["delete"].update(http_status=None)),
            ("overwrite permitted",lambda x:x["overwrite"].update(http_status=200)),
            ("delete succeeded",lambda x:x["delete"].update(http_status=204)),
            ("different object",lambda x:x["delete"].update(object_id="a"*64)),
            ("changed after",lambda x:x["after"].update(sha256="b"*64)),
            ("mismatched chronology",lambda x:x["after"].update(at_utc=ts(-50))),
            ("future",lambda x:x.update(completed_utc=ts(1))),
            ("same invalid digests",lambda x:(x["before"].update(sha256="c"*64),x["after"].update(sha256="c"*64))),
            ("not created",lambda x:x["created"].update(http_status=403)),
            ("unknown detail",lambda x:x["before"].update(note="sensitive string")),
            ("wrong writer coverage",lambda x:x.update(producer_raw_sftp_absent=False)),
            ("SFTP not found",lambda x:x["reader_write"].update(sftp_status=2)),
            ("reader target existed",lambda x:x["reader_write"].update(before_sftp_status=0)),
            ("reader created the challenge",lambda x:x["reader_write"].update(after_sftp_status=0)),
            ("mistyped stream",lambda x:x["reader_write"].update(sftp_status=True)),
            ("too long window",lambda x:x["created"].update(at_utc=ts(-320))),
        ]
        for label,mutate in samples:
            with self.subTest(label=label):
                a=proof();mutate(a); result=self.projected(a)
                self.assertIsNone(result["verification"]["writer_cannot_delete"])
                self.assertNotIn("sensitive string",json.dumps(result))
        for scope in (None,{**SCOPE,"writer_id":"0"*64},{**SCOPE,"reader_id":WRITER},{**SCOPE,"canary_nonce":"7"*32}):
            self.assertIsNone(self.projected(proof(),scope=scope)["verification"]["writer_cannot_delete"])
        for drill_id in (None,WRITER):
            mixed=provider(proof())
            if drill_id is None:mixed["private_drill"].pop("reader_id")
            else:mixed["private_drill"]["reader_id"]=drill_id
            actual=o.observe([],N,provider=mixed,access_scope=SCOPE)["verification"]
            self.assertIsNone(actual["independent_read_credentials"]);self.assertIs(actual["writer_cannot_delete"],True)
        for key in ("run_id","repository_id","storage_vm_uuid","storage_disk_uuid"):
            altered=provider(proof());altered[key]="e"*64
            self.assertIsNone(o.observe([],N,provider=altered,access_scope=SCOPE)["verification"]["writer_cannot_delete"])
    def test_refresh_clock_cache_proof_and_provider_boundaries_are_independent(self):
        doc=self.projected(proof())
        for delta,want in ((900,True),(900.000001,None),(48*3600,None)):
            p,rows=self.cli_view(doc,delta)
            self.assertIs(p["verification"]["writer_cannot_delete"],want)
            self.assertIs(p["verification"]["independent_read_credentials"],want)
            if want is None:
                self.assertEqual(rows["verify-delete"].value,"Unknown")
                self.assertEqual(rows["verify-read"].value,"Unknown")
                self.assertIsNotNone(p["verification"]["delete_proof_utc"])
        self.assertIsNone(o.cached(self.home,N+timedelta(days=2),require_fresh=False)["verification"]["writer_cannot_delete"])
        # The receipt is fresh at refresh, then expires while the cache is only one second old.
        doc=self.projected(proof(-86399),drill=-86399)
        for delta,want in ((1,True),(1.000001,None)):
            p,rows=self.cli_view(doc,delta)
            self.assertIs(p["verification"]["writer_cannot_delete"],want)
            self.assertIs(p["verification"]["independent_read_credentials"],want)
        old_drill=self.projected(proof(),drill=-86400)
        p,rows=self.cli_view(old_drill,0.001)
        self.assertIsNone(p["verification"]["independent_read_credentials"]);self.assertIs(p["verification"]["writer_cannot_delete"],True)
        doc=self.projected(proof(-4210),observed=-4200,drill=-4210)
        p,rows=self.cli_view(doc,0.001)
        self.assertIsNone(p["verification"]["writer_cannot_delete"])
        # New separately attested observation re-establishes the live statuses.
        p,rows=self.cli_view(self.projected(proof()))
        self.assertIs(p["verification"]["writer_cannot_delete"],True)
    def test_pre_upgrade_cache_cannot_revalidate_old_truth_without_new_provenance(self):
        doc=o.observe([],N,provider=provider(OLD))
        for k in ("access_proof_scope","read_proof_utc","delete_proof_utc","legacy_writer_cannot_delete"):doc["verification"].pop(k,None)
        doc["verification"].update(independent_read_credentials=True,writer_cannot_delete=True)
        for filename in ("offsite-observations-v1.json","offsite-observations-v2.json"):
            cached=copy.deepcopy(doc)
            if "v1" in filename:cached["history"].pop("entries")
            atomic_json(self.work/filename,cached)
            p=o.cached(self.home,N)
            self.assertEqual(p["history"]["snapshot_count"],1)
            self.assertIsNone(p["verification"]["writer_cannot_delete"])
            self.assertIsNone(p["verification"]["independent_read_credentials"])
    def test_freshness_decision_never_uses_an_arbitrary_timestamp_or_legacy_positive(self):
        doc=self.projected(proof())
        for key,value in (("read_proof_utc","secret-message"),("delete_proof_utc",ts(100)),
                          ("legacy_writer_cannot_delete",True)):
            bad=copy.deepcopy(doc);bad["verification"][key]=value;atomic_json(self.work/o.CACHE,bad)
            result=o.cached(self.home,N)
            self.assertIsNone(result["verification"]["writer_cannot_delete"])
            self.assertNotIn("secret-message",json.dumps(result))
