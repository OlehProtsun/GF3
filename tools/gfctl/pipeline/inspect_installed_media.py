#!/usr/bin/env python3
"""Read-only controller preflight for staged disposable GFCTL LAB media, never admission."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tarfile
import zipfile

from inspect_oci import inspect_archive

ROOT = Path(__file__).resolve().parents[3]
ROLE = ROOT / "deploy/bootstrap/roles/gfctl_installed/files"
LOCK = ROOT / "tools/gfctl/requirements-tui.lock"
SPEC = importlib.util.spec_from_file_location("_gfctl_installed_host", ROLE / "installed_host.py")
HOST = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(HOST)
DEBS = "installed-debs.json"
MIB = 1024 * 1024
DEFERRED = (
    "official upstream and exact source provenance of the inputs",
    "dependency closure and package metadata on a clean Ubuntu guest",
    "read-only ISO mount, physical isolation, keys enrolled out of band and guest identity",
    "live Docker/app/EF readiness, SSH/Polkit, writes, independent Restic and all D01-D05",
)


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def local(path, *, directory=False, limit=MIB):
    p = Path(os.path.abspath(path))
    need(not p.drive.startswith("\\\\"), "network paths are not local staging")
    for x in (*reversed(p.parents), p):
        s = x.lstat()
        need(not stat.S_ISLNK(s.st_mode) and not getattr(s, "st_file_attributes", 0) & 0x400,
             "linked or redirected staging path")
        if x != p or directory:
            need(stat.S_ISDIR(s.st_mode), "ordinary directory required")
        else:
            need(stat.S_ISREG(s.st_mode) and s.st_nlink == 1 and 0 < s.st_size <= limit,
                 "ordinary, nonempty, bounded file required")
    return p


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read_doc(path, *, pin=None):
    raw = local(path, limit=256 * 1024).read_bytes()
    if pin is not None:
        need(hashlib.sha256(raw).hexdigest() == pin, "independent manifest SHA-256 differs")
    value = json.loads(raw, object_pairs_hook=HOST.pairs)
    need(type(value) is dict, "manifest object required")
    return value


def pins():
    lines = LOCK.read_text(encoding="utf-8").splitlines()
    need(lines == (ROLE / "tui.lock").read_text(encoding="utf-8").splitlines(),
         "repository and installed TUI locks disagree")
    out = {}
    for line in (s for s in lines if s and not s.startswith("#")):
        row = re.fullmatch(r"([a-zA-Z0-9_-]+)==([a-zA-Z0-9.]+) --hash=sha256:([a-f0-9]{64})", line)
        need(row is not None, "invalid reviewed wheel pin")
        name, version, digest = row.groups()
        prefix = name.lower().replace("-", "_") + "-" + version
        need(prefix not in out, "duplicate reviewed wheel pin")
        out[prefix] = digest
    need(bool(out), "no reviewed Python wheel pins")
    return out


def wheel_set(folder, expected):
    missing, invalid, verified = [], [], {}
    for prefix, digest in sorted(expected.items()):
        names = [prefix + tag + "-none-any.whl" for tag in ("-py3", "-py2.py3")]
        found = [n for n in names if os.path.lexists(folder / n)]
        if not found:
            missing.append(names[0])
            continue
        try:
            need(len(found) == 1 and sha(local(folder / found[0], limit=48*MIB)) == digest,
                 "missing unique locked wheel bytes")
            verified[found[0]] = digest
        except (OSError, ValueError):
            invalid.append(names[0])
    return {"verified": len(verified), "required": len(expected), "missing": missing, "invalid": invalid}, verified


def gpgv_binary():
    if os.name == "nt":
        program_files = os.environ.get("ProgramW6432") or os.environ.get("ProgramFiles")
        need(program_files, "independent local gpgv unavailable")
        return Path(program_files) / "Git/usr/bin/gpgv.exe"
    return Path("/usr/bin/gpgv")


def verify_signature(media, name, keyring, fingerprint, expected_sha):
    signed = local(media / name, limit=256 * 1024)
    signature = local(media / (name + ".sig"), limit=256 * 1024)
    need(keyring is not None, "independent lab publisher keyring not supplied")
    key = local(keyring)
    need(not key.is_relative_to(media), "publisher keyring must be enrolled outside the media")
    command = local(gpgv_binary(), limit=48*MIB)
    run = subprocess.run([str(command), "--homedir", str(key.parent), "--keyring", str(key),
                          "--status-fd", "1", str(signature), str(signed)],
                         stdin=subprocess.DEVNULL, capture_output=True, timeout=15, check=False)
    need(run.returncode == 0 and len(run.stdout) <= 64 * 1024, "publisher signature did not verify")
    HOST.verified_signature(run.stdout.decode("utf-8"), fingerprint)
    need(sha(signed) == expected_sha, "verified manifest differs from reviewed bytes")


def inspect(a):
    checks, blockers = {}, []

    def step(name, work):
        try:
            evidence = work()
            checks[name] = {"status": "CHECKED", **(evidence or {})}
            return True
        except FileNotFoundError:
            why = "required local input missing"
        except (HOST.Refused, ValueError) as exc:
            # Expected validation labels, not arbitrary fields, JSON data or command output.
            why = str(exc) if type(exc) in (HOST.Refused, ValueError) else type(exc).__name__
        except (OSError, KeyError, TypeError, RecursionError, tarfile.TarError, zipfile.BadZipFile,
                subprocess.SubprocessError) as exc:
            why = type(exc).__name__
        checks[name] = {"status": "BLOCKED", "reason": why}
        blockers.append(name)
        return False

    def report():
        return {"format": 1, "scope": "disposable media only; no installation or permission to apply",
                "status": "MEDIA_CHECKED" if not blockers else "BLOCKED",
                "checks": checks, "blockers": blockers, "runtime_not_proven": DEFERRED}

    if not step("staging", lambda: {"local": bool(local(a.media, directory=True))}):
        return report()
    media = Path(os.path.abspath(a.media))
    expected = {}
    if step("wheel_lock", lambda: expected.update(pins())):
        inventory, locked = wheel_set(media, expected)
        checks["dependency_wheels"] = {
            "status": "CHECKED" if len(locked) == len(expected) else "BLOCKED", **inventory}
        if len(locked) != len(expected):
            blockers.append("dependency_wheels")
        if a.wheel_cache is not None:
            # A staging hint only: cached files are not admitted media.
            try:
                checks["advisory_cache"] = {"status": "NOT_STAGED",
                                           **wheel_set(local(a.wheel_cache, directory=True), expected)[0]}
            except (OSError, ValueError):
                checks["advisory_cache"] = {"status": "UNAVAILABLE"}
    else:
        locked = {}

    def payload_inventory():
        required = [HOST.WHEEL, *sorted(HOST.TLS), HOST.MANIFEST, HOST.MANIFEST + ".sig", HOST.OCI_PLATFORM_FILE, HOST.OCI_CONFIG_FILE]
        absent = [name for name in required if not os.path.lexists(media / name)]
        need(not absent, "missing " + ", ".join(absent))

    step("required_files", payload_inventory)
    manifest, receipt = {}, {}

    def bound_manifest():
        need(a.console is not None and a.host is not None and a.release is not None
             and a.manifest_sha256 is not None, "independent console receipt, host, release and manifest pin required")
        need(not Path(os.path.abspath(a.console)).is_relative_to(media), "console receipt must be outside the media")
        receipt.update(read_doc(a.console))
        manifest.update(read_doc(media / HOST.MANIFEST, pin=a.manifest_sha256))
        HOST.validate(manifest, receipt)
        need(all(set(manifest[k].removeprefix("sha256:")) != {"0"}
                 for k in ("image_digest", "image_id", "schema_sha256")), "placeholder image or schema identity")
        need(manifest["image_digest"] != manifest["image_id"], "OCI platform digest is not the config/image ID")
        need((manifest["host_id"], manifest["release"]) == (a.host, a.release), "wrong lab host or source revision")
        return {"host": a.host, "release": a.release, "manifest_sha256": a.manifest_sha256}

    if step("bound_manifest", bound_manifest):
        step("manifest_signature", lambda: verify_signature(
            media, HOST.MANIFEST, a.keyring, manifest["signer"], a.manifest_sha256))

        def exact_payloads():
            files = manifest["files"]
            need(len(locked) == len(expected) > 0 and files.keys() == locked.keys() | HOST.TLS | {HOST.WHEEL}
                 and all(files[name] == digest for name, digest in locked.items()),
                 "signed payload list differs from reviewed wheel lock")
            for name in sorted({HOST.WHEEL, *HOST.TLS}):
                need(sha(local(media / name, limit=48*MIB)) == files[name], "signed core/TLS asset hash differs")
            HOST.core_wheel(media / HOST.WHEEL)
            return {"locked_wheels": len(locked), "core": 1, "tls_assets": 2}

        step("manifest_payloads", exact_payloads)

        def image():
            need(a.oci is not None, "exact qualified linux/amd64 OCI archive required")
            captured={}
            seen = inspect_archive(local(a.oci, limit=20 * 1024*MIB), a.release, metadata_out=captured)
            need((seen["platform_digest"], seen["config_digest"]) == (manifest["image_digest"], manifest["image_id"]),
                 "OCI platform manifest and config must match installed manifest")
            staged={name:local(media/name,limit=HOST.OCI_METADATA_LIMIT).read_bytes() for name in (HOST.OCI_PLATFORM_FILE,HOST.OCI_CONFIG_FILE)}
            need(staged==captured,"immutable raw OCI metadata differs from the fully inspected archive")
            source=HOST.signed_image_source(manifest,staged[HOST.OCI_PLATFORM_FILE],staged[HOST.OCI_CONFIG_FILE])
            return {**{k:seen[k] for k in ("platform","platform_digest","config_digest")},
                    "verified_rootfs_layers":len(source["rootfs_diff_ids"]),"runtime_id":"NOT_OBSERVED_OFF_HOST"}

        step("oci_identity", image)

        def package_media():
            need(a.debs_sha256 is not None and a.policy is not None, "independent DEB manifest pin and deny-start policy required")
            need(a.debs_sha256 == receipt.get("debs_manifest_sha256"), "DEB manifest differs from console receipt")
            package_doc = read_doc(media / DEBS, pin=a.debs_sha256)
            rows = HOST.package_plan(package_doc, manifest, a.manifest_sha256)
            verify_signature(media, DEBS, a.keyring, manifest["signer"], a.debs_sha256)
            need(sha(local(a.policy)) == package_doc["policy_rc_sha256"], "deny-start policy hash differs")
            for row in rows:
                need(sha(local(media / row["file"], limit=400*MIB)) == row["sha256"],
                     "signed DEB payload hash differs: " + row["name"])
            return {"pinned_debs": len(rows), "dependency_closure": "NOT_RUN"}

        if a.preinstalled_packages:
            def check_no_package_transaction():
                need(a.debs_sha256 is None and a.policy is None
                     and not receipt.get("debs_manifest_sha256") and not os.path.lexists(media / DEBS)
                     and not os.path.lexists(media / (DEBS + ".sig")),
                     "preinstalled mode conflicts with a staged DEB transaction")
            if step("os_package_media", check_no_package_transaction):
                checks["os_package_media"] = {"status": "NOT_RUN", "reason": "explicit preinstalled mode; native preflight still required"}
        else:
            step("os_package_media", package_media)
    else:
        for name in ("manifest_signature", "manifest_payloads", "oci_identity", "os_package_media"):
            checks[name] = {"status": "NOT_RUN", "reason": "valid bound manifest required"}
    return report()


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("media", type=Path, help="ordinary local directory before it becomes read-only ISO/UDF")
    p.add_argument("--wheel-cache", type=Path, help="optional advisory search in separate locally held wheel cache")
    p.add_argument("--host", choices=("lab-a", "lab-b"))
    for name in ("release", "manifest-sha256", "debs-sha256"):
        p.add_argument("--" + name)
    for name in ("console", "keyring", "oci", "policy"):
        p.add_argument("--" + name, type=Path)
    p.add_argument("--preinstalled-packages", action="store_true", help="no DEB transaction on the media")
    args = p.parse_args(argv)
    for key, width in (("release", 40), ("manifest_sha256", 64), ("debs_sha256", 64)):
        val = getattr(args, key)
        if val is not None and not re.fullmatch("[0-9a-f]{%d}" % width, val):
            p.error("--" + key.replace("_", "-") + " must be exact lowercase hex")
    result = inspect(args)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["status"] == "MEDIA_CHECKED" else 3


if __name__ == "__main__":
    raise SystemExit(main())
