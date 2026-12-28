"""Fixed child entry. No candidate code runs until after dropping privileges."""
import resource
import json
import os
from pathlib import Path
import socket
import sys


def main():
    if os.getuid() != 65534 or os.geteuid() != 65534 or os.getgroups() or os.getpid() != 1:
        raise PermissionError("isolated UI required")
    for limit, bound in ((resource.RLIMIT_AS, 384 << 20), (resource.RLIMIT_NPROC, 32),
                         (resource.RLIMIT_NOFILE, 64), (resource.RLIMIT_CPU, 30)):
        resource.setrlimit(limit, (bound, bound))
    with socket.socket(fileno=int(sys.argv[1])) as channel:
        channel.set_inheritable(False)
        plan = json.loads(channel.recv(16384))
        slot = Path(plan["slot"])
        snapshot = plan["snapshot"]
        sys.path.append(str(slot / "core"))
        if plan["smoke"]:
            import console
            if console.API != 1:
                raise RuntimeError("unsupported Core API")
        sys.path.append(str(slot / "ui"))
        import dashboard
        intent = dashboard.run(snapshot)
        packet = dict(kind="gfctl-ui-intent/1", request=plan["request"],
                      generation=plan["generation"], intent=intent)
        channel.sendall((json.dumps(packet, sort_keys=True, separators=(",", ":")) + "\n").encode())


if __name__ == "__main__":
    main()
