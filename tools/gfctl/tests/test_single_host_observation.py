"""Single-host workload diagnostics: typed input, read-only effects and no fallback."""
import json
import unittest
from unittest.mock import MagicMock, patch

from gfctl.adapters import single_host_observation as s
from gfctl.adapters.monitor_sources import reading
from gfctl.core.lab import Blocked

NOW = 1_798_000_000
MACHINE, BOOT = "1" * 64, "33" * 4 + "-4444-4444-4444-" + "7" * 12
NS = 500_000_000_000


def envelope(**overrides):
    data={"kind":s.KIND,"machine":MACHINE,"boot":BOOT,"wall":NOW,"mono_ns":NS,
          "signals":{"app_state":reading("running",NOW),"https_reachable":reading("ok",NOW)}}
    data.update(overrides)
    return json.dumps(data).encode()


def row(name, *, state="running", media="", ident=None):
    if ident is None:
        ident = ("1" if name==s.APP else "2")*64
    return (ident,"/"+name,state,"unless-stopped","0",
            "healthy" if name==s.APP else "none",media)


class WorkloadTests(unittest.TestCase):
    def checked(self, raw):
        return s.checked(raw,now=NOW+1,mono_ns=NS+10**9,machine=MACHINE,boot=BOOT)

    def test_receipt_requires_same_boot_machine_clock_and_narrow_types(self):
        value=self.checked(envelope())
        self.assertEqual(value["app_state"]["value"],"running")
        negatives=(
            envelope(machine="2"*64),envelope(boot="old"),envelope(wall=NOW+10),
            envelope(mono_ns=NS-21*10**9),envelope(signals={"action":reading("deploy",NOW)}),
            envelope(signals={"app_state":reading("green",NOW)}),
            envelope(signals={"app_state":reading("running",NOW-60)}),
            envelope(signals={"https_reachable":{"value":"ok","observed_at":None}}),
            envelope(signals={"auto_backup_count":reading(True,NOW)}),
            envelope().replace(b'"kind":',b'"wall": 1, "kind":',1),
        )
        for raw in negatives:
            with self.subTest(raw=raw):
                with self.assertRaises((Blocked,ValueError)):
                    self.checked(raw)

    def test_consumer_reads_one_protected_path_or_unknown(self):
        with patch.object(s,"trusted_file",return_value=envelope()) as check, \
             patch.object(s.time,"monotonic_ns",return_value=NS+10**9):
            self.assertIn("app_state",s.read(now=NOW+1,machine=MACHINE,boot=BOOT))
        check.assert_called_once_with(s.CACHE,limit=s.MAX_CACHE)
        with patch.object(s,"trusted_file",side_effect=Blocked("redirected")):
            self.assertEqual(s.read(now=NOW+1,machine=MACHINE,boot=BOOT),{})

    def test_docker_exec_is_fixed_read_only_and_foreign_mount_refuses(self):
        self.assertIn('{{$health := index .State "Health"}}{{if eq $health nil}}none{{else}}{{$health.Status}}{{end}}',s.FMT)
        self.assertNotIn('{{if .State.Health}}',s.FMT)
        fixed=f"volume,gf3-data,{s.DATA},true;"
        good="|".join(row(s.APP,media=fixed))+"\n"+"|".join(row(s.NGINX))+"\n"
        with patch.object(s,"run",return_value=good) as command:
            self.assertEqual(s.inventory()[0][5],"healthy")
        command.assert_called_once_with([*s.DOCKER,"--format",s.FMT,"--",s.APP,s.NGINX],limit=2048)
        with patch.object(s,"run",return_value=good.replace("gf3-data","somewhere")):
            with self.assertRaises(Blocked):
                s.inventory()
        with self.assertRaises(Blocked):
            s.parse_container(good.splitlines()[0],"--foreign")

    def test_unavailable_docker_never_probes_any_other_target(self):
        with patch.object(s,"inventory",side_effect=Blocked("foreign")) as probe, \
             patch.object(s,"tls_health") as tls, patch.object(s,"volume") as volume:
            self.assertEqual(s.capture(),{})
        probe.assert_called_once_with()
        tls.assert_not_called()
        volume.assert_not_called()

    def test_workload_changes_during_read_invalidate_health_and_counts(self):
        a,b=row(s.APP),row(s.NGINX)
        with patch.object(s,"inventory",side_effect=((a,b),(row(s.APP,ident="a"*64),b))), \
             patch.object(s,"tls_health",return_value={"https_reachable":reading("ok",NOW)}), \
             patch.object(s,"volume",side_effect=Blocked("foreign")):
            self.assertEqual(s.capture(),{})

    def test_stopped_app_is_not_reported_as_healthy(self):
        a,b=row(s.APP,state="exited"),row(s.NGINX)
        with patch.object(s,"inventory",side_effect=((a,b),(a,b))), \
             patch.object(s,"tls_health") as tls,patch.object(s,"volume",side_effect=Blocked("unknown")) as mount:
            snap=s.capture()
        self.assertEqual(snap["app_state"]["value"],"stopped")
        self.assertEqual(snap["containers_running"]["value"],1)
        self.assertNotIn("gf3_db_health",snap)
        tls.assert_not_called()
        mount.assert_called_once_with()  # A stopped app can still have an attested backup shelf.

    def test_tls_only_local_verified_fixed_host_no_redirect_or_network_controls(self):
        raw=MagicMock(); raw.__enter__.return_value=raw
        secured=MagicMock(); secured.__enter__.return_value=secured
        secured.getpeercert.return_value={"notAfter":"Jan 19 03:14:07 2038 GMT"}
        ctx=MagicMock(); ctx.wrap_socket.return_value=secured
        resp=MagicMock();resp.status=200
        resp.read.return_value=b'{"status":"ok","canConnect":true}'
        with patch.object(s.ssl,"SSLContext",return_value=ctx) as ca, \
             patch.object(s.socket,"create_connection",return_value=raw) as connect, \
             patch.object(s.http.client,"HTTPResponse",return_value=resp):
            snap=s.tls_health(NOW)
            self.assertEqual(snap["gf3_db_health"]["value"],"ok")
            self.assertEqual(snap["private_health"]["value"],"ok")
            resp.status=302
            self.assertEqual(s.tls_health(NOW),{"https_reachable":reading("fail",NOW)})
        ca.assert_called_with(s.ssl.PROTOCOL_TLS_CLIENT)
        ctx.load_verify_locations.assert_called_with(cafile="/etc/ssl/certs/ca-certificates.crt")
        self.assertTrue(ctx.check_hostname)
        self.assertEqual(ctx.verify_mode,s.ssl.CERT_REQUIRED)
        connect.assert_called_with(("127.0.0.1",443),timeout=2)
        ctx.wrap_socket.assert_called_with(raw,server_hostname="app-gf.com")
        self.assertIn(b"GET /api/health HTTP/1.1",secured.sendall.call_args.args[0])
        resp.read.assert_called_once_with(s.MAX_BODY+1)

    def test_publish_refuses_nonroot_before_opening_cache_or_commands(self):
        with patch.object(s.sys,"platform","linux"), \
             patch.object(s.os,"geteuid",return_value=1000,create=True), \
             patch.object(s.os,"open") as op,patch.object(s,"capture") as cap:
            with self.assertRaises(Blocked):
                s.publish()
        op.assert_not_called()
        cap.assert_not_called()


if __name__=="__main__":
    unittest.main()
