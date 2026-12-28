"""Build the same unsigned TOOL release artifact for LAB and CI."""
import argparse
from pathlib import Path
import stat

from live_wire import doc, need, sha
from tool_release import COMPONENTS, MAX_EXPANDED, MAX_MEMBERS, build_release, core_approval, unpack_release


def members(root):
    values = {}
    total = 0
    for part in COMPONENTS:
        directory = root / part
        need(stat.S_ISDIR(directory.lstat().st_mode) and not directory.is_symlink(),
             "tool-component-must-be-a-directory")
        for path in directory.rglob("*"):
            info = path.lstat()
            if stat.S_ISDIR(info.st_mode):
                continue
            need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "non-regular-tool-build-input")
            total += info.st_size
            need(total <= MAX_EXPANDED and len(values) < MAX_MEMBERS, "tool-build-input-too-large")
            with path.open("rb") as source:
                body = source.read(info.st_size + 1)
            need(len(body) == info.st_size, "tool-build-input-changed")
            values[path.relative_to(root).as_posix()] = body
    return values


def checkout(root, runtime):
    from live_bundle import files, lock

    app = root / "tools/gfctl"
    expected = lock((app / "requirements-tui.lock").read_bytes())
    # LAB can reuse the locked wheels from the old installation kit. CI uses
    # the exact same wheel bytes from pip download --require-hashes.
    archive = None if runtime.is_dir() else files(runtime.read_bytes(), 20 << 20, 64)
    values = {}
    for name, digest in expected.items():
        raw = (runtime / name).read_bytes() if archive is None else archive["wheels/" + name]
        need(sha(raw) == digest, "tool-wheel-differs-from-lock")
        for path, data in files(raw, 24 << 20, 800).items():
            key = "core/" + path
            need(key not in values, "duplicate-tool-dependency")
            values[key] = data
    for folder, prefix in (("gfctl", "core/gfctl"), ("tool-core", "core"), ("tool-ui", "ui")):
        source = app / folder
        need(stat.S_ISDIR(source.lstat().st_mode), "missing-tool-source")
        for path in source.rglob("*"):
            need(not path.is_symlink(), "linked-tool-source")
            if path.suffix in (".py", ".tcss"):
                name = prefix + "/" + path.relative_to(source).as_posix()
                need(name not in values and stat.S_ISREG(path.lstat().st_mode), "foreign-tool-source")
                values[name] = path.read_bytes()
    return values


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--metadata", required=True, type=Path)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--source-root", type=Path)
    parser.add_argument("--runtime", type=Path, help="locked wheelhouse or frozen PYZ for --source-root")
    inputs.add_argument("--components", type=Path, help="directory with core/ and ui/")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--core-approval", type=Path, help="unsigned Core approval subject")
    args = parser.parse_args()
    with args.metadata.open("rb") as source:
        metadata = source.read(16385)
    need(len(metadata) <= 16384, "tool-build-metadata-too-large")
    need(bool(args.source_root) == bool(args.runtime), "source-and-runtime-required-together")
    if args.source_root and (args.source_root / ".git").exists():
        import subprocess
        def git(*args):
            return subprocess.check_output(["git", "-C", args_root, *args])
        args_root = args.source_root
        need(git("rev-parse", "HEAD").decode().strip() == doc(metadata)["source"]
             and not git("status", "--porcelain", "--untracked-files=all", "--", "tools/gfctl"),
             "tool-build-requires-clean-source")
    values = checkout(args.source_root, args.runtime) if args.source_root else members(args.components)
    package = build_release(doc(metadata), values)
    with args.output.open("xb") as target:
        target.write(package)
    if args.core_approval is not None:
        manifest, _ = unpack_release(package)
        with args.core_approval.open("xb") as target:
            target.write(core_approval(manifest))
    print(sha(package))


if __name__ == "__main__":
    main()
