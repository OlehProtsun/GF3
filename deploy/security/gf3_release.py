#!/usr/bin/env python3
"""Manage GF3's production Compose release without replacing its network or database."""

import argparse
from contextlib import closing, contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import ipaddress
import io
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import sqlite3
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
from types import ModuleType


ROOT = Path("/opt/gf")
STATE = Path("/var/lib/gf3-deploy")
RUNTIME = ROOT / "deploy/security/runtime"
DOMAIN = "app-gf.com"
PROJECT = "gf3"
NETWORK = PROJECT + "_gf3-internal"
GUARD_TIMER_UNIT = Path("/etc/systemd/system/gf3-guard.timer")
GUARD_SERVICE_UNIT = Path("/etc/systemd/system/gf3-guard.service")
CERT = "/etc/nginx/certs/fullchain.pem"
KEY = "/etc/nginx/certs/privkey.pem"
WEB = "/var/www/certbot"
GEO = "/etc/nginx/gf3-security"
LOG = "/var/log/nginx/gf3-security"
TEMPLATE = "/etc/nginx/templates/default.conf.template"
CONFIG = "/etc/nginx"
SHA = re.compile(r"[0-9a-f]{40}")
IMAGE_DIGEST = re.compile(r"nginx@sha256:[0-9a-f]{64}")
DEPLOY_LOCK = Path("/run/lock/gf3-prod-deploy.lock")
SAME_HOST_PATH = Path("/usr/local/libexec/gf3/gf3_same_host_control.py")
SAME_HOST_REVIEW = Path("/etc/gfctl/same-host-release-review.json")
SAME_HOST_STATE = Path("/var/lib/gf3-deploy/gfctl-same-host-control.json")
ENV = {key: os.environ[key] for key in ("HOME", "PATH", "LANG", "LC_ALL", "SSH_AUTH_SOCK")
       if key in os.environ}
ENV.update(GIT_TERMINAL_PROMPT="0", DOCKER_HOST="unix:///var/run/docker.sock")


class ReleaseError(Exception):
    pass


class GitMergeError(ReleaseError):
    def __init__(self, code, reason, reported_paths):
        super().__init__(f"git merge --ff-only failed (exit {code}): {reason}")
        self.code = code
        self.reason = reason
        self.reported_paths = reported_paths


def require(condition, message):
    if not condition:
        raise ReleaseError(message)


def command(*args, cwd=None, timeout=120, capture=True, check=True, data=None, extra_env=None):
    is_git = args[0] == "git"
    result = subprocess.run(args, cwd=cwd, env={**ENV, **(extra_env or {})}, timeout=timeout, text=not is_git,
                            input=data, capture_output=capture)
    stdout, stderr = result.stdout, result.stderr
    if is_git:
        stdout = stdout.decode("utf-8", "surrogateescape") if isinstance(stdout, bytes) else stdout
        stderr = stderr.decode("utf-8", "surrogateescape") if isinstance(stderr, bytes) else stderr
    if check and result.returncode:
        if is_git and "merge" in args:
            diagnostic = (stderr or "").lower()
            reasons = (
                ("index.lock", "Git index lock or another writer"),
                ("cannot lock ref", "Git ref lock or another writer"),
                ("untracked working tree", "untracked files would be overwritten"),
                ("local changes", "tracked changes would be overwritten"),
                ("permission denied", "check checkout and Git metadata permissions"),
                ("not possible to fast-forward", "checkout no longer fast-forwards"),
                ("dubious ownership", "check Git checkout ownership"),
            )
            reason = next((message for token, message in reasons if token in diagnostic),
                          "check branch, checkout status and Git write access")
            # Only paths also present in the incoming Git diff are retained in the audit.
            reported = [line[1:] for line in (stderr or "").split("\n") if line.startswith("\t")]
            raise GitMergeError(result.returncode, reason, reported)
        if args[0] == "systemctl":
            unit = next((arg for arg in args if arg in ("gf3-guard.timer", "gf3-guard.service")), "")
            raise ReleaseError(f"systemctl {args[1]} {unit} failed (exit {result.returncode}); "
                               "check systemctl status and the unit journal")
        if args[0] == "/usr/bin/python3":
            hint = ("Guard lock is busy; let the other Guard command finish"
                    if (stderr or "").strip() == "GF3 guard: Deployment guard could not acquire its lock"
                    else "check Guard state, filesystem permissions and the active Nginx configuration")
            raise ReleaseError(f"Guard {args[2]} failed (exit {result.returncode}); {hint}")
        raise ReleaseError(f"{Path(args[0]).name} {args[1]} failed (exit {result.returncode})")
    return stdout if capture else ""


def docker_json(*args):
    return json.loads(command("docker", *args))


def git(*args, root=None):
    root = ROOT if root is None else root
    return command("git", "-c", f"safe.directory={root}", *args, cwd=root, timeout=180,
                   extra_env={"LC_ALL": "C"})


def git_status(*args, root=None):
    # Status is a read-only gate. An optional index refresh can invoke post-index-change.
    return git("--no-optional-locks", "status", *args, root=root)


def safe_path(path, private=False):
    path = Path(path)
    require(path.is_absolute(), "Expected absolute path")
    for entry in [*reversed(path.parents), path]:
        info = entry.lstat()
        require(not stat.S_ISLNK(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022,
                f"Root ownership and protected path required: {entry}")
    if private:
        require(not path.stat().st_mode & 0o077, f"Private permissions required: {path}")


def verified_checkout(source, revision):
    require(git("rev-parse", "HEAD", root=source).strip() == revision, "Candidate checkout is at a different revision")
    require(not git_status("--porcelain", "--untracked-files=all", root=source), "Candidate checkout is dirty")


def write(path, contents):
    descriptor, filename = tempfile.mkstemp(dir=path.parent, prefix=".pending-")
    pending = Path(filename)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(contents)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)


def store(path, value):
    write(path, (json.dumps(value, indent=2) + "\n").encode())


def save_compose(bundle, config):
    # Rendered credentials can contain literal dollars. Compose interpolates the saved manifest again.
    def literal(value):
        if isinstance(value, str):
            return value.replace("$", "$$")
        if isinstance(value, dict):
            return {key: literal(item) for key, item in value.items()}
        if isinstance(value, list):
            return [literal(item) for item in value]
        return value

    store(bundle / "compose.json", literal(config))


@contextmanager
def lock(path):
    import fcntl

    with os.fdopen(os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600), "r+b") as handle:
        deadline = time.monotonic() + 120
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                require(time.monotonic() < deadline, f"Lock timeout: {path}")
                time.sleep(0.25)
        yield handle


def same_host_configured():
    return any(os.path.lexists(path) for path in (SAME_HOST_PATH, SAME_HOST_REVIEW, SAME_HOST_STATE))


def same_host_module():
    if not same_host_configured():
        return None

    def protected_bytes(path, limit, private=False):
        safe_path(path, private=private)
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        with os.fdopen(fd, "rb") as stream:
            info, named = os.fstat(fd), path.lstat()
            require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022
                    and info.st_nlink == 1 and (info.st_dev, info.st_ino) == (named.st_dev, named.st_ino)
                    and (not private or stat.S_IMODE(info.st_mode) == 0o600)
                    and 0 < info.st_size <= limit, "Untrusted same-host control input")
            raw = stream.read(limit + 1)
            def stamp(s):
                return (s.st_dev, s.st_ino, s.st_uid, s.st_gid, s.st_mode, s.st_nlink,
                        s.st_size, s.st_mtime_ns, s.st_ctime_ns)
            require(len(raw) == info.st_size and stamp(os.fstat(fd)) == stamp(info) == stamp(path.lstat()),
                    "Same-host control file changed while loading")
            return raw

    reviewed = json.loads(protected_bytes(SAME_HOST_REVIEW, 8192, private=True))
    raw = protected_bytes(SAME_HOST_PATH, 2 << 20)
    require(reviewed.get("engine") == "gf3-stock-same-host-release-v1"
            and hashlib.sha256(raw).hexdigest() == reviewed.get("sha256", {}).get("control"),
            "Same-host control code was not independently reviewed")
    module = ModuleType("gf3_same_host_control")
    module.__file__ = str(SAME_HOST_PATH)
    exec(compile(raw, module.__file__, "exec"), module.__dict__)
    return module


def compose(bundle, *args, **kwargs):
    return command("docker", *compose_args(), "-f", str(bundle / "compose.json"), *args, **kwargs)


def compose_args():
    return ["compose", "-p", PROJECT, "--env-file", os.devnull]


def render(source):
    deploy = source / "deploy"
    return docker_json("compose", "-p", PROJECT, "--env-file", str(deploy / ".env"),
                       "-f", str(deploy / "docker-compose.yml"),
                       "-f", str(deploy / "docker-compose.https.yml"), "config", "--format", "json")


def container(service):
    item, = docker_json("inspect", f"{PROJECT}-{service}-1")
    require(item["Config"]["Labels"]["com.docker.compose.project"] == PROJECT, "Wrong Docker project")
    return item


def topology():
    bridge, = docker_json("network", "inspect", NETWORK)
    app, nginx = container("gf3-app"), container("nginx")
    require(set(bridge["Containers"]) == {app["Id"], nginx["Id"]}, "GF3 bridge must contain only app and Nginx")
    cidrs = [ipaddress.ip_network(row["Subnet"]) for row in bridge["IPAM"]["Config"] if "Subnet" in row]
    ipv4, = [entry for entry in cidrs if entry.version == 4]
    for item in (app, nginx):
        endpoint = item["NetworkSettings"]["Networks"][NETWORK]
        require(ipaddress.ip_address(endpoint["IPAddress"]) in ipv4, "Container peer outside GF3 bridge")
    require(not app["HostConfig"]["PortBindings"], "Backend has published ports")
    mounts = [entry for entry in app["Mounts"] if entry["Destination"] == "/data"]
    require(len(mounts) == 1 and mounts[0]["Type"] == "volume", "Backend /data must use the existing named volume")
    return bridge["Id"], str(ipv4), mounts[0]["Name"]


def verify_ipv6():
    addresses = socket.getaddrinfo(DOMAIN, 443, type=socket.SOCK_STREAM)
    if any(ipaddress.ip_address(row[4][0]).version == 6 for row in addresses):
        bridge, = docker_json("network", "inspect", NETWORK)
        require(bridge["EnableIPv6"], "Advertised AAAA requires a native IPv6 Docker bridge to preserve client IP")


def mounts(service):
    return {row["target"]: row for row in service.get("volumes", [])}


# Set only inside main() after the incumbent root engine has admitted this exact deploy child.
# No environment variable or command-line flag can inject a registry, coercion, mount or proof.
from contextvars import ContextVar
_CURRENT_STARTUP = ContextVar("gf3_narrow_managed_startup",default=None)
STARTUP_ROOT = Path("/etc/gfctl-v2-managed-hooks/startup")
STARTUP_TARGETS = ("enrolled-generation","enrolled-volume")


def startup_proof(stage="before"):
    read=_CURRENT_STARTUP.get()
    return None if read is None else read(stage)


