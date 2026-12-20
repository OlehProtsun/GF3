"""Offline observer entry point. Default is inventory; application mutation is not implemented here."""
import argparse
import json
import subprocess
from pathlib import Path
import platform
import sys
import time

from gfctl.contracts import digest
import compatibility as compat
from identity import SOURCE_SHA
from observer import Blocked, HOME, inventory, require
from placement import ACTIONS, apply, current, plan

SCOPE = {"profile":"v1-side-by-side-observer","application_writer":False,"service_install":False,
         "database_open":False,"automatic_database_rollback":False,"application_activation":"NOT_AVAILABLE"}


def emit(**values):
    print(json.dumps({**SCOPE,"source_sha":SOURCE_SHA,**values},sort_keys=True,ensure_ascii=True))


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    sub=p.add_subparsers(dest="command")
    sub.add_parser("inventory",allow_abbrev=False)
    sub.add_parser("identity",allow_abbrev=False)
    for name in ("plan","apply"):
        cmd=sub.add_parser(name,allow_abbrev=False)
        cmd.add_argument("action",choices=ACTIONS)
        cmd.add_argument("--witness",required=True,type=Path)
        cmd.add_argument("--expires",type=int,required=(name=="apply"))
        if name=="apply":
            cmd.add_argument("--confirm",required=True,help="64-hex digest shown by plan")
    a=p.parse_args(argv)
    try:
        if a.command=="identity":
            emit(result="IDENTITY"); return 0
        require(sys.platform=="linux" and sys.version_info>=(3,11),"requires Linux and Python 3.11+")
        require(sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode,
                "launch with python3 -I -S -B")
        if a.command in (None,"inventory"):
            observed=inventory()
            try:
                generation,info=current()
                state={"generation":generation,"state":info}
            except (OSError,ValueError,TypeError,KeyError,Blocked):
                state=None
            emit(result="OBSERVATION_ONLY",observed=observed,observation_binding=digest(observed),
                 observer=state,architecture=platform.machine(),v1_profile=compat.V1_PROFILE,
                 placement_readiness="NOT_AUTHORIZED",baseline_blockers=compat.blockers(observed),
                 capacity=compat.capacities(details=True),
                 disk_reserve_bytes=compat.RESERVE_BYTES,inode_reserve=compat.RESERVE_INODES,
                 schema=None,backup_restore_evidence=None,writer=None,
                 caution="Live SQLite is not opened. Schema, verified backup and writer require independent evidence.")
            return 0
        require(a.witness.is_absolute(), "use the absolute path to the independent observation record")
        package=Path(sys.argv[0]).resolve(strict=True)
        now=int(time.time())
        expires=a.expires if a.expires is not None else now+90
        if a.command=="plan":
            b,_=plan(a.action,package,a.witness,expires,now)
            emit(result="NO_CHANGE" if b["unchanged"] else "PLAN_ONLY",plan=b,confirmation=digest(b),
                 capacity=compat.capacities(details=True),disk_reserve_bytes=compat.RESERVE_BYTES,
                 inode_reserve=compat.RESERVE_INODES,only_destination=str(HOME),effect="observer files only; no service, DB or GF3 changes",
                 execution_estimate="local file placement; no reboot or service downtime requested")
        else:
            emit(**apply(a.action,package,a.witness,expires,a.confirm))
        return 0
    except (OSError,ValueError,KeyError,TypeError,Blocked,subprocess.SubprocessError,TimeoutError) as exc:
        # Never pass file contents, subprocess stderr, absolute private input paths or secrets to output.
        emit(result="BLOCKED",reason=str(exc) if isinstance(exc,Blocked) else
             "missing, unreadable, invalid or unavailable local input ("+type(exc).__name__+")")
        return 4


if __name__=="__main__":
    raise SystemExit(main())
