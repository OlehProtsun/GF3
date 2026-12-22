"""Read-only, bounded sampling inlined into the disposable one's fixed TLS witness."""
import http.client
import json
import time


def health_sample(request):
    try:
        status, body = request()
    except (OSError, http.client.HTTPException):
        return 0, False
    if type(status) is not int or not 100 <= status <= 599:
        return 0, False
    if status != 200 or not isinstance(body, (bytes, bytearray)) or len(body) > 8192:
        return status, False
    try:
        doc = json.loads(body)
    except (TypeError, ValueError):
        return status, False
    return status, (
        isinstance(doc, dict) and doc.keys() == {"status", "canConnect"}
        and doc["status"] == "ok" and doc["canConnect"] is True
    )


def stable_health(request, expected, *, window=10.0, now=time.monotonic, delay=time.sleep):
    """Four fresh connections, 250 ms apart, within one deadline; any mismatch resets."""
    if expected not in (200, 503):
        raise ValueError("unrecognized witness health status")
    deadline = now() + window
    count, status = 0, 0
    while (left := deadline - now()) > 0:
        status, healthy = health_sample(lambda: request(min(2.0, left)))
        if now() >= deadline:
            break
        if status == expected and (expected == 503 or healthy):
            count += 1
            if count == 4:
                return True, status
        else:
            count = 0
        left = deadline - now()
        if left <= 0:
            break
        delay(min(0.25, left))
    return False, status
