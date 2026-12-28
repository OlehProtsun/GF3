import os
from pathlib import Path
import select
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@unittest.skipUnless(os.name == "posix", "requires a Unix PTY")
class ToolTerminalTests(unittest.TestCase):
    prompt = "Update gfctl\nConfirm [y/N] "

    def setUp(self):
        import fcntl
        import pty
        import termios
        import tool_terminal

        self.module = tool_terminal
        self.termios = termios
        self.fcntl = fcntl
        self.master, self.terminal = pty.openpty()
        self.addCleanup(os.close, self.master)
        self.addCleanup(os.close, self.terminal)
        self.settings = termios.tcgetattr(self.terminal)
        self.settings[3] = (self.settings[3] | termios.ICANON) & ~termios.ECHO
        termios.tcsetattr(self.terminal, termios.TCSANOW, self.settings)
        self.flags = fcntl.fcntl(self.terminal, fcntl.F_GETFL)

    def assert_restored(self):
        self.assertEqual(self.termios.tcgetattr(self.terminal), self.settings)
        self.assertEqual(self.fcntl.fcntl(self.terminal, self.fcntl.F_GETFL), self.flags)

    def after_prompt(self, callback, *, clock=time.monotonic, deadline=None):
        wait = select.select
        if deadline is None:
            deadline = clock() + 2
        read_phase = False

        def select_after_prompt(readable, writable, exceptional, timeout):
            nonlocal read_phase
            if readable:
                self.assertFalse(read_phase)
                read_phase = True
                self.assertEqual(wait([self.master], [], [], 2)[0], [self.master])
                self.assertEqual(os.read(self.master, 4096), b"Update gfctl\r\nConfirm [y/N] ")
                self.assertEqual(wait([self.terminal], [], [], 0)[0], [])
                if callback() is False:
                    return [], [], []
            return wait(readable, writable, exceptional, timeout)

        try:
            with patch.object(select, "select", side_effect=select_after_prompt):
                return self.module.confirm(self.terminal, self.prompt, deadline, clock=clock)
        finally:
            self.assertTrue(read_phase)
            self.assert_restored()

    def test_only_fresh_yes_confirms(self):
        for key in (b"Y", b"y", b"n", b"N", b"\x1b", b"\r", b"x", b"YY", b"Y\r"):
            with self.subTest(key=key):
                os.write(self.master, b"y\nY")
                self.assertEqual(select.select([self.terminal], [], [], 2)[0], [self.terminal])
                accepted = self.after_prompt(lambda: os.write(self.master, key))
                self.assertEqual(accepted, key in (b"Y", b"y"))

    def test_queued_yes_cannot_confirm_without_fresh_input(self):
        os.write(self.master, b"y\n")
        self.assertEqual(select.select([self.terminal], [], [], 2)[0], [self.terminal])
        self.assertFalse(self.after_prompt(lambda: False))

    def test_yes_read_at_deadline_is_refused(self):
        now = 0

        def expire():
            nonlocal now
            os.write(self.master, b"y")
            now = 1

        self.assertFalse(self.after_prompt(expire, clock=lambda: now, deadline=1))

    def test_restores_terminal_on_interruption(self):
        def interrupt():
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self.after_prompt(interrupt)

    def test_rejects_unsafe_prompt_before_terminal_output(self):
        for prompt in ("", "line\rrewritten", "line\x1b[2J", "line\ttext", "é" * 2049):
            with self.subTest(prompt=prompt[:32]), self.assertRaises(ValueError):
                self.module.confirm(self.terminal, prompt, time.monotonic() + 2)
        self.assertEqual(select.select([self.master], [], [], 0)[0], [])
        self.assert_restored()
