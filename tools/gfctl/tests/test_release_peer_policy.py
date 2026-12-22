"""The broker accepts only a fresh positive answer for its own operation; the independent reader cannot apply anything."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch

from gfctl.adapters import peer_policy as p
from gfctl.adapters.release_broker import Controller
from gfctl.core.lab import Blocked

class HostPolicy(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup);root=Path(td.name)
        self.req={"nonce":"1"*32,"operation":"2"*32,"approved":"3"*64,"boot":"test-boot","stage":"preflight"}
        m={"host_id":"lab-a","scenario":"new","vm_uuid":"guest","instance":"run","installation_id":"install","volume_id":"volume",
           "db_device":2,"db_inode":11,"volume_device":2,"volume_inode":7}
        self.t={**m,"boot_id":"test-boot","set_sha256":"4"*64,"release":"a"*40,"from_release":"b"*40,"action":"deploy"}
        self.h=Mock();self.h.verify_peers.return_value={"peer_controls_verified":True}
        self.r=Mock(h=self.h,base=m,root=root,inflight=root/"latch",boot="test-boot",checksum="4"*64,slots=[{"release":"a"*40}])
        self.r.signed.return_value=m
        self.latch={"operation":self.req["operation"],"approved":self.req["approved"],"boot_id":self.r.boot,"release":"b"*40,"target":"a"*40}
        self.appr={"plan":{"target":self.t},"approval_digest":self.req["approved"]}
        self.h.doc.side_effect=lambda path:self.latch if path==self.r.inflight else self.appr
        self.enterContext(patch.object(Controller,"approval",return_value=self.appr))
        self.status=self.enterContext(patch.object(Controller,"status",return_value={"phase":"APPROVED"}))
        self.enterContext(patch("gfctl.adapters.release_broker.role"))

    def test_scoped_host_query_and_positive_response_only(self):
        out=p.serve(self.r,self.req,0);p.response(self.req,out,0.2)
        self.h.verify_peers.assert_called_once_with(self.r.signed.return_value)
        self.h.dock.assert_not_called();self.h.enrolled_writer.assert_not_called();self.h.creation.assert_not_called()
        self.status.return_value={"phase":"REPLACING_STOPPED_IMAGE"}
        grant={**self.req,"stage":"grant","nonce":"9"*32}
        p.response(grant,p.serve(self.r,grant,0),0.2)
        self.assertEqual(self.h.verify_peers.call_count,2)

    def test_unauthenticated_foreign_or_unknown_request_never_probes(self):
        for req,uid in ((self.req,27),({**self.req,"extra":True},0),({**self.req,"boot":"old"},0),
                        ({**self.req,"approved":"d"*64},0),({**self.req,"stage":"grant"},0),
                        ({**self.req,"nonce":"no"},0),({**self.req,"operation":"../x"},0)):
            with self.subTest(req=req,uid=uid),self.assertRaises(Blocked):p.serve(self.r,req,uid)
        self.r.inflight.touch()
        with self.assertRaises(Blocked):p.serve(self.r,self.req,0)
        self.r.inflight.unlink()
        self.t["volume_id"]="foreign"
        with self.assertRaises(Blocked):p.serve(self.r,self.req,0)
        self.h.verify_peers.assert_not_called()

    def test_missing_stale_denied_or_foreign_witness_fails_closed(self):
        reply={"request":dict(self.req),"peer_controls_verified":True}
        for v in (None,{},{"peer_controls_verified":False},{**reply,"peer_controls_verified":1},
                  {**reply,"extra":True},{**reply,"request":{**self.req,"nonce":"8"*32}},
                  {**reply,"request":{**self.req,"stage":"grant"}},{**reply,"request":{**self.req,"operation":"7"*32}}):
            with self.assertRaises(Blocked):p.response(self.req,v,.1)
        with self.assertRaises(Blocked):p.response(self.req,reply,46)
        for v in (None,{},{"peer_controls_verified":False},{"peer_controls_verified":1}):
            self.h.verify_peers.return_value=v
            with self.assertRaises(Blocked):p.serve(self.r,self.req,0)

    def test_physical_start_requires_original_latch_and_current_phase(self):
        self.status.return_value={"phase":"REPLACING_STOPPED_IMAGE"};self.latch["approved"]="f"*64
        with self.assertRaises(Blocked):p.serve(self.r,{**self.req,"stage":"grant"},0)
        self.h.verify_peers.assert_not_called()

if __name__=="__main__":unittest.main()
