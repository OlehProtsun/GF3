"""Read confirmation on the trusted terminal after the UI has exited."""
import fcntl
import math
import os
import select
import termios
import time
import tty


MAX_PROMPT_BYTES = 4096


def confirm(terminal_fd, prompt, deadline, *, clock=time.monotonic):
    return choice(terminal_fd, prompt, deadline, clock=clock) == b"y"


def choice(terminal_fd, prompt, deadline, *, clock=time.monotonic):
    """Return one fresh key before the monotonic deadline.

    The caller must own the trusted terminal's display and input after the UI
    has exited and released its view lease.
    """
    if (type(prompt) is not str or len(prompt) > MAX_PROMPT_BYTES or not prompt.strip()
            or any(c != "\n" and not c.isprintable() for c in prompt)):
        raise ValueError("invalid-terminal-prompt")
    data = prompt.encode("utf-8")
    if len(data) > MAX_PROMPT_BYTES or not math.isfinite(deadline):
        raise ValueError("invalid-terminal-confirmation")
    if clock() >= deadline:
        return b""

    original = termios.tcgetattr(terminal_fd)
    flags = fcntl.fcntl(terminal_fd, fcntl.F_GETFL)
    try:
        fcntl.fcntl(terminal_fd, fcntl.F_SETFL, flags | os.O_NONBLOCK)
        tty.setraw(terminal_fd, termios.TCSANOW)
        remaining = memoryview(data.replace(b"\n", b"\r\n"))
        while remaining:
            timeout = deadline - clock()
            if timeout <= 0 or not select.select([], [terminal_fd], [], timeout)[1]:
                return b""
            try:
                written = os.write(terminal_fd, remaining)
            except BlockingIOError:
                continue
            remaining = remaining[written:]

        # Input from the prior UI or typed while the prompt was queued is stale.
        termios.tcflush(terminal_fd, termios.TCIFLUSH)
        while True:
            timeout = deadline - clock()
            if timeout <= 0 or not select.select([terminal_fd], [], [], timeout)[0]:
                return b""
            try:
                key = os.read(terminal_fd, 32)
            except BlockingIOError:
                continue
            return key.lower() if len(key) == 1 and clock() < deadline else b""
    finally:
        try:
            try:
                termios.tcflush(terminal_fd, termios.TCIFLUSH)
            finally:
                termios.tcsetattr(terminal_fd, termios.TCSANOW, original)
        finally:
            fcntl.fcntl(terminal_fd, fcntl.F_SETFL, flags)
