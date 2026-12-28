import argparse
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from publisher import read
from tool_release import MAX_ARCHIVE, unpack_release

DRIVER = """
import asyncio
import resource
import sys
resource.setrlimit(resource.RLIMIT_NPROC, (32, 32))
resource.setrlimit(resource.RLIMIT_AS, (384 << 20, 384 << 20))
sys.path.extend(("/candidate/core", "/candidate/ui"))
import console
import dashboard
from textual.widgets import Button, Static

async def smoke(version):
    if console.API != 1 or not callable(dashboard.run):
        raise RuntimeError("unsupported installed TOOL entry point")
    app = dashboard.Dashboard({"version": version, "allowed": ["quit", "update"]})
    async with app.run_test(size=(80, 24)) as pilot:
        heading = app.query_one("#heading", Static)
        quit_button = app.query_one("#quit", Button)
        if version not in str(heading.content) or heading.region.height == 0 or not quit_button.visible:
            raise RuntimeError("missing installed TOOL menu")
        await pilot.press("q")
    if app.return_value != "quit":
        raise RuntimeError("installed TOOL did not return Quit")

asyncio.run(smoke(sys.argv[1]))
"""


def smoke(archive):
    manifest, values = unpack_release(read(archive, MAX_ARCHIVE))
    with tempfile.TemporaryDirectory(prefix="gfctl-tool-smoke-") as directory:
        slot = Path(directory)
        for name, body in values.items():
            path = slot / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
        slot.chmod(0o755)
        for path in slot.rglob("*"):
            path.chmod(0o755 if path.is_dir() else 0o644)
        # Bind only the extracted package and system runtime. The candidate has no
        # shared runner filesystem, credentials, command files, or network.
        subprocess.run(
            ["/usr/bin/sudo", "-n", "/usr/bin/bwrap", "--unshare-all", "--die-with-parent",
             "--new-session", "--uid", "65534", "--gid", "65534", "--cap-drop", "ALL",
             "--clearenv", "--setenv", "LANG", "C.UTF-8", "--setenv", "HOME", "/nonexistent",
             "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib",
             "--symlink", "usr/lib64", "/lib64", "--dev", "/dev",
             "--ro-bind", str(slot), "/candidate", "--chdir", "/",
             "/usr/bin/python3", "-ISB", "-c", DRIVER, manifest["version"]],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            check=True, timeout=30,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Smoke-test an exact unsigned TOOL package.")
    parser.add_argument("archive", type=Path)
    try:
        smoke(parser.parse_args().archive)
    except subprocess.SubprocessError:
        raise SystemExit("Exact TOOL package smoke failed inside the CI sandbox.")
