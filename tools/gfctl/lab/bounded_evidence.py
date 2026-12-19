"""Bound untrusted descriptor output before parsing or retaining it; no shell or stderr logs."""
import json
import subprocess
import threading


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("Duplicate EF metadata field")
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError("Non-standard JSON number")


def read_process_json(argv, *, max_bytes=16*1024*1024, timeout=180, cwd=None):
    if not 0 < max_bytes <= 16*1024*1024 or not 0 < timeout <= 240:
        raise ValueError("Invalid descriptor resource bounds")
    with subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as child:
        expired = threading.Event()
        def kill():
            expired.set()
            child.kill()
        timer = threading.Timer(timeout, kill)
        timer.daemon = True
        timer.start()
        try:
            raw = child.stdout.read(max_bytes + 1)
            if len(raw) > max_bytes:
                raise ValueError("EF metadata exceeds its output quota")
            status = child.wait(timeout=timeout)
            if expired.is_set() or status:
                raise ValueError("EF extraction timed out or failed")
            return json.loads(raw, object_pairs_hook=_pairs, parse_constant=_invalid_constant)
        finally:
            timer.cancel()
            if child.poll() is None:
                child.kill()
            child.wait(timeout=5)
