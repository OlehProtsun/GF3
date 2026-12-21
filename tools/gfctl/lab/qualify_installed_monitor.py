"""Read-only, independent guest-console witness for a genuine 0/1/3 SSH dashboard experiment.

On the enrolled fresh host, start /usr/local/bin/gfctl-v2 dashboard via independent SSH
PTYs. On an independently service-admitted side-by-side host, start
/opt/gfctl-v2-tool/current/gfctl dashboard instead. /usr/local/bin/gfctl is the legacy
v1 menu, never a valid viewer. Tool-placement-only has no live collector and cannot
qualify. Press M; confirm the "Shared measurements /" marker in each terminal, recording
a rendition receipt from each controller PTY before and after the sampled phase.
Run this witness on the independent disposable guest console, not an SSH client.
Never opens or terminates SSH. Reports observed port-22 connection counts, collector
ticks/CPU/RSS, worker CPU/RSS and NIC traffic including SSH, not app-layer estimates.
"""
import argparse
import json
import os
from pathlib import Path
import pwd
import re
import stat
import subprocess
import time

from gfctl.adapters.installed_identity import PROFILE, boot_id, trusted_file
from gfctl.adapters.installed_monitor import CACHE
from gfctl.adapters.monitor_sources import selected
from gfctl.core.lab import Blocked
from qualify_installed_watch import proof
from monitor_viewer import ROUTES, witness

UNITS=("gfctl-lab-monitor.service","gfctl-lab.service")


def check(ok,why):
    if not ok:raise Blocked(why)


def ssh_connections():
    found=0
    for name in ("tcp","tcp6"):
        p=Path("/proc/net")/name
        if name=="tcp6" and not p.exists():continue
        for line in p.read_text("ascii").splitlines()[1:]:
            a=line.split()
            check(len(a)>=4,"invalid kernel socket inventory")
            if a[3]=="01" and a[1].rsplit(":",1)[1]=="0016":found+=1
    return found


def systemd_pid(unit):
    check(unit in UNITS,"fixed role-local units only")
    p=subprocess.run(["/usr/bin/systemctl","--system","show",unit,"-p","MainPID","--value","--no-pager"],
               stdin=subprocess.DEVNULL,capture_output=True,timeout=3,check=True)
    s=p.stdout.decode("ascii").strip()
    check(re.fullmatch(r"[0-9]{1,9}",s),"no stable systemd main PID")
    return int(s)


def process(pid):
    if pid<2:return None
    d=Path("/proc",str(pid));a=(d/"stat").read_text().rsplit(")",1)[1].split()
    rss=next(v.split()[1] for v in (d/"status").read_text().splitlines() if v.startswith("VmRSS:"))
    return {"start":int(a[19]),"ticks":sum(int(a[n]) for n in (11,12,13,14)),"rss":int(rss)*1024}