@contextmanager
def startup_scope(module, controller, args, held_fd, environ):
    req=environ.get(module.REQ_ENV)
    if req is None or args.action not in {"preflight","deploy","maintenance-deploy"}:
        yield; return
    state=controller.load()
    if state["owner"]!="v2":
        yield; return
    row=state["requests"].get(req)
    require(row and row["action"]=="deploy" and row["target"]==args.sha and state["active"]==req,
            "no managed release subject for startup")
    pfd=int(environ[module.FD_ENV])
    source=git("rev-parse","HEAD").strip()
    first=None
    def read(stage):
        nonlocal first
        db=maintenance_database("gf3-data")
        require(git("rev-parse","HEAD").strip() in ((source,args.sha) if stage in {"after","fenced-after"} else (source,)),
                "checkout drifted from the admitted managed release")
        observed=module.read_startup_site(controller,req,args.sha,db,"gf3-data",fds=(pfd,held_fd),before=source,stage=stage)
        require(observed["source_root"]==str(STARTUP_ROOT)
                and git("rev-parse","--verify",args.sha+"^{tree}").strip()==observed["release_tree"],
                "qualified target Git tree or local startup source changed")
        if first is None: first=observed["site_sha256"]
        require(first==observed["site_sha256"],"managed startup grant changed within release")
        return observed
    token=_CURRENT_STARTUP.set(read)
    try:
        # Fail before fetching/building/stopping or preparing the physical release.
        read("before")
        yield
    finally:
        _CURRENT_STARTUP.reset(token)


def startup_binds():
    return [{"type":"bind","source":str(STARTUP_ROOT/name),"target":"/run/gfctl/"+name,
             "read_only":True,"bind":{"create_host_path":False}} for name in STARTUP_TARGETS]


def project_startup(config,p):
    app=config["services"]["gf3-app"]; rows=app["volumes"]; env=app["environment"]
    require(type(rows) is list and len(rows)==1 and rows[0].get("type")=="volume" and rows[0].get("target")=="/data"
            and not rows[0].get("read_only") and set(mounts(app))=={"/data"}
            and all(k not in env for k in ("DatabaseStartup__ExpectedSchemaSha256","DatabaseStartup__BeforeSchemaSha256","DatabaseStartup__BeforeHistorySha256"))
            and env.get("DatabaseStartup__Generation") in (None,"v1")
            and env.get("DatabaseStartup__RequireExistingDatabase")=="true" and env.get("DatabaseStartup__BackupBeforeMigrate")=="true"
            and env.get("ConnectionStrings__Default")=="Data Source=/data/SQLite.db"
            and env.get("GF3_CONNECTION_STRING") in (None,"","Data Source=/data/SQLite.db"),
            "managed profile requires unmodified stock one-volume inputs")
    app["volumes"]=[*rows,*startup_binds()]
    env.update(DatabaseStartup__Generation="v2", DatabaseStartup__ExpectedSchemaSha256=p["schema"],
               DatabaseStartup__BeforeSchemaSha256=p["before_schema"], DatabaseStartup__BeforeHistorySha256=p["before_history"])


def check_startup_mounts(app,p):
    rows=app.get("volumes",[]); target=mounts(app)
    require(len(target)==len(rows),"duplicate backend mount")
    if p is None:
        require(set(target)=={"/data"} and app["environment"].get("DatabaseStartup__Generation") in (None,"v1"),
                "unexpected backend mounts or unqualified managed startup")
    else:
        expected=startup_binds()
        require(set(target)=={"/data",*(x["target"] for x in expected)} and all(target[x["target"]]==x for x in expected)
                and app["environment"].get("DatabaseStartup__Generation")=="v2"
                and app["environment"].get("DatabaseStartup__ExpectedSchemaSha256")==p["schema"]
                and app["environment"].get("DatabaseStartup__BeforeSchemaSha256")==p["before_schema"]
                and app["environment"].get("DatabaseStartup__BeforeHistorySha256")==p["before_history"],
                "only exact readonly noncreating registered binds with verified schema are allowed")


def verify_profile_image(p):
    rows=docker_json("image","inspect",p["release_image_id"])
    require(type(rows) is list and len(rows)==1,"qualified local image missing")
    item=rows[0]; layers=item["RootFS"]["Layers"]
    require(item["Id"]==p["release_image_id"] and p["target"]==item["Config"]["Labels"].get("org.opencontainers.image.revision")
            and (item["Os"],item["Architecture"])==("linux","amd64") and item["RootFS"]["Type"]=="layers" and
            type(layers) is list and 0<len(layers)<=128 and all(type(x) is str and re.fullmatch(r"sha256:[0-9a-f]{64}",x) for x in layers)
            and hashlib.sha256(json.dumps(layers,separators=(",",":")).encode("ascii")).hexdigest()==p["rootfs_sha256"],
            "local image revision, identity, architecture or layer chain differs from qualification")
    desc=item.get("Descriptor")
    if desc is None:
        require(p["id_semantics"]=="config-id-match" and p["release_image_id"]==p["config_digest"] and
                any(type(v) is str and re.fullmatch(r"[a-z0-9][a-z0-9._:/-]{0,255}@"+p["platform_digest"],v)
                    for v in (item.get("RepoDigests") or ())),"tag-only image or wrong platform")
    else:
        require(p["id_semantics"]=="descriptor-platform-id" and type(desc) is dict and desc.get("digest")==p["platform_digest"]==p["release_image_id"]
                and desc.get("mediaType")=="application/vnd.oci.image.manifest.v1+json",
                "wrong qualified local platform descriptor")


def verify_startup_bundle(bundle,stage,*,unchanged=False):
    p=startup_proof(stage)
    if p is None: return None
    verify_profile_image(p)
    cfg=protected_json(bundle/"compose.json")
    app=cfg["services"]["gf3-app"]
    check_startup_mounts(app,p)
    require(app["image"]==p["release_image_id"] and
            (not unchanged or (p["schema"]==p["before_schema"] and p["expected_history"]==p["before_history"])),
            "staged profile differs from the verified image or requires an unauthorized migration")
    return p


def checked_data_mount(item,p):
    all_mounts=item["Mounts"]
    if p is None:
        require(len(all_mounts)==1,"unexpected legacy container mounts")
        return all_mounts[0]
    target={r["Destination"]:r for r in all_mounts}
    require(len(all_mounts)==len(target)==3 and set(target)=={"/data",*("/run/gfctl/"+k for k in STARTUP_TARGETS)}
            and all(x["Type"]=="bind" and x["RW"] is False and x["Source"]==str(STARTUP_ROOT/k)
                    for k in STARTUP_TARGETS for x in (target["/run/gfctl/"+k],))
            and item.get("Image")==p["release_image_id"],"Docker startup mount or qualified image changed")
    return target["/data"]


