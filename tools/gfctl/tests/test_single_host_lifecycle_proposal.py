"""Existing signed startup -> strictly unsigned /2 proposal -> distinct /2 endorsement.
All identities and keys below are ephemeral fixtures, not a production publisher.
"""
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch, Mock

if sys.platform=="linux":
    from gfctl.adapters import single_host_lifecycle_admission as a
    from gfctl.adapters import single_host_lifecycle_proposal as p
    from gfctl.adapters import single_host_lifecycle_workload as w
    from gfctl.core.lab import Blocked
    import test_single_host_lifecycle_workload as fixture
    MID=fixture.MID
    from gfctl.core import migrations as ef


@unittest.skipUnless(sys.platform=="linux" and shutil.which("ssh-keygen"),"Linux/OpenSSH synthetic fixture")
class Proposals(unittest.TestCase):
    def setUp(self):
        # Use the same typed CI/catalog/OCI as the independently tested stock signature verifier.
        self.s=fixture.Source("test_existing_signature_checks_exact_canonical_release_and_compiled_history")
        self.s.setUp();self.addCleanup(self.s.doCleanups)
        old=self.s.q;im=self.s.image
        self.local={k:old[k] for k in p.LOCAL}
        self.startup={"kind":"gf3-startup-observed-qualification/1","before":"0"*40,"target":im["release"],
            "before_schema":"1"*64,"expected_schema":old["schema_sha256"],
            "before_history":"8"*64,"expected_history":ef.history_stamp([MID]),"normal":"observed-existing-enrolled-volume-verify-only",
            "release_tree":old["source_tree"],"platform_digest":im["platform_digest"],"config_digest":im["config_digest"],
            "release_image_id":im["runtime_image_id"],"id_semantics":im["id_semantics"],"rootfs_sha256":im["rootfs_chain_sha256"][7:]}
        self.public=self.s.key.with_suffix(".pub").read_bytes().split()[1]
        self.startupkey=(a.STARTUP_PRINCIPAL+' namespaces="'+a.STARTUP_NS+'" ssh-ed25519 ').encode()+self.public+b"\n"
        self.now=20000*86400+1234
        self.static={n:self.s.files[n] for n in p.INPUTS}
    def sign(self,raw,namespace):
        return subprocess.run(["/usr/bin/ssh-keygen","-q","-Y","sign","-n",namespace,"-f",str(self.s.key),"-"],
            input=raw,stdout=subprocess.PIPE,check=True).stdout
    def load(self,*,body=None,ns=None):
        d=self.startup if body is None else body;raw=w.stock.canonical(d)+b"\n"
        inputs={a.STARTUP/"qualification.json":raw,a.STARTUP/"qualification.json.sig":self.sign(raw,ns or a.STARTUP_NS),
                a.STARTUP_KEY:self.startupkey}
        with patch.object(a,"trusted_file",side_effect=lambda name,_:inputs[name]):
            return a.startup_record(self.s.publisher)
    def test_strict_real_two_namespace_roundtrip_and_deterministic_unsigned_result(self):
        d,im,mark=self.load();self.assertEqual(d,self.startup);self.assertEqual(im,self.s.image)
        self.assertRegex(d["rootfs_sha256"],r"^[a-f0-9]{64}$")
        doc,history,_,_=p.assemble(self.now,self.local,d,im,self.static)
        again=p.assemble(self.now+1,self.local,d,im,self.static)[0]
        self.assertEqual(doc,again);self.assertEqual(history,ef.history_stamp([MID]))
        answer=p.render(doc,mark);wire=w.stock.canonical(doc)+b"\n"
        self.assertEqual(w.sha(wire),answer["source_sha256"])
        self.assertFalse(any(answer[k] for k in ("placed","signed","write_authorized","lifecycle_request_created")))
        files={**self.static,"source.json":wire,"source.json.sig":self.sign(wire,a.STARTUP_NS)}
        get=lambda: w._signed_source(self.local["control_review"],blob=lambda n,_:files[n],key=self.s.trust,
                                     publisher=self.s.publisher,now=self.now,spec=a.SPEC)
        with self.assertRaises(Blocked):get()  # startup purpose is not the /2 purpose
        files["source.json.sig"]=self.sign(wire,w.NS)
        self.assertEqual(get()[:2],(doc,history))
        # Calculated on a different physical container => exact new /2 signature.
        replaced={**self.local,"container":"7"*64}
        newer=p.assemble(self.now,replaced,d,im,self.static)[0]
        files["source.json"]=w.stock.canonical(newer)+b"\n"
        with self.assertRaises(Blocked):get()
        for change in ({"rootfs_sha256":"sha256:"+d["rootfs_sha256"]},{"target":"z"*40}):
            with self.assertRaises(Blocked):self.load(body={**d,**change})
        with self.assertRaises(Blocked):self.load(ns=w.NS)
        with patch.object(a,"startup_record",return_value=(d,im,mark)):
            self.assertEqual(a.startup_qualification(doc,history,self.s.publisher),mark)
            for k,val in (("schema_sha256","7"*64),("image",{**im,"rootfs_chain_sha256":"sha256:"+"7"*64})):
                with self.assertRaises(Blocked):a.startup_qualification({**doc,k:val},history,self.s.publisher)

    def test_will_not_authorize_local_changed_history_oci_wrong_scope_or_failed_latest_ci(self):
        d,im,_=self.load()
        for raw in ({**self.static,"configuration.json":self.static["configuration.json"]+b" "},
                    {**self.static,"ci-proof.json":w.stock.canonical({**self.s.ci,"ref":"refs/heads/codex/gf3-proof"})},
                    {**self.static,"ci-proof.json":w.stock.canonical({**self.s.ci,"latest":False})},
                    {**self.static,"ci-proof.json":w.stock.canonical({**self.s.ci,"event":"workflow_dispatch"})},
                    {**self.static,"compiled-ef.json":w.stock.canonical({**self.s.catalog,"hasRuntimeSeed":True})}):
            with self.assertRaises(Blocked):p.assemble(self.now,self.local,d,im,raw)
        with self.assertRaises(Blocked):p.assemble(self.now,self.local,{**d,"expected_history":"8"*64},im,self.static)
    def collector_fixture(self,*,project_data=True):
        # The external qualification + both distinct signer roles are real; daemon,
        # PROC, systemd and flocks are explicit projections in this unit test, not a VM report.
        from contextlib import nullcontext
        ct=Mock();ct.app_locks.return_value=nullcontext((12,13))
        ct.load.return_value={"owner":"v2","active":None,"review":self.local["control_review"]}
        boot="11111111-2222-3333-4444-555555555555";ct.boot_id.return_value=boot;ct.current_v2_ingress.return_value="c"*64
        cur={"boot":boot,"container":self.local["container"],"image":self.s.image["runtime_image_id"],
             "revision":self.s.image["release"],"db_dev":1,"db_ino":2,"state":"running"}
        raw=w.stock.canonical(self.startup)+b"\n";key=self.startupkey
        records={a.STARTUP_KEY:key,a.STARTUP/"qualification.json":raw,
                 a.STARTUP/"qualification.json.sig":self.sign(raw,a.STARTUP_NS),w.TRUST:self.s.trust,w.PUBLISHER:self.s.publisher,
                 **{a.SOURCE/n:b for n,b in self.static.items()}}
        read=lambda n,_:records[n]
        chain=["sha256:"+"1"*64];im=self.s.image
        projection=[im["runtime_image_id"],"linux","amd64","layers",chain,im["release"],["gf3-app@"+im["platform_digest"]],None]
        physical=(ef.history_stamp([MID]),self.startup["expected_schema"])
        self.enterContext(patch.object(w.stock,"root_terminal"))
        self.enterContext(patch.object(p.backup,"open_controller",return_value=ct))
        self.enterContext(patch.object(p,"trusted_file",side_effect=read))
        self.enterContext(patch.object(a,"trusted_file",side_effect=read))
        self.enterContext(patch.object(p,"_local",return_value=self.local))
        view=self.enterContext(patch.object(w.native,"read_current",return_value=cur))
        self.enterContext(patch.object(w.images,"_projection",return_value=projection))
        self.enterContext(patch.object(a,"runtime",return_value={"pid":42}))
        owners=schema=None
        if project_data:
            self.enterContext(patch.object(w,"_data_nodes",return_value={w.DB:(1,2)}))
            owners=self.enterContext(patch.object(w,"_writer_probe",return_value=[cur["container"]]))
            schema=self.enterContext(patch.object(w,"_ro_schema",return_value=physical))
        return ct,cur,records,view,owners,schema,physical,im

    def test_collect_brackets_independent_views_without_writing_or_creating_request(self):
        ct,cur,_,view,owners,schema,physical,im=self.collector_fixture()
        proposal=p.collect()
        self.assertEqual(proposal["result"],p.RESULT);self.assertEqual(proposal["source"]["image"],im)
        self.assertEqual(ct._app_locks_held.call_count,2);self.assertEqual(owners.call_count,2)
        for obj,changed in ((schema,("9"*64,physical[1])),(owners,[]),(view,{**cur,"container":"9"*64})):
            if obj is view:obj.side_effect=[cur,changed]
            else:obj.return_value=changed
            with self.assertRaises(Blocked):p.collect()
            obj.side_effect=None
            if obj is schema:schema.return_value=physical
            if obj is owners:owners.return_value=[cur["container"]]
        self.assertFalse(ct.app_begin.called or ct.app_effect.called or ct.app_finish.called)

    def test_stopped_renewal_needs_authentic_historical_endorsement_matched_stop_and_fresh_external_signature(self):
        # Actual OpenSSH signatures. Kernel no-holder and Docker are projected for this routing test;
        # lifecycle_stopped_witness independently exercises kernel/seal + late committed SQLite/GIF.
        ct,cur,records,_,owners,_,physical,im=self.collector_fixture()
        self.enterContext(patch.object(p.time,"time",return_value=self.now))
        cur["state"]="exited"
        doc=p.assemble(self.now,self.local,self.startup,im,self.static)[0]
        expired={**doc,"issued":self.now-10*p.DAY,"expires":self.now-2*p.DAY}
        def put(obj,namespace=w.NS):
            wire=w.stock.canonical(obj)+b"\n";records[a.SOURCE/"source.json"]=wire
            records[a.SOURCE/"source.json.sig"]=self.sign(wire,namespace);return wire
        wire=put(expired)
        def as_grant():
            return w._signed_source(self.local["control_review"],blob=lambda n,_:records[a.SOURCE/n],
                        key=self.s.trust,publisher=self.s.publisher,now=self.now,spec=a.SPEC)
        with self.assertRaises(Blocked):as_grant()
        rid="a"*32; seal="c"*64; sig="f"*64
        root=ct.load.return_value
        row={"action":"app-stop","status":"lifecycle-completed","approval":sig,"generation":1,
             "result_sha256":a.control.stop_receipt(rid,sig,seal)}
        root.update(generation=1,requests={rid:row})
        physical_read=self.enterContext(patch.object(a,"stopped_data",return_value=(*physical,seal)))
        answer=p.collect()
        self.assertEqual(answer["basis"],"completed-v2-stop")
        self.assertEqual(answer["stopped_evidence"],{"stop_request":rid,"data_and_runtime_seal_sha256":seal,
                     "previous_source_sha256":w.sha(wire),"clean_exit_and_no_holders":True})
        self.assertEqual(answer["source"],doc);self.assertFalse(any(answer[k] for k in ("placed","signed","write_authorized","lifecycle_request_created")))
        with self.assertRaises(Blocked):as_grant()  # zero expiry change on disk; unsigned report isn't authorization
        put(expired,a.STARTUP_NS)
        with self.assertRaises(Blocked):p.collect()
        for bad in ({"container":"4"*64},{"ci_run":False},{"expires":self.now+100*p.DAY},
                    {"issued":self.now+p.DAY,"expires":self.now+2*p.DAY},{"write_authorized":True}):
            put({**expired,**bad})
            with self.assertRaises(Blocked):p.collect()
        put(expired)
        for absent in ({},{rid:{**row,"status":"live-intent"}},{rid:{**row,"generation":2}},
                       {rid:{**row,"action":"app-restart"}},{rid:{**row,"result_sha256":"0"*64}}):
            root["requests"]=absent
            with self.assertRaises(Blocked):p.collect()
        rid2="4"*32
        root["requests"]={rid:row,rid2:{**row,"result_sha256":a.control.stop_receipt(rid2,sig,seal)}}
        with self.assertRaises(Blocked):p.collect()
        root["requests"]={rid:row}
        for drift in (("9"*64,physical[1],seal),(physical[0],"0"*64,seal),(*physical,"e"*64)):
            physical_read.return_value=drift
            with self.assertRaises(Blocked):p.collect()
        physical_read.side_effect=[(*physical,seal),(*physical,"e"*64)]
        with self.assertRaises(Blocked):p.collect()  # physical data changed during the independent readback
        physical_read.side_effect=Blocked("held writer, corrupt image or unavailable RO mirror")
        with self.assertRaises(Blocked):p.collect()
        owners.assert_not_called();self.assertFalse(ct.app_begin.called or ct.app_effect.called or ct.app_finish.called)
        put(answer["source"]);self.assertEqual(as_grant()[0],answer["source"])  # only a NEW /2 signature re-qualifies these bytes
        self.assertFalse(as_grant()[0]["write_authorized"])

    def test_real_signed_near_expiry_denies_before_any_container_or_disk_effect(self):
        ct,cur,records,_,_,_,_,im=self.collector_fixture()
        self.enterContext(patch.object(p.time,"time",return_value=self.now))
        self.enterContext(patch.object(a.os,"geteuid",return_value=0));self.enterContext(patch.object(a.os,"getuid",return_value=0))
        state=ct.load.return_value
        self.enterContext(patch.object(a,"state_binding",return_value=state))
        init=self.enterContext(patch.object(a,"startup_qualification"));runtime=self.enterContext(patch.object(a,"runtime"))
        doc=p.assemble(self.now,self.local,self.startup,im,self.static)[0]
        wire=w.stock.canonical({**doc,"expires":self.now+a.STOP_RESERVE-1})+b"\n"
        records[a.SOURCE/"source.json"]=wire;records[a.SOURCE/"source.json.sig"]=self.sign(wire,w.NS)
        with self.assertRaises(a.control.RenewBeforeStop):
            a.read_managed_workload(ct,{"action":"stop"},cur,"before",fds=(12,13))
        init.assert_not_called();runtime.assert_not_called()
        self.assertFalse(ct.app_begin.called or ct.app_effect.called or ct.app_finish.called)

    def test_expiring_stock_role_reserves_thirty_minutes_before_stop_only(self):
        reserve=a.STOP_RESERVE
        self.assertEqual(reserve,1800)
        a.check_stop_window({"action":"stop"},"before",self.now+reserve,self.now)
        with self.assertRaises(Blocked):a.check_stop_window({"action":"stop"},"before",self.now+reserve-1,self.now)
        for op,phase in (("stop","after"),("start","before"),("restart","before")):
            a.check_stop_window({"action":op},phase,self.now+1,self.now)

    def test_known_but_cli_only_control_is_a_typed_denial_not_a_process_exit(self):
        raw=b"raise SystemExit(4)\n"
        review=w.stock.canonical({"sha256":{"control":w.sha(raw)}})
        seen=[]
        def fixed(path,_):
            seen.append(path);return {w.stock.REVIEW:review,w.stock.GATE:raw}[path]
        with patch.object(w.stock,"verify_tools"),patch.object(p.backup,"trusted_file",side_effect=fixed):
            with self.assertRaises(Blocked):
                p.backup.open_controller()
        self.assertEqual(seen,[w.stock.REVIEW,w.stock.GATE])  # no alternate path nor command

    def test_v1_busy_or_unsigned_operator_fails_before_reads_or_proposals(self):
        from contextlib import nullcontext
        ct=Mock();ct.app_locks.return_value=nullcontext((12,13))
        with patch.object(w.stock,"root_terminal"),patch.object(p.backup,"open_controller",return_value=ct),\
             patch.object(p,"_authority") as source,patch.object(w.native,"read_current") as current:
            for owner,active in (("v1",None),("v2","a"*32)):
                ct.load.return_value={"owner":owner,"active":active}
                with self.assertRaises(Blocked):p.collect()
            ct.current_v2_ingress.assert_not_called();source.assert_not_called();current.assert_not_called()
            self.assertFalse(ct.app_begin.called or ct.app_effect.called or ct.app_finish.called)


if __name__=="__main__":unittest.main()
