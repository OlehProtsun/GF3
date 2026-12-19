"""Explicit one-shot lab sidecar; CLI/TUI views never schedule writes or start this agent."""
import argparse
import json
import sys
import time
from pathlib import Path

from .core.lab import Blocked
from .monitoring import doctor, sample_lab, send_alerts


def main(args=None):
    parser = argparse.ArgumentParser(description=__doc__)
    profile = parser.add_mutually_exclusive_group(required=True)
    profile.add_argument("--lab", type=Path, help="exact existing disposable fixture directory")
    profile.add_argument("--verified-linux-lab", action="store_true", help="requires the root-owned, positively identified disposable VM registry")
    parser.add_argument("--sync-journal",action="store_true",help="explicitly verify the lab journal and project backup/restore facts before sampling")
    parser.add_argument("--live", action="store_true", help="include live counters in this tick")
    parser.add_argument("--alerts", default="off", choices=("off", "sqlite-local"), help="no external sinks exist")
    parser.add_argument("--cooldown", type=int, default=3600)
    parser.add_argument("--threshold", choices=("warning", "critical"), default="warning")
    opts = parser.parse_args(args)
    if not 1 <= opts.cooldown <= 604800:
        parser.error("cooldown must be 1..604800 seconds")
    try:
        now = time.time()
        if opts.verified_linux_lab:
            from .monitor_linux import linux_tick
            if opts.sync_journal:
                parser.error("--sync-journal requires an explicit synthetic --lab directory")
            root, view = linux_tick(now=now, live=opts.live)
        else:
            root = opts.lab
            if opts.sync_journal:
                from .monitor_receipts import sync_receipts
                sync_receipts(root,now=now)
            view = sample_lab(root, now=now, live=opts.live)
        findings = doctor(view, now=now)
        maintenance = view["signals"]["maintenance"]
        events = send_alerts(root, findings, now=now, sink=opts.alerts,
                             maintenance=maintenance["quality"] == "fresh" and maintenance["value"] == "on",
                             threshold=opts.threshold, cooldown=opts.cooldown)
    except (Blocked, ValueError, OSError):
        print("Monitoring blocked: check the lab profile, permissions and evidence.", file=sys.stderr)
        return 2
    print(json.dumps({"kind":"MonitorTick","profile":view["host_id"],"timestamp":view["timestamp"],
                      "signal_count":len(view["signals"]), "local_alerts":len(events)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
