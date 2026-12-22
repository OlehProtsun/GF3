"""Read-only single-host GF3 workload evidence. Never grants operation authority."""
from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import stat
import subprocess
import sys
import time
from types import SimpleNamespace

from gfctl.adapters.app_backup_metadata import automatic_backup_signals
from gfctl.adapters import single_host_guard
from gfctl.adapters.installed_identity import boot_id, trusted_file
from gfctl.adapters.monitor_sources import reading
from gfctl.adapters.postboot_sources import run
from gfctl.contracts.production_observation import machine_binding
from gfctl.core.backup_fs import pairs
from gfctl.core.lab import Blocked
from gfctl.monitor_signals import epoch, sample

CACHE = Path("/run/gfctl-v2-live/observation.json")
MACHINE = Path("/etc/machine-id")
DATA = Path("/var/lib/docker/volumes/gf3-data/_data")
HTTPS_NAME = "app-gf.com"
MAX_AGE = 20
MAX_BODY = 4096
MAX_CACHE = 8192
HOST = re.compile(r"[0-9a-f]{64}")
FLAGS = ("app_container_health", "nginx_container_state", "app_state", "app_restart_policy", "app_restart_count", "containers_running",
         "https_reachable", "private_health", "gf3_db_health", "tls_remaining_days", "auto_backup_age_s",
         "auto_backup_latest_at", "auto_backup_count", "auto_backup_inventory", "auto_backup_history",
         "guard_details", "guard_last_completed_at")
ENVELOPE = {"kind","machine","boot","wall","mono_ns","signals"}
KIND = "gfctl-v2-same-host-observation/1"
DOCKER = ("/usr/bin/docker","-H","unix:///var/run/docker.sock","container","inspect")
APP = "gf3-gf3-app-1"
NGINX = "gf3-nginx-1"
# Docker inspect uses missingkey=error. Nginx without a healthcheck omits State.Health;
# only absent/null health is optional. A present object still requires its typed Status.
FMT = ('{{.Id}}|{{.Name}}|{{.State.Status}}|{{.HostConfig.RestartPolicy.Name}}|'
       '{{.RestartCount}}|{{$health := index .State "Health"}}'
       '{{if eq $health nil}}none{{else}}{{$health.Status}}{{end}}|'
       '{{range .Mounts}}{{if eq .Destination "/data"}}'
       '{{.Type}},{{.Name}},{{.Source}},{{.RW}};{{end}}{{end}}')
STATES = {"running","exited","created","paused","restarting","dead","removing"}
POLICIES = {"no","always","unless-stopped","on-failure"}
FAIL = (Blocked,OSError,ValueError,TypeError,KeyError,AttributeError,RecursionError,
        http.client.HTTPException,subprocess.SubprocessError)


def require(ok):
    if not ok:
        raise Blocked("no verified local GF3 workload evidence")


def parse_container(line, name):
    require(name in (APP,NGINX) and len(line)<1024)
    row = line.split("|")
    require(len(row)==7 and HOST.fullmatch(row[0]) and row[1]=="/"+name
            and row[2] in STATES and row[3] in POLICIES
            and re.fullmatch(r"[0-9]{1,9}",row[4]) is not None
            and row[5] in {"healthy","unhealthy","starting","none"})
    if name==APP:
        require(row[6]==f"volume,gf3-data,{DATA},true;")
    elif row[6]:
        raise Blocked("Nginx must not own the GF3 data mount")
    return tuple(row)


def inventory():
    # Batch the two fixed names in one Docker invocation and re-check once
    # after sampling. No directory listing or unrestricted JSON inspect.
    text=run([*DOCKER,"--format",FMT,"--",APP,NGINX],limit=2048)
    rows=text.splitlines()
    require(text.endswith("\n") and len(rows)==2)
    return parse_container(rows[0],APP),parse_container(rows[1],NGINX)


def volume():
    for parent in reversed(DATA.parents):
        st=parent.lstat()
        require(stat.S_ISDIR(st.st_mode) and st.st_uid==0 and not st.st_mode&0o022)
    st=DATA.lstat()
    require(stat.S_ISDIR(st.st_mode) and not st.st_mode&0o022)
    return SimpleNamespace(path=DATA,identity={"mount_device":st.st_dev,"mount_inode":st.st_ino})


def tls_health(now):
    signals={}
    # Fixed local TCP boundary and fixed HTTPS identity: no DNS, proxy, redirects,
    # URL inputs, credentials, response disclosure or certificate bypass.
    try:
        # Avoid create_default_context's optional SSLKEYLOGFILE and other
        # ambient trust choices. Reads are the explicit host trust store only.
        cx=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        cx.minimum_version=ssl.TLSVersion.TLSv1_2
        cx.verify_mode=ssl.CERT_REQUIRED
        cx.check_hostname=True
        cx.load_verify_locations(cafile="/etc/ssl/certs/ca-certificates.crt")
        with socket.create_connection(("127.0.0.1",443),timeout=2) as raw:
            with cx.wrap_socket(raw,server_hostname=HTTPS_NAME) as secured:
                req=("GET /api/health HTTP/1.1\r\nHost: "+HTTPS_NAME+
                     "\r\nAccept: application/json\r\nConnection: close\r\n\r\n")
                secured.sendall(req.encode("ascii"))
                res=http.client.HTTPResponse(secured)
                try:
                    res.begin()
                    if res.status != 200:
                        return {"https_reachable":reading("fail",now)}
                    body=res.read(MAX_BODY+1)
                    require(0<len(body)<=MAX_BODY)
                    doc=json.loads(body,object_pairs_hook=pairs)
                    require(type(doc) is dict and doc.keys()=={"status","canConnect"} and
                            doc["status"] in ("ok","degraded","error","unhealthy") and
                            type(doc["canConnect"]) is bool)
                    signals["https_reachable"]=reading("ok",now)
                    signals["private_health"]=reading("ok" if doc["status"]=="ok" else "fail",now)
                    signals["gf3_db_health"]=reading("ok" if doc["canConnect"] else "fail",now)
                finally:
                    res.close()
                expire=ssl.cert_time_to_seconds(secured.getpeercert()["notAfter"])
                if expire>now:
                    signals["tls_remaining_days"]=reading(round((expire-now)/86400,2),now)
    except FAIL:
        # A transport/certificate or malformed service failure is never green.
        return {"https_reachable":reading("fail",now)}
    return signals


