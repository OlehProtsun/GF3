"""Opt-in regression with the exact Ubuntu LAB Docker CLI, synthetic loopback API only."""
import hashlib
import http.server
import json
import os
import re
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from gfctl.adapters import single_host_observation as source
from gfctl.core.lab import Blocked

BIN=os.getenv("GFCTL_PINNED_DOCKER_CLI")
# Ubuntu docker.io_29.1.3-0ubuntu4.1_amd64.deb: 7a77548bd669f232ec8852092623303be32c55538401ff047b4d1e0bb5ea721d.
# This is the extracted usr/bin/docker, not a local daemon or /var/run/docker.sock.
BIN_SHA="40cdaf7fd0f21089dd9e15b0c3a7dd7f2399027f010e366dac6304ae0615954a"


@unittest.skipUnless(BIN and os.getenv("GFCTL_TEST_PRIVATE_LOOPBACK")=="1",
                     "requires exact pinned Docker CLI and dedicated loopback-only network namespace")
class RealDockerFormatting(unittest.TestCase):
    def setUp(self):
        binary=Path(BIN)
        self.assertTrue(binary.is_absolute() and not binary.is_symlink() and binary.stat().st_size==31374336)
        with binary.open("rb") as f:self.assertEqual(hashlib.file_digest(f,"sha256").hexdigest(),BIN_SHA)
        self.rows={n:{"Id":x*64,"Name":"/"+n,"State":{"Status":"running"},"RestartCount":0,
            "HostConfig":{"RestartPolicy":{"Name":"unless-stopped"}},"Mounts":[]} for n,x in ((source.APP,"a"),(source.NGINX,"b"))}
        self.rows[source.APP]["State"]["Health"]={"Status":"healthy"}
        self.rows[source.APP]["Mounts"]=[{"Type":"volume","Name":"gf3-data","Source":str(source.DATA),"Destination":"/data","RW":True}]
        rows=self.rows
        class FixedRequests(http.server.BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def ping(self):
                if self.path!="/_ping": self.send_error(404);return
                self.send_response(200);self.send_header("API-Version","1.52");self.send_header("OSType","linux");self.end_headers()
            def do_HEAD(self):self.ping()
            def do_GET(self):
                if self.path=="/_ping":self.ping();return
                m=re.fullmatch(r"/v[0-9.]+/containers/([a-z0-9-]+)/json",self.path)
                if not m or m[1] not in rows:self.send_error(404);return
                body=json.dumps(rows[m[1]]).encode("ascii")
                self.send_response(200);self.send_header("Content-Type","application/json")
                self.send_header("Content-Length",str(len(body)));self.end_headers();self.wfile.write(body)
        server=http.server.HTTPServer(("127.0.0.1",0),FixedRequests)
        worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
        self.addCleanup(worker.join,3);self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        mock=patch.object(source,"DOCKER",(str(binary),"-H",f"tcp://127.0.0.1:{server.server_port}","container","inspect"))
        self.addCleanup(mock.stop);mock.start()

    def test_absent_and_explicit_null_nginx_health_are_the_only_optional_values(self):
        for explicit_null in (False,True):
            if explicit_null:self.rows[source.NGINX]["State"]["Health"]=None
            with self.subTest(explicit_null=explicit_null):
                app,nginx=source.inventory()
                self.assertEqual((app[2],app[5],nginx[2],nginx[5]),("running","healthy","running","none"))
                with patch.object(source,"volume",side_effect=Blocked("test has no Docker data mount")),patch.object(source,"tls_health",return_value={}):
                    measured=source.capture()
                self.assertEqual(measured["app_container_health"]["value"],"healthy")
                self.assertEqual(measured["nginx_container_state"]["value"],"running")

    def test_unhealthy_app_not_relabelled_when_nginx_has_no_healthcheck(self):
        self.rows[source.APP]["State"]["Health"]={"Status":"unhealthy"}
        with patch.object(source,"volume",side_effect=Blocked("test has no Docker data mount")),patch.object(source,"tls_health",return_value={}):
            self.assertEqual(source.capture()["app_container_health"]["value"],"unhealthy")

    def test_explicit_malformed_health_is_not_translated_to_none(self):
        for obj in ({},"healthy",False,{"Status":"unknown"},{"BadKey":"healthy"},{"Status":7}):
            with self.subTest(value=obj):
                self.rows[source.NGINX]["State"]["Health"]=obj
                with self.assertRaises(Blocked):source.inventory()


if __name__=="__main__":unittest.main()
