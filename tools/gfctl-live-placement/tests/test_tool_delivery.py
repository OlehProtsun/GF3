from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/gfctl-live-placement"))
sys.path.insert(0, str(ROOT / ".github/gfctl_tool_publisher"))

import tool_delivery as client
import publisher
from live_wire import Refused, sha


class ToolDeliveryTest(unittest.TestCase):
    def test_exact_publisher_layer_and_corrupted_or_truncated_download(self):
        parts = (b"payload", b"release signature", b"core signature")
        layer = publisher.layer(*parts)
        _, manifest = publisher.oci(layer, "OlehProtsun/GF3")
        expected = "sha256:" + sha(manifest)
        responses = [(b'{"token":"test"}', None), (manifest, expected)]
        with patch.object(client, "get", side_effect=[*responses, (layer, None)]) as get:
            self.assertEqual(client.registry_candidate("fixture"), (expected, parts))
            self.assertTrue(get.call_args_list[0].args[0].endswith("%3Apull"))
            self.assertEqual(get.call_args_list[1].args[0], "/v2/olehprotsun/gfctl-tool/manifests/stable")
            self.assertEqual(get.call_args_list[2].args[1], "Bearer test")
        for changed in (layer[:-1], b"X" + layer[1:]):
            with patch.object(client, "get", side_effect=[*responses, (changed, None)]):
                with self.assertRaisesRegex(Refused, "tool-layer-differs"):
                    client.registry_candidate("fixture")
        with patch.object(client, "get", side_effect=[responses[0], (manifest, "sha256:" + "1" * 64)]):
            with self.assertRaisesRegex(Refused, "tool-manifest-digest-differs"):
                client.stable("fixture")

    def test_redirect_is_blob_only_and_never_forwards_bearer(self):
        first, second = Mock(), Mock()
        redirect = first.getresponse.return_value
        redirect.status = 307
        response = second.getresponse.return_value
        response.status, response.read.return_value = 200, b"body"
        for link in ("http://pkg-containers.githubusercontent.com/file", "https://foreign.invalid/file"):
            redirect.getheader.return_value = link
            with patch.object(client, "HTTPSConnection", return_value=first):
                with self.assertRaisesRegex(Refused, "invalid-tool-redirect"):
                    client.get("/blob", "Bearer fixture", 4, blob=True)
        redirect.getheader.return_value = "https://pkg-containers.githubusercontent.com/file?test=1"
        with patch.object(client, "HTTPSConnection", side_effect=[first, second]):
            self.assertEqual(client.get("/blob", "Bearer fixture", 4, blob=True)[0], b"body")
            second.request.assert_called_once_with("GET", "/file?test=1", headers={})
        with patch.object(client, "HTTPSConnection", return_value=first):
            with self.assertRaisesRegex(Refused, "tool-source-unavailable"):
                client.get("/token", "Basic fixture", 4)

    def test_access_denied_distinct_from_unavailable_and_oversize(self):
        with patch.object(client, "HTTPSConnection") as conn:
            response = conn.return_value.getresponse.return_value
            response.read.return_value = b"oversize"
            for status, reason in ((401, "access-expired"), (403, "access-expired"),
                                   (429, "source-unavailable"), (200, "response-size")):
                response.status = status
                with self.assertRaisesRegex(Refused, reason):
                    client.get("/token", "Basic fixture", 4)
            conn.side_effect = TimeoutError()
            with self.assertRaisesRegex(Refused, "source-unavailable"):
                client.get("/token", "Basic fixture", 4)

    @unittest.skipUnless(sys.platform == "linux", "Linux TOOL transaction")
    def test_new_stable_tag_after_y_refuses_before_native_lock(self):
        from tool_update import Updates
        updates = Updates.__new__(Updates)
        updates.auth, updates.remote, updates.switch = "fixture", "reviewed", Mock()
        with patch.object(client, "stable", return_value=("new", {}, "Bearer test")):
            with self.assertRaisesRegex(Refused, "tool-channel-changed"):
                updates.apply({"action": "update"}, "ledger")
        updates.switch.apply.assert_not_called()