def tick(run,boot):
    # Independent console (root) can inspect, not update, the private writer-owned tmpfs file.
    owner=pwd.getpwnam("gfctl-runner").pw_uid
    st=CACHE.parent.lstat()
    check(stat.S_ISDIR(st.st_mode) and st.st_uid==owner and st.st_mode&0o077==0,"foreign monitor directory")
    fd=os.open(CACHE,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    with os.fdopen(fd,"rb") as f:
        st=os.fstat(f.fileno())
        check(stat.S_ISREG(st.st_mode) and st.st_uid==owner and st.st_nlink==1 and st.st_mode&0o077==0
              and 0<st.st_size<=24576,"foreign or unbounded cache")
        snap=json.loads(f.read(24577))
    check(snap["binding"]["run_id"]==run and snap["boot"]==boot and type(snap["tick"]) is int,"foreign cache/boot")
    check(0<=time.monotonic_ns()-snap["mono_ns"]<7_000_000_000,"stalled collector")
    return snap["tick"]


def nic(n):
    stats=Path("/sys/class/net",n,"statistics")
    return int((stats/"rx_bytes").read_text()),int((stats/"tx_bytes").read_text())


def measure(run,expected,seconds,route,viewer_pids):
    check(os.geteuid()==0 and not os.getenv("SSH_CONNECTION") and not os.getenv("SSH_CLIENT"),"use independent disposable console, not SSH")
    check(bool(re.fullmatch("[a-f0-9]{32}",run)) and expected in (0,1,3) and 10<=seconds<=120,"invalid phase")
    check(route in ROUTES and len(viewer_pids)==expected and len(set(viewer_pids))==expected,"supply exactly one explicit distinct PID per expected SSH dashboard")
    proof(run);profile=json.loads(trusted_file(PROFILE));boot=boot_id()
    known=tuple(witness(p,route,profile["roles"]) for p in viewer_pids)
    check(len({x[2] for x in known})==expected,"duplicate PTYs")
    dev=selected(Path(profile["root"]))["interface"]
    check(isinstance(dev,str),"ambiguous dedicated guest interface")
    workers=[systemd_pid(u) for u in UNITS]
    pids=workers+list(viewer_pids)
    check(pids[0]>1 and (expected==0 or pids[1]>1),"collector or active session service not running")
    a=[process(p) for p in pids];peak=[p["rss"] if p else None for p in a]
    head=tick(run,boot);net=nic(dev);start=time.monotonic();counts=[]
    while True:
        counts.append(ssh_connections())
        check(counts[-1]==expected,"actual established SSH sessions differ; discard entire phase")
        for i,pid in enumerate(pids):
            pt=process(pid)
            if pt:
                check(pt["start"]==a[i]["start"],"service restarted during phase")
                peak[i]=max(peak[i],pt["rss"])
        if time.monotonic()-start>=seconds:break
        time.sleep(min(1.,max(0,start+seconds-time.monotonic())))
    end=time.monotonic();b=[process(pid) for pid in pids];stop=tick(run,boot);r,t=nic(dev)
    check(all(pid==systemd_pid(u) for pid,u in zip(workers,UNITS)) and boot_id()==boot,"endpoint changed during phase")
    check(r>=net[0] and t>=net[1] and stop>head and len(counts)>=seconds-2,"counter reset, no independent collection or incomplete witness")
    check(known==tuple(witness(p,route,profile["roles"]) for p in viewer_pids),"SSH foreground viewer changed before the end of the observation")
    hz=os.sysconf("SC_CLK_TCK")
    cost={}
    for i,unit in enumerate((*UNITS,*(f"operator-tui-{i+1}" for i in range(expected)))):
        if not a[i]:
            cost[unit]={"state":"not_running","cpu_percent_one_core":None,"rss_peak_bytes":None}
            continue
        dt=b[i]["ticks"]-a[i]["ticks"]
        check(dt>=0,"process CPU counter reset")
        cost[unit]={"state":"running","cpu_percent_one_core":round(100*dt/hz/(end-start),3),"rss_peak_bytes":peak[i],
                    "cpu_ticks_including_waited_children":dt,"start_ticks":a[i]["start"]}
    return {"evidence":"installed-disposable-console-ssh-cost","run_id":run,"boot_id":boot,
            "viewer_route":route,"confirmed_foreground_programs":len(known),"viewer_pts_distinct":expected,"sessions_observed_min":min(counts),"sessions_observed_max":max(counts),"samples":len(counts),
            "seconds":round(end-start,3),"collector_tick_first":head,"collector_tick_last":stop,
            "ssh_nic_rx_bytes":r-net[0],"ssh_nic_tx_bytes":t-net[1],"processes":cost,
            "limits":"Dedicated interface traffic includes all guest traffic. Correlate with independently opened, active Monitoring PTYs; no invented attribution."}


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--expected-disposable-run",required=True)
    p.add_argument("--sessions",type=int,choices=(0,1,3),required=True);p.add_argument("--seconds",type=int,default=30)
    p.add_argument("--operator-mode",choices=tuple(ROUTES),required=True)
    p.add_argument("--viewer-pid",action="append",type=int,default=[],help="PID printed by each independent exec-into-v2 foreground SSH shell")
    a=p.parse_args()
    print(json.dumps(measure(a.expected_disposable_run,a.sessions,a.seconds,a.operator_mode,a.viewer_pid),sort_keys=True))
