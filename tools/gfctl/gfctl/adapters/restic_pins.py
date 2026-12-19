"""Source-controlled lab executable identities, never a request-supplied path or checksum.

Official v0.18.1 signed archive + decompression verification is documented in backup-and-recovery.md.
"""
import platform
from gfctl.core.lab import Blocked

# (official archive SHA-256, SHA-256 of exact uncompressed executable, private lab leaf)
BINS = {
    ("Linux", "amd64"): (
        "680838f19d67151adba227e1570cdd8af12c19cf1735783ed1ba928bc41f363d",
        "01143daba61a1dc8afb0cb3d03ba83e6b118f55b6b146b27473a09efc3df13d6", "restic-test"),
    ("Windows", "amd64"): (
        "0c1a713440578cb400d2e76208feb24f1b339426b075a21f73b6b2132692515d",
        "034b7bf67a23049d30d58ddf4fb318239726cc74728b80bff876de824f2fc786", "restic-test.exe"),
}


def platform_pin():
    arch = platform.machine().lower()
    if arch == "x86_64":
        arch = "amd64"
    pin = BINS.get((platform.system(), arch))
    if pin is None:
        raise Blocked("no separately qualified fixed Restic binary for this lab platform")
    return pin