def capture():
    now=time.time()
    try:
        a,p=inventory()
    except FAIL:
        return {}
    out={"containers_running":reading(int(a[2]=="running")+int(p[2]=="running"),now),
         "app_restart_policy":reading(a[3],now),"app_restart_count":reading(int(a[4]),now),
         "nginx_container_state":reading(p[2],now),"app_container_health":reading(a[5],now)}
    if a[2] in ("running","created","exited","dead"):
        out["app_state"]=reading("running" if a[2]=="running" else "stopped",now)
    if a[2]=="running" and p[2]=="running":
        out.update(tls_health(now))
    # The fixed Docker readback binds the same /data volume even if GF3 is
    # stopped. The local backup shelf stays useful during an outage.
    try:
        v=volume()
        out.update(automatic_backup_signals(v,now))
        require(v.identity==volume().identity)
    except FAIL:
        out={k:value for k,value in out.items() if not k.startswith("auto_backup_")}
    try:
        require((a,p)==inventory())
    except FAIL:
        return {}
    return out


def checked(raw, *, now, mono_ns, machine, boot):
    require(0<len(raw)<=MAX_CACHE)
    doc=json.loads(raw,object_pairs_hook=pairs)
    require(type(doc) is dict and set(doc)==ENVELOPE and doc["kind"]==KIND and
            doc["machine"]==machine and doc["boot"]==boot and type(doc["mono_ns"]) is int and
            type(doc["wall"]) is int and type(doc["signals"]) is dict and
            doc["signals"].keys()<=set(FLAGS))
    dt=(mono_ns-doc["mono_ns"])/1e9
    require(0<=dt<=MAX_AGE and abs(now-doc["wall"]-dt)<=3)
    for k,obj in doc["signals"].items():
        require(type(obj) is dict and set(obj)=={"value","observed_at"} and
                (st:=epoch(obj["observed_at"])) is not None and doc["wall"]-MAX_AGE<=st<=now+1)
        require(sample(k,obj,now)["value"]==obj["value"])
    return doc["signals"]


def read(*, now, machine, boot):
    try:
        raw=trusted_file(CACHE,limit=MAX_CACHE)
        return checked(raw,now=now,mono_ns=time.monotonic_ns(),machine=machine,boot=boot)
    except FAIL:
        return {}


def publish():
    """Root-owned tmpfs receipt only. Installation and service enabling are separate."""
    require(sys.platform=="linux" and os.geteuid()==0)
    # No service can choose a destination. Require an independently provisioned,
    # private-to-root writable directory, not created implicitly by this module.
    for parent in reversed(CACHE.parents):
        st=parent.lstat()
        require(stat.S_ISDIR(st.st_mode) and st.st_uid==0 and not st.st_mode&0o022)
    directory=os.open(CACHE.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    name=".observation-"+secrets.token_hex(16)
    made=False
    try:
        st=os.fstat(directory)
        require(st.st_uid==0 and st.st_gid>0 and stat.S_IMODE(st.st_mode)==0o750)
        mid=machine_binding(trusted_file(MACHINE,64)); boot=boot_id()
        now=time.time(); mono=time.monotonic_ns()
        data={**capture(),**single_host_guard.capture(boot)}
        require(mid==machine_binding(trusted_file(MACHINE,64)) and boot==boot_id())
        require(time.monotonic_ns()-mono<=MAX_AGE*10**9)
        body=json.dumps({"kind":KIND,"machine":mid,"boot":boot,"wall":int(now),"mono_ns":mono,
                         "signals":data},sort_keys=True,separators=(",",":"),allow_nan=False).encode()
        checked(body,now=time.time(),mono_ns=time.monotonic_ns(),machine=mid,boot=boot)
        fd=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,
                   0o640,dir_fd=directory)
        made=True
        with os.fdopen(fd,"wb") as file:
            os.fchown(file.fileno(),0,st.st_gid)
            os.fchmod(file.fileno(),0o640)
            file.write(body);file.flush();os.fsync(file.fileno())
        os.replace(name,CACHE.name,src_dir_fd=directory,dst_dir_fd=directory)
        made=False
        os.fsync(directory)
    finally:
        try:
            if made:
                os.unlink(name,dir_fd=directory)
        finally:
            os.close(directory)


if __name__=="__main__":
    if len(sys.argv)!=1:
        raise SystemExit(2)
    try:
        publish()
    except FAIL:
        raise SystemExit(3)
