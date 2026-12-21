"""One enrolled, least-privilege collector independent of viewers; views read only a bounded tmpfs file."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
import subprocess
import sys
import time

from gfctl.adapters.installed_app import observation
from gfctl.adapters.app_backup_metadata import automatic_backup_signals
from gfctl.adapters.postboot_sources import kernel_signals, reboot_signals, system_signals
from gfctl.adapters.installed_identity import boot_id, guest, identity
from gfctl.adapters.installed_volume import resolve_volume
from gfctl.adapters.monitor_sources import backups, cert_signals, database_signals, host_signals, reading
from gfctl.core.lab import Blocked, atomic_json, private_path, read_private
from gfctl.monitor_signals import SPECS, epoch, sample, snapshot, utc

CACHE = Path("/run/gfctl-lab-monitor/cache.json")
PERIOD = 2
BIND = ("host_id","instance","machine_id","run_id")
APP = ("app_state","app_restart_count","app_restart_policy","https_reachable","gf3_db_health","private_health",
       "proxy_health","containers_running","app_memory_bytes","app_cpu_one_core_percent")
SYSTEM = ("systemd_state","systemd_failed_count","systemd_failed_units","guard_cycle","guard_last_completed_at",
          "guard_completed_age_s","guard_last_trigger_at","guard_next_at","guard_due_by","guard_details","guard_service_state","guard_timer_state",
          *(k for k in SPECS if SPECS[k].source in {"systemd.unit","systemd.unit_file"}))
KERNEL = ("kernel_active","kernel_installed_count","kernel_installed")
AUTO_BACKUPS = ("auto_backup_age_s","auto_backup_latest_at","auto_backup_count","auto_backup_inventory")
DB = ("sqlite_bytes","sqlite_wal_bytes","db_connectivity","ef_applied_count","ef_applied_head","ef_lock")
BACKUPS = ("backup_age_s","backup_retained_count","backup_indexed_count")
HOST = ("cpu_percent","ram_used_percent","ram_available_bytes","ram_total_bytes","swap_used_bytes","swap_total_bytes",
        "disk_free_percent","inode_free_percent","disk_available_bytes","inode_available_count","io_read_bps",
        "io_write_bps","net_rx_bps","net_tx_bps","host_uptime_s","ram_pressure_percent")
EXPECTED_ERRORS = (Blocked,OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError)


def app_signals(conf, boot, now, prior):
    row = observation(conf, boot)
    when = now-(time.monotonic_ns()-row["observed_monotonic_ns"])/1e9
    app = row["app"]
    data = {"app_state":reading(app["state"],when),
            "private_health":reading("ok" if app["healthy"] else "fail",when),
            "proxy_health":reading("ok" if row["proxy_healthy"] else "fail",when)}
    for k,value in (("app_restart_policy",app.get("restart_policy")),("https_reachable",row.get("https_reachable")),
                    ("gf3_db_health",row.get("gf3_database"))):
        if k=="app_restart_policy" and isinstance(value,str):
            data[k]=reading(value,when)
        elif type(value) is bool and k!="app_restart_policy":
            data[k]=reading("ok" if value else "fail",when)
    # Only the single enrolled GF3 application container; proxy is a systemd process on this profile.
    data["containers_running"] = reading(int(app["state"]=="running"),when)
    if type(app.get("restart_count")) is int and app["restart_count"] >= 0:
        data["app_restart_count"] = reading(app["restart_count"],when)
    # CPUUsage is cumulative for one enrolled container. Do not mix starts or infer
    # zero during a counter reset. A reading at 100% means one logical CPU in use.
    key=(app["container_id"],app["started_at"])
    cg=row.get("container_usage")
    if isinstance(cg,dict) and app["state"]=="running":
        cpu=cg.get("cpu_usec");mem=cg.get("memory_bytes");t=row["observed_monotonic_ns"]
        if type(mem) is int and 0<=mem<=2**53:data["app_memory_bytes"]=reading(mem,when)
        if type(cpu) is int and 0<=cpu<=2**53:
            last=prior.get("app")
            if last and last[0]==key and 0<t-last[1]<=30_000_000_000 and cpu>=last[2]:
                data["app_cpu_one_core_percent"]=reading(round(100000*(cpu-last[2])/(t-last[1]),3),when)
            prior["app"]=(key,t,cpu)
        else:prior.pop("app",None)
    else:prior.pop("app",None)
    return data


def proxy_signals(now, mono, prior):
    """The isolated nginx profile is a fixed systemd unit, not an invented second container."""
    argv=["/usr/bin/systemctl","--system","show","gfctl-lab-nginx.service","--no-pager",
          "-p","LoadState","-p","ActiveState","-p","InvocationID","-p","CPUUsageNSec","-p","MemoryCurrent"]
    p=subprocess.run(argv,stdin=subprocess.DEVNULL,capture_output=True,timeout=2,
                     env={"LC_ALL":"C","PATH":"/usr/bin:/bin"},check=True)
    if len(p.stdout)>2048:return {}
    f=dict(line.split("=",1) for line in p.stdout.decode("ascii").splitlines() if "=" in line)
    state=f.get("ActiveState")
    if f.get("LoadState")!="loaded" or state not in SPECS["nginx_state"].values:return {}
    out={"nginx_state":reading(state,now)}
    if state!="active":
        prior.pop("nginx",None);return out
    def number(key,maxval):
        s=f.get(key,"")
        return int(s) if re.fullmatch(r"[0-9]{1,20}",s) and int(s)<=maxval else None
    ram=number("MemoryCurrent",2**53);cpu=number("CPUUsageNSec",2**64-2);inv=f.get("InvocationID","")
    if ram is not None:out["nginx_memory_bytes"]=reading(ram,now)
    if cpu is not None and re.fullmatch("[0-9a-f]{32}",inv):
        old=prior.get("nginx")
        if old and inv==old[0] and 0<mono-old[1]<=35 and cpu>=old[2]:
            out["nginx_cpu_one_core_percent"]=reading(round((cpu-old[2])/(1e7*(mono-old[1])),3),now)
        prior["nginx"]=(inv,mono,cpu)
    else:prior.pop("nginx",None)
    return out


class Collector:
    """One bounded writer. Runtime callbacks are fixed below; there is no remote scheduling verb."""
    def __init__(self, conf, boot, cache=CACHE):
        self.conf,self.boot,self.cache=conf,boot,cache
        self.root=Path(conf["root"])
        self.prior={}; self.service_prior={}; self.values={}; self.next={}; self.seq=0

    def host(self,now,mono):
        data,self.prior=host_signals(self.root,now,self.prior,mono=mono)
        return data

    def tick(self, *, now=None, mono=None):
        now=time.time() if now is None else now
        mono=time.monotonic() if mono is None else mono
        groups=((HOST,PERIOD,lambda:self.host(now,mono)),
                (APP,6,lambda:app_signals(self.conf,self.boot,now,self.service_prior)),
                (DB,25,lambda:database_signals(resolve_volume(self.root),now)),
                (("nginx_state","nginx_cpu_one_core_percent","nginx_memory_bytes"),10,lambda:proxy_signals(now,mono,self.service_prior)),
                (SYSTEM,8,lambda:system_signals(self.conf,self.boot,now,mono)),
                (KERNEL,75,lambda:kernel_signals(now)),
                (("reboot_required",),15,lambda:reboot_signals(now)),
                (AUTO_BACKUPS,60,lambda:automatic_backup_signals(resolve_volume(self.root),now)),
                (("tls_remaining_days",),300,lambda:cert_signals(now)),
                (BACKUPS,60,lambda:backups(self.root,self.conf,now)))
        for keys,interval,source in groups:
            key=keys[0]
            if mono<self.next.get(key,0):
                continue
            self.next[key]=mono+interval
            try:
                raw=source()
            except EXPECTED_ERRORS:
                raw={}
            for name in keys:
                v=sample(name,raw.get(name),now)
                # Old Guard schedules/outcome and "reboot not requested" may never masquerade
                # as the current guard/deadline. Historical counters may still be marked stale.
                if (name not in ("guard_cycle","guard_next_at","guard_due_by","guard_last_trigger_at","reboot_required")
                    and v["value"] is None and (prev:=self.values.get(name,{})).get("value") is not None):
                    v=dict(prev,quality="stale",error="source_unavailable")
                self.values[name]=v
        self.seq+=1
        doc={"format":1,"boot":self.boot,"binding":{k:self.conf[k] for k in BIND},
             "tick":self.seq,"mono_ns":int(mono*1e9),"observed_at":utc(now),"signals":self.values}
        atomic_json(self.cache,doc)
        return self.seq


def cached_snapshot(conf, boot, *, cache=CACHE, now=None, mono=None):
    """No probes, sockets, SQL, repair or refresh; cold/obsolete/replaced cache cannot assert health."""
    now=time.time() if now is None else now
    mono=time.monotonic() if mono is None else mono
    blank=snapshot(conf["host_id"],{},now)
    blank.update(collector_state="unavailable",collector_age_s=None,collector_tick=None)
    try:
        private_path(cache.parent,directory=True)
        doc=read_private(cache,limit=24576); ts=epoch(doc.get("observed_at")) if isinstance(doc,dict) else None
        if (not isinstance(doc,dict) or doc.get("format")!=1 or doc.get("boot")!=boot or doc.get("binding")!={k:conf[k] for k in BIND}
            or type(doc.get("tick")) is not int or doc["tick"]<1 or type(doc.get("mono_ns")) is not int
            or not 0<=doc["mono_ns"]<=int(mono*1e9) or ts is None or ts>now+2
            or not isinstance(doc.get("signals"),dict) or not set(doc["signals"])<=SPECS.keys()):
            return blank
        age=mono-doc["mono_ns"]/1e9
        if abs((now-ts)-age)>3:
            return blank  # reboot/clock discontinuity: do not infer fresh or stale from ambiguous time.
        view=snapshot(conf["host_id"],doc["signals"],now)
        if age>3*PERIOD:
            for v in view["signals"].values():
                if v["value"] is not None:
                    v.update(quality="stale",error="collector_stopped_or_delayed")
        view.update(timestamp=doc["observed_at"],collector_state="live" if age<=3*PERIOD else "stale",
                    collector_age_s=round(age,2),collector_tick=doc["tick"])
        return view
    except EXPECTED_ERRORS:
        return blank


def main(args=None):
    args=sys.argv[1:] if args is None else args
    if args:
        raise Blocked("no paths, targets or operations accepted")
    import fcntl
    conf=guest(); root=Path(conf["root"]); identity(root)
    private_path(CACHE.parent,directory=True)
    # Lock the existing private runtime directory itself. No lockfile symlink or rollover.
    fd=os.open(CACHE.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        current=boot_id()
        writer=Collector(conf,current)
        verify_due=0
        while True:
            start=time.monotonic()
            if start>=verify_due:
                if guest()!=conf or boot_id()!=current:
                    raise Blocked("collector host identity changed")
                identity(root);verify_due=start+30
            writer.tick()
            time.sleep(max(.1,start+PERIOD-time.monotonic()))
    finally:
        os.close(fd)


if __name__=="__main__":
    try:
        sys.exit(main())
    except EXPECTED_ERRORS:
        sys.exit("Enrolled monitoring unavailable; no fallback.")
