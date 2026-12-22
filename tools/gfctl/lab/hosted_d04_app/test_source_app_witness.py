"""LAB-only unit coverage for the native application data witness protocol."""
from copy import deepcopy
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
import hashlib
import json
import struct
from pathlib import PurePosixPath
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import source_app_witness as w

RUN = "7f" * 16
WHEN = datetime(2026, 12, 22, 8, 30, tzinfo=timezone.utc)
SEED = {"id": 8, "title": "Original synthetic fixture", "body": "unchanged",
        "gif": {"key": "aabbccdd-eeff-0011-2233-445566778899", "size": len(w.gif_bytes("11" * 16)[1]), "contentType": "image/gif"}}
CREDS = {"username": "fake-native-manager", "password": "unusable-test-password"}
RELEASE = "a" * 40
IMAGE = "sha256:" + "b" * 64


class Fixture:
    """An HTTP protocol stub, not GF3. Parses the exact multipart wire data."""
    def __init__(self):
        self.rows = [deepcopy(SEED)]
        self.gifs = {SEED["gif"]["key"]: w.gif_bytes("11" * 16)[1]}
        self.claims = []
        self.calls = []
        self.unknown_reply = False
        self.system_manager = False
        self.corrupt_new = False
        self.hide_new = False
        self.seed_changes = False

    def claim(self, doc):
        if self.claims:
            raise FileExistsError("previous attempt is not replayable")
        self.claims.append(doc)

    def call(self, method, route, *, body=None, media=None, token=None):
        def as_json(data):
            return "application/json", json.dumps(data).encode()
        self.calls.append((method, route))
        if route == "/api/health":
            assert method == "GET" and not token
            return as_json({"status": "ok", "canConnect": True})
        if route == "/api/auth/login":
            assert method == "POST" and json.loads(body) == CREDS and token is None
            return as_json({"accessToken": "token.one", "session": {"role": "manager", "isSystemManager": self.system_manager}})
        if route == "/api/auth/manager-mode":
            assert method == "POST" and json.loads(body) == {"mode": "pc"} and token == "token.one"
            return as_json({"accessToken": "token.two", "session": {"role": "manager", "isSystemManager": False, "workspaceMode": "pc"}})
        assert token == "token.two"
        if route == "/api/communications/with-gif":
            assert method == "POST" and len(self.claims) == 1
            msg = BytesParser(policy=policy.default).parsebytes(("Content-Type: " + media + "\r\n\r\n").encode() + body)
            assert msg.is_multipart()
            parts = {p.get_param("name", header="content-disposition"): p for p in msg.iter_parts()}
            assert set(parts) == {"Title", "Body", "VisibleFromUtc", "DeadlineAtUtc", "File"}
            plain = lambda k: parts[k].get_payload(decode=True).decode("ascii")
            assert plain("Title") == "GF3-LAB-DR-" + RUN and plain("Body") == w.BODY
            assert datetime.fromisoformat(plain("VisibleFromUtc")) < WHEN < datetime.fromisoformat(plain("DeadlineAtUtc"))
            gif = parts["File"]
            assert gif.get_filename() == "gf3-lab.gif" and gif.get_content_type() == "image/gif"
            raw = gif.get_payload(decode=True)
            assert raw == w.gif_bytes(RUN)[0]
            key = "12345678-9abc-4def-b012-334455667788"
            # Model the GF3 loop normalization independently of the expected image.
            self.gifs[key] = raw[:19] + bytes.fromhex("21ff0b4e45545343415045322e300301000000") + raw[19:]
            new = {"id": 57, "title": plain("Title"), "body": plain("Body"),
                   "gif": {"key": key, "contentType": "image/gif", "size": len(self.gifs[key])}}
            self.rows.append(new)
            if self.seed_changes:
                self.rows[0]["body"] = "modified"
            if self.unknown_reply:
                raise TimeoutError("unknown if the business request succeeded")
            return as_json(new)
        assert method == "GET"
        if route == "/api/communications":
            return as_json(self.rows[:1] if self.hide_new else self.rows)
        pieces = route.split("/")
        assert len(pieces) == 6 and pieces[1:3] == ["api", "communications"] and pieces[4] == "gif"
        msg = next(r for r in self.rows if str(r["id"]) == pieces[3])
        assert msg["gif"]["key"] == pieces[5]
        raw = self.gifs[pieces[5]]
        if self.corrupt_new and msg["id"] == 57:
            raw = raw[:-2] + b"~" + raw[-1:]
        return "image/gif", raw

    def witness(self, seed=None, **kw):
        digest = hashlib.sha256(self.gifs[SEED["gif"]["key"]]).hexdigest()
        return w.api_witness(self.call, self.claim, CREDS, RUN, seed or digest, utc=lambda: WHEN, **kw)


