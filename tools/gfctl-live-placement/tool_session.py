"""Run the changeable Dashboard behind a private PTY with no controlling terminal."""
import errno
from contextlib import contextmanager
import os
import pty
import re
import secrets
import select
import socket
import subprocess
import termios
import time
import tty

from live_wire import canonical, need
from tool_intent import INTENTS, receive

# Textual draws with cursor movement, attributes, and screen erase. Never relay
# queries, OSC, paste/clipboard commands or device responses to the SSH terminal.
CSI = re.compile(rb"\x1b\[(?:[0-9;:]{0,64}[mABCDGHJKf]|[?](?:25|1049)[hl])")


def display(data):
    safe = bytearray()
    data = re.sub(rb"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\|$)", b"", data)
    for part in re.split(rb"(\x1b\[[0-?]*[ -/]*[@-~])", data):
        if CSI.fullmatch(part):
            safe.extend(part)
        elif not part.startswith(b"\x1b["):
            safe.extend("".join(c for c in part.decode("utf8", "replace")
                                if c.isprintable() or c in "\r\n").encode())
    return safe


@contextmanager
def socket_context():
    parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    with parent, child:
        yield parent, child


def run_ui(slot, snapshot, generation, *, smoke=False):
    request = secrets.token_hex(16)
    allowed = frozenset(snapshot["allowed"])
    need(allowed <= INTENTS, "unknown-dashboard-intent")
    deadline = time.monotonic() + (12 if smoke else 120)
    seen = bytearray()
    sent = False
    master, slave = pty.openpty()
    try:
        if not smoke:
            termios.tcsetwinsize(slave, termios.tcgetwinsize(0))
        else:
            termios.tcsetwinsize(slave, (24, 80))
        with socket_context() as (parent, child):
            script = os.path.join(os.path.dirname(__file__), "tool_ui_child.py")
            args = ["/usr/bin/unshare", "--net", "--pid", "--fork", "--kill-child",
                    "/usr/bin/setpriv", "--reuid=65534", "--regid=65534", "--clear-groups",
                    "--no-new-privs", "--bounding-set=-all", "--landlock-access", "fs",
                    "--landlock-rule", "path-beneath:read-file,execute:/usr/bin/python3",
                    "--landlock-rule", "path-beneath:read-file,read-dir,execute:/usr/lib",
                    "--landlock-rule", "path-beneath:read-file,read-dir,execute:/usr/lib64",
                    "--landlock-rule", "path-beneath:read-file:/dev/null",
                    "--landlock-rule", "path-beneath:read-file:" + script,
                    "--landlock-rule", "path-beneath:read-file,read-dir:" + str(slot),
                    "/usr/bin/python3", "-ISB", script, str(child.fileno())]
            env = {"TERM": "xterm-256color", "LANG": "C.UTF-8", "HOME": "/nonexistent",
                   "PATH": "/usr/bin:/bin"}
            if "NO_COLOR" in os.environ:
                env["NO_COLOR"] = "1"
            with subprocess.Popen(args, pass_fds=(child.fileno(),), cwd="/", env=env,
                                  stdin=slave, stdout=slave, stderr=slave, start_new_session=True) as proc:
                child.close()
                os.close(slave)
                slave = -1
                original = None
                try:
                    body = canonical(dict(snapshot=snapshot, slot=str(slot), request=request,
                                          generation=generation, smoke=smoke))
                    need(len(body) <= 16384, "dashboard-snapshot-too-large")
                    parent.sendall(body)
                    if not smoke:
                        original = termios.tcgetattr(0)
                        tty.setraw(0)
                    while time.monotonic() < deadline:
                        if not smoke:
                            size = termios.tcgetwinsize(0)
                            if size != termios.tcgetwinsize(master):
                                termios.tcsetwinsize(master, size)
                        ready = select.select([master, parent] + ([] if smoke else [0]), [], [], .2)[0]
                        if parent in ready:
                            intent = receive(parent, request=request, generation=generation,
                                             allowed=allowed, deadline=deadline)
                            need(proc.wait(timeout=3) == 0, "dashboard-exit-failed")
                            need(not smoke or sent, "missing-menu-render")
                            return intent
                        if master in ready:
                            try:
                                chunk = os.read(master, 16384)
                            except OSError as exc:
                                if exc.errno != errno.EIO:
                                    raise
                                chunk = b""
                            if not chunk:
                                break
                            if not smoke:
                                os.write(1, display(chunk))
                            elif not sent:
                                seen.extend(chunk)
                                need(len(seen) <= 256 << 10, "excessive-menu-output")
                                if snapshot["version"].encode() in seen and b"[Q]" in seen:
                                    os.write(master, b"q")
                                    sent = True
                        if 0 in ready:
                            keys = os.read(0, 512)
                            need(keys, "terminal-closed")
                            os.write(master, keys)
                    raise RuntimeError("dashboard-did-not-return-an-intent")
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=3)
                    if original is not None:
                        termios.tcsetattr(0, termios.TCSAFLUSH, original)
                        os.write(1, b"\x1b[0m\x1b[?25h\x1b[?1049l\r\n")
    finally:
        os.close(master)
        if slave >= 0:
            os.close(slave)
