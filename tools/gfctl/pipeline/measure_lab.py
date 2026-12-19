#!/usr/bin/env python3
"""Measured synthetic success and post-write failure. Writes only a new temporary lab."""
from pathlib import Path
import json
import platform
import sys
import tempfile
import tracemalloc
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from compare_plans import compare
from gfctl.adapters.release_lab import run_scenario
from gfctl.contracts import utcnow


def measure():
    rows = []
    with tempfile.TemporaryDirectory(prefix="gfctl-measure-") as tmp:
        for fail in (None,"public-health-after-write"):
            tracemalloc.start()
            try:
                result=run_scenario(Path(tmp),failure=fail)
                _, peak=tracemalloc.get_traced_memory()
            finally:
                tracemalloc.stop()
            if result["outcome"] != ("COMPLETE" if fail is None else "RECOVERY_REQUIRED") or not result["user_write_preserved"]:
                raise RuntimeError("fixture behavior differs: " + str(result["error"]))
            rows.append({"fault":fail,"outcome":result["outcome"],"timings_seconds":result["timings_seconds"],
                         "cpu_process_seconds":result["cpu_process_seconds"],"python_traced_peak_bytes":peak,
                         "registry_loopback":result["registry_loopback"],"platform_digest":result["target_digest"],
                         "one_target_build":result["target_builds"]==1,"old_rows":len(result["old_rows"]),
                         "new_user_write_preserved":result["user_write_preserved"],"checks":result["migration_proof"],
                         "writer_count_at_observation":result["writer_count"], "durable_order":result["phases"]})
    return {"recorded_utc":utcnow(),"system":platform.system(),"python":platform.python_version(),
            "attribution":"Synthetic SQLite data / OCI HTTP byte counts; simulated service state; no Docker, VM or GitHub.",
            "bounds":"CPU is this process, peak is Python allocations only, network counts response bodies only; missing intervals are null.",
            "shadow_comparison":compare(),"measurements":rows}


if __name__=="__main__":
    print(json.dumps(measure(),indent=2,sort_keys=True))