class AppWitness(unittest.TestCase):
    def fake_native_main(self, readiness):
        boot = "a432bbbb-dccc-4e51-83e4-8aa5c51e9aae"
        vm = "abcdef01-4567-489a-bcde-123456789012"
        program = Mock(parents=())
        program.lstat.return_value = SimpleNamespace(st_uid=0, st_mode=0o100444, st_nlink=1)
        boot_file = Mock()
        boot_file.read_text.return_value = boot
        manifest = dict(host_id="lab-a", scenario="new", run_id=RUN, vm_uuid=vm, release=RELEASE)
        stop = LookupError("fixture boundary reached before any real I/O")
        ready = Mock(return_value=readiness)
        cli = Mock(return_value=0)  # pinned installed_host.cli prints and returns an integer, not a document
        inputs = Mock(side_effect=stop)
        self.enterContext(patch.object(w.sys, "platform", "linux"))
        self.enterContext(patch.object(w.os, "geteuid", return_value=0, create=True))
        self.enterContext(patch.object(w.os.path, "lexists", return_value=False))
        self.enterContext(patch.object(w, "Path", side_effect=lambda p: boot_file if p.startswith("/proc/") else program))
        self.enterContext(patch.object(w.runpy, "run_path", return_value={
            "guest": lambda: manifest, "doc": lambda _: {"r4_recovery_data_lane": w.LANE},
            "CONSOLE": object(), "ETC": PurePosixPath("/unused-test-etc"), "enrolled_writer": Mock(),
            "main": ready, "cli": cli, "trusted": inputs,
        }))
        return lambda: w.main(RUN, boot, vm, RELEASE), ready, cli, inputs

    def test_readiness_uses_checked_document_not_cli_exit_status(self):
        source, ready, cli, inputs = self.fake_native_main(dict(
            status="installed", private_healthy=True, proxy_healthy=True, run_id=RUN))
        with self.assertRaisesRegex(LookupError, "fixture boundary"):
            source()
        ready.assert_called_once_with(["ready"])
        cli.assert_not_called()
        inputs.assert_called_once_with(w.FIXTURE, directory=True)

    def test_bad_readiness_stops_before_fixture_or_write(self):
        source, ready, cli, inputs = self.fake_native_main(dict(
            status="installed", private_healthy=True, proxy_healthy=False, run_id=RUN))
        with self.assertRaisesRegex(w.Refused, "source not installed or healthy"):
            source()
        ready.assert_called_once_with(["ready"])
        cli.assert_not_called()
        inputs.assert_not_called()

    def test_write_phase_reports_uncertainty_without_replaying(self):
        m = Fixture()
        m.unknown_reply = True
        phases = []
        with self.assertRaises(TimeoutError):
            m.witness(phase=phases.append)
        self.assertEqual(phases, ["HEALTH", "AUTH", "SEED", "CLAIM", "POST"])
        self.assertEqual(m.calls.count(("POST", "/api/communications/with-gif")), 1)
        self.assertEqual(len(m.claims), 1)

    def test_exact_animated_gif_has_two_independently_decoded_distinct_frames(self):
        raw, normalized = w.gif_bytes(RUN)
        self.assertEqual(raw[:6], b"GIF89a")
        self.assertEqual(struct.unpack_from("<HH", raw, 6), (16, 16))
        self.assertNotEqual(raw, w.gif_bytes("0f" * 16)[0])
        self.assertEqual(normalized[:19] + normalized[38:], raw)
        pos = 19
        frames = []
        while raw[pos] != 0x3B:
            self.assertEqual(raw[pos:pos + 8], b"\x21\xf9\x04\x04\x08\x00\x00\x00")
            pos += 8
            self.assertEqual(raw[pos:pos + 11], b"\x2c" + struct.pack("<HHHHBB", 0, 0, 16, 16, 0, 2))
            pos += 11
            n = raw[pos]
            packed = int.from_bytes(raw[pos + 1:pos + 1 + n], "little")
            codes = [(packed >> (3 * i)) & 7 for i in range(513)]
            self.assertEqual(codes[-1], 5)
            self.assertEqual(codes[:-1:2], [4] * 256)
            frames.append(codes[1::2])
            pos += n + 1
            self.assertEqual(raw[pos], 0)
            pos += 1
        self.assertEqual(pos, len(raw) - 1)
        self.assertEqual(len(frames), 2)
        self.assertEqual(frames[0], [1 - x for x in frames[1]])

    def test_real_wire_shape_one_post_then_read_back_new_and_original(self):
        mock = Fixture()
        result = mock.witness()
        self.assertTrue(result["seed_unchanged"] and result["application_readback"] and result["one_confirmed_business_post"])
        self.assertEqual(mock.rows[0], SEED)
        self.assertEqual(mock.calls.count(("POST", "/api/communications/with-gif")), 1)
        self.assertEqual(mock.calls.count(("GET", "/api/communications")), 2)
        self.assertEqual(result["new"]["row_id"], 57)
        self.assertEqual(result["new"]["sha256"], hashlib.sha256(w.gif_bytes(RUN)[1]).hexdigest())
        self.assertNotIn(CREDS["password"], json.dumps(result))
        self.assertNotIn("token.two", json.dumps(result))
        self.assertNotIn(str(w.FIXTURE), json.dumps(result))

    def test_refuses_wrong_seed_or_admin_without_mutations(self):
        for fault in ("seed", "manager"):
            with self.subTest(fault=fault):
                m = Fixture()
                m.system_manager = fault == "manager"
                with self.assertRaises(w.Refused):
                    m.witness(seed="f" * 64 if fault == "seed" else None)
                self.assertEqual(m.claims, [])
                self.assertNotIn(("POST", "/api/communications/with-gif"), m.calls)

    def test_refuses_a_readback_that_changes_seed_hides_row_or_returns_wrong_media(self):
        for fault in ("hide_new", "seed_changes", "corrupt_new"):
            with self.subTest(fault=fault):
                m = Fixture()
                setattr(m, fault, True)
                with self.assertRaises(w.Refused):
                    m.witness()
                self.assertEqual(m.calls.count(("POST", "/api/communications/with-gif")), 1)
                self.assertEqual(len(m.claims), 1)

    def test_unknown_post_is_not_replayed(self):
        for committed in (False, True):
            with self.subTest(committed=committed):
                m = Fixture()
                if committed:
                    m.unknown_reply = True
                    with self.assertRaises(TimeoutError):
                        m.witness()
                else:
                    # If the row never made it to the app, the durable claim
                    # still forces operator reconciliation, not resubmission.
                    m.claim({"before": "timeout"})
                with self.assertRaises((w.Refused, FileExistsError)):
                    m.witness()
                self.assertEqual(m.calls.count(("POST", "/api/communications/with-gif")), int(committed))

    def test_manifest_binds_full_capture_to_exact_api_served_bytes_and_release(self):
        evidence = Fixture().witness() | {"release": RELEASE, "image_digest": IMAGE}
        files = [{"name": "SQLite.db", "size": 32768, "mode": "0600", "sha256": "3" * 64}]
        for which in ("seed", "new"):
            info = evidence[which]
            files.append({"name": info["member"], "size": info["size"], "sha256": info["sha256"], "mode": "0600"})
        doc = {"kind": "BackupManifest", "schema_version": 2, "backup_type": "full-dr", "backup_id": "gf-" + RUN,
               "captured_at": "2026-12-22T08:30:01Z", "compatibility": {"release": RELEASE, "image_digest": IMAGE}, "files": files}
        self.assertEqual(w.verify_manifest(doc, evidence),
                         {"backup_id": "gf-" + RUN, "witness_media_verified": 2, "fresh_full_dr": True})
        for fault in ("hash", "mode", "late", "release", "type", "missing", "duplicate", "seed"):
            with self.subTest(fault=fault):
                bad = deepcopy(doc)
                if fault == "hash":
                    bad["files"][2]["sha256"] = "0" * 64
                if fault == "mode":
                    bad["files"][2]["mode"] = "0644"
                if fault == "late":
                    bad["captured_at"] = "2026-12-22T08:29:59Z"
                if fault == "release":
                    bad["compatibility"]["release"] = "0" * 40
                if fault == "type":
                    bad["backup_type"] = "regular-dr"
                if fault == "missing":
                    bad["files"].pop()
                if fault == "duplicate":
                    bad["files"].append(deepcopy(bad["files"][1]))
                if fault == "seed":
                    bad["files"][1]["sha256"] = "0" * 64
                with self.assertRaises(w.Refused):
                    w.verify_manifest(bad, evidence)


if __name__ == "__main__":
    unittest.main()
