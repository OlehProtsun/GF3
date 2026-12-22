"""Portable encrypted stock Restic handoff for one synthetic native A point.

This is not InstalledTransfer, append-only enforcement, a restore, or D04.
No network backend, provider material, administrative action or app start.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import tempfile
import zipfile

from gfctl.adapters.independent_restic import remote_inventory
from gfctl.adapters.restic_local import LocalRepository
from gfctl.adapters.restic_pins import platform_pin
from gfctl.core.backup import DB, MANIFEST, MEDIA, verify
from gfctl.core.backup_fs import digest_file, mkdir, new_file, pairs, private, reader, regular, sync_dir

FORMAT = "gfctl-r4-d04-portable/1"
ESCROW = "gfctl-r4-d04-escrow/1"
BINDING = "gfctl-r4-d04-b-public/1"
CHUNK = "gfctl-r4-d04-sealed-chunk/1"
TOOL = "94176a04a8a8fa785c90e4ad8591cbc44bf850d3"
APP = "3da3c9d10177e75ceeb9508dcecfe7fd06049492"
OCI = "sha256:4c1b3242a7d09a785451ff86f10f7c2d7f03132a926e11e0309ad3da8e49456d"
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
DIGEST = r"[a-f0-9]{64}"
PARTS = ("manifest", "sqlite", "seed", "new")
BLOCK = 46 << 10
MAX_PLAIN = 5 << 20
MAX_ARCHIVE = 24 << 20
MAX_MEMBERS = 512
REPO_PATH = re.compile(r"repository/(?:config|(?:index|keys|snapshots)/[a-f0-9]{64}|data/[a-f0-9]{2}/[a-f0-9]{64})")


def require(ok, label):
    if not ok:
        raise ValueError(label)


def match(pattern, value):
    return type(value) is str and re.fullmatch(pattern, value) is not None


def canonical(obj):
    return (json.dumps(obj, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False) + "\n").encode()


def read_limited(path, limit):
    require(0 < regular(path).st_size <= limit, "bounded private file required")
    with reader(path) as stream:
        raw = stream.read(limit + 1)
    require(0 < len(raw) <= limit, "bounded private file required")
    return raw


def durable(path, data):
    with new_file(path) as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    sync_dir(path.parent)


def local_lab():
    require(sys.platform == "linux" and os.geteuid() != 0 and not os.path.lexists("/opt/gf"),
            "only unprivileged disposable Linux LAB")


def binary_pin(binary):
    _, pin, name = platform_pin()
    info = regular(binary)
    require(binary.name == name and not info.st_mode & 0o6022 and os.access(binary, os.X_OK)
            and digest_file(binary)[1] == pin, "unqualified fixed Restic binary")
    return pin


def openssl(args, data=None, *, source_fds=()):
    cmd = ["/usr/bin/openssl", *args]
    p = subprocess.run(cmd, input=data, stdin=subprocess.DEVNULL if data is None else None,
                       capture_output=True, timeout=30, check=False, pass_fds=source_fds,
                       env={"HOME":"/nonexistent", "PATH":"/usr/bin:/bin", "LC_ALL":"C", "TZ":"UTC"})
    require(p.returncode == 0 and len(p.stdout) <= 65536, "OpenSSL rejected the fixed LAB operation")
    return p.stdout


def recipient(public, binding):
    require(type(binding) is dict and set(binding) == {"format", "vm_uuid", "public_sha256", "spki_sha256"}
            and binding["format"] == BINDING and match(UUID, binding["vm_uuid"])
            and len(public) <= 16384
            and re.fullmatch(rb"-----BEGIN CERTIFICATE-----\r?\n[A-Za-z0-9+/=\r\n]+-----END CERTIFICATE-----[ \r\n]*", public)
            and hashlib.sha256(public).hexdigest() == binding["public_sha256"],
            "no independently pinned disposable B public certificate")
    openssl(["x509","-noout","-checkend","0"],public)
    key = openssl(["x509","-noout","-pubkey"],public)
    der = openssl(["pkey","-pubin","-outform","DER"],key)
    description = openssl(["rsa","-pubin","-text","-noout"],key)
    size = re.search(rb"^Public-Key: \(([0-9]+) bit\)",description,re.MULTILINE)
    require(hashlib.sha256(der).hexdigest() == binding["spki_sha256"] and size is not None
            and 3072 <= int(size[1]) <= 8192, "wrong or unsupported B certificate key")
    return binding


def wrap(home, public, binding, record):
    recipient(public,binding)
    cert = home/"recipient.pem"
    durable(cert,public)
    sealed = openssl(["cms","-encrypt","-binary","-outform","DER","-aes-256-gcm","-recip",str(cert),
                      "-keyopt","rsa_padding_mode:oaep","-keyopt","rsa_oaep_md:sha256"],canonical(record))
    require(bool(sealed), "empty sealed B escrow")
    return sealed


def source_fields(source):
    exact = {"tool_sha", "app_sha", "image_digest", "vm_uuid", "boot_id", "synthetic_run_id", "enrollment_manifest_sha256",
             "backup_id", "manifest_sha256", "media"}
    require(type(source) is dict and set(source) == exact and source["tool_sha"] == TOOL
            and source["app_sha"] == APP and source["image_digest"] == OCI
            and all(match(UUID, source[k]) for k in ("vm_uuid", "boot_id"))
            and match(r"[a-f0-9]{32}", source["synthetic_run_id"])
            and match(r"gf-[a-f0-9]{32}", source["backup_id"])
            and all(match(DIGEST, source[k]) for k in ("manifest_sha256", "enrollment_manifest_sha256")),
            "native sealed A provenance required")
    media = source["media"]
    require(type(media) is dict and set(media) == {"seed", "new"}, "exact original and app-created media required")
    for item in media.values():
        require(type(item) is dict and set(item) == {"member","size","sha256"}
                and match(r"communication-gifs/[a-f0-9]{32}\.gif", item["member"])
                and type(item["size"]) is int and 0 < item["size"] <= 3 << 20
                and match(DIGEST, item["sha256"]), "invalid independently read media")
    require(media["seed"]["member"] != media["new"]["member"], "ambiguous media coordinate")
    return source


def bind_doc(doc, source):
    source_fields(source)
    require(doc["backup_id"] == source["backup_id"] and doc["backup_type"] == "full-dr"
            and doc["compatibility"]["release"] == APP and doc["compatibility"]["image_digest"] == OCI
            and len(doc["compatibility"]["ef_prefix"]) == 90 and doc.get("restore_evidence") == [],
            "different sealed source or unsupported recovery point")
    files = {f["name"]: f for f in doc["files"]}
    require(len(doc["files"]) == 3 and set(files) == {DB, *(f["member"] for f in source["media"].values())}
            and sum(f["size"] for f in files.values()) <= MAX_PLAIN, "unexpected or oversized synthetic source members")
    for media in source["media"].values():
        require(files[media["member"]] == {"name":media["member"],"size":media["size"],
                                             "sha256":media["sha256"],"mode":"0600"}, "media differs from application proof")


def collect(target, source, pull):
    """The callback accepts fixed part/offset only. No path or credentials cross it."""
    from time import monotonic
    source_fields(source)
    filenames = {"manifest": MANIFEST, "sqlite": DB, **{k: v["member"] for k, v in source["media"].items()}}
    mkdir(target, MEDIA)
    remaining = MAX_PLAIN + (128 << 10)
    deadline = monotonic() + 180
    for part in PARTS:
        offset, total = 0, None
        with new_file(target / filenames[part]) as stream:
            while total is None or offset < total:
                require(monotonic() < deadline, "bounded source handoff deadline")
                frame = pull(part, offset)
                require(type(frame) is dict and set(frame) == {"format", "part", "offset", "total", "bytes"}
                        and frame["format"] == CHUNK and frame["part"] == part
                        and type(frame["offset"]) is int and frame["offset"] == offset
                        and type(frame["total"]) is int and 0 < frame["total"] <= remaining
                        and (total is None or total == frame["total"])
                        and type(frame["bytes"]) is str and len(frame["bytes"]) <= 4*((BLOCK+2)//3),
                        "misbound or oversized source frame")
                total = frame["total"]
                data = base64.b64decode(frame["bytes"], validate=True)
                require(len(data) == min(BLOCK, total-offset), "short or oversized source chunk")
                stream.write(data)
                offset += len(data)
            stream.flush()
            os.fsync(stream.fileno())
        remaining -= total
    sync_dir(target / MEDIA)
    sync_dir(target)
    return verify(target, source["manifest_sha256"])


def layout(path):
    require(REPO_PATH.fullmatch(path) is not None, "foreign encrypted repository member")
    if path.startswith("repository/data/"):
        _, _, shard, name = path.split("/")
        require(name[:2] == shard, "invalid encrypted pack shard")
    return path


def repository_files(repo):
    result, total = {}, 0
    for current, dirs, names in os.walk(repo, followlinks=False):
        for name in dirs:
            require(stat.S_ISDIR((Path(current)/name).lstat().st_mode), "foreign encrypted repository directory")
        for name in names:
            item = Path(current)/name
            relative = layout("repository/" + item.relative_to(repo).as_posix())
            size = regular(item).st_size
            require(0 < size <= MAX_ARCHIVE and len(result) < MAX_MEMBERS, "encrypted repository bound")
            total += size
            require(total <= MAX_ARCHIVE, "encrypted repository bound")
            n, key = digest_file(item)
            require(n == size, "ciphertext changed during inventory")
            result[relative] = {"size": n,"sha256": key}
    return result


def zip_entry(name):
    entry = zipfile.ZipInfo(name)
    entry.create_system = 3
    entry.external_attr = (stat.S_IFREG | 0o600) << 16
    return entry


def write_capsule(path, repo, doc):
    with new_file(path) as out:
        with zipfile.ZipFile(out, "w", allowZip64=False) as package:
            package.writestr(zip_entry("handoff.json"), canonical(doc))
            for name, fact in sorted(doc["repository_files"].items()):
                file = repo.parent / name
                with package.open(zip_entry(name), "w") as member:
                    require(digest_file(file, copy_to=member) == (fact["size"], fact["sha256"]),
                            "encrypted repository changed since verification")
        out.flush()
        os.fsync(out.fileno())
    sync_dir(path.parent)
    require(regular(path).st_size <= MAX_ARCHIVE + (1 << 20), "oversized capsule")


def build(work, transport, escrow, binary, public, binding, source, pull):
    """Build only from a prior independently verified native stock A backup."""
    local_lab()
    for path in (work, transport, escrow):
        private(path, True)
        require(not any(path.iterdir()), "fresh private work and separate output required")
    roots = (work, transport, escrow)
    require(all(a != b and not a.is_relative_to(b) and not b.is_relative_to(a)
                for i, a in enumerate(roots) for b in roots[i+1:]), "distinct LAB custody roots required")
    source_fields(source)
    recipient(public, binding)
    require(source["vm_uuid"] != binding["vm_uuid"], "same-host recovery recipient refused")
    pin = binary_pin(binary)
    with tempfile.TemporaryDirectory(prefix="portable-d04-", dir=work) as td:
        tmp = Path(td)
        bundle = mkdir(tmp, "sealed-native-copy")
        verified_archive = collect(bundle, source, pull)
        bind_doc(verified_archive, source)
        repo = LocalRepository.initialize(mkdir(tmp, "transport"), binary, pin)
        uploaded = repo.uploader().upload(bundle)
        checked = repo.verifier().check(uploaded["snapshot"])
        require(checked["stage"] == "VERIFIED" and checked["manifest"] == source["manifest_sha256"]
                and checked["backup_id"] == source["backup_id"] and checked["backup_type"] == "full-dr"
                and repo.snapshot_ids() == {checked["snapshot"]}, "unexpected stock verification")
        repository = repo._identity()
        password = secrets.token_urlsafe(32)
        recovery = tmp / "separate-b-password"
        durable(recovery, (password + "\n").encode("ascii"))
        repo._exec(["key", "add", "--new-password-file", str(recovery)])
        verifier = CapsuleReader(repo.lab, binary, pin)
        verifier.key = recovery
        require(verifier._identity() == repository, "independent recovery password was not admitted")
        ib = {"format": ESCROW, "repository_id": repository, "snapshot": checked["snapshot"],
              "manifest_sha256": source["manifest_sha256"], "password": password}
        protected = wrap(mkdir(tmp, "public-certificate"), public, binding, ib)
        meta = {"format":FORMAT, "source":source, "recovery_vm_uuid":binding["vm_uuid"],
                "recipient_public_sha256":binding["public_sha256"],"recipient_spki_sha256":binding["spki_sha256"],
                "snapshot":checked["snapshot"], "repository_id":repository, "captured_at":checked["captured_at"],
                "escrow_sha256":hashlib.sha256(protected).hexdigest(), "repository_files":repository_files(repo.repo)}
        archive = transport / "portable-restic.zip"
        write_capsule(archive, repo.repo, meta)
        durable(escrow / "recovery-key.cms", protected)
        result = evidence(meta, digest_file(archive)[1])
    durable(transport / "portable-handoff.json", canonical(result))
    return result


def evidence(meta, pin):
    return {"scope":FORMAT, "capsule_sha256":pin, "repository_id":meta["repository_id"], "snapshot":meta["snapshot"],
            "backup_id":meta["source"]["backup_id"], "manifest_sha256":meta["source"]["manifest_sha256"],
            "source_vm_uuid":meta["source"]["vm_uuid"], "recovery_vm_uuid":meta["recovery_vm_uuid"],
            "escrow_sha256":meta["escrow_sha256"],"restic_read_data_verified":True,
            "network_offsite":False,"append_only_qualified":False,"restore_tested":False,"d04_qualified":False}


class CapsuleReader(LocalRepository):
    def _exec(self, args, *, cwd=None):
        require(bool(args) and args[0] in {"cat","snapshots","check","dump","ls"}, "portable verification only")
        return super()._exec(["--no-lock", *args], cwd=cwd)


def admit_archive(archive, capsule_pin, lab):
    require(match(DIGEST, capsule_pin), "missing out-of-band capsule pin")
    # Hash and parse the exact same bounded bytes. Do not reopen an approved
    # pathname, which could now name different ciphertext.
    raw = read_limited(archive, MAX_ARCHIVE+(1<<20))
    require(hashlib.sha256(raw).hexdigest() == capsule_pin, "wrong out-of-band capsule pin")
    with zipfile.ZipFile(io.BytesIO(raw)) as package:
        members = package.infolist()
        names = {entry.filename for entry in members}
        require(1 < len(members) <= MAX_MEMBERS+1 and len(names)==len(members) and "handoff.json" in names,
                "ambiguous or oversized portable capsule")
        require(all(entry.compress_type == zipfile.ZIP_STORED and entry.file_size == entry.compress_size
                    and stat.S_ISREG(entry.external_attr>>16) and not entry.flag_bits & 1 and entry.file_size > 0
                    for entry in members) and sum(x.file_size for x in members) <= MAX_ARCHIVE+(128<<10),
                "foreign ZIP type or size")
        require(package.getinfo("handoff.json").file_size <= (128<<10), "oversized portable metadata")
        encoded = package.read("handoff.json")
        doc = json.loads(encoded, object_pairs_hook=pairs)
        require(canonical(doc) == encoded and type(doc) is dict and set(doc) ==
                {"format","source","recovery_vm_uuid","recipient_public_sha256","recipient_spki_sha256",
                 "repository_id","snapshot","captured_at","escrow_sha256","repository_files"}
                and doc["format"] == FORMAT and match(UUID, doc["recovery_vm_uuid"])
                and match(DIGEST, doc["recipient_spki_sha256"])
                and all(match(DIGEST, doc[k]) for k in ("repository_id","snapshot","escrow_sha256","recipient_public_sha256")),
                "unknown portable capsule metadata")
        source_fields(doc["source"])
        require(doc["recovery_vm_uuid"] != doc["source"]["vm_uuid"], "source/recovery identity isolation")
        files = doc["repository_files"]
        require(type(files) is dict and set(files) == names-{"handoff.json"} and "repository/config" in files
                and {n for n in files if n.startswith("repository/snapshots/")} == {"repository/snapshots/"+doc["snapshot"]},
                "incomplete or foreign encrypted repository")
        for name, info in files.items():
            layout(name)
            require(type(info) is dict and set(info)=={"size","sha256"} and type(info["size"]) is int
                    and info["size"] == package.getinfo(name).file_size and match(DIGEST, info["sha256"]),
                    "wrong encrypted repository inventory")
        repo = mkdir(lab, "repository")
        for d in ("data","index","keys","locks","snapshots"):
            mkdir(repo,d)
        for name, info in sorted(files.items()):
            path = lab / name
            if not path.parent.exists():
                mkdir(path.parent.parent,path.parent.name)
            with package.open(name) as stream, new_file(path) as out:
                data = stream.read(info["size"] + 1)
                require(len(data) == info["size"] and hashlib.sha256(data).hexdigest() == info["sha256"],
                        "ciphertext entry differs from inventory")
                out.write(data)
    return doc


def verify_capsule(work, archive, capsule_pin, escrow, recipient_cert, recipient_private, binary, expected_b):
    """Check ciphertext, exact point and inventory; never extract the GF3 data."""
    local_lab()
    private(work, True)
    require(match(UUID, expected_b), "explicit independently enrolled B UUID required")
    pin = binary_pin(binary)
    with tempfile.TemporaryDirectory(prefix="offline-b-verify-", dir=work) as td:
        lab = Path(td)
        meta = admit_archive(archive, capsule_pin, lab)
        require(expected_b == meta["recovery_vm_uuid"], "wrong B identity for separately delivered escrow")
        sealed = read_limited(escrow,65536)
        require(hashlib.sha256(sealed).hexdigest() == meta["escrow_sha256"], "wrong separately delivered escrow")
        public = read_limited(recipient_cert, 16384)
        recipient(public, {"format":BINDING,"vm_uuid":expected_b,"public_sha256":meta["recipient_public_sha256"],
                           "spki_sha256":meta["recipient_spki_sha256"]})
        cert = lab / "checked-recipient.pem"
        durable(cert, public)
        private(recipient_private)
        # Bind the verified public bytes and private descriptor to this invocation.
        # No password prompt, user-home config, network, or plaintext receipt file.
        with reader(recipient_private) as secret:
            info = os.fstat(secret.fileno())
            require(0 < info.st_size <= 16384 and stat.S_IMODE(info.st_mode) == 0o600
                    and info.st_uid == os.geteuid(), "invalid private LAB recipient material")
            fd = secret.fileno()
            recovered_raw = openssl(["cms","-decrypt","-binary","-inform","DER","-recip",str(cert),
                                     "-inkey",f"/proc/self/fd/{fd}","-passin","pass:"],sealed,source_fds=(fd,))
        require(len(recovered_raw) <= 4096, "oversized decrypted escrow")
        recovered = json.loads(recovered_raw, object_pairs_hook=pairs)
        require(type(recovered) is dict and set(recovered)=={"format","repository_id","snapshot","manifest_sha256","password"}
                and recovered["format"]==ESCROW and recovered["repository_id"] == meta["repository_id"]
                and recovered["snapshot"] == meta["snapshot"]
                and recovered["manifest_sha256"] == meta["source"]["manifest_sha256"]
                and match(r"[A-Za-z0-9_-]{43}", recovered["password"]), "foreign or invalid recovery credential envelope")
        for name in ("receipts","cache","temp","fake-home","restores"):
            mkdir(lab,name)
        durable(lab/"identity.json",canonical({"repository_id":meta["repository_id"]}))
        durable(lab/"passphrase.fixture",(recovered["password"]+"\n").encode("ascii"))
        repo = CapsuleReader(lab,binary,pin)
        require(repo._identity()==meta["repository_id"] and repo.snapshot_ids()=={meta["snapshot"]},
                "wrong decrypted repository or snapshot")
        repo._exec(["check","--read-data"])
        data = repo._exec(["dump",meta["snapshot"],"/"+MANIFEST]).encode()
        require(len(data) <= (128<<10) and hashlib.sha256(data).hexdigest()==meta["source"]["manifest_sha256"],
                "wrong recovered manifest")
        doc = json.loads(data,object_pairs_hook=pairs)
        bind_doc(doc,meta["source"])
        require(doc["captured_at"]==meta["captured_at"],"wrong captured-at identity")
        remote_inventory(repo._exec(["ls","--json",meta["snapshot"]]),doc,len(data),meta["snapshot"])
    return evidence(meta, capsule_pin)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("verify-work","capsule","escrow","recipient-cert","recipient-private","restic"):
        p.add_argument("--"+name, type=Path, required=True)
    p.add_argument("--capsule-sha256", required=True)
    p.add_argument("--expected-b", required=True)
    a = p.parse_args()
    try:
        out = verify_capsule(a.verify_work, a.capsule, a.capsule_sha256, a.escrow, a.recipient_cert, a.recipient_private, a.restic, a.expected_b)
    except Exception:
        print("D04_PORTABLE_REFUSED", file=sys.stderr)
        raise SystemExit(3)
    print(canonical(out).decode(), end="")
