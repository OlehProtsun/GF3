"""Exact v1 compatibility profile, separate from application release recognition.
Helper/unit SHA-256 values are Git bytes at 1a8d5da; menu pins are from its operator runbook.
Unknown local variants require a separate profile review, never automatic enrollment.
"""
from pathlib import Path
import os
import re
import stat

V1_PROFILE = "1a8d5da3f2a1e874bba2a8e59232fee01cec880f"
V1_HELPERS = {
    "gf3_prepare_release.py":"f1e30af2fa45ed254558008e7550f52b5df2c8009f28661cb915024f107e16c9",
    "gf3_release.py":"528cb72d40bf1f5df0b7cfb31461566e4071306b3398e98ff8181616099ddf4e",
    "gf3_maintenance.py":"318b96620fa41a22a83a8ea10f857a09fedae710f202067ceeb22feb8c7c0c28",
    "gf3_guard.py":"9ca23ea687268ff39d25c8c5951dbc5678f29d24bd95dd1e911b379eff1d5b91"}
V1_UNITS = {"gf3-guard.service":"0981e50ffceaed4bbc5a41f7f7bc284b4aabba3675b8986b5d0c6e3ea2bfbe4e",
            "gf3-guard.timer":"cf467e8b0b63ecc526d055f0252e132608079cd09db1b540e7ab96a9518bcf81"}
V1_MENUS = ("582200f62900359d7e7593ba430c3d35ce10129e47842826bd585bab9b7b995a",
            "b54f28e0e4e4a36c2296e96e069d0f4cb0a179eb18847fda91eb8d88e6759313")
RESERVE_BYTES, RESERVE_INODES = 1024**3, 4096
MOUNTS = ("/opt","/var/lib/gf3-deploy","/var/lib/docker")


def menu():
    from observer import protected, require, hashed, small
    p=Path("/usr/local/bin/gfctl")
    protected(p.parent,directory=True)
    s=p.lstat()
    if stat.S_ISLNK(s.st_mode):
        require(s.st_uid==0,"untrusted v1 menu link")
        dest=(p.parent/os.readlink(p)).resolve(strict=True)
        require(dest==Path("/opt/gf/ops/gfctl"),"unknown v1 menu location")
        p=dest
    return {"placement":"checkout" if p==Path("/opt/gf/ops/gfctl") else "system",
            "sha256":hashed(small(p,2*1024*1024))}


def guard():
    from observer import fixed, require, hashed, small
    result={}
    for unit in V1_UNITS:
        path=Path("/etc/systemd/system")/unit
        fields=fixed(["/usr/bin/systemctl","--no-pager","--all","show",unit,
                      "--property=FragmentPath,DropInPaths,NeedDaemonReload,ActiveState,UnitFileState"])
        values=dict(line.split("=",1) for line in fields.splitlines() if "=" in line)
        require(values.get("FragmentPath")==str(path) and values.get("DropInPaths")==""
                and values.get("NeedDaemonReload")=="no","effective Guard unit differs from observed file")
        result[unit]={"sha256":hashed(small(path,65536))}
        if unit.endswith(".timer"):
            result[unit].update(active=values.get("ActiveState")=="active", enabled=values.get("UnitFileState")=="enabled")
    return result


def proxy():
    from observer import DOCKER, HASH, fixed, require, small, strict
    # This root-controlled v1 approval contains the already reviewed image pin.
    # Do not execute it, print its contents, or consult any environment/secrets file.
    approved=small(Path("/etc/gfctl/approved-release.conf"),65536)
    lines=[x.rstrip(b"\r") for x in approved.splitlines() if re.match(rb"^\s*(?:export\s+)?NGINX_IMAGE\s*=",x)]
    require(len(lines)==1, "missing or duplicate v1 Nginx image pin")
    m=re.fullmatch(rb"NGINX_IMAGE=(nginx@sha256:[0-9a-f]{64})",lines[0])
    require(m is not None, "invalid v1 Nginx image pin")
    pin=m.group(1).decode("ascii")
    fmt=('{{.Id}}|{{.Image}}|{{.State.Status}}|{{index .Config.Labels "com.docker.compose.project"}}|'
         '{{index .Config.Labels "com.docker.compose.service"}}')
    values=fixed([*DOCKER,"container","inspect","--format",fmt,"gf3-nginx-1"]).split("|")
    require(len(values)==5 and values[2:]==["running","gf3","nginx"],"wrong or inactive v1 proxy")
    actual=strict("sha256:"+HASH,values[1]); ident=strict(HASH,values[0])
    # Image inspect is local only; it cannot pull a missing pin. The config ID is distinct from the pin.
    known=fixed([*DOCKER,"image","inspect","--format","{{.Id}}",pin])
    require(known==actual,"running Nginx differs from v1's independently pinned image")
    return {"container":ident,"image":actual,"approved_repo_digest":pin}


def capacities(details=False):
    result={}
    for name in MOUNTS:
        try:
            fs=os.statvfs(name)
            n=fs.f_bavail*fs.f_frsize
            good=n>=RESERVE_BYTES and fs.f_favail>=RESERVE_INODES
            result[name]=({"available_bytes":n,"available_inodes":fs.f_favail,"sufficient":good}
                          if details else "sufficient" if good else "below-reserve")
        except OSError:
            result[name]=None
    return result


def blockers(facts):
    g=facts.get("guard") or {}; timer=g.get("gf3-guard.timer") or {}; active=facts.get("active") or {}
    app=facts.get("app") or {}; sector=facts.get("capacity") or {}; menu_id=(facts.get("menu") or {}).get("sha256")
    checks=(
       (bool(facts.get("host")),"unknown host/boot identity"),
       (bool(facts.get("checkout") and facts["checkout"]==active.get("sha")),"active release does not match local PROD2 ref"),
       (facts.get("helpers")==V1_HELPERS,"unknown or unreviewed v1 helper identities"),
       (menu_id in V1_MENUS,"unrecognized or unreadable v1 menu"),
       (all((g.get(k) or {}).get("sha256")==v for k,v in V1_UNITS.items()) and
        timer.get("active") is True and timer.get("enabled") is True and active.get("guard_marker") is True,
        "Guard units, enabled/active timer or release marker not verified"),
       (app.get("state")=="running" and app.get("health")=="healthy" and facts.get("db_epoch"),
        "application health, exact volume consumer or database mutation epoch unknown"),
       (bool(facts.get("proxy")),"running proxy not bound to approved Nginx digest"),
       (facts.get("maintenance_clear") is True,"unknown or open v1 maintenance transaction"),
       (all(sector.get(p)=="sufficient" for p in MOUNTS),"disk or inode reserve insufficient or unknown"))
    return [reason for ok,reason in checks if not ok]
