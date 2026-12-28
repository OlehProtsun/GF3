"""Sign and package already-qualified GFCTL TOOL bytes with separate SSH roles."""
import argparse
from io import BytesIO
from pathlib import Path
import stat
import subprocess
import sys
from zipfile import ZIP_STORED, ZipFile, ZipInfo

# Resolve TRUSTED source relative to the installed publisher, never the input checkout.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/gfctl-live-placement"))
from live_wire import ENV, HEX64, canonical, key_role, match, need, public, sha, stamp, verify
from tool_release import MAX_ARCHIVE, core_approval, unpack_release

MANIFEST = "application/vnd.oci.image.manifest.v1+json"
CONFIG = "application/vnd.oci.empty.v1+json"
LAYER = "application/vnd.gfctl.tool.channel.v1+zip"
LAYOUT = "application/vnd.oci.image.index.v1+json"
PACKAGE = "olehprotsun/gfctl-tool"
FILES = ("gfctl-tool.zip", "gfctl-tool.zip.sig", "gfctl-tool.core.sig")


def read(path, limit):
    initial = path.lstat()
    need(stat.S_ISREG(initial.st_mode) and initial.st_nlink == 1 and
         0 < initial.st_size <= limit, "invalid-publisher-input")
    with path.open("rb") as source:
        result = source.read(limit + 1)
    final = path.lstat()
    need(stamp(initial) == stamp(final) and len(result) == initial.st_size, "publisher-input-changed")
    return result


def captured(path, digest):
    raw = read(path, MAX_ARCHIVE)
    need(match(HEX64, digest) and sha(raw) == digest, "qualified-tool-digest-differs")
    return raw


def sign(raw, private, allowed, role):
    public(allowed, role)
    private = private.absolute()
    need(stat.S_IMODE(private.lstat().st_mode) & 0o077 == 0, "private-key-mode-required")
    _, namespace = key_role(role)
    signed = subprocess.run(
        ["/usr/bin/ssh-keygen", "-Y", "sign", "-f", str(private), "-n", namespace],
        input=raw, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=ENV, cwd="/", timeout=10,
        check=True,
    ).stdout
    verify(raw, signed, allowed, role)
    return signed


def check_authorities(release, core):
    need(public(release, "tool-release") != public(core, "tool-core"),
         "tool-authorities-must-be-independent")


def layer(payload, signature, core_signature):
    output = BytesIO()
    with ZipFile(output, "w", allowZip64=False) as archive:
        for name, value in zip(FILES, (payload, signature, core_signature)):
            info = ZipInfo(name)
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o444) << 16
            archive.writestr(info, value, compress_type=ZIP_STORED)
    return output.getvalue()


def descriptor(kind, raw):
    return {"mediaType": kind, "size": len(raw), "digest": "sha256:" + sha(raw)}


def oci(layer_bytes, source):
    config = b"{}"
    manifest = canonical({
        "schemaVersion": 2, "mediaType": MANIFEST, "config": descriptor(CONFIG, config),
        "layers": [descriptor(LAYER, layer_bytes)],
        "annotations": {"org.opencontainers.image.source": "https://github.com/" + source},
    })
    return config, manifest


def layout(path, config, manifest, layer_bytes):
    path.mkdir(mode=0o700)
    blobs = path / "blobs" / "sha256"
    blobs.mkdir(parents=True)
    for raw in (config, manifest, layer_bytes):
        (blobs / sha(raw)).write_bytes(raw)
    (path / "oci-layout").write_bytes(canonical({"imageLayoutVersion": "1.0.0"}))
    (path / "index.json").write_bytes(canonical({
        "schemaVersion": 2, "mediaType": LAYOUT,
        "manifests": [{**descriptor(MANIFEST, manifest),
                       "annotations": {"org.opencontainers.image.ref.name": "stable"}}],
    }))


def local_sink(path, payload, signature, core_signature):
    path.mkdir(mode=0o700)
    digest = sha(payload)
    (path / (digest + ".zip")).write_bytes(payload)
    (path / (digest + ".zip.sig")).write_bytes(signature)
    (path / (digest + ".core.sig")).write_bytes(core_signature)
    stage = path / "stable.next"
    stage.write_bytes(canonical({"kind": "gfctl-tool-channel/1", "sha256": digest}))
    stage.rename(path / "stable.json")


def assemble(payload, signature, core_signature, release_allowed, core_allowed):
    check_authorities(release_allowed, core_allowed)
    manifest, _ = unpack_release(payload)
    verify(payload, signature, release_allowed, "tool-release")
    verify(core_approval(manifest), core_signature, core_allowed, "tool-core")
    return manifest["build"]["repository"], layer(payload, signature, core_signature)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("sign-release", "sign-core", "assemble"):
        command = sub.add_parser(action, allow_abbrev=False)
        command.add_argument("--archive", required=True, type=Path)
        command.add_argument("--expected-sha256", required=True)
        command.add_argument("--release-allowed", required=True, type=Path)
        command.add_argument("--core-allowed", required=True, type=Path)
        if action.startswith("sign-"):
            command.add_argument("--key", required=True, type=Path)
            command.add_argument("--output", required=True, type=Path)
        else:
            release = command.add_mutually_exclusive_group(required=True)
            release.add_argument("--release-key", type=Path)
            release.add_argument("--release-signature", type=Path)
            core = command.add_mutually_exclusive_group(required=True)
            core.add_argument("--core-key", type=Path)
            core.add_argument("--core-signature", type=Path)
            command.add_argument("--oci-layout", required=True, type=Path)
            command.add_argument("--local-sink", type=Path)
    args = parser.parse_args()
    payload = captured(args.archive, args.expected_sha256)
    manifest, _ = unpack_release(payload)
    release_allowed, core_allowed = read(args.release_allowed, 512), read(args.core_allowed, 512)
    check_authorities(release_allowed, core_allowed)
    core_subject = core_approval(manifest)
    if args.action.startswith("sign-"):
        is_core = args.action == "sign-core"
        signed = sign(core_subject if is_core else payload, args.key,
                      core_allowed if is_core else release_allowed, "tool-core" if is_core else "tool-release")
        with args.output.open("xb") as target:
            target.write(signed)
        return
    signature = (sign(payload, args.release_key, release_allowed, "tool-release") if args.release_key
                 else read(args.release_signature, 2048))
    proof = (sign(core_subject, args.core_key, core_allowed, "tool-core") if args.core_key
             else read(args.core_signature, 2048))
    repository, encoded = assemble(payload, signature, proof, release_allowed, core_allowed)
    config, manifest = oci(encoded, repository)
    layout(args.oci_layout, config, manifest, encoded)
    if args.local_sink is not None:
        local_sink(args.local_sink, payload, signature, proof)
    print("sha256:" + sha(manifest))


if __name__ == "__main__":
    main()
