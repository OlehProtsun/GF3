"""Synthetic files only. Native installation is verified separately on an owned VM."""
from argparse import Namespace
from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from gfctl.adapters.oci_lab import Registry
from gfctl.core.release import canonical

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE/"pipeline"), str(HERE)]
import inspect_installed_media as media
from inspect_oci import INDEX, MANIFEST
from wheel_backend import build_wheel

SHA = "12" * 20
VM = "11111111-2222-3333-4444-555555555555"
INSTALL = "66666666-7777-8888-9999-000000000001"
FPR = "AB" * 20


def put(path, data):
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def json_file(path, data):
    return put(path, canonical(data))


class InstalledMedia(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gfctl-synthetic-media-")))
        self.stage = self.base / "read-only-subject"
        self.stage.mkdir()
        self.wheel = "typing_extensions-4.16.0-py3-none-any.whl"
        dependency = put(self.stage / self.wheel, b"synthetic pinned dependency payload")
        self.manifest_path = self.stage / media.HOST.MANIFEST
        self.debs_path = self.stage / media.DEBS
        self.console_path = self.base / "console.json"
        files = {
            build_wheel(self.stage): media.sha(self.stage / media.HOST.WHEEL),
            self.wheel: dependency,
            "lab-tls.crt": put(self.stage / "lab-tls.crt", b"fixture cert bytes"),
            "lab-tls.key": put(self.stage / "lab-tls.key", b"fixture key bytes"),
        }
        self.enterContext(patch.object(media, "pins", return_value={"typing_extensions-4.16.0": dependency}))
        self.signature = self.enterContext(patch.object(media, "verify_signature"))
        registry = self.base / "synthetic-oci"
        registry.mkdir()
        source = Registry(registry)
        platform = source.build(SHA)
        raw = source.get(platform)
        (self.stage/media.HOST.OCI_PLATFORM_FILE).write_bytes(raw)
        (self.stage/media.HOST.OCI_CONFIG_FILE).write_bytes(source.get(json.loads(raw)["config"]["digest"]))
        image = {"schemaVersion": 2, "mediaType": INDEX, "manifests": [{
            "mediaType": MANIFEST, "digest": platform, "size": len(raw), "platform": {"os": "linux", "architecture": "amd64"},
        }]}
        archive = self.base / "source.oci.tar"
        with tarfile.open(archive, "w") as tar:
            paths = [("oci-layout", b'{"imageLayoutVersion":"1.0.0"}'), ("index.json", canonical(image))]
            paths += [(f"blobs/sha256/{p.name}", p.read_bytes()) for p in source.directory.iterdir()]
            for name, body in paths:
                e = tarfile.TarInfo(name)
                e.size = len(body)
                tar.addfile(e, io.BytesIO(body))
        self.manifest = {
            "format": 1, "host_id": "lab-a", "vm_uuid": VM, "machine_id": "11"*16, "run_id": "22"*16,
            "instance": "33"*16, "installation_id": INSTALL, "volume_id": "vol-"+("44"*16), "release": SHA,
            "image_id": json.loads(raw)["config"]["digest"], "image_digest": platform, "schema_sha256": "aa"*32,
            "volume_device": 5, "volume_inode": 3, "db_device": 5, "db_inode": 4,
            "backup_manifest_sha256": None, "scenario": "new", "files": files, "signer": FPR,
            "isolation": "internal-only-no-shares", "generation": "v2", "volume_type": "preexisting-synthetic",
        }
        self.console = {
            **{k: self.manifest[k] for k in ("instance", "installation_id", "volume_id", "backup_manifest_sha256", "signer", "image_digest")},
            "kind": "gfctl-disposable-vm", "host": "lab-a", "run": self.manifest["run_id"], "uuid": VM,
            "block_external_egress": True, "independent_console": True, "delivery_sinks": "loopback-only", "v1_disabled": True,
            "qualified_guest": {"distribution": "Ubuntu", "version": "26.04", "architecture": "amd64", "qualification": "candidate-only"},
        }
        self.args = Namespace(media=self.stage, wheel_cache=None, console=self.console_path, host="lab-a", release=SHA,
                              keyring=self.base/"publisher.gpg", oci=archive, policy=self.base/"policy-rc.d",
                              debs_sha256=None, preinstalled_packages=False)
        self.refresh_binding()
        put(self.stage / (media.HOST.MANIFEST + ".sig"), b"signature verifier test double")
        put(self.stage / (media.DEBS + ".sig"), b"signature verifier test double")
        self.plan = {
            "format": 1, "purpose": "offline-disposable-packages", "run_id": self.manifest["run_id"],
            "host_id": "lab-a", "vm_uuid": VM, "manifest_sha256": self.args.manifest_sha256,
            "distribution": "ubuntu-26.04", "architecture": "amd64",
            "policy_rc_sha256": put(self.args.policy, b"synthetic deny-start bytes"),
            "packages": [{
                "name": "sample-deb", "version": "1:2.0", "architecture": "all", "file": "sample-deb_1%3a2.0_all.deb",
                "sha256": put(self.stage / "sample-deb_1%3a2.0_all.deb", b"synthetic package bytes"),
            }],
        }
        self.refresh_packages()

    def refresh_binding(self):
        self.args.manifest_sha256 = json_file(self.manifest_path, self.manifest)
        json_file(self.console_path, self.console)

    def refresh_packages(self):
        self.plan["manifest_sha256"] = self.args.manifest_sha256
        self.args.debs_sha256 = json_file(self.debs_path, self.plan)
        self.console["debs_manifest_sha256"] = self.args.debs_sha256
        json_file(self.console_path, self.console)

    def test_raw_guest_views_must_match_fully_qualified_image(self):
        for name in (media.HOST.OCI_PLATFORM_FILE,media.HOST.OCI_CONFIG_FILE):
            path=self.stage/name;raw=path.read_bytes()
            try:
                path.write_bytes(raw+b" ")
                result=media.inspect(self.args)
                self.assertEqual(result["checks"]["oci_identity"]["status"],"BLOCKED")
                self.assertIn("raw OCI metadata",result["checks"]["oci_identity"]["reason"])
                path.unlink()
                result=media.inspect(self.args)
                self.assertIn("required_files",result["blockers"])
                self.assertIn("oci_identity",result["blockers"])
            finally:path.write_bytes(raw)

    def test_real_metadata_export_command_hands_over_original_bytes_without_reusing_an_existing_destination(self):
        import subprocess
        export=self.base/"projection"
        argv=[sys.executable,"-I","-B",str(HERE/"pipeline/inspect_oci.py"),str(self.args.oci),"--sha",SHA,
              "--export-runtime-metadata",str(export)]
        run=subprocess.run(argv,check=True,capture_output=True,timeout=10)
        names={media.HOST.OCI_PLATFORM_FILE,media.HOST.OCI_CONFIG_FILE}
        self.assertEqual(set(json.loads(run.stdout)["runtime_metadata_files"]),names)
        self.assertEqual({p.name for p in export.iterdir()},names)
        self.assertTrue(all((export/n).read_bytes()==(self.stage/n).read_bytes() for n in names))
        self.assertNotEqual(subprocess.run(argv,capture_output=True,timeout=10).returncode,0)
        never=self.base/"unverified";argv[argv.index(SHA)]="ab"*20;argv[-1]=str(never)
        self.assertNotEqual(subprocess.run(argv,capture_output=True,timeout=10).returncode,0)
        self.assertFalse(never.exists())

    def test_exact_pins_image_and_declared_packages_are_read_only(self):
        before = {p.name: media.sha(p) for p in self.stage.iterdir()}
        result = media.inspect(self.args)
        self.assertEqual(result["status"], "MEDIA_CHECKED", result)
        self.assertEqual(result["checks"]["dependency_wheels"]["verified"], 1)
        self.assertEqual(result["checks"]["os_package_media"]["pinned_debs"], 1)
        self.assertEqual(result["checks"]["os_package_media"]["dependency_closure"], "NOT_RUN")
        self.assertEqual(result["checks"]["oci_identity"]["platform_digest"], self.manifest["image_digest"])
        self.assertEqual(result["checks"]["oci_identity"]["config_digest"], self.manifest["image_id"])
        self.assertEqual([x.args[1] for x in self.signature.call_args_list], [media.HOST.MANIFEST, media.DEBS])
        self.assertEqual({p.name: media.sha(p) for p in self.stage.iterdir()}, before)

    def test_wrong_bytes_and_unavailable_signature_do_not_pass(self):
        put(self.stage/self.wheel, b"wrong")
        put(self.stage/self.plan["packages"][0]["file"], b"wrong")
        self.signature.side_effect = ValueError("fixture signature rejected")
        d = media.inspect(self.args)
        self.assertEqual(d["status"], "BLOCKED")
        self.assertTrue({"dependency_wheels", "manifest_signature", "manifest_payloads", "os_package_media"} <= set(d["blockers"]))
        self.assertEqual(d["checks"]["dependency_wheels"]["invalid"], [self.wheel])
        self.signature.side_effect = None
        self.assertIn("signed DEB payload hash differs", media.inspect(self.args)["checks"]["os_package_media"]["reason"])

    def test_media_pin_and_identity_disagreement_stop_before_use(self):
        self.args.manifest_sha256 = "77"*32
        self.assertIn("bound_manifest", media.inspect(self.args)["blockers"])
        self.signature.assert_not_called()
        self.refresh_binding()
        self.args.host = "lab-b"
        observed = media.inspect(self.args)
        self.assertEqual(observed["checks"]["bound_manifest"]["reason"], "wrong lab host or source revision")
        self.assertEqual(observed["checks"]["oci_identity"]["status"], "NOT_RUN")

    def test_wrong_image_and_wrong_package_binding_are_independent_blockers(self):
        self.manifest["image_id"] = "sha256:" + ("ff"*32)
        self.refresh_binding()
        self.plan["host_id"] = "lab-b"
        self.refresh_packages()
        d = media.inspect(self.args)
        self.assertEqual(set(d["blockers"]), {"oci_identity", "os_package_media"})
        self.assertIn("platform manifest and config", d["checks"]["oci_identity"]["reason"])
        self.assertIn("unbound OS package transaction", d["checks"]["os_package_media"]["reason"])

    def test_preinstalled_mode_must_not_hide_a_pinned_package_transaction(self):
        self.args.preinstalled_packages = True
        self.assertIn("os_package_media", media.inspect(self.args)["blockers"])
        self.debs_path.unlink()
        (self.stage / (media.DEBS + ".sig")).unlink()
        del self.console["debs_manifest_sha256"]
        self.args.debs_sha256 = self.args.policy = None
        self.refresh_binding()
        d = media.inspect(self.args)
        self.assertEqual(d["status"], "MEDIA_CHECKED", d)
        self.assertEqual(d["checks"]["os_package_media"]["status"], "NOT_RUN")

    def test_wheel_cache_cannot_substitute_for_staged_payload_and_cli_fails_closed(self):
        cache = self.base / "cache"
        cache.mkdir()
        (self.stage / self.wheel).replace(cache / self.wheel)
        out = io.StringIO()
        with redirect_stdout(out):
            rc = media.main([str(self.stage), "--wheel-cache", str(cache)])
        d = json.loads(out.getvalue())
        self.assertEqual(rc, 3)
        self.assertEqual(d["checks"]["advisory_cache"]["verified"], 1)
        self.assertEqual(d["checks"]["dependency_wheels"]["verified"], 0)
        self.assertIn("bound_manifest", d["blockers"])


class SignatureCommand(unittest.TestCase):
    def test_requires_exact_signer_and_same_pinned_bytes_as_parser(self):
        from subprocess import CompletedProcess

        with tempfile.TemporaryDirectory(prefix="gfctl-synthetic-sig-wrapper-") as directory:
            base = Path(directory)
            stage = base / "stage"
            stage.mkdir()
            subject = stage / media.HOST.MANIFEST
            expected = put(subject, b"synthetic-pinned-bytes")
            put(stage / (subject.name + ".sig"), b"detached signature stand-in")
            key = base / "publisher.gpg"
            put(key, b"public keyring stand-in")
            command = base / "gpgv"
            put(command, b"fixed executable stand-in")
            response = f"[GNUPG:] VALIDSIG {FPR} 2026-12-20 1 0 4 0 22 8 00 {FPR}\n".encode()
            with patch.object(media, "gpgv_binary", return_value=command), patch(
                "inspect_installed_media.subprocess.run", return_value=CompletedProcess([], 0, stdout=response)
            ) as run:
                media.verify_signature(stage, subject.name, key, FPR, expected)
                self.assertEqual(run.call_args.args[0][-2:], [str(subject.with_name(subject.name + ".sig")), str(subject)])
                with self.assertRaisesRegex(ValueError, "untrusted lab publisher"):
                    media.verify_signature(stage, subject.name, key, "CD" * 20, expected)
                put(subject, b"new fixture bytes")
                with self.assertRaisesRegex(ValueError, "differs from reviewed bytes"):
                    media.verify_signature(stage, subject.name, key, FPR, expected)
                run.return_value = CompletedProcess([], 1, stdout=b"")
                with self.assertRaisesRegex(ValueError, "did not verify"):
                    media.verify_signature(stage, subject.name, key, FPR, expected)


class WheelLock(unittest.TestCase):
    def test_reviewed_locks_are_the_same_nine_pins_including_underscore(self):
        frozen = media.pins()
        self.assertEqual(len(frozen), 9)
        self.assertIn("typing_extensions-4.16.0", frozen)


if __name__ == "__main__":
    unittest.main()
