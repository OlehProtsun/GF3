"""Read-only, fixed installed Linux post-reboot evidence for the single shared collector."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess

from gfctl.adapters.installed_identity import trusted_file
from gfctl.adapters.monitor_sources import reading
from gfctl.core import guard_telemetry as g
from gfctl.core.backup_fs import pairs
from gfctl.core.lab import Blocked
from gfctl.monitor_signals import KERNEL_PATTERN as KERNEL, UNIT_PATTERN as UNIT_ID, utc

KERNEL_PKG = re.compile(r"linux-image-(?:unsigned-)?([0-9]+\.[0-9]+\.[0-9]+-[0-9]+-[A-Za-z0-9.+~-]+(?:-[A-Za-z0-9.+~-]+)*)")
LIMIT = 16
UNITS = ("docker.service","containerd.service","gfctl-lab-app.service","gfctl-lab-nginx.service",
         "ssh.socket","ssh.service","gf3-guard.timer","gf3-guard.service")
BUS = "org.freedesktop.systemd1"
CTL = ("/usr/bin/systemctl","--system","--no-pager","--no-ask-password")
G_SERVICE="gf3-guard.service"; G_TIMER="gf3-guard.timer"
BOOT_MARKER = Path("/run/reboot-required")
GUARD_JOURNAL = Path("/run/gfctl-lab/guard-monitor.json")
ENV = {"LC_ALL":"C","PATH":"/usr/bin:/bin","SYSTEMD_COLORS":"0","DBUS_SYSTEM_BUS_ADDRESS":"unix:path=/run/dbus/system_bus_socket"}
BIND = ("host_id","run_id","instance","machine_id")
FAIL = (Blocked,OSError,ValueError,TypeError,KeyError,IndexError,RecursionError,subprocess.SubprocessError)


def run(argv, *, limit, codes=(0,)):
    """Allowlisted argv only at each call site; no shell, user target, inherited bus address or credentials."""
    p=subprocess.run(argv,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                     env=ENV,cwd="/",timeout=1,check=False)
    if p.returncode not in codes or len(p.stdout)>limit:raise Blocked("no bounded host result")
    return p.stdout.decode("utf8")


def kernel_signals(now):
    v={}
    try:
        active=os.uname().release
        if re.fullmatch(KERNEL,active):v["kernel_active"]=reading(active,now)
    except (OSError,AttributeError):pass
    try:
        raw=run(["/usr/bin/dpkg-query","-W","-f=${db:Status-Abbrev}\t${Package}\n",
                 "linux-image-*"],limit=16384)
        installed=set()
        for row in raw.splitlines():
            status,pkg=row.split("\t")
            m=KERNEL_PKG.fullmatch(pkg)
            # Ignore meta packages, held old config entries, half installs and deb residuals.
            if (m and len(status)==3 and status[0] in "ih" and status[1:]=="i "
                and re.fullmatch(KERNEL,m[1])):
                installed.add(m[1])
        v.update(kernel_installed_count=reading(len(installed),now),
                 kernel_installed=reading(sorted(installed)[:LIMIT],now))
    except FAIL:pass
    return v


def reboot_signals(now):
    try:
        parent=BOOT_MARKER.parent.lstat()
        if not stat.S_ISDIR(parent.st_mode) or parent.st_uid!=0 or parent.st_mode&0o022:return {}
        try:
            st=BOOT_MARKER.lstat()
        except FileNotFoundError:
            return {"reboot_required":reading("not_requested",now)}
        if not stat.S_ISREG(st.st_mode) or st.st_uid!=0 or st.st_nlink!=1 or st.st_mode&0o022:return {}
        return {"reboot_required":reading("required",now)}
    except OSError:return {}


def failed_units(raw):
    names=set()
    rows=raw.splitlines()
    for line in rows:
        a=line.split(maxsplit=4)
        if len(a)<4 or a[2]!="failed" or not re.fullmatch(UNIT_ID,a[0]):
            raise Blocked("ambiguous failed-unit inventory")
        if a[0] in names:raise Blocked("duplicate failed unit")
        names.add(a[0])
    return len(names),sorted(names)[:LIMIT]


def state_signals(now):
    v={}
    try:
        raw=run([*CTL,"is-system-running"],limit=80,codes=(0,1))
        state=raw.strip()
        if state in {"initializing","starting","running","degraded","maintenance","stopping","offline","unknown"}:
            v["systemd_state"]=reading(state,now)
    except FAIL:pass
    # Query enumeration independently of global one-word health. Conflict is never all-clear.
    try:
        raw=run([*CTL,"--full","--no-legend","--plain","list-units","--all","--state=failed"],limit=32768)
        count,names=failed_units(raw)
        v["systemd_failed_count"]=reading(count,now);v["systemd_failed_units"]=reading(names,now)
    except FAIL:pass
    return v


def unit_fields(raw):
    result={};part={}
    for line in [*raw.splitlines(),""]:
        if not line:
            if not part:continue
            u=part.get("Id")
            if u not in UNITS or u in result:raise Blocked("unknown fixed unit")
            result[u]=part;part={}
        else:
            k,v=line.split("=",1)
            if k in part:raise Blocked("duplicate unit field")
            part[k]=v
    return result


def unit_signals(units, now):
    v={}
    names={"docker.service":"docker","containerd.service":"containerd","gfctl-lab-app.service":"gf3_unit",
           "gfctl-lab-nginx.service":"nginx_unit","ssh.socket":"ssh_socket","ssh.service":"ssh_service",
           G_TIMER:"guard_timer",G_SERVICE:"guard_service"}
    for unit,prefix in names.items():
        row=units.get(unit,{})
        if row.get("LoadState")!="loaded":continue
        state=row.get("ActiveState")
        if state in g.UNIT_STATE:v[prefix+"_state"]=reading(state,now)
        file=row.get("UnitFileState")
        if prefix!="guard_service" and file in g.UNIT_FILE:v[prefix+"_boot"]=reading(file,now)
    return v


def props(name, iface, fields):
    if name not in {G_SERVICE,G_TIMER}:raise Blocked("only fixed Guard units")
    obj=name.replace("-","_2d").replace(".","_2e")
    return run(["/usr/bin/busctl","--system","--no-pager","--auto-start=no","get-property",BUS,
                "/org/freedesktop/systemd1/unit/"+obj,BUS+"."+iface,*fields],limit=1024).splitlines()


def unsigned(s, *, when=False):
    if not re.fullmatch(r"t [0-9]{1,20}",s): raise Blocked("invalid D-Bus time")
    a=int(s[2:])
    if when and a==(1<<64)-1:return 0 # systemd's explicit infinite/not set timestamp.
    if not g.usec(a):raise Blocked("unbounded D-Bus time")
    return a


def timer_offsets(s):
    parts=shlex.split(s,posix=True)
    if (len(parts)!=8 or parts[:2]!=["a(stt)","2"] or
        {parts[2],parts[5]}!={"OnActiveUSec","OnUnitInactiveUSec"}):return False
    return (parts[3]==parts[6]==str(g.CADENCE) and all(x.isascii() and x.isdecimal() and len(x)<=20 for x in (parts[4],parts[7])))


def guard_schedule():
    activated,=props(G_TIMER,"Unit",("ActiveEnterTimestampMonotonic",))
    values=props(G_TIMER,"Timer",("NextElapseUSecMonotonic","LastTriggerUSecMonotonic","AccuracyUSec",
                                  "RandomizedDelayUSec","WakeSystem","NextElapseUSecRealtime","TimersMonotonic","Unit"))
    to_next,to_last,accuracy,jitter,wake,wall_next,offsets,target=values
    if wake!="b false" or target!='s "gf3-guard.service"':raise Blocked("wrong Guard timer clock or target")
    acc=unsigned(accuracy); random=unsigned(jitter); wall=unsigned(wall_next,when=True)
    conforming=0<acc<=120_000_000 and random==0 and not wall and timer_offsets(offsets)
    return unsigned(activated),unsigned(to_next,when=True),unsigned(to_last,when=True),acc,conforming


def guard_execution():
    return tuple(unsigned(x) for x in props(G_SERVICE,"Service",("ExecMainStartTimestampMonotonic","ExecMainExitTimestampMonotonic")))


def runtime_guard(conf, boot, now, mono):
    doc=json.loads(trusted_file(GUARD_JOURNAL,limit=16384),object_pairs_hook=pairs)
    t=doc["observed_monotonic_ns"]
    if (doc.get("format")!=2 or doc.get("boot")!=boot or doc.get("binding")!={k:conf[k] for k in BIND}
        or type(t) is not int or not g.stamp(doc["checked_at"]) or
        not 0<=round(mono*10**9)-t<=24_000_000_000 or abs(now-doc["checked_at"]-(mono-t/1e9))>3
        or doc["journal"] not in ("available","unavailable") or type(doc["history"]) is not list
        or len(doc["history"])>g.MAX_RUNS):raise Blocked("stale or foreign Guard receipt")
    def event(e):
        if (type(e) is not dict or set(e)!={"at","monotonic_usec","outcome","error","reloaded"} or not g.stamp(e["at"])
            or not g.usec(e["monotonic_usec"]) or not 0<e["monotonic_usec"]<=t//1000 or e["at"]>now+1):
            raise Blocked("unknown Guard event")
        public={k:e[k] for k in ("outcome","error","reloaded")};public["at"]=utc(e["at"])
        if not g.wire_run(public):raise Blocked("unsafe Guard event")
        return public
    rows=[event(e) for e in doc["history"]]
    seq=[e["monotonic_usec"] for e in doc["history"]]
    if seq!=sorted(set(seq),reverse=True):raise Blocked("unordered Guard events")
    observed=doc["summary"]; summary=None; last=None
    if observed is not None:
        if type(observed) is not dict or set(observed)!={"event","totals","feeds"}:raise Blocked("unknown Guard summary")
        row=event(observed["event"])
        if row["outcome"]!="completed":raise Blocked("not a completed Guard summary")
        if any(e["outcome"]=="completed" for e in doc["history"]) and observed["event"]!=next(e for e in doc["history"] if e["outcome"]=="completed"):
            raise Blocked("history and latest completed scan do not agree")
        last=observed["event"]
        feeds={}
        for name,f in observed["feeds"].items():
            if name not in g.FEEDS or type(f) is not dict or set(f)!={"age_seconds","active","stale","error"}:
                raise Blocked("unknown feed projection")
            age=f["age_seconds"]
            if ((age is not None and not g.count(age)) or not g.count(f["active"]) or type(f["stale"]) is not bool):
                raise Blocked("unverifiable feed counters")
            state=("unknown" if age is None else "stale" if f["stale"] or age>=g.FEED_TTL
                   else "fresh" if f["active"]>0 else "inactive")
            feeds[name]={"age_at_scan_s":age,"active_at_scan":f["active"],"state_at_scan":state,"error":f["error"]}
        summary={"at":row["at"],"reloaded":row["reloaded"],"totals":observed["totals"],"feeds":feeds}
    details={"journal":doc["journal"],"runs":rows,"scan":summary,"systemd_result":None}
    if not g.wire_details(details):raise Blocked("invalid projected Guard receipt")
    return details,last,doc["history"][0] if doc["history"] else None


def guard_signals(conf, boot, now, mono, units):
    t=units.get(G_TIMER,{});s=units.get(G_SERVICE,{})
    schedule=exec_=last=latest=None
    try:
        if t.get("LoadState")=="loaded":schedule=guard_schedule()
    except FAIL:pass
    try:
        if s.get("LoadState")=="loaded":
            got=guard_execution()
            if len(got)==2:exec_=got
    except FAIL:pass
    try:
        details,last,latest=runtime_guard(conf,boot,now,mono)
    except FAIL:
        details={"journal":"unavailable","runs":[],"scan":None,"systemd_result":None}
    r=s.get("Result")
    if r=="success" or (type(r) is str and r in g.FAIL_RESULTS|{"exec-condition"}):details["systemd_result"]=r
    v={"guard_details":reading(details,now)}
    if t or s or last is not None or latest is not None:
        cycle=g.assess(t,s,now_us=round(mono*1e6),schedule=schedule,execution=exec_,last=last,latest=latest)
        v["guard_cycle"]=reading(cycle,now)
    if last:
        v["guard_last_completed_at"]=reading(utc(last["at"]),now)
        v["guard_completed_age_s"]=reading(round(max(0,mono-last["monotonic_usec"]/1e6),1),now)
    if schedule:
        activated,due,trigger,accuracy,cadence=schedule
        if 0<due<=round(mono*1e6)+86400_000_000 and t.get("ActiveState")=="active":
            v["guard_next_at"]=reading(utc(now+due/1e6-mono),now)
            if cadence:
                deadline=due+accuracy+g.SLACK
                if trigger==0:
                    deadline=min(deadline,activated+g.CADENCE+accuracy+g.SLACK)
                if deadline>=due:
                    v["guard_due_by"]=reading(utc(now+deadline/1e6-mono),now)
        if 0<trigger<=round(mono*1e6):
            v["guard_last_trigger_at"]=reading(utc(now+trigger/1e6-mono),now)
    return v


def system_signals(conf, boot, now, mono):
    units={}
    try:
        raw=run([*CTL,"show","--all","-p","Id","-p","LoadState","-p","ActiveState","-p","SubState",
                 "-p","UnitFileState","-p","Result","--",*UNITS],limit=8192,codes=(0,1,4))
        units=unit_fields(raw)
    except FAIL:pass
    return {**state_signals(now),**unit_signals(units,now),**guard_signals(conf,boot,now,mono,units)}
