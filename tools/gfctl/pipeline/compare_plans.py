#!/usr/bin/env python3
"""Read-only comparison against the real legacy classifier using a closed in-memory Git fixture.

Neither planner owns an actuator. This is not a trace or inventory from a server.
The reviewed module in this checkout is used only for its data classification function;
git() accepts exactly three local fixture operations and never runs a shell or Git.
"""
from pathlib import Path
import importlib.util
import json
import sqlite3
import sys
from contextlib import closing

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(HERE))
from gfctl.adapters.release_lab import BASE_CATALOG, TARGET_CATALOG, M0, M1, OLD_SHA, NEW_SHA
from gfctl.core import migrations


def compare():
    filename = HERE.parents[1] / "deploy/security/gf3_maintenance.py"
    spec = importlib.util.spec_from_file_location("_gfctl_v2_legacy_observer",filename)
    v1 = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = v1
    try:
        spec.loader.exec_module(v1)
    finally:
        sys.modules.pop(spec.name,None)
    def evidence(*args):
        if args == ("merge-base","--is-ancestor",OLD_SHA,NEW_SHA):
            return ""
        if args == ("diff","--raw","--no-abbrev","--no-renames","--no-ext-diff","-z",OLD_SHA,NEW_SHA,"--"):
            return ":000000 100644 " + "0"*40 + " " + "1"*40 + " A\0DataAccessLayer/Migrations/" + M1 + ".cs\0"
        if len(args)==7 and args[:3]==("grep","-h","-E") and args[4] in (OLD_SHA,NEW_SHA):
            return "\n".join(f'[Migration("{m}")]' for m in ([M0] if args[4]==OLD_SHA else [M0,M1]))
        raise RuntimeError("legacy observer requested an unapproved operation")
    try:
        v1.classify(evidence,OLD_SHA,NEW_SHA)
        observed = "eligible"
    except v1.MaintenanceError as exc:
        observed = str(exc)
    with closing(sqlite3.connect(":memory:")) as c:
        schema = migrations.schema_stamp(c)
    v2 = migrations.plan(BASE_CATALOG,TARGET_CATALOG,[M0],baseline_schema=schema,observed_schema=schema)
    return {"case":"same standalone additive synthetic migration","old":observed,
            "new_risk":v2["risk"],"new_decision":v2["decision"],"observers_with_write_authority":0,
            "new_normal_path_eligible":v2["eligible"],"production_authorized":False}


if __name__=="__main__":
    print(json.dumps(compare(),sort_keys=True))
