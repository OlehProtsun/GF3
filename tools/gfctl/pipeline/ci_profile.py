#!/usr/bin/env python3
"""Emit a CI plan for an explicitly supplied local diff; no GitHub/Git calls or side effects.

A path list only narrows dev pushes. Missing/malformed, renamed or ambiguous diffs
select full coverage; an event alone can never authorize release or publication.
"""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from gfctl.core.release import ci_profile


def choose(event,ref,changes):
    if not isinstance(changes,list) or any(not isinstance(c,dict) or set(c)!={"status","path"}
            or c["status"] not in ("A","M","D") for c in changes):
        paths=None
    else:
        paths=[c["path"] for c in changes]
    output=ci_profile(event,ref,paths,hotfix=ref.startswith(("refs/heads/hotfix/","refs/heads/hotfix-")))
    output["additional_checks"]=(["EF catalog", "isolated SQLite rehearsal"] if output["ef"] else []) + (
        ["gfctl offline contracts", "disposable VM qualification"] if output["infra"] else []) + (
        ["nightly failure matrix","independent restore"] if output["profile"]=="nightly" else [])
    return output


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--event",required=True,choices=["push","pull_request","workflow_dispatch","schedule"])
    p.add_argument("--ref",required=True)
    p.add_argument("--changes-json",type=Path,help="local, synthetic/checkout name-status records")
    args=p.parse_args()
    changes=None
    if args.changes_json:
        try:
            if args.changes_json.stat().st_size <= 4<<20:
                changes=json.loads(args.changes_json.read_text(encoding="utf-8"))
        except (OSError,ValueError,UnicodeError):
            pass
    print(json.dumps(choose(args.event,args.ref,changes),sort_keys=True))
