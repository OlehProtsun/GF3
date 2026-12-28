"""Stable host admission. No installed Dashboard or replaceable Core imports."""
from contextlib import contextmanager
from pathlib import Path
import subprocess
import time
from types import ModuleType

from live_wire import canonical, doc, need, read, sha

BIN = Path("/usr/local/libexec/gfctl-tool")
CONFIG = Path("/etc/gfctl-tool")
KIT = Path("/var/lib/gfctl-v2-existing-v1-kit/inbox")
ENTRY = Path("/opt/gfctl-v2-operator/bin/gfctl")
CONTROL = Path("/usr/local/libexec/gf3/gf3_same_host_control.py")
LEGACY = "c7e0e99101d1d30708002c784c59a96bbdd1d1b0544b7f798e266dfc63e957f4"
NATIVE = "43681e0fdd6c62a0e1c0b3ba96c6f853db00dbe11127a7b958c42fe275f033e1"
INSTALL = "df6e70b3633b8592306f0e1b3ac3e0b74e72d021a42bb846e0b68f1adef142d6"
COMPAT = dict(platform="linux", launcher=1, api=1, config=1)


def pinned(path, digest):
    raw = read(path, 2 << 20)
    need(sha(raw) == digest, "installed-host-code-differs")
    module = ModuleType("gfctl_host_" + path.name)
    module.__file__ = str(path)
    exec(compile(raw, str(path), "exec"), vars(module))
    return module


def settings():
    policy = doc(read(CONFIG / "policy.json", 4096))
    need(policy.keys() == {"build", "expires", "revoked"} and type(policy["expires"]) is int
         and type(policy["revoked"]) is list, "invalid-tool-policy")
    keys = {role: read(CONFIG / role, 512) for role in ("tool-release", "tool-core")}
    hashes = {p.name: sha(read(p, 256 << 10)) for p in BIN.iterdir()}
    identity = sha(canonical([hashes, policy["build"], {n: sha(v) for n, v in keys.items()}]))
    return sha(canonical([identity, policy])), policy, keys, identity


class Host:
    def __init__(self):
        self.op = pinned(ENTRY, LEGACY)
        self.control = pinned(CONTROL, NATIVE)
        self.installer = pinned(KIT / "install.py", INSTALL)
        self.ctrl = self.control.Control()
        self.original = self.admission()
        self.legacy = "gen-" + self.original["generation_sha256"]
        self.digest, self.policy, self.keys, self.identity = settings()

    def admission(self):
        op = self.op
        need(op.checked_command(), "legacy-command-differs")
        return op.admission(op.read(op.BASE / "admission.json", 4096, 0o600),
                            op.read(op.BASE / "admission.json.sig", 2048, 0o600),
                            op.read(ENTRY, 32768, 0o700))

    def check(self):
        need(self.original == self.admission() and settings()[0] == self.digest, "tool-host-changed")

    def idle(self):
        self.check()
        state = self.ctrl.load()
        need(state["owner"] == "v2" and state["generation"] == 1 and state["active"] is None,
             "tool-requires-idle-v2")
        self.ctrl.maintenance_idle()
        self.ctrl.current_v2_ingress()
        return sha(canonical(state))

    @contextmanager
    def locks(self):
        with self.installer._native_locks(self, self.control, self.ctrl) as stable:
            self.stable = stable
            self.idle()
            yield
            stable()

    need = staticmethod(need)

    def drain(self, check):
        print("Очікування завершення чинних планів GF3 (302 с)…", flush=True)
        self.installer._drain(self, self.stable, time.time, self.control.MAX_AGE)
        check()

    def bridge(self, target):
        result = subprocess.run(["/usr/bin/python3", "-ISB", BIN / "tool_transition.py",
                                 "verify", target, self.digest], capture_output=True, timeout=30)
        need(result.returncode == 0 and result.stdout == (self.legacy + "\n").encode(),
             "signed-transition-required")

    def legacy_runtime(self):
        slot = self.op.LIVE / ("slot-" + self.original["slot_sha256"])
        data = read(slot / "package.json", 384 << 10)
        need(sha(data) == self.original["slot_metadata_sha256"], "legacy-slot-differs")
        self.op.verified_runtime(slot, doc(data))

    def legacy_ready(self):
        entry = self.op.read(ENTRY, 32768, 0o700)
        _, _, pair = self.op.active_binding(entry)
        self.op.verified_runtime(*pair)
