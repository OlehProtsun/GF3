"""LAB-lane evidence contracts, real distinct signatures. Not a real native VM rehearsal."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"lab/single_host"))
if sys.platform=="linux":
    import fcntl
    import qualification as q
    import hosted
    import hosted_managed_lifecycle as lab


@unittest.skipUnless(sys.platform=="linux","Linux single-host qualification only")
class Contracts(unittest.TestCase):
    def setUp(self):
        self.grant={"verb":"arm-terminal","action":"v2-lifecycle-pair","request":"e"*32,
                    "programs_sha256":"a"*64,"vm_uuid":"11111111-2222-3333-4444-555555555555",
                    "machine_sha256":"b"*64,"boot_sha256":"c"*64,"issued":100,"expires":160,"basis_sha256":"d"*64}
    def test_exact_distinct_subrequests_for_fixed_disposable_actions(self):
        r=lab.binding(self.grant)
        self.assertEqual(r["actions"],["app-stop","app-start"])
        self.assertEqual(r["release"],lab.CLOSED)
        self.assertFalse(r["production_authorized"]);self.assertFalse(r["canonical_ci_authorized"])
        self.assertNotEqual(r["requests"]["app-stop"],r["requests"]["app-start"])
        self.assertNotEqual(lab.sid("f"*32,"app-stop"),r["requests"]["app-stop"])
        for bad in (dict(action="v1-backup"),dict(verb="operation"),dict(action="app-stop")):
            with self.assertRaises(ValueError):lab.binding({**self.grant,**bad})
    @unittest.skipUnless(Path("/usr/bin/openssl").is_file() and hasattr(os,"memfd_create") and sys.platform=="linux" and hasattr(fcntl,"F_ADD_SEALS"),"requires actual Linux OpenSSL")
    def test_independent_lifecycle_signature_cannot_cover_changed_lease_other_role_or_release_operation(self):
        path=Path(self.enterContext(tempfile.TemporaryDirectory()));keys={}
        for name in ("owner","hyp","passive","lifecycle"):
            hosted.checked("/usr/bin/openssl","genpkey","-algorithm","ED25519","-out",path/name)
            keys[name]=hosted.checked("/usr/bin/openssl","pkey","-in",path/name,"-pubout")
        sig=hosted.lab_sign(path,"lifecycle",q.canon(lab.binding(self.grant)))
        with patch.object(q,"read",side_effect=lambda p,_:keys["lifecycle"] if p==q.KEYS/"managed-lifecycle.pem" else None):
            def valid(g=self.grant, owner="owner", pair=("hyp","passive"),s=sig):
                return lab.validate_role(g,keys[owner],[keys[k] for k in pair],s)
            valid()
            for f in (lambda:valid({**self.grant,"action":"v2-lifecycle-restart"}),lambda:valid({**self.grant,"expires":161}),
                      lambda:valid({**self.grant,"verb":"apply"}),lambda:valid({**self.grant,"request":"1"*32}),
                      lambda:valid(owner="lifecycle"),lambda:valid(pair=("hyp","lifecycle")),
                      lambda:valid(s=hosted.lab_sign(path,"passive",q.canon(lab.binding(self.grant))))):
                with self.assertRaises(ValueError):f()

    def test_compose_alias_resolves_only_the_exact_external_volume_and_preserves_every_bind_option(self):
        v="gf3-analogue-deadbeef"
        for k in (v,"gf3-data"):
            cfg={"services":{"gf3-app":{"volumes":[{"type":"volume","source":k,"target":"/data"},
                {"type":"bind","source":"/a","target":"/b","bind":{"create_host_path":True}}]},"nginx":{}},
                "volumes":{k:{"external":True,"name":v}}}
            result=lab.compose_for_volume(q.canon(cfg),v)
            self.assertEqual(result["services"]["gf3-app"]["volumes"][0]["source"],v)
            self.assertEqual(result["services"]["gf3-app"]["volumes"][1:],cfg["services"]["gf3-app"]["volumes"][1:])
            for override in ({"external":False,"name":v},{"external":True,"name":"different"}):
                cfg["volumes"][k]=override
                with self.assertRaises(ValueError):lab.compose_for_volume(q.canon(cfg),v)
        with self.assertRaises(ValueError):lab.parsed('{"services":{},"services":{}}')

    def test_healthy_running_or_stopped_network_cannot_hide_a_third_peer_or_extra_nginx_uplink(self):
        from gfctl.core.lab import Blocked
        ap,ng,aid,nid,n1,n2,eid=["a"*64,"b"*64,"c"*64,"d"*64,"e"*64,"f"*64,"1"*64]
        def peer(net,endpoint,ip):return {"NetworkID":net,"EndpointID":endpoint,"IPAddress":ip}
        app={"Id":ap,"NetworkSettings":{"Networks":{lab.INNER:peer(n1,aid,"172.29.4.3")}},"HostConfig":{"NetworkMode":lab.INNER}}
        nginx={"Id":ng,"NetworkSettings":{"Networks":{lab.INNER:peer(n1,nid,"172.29.4.2"),lab.EDGE:peer(n2,eid,"172.29.77.2")},
                         "Ports":{"443/tcp":[{"HostIp":"127.0.0.1","HostPort":"18443"}]}}}
        outer={"Name":lab.EDGE,"Id":n2,"Driver":"bridge","Internal":False,"Containers":{ng:{"EndpointID":eid}},
               "Options":{"com.docker.network.bridge.enable_ip_masquerade":"false"},"IPAM":{"Config":[{"Subnet":"172.29.77.0/29"}]}}
        inner={"Name":lab.INNER,"Id":n1,"Internal":True,"Driver":"bridge",
               "Containers":{ap:{"EndpointID":aid},ng:{"EndpointID":nid}},"IPAM":{"Config":[{"Subnet":"172.29.4.0/24"}]}}
        with patch.object(lab,"docker",side_effect=lambda _,n:{lab.INNER:inner,lab.EDGE:outer}[n]):
            h=lab.network(app,nginx,True)
            self.assertEqual(h[0],n1)
            del inner["Containers"][ap]
            app["NetworkSettings"]["Networks"][lab.INNER]=peer("","","")
            self.assertEqual(lab.network(app,nginx,False),h)
            outer["Containers"]["2"*64]={}
            with self.assertRaises(ValueError):lab.network(app,nginx,False)
            del outer["Containers"]["2"*64]
            nginx["NetworkSettings"]["Networks"]["hidden"]=peer(n1,aid,"172.29.4.7")
            with self.assertRaises(ValueError):lab.network(app,nginx,False)
            del nginx["NetworkSettings"]["Networks"]["hidden"]
            inner["Containers"]["3"*64]={}
            with self.assertRaises(Blocked):lab.network(app,nginx,False)


if __name__=="__main__":unittest.main()
