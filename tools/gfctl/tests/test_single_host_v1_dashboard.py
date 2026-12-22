"""Disposable dashboard contract components; the genuine SSH/TUI path is a separate hosted test."""
import os
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SRC=Path(__file__).resolve().parents[1]/"lab/single_host"
sys.path.insert(0,str(SRC))
import hosted_dashboard as controller
import hosted_dashboard_guest as viewer
import qualification as q

NOW=1797946000


def grant():
    ident={"machine":"1"*64,"boot_id":"01000000-0000-0000-0000-000000000001","vm_uuid":"01000000-0000-0000-0000-000000000002",
        "hostname":"gf3ev-adoption-ce12bf39","inventory_sha256":"2"*64}
    return {**ident,"kind":viewer.KIND,"scope":viewer.SCOPE,"bundle_sha256":q.BUNDLE,"generation":"gen-"+"3"*64,"reader_uid":viewer.UID,
         "reader_key_sha256":"4"*64,"issued":NOW-1,"expires":NOW+90,"production_authorized":False,"mutation_authorized":False},ident


class DashboardAdmission(unittest.TestCase):
    def test_exact_disposable_ticket_and_no_promoted_or_ambiguous_binding(self):
        w,ident=grant();self.assertEqual(w,viewer.require_claim(w,ident,viewer.UID,"4"*64,NOW))
        for field,v in (("production_authorized",True),("mutation_authorized",True),("scope","production"),("expires",NOW-1),
                        ("reader_uid",1000),("generation","current"),("hostname","gf-prod-01"),("bundle_sha256","0"*64)):
            with self.subTest(field=field),self.assertRaisesRegex(ValueError,"unbound-synthetic-dashboard-grant"):
                viewer.require_claim({**w,field:v},ident,viewer.UID,"4"*64,NOW)
        with self.assertRaises(ValueError):viewer.require_claim(w,{**ident,"boot_id":ident["vm_uuid"]},viewer.UID,"4"*64,NOW)
        with self.assertRaises(ValueError):viewer.require_claim(w,ident,viewer.UID,"5"*64,NOW)
    def test_exact_read_only_openssh_destination_no_direct_generic_transport(self):
        pf={"port":54911,"guest_address":"192.0.2.15","egress_denied":True,"shared_mounts":0};p=Path("/synthetic")
        args=controller.ssh_base(pf,p,p,tty=True)
        self.assertIn("-tt",args);self.assertEqual(args[-1],viewer.ROLE+"@127.0.0.1")
        self.assertIn("-oIdentityAgent=none",args);self.assertIn("-oStrictHostKeyChecking=yes",args)
        with self.assertRaises(ValueError):controller.ssh_base({**pf,"egress_denied":False},p,p,tty=True)
    def test_stock_volume_parser_receives_only_exact_existing_synthetic_volume(self):
        name="gf3-analogue-ce12bf39";data=Path("/var/lib/docker/volumes")/name/"_data"
        parse=lambda line,n:(n,line.split("|")[-1])
        good=lambda mount:SimpleNamespace(DOCKER=["docker"],FMT="fixed",APP="a",NGINX="p",parse_container=parse,
            run=lambda *_a,**_k:"1|2|3|4|5|6|"+mount+"\n1|2|3|4|5|6|\n")
        self.assertEqual(viewer.mount_inventory(good(f"volume,{name},{data},true;"),data,name)[0],("a",f"volume,gf3-data,{data},true;"))
        with self.assertRaisesRegex(ValueError,"unexpected-incumbent"):
            viewer.mount_inventory(good(f"volume,other,{data},true;"),data,name)
    def test_wrong_host_fixture_entry_refuses_before_writing(self):
        p=subprocess.run([sys.executable,"-I","-S","-B",str(SRC/"hosted_dashboard_guest.py"),"admin"],
           input=b"{}",capture_output=True,timeout=8)
        self.assertEqual(p.returncode,3);self.assertIn(b"LAB_DASHBOARD_BLOCKED",p.stdout)


class NativeFixtureTLS(unittest.TestCase):
    @unittest.skipUnless(os.getenv("GFCTL_TEST_PRIVATE_LOOPBACK")=="1" and Path("/usr/bin/openssl").exists(),"run in a private loopback-only netns")
    def test_same_tls_code_reads_real_https_db_health_and_rejects_wrong_ca(self):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*a):pass
            def do_GET(self):
                b=b'{"status":"ok","canConnect":true}'
                self.assertion=self.path=="/api/health" and self.headers.get("Host")=="gf3-v1-lab.invalid"
                self.send_response(200 if self.assertion else 404);self.send_header("Content-Length",str(len(b)));self.end_headers();self.wfile.write(b)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            def cert(tag,host):
                c=p/(tag+".pem");k=p/(tag+".key")
                subprocess.run(["/usr/bin/openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","1","-subj","/CN="+host,
                    "-addext","subjectAltName=DNS:"+host,"-keyout",str(k),"-out",str(c)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=15)
                return c,k
            local,key=cert("ok","gf3-v1-lab.invalid");wrong,_=cert("wrong","not-the-lab.invalid")
            server=HTTPServer(("127.0.0.1",18443),Handler)
            ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.load_cert_chain(local,key);server.socket=ctx.wrap_socket(server.socket,server_side=True)
            runner=threading.Thread(target=server.serve_forever,daemon=True);runner.start()
            try:
                # Stub only the fixture-file permission check in the unprivileged namespace; TLS validation is genuine.
                with patch.object(viewer.q,"read",side_effect=lambda path,cap:path.read_bytes()):
                    result=viewer.tls_health(local,__import__("time").time(),lambda v,t:v)
                    self.assertEqual({k:result[k] for k in ("https_reachable","private_health","gf3_db_health")},{k:"ok" for k in ("https_reachable","private_health","gf3_db_health")})
                    with self.assertRaises(ssl.SSLCertVerificationError):viewer.tls_health(wrong,__import__("time").time(),lambda v,t:v)
            finally:server.shutdown();server.server_close();runner.join(timeout=3)


if __name__=="__main__":unittest.main()
