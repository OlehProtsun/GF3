#!/usr/bin/python3 -ISB
"""Fixed local SSH entry. Resolve emergency commands before any replaceable import."""
import os
from pathlib import Path
import sys

BIN = Path("/usr/local/libexec/gfctl-tool")
sys.path.append(str(BIN))

from live_wire import Refused, need
from tool_host import Host, ENTRY
from tool_switch import current_generation, read_record
from tool_update import PENDING, Updates, slot


def terminal(args):
    need(sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode
         and os.getuid() == os.geteuid() == 0 and Path(__file__) == BIN / "launcher.py"
         and all(os.isatty(fd) for fd in (0, 1, 2)) and os.tcgetpgrp(0) == os.getpgrp()
         and all(os.path.samestat(os.fstat(0), os.fstat(fd)) for fd in (1, 2))
         and (not args or len(args) == 2 and args[0] == "self"
              and args[1] in ("check", "status", "update", "rollback")), "invalid-tool-entry")
    term = os.environ.get("TERM")
    need(term in {"xterm", "xterm-color", "xterm-256color", "screen", "screen-256color",
                  "tmux", "tmux-256color", "linux", "vt100", "foot", "alacritty"}, "unsupported-terminal")
    no_color = "NO_COLOR" in os.environ
    os.environ.clear()
    os.environ.update(PATH="/usr/bin:/bin", LC_ALL="C.UTF-8", HOME="/nonexistent", TERM=term)
    if no_color:
        os.environ["NO_COLOR"] = "1"
    os.chdir("/")


def main():
    args = sys.argv[1:]
    terminal(args)
    host = Host()
    updates = Updates(host)
    if args == ["self", "status"]:
        return updates.status()
    pending = read_record(PENDING)
    if pending:
        need(pending["plan"]["policy_sha256"] == host.digest, "tool-recovery-policy-differs")
        result = updates.switch.recover()
        if result:
            print(result["request"], result["outcome"])
        return updates.status()
    if args:
        return updates.menu(args[1])
    with host.op.view_lease() as fd:
        generation = updates.selected()
        if generation == host.legacy:
            host.legacy_ready()
            os.execv(ENTRY, [str(ENTRY)])
        manifest = updates.verify(generation)
        sys.path.append(str(slot(generation) / "core"))
        import console
        from gfctl.adapters import single_host_deploy as stock
        from tool_session import run_ui

        def check():
            host.check()
            need(current_generation() == generation and read_record(PENDING) is None
                 and os.path.samestat(os.fstat(fd), host.op.LIVE.lstat()), "stale-tool-view")

        stock.bind_tool_lease(fd, check)
        owner = host.ctrl.load()["generation"]
        card = console.snapshot()
        card["version"] = manifest["version"]
        card["allowed"].extend(["update", "quit"])
        intent = run_ui(slot(generation), card, generation)
        check()
        if intent == "quit":
            return 0
        if intent != "update":
            return console.dispatch(intent, check, owner)
    need(current_generation() == generation, "stale-tool-view")
    result = updates.menu("update")
    if result == 0 and current_generation() != generation:
        os.execv(BIN / "launcher.py", [str(BIN / "launcher.py")])
    return result


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (Exception, KeyboardInterrupt) as exc:
        reason = str(exc) if isinstance(exc, Refused) else "стан не підтверджено"
        print(f"gfctl: {reason}. Перевірте gfctl self status перед наступною дією.", file=sys.stderr)
        raise SystemExit(3)