def validate(config, cidr, volume, domain=DOMAIN, *, managed=None):
    app, nginx = (config["services"][name] for name in ("gf3-app", "nginx"))
    require(set(config["services"]) == {"gf3-app", "nginx"}, "Unexpected candidate services")
    require(all(set(service["networks"]) == {"gf3-internal"} for service in (app, nginx)),
            "Candidate uses a different network")
    check_startup_mounts(app,managed)
    env = app["environment"]
    require(env.get("GF3_TRUSTED_PROXY_CIDR") == cidr, "Effective trusted CIDR differs from the Docker subnet")
    network = ipaddress.ip_network(cidr)
    require(network.version == 4 and 16 <= network.prefixlen <= 30 and any(
        network.subnet_of(ipaddress.ip_network(private))
        for private in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")), "Invalid private proxy subnet")
    require(env.get("AllowedHosts") == f"{domain};localhost;127.0.0.1" and
            nginx["environment"].get("GF3_SERVER_NAME") == domain, "Incorrect effective hostname")
    require(env.get("ASPNETCORE_ENVIRONMENT") == env.get("DOTNET_ENVIRONMENT") == "Production"
            and not env.get("ASPNETCORE_FORWARDEDHEADERS_ENABLED") and not env.get("FORWARDEDHEADERS_ENABLED"),
            "Backend production environment or forwarded-header settings are unsafe")
    require(env.get("DatabaseStartup__RequireExistingDatabase") == "true"
            and env.get("DatabaseStartup__BackupBeforeMigrate") == "true", "SQLite startup protection is disabled")
    require(not app.get("ports"), "Backend must not publish a port")
    require({(row["target"], str(row["published"])) for row in nginx["ports"]} == {(80, "80"), (443, "443")},
            "Unexpected Nginx port mappings")
    require(config["volumes"][mounts(app)["/data"]["source"]]["name"] == volume, "Candidate changes the data volume")
    bound = mounts(nginx)
    for target in (CERT, KEY, WEB, GEO, LOG, TEMPLATE):
        require(bound[target]["type"] == "bind", f"Expected bind mount: {target}")
    for target in (CERT, KEY, WEB, GEO, TEMPLATE):
        require(bound[target].get("read_only"), f"Expected read-only mount: {target}")
    for target in (CERT, KEY):
        require(Path(bound[target]["source"]).is_file(), f"Missing TLS source: {target}")
    cert, key = (bound[target]["source"] for target in (CERT, KEY))
    require(command("openssl", "x509", "-in", cert, "-noout", "-pubkey") ==
            command("openssl", "pkey", "-in", key, "-pubout"), "TLS certificate and key differ")
    command("openssl", "x509", "-in", cert, "-checkend", "86400", "-noout")
    require("does match" in command("openssl", "x509", "-in", cert, "-noout", "-checkhost", domain),
            "Certificate hostname does not match")
    require(Path(bound[WEB]["source"], ".well-known/acme-challenge").is_dir(), "ACME challenge directory missing")
    if domain == "app-gf.com":
        for path in (cert, key):
            require(Path(path).resolve().is_relative_to(Path("/etc/letsencrypt/archive")),
                    "TLS files must resolve to the active Certbot archive")
        require(Path(cert) == Path("/etc/letsencrypt/live") / domain / "fullchain.pem"
                and Path(key) == Path("/etc/letsencrypt/live") / domain / "privkey.pem",
                "Effective mounts must follow the app-gf.com Certbot lineage")
    return bound


def freeze(config, volume):
    config["networks"] = {"gf3-internal": {"name": NETWORK, "external": True}}
    config["volumes"] = {"gf3-data": {"name": volume, "external": True}}
    for service in config["services"].values():
        service.pop("build", None)
        service.pop("env_file", None)


def local_image(image, tag):
    command("docker", "image", "tag", image, tag)
    return tag


def current_config():
    """Capture existing Compose plus the actual images, environment and mount sources."""
    active = STATE / "active/compose.json"
    config = docker_json(*compose_args(), "-f", str(active), "config", "--format", "json") if active.exists() else render(ROOT)
    require(set(config["services"]) == {"gf3-app", "nginx"}, "Review extra Compose services before recovery")
    for name, service in config["services"].items():
        live = container(name)
        if not active.exists():
            files = live["Config"]["Labels"].get("com.docker.compose.project.config_files", "").split(",")
            expected_files = [str(ROOT / "deploy" / file)
                              for file in ("docker-compose.yml", "docker-compose.https.yml")]
            require([Path(file).as_posix() for file in files] == [Path(file).as_posix() for file in expected_files],
                    "Review additional live Compose files before automating rollback")
        for row in live["Mounts"]:
            if row["Type"] not in ("bind", "volume"):
                raise ReleaseError("Review unsupported live mount before automating rollback")
            target = row["Destination"]
            known = mounts(service).get(target)
            if row["Type"] == "volume":
                require(known and target == "/data", f"Review live volume: {target}")
            else:
                replacement = {"type": "bind", "source": row["Source"], "target": target,
                               "read_only": not row["RW"], "bind": {"create_host_path": False}}
                if known:
                    known.update(replacement)
                else:
                    service.setdefault("volumes", []).append(replacement)
        live_targets = {row["Destination"] for row in live["Mounts"]}
        service["volumes"] = [row for row in service.get("volumes", []) if row["target"] in live_targets]
        expected = {(row["target"], str(row["published"]), row.get("host_ip") or "0.0.0.0", row.get("protocol", "tcp"))
                    for row in service.get("ports", [])}
        published = {(int(target.split("/")[0]), item["HostPort"], item["HostIp"] or "0.0.0.0", target.split("/")[1])
                     for target, items in (live["HostConfig"]["PortBindings"] or {}).items() for item in items}
        require(expected == published, f"Live port bindings differ from the recovery model for {name}")
        require(set(live["NetworkSettings"]["Networks"]) == {NETWORK}, f"Extra live networks for {name}")
        service["environment"] = dict(value.split("=", 1) for value in live["Config"]["Env"])
        if name == "gf3-app":
            require(not live["HostConfig"]["Privileged"], "Review privileged backend before automating recovery")
            service["entrypoint"] = live["Config"]["Entrypoint"]
            service["command"] = live["Config"]["Cmd"]
            if live["Config"]["User"]:
                service["user"] = live["Config"]["User"]
        live_logging = live["HostConfig"]["LogConfig"]
        service["logging"] = {"driver": live_logging["Type"]}
        if live_logging["Config"]:
            service["logging"]["options"] = live_logging["Config"]
    return config


def saved_geo(bundle):
    directory = bundle / "geo"
    directory.mkdir()
    for source in (RUNTIME / "nginx").glob("*.geo"):
        safe_path(source)
        shutil.copyfile(source, directory / source.name)
    state = RUNTIME / "state/state.json"
    if state.is_file():
        safe_path(state, private=True)
        shutil.copyfile(state, bundle / "guard-state.json")


def restore_geo(bundle):
    directory = bundle / "geo"
    for target in (RUNTIME / "nginx").glob("*.geo"):
        if not (directory / target.name).exists():
            target.unlink()
    for source in directory.glob("*.geo"):
        target = RUNTIME / "nginx" / source.name
        write(target, source.read_bytes())
        target.chmod(0o644)
    state = RUNTIME / "state/state.json"
    saved_state = bundle / "guard-state.json"
    if saved_state.is_file():
        write(state, saved_state.read_bytes())
    else:
        state.unlink(missing_ok=True)


def snapshot(bundle, volume):
    config = current_config()
    freeze(config, volume)
    for name in config["services"]:
        config["services"][name]["image"] = local_image(container(name)["Image"], f"gf3-{name}:{bundle.name}")
    nginx = config["services"]["nginx"]
    live_mounts = mounts(nginx)
    for target, filename in ((CERT, "fullchain.pem"), (KEY, "privkey.pem")):
        if target in live_mounts:
            expected = Path("/etc/letsencrypt/live") / DOMAIN / filename
            if DOMAIN == "app-gf.com":
                require(Path(live_mounts[target]["source"]).resolve() == expected.resolve(),
                        f"Saved TLS mount does not use the active lineage: {target}")
                # Docker may report the resolved inode of a file bind. Rebind through the renewing lineage.
                live_mounts[target]["source"] = str(expected)
    source = bundle / "nginx-config"
    source.mkdir()
    require(all(row["target"] != CONFIG for row in nginx["volumes"]),
            "Review whole-directory Nginx config mounts before automating recovery")
    archive = subprocess.run(["docker", "exec", f"{PROJECT}-nginx-1", "tar", "-C", CONFIG,
                              "--exclude=certs", "--exclude=gf3-security", "--exclude=templates", "--exclude=modules",
                              "-cf", "-", "."], env=ENV, capture_output=True, timeout=30)
    require(archive.returncode == 0, "Could not capture the running Nginx configuration")
    with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as config_archive:
        for member in config_archive:
            destination = (source / member.name).resolve()
            require(destination.is_relative_to(source), "Unsafe path in Nginx configuration snapshot")
            if member.isdir():
                destination.mkdir(parents=True, exist_ok=True)
            else:
                require(member.isfile(), "Unsupported link or special file in the Nginx configuration")
                destination.parent.mkdir(parents=True, exist_ok=True)
                with config_archive.extractfile(member) as contents:
                    write(destination, contents.read())
    # Mount the rendered config and bypass entrypoint template rendering during recovery.
    saved_targets = {f"{CONFIG}/{path.name}" for path in source.iterdir()}
    nginx["volumes"] = [row for row in nginx["volumes"] if row["target"] != CONFIG
                        and not row["target"].startswith(("/etc/nginx/conf.d", "/etc/nginx/templates"))
                        and row["target"] not in saved_targets]
    for path in sorted(source.iterdir()):
        if f"{CONFIG}/{path.name}" not in saved_targets:
            continue
        nginx["volumes"].append({"type": "bind", "source": str(path), "target": f"{CONFIG}/{path.name}",
                                 "read_only": True, "bind": {"create_host_path": False}})
    nginx["entrypoint"] = ["nginx", "-g", "daemon off;"]
    nginx["command"] = []
    shutil.copyfile(ROOT / "deploy/.env", bundle / "deploy.env")
    saved_geo(bundle)
    save_compose(bundle, config)
    if (STATE / "active/guard-enabled").is_file():
        (bundle / "guard-enabled").touch()


def nginx_test(bundle):
    output = compose(bundle, "run", "--rm", "--no-deps", "--pull", "never", "-T",
                     "--entrypoint", "/bin/sh", "nginx", "-ec",
                     'if [ -r /etc/nginx/templates/default.conf.template ] && [ "$1" = candidate ]; then '
                     '/docker-entrypoint.sh nginx -t; else nginx -t; fi',
                     "sh", "candidate" if bundle.name.startswith("release-") else "recovery")
    print("Nginx configuration verified")
    return output


def backup(bundle, volume, db_path=None, maintenance_helpers=None):
    db = db_path or Path(docker_json("volume", "inspect", volume)[0]["Mountpoint"]) / "SQLite.db"
    require(db.is_file(), "SQLite database missing in the existing volume")
    if maintenance_helpers is None:
        helper_path = Path(__file__).absolute().with_name("gf3_maintenance.py")
        module = ModuleType("gf3_maintenance")
        exec(compile(helper_path.read_bytes(), str(helper_path), "exec"), module.__dict__)
        maintenance_helpers = module
    staging = Path(tempfile.mkdtemp(prefix=".backup-", dir=bundle))
    try:
        destination = staging / "SQLite.db"
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=10)) as source:
            with closing(sqlite3.connect(destination)) as copy:
                deadline = time.monotonic() + 120

                def progress(*_):
                    require(time.monotonic() < deadline, "SQLite backup timed out")

                source.backup(copy, pages=256, progress=progress)
                require(copy.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
                        and copy.execute("PRAGMA foreign_key_check").fetchall() == [], "SQLite backup failed integrity check")
        destination.chmod(0o600)
        media = maintenance_helpers.copy_media_snapshot(destination, db.parent / "communication-gifs",
                                                        staging / "communication-gifs", full=False)
        manifest = maintenance_helpers._write_backup_manifest(staging, destination, media, "referenced")
        maintenance_helpers.verify_backup_bundle(staging, manifest)
        require(not (bundle / "SQLite.db").exists() and not (bundle / "communication-gifs").exists()
                and not (bundle / "backup-manifest.json").exists(), "Ordinary backup destination is not empty")
        os.replace(destination, bundle / "SQLite.db")
        os.replace(staging / "communication-gifs", bundle / "communication-gifs")
        os.replace(staging / "backup-manifest.json", bundle / "backup-manifest.json")
        if os.name != "nt":
            descriptor = os.open(bundle, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        maintenance_helpers.verify_backup_bundle(bundle)
        print("SQLite and communication media online backup verified")
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def backend(bundle):
    compose(bundle, "up", "-d", "--no-deps", "--no-build", "--pull", "never",
            "--wait", "--wait-timeout", "100", "gf3-app", timeout=120)
    result = compose(bundle, "exec", "-T", "gf3-app", "curl", "-fsS", "--max-time", "5",
                     "http://127.0.0.1:8080/api/health")
    require(json.loads(result).get("canConnect") is True, "Backend health failed")


def start_nginx(bundle):
    compose(bundle, "up", "-d", "--no-deps", "--no-build", "--pull", "never", "--force-recreate", "nginx")
    compose(bundle, "exec", "-T", "nginx", "nginx", "-t")


def curl(scheme, path, *args):
    return curl_at("127.0.0.1", scheme, path, *args)


def curl_at(address, scheme, path, *args):
    port = 443 if scheme == "https" else 80
    return command("curl", "--noproxy", "*", "-sS", "--max-time", "8", "--retry", "2", "--retry-connrefused",
                   "--resolve", f"{DOMAIN}:{port}:{address}", *args, f"{scheme}://{DOMAIN}{path}", timeout=35)


def verify_web(bundle, acme=True, address=None):
    def probe(scheme, path, *args):
        return curl(scheme, path, *args) if address is None else curl_at(address, scheme, path, *args)

    result = probe("https", "/api/health", "--fail")
    require(json.loads(result).get("canConnect") is True, "HTTPS health failed")
    config = docker_json(*compose_args(), "-f", str(bundle / "compose.json"), "config", "--format", "json")
    bound = mounts(config["services"]["nginx"])
    cert = bound.get(CERT)
    if cert:
        expected = command("openssl", "x509", "-in", cert["source"], "-noout", "-fingerprint", "-sha256")
        chain = command("openssl", "s_client", "-connect", f"{address or '127.0.0.1'}:443",
                        "-servername", DOMAIN, data="", timeout=15)
        served = command("openssl", "x509", "-noout", "-fingerprint", "-sha256", data=chain)
        require(served == expected, "Nginx serves a different TLS certificate")
    if acme:
        require(WEB in bound, "Active release has no ACME webroot mount")
        challenge = Path(bound[WEB]["source"], ".well-known/acme-challenge")
        with tempfile.NamedTemporaryFile(dir=challenge, prefix="gf3-check-", delete=False) as fixture:
            path = Path(fixture.name)
            fixture.write(b"gf3-acme-proof")
        try:
            path.chmod(0o644)
            result = probe("http", "/.well-known/acme-challenge/" + path.name, "--fail", "-w", "\n%{http_code}")
            require(result == "gf3-acme-proof\n200", "HTTP-01 response was not the exact challenge")
        finally:
            path.unlink(missing_ok=True)
    print("HTTPS and ACME verified" if acme else "HTTPS verified")


def activate(bundle):
    link = STATE / ".active-next"
    link.unlink(missing_ok=True)
    link.symlink_to(bundle, target_is_directory=True)
    os.replace(link, STATE / "active")


def active_bundle():
    bundle = (STATE / "active").resolve(strict=True)
    safe_path(bundle, private=True)
    require(bundle.parent == STATE, "Unexpected active release path")
    return bundle


def migration_fingerprint(root, revision):
    return hashlib.sha256(git("ls-tree", "-r", revision, "--", "DataAccessLayer/Migrations",
                              "GF3.WebApi/Infrastructure/DatabaseMigrationStartup.cs", root=root).encode()).hexdigest()


def stage(sha, before, cidr, volume, nginx_image):
    bundle = Path(tempfile.mkdtemp(prefix=f"release-{sha[:12]}-", dir=STATE))
    work = bundle / "source"
    git("worktree", "add", "--detach", str(work), sha)
    try:
        require(migration_fingerprint(ROOT, before) == migration_fingerprint(work, sha),
                "Release changes SQLite migrations or startup migration code. Rehearse and approve that separately.")
        shutil.copyfile(ROOT / "deploy/.env", work / "deploy/.env")
        tag = f"gf3-app:{bundle.name}"
        return stage_bundle(bundle, work, cidr, volume, nginx_image, tag, build=True)
    finally:
        git("worktree", "remove", "--force", str(work))


def stage_bundle(bundle, work, cidr, volume, nginx_image, app_image, *, build=False):
    config = render(work)
    managed = startup_proof("before")
    if managed is not None:
        project_startup(config,managed); verify_profile_image(managed)
        require(not build or (managed["before_schema"]==managed["schema"] and managed["before_history"]==managed["expected_history"]),
                "ordinary deploy may not change managed schema")
        require(build or app_image==managed["release_image_id"],"rehearsed maintenance image differs from approved startup")
        app_image=managed["release_image_id"]
    bound = validate(config,cidr,volume) if managed is None else validate(config,cidr,volume,managed=managed)
    template = bundle / "gf3.conf.template"
    shutil.copyfile(bound[TEMPLATE]["source"], template)
    template.chmod(0o644)
    bound[TEMPLATE]["source"] = str(template)
    bound[GEO]["source"] = str(RUNTIME / "nginx")
    bound[LOG]["source"] = str(RUNTIME / "logs")
    try:
        command("docker", "image", "inspect", nginx_image)
    except ReleaseError:
        command("docker", "pull", nginx_image, timeout=600)
    config["services"]["nginx"]["image"] = local_image(nginx_image, f"gf3-nginx:{bundle.name}")
    if build and managed is None:
        command("docker", "build", "-t", app_image, str(work), timeout=1800, capture=False)
    config["services"]["gf3-app"]["image"] = app_image
    freeze(config, volume)
    save_compose(bundle, config)
    shutil.copyfile(work / "deploy/.env", bundle / "deploy.env")
    (bundle / "guard-enabled").touch()
    nginx_test(bundle)
    return bundle


def recover(bundle, acme):
    restore_geo(bundle)
    nginx_test(bundle)
    backend(bundle)
    start_nginx(bundle)
    verify_web(bundle, acme)
    activate(bundle)


def guard_result(bundle, *args):
    result = command("/usr/bin/python3", str(Path(__file__).with_name("gf3_guard.py")), *args, timeout=380,
                     extra_env={"GF3_GUARD_ROOT": str(ROOT), "GF3_GUARD_RUNTIME": str(RUNTIME),
                                "GF3_GUARD_ACTIVE_COMPOSE": str(bundle / "compose.json")})
    try:
        result = json.loads(result)
    except ValueError:
        raise ReleaseError("Guard returned invalid JSON") from None
    require(isinstance(result, dict), "Guard returned an invalid result")
    return result


def run_initial_guard(bundle):
    require((bundle / "guard-enabled").is_file(), "Active release is missing the Guard marker")
    result = guard_result(bundle, "run", "--require-lock")
    run_id = result.get("last_run_id")
    require(result.get("outcome") == "completed" and isinstance(run_id, str)
            and re.fullmatch(r"[0-9a-f]{32}", run_id) and result.get("last_error") is None,
            "Guard did not report a completed initial run")
    return run_id


def approve_guard(bundle, run_id):
    result = guard_result(bundle, "status")
    require(result.get("last_run_id") == run_id and "last_error" in result and result["last_error"] is None,
            "Persisted Guard status does not confirm this activation run")


def timer_state():
    result = command("systemctl", "show", "gf3-guard.timer", "--property=ActiveState,UnitFileState")
    values = dict(line.split("=", 1) for line in result.splitlines() if "=" in line)
    require(values.get("UnitFileState") in ("enabled", "disabled")
            and values.get("ActiveState") in ("active", "inactive"),
            "Guard timer must be enabled or disabled and active or inactive; inspect its unit state")
    return values["UnitFileState"] == "enabled", values["ActiveState"] == "active"


def restore_timer(previous):
    enabled, active = previous
    if not active:
        command("systemctl", "stop", "gf3-guard.timer")
    command("systemctl", "enable" if enabled else "disable", "gf3-guard.timer")
    if active:
        command("systemctl", "start", "gf3-guard.timer")
    require(timer_state() == previous, "Guard timer state was not restored")


def verify_guard_quiet():
    state = command("systemctl", "show", "gf3-guard.service", "--property=ActiveState", "--value").strip()
    require(state in ("inactive", "failed"), "Guard service did not drain")


def check_git_target(sha):
    require(git("branch", "--show-current").strip() == "PROD2", "Expected PROD2 checkout")
    require(not git_status("--porcelain", "--untracked-files=all"), "Production checkout is dirty")
    git("merge-base", "--is-ancestor", "HEAD", sha)


def check_git_write_ready():
    index_lock = Path(git("rev-parse", "--path-format=absolute", "--git-path", "index.lock").strip())
    require(not os.path.lexists(index_lock), "Git index lock exists; identify its owner before retrying")


def git_activation_state():
    index = Path(git("rev-parse", "--path-format=absolute", "--git-path", "index").rstrip("\n"))
    metadata = index.stat()
    entries = []
    untracked = 0
    for entry in git_status("--porcelain=v2", "-z", "--no-renames", "--untracked-files=all").split("\0"):
        if entry.startswith("1 "):
            _, xy, submodule, head, staged, worktree, _, _, path = entry.split(" ", 8)
            entries.append({"path": path, "staged": xy[0], "unstaged": xy[1], "submodule": submodule,
                            "modes": {"head": head, "index": staged, "worktree": worktree}})
        elif entry.startswith("u "):
            fields = entry.split(" ", 10)
            entries.append({"path": fields[-1], "conflict": fields[1], "stage_modes": fields[3:7]})
        elif entry.startswith("? "):
            untracked += 1
        elif entry:
            raise ReleaseError("Unexpected Git status record")
    flagged = [{"flag": entry[0], "path": entry[2:]} for entry in git("ls-files", "-v", "-z").split("\0")
               if entry and (entry[0] == "S" or entry[0].islower())]
    return {"head": git("rev-parse", "HEAD").strip(), "branch": git("branch", "--show-current").strip(),
            "tracked": entries, "untracked_count": untracked,
            "index": {"size": metadata.st_size, "mtime_ns": metadata.st_mtime_ns, "inode": metadata.st_ino,
                      "lock_present": os.path.lexists(index.with_name(index.name + ".lock")), "flagged_paths": flagged}}


def finalize_git(candidate, sha):
    path = candidate / "git-activation.json"
    audit = {"at_utc": datetime.now(timezone.utc).isoformat(), "target": sha, "result": "pending"}
    reported_paths = {}
    try:
        before = git_activation_state()
        audit["before"] = before
        diff = ("-c", "core.quotePath=false", "diff", "--no-renames", "--name-only")
        revisions = (before["head"], sha, "--")
        incoming = git(*diff, "-z", *revisions).split("\0")[:-1]
        quoted = git(*diff, *revisions).split("\n")[:-1]
        reported_paths = dict(zip(quoted, incoming, strict=True))
        audit["incoming_paths"] = incoming
        store(path, audit)
        require(before["branch"] == "PROD2", "Expected PROD2 checkout")
        require(not before["index"]["flagged_paths"], "Checkout uses assume-unchanged or skip-worktree flags")
        require(not before["tracked"] and not before["untracked_count"],
                "Production checkout is dirty; inspect the protected Git activation audit")
        git("merge-base", "--is-ancestor", before["head"], sha)
        # Keep Git's overwrite checks, including for ignored host-local files.
        git("-c", "core.quotePath=false", "merge", "--ff-only", "--no-autostash", "--no-overwrite-ignore", sha)
    except (Exception, KeyboardInterrupt) as failure:
        audit["result"] = "failed"
        if isinstance(failure, GitMergeError):
            audit["failure"] = {"exit_code": failure.code, "reason": failure.reason,
                                "reported_paths": sorted({reported_paths[path] for path in failure.reported_paths
                                                          if path in reported_paths})}
        elif isinstance(failure, ReleaseError):
            audit["failure"] = {"reason": str(failure)}
        else:
            audit["failure"] = {"type": type(failure).__name__}
        try:
            audit["after_failure"] = git_activation_state()
        except (OSError, ReleaseError, ValueError, subprocess.TimeoutExpired):
            audit["after_failure"] = {"unavailable": True}
        try:
            store(path, audit)
        except OSError:
            print("Unable to save the Git activation failure audit; check release directory permissions and space",
                  file=sys.stderr)
        else:
            print(f"Git activation audit: {path}", file=sys.stderr)
        raise
    audit["result"] = "merged"
    try:
        store(path, audit)
    except OSError:
        # Git has already advanced. An audit write error cannot undo that commit point.
        print("Git fast-forward succeeded; the audit could not be finalized", file=sys.stderr)


@contextmanager
def activation_stage(name):
    print(f"[{name}]")
    try:
        yield
    except (Exception, KeyboardInterrupt) as error:
        if isinstance(error, ReleaseError):
            detail = str(error)
        elif isinstance(error, subprocess.TimeoutExpired):
            detail = "command timed out; inspect the corresponding unit or service"
        else:
            detail = f"{type(error).__name__}; inspect local service and Git state"
        raise ReleaseError(f"{name}: {detail}") from None


def finish_activation(candidate, baseline, sha):
    with activation_stage("guard-initial-run"):
        run_id = run_initial_guard(candidate)
    with activation_stage("guard-activation-lock"), lock(RUNTIME / "state/guard.lock"):
        with activation_stage("guard-status"):
            approve_guard(candidate, run_id)
        with activation_stage("post-guard-health"):
            verify_web(candidate)
            require(topology() == baseline, "Network or database changed after Guard activation")
    with activation_stage("guard-timer-enable"):
        command("systemctl", "enable", "gf3-guard.timer")
    with activation_stage("guard-timer-start"):
        command("systemctl", "start", "gf3-guard.timer")
        require(timer_state() == (True, True), "Guard timer is not enabled and active")
    with activation_stage("git-fast-forward"):
        finalize_git(candidate, sha)


def deploy_and_activate(sha, nginx_image):
    with activation_stage("approved-tooling"):
        require(SHA.fullmatch(sha), "Full approved SHA required")
        git("fetch", "origin", "refs/heads/PROD2:refs/remotes/origin/PROD2")
        require(git("rev-parse", "refs/remotes/origin/PROD2").strip() == sha,
                "Approved SHA is not the current PROD2 tip")
        verify_tooling(sha)
    with activation_stage("guard-timer-state"):
        previous_timer = timer_state()
    candidate = None
    previous_active = None
    try:
        with activation_stage("guard-timer-pause"):
            command("systemctl", "stop", "gf3-guard.timer")
        with lock(RUNTIME / "state/guard.lock"):
            # Drain an in-flight Guard before stopping any queued oneshot.
            with activation_stage("guard-service-drain"):
                command("systemctl", "stop", "gf3-guard.service")
                verify_guard_quiet()
            if (STATE / "active").exists():
                previous_active = active_bundle()
            with activation_stage("stage-and-cutover"):
                candidate, previous, baseline = deploy(sha, nginx_image)
        finish_activation(candidate, baseline, sha)
    except (Exception, KeyboardInterrupt) as failure:
        if candidate is not None:
            try:
                with activation_stage("activation-restore"):
                    command("systemctl", "stop", "gf3-guard.timer")
                    with lock(RUNTIME / "state/guard.lock"):
                        command("systemctl", "stop", "gf3-guard.service")
                        recover(previous, acme=True)
                        require(topology() == baseline, "Recovered network or data volume differs from baseline")
                        if previous_active is not None:
                            activate(previous_active)
            except ReleaseError as recovery:
                raise ReleaseError(f"{failure}; {recovery}. Retained bundle: {previous}") from None
        try:
            with activation_stage("guard-timer-restore"):
                restore_timer(previous_timer)
        except ReleaseError as recovery:
            raise ReleaseError(f"{failure}; {recovery}") from None
        if candidate is not None:
            raise ReleaseError(f"{failure}; prior release restored. Retained bundle: {previous}") from None
        raise
    print(f"Deployed PROD2 {sha}; guard active; recovery bundle {previous}")


def verify_ssh_and_certbot():
    command("fail2ban-client", "status", "sshd")
    command("systemctl", "is-active", "--quiet", "snap.certbot.renew.timer")


def cutover(candidate, previous, baseline, previous_active=None):
    verify_startup_bundle(candidate,"before",unchanged=True)
    try:
        backend(candidate)
        verify_backend_env(candidate)
        managed=verify_startup_bundle(candidate,"after",unchanged=True)
        if managed is not None: checked_data_mount(container("gf3-app"),managed)
        start_nginx(candidate)
        require(topology() == baseline, "Network ID, CIDR or database volume changed during deploy")
        verify_web(candidate)
        activate(candidate)
    except (Exception, KeyboardInterrupt) as failure:
        print(f"Cutover failed: {failure}. Restoring {previous.name}.", file=sys.stderr)
        try:
            recover(previous, acme=True)
            require(topology() == baseline, "Recovery network or volume differs from baseline")
            if previous_active is not None:
                activate(previous_active)
        except (Exception, KeyboardInterrupt) as rollback:
            raise ReleaseError(f"Automatic recovery failed. Retained bundle: {previous}") from rollback
        raise ReleaseError("Cutover failed; prior release restored") from failure


def verify_backend_env(bundle):
    candidate = docker_json(*compose_args(), "-f", str(bundle / "compose.json"), "config", "--format", "json")
    expected = candidate["services"]["gf3-app"]["environment"]
    live = dict(value.split("=", 1) for value in container("gf3-app")["Config"]["Env"])
    keys = ("GF3_TRUSTED_PROXY_CIDR", "AllowedHosts", "ASPNETCORE_ENVIRONMENT", "DOTNET_ENVIRONMENT")
    require(all(live.get(key) == expected.get(key) for key in keys)
            and not live.get("ASPNETCORE_FORWARDEDHEADERS_ENABLED")
            and not live.get("FORWARDEDHEADERS_ENABLED"), "Live proxy environment differs from the approved candidate")


def verify_tooling(sha):
    paths = (Path(__file__), Path(__file__).with_name("gf3_guard.py"), GUARD_TIMER_UNIT, GUARD_SERVICE_UNIT)
    if same_host_configured():
        paths += (SAME_HOST_PATH,)
    for path in paths:
        safe_path(path)
        require(git("hash-object", "--no-filters", str(path)).strip() ==
                git("rev-parse", f"{sha}:deploy/security/{path.name}").strip(),
                f"Installed {path.name} differs from the approved release")
    for unit in (GUARD_TIMER_UNIT, GUARD_SERVICE_UNIT):
        result = command("systemctl", "show", unit.name, "--property=NeedDaemonReload,FragmentPath,DropInPaths")
        values = dict(line.split("=", 1) for line in result.splitlines() if "=" in line)
        require(values.get("NeedDaemonReload") == "no" and values.get("FragmentPath") == str(unit)
                and values.get("DropInPaths") == "", f"Check {unit.name} and its drop-ins, then run daemon-reload")


def deploy(sha, nginx_image):
    require(IMAGE_DIGEST.fullmatch(nginx_image), "Approved Nginx digest required")
    check_git_target(sha)
    check_git_write_ready()
    safe_path(ROOT / "deploy/.env", private=True)
    before = git("rev-parse", "HEAD").strip()
    previous_active = active_bundle() if (STATE / "active").exists() else None
    if previous_active is not None and (previous_active / "release.json").is_file():
        before = json.loads((previous_active / "release.json").read_text())["sha"]
    git("merge-base", "--is-ancestor", before, sha)
    baseline = topology()
    verify_ipv6()
    verify_ssh_and_certbot()
    candidate = stage(sha, before, baseline[1], baseline[2], nginx_image)
    previous = Path(tempfile.mkdtemp(prefix="rollback-", dir=STATE))
    snapshot(previous, baseline[2])
    store(previous / "baseline.json", baseline)
    store(previous / "release.json", {"sha": before})
    nginx_test(previous)
    verify_web(previous)
    backup(previous, baseline[2])
    require(not git_status("--porcelain", "--untracked-files=all"), "Production checkout changed during staging")
    require(topology() == baseline, "Production network or volume changed during staging")
    store(candidate / "release.json", {"sha": sha, "previous": str(previous), "baseline": baseline})
    if previous_active is None:
        activate(previous)
    cutover(candidate, previous, baseline, previous_active)
    return candidate, previous, baseline


def renew():
    if os.environ.get("RENEWED_LINEAGE") != "/etc/letsencrypt/live/app-gf.com":
        return
    if not (STATE / "active").exists():
        return
    bundle = active_bundle()
    nginx_test(bundle)
    start_nginx(bundle)
    verify_web(bundle)


def preflight(source, sha, baseline):
    verify_ipv6()
    verify_ssh_and_certbot()
    safe_path(source)
    require(SHA.fullmatch(sha) and git("rev-parse", "refs/remotes/origin/PROD2").strip() == sha,
            "Expected the full approved PROD2 SHA")
    verified_checkout(source, sha)
    check_git_target(sha)
    check_git_write_ready()
    safe_path(source / "deploy/.env", private=True)
    verify_tooling(sha)
    config=render(source)
    managed=startup_proof("before")
    if managed is not None:
        project_startup(config,managed); verify_profile_image(managed)
    if managed is None: validate(config,baseline[1],baseline[2])
    else: validate(config,baseline[1],baseline[2],managed=managed)
    command("systemd-analyze", "verify", "/etc/systemd/system/gf3-guard.service",
            "/etc/systemd/system/gf3-guard.timer")
    print(f"Preflight OK: {baseline[1]}, volume {baseline[2]}")


def maintenance_tool(target, helper):
    """Load the installed rehearsal module only after verifying its reviewed Git blob."""
    verify_tooling(target)
    module_path = Path(__file__).absolute().with_name("gf3_maintenance.py")
    for path in (module_path, helper):
        safe_path(path)
        require(stat.S_ISREG(path.stat().st_mode)
                and git("hash-object", "--no-filters", str(path)).strip()
                == git("rev-parse", f"{target}:deploy/security/{path.name}").strip(),
                f"Installed {path.name} differs from the approved release")
    module = ModuleType("gf3_maintenance")
    exec(compile(module_path.read_bytes(), str(module_path), "exec"), module.__dict__)
    return module


def maintenance_database(volume):
    metadata, = docker_json("volume", "inspect", volume)
    mount = Path(metadata["Mountpoint"])
    require(metadata["Name"] == volume and metadata["Driver"] == "local" and not metadata.get("Options")
            and mount.is_absolute() and mount.name == "_data" and mount.parent.name == volume,
            "Maintenance requires the existing local Docker data volume")
    safe_path(mount.parent)
    info = mount.lstat()
    require(stat.S_ISDIR(info.st_mode) and not info.st_mode & 0o022,
            "Unexpected SQLite volume permissions")
    return mount / "SQLite.db"


def no_active_maintenance():
    require(not os.path.lexists(STATE / "maintenance-active.json"),
            "An unfinished database maintenance transaction blocks deployment, renewal and code rollback. "
            "Inspect the protected maintenance journal.")


def fence_rules(baseline):
    bridge, = docker_json("network", "inspect", NETWORK)
    require(bridge["Id"] == baseline[0] and bridge["Driver"] == "bridge" and
            re.fullmatch(r"[0-9a-f]{64}", bridge["Id"]), "Unexpected production bridge")
    name = bridge.get("Options", {}).get("com.docker.network.bridge.name", "br-" + bridge["Id"][:12])
    require(re.fullmatch(r"[a-zA-Z0-9_.-]{1,15}", name) and Path("/sys/class/net", name, "bridge").is_dir(),
            "Cannot identify the kernel interface for the production bridge")
    return (
        "create table inet gf3_maintenance\n"
        "add chain inet gf3_maintenance input { type filter hook input priority -190; policy accept; }\n"
        "add chain inet gf3_maintenance forward { type filter hook forward priority -190; policy accept; }\n"
        'add rule inet gf3_maintenance input iifname != "lo" tcp dport { 80, 443 } drop\n'
        f'add rule inet gf3_maintenance forward iifname != "{name}" oifname "{name}" drop\n'
    )


def read_fence():
    # Listing an absent or unreadable table fails; leave the journal in place.
    return command("nft", "-nn", "list", "table", "inet", "gf3_maintenance")


def install_fence(baseline):
    command("nft", "-f", "-", data=fence_rules(baseline))
    return hashlib.sha256(read_fence().encode()).hexdigest()


def verify_fence(digest):
    require(hashlib.sha256(read_fence().encode()).hexdigest() == digest, "The kernel ingress fence changed")


def docker_data_users(database, volume, permitted):
    ids = command("docker", "ps", "-aq", "--no-trunc").splitlines()
    for start in range(0, len(ids), 64):
        for item in docker_json("container", "inspect", *ids[start:start + 64]):
            if item["Id"] in permitted:
                continue
            host = item["HostConfig"]
            require(not item["State"]["Running"] or not host["Privileged"],
                    "An unmanaged privileged container can access the data volume")
            for mount in item["Mounts"]:
                source = Path(mount["Source"]).resolve()
                require(mount.get("Name") != volume and not source.is_relative_to(database.parent)
                        and not database.parent.is_relative_to(source)
                        and source != Path("/var/run/docker.sock").resolve(),
                        "An unmanaged container can access the data volume")


def host_database_users(database, sqlite_files):
    identities = set()
    for path in sqlite_files(database):
        try:
            item = path.lstat()
        except FileNotFoundError:
            continue
        require(stat.S_ISREG(item.st_mode) and item.st_nlink == 1, "Unexpected SQLite sidecar type")
        identities.add((os.major(item.st_dev), os.minor(item.st_dev), item.st_ino))
    for name in Path("/proc").iterdir():
        if not name.name.isdecimal():
            continue
        try:
            for descriptor in (name / "fd").iterdir():
                try:
                    item = descriptor.stat()
                except FileNotFoundError:
                    continue
                require((os.major(item.st_dev), os.minor(item.st_dev), item.st_ino) not in identities,
                        f"SQLite is still in use by host PID {name.name}")
            for line in (name / "maps").read_text(errors="replace").splitlines():
                _, _, _, device, inode, *_ = line.split(maxsplit=5)
                if inode != "0":
                    major, minor = (int(part, 16) for part in device.split(":"))
                    require((major, minor, int(inode)) not in identities,
                            f"SQLite is still mapped by host PID {name.name}")
        except (FileNotFoundError, ProcessLookupError):
            continue


def stop_maintenance_stack(bundle):
    command("systemctl", "stop", "gf3-guard.timer")
    command("systemctl", "stop", "gf3-guard.service")
    verify_guard_quiet()
    # Explicitly disable restart policies before stopping. A daemon or host reboot cannot
    # restart a stopped service during the transaction, even if the kernel fence is lost.
    for name in ("nginx", "gf3-app"):
        instance = container(name)
        command("docker", "update", "--restart=no", instance["Id"])
        compose(bundle, "stop", "--timeout", "30", name, timeout=50)
        stopped = container(name)
        require(stopped["Id"] == instance["Id"] and not stopped["State"]["Running"]
                and not stopped["State"]["Restarting"] and stopped["HostConfig"]["RestartPolicy"]["Name"] == "no",
                f"{name} did not stop or still has a restart policy")


def maintenance_compose(bundle, mode):
    config = deepcopy(docker_json(*compose_args(), "-f", str(bundle / "compose.json"), "config", "--format", "json"))
    app, nginx = (config["services"][name] for name in ("gf3-app", "nginx"))
    require(app.get("entrypoint") in (None, ["dotnet", "WebApi.dll"]) and not app.get("command"),
            "Unexpected application entrypoint in maintenance")
    require(not app.get("depends_on"), "The maintenance backend must not start dependent services")
    path = bundle / mode
    path.mkdir(mode=0o700)
    for service in (app, nginx):
        service["restart"] = "no"
    if mode != "closed-public":
        nginx.pop("ports", None)
        app["command"] = ["--gf3-maintenance-" + mode]
    if mode == "migrate":
        app.pop("networks")
        app["network_mode"] = "none"
        app["cap_drop"] = ["ALL"]
        app["security_opt"] = ["no-new-privileges:true"]
        app["read_only"] = True
        app["tmpfs"] = ["/tmp:rw,noexec,nosuid,nodev"]
        app["logging"] = {"driver": "none"}
    elif mode == "health":
        mounts(app)["/data"]["read_only"] = True
    save_compose(path, config)
    return path


def migrate_fenced(bundle, database, baseline, assert_quiet, assert_unchanged):
    verify_startup_bundle(bundle,"fenced-before")
    compose(bundle, "create", "--no-build", "--pull", "never", "--force-recreate", "gf3-app")
    item = container("gf3-app")
    data = checked_data_mount(item,startup_proof("fenced-before"))
    configuration = item["HostConfig"]
    require(data["Name"] == baseline[2] and Path(data["Source"]) == database.parent and data["RW"]
            and data["Destination"] == "/data" and configuration["NetworkMode"] == "none"
            and not configuration["PortBindings"] and configuration["RestartPolicy"]["Name"] == "no"
            and not configuration["Privileged"] and configuration["ReadonlyRootfs"]
            and configuration["CapDrop"] == ["ALL"]
            and item["Config"]["Cmd"] == ["--gf3-maintenance-migrate"],
            "Migration container is not isolated")
    assert_quiet()
    assert_unchanged()
    verify_startup_bundle(bundle,"fenced-before")
    command("docker", "start", item["Id"])
    try:
        require(command("docker", "wait", item["Id"], timeout=900).strip() == "0", "EF migration startup failed")
    finally:
        if container("gf3-app")["State"]["Running"]:
            command("docker", "stop", "--time", "15", item["Id"], timeout=25)
    assert_quiet()


def private_health(bundle, baseline):
    verify_startup_bundle(bundle,"fenced-after")
    compose(bundle, "create", "--no-build", "--pull", "never", "--force-recreate", "gf3-app", "nginx")
    app = container("gf3-app")
    nginx = container("nginx")
    data = checked_data_mount(app,startup_proof("fenced-after"))
    require(not data["RW"] and data["Name"] == baseline[2] and data["Destination"] == "/data"
            and app["Config"]["Cmd"] == ["--gf3-maintenance-health"]
            and not app["HostConfig"]["PortBindings"]
            and not nginx["HostConfig"]["PortBindings"]
            and all(instance["HostConfig"]["RestartPolicy"]["Name"] == "no" for instance in (app, nginx)),
            "Maintenance health stack is not read-only and private")
    backend(bundle)
    compose(bundle, "up", "-d", "--no-deps", "--no-build", "--pull", "never", "nginx")
    compose(bundle, "exec", "-T", "nginx", "nginx", "-t")
    require(topology() == baseline, "Maintenance health stack changed Docker topology")
    nginx = container("nginx")
    address = str(ipaddress.IPv4Address(nginx["NetworkSettings"]["Networks"][NETWORK]["IPAddress"]))
    verify_web(bundle, address=address)
    return address


def maintenance_cutover(tool, transaction, candidate, previous, current, target, baseline,
                        before_ids, target_ids, columns, *, first_same_schema=False):
    database = maintenance_database(baseline[2])
    volume_directory = database.parent.stat()
    if first_same_schema:
        require(before_ids == target_ids and not columns and current == "1a8d5da3f2a1e874bba2a8e59232fee01cec880f"
                and transaction.read().get("mode") == "gf3-single-host-first-transition/1"
                and verify_startup_bundle(candidate, "before", unchanged=True) is not None, "invalid no-schema first cutover")
    migration = None if first_same_schema else maintenance_compose(candidate, "migrate")
    private = maintenance_compose(candidate, "health")
    closed = maintenance_compose(candidate, "closed-public")
    previous_closed = maintenance_compose(previous, "closed-public")
    previous_active = active_bundle()
    previous_timer = timer_state()
    command("nft", "-c", "-f", "-", data=fence_rules(baseline))
    docker_data_users(database, baseline[2], {container("gf3-app")["Id"]})
    transaction.advance("FENCING")
    fence = install_fence(baseline)
    pre_backup_database = None
    witnessed_seed = None

    def quiet():
        verify_fence(fence)
        require(maintenance_database(baseline[2]) == database, "Docker volume was replaced")
        current_directory = database.parent.stat()
        require((current_directory.st_dev, current_directory.st_ino) == (volume_directory.st_dev, volume_directory.st_ino),
                "Docker volume directory changed")
        known = [container(name) for name in ("gf3-app", "nginx")]
        require(all(not item["State"]["Running"] and not item["State"]["Restarting"]
                    and item["HostConfig"]["RestartPolicy"]["Name"] == "no" for item in known),
                "Application or ingress can still restart")
        docker_data_users(database, baseline[2], {item["Id"] for item in known})
        host_database_users(database, tool.sqlite_files)

    def reopen(bundle, staged, sha, complete):
        verify_fence(fence)
        if complete=="COMPLETED": verify_startup_bundle(staged,"fenced-after")
        # Commit this boundary before starting a writable application, even behind the kernel fence.
        transaction.advance("WRITES_MAY_RESUME")
        print("SQLite restore is now prohibited. Verifying ordinary application startup behind the ingress fence.",
              flush=True)
        backend(staged)
        verify_backend_env(bundle)
        start_nginx(staged)
        require(topology() == baseline and git("rev-parse", "HEAD").strip() == sha,
                "Release identity or Docker topology changed before traffic reopened")
        verify_web(bundle)
        active = candidate if complete == "COMPLETED" else previous_active
        activate(active)
        restore_timer(previous_timer)
        verify_fence(fence)
        command("nft", "delete", "table", "inet", "gf3_maintenance")
        verify_web(bundle)
        original = json.loads((bundle / "compose.json").read_text())["services"]
        for service in ("gf3-app", "nginx"):
            restart = original[service].get("restart", "no")
            require(restart in {"no", "unless-stopped", "always"}, "Unrecognized restart policy")
            command("docker", "update", "--restart=" + restart, container(service)["Id"])
        transaction.advance(complete)
        transaction.finish()

    def verify_original_database(stamp):
        with closing(tool.open_db(database, "ro")) as connection:
            tool.verify(connection, before_ids)
        quiet()
        require(tool.database_stamp(database) == stamp, "SQLite changed during pre-migration recovery verification")

    try:
        with lock(RUNTIME / "state/guard.lock"):
            stop_maintenance_stack(previous)
        quiet()
        transaction.advance("FENCED", fence=fence)
        pre_backup_database = tool.database_stamp(database)
        print("Public ingress is fenced and SQLite writers are stopped.", flush=True)
        backup = tool.final_backup(database, transaction.bundle, before_ids, quiet,
                                   lambda metadata: transaction.advance("BACKED_UP", backup=metadata))
        tool.verify_final_backup(transaction.bundle, backup)
        print(f"Final SQLite and communication media backup verified: {transaction.bundle / 'final.db'}", flush=True)
        quiet()
        def assert_unchanged():
            require(tool.database_stamp(database) == backup["source"]
                    and tool.media_stamp(database.parent / tool.MEDIA_DIRECTORY) == backup["media_stamp"],
                    "Database or communication media changed after the final backup")

        assert_unchanged()
        if first_same_schema:
            # Stock maintenance must normally pass MIGRATING. This distinct one-time
            # operation crosses only BACKED_UP -> VERIFYING, without an EF writer.
            durable = transaction.read()
            require(durable["phase"] == "BACKED_UP" and durable["writes_may_resume"] is False
                    and durable.get("mode") == "gf3-single-host-first-transition/1"
                    and durable["before"] == current and durable["target"] == target,
                    "no same-schema fenced backup journal")
            transaction.write({**durable, "phase":"VERIFYING", "live_migration":False})
            tool.verify_migration(transaction.bundle / "final.db", database, before_ids, before_ids, ())
            assert_unchanged()
        else:
            transaction.advance("MIGRATING")
            migration_started = int(time.time())
            migrate_fenced(migration, database, baseline, quiet, assert_unchanged)
            migration_finished = int(time.time())
            transaction.advance("VERIFYING")
            witnessed_seed = tool.verify_migration(transaction.bundle / "final.db", database, before_ids, target_ids,
                                                  columns, migration_window=(migration_started, migration_finished))
        quiet()
        tool.checkpoint_for_read_only_health(database)
        stable_database = tool.database_stamp(database)
        stable_media = tool.media_stamp(database.parent / tool.MEDIA_DIRECTORY)
        address = private_health(private, baseline)
        # Guard uses the same project and Nginx instance while ingress is private.
        (private / "guard-enabled").touch()
        run_id = run_initial_guard(private)
        with lock(RUNTIME / "state/guard.lock"):
            approve_guard(private, run_id)
            verify_fence(fence)
            verify_web(private, address=address)
        require(topology() == baseline, "Docker topology changed before activation")
        require(tool.database_stamp(database) == stable_database
                and tool.media_stamp(database.parent / tool.MEDIA_DIRECTORY) == stable_media,
                "Database or communication media changed during read-only verification")
        transaction.advance("ACTIVATING_GIT")
        finalize_git(candidate, target)
        transaction.advance("READY_TO_REOPEN")
        reopen(candidate, closed, target, "COMPLETED")
    except (Exception, KeyboardInterrupt) as error:
        detail = str(error) if isinstance(error, (ReleaseError, tool.MaintenanceError)) else type(error).__name__
        if isinstance(error, sqlite3.Error):
            detail += f" ({getattr(error, 'sqlite_errorname', 'SQLite failure')})"
        recovery_failure = None
        recovered = None
        try:
            state = transaction.read()
            can_recover = (not state["writes_may_resume"] and active_bundle() == previous_active
                           and git("rev-parse", "HEAD").strip() == current)
            if can_recover and state["phase"] in {"FENCED", "BACKED_UP"}:
                with lock(RUNTIME / "state/guard.lock"):
                    verify_guard_quiet()
                    quiet()
                    require(pre_backup_database is not None and tool.database_stamp(database) == pre_backup_database,
                            "SQLite changed or was not verified before the final backup")
                    verify_original_database(pre_backup_database)
                    transaction.advance("RECOVERY_READY", failed_in=state["phase"], failure=detail)
                reopen(previous, previous_closed, current, "RECOVERED")
                recovered = "Maintenance failed before migration. The prior release was recovered using the existing SQLite database"
            elif first_same_schema and can_recover and state["phase"] in {"VERIFYING", "ACTIVATING_GIT"}:
                # The only optional recovery after a first-transition health failure is
                # reopening the *existing* database without replacement, still fenced.
                with lock(RUNTIME / "state/guard.lock"):
                    stop_maintenance_stack(previous)
                    quiet()
                    proof = startup_proof("fenced-before")
                    require(proof is not None and proof["before_schema"] == proof["schema"]
                            and proof["before_history"] == proof["expected_history"], "no unchanged first-transition input")
                    final = state["backup"]
                    tool.verify_final_backup(transaction.bundle, final)
                    stamp = tool.database_stamp(database)
                    require(stamp[database.name][:2] == final["source"][database.name][:2]
                            and tool.media_stamp(database.parent/tool.MEDIA_DIRECTORY) == final["media_stamp"],
                            "first-transition recovery database or media identity changed")
                    tool.verify_migration(transaction.bundle/"final.db", database, before_ids, before_ids, ())
                    quiet()
                    require(tool.database_stamp(database) == stamp and active_bundle() == previous_active
                            and git("rev-parse","HEAD").strip() == current and transaction.read() == state
                            and state.get("mode") == "gf3-single-host-first-transition/1",
                            "unproven first-transition recovery point")
                    transaction.write({**state,"phase":"RECOVERY_READY","failed_in":state["phase"],"failure":detail,
                                       "database_restored":False})
                reopen(previous, previous_closed, current, "RECOVERED")
                recovered = "First transition stopped. The previous application reopened with its unchanged original database"
            # No automatic database restore on the first tooling handover, at any phase.
            elif not first_same_schema and can_recover and state["phase"] in {"MIGRATING", "VERIFYING", "ACTIVATING_GIT"}:
                with lock(RUNTIME / "state/guard.lock"):
                    stop_maintenance_stack(previous)
                    quiet()
                    stable_database = tool.database_stamp(database)
                    require(tool.media_stamp(database.parent / tool.MEDIA_DIRECTORY) == state["backup"]["media_stamp"],
                            "Communication media changed after the final backup")
                    if state["phase"] == "MIGRATING" and stable_database == state["backup"]["source"]:
                        verify_original_database(stable_database)
                        transaction.advance("RECOVERY_READY", failed_in=state["phase"], failure=detail)
                        recovered = "Maintenance failed. The prior release was recovered using the existing SQLite database"
                    else:
                        tool.verify_no_data_drift(transaction.bundle / "final.db", database, columns, target_ids,
                                                  witnessed=witnessed_seed)
                        tool.restore_database(database, transaction.bundle, state["backup"], quiet,
                                              lambda: transaction.advance("RESTORING"), stable_database,
                                              lambda progress: transaction.write({**transaction.read(), "restore_progress": progress}))
                        restore_geo(previous)
                        transaction.advance("RECOVERY_READY")
                        recovered = "Maintenance failed and the verified prior database and release were recovered"
                reopen(previous, previous_closed, current, "RECOVERED")
        except ReleaseError as recovery_error:
            recovery_failure = str(recovery_error)
        except (Exception, KeyboardInterrupt) as recovery_error:
            recovery_failure = (str(recovery_error) if isinstance(recovery_error, tool.MaintenanceError)
                                else type(recovery_error).__name__)
        if recovered and recovery_failure is None:
            raise ReleaseError(f"{recovered}: {detail}. Retained transaction: {transaction.bundle}") from None
        if recovery_failure:
            detail += f"; rollback could not complete: {recovery_failure}"
        transaction.fail(detail)
        raise ReleaseError(f"Maintenance needs intervention: {detail}. Retained transaction: {transaction.bundle}") from None


def protected_json(path):
    safe_path(path, private=True)
    mode = path.lstat().st_mode
    require(stat.S_ISREG(mode) and stat.S_IMODE(mode) == 0o600, "Expected a protected maintenance file")
    return json.loads(path.read_bytes())



def first_transition_deploy(bundle, target, nonce, permit):
    """One exact installed v2 [11] request; no live migration, restore or weaker ordinary fallback."""
    # startup_scope outside this function exists only for a currently locked managed child.
    module = same_host_module()
    p = startup_proof("before")
    require(module is not None and p is not None and p["target"] == target
            and p["before_schema"] == p["schema"] and p["before_history"] == p["expected_history"],
            "first transition needs a signed, unchanged schema/history and managed startup")
    control = module.Control()
    request = os.environ.get(module.REQ_ENV)
    require(set(permit) == {"kind","nonce","target","before","request","grant","review","expires"}
            and permit["nonce"] == nonce and permit["target"] == target and permit["request"] == request
            and type(permit["expires"]) is int and int(control.now()) < permit["expires"] <= int(control.now())+180,
            "first-transition capability is invalid or expired")
    helper = control.stock_preparer()
    helper.release = sys.modules[__name__]
    require(permit["kind"] == helper.FIRST_KIND and permit["before"] == helper.FIRST_SOURCE,
            "unrecognized first-transition authorization")
    def admitted():
        r = helper.maintenance_state(target, live=True)
        require(r[0] == helper.FIRST_SOURCE and helper.review_digest(r) == permit["review"],
                "first-transition exact release or canonical CI changed")
        grant, signed_until = helper.first_transition_grant(r[0], target, r[-1], control, module, request)
        require(grant == permit["grant"] and permit["expires"] <= signed_until,
                "first-transition approval changed or capability exceeds its signed deadline")
        return r, signed_until
    reviewed, signed_until = admitted()
    before, _, _, approval, env, _, baseline, *_ = reviewed
    tool = maintenance_tool(target, Path(helper.__file__).absolute())
    ids = tool.migration_ids(git, before)
    require(ids and tool.migration_ids(git, target) == ids, "first transition has a different EF catalog")
    db = maintenance_database(baseline[2])
    image = p["release_image_id"]
    verify_profile_image(p)
    # Verify a completely separate online snapshot: no writable data mount, workers or network.
    with tempfile.TemporaryDirectory(prefix="first-restore-", dir=bundle) as tmp:
        clone = Path(tmp)
        tool.snapshot(db, clone/"SQLite.db", ids)
        media = tool.copy_media_snapshot(clone/"SQLite.db", db.parent/tool.MEDIA_DIRECTORY, clone/tool.MEDIA_DIRECTORY, full=False)
        manifest = tool._write_backup_manifest(clone, clone/"SQLite.db", media, "referenced")
        tool.verify_backup_bundle(clone, manifest)
        first_restore_clone(clone, image, p, module, control.uid)
        tool.verify_backup_bundle(clone, manifest)
    candidate = Path(tempfile.mkdtemp(prefix=f"release-{target[:12]}-", dir=STATE))
    with helper.candidate(target, env) as source:
        preflight(source, target, baseline)
        stage_bundle(candidate, source, baseline[1], baseline[2], approval[2], image)
    previous = Path(tempfile.mkdtemp(prefix="rollback-", dir=STATE))
    snapshot(previous, baseline[2])
    store(previous/"baseline.json", baseline)
    store(previous/"release.json", {"sha": before})
    store(candidate/"release.json", {"sha": target, "previous": str(previous), "baseline": baseline, "maintenance": str(bundle)})
    require(admitted() == (reviewed, signed_until), "first-transition state changed during preparation")
    require(startup_proof("before") == p, "first-transition startup authority changed")
    # Persist a one-shot receipt BEFORE the first change to live approval/traffic.
    # Any ambiguous interruption requires visible recovery; it never re-arms a grant.
    require(int(control.now()) < min(permit["expires"], signed_until),
            "first-transition authorization expired before spend; inspect original request")
    first_consume(STATE / helper.FIRST_USED, {"request": request, "before": before, "target": target,
                  "grant_sha256": permit["grant"], "ci": list(reviewed[-1]), "transaction": bundle.name})
    os.replace(bundle/"capability.json", bundle/"capability-consumed.json")
    tool.sync_dir(bundle)
    transaction = tool.Journal(STATE, bundle, store)
    transaction.begin({"before": before, "target": target, "volume": baseline[2], "previous": str(previous),
                       "candidate": str(candidate), "image": image, "mode": helper.FIRST_KIND})
    helper.approve(approval, target)
    maintenance_cutover(tool, transaction, candidate, previous, before, target, baseline,
                        ids, ids, (), first_same_schema=True)


def first_consume(path, record):
    safe_path(path.parent, private=True)
    data = json.dumps(record, sort_keys=True, separators=(",", ":")).encode("ascii") + b"\n"
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    dfd = os.open(path.parent, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def first_restore_clone(clone, image, p, module, uid):
    # Re-seal the snapshot journal in DELETE mode on the COPY before making it read-only.
    # Files in this private directory are distinct from the original database volume.
    disposable = clone/"verify"
    disposable.mkdir(mode=0o700)
    db = disposable/"SQLite.db"
    shutil.copyfile(clone/"SQLite.db", db)
    with closing(sqlite3.connect(db)) as con:
        require(con.execute("PRAGMA journal_mode=DELETE").fetchone() == ("delete",)
                and con.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "unusable first-restore copy")
    db.chmod(0o444)
    token = module.sealed_read(STARTUP_ROOT/"enrolled-volume", uid, 64)
    write(disposable/".gfctl-volume-id", token)
    (disposable/".gfctl-volume-id").chmod(0o444)
    disposable.chmod(0o555)
    mounts = ["--mount", f"type=bind,src={disposable},dst=/data,readonly"]
    for name in STARTUP_TARGETS:
        mounts.extend(("--mount", f"type=bind,src={STARTUP_ROOT/name},dst=/run/gfctl/{name},readonly"))
    env = {"ASPNETCORE_ENVIRONMENT":"Production", "DOTNET_ENVIRONMENT":"Production",
           "ConnectionStrings__Default":"Data Source=/data/SQLite.db", "DatabaseStartup__Generation":"v2",
           "DatabaseStartup__RequireExistingDatabase":"true", "DatabaseStartup__BackupBeforeMigrate":"true",
           "DatabaseStartup__ExpectedSchemaSha256":p["schema"]}
    args = [v for k, val in env.items() for v in ("-e", k+"="+val)]
    output = command("docker","run","--rm","--pull","never","--network","none","--read-only","--user","1654:1654",
                     "--cap-drop","ALL","--security-opt","no-new-privileges","--pids-limit","192","--memory","1g",
                     "--tmpfs","/tmp:rw,noexec,nosuid,nodev","--log-driver","none",*mounts,*args,
                     image,"--gfctl-v2-verify-restore",timeout=120)
    require(any(line.strip() == '{"gfctl":"v2","mode":"restore","schemaVerified":true,"workersStarted":false}'
                for line in output.splitlines()), "candidate did not verify the separately restored SQLite copy")



def maintenance_deploy(bundle, target, nonce):
    require(SHA.fullmatch(target) and re.fullmatch(r"[0-9a-f]{64}", nonce), "Invalid maintenance authorization")
    require(bundle.parent == STATE and re.fullmatch(rf"maintenance-{target[:12]}-[A-Za-z0-9_]+", bundle.name),
            "Invalid maintenance transaction bundle")
    safe_path(bundle, private=True)
    capability = bundle / "capability.json"
    permit = protected_json(capability)
    if type(permit) is dict and permit.get("kind") == "gf3-single-host-first-transition/1":
        return first_transition_deploy(bundle, target, nonce, permit)
    audit = protected_json(bundle / "rehearsal.json")
    require(set(permit) == {"nonce", "target", "before", "review", "image", "migrations", "expires"}
            and permit["nonce"] == nonce and permit["target"] == target and type(permit["expires"]) is int
            and int(time.time()) <= permit["expires"] <= int(time.time()) + 180
            and audit["stage"] == "passed" and audit["target"] == target and audit["image"] == permit["image"],
            "Maintenance authorization does not match the completed rehearsal")
    helper_path = Path(__file__).absolute().with_name("gf3_prepare_release.py")
    # Establish the current ref before hashing and loading the installed review code.
    origin = git("remote", "get-url", "--all", "origin").lower().splitlines()
    require(len(origin) == 1 and origin[0] in {
        f"{prefix}olehprotsun/gf3{suffix}" for prefix in
        ("https://github.com/", "git@github.com:", "ssh://git@github.com/") for suffix in ("", ".git")
    }, "Maintenance requires the approved GitHub origin")
    git("fetch", "origin", "refs/heads/PROD2:refs/remotes/origin/PROD2")
    require(git("rev-parse", "refs/remotes/origin/PROD2").strip() == target, "Maintenance target changed")
    tool = maintenance_tool(target, helper_path)
    helper = ModuleType("gf3_installed_review")
    helper.__file__ = str(helper_path)
    exec(compile(helper_path.read_bytes(), str(helper_path), "exec"), helper.__dict__)
    helper.release = sys.modules[__name__]
    reviewed = helper.maintenance_state(target, live=True)
    current, _, _, approval, environment, review, baseline, *_ = reviewed
    require(permit["before"] == current == audit["before"] and permit["review"] == helper.review_digest(reviewed)
            and permit["migrations"] == migration_fingerprint(ROOT, target)
            and permit["migrations"] != migration_fingerprint(ROOT, current)
            and list(reviewed[-1]) == audit["ci"], "Production state changed after maintenance approval")
    try:
        _, before_ids, target_ids, columns = helper.maintenance_changes(tool, current, target, review, True)
    except tool.MaintenanceError as error:
        raise ReleaseError(str(error)) from None
    image = permit["image"]
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", image), "Invalid maintenance image ID")
    artifact, = docker_json("image", "inspect", image)
    require(artifact["Id"] == image and artifact["Config"]["Labels"]["org.opencontainers.image.revision"] == target,
            "Rehearsed image does not match the approved SHA")
    used = bundle / "capability-consumed.json"
    require(not os.path.lexists(used), "Maintenance authorization was already consumed")
    os.replace(capability, used)
    tool.sync_dir(bundle)
    candidate = Path(tempfile.mkdtemp(prefix=f"release-{target[:12]}-", dir=STATE))
    with helper.candidate(target, environment) as work:
        preflight(work, target, baseline)
        stage_bundle(candidate, work, baseline[1], baseline[2], approval[2], image)
    previous = Path(tempfile.mkdtemp(prefix="rollback-", dir=STATE))
    snapshot(previous, baseline[2])
    store(previous / "baseline.json", baseline)
    store(previous / "release.json", {"sha": current})
    store(candidate / "release.json", {"sha": target, "previous": str(previous), "baseline": baseline,
                                       "maintenance": str(bundle)})
    require(helper.maintenance_state(target, live=True) == reviewed, "Production changed during maintenance staging")
    helper.approve(approval, target)
    transaction = tool.Journal(STATE, bundle, store)
    transaction.begin({"before": current, "target": target, "volume": baseline[2],
                       "previous": str(previous), "candidate": str(candidate), "image": image})
    maintenance_cutover(tool, transaction, candidate, previous, current, target, baseline,
                        before_ids, target_ids, columns)
    print(f"Deployed PROD2 {target}. Production health verified. Maintenance recovery evidence: {bundle}", flush=True)


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="action", required=True)
    release = sub.add_parser("deploy")
    release.add_argument("sha")
    release.add_argument("nginx_image")
    maintenance = sub.add_parser("maintenance-deploy")
    maintenance.add_argument("bundle", type=Path)
    maintenance.add_argument("sha")
    maintenance.add_argument("nonce")
    preflight_parser = sub.add_parser("preflight")
    preflight_parser.add_argument("source", type=Path)
    preflight_parser.add_argument("sha")
    sub.add_parser("renew")
    recovery = sub.add_parser("rollback")
    recovery.add_argument("bundle", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    signal.signal(signal.SIGTERM, lambda *_: signal.raise_signal(signal.SIGINT))
    control = None
    try:
        require(os.geteuid() == 0, "Run with the approved root deployment account")
        safe_path(ROOT)
        safe_path(STATE, private=True)
        safe_path(RUNTIME / "state/guard.lock", private=True)
        # Renew is the independent scheduled certificate job, not an operator command.
        control = None if args.action == "renew" else same_host_module()
        from contextlib import nullcontext
        admission = nullcontext()
        if control is not None and not (control.REQ_ENV in os.environ or control.FD_ENV in os.environ):
            admission = control.Control().legacy_session(os.environ, terminal=all(os.isatty(fd) for fd in (0,1,2)))
        with admission, lock(DEPLOY_LOCK) as held:
            no_active_maintenance()
            if control is None:
                perform(args)
            else:
                controller=control.Control()
                # Read both signed grants and the actual DB/volume before recording the first live child effect.
                # Controller._app_locks_held and _owned independently verify this child at the read boundary.
                with startup_scope(control,controller,args,held.fileno(),os.environ):
                    with controller.engine(args.action,getattr(args,"sha",None),held.fileno(),os.environ): perform(args)
    except (ReleaseError, OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired, sqlite3.Error,
            tarfile.TarError, KeyboardInterrupt) as error:
        known = isinstance(error, ReleaseError) or (control is not None and isinstance(error, control.Refused))
        detail = str(error) if known else f"{type(error).__name__}; check local release state"
        print(f"GF3 release: {detail}", file=sys.stderr)
        return 1
    return 0


def perform(args):
    # Caller holds the stock deployment lock; an additional controller can admit, not redefine, release operations.
    if args.action == "deploy":
        deploy_and_activate(args.sha, args.nginx_image)
        return
    if args.action == "maintenance-deploy":
        maintenance_deploy(args.bundle, args.sha, args.nonce)
        return
    with lock(RUNTIME / "state/guard.lock"):
        if args.action == "preflight":
            preflight(args.source, args.sha, topology())
        elif args.action == "renew":
            renew()
        else:
            safe_path(args.bundle, private=True)
            require(args.bundle.parent == STATE and args.bundle.name.startswith("rollback-"),
                    "Use a retained rollback bundle")
            active = protected_json(active_bundle() / "release.json")
            prior = protected_json(args.bundle / "release.json")
            require(SHA.fullmatch(active["sha"]) and SHA.fullmatch(prior["sha"])
                    and migration_fingerprint(ROOT, active["sha"]) == migration_fingerprint(ROOT, prior["sha"]),
                    "Code rollback cannot cross a SQLite migration. Keep current data for controlled recovery.")
            config = json.loads((args.bundle / "compose.json").read_text())
            recorded = json.loads((args.bundle / "baseline.json").read_text())
            bridge, = docker_json("network", "inspect", NETWORK)
            require(bridge["Id"] == recorded[0] and config["volumes"]["gf3-data"]["name"] == recorded[2],
                    "Wrong recovery network or volume")
            docker_json("volume", "inspect", recorded[2])
            recover(args.bundle, acme=True)
            require(topology() == tuple(recorded), "Recovered topology differs from backup")
            if not (args.bundle / "guard-enabled").is_file():
                command("systemctl", "disable", "--now", "gf3-guard.timer")


if __name__ == "__main__":
    raise SystemExit(main())
