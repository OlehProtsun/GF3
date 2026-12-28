import os
from pathlib import Path
import socket
import sys
import tempfile
from textwrap import dedent
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from live_wire import Refused


GENERATION = "gen-" + "7" * 64
SNAPSHOT = {"version": "2.1.0", "allowed": ["quit"]}
IDENTITY = """
assert os.getuid() == os.geteuid() == 65534
assert os.getgid() == os.getegid() == 65534
assert os.getgroups() == []
assert os.getpid() == 1
"""


@unittest.skipUnless(sys.platform == "linux" and os.geteuid() == 0,
                     "requires isolated Linux LAB root, PID/network namespaces and Landlock")
class ToolIsolationTests(unittest.TestCase):
    def setUp(self):
        from tool_session import run_ui

        self.run_ui = run_ui
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/opt")))
        self.root.chmod(0o755)
        self.slot = self.root / "slot"
        self.dashboard = self.slot / "ui/dashboard.py"
        self.dashboard.parent.mkdir(parents=True)
        core = self.slot / "core"
        core.mkdir()
        for directory in (self.slot, self.dashboard.parent, core):
            directory.chmod(0o755)
        console = core / "console.py"
        console.write_text("import os\n" + IDENTITY + "\nAPI = 1\n", encoding="utf-8")
        console.chmod(0o444)

    def test_candidate_runs_with_read_only_slot_and_private_terminal(self):
        import fcntl

        database = self.root / "SQLite.db"
        database.write_bytes(b"synthetic-database")
        database.chmod(0o644)
        writable = self.slot / "ui/writable-sentinel"
        writable.write_bytes(b"original")
        writable.chmod(0o666)
        with database.open("rb") as descriptor, socket.socket() as listener:
            unrelated = fcntl.fcntl(descriptor.fileno(), fcntl.F_DUPFD, 32)
            self.addCleanup(os.close, unrelated)
            os.set_inheritable(unrelated, True)
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            port = listener.getsockname()[1]
            body = dedent(rf"""
                import errno
                import os
                import socket
                import sys
                import tty

                def expects_failure(action, *allowed_errno):
                    try:
                        action()
                    except OSError as error:
                        assert error.errno in allowed_errno, error
                    else:
                        raise AssertionError("isolation check unexpectedly succeeded")

                assert "GFCTL_TEST_SECRET" not in os.environ
                assert os.environ["HOME"] == "/nonexistent"
                expects_failure(lambda: open({str(database)!r}, "rb"), errno.EACCES)
                expects_failure(lambda: open({str(writable)!r}, "r+b"), errno.EACCES)
                expects_failure(lambda: os.fstat({unrelated}), errno.EBADF)
                expects_failure(lambda: os.open("/dev/tty", os.O_RDWR), errno.ENXIO, errno.EACCES)
                expects_failure(lambda: os.tcgetpgrp(0), errno.ENOTTY)
                assert all(os.isatty(fd) for fd in (0, 1, 2))
                inherited = set()
                for fd in range(64):
                    try:
                        os.fstat(fd)
                    except OSError as error:
                        assert error.errno == errno.EBADF, error
                    else:
                        inherited.add(fd)
                assert inherited == {{0, 1, 2, int(sys.argv[1])}}, inherited
                with socket.socket() as client:
                    client.settimeout(1)
                    expects_failure(lambda: client.connect(("127.0.0.1", {port})),
                                    errno.ECONNREFUSED, errno.ENETUNREACH, errno.EHOSTUNREACH)

                def run(snapshot):
                    tty.setraw(0)
                    os.write(1, (snapshot["version"] + " [Q] Quit\n").encode())
                    assert os.read(0, 1) == b"q"
                    return "quit"
            """)
            self.dashboard.write_text("import os\n" + IDENTITY + body, encoding="utf-8")
            self.dashboard.chmod(0o444)
            with patch.dict(os.environ, {"GFCTL_TEST_SECRET": "not-a-real-secret"}):
                self.assertEqual(self.run_ui(self.slot, SNAPSHOT, GENERATION, smoke=True), "quit")
        self.assertEqual(database.read_bytes(), b"synthetic-database")
        self.assertEqual(writable.read_bytes(), b"original")

    def test_broken_dashboard_cannot_return_a_successful_intent(self):
        self.dashboard.write_text(
            "def run(snapshot):\n    raise RuntimeError('synthetic UI failure')\n", encoding="utf-8"
        )
        self.dashboard.chmod(0o444)
        with self.assertRaises((Refused, RuntimeError)):
            self.run_ui(self.slot, SNAPSHOT, GENERATION, smoke=True)
