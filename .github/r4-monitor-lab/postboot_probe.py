"""Hosted component canary: real systemd data, unchanged timer, synthetic Guard process only."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time

MODE=Path("/run/gfctl-r4-postboot-proof/fail")
HERE=Path(__file__).resolve().parents[2]
ROOT=Path(os.environ.get("GF3_WORKTREE",str(HERE)))
CONF={"host_id":"lab-a","instance":"b"*32,"machine_id":"c"*32,"run_id":"d"*32}
ENV={"PATH":"/usr/bin:/bin","LC_ALL":"C","PYTHONPATH":str(ROOT/"tools/gfctl"),"GF3_WORKTREE":str(ROOT)}


def need(b,reason):
    if not b:raise RuntimeError(reason)


def unprivileged():
    from gfctl.adapters.postboot_sources import guard_schedule,guard_execution,system_signals
    from gfctl.monitor_signals import snapshot
    from gfctl.postboot import guard_report
    from gfctl.core.lab import Blocked
    boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    now,mono=time.time(),time.monotonic()
    evidence=system_signals(CONF,boot,now,mono)
    try: actual_schedule=guard_schedule()
    except (OSError,ValueError,TypeError,Blocked,subprocess.SubprocessError): actual_schedule=None
    try: executable=guard_execution()
    except (OSError,ValueError,TypeError,Blocked,subprocess.SubprocessError): executable=None
    doc=snapshot(CONF["host_id"],evidence,now)|{"collector_state":"live"}
    print(json.dumps({"report":guard_report(doc,now=now),"schedule_mono":actual_schedule,"execution_mono":executable,
                       "effective_uid":os.geteuid(),"clock_monotonic":mono},sort_keys=True))


def root_observer():
    p=ROOT/"deploy/bootstrap/roles/gfctl_installed/files/installed_host.py"
    spec=importlib.util.spec_from_file_location("r4_host_observer",p)
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
    return m


def live(host,boot):
    host.guard_completion(boot,CONF)
    r=subprocess.run(["/usr/sbin/runuser","-u","nobody","--","/usr/bin/python3","-B",str(Path(__file__).resolve()),"viewer"],
                     env=ENV,cwd="/",stdin=subprocess.DEVNULL,capture_output=True,timeout=12,check=False)
    if r.returncode!=0:
        raise RuntimeError("unprivileged canary harness: "+r.stderr.decode("utf8",errors="replace")[:1024])
    view=json.loads(r.stdout)
    need(view["effective_uid"]>0,"source callback was accidentally privileged")
    return view


def control():
    need(os.geteuid()==0 and os.environ.get("LAB_RUNNER_ENV")=="github-hosted","single-purpose hosted lab only")
    m=root_observer();boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    pending=live(m,boot)
    print("first_observed="+json.dumps(pending,sort_keys=True),file=sys.stderr)
    d=pending["report"]
    need(d["cycle"]=="first_scheduled" and d["state"]=="pending","missing genuinely scheduled first run")
    need(d["schedule"]["guard_next_at"]["quality"]=="fresh" and d["schedule"]["guard_last_completed_at"]["value"] is None,
         "unexpected elapsed run or deadline")
    need(pending["schedule_mono"][-1] is True and pending["schedule_mono"][2]==0 and pending["execution_mono"]==[0,0],
         "wrong native timer configuration or premature manual service run")
    start=pending["schedule_mono"][0]/1e6
    end=start+380
    time.sleep(max(0,start+295-time.monotonic()))
    last=None;progress=['first_scheduled']
    while time.monotonic()<end:
        last=live(m,boot);d=last["report"]
        need(d["cycle"]!="missed","false missed alert before systemd dispatch deadline")
        if d["cycle"] not in progress:progress.append(d["cycle"])
        if d["cycle"]=="completed":break
        time.sleep(4)
    else:
        print("last_observed="+json.dumps(last,sort_keys=True),file=sys.stderr)
        raise RuntimeError("no natural timer completion in bound")
    delta=last["schedule_mono"][2]/1e6-start
    need(299<=delta<=363 and d["state"]=="ok" and d["systemd_result"]=="success","timer accelerated or result not complete")
    need(d["last_scan"]["totals"]=={"blocked":17,"allowed":1,"auto":2,"manual":1,"events":29,"malformed":0,"auto_bans":0},
         "Guard sanitized counts absent or changed")
    need(d["schedule"]["guard_next_at"]["quality"]=="fresh" and d["schedule"]["guard_last_completed_at"]["quality"]=="fresh",
         "missing observed timestamps")
    need(all(x["state"]=="fresh" for x in d["sources"].values()) and len(d["history"])==1,"missing fixed source/history facts")
    # Negative phase is explicitly manual and cannot satisfy the natural first-timer proof above.
    MODE.touch()
    p=subprocess.run(["/usr/bin/systemctl","--system","start","gf3-guard.service"],env=ENV,cwd="/",stdin=subprocess.DEVNULL,
                     capture_output=True,timeout=10)
    need(p.returncode!=0,"synthetic failure did not fail")
    until=time.monotonic()+25
    while time.monotonic()<until:
        negative=live(m,boot)["report"]
        if negative["cycle"]=="failed" and negative["history"] and negative["history"][0]["outcome"]=="failed": break
        time.sleep(3)
    else: raise RuntimeError("real failed unit and sanitized failure notice did not appear")
    need("192.0.2.41" not in json.dumps(negative) and "fixture-private-string" not in json.dumps(negative),"raw log disclosure")
    print(json.dumps({"kind":"HostedPostbootGuardComponent/1","scope":"hosted systemd with synthetic Guard process; no actual reboot or installed GF3",
            "source_sha":os.environ["LAB_SHA"],"first":pending["report"],"naturally_triggered_after_seconds":round(delta,3),
            "distinct_cycle_states_in_order":progress,
            "completed":d,"failed":negative},sort_keys=True))


if __name__=="__main__":
    if sys.argv[1:]==["viewer"]:unprivileged()
    else:control()
