import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from live_wire import Refused, canonical
from tool_intent import MAX_INTENT, receive


@unittest.skipUnless(sys.platform == "linux", "requires Linux Unix packet sockets")
class ToolIntentTests(unittest.TestCase):
    def setUp(self):
        self.trusted, self.ui = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.addCleanup(self.trusted.close)
        self.addCleanup(self.ui.close)
        self.message = {"kind": "gfctl-ui-intent/1", "request": "3" * 32,
                        "generation": "gen-" + "7" * 64, "intent": "update"}

    def receive(self, deadline):
        return receive(self.trusted, request=self.message["request"], generation=self.message["generation"],
                       allowed={"update", "versions"}, deadline=deadline)

    def test_refuses_confirmation_extra_parameters_and_stale_generation(self):
        variants = [{"confirm": "Y"}, {"intent": "Y"}, {"path": "/tmp/input"},
                    {"generation": "gen-" + "8" * 64}, {"request": "1" * 32},
                    {"intent": "deploy"}, {"kind": "gfctl-ui-intent/2"}]
        for edit in variants:
            with self.subTest(edit=edit), self.assertRaisesRegex(Refused, "invalid-tool-intent"):
                self.ui.send(canonical({**self.message, **edit}))
                self.receive(time.monotonic() + 1)

    def test_bounds_packet_and_expiry(self):
        self.ui.send(b"x" * (MAX_INTENT + 5))
        with self.assertRaisesRegex(Refused, "invalid-tool-intent-size"):
            self.receive(time.monotonic() + 1)
        self.ui.send(canonical(self.message))
        with self.assertRaisesRegex(Refused, "tool-intent-expired"):
            self.receive(time.monotonic() - 0.1)
        self.assertEqual(self.receive(time.monotonic() + 1), "update")

    @unittest.skipUnless(sys.platform == "linux" and os.geteuid() == 0, "requires LAB root")
    def test_actual_unprivileged_sender_can_only_submit_an_intent(self):
        script = ("import os, socket, sys; "
                  "assert os.geteuid() == 65534 and os.getgroups() == []; "
                  "with_socket = socket.socket(fileno=int(sys.argv[1])); "
                  "with_socket.send(sys.argv[2].encode())")
        run = subprocess.run([sys.executable, "-ISB", "-c", script, str(self.ui.fileno()),
                              canonical(self.message).decode()], pass_fds=(self.ui.fileno(),),
                             user=65534, group=65534, extra_groups=[], env={"PATH": "/usr/bin:/bin"},
                             cwd="/", capture_output=True, timeout=5)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(self.receive(time.monotonic() + 1), "update")


if __name__ == "__main__":
    unittest.main()
