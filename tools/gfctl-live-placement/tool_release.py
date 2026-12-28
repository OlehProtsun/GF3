"""Build and admit the complete, separately scoped UI and Core release bytes."""
import io
import re
import stat
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from live_bundle import files
from live_wire import HEX40, HEX64, canonical, doc, match, need, public, sha, verify

KIND = "gfctl-tool-release/1"
MAX_ARCHIVE = 24 << 20
MAX_EXPANDED = 64 << 20
MAX_MEMBERS = 2500
MEMBER_MODE = stat.S_IFREG | 0o444
MANIFEST = "release.json"
COMPONENTS = ("core", "ui")
VERSION = r"(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}"
COMPATIBILITY = {"platform", "launcher", "api", "config"}
BUILD = {"repository", "publisher", "workflow", "event", "checks"}
META = {"kind", "channel", "version", "source", "compatibility", "build", "summary"}
NON_PYTHON = (".pth", ".pyc", ".pyo", ".pyd", ".exe", ".dll", ".so", ".dylib", ".zip", ".whl", ".pyz")
STARTUP_NAMES = {"__pycache__", "sitecustomize.py", "usercustomize.py"}


def version(value):
    need(match(VERSION, value), "invalid-tool-release-version")
    return tuple(map(int, value.split(".")))


def metadata(row):
    need(set(row) == META and row["kind"] == KIND and row["channel"] == "stable"
         and match(HEX40, row["source"]) and row["source"] != "0" * 40, "invalid-tool-release-identity")
    version(row["version"])
    compat = row["compatibility"]
    need(type(compat) is dict and compat.keys() == COMPATIBILITY and compat["platform"] == "linux"
         and all(type(compat[k]) is int and 0 < compat[k] <= 65535
                 for k in COMPATIBILITY - {"platform"}), "invalid-tool-compatibility")
    build = row["build"]
    need(type(build) is dict and build.keys() == BUILD
         and all(match(r"[A-Za-z0-9_.@/-]{1,160}", build[k]) for k in BUILD - {"checks"}),
         "invalid-tool-build")
    checks = build["checks"]
    need(type(checks) is list and 0 < len(checks) <= 24
         and all(match(r"[A-Za-z0-9_.-]{1,80}", item) for item in checks)
         and checks == sorted(set(checks)), "invalid-tool-required-checks")
    summary = row["summary"]
    need(type(summary) is str and 0 < len(summary) <= 240 and summary.isprintable(),
         "invalid-tool-summary")


def inventory(values):
    members = {part: {} for part in COMPONENTS}
    need(0 < len(values) < MAX_MEMBERS, "invalid-tool-member-count")
    for path, body in sorted(values.items()):
        part, _, name = path.partition("/")
        folded = name.casefold()
        need(part in members and bool(name) and not folded.endswith(NON_PYTHON)
             and not STARTUP_NAMES.intersection(folded.split("/")), "forbidden-tool-member")
        members[part][name] = {"size": len(body), "sha256": sha(body)}
    need(all(members.values()), "incomplete-tool-release")
    return members


def unpack_release(raw):
    need(0 < len(raw) <= MAX_ARCHIVE, "invalid-tool-archive-size")
    captured = files(raw, MAX_EXPANDED, MAX_MEMBERS, exact_mode=MEMBER_MODE)
    document = captured.pop(MANIFEST, None)
    need(document is not None and len(document) <= 512 << 10, "missing-tool-release-manifest")
    manifest = doc(document)
    need(manifest.keys() == META | {"members"}, "invalid-tool-release-manifest")
    metadata({key: manifest[key] for key in META})
    expected = inventory(captured)
    # Canonical comparison distinguishes booleans from integers in the signed inventory.
    need(canonical(manifest["members"]) == canonical(expected), "tool-inventory-differs")
    return manifest, captured


def build_release(meta, values):
    metadata(meta)
    manifest = canonical({**meta, "members": inventory(values)})
    need(sum(map(len, values.values())) + len(manifest) <= MAX_EXPANDED, "tool-release-too-large")
    output = io.BytesIO()
    with ZipFile(output, "w", allowZip64=False) as archive:
        for path, body in sorted({**values, MANIFEST: manifest}.items()):
            info = ZipInfo(path)
            info.create_system = 3
            info.external_attr = MEMBER_MODE << 16
            archive.writestr(info, body, compress_type=ZIP_DEFLATED, compresslevel=9)
    raw = output.getvalue()
    unpack_release(raw)
    return raw


def component_digest(manifest, part):
    return sha(canonical(manifest["members"][part]))


def core_approval(manifest):
    return canonical({"kind": "gfctl-tool-core-approval/1", "channel": manifest["channel"],
                      "compatibility": manifest["compatibility"],
                      "core_sha256": component_digest(manifest, "core")})


def admit_release(raw, signature, *, release_key, build_policy, compatibility,
                  active_core, accepted_version, rejected, core_key=None, core_signature=None):
    """Authenticate and classify against the installed pair before using any candidate bytes."""
    need(0 < len(raw) <= MAX_ARCHIVE, "invalid-tool-archive-size")
    need(sha(raw) not in rejected, "rejected-tool-release")
    verify(raw, signature, release_key, "tool-release")
    manifest, values = unpack_release(raw)
    need(version(manifest["version"]) > version(accepted_version), "tool-version-replay-or-downgrade")
    need(manifest["compatibility"] == compatibility, "incompatible-tool-release")
    build = manifest["build"]
    need(build_policy.keys() == BUILD
         and all(build[key] == build_policy[key] for key in BUILD - {"checks"})
         and set(build_policy["checks"]) <= set(build["checks"]), "unapproved-tool-build")
    need(match(HEX64, active_core), "unknown-installed-tool-core")
    if component_digest(manifest, "core") != active_core:
        need(core_key is not None and core_signature is not None, "tool-core-approval-required")
        need(public(release_key, "tool-release") != public(core_key, "tool-core"),
             "tool-authorities-must-be-independent")
        verify(core_approval(manifest), core_signature, core_key, "tool-core")
    return manifest, values
