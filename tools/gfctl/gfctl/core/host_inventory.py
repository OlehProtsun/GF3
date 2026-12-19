"""Strict offline validation shared by both reviewed controller paths; never contacts a host."""
import re
from datetime import datetime, timezone

from .host_schema import SCENARIOS
from .lab import HOSTS

UUID = r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"
SHA = r"[a-f0-9]{64}"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def validate_console_proof(host, scenario, proof):
    require(host in HOSTS and scenario in SCENARIOS, "inactive or unknown target profile")
    require(type(proof) is dict, "malformed console receipt")
    p = proof
    require(p.get("kind") == "gfctl-disposable-vm" and p.get("host") == host, "wrong host receipt")
    require(re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", p.get("uuid", "")) and
            re.fullmatch(r"[0-9a-f]{32}", p.get("run", "")), "invalid VM identity")
    require(p.get("host") in HOSTS and p.get("independent_console") is True
            and p.get("block_external_egress") is True and p.get("delivery_sinks") == "loopback-only", "unproved isolation")
    require(type(p.get("port")) is int and 49152 <= p["port"] <= 65535, "must be an owned loopback forwarded port")
    require(p.get("ssh_user") == "gfctl-lab" and re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/]{40,120}={0,2}",
            p.get("host_key", "")), "unapproved host key/user")
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", p.get("image_digest", "")), "immutable image required")
    require(isinstance(p.get("artifacts"), list) and 4 <= len(p["artifacts"]) <= 256, "offline inventory required")
    names = set()
    for artifact in p["artifacts"]:
        require(isinstance(artifact, dict) and set(artifact) == {"name", "sha256"} and
                re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.+-]{0,80}", artifact.get("name", "")) and
                re.fullmatch(r"[0-9a-f]{64}", artifact.get("sha256", "")) and artifact["name"] not in names,
                "invalid offline inventory pin")
        names.add(artifact["name"])
    require({"gfctl-wheelhouse.tar", "gfctl-guard.py", "lab-tls.crt", "lab-tls.key"} <= names, "missing required input")
    packages = p.get("packages", [])
    require(isinstance(packages, list) and len(packages) <= 128, "invalid offline package set")
    for pkg in packages:
        require(set(pkg) == {"name", "version", "file"} and re.fullmatch(r"[a-z0-9][a-z0-9+.-]{0,79}", pkg["name"])
                and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.+:~-]{0,96}", pkg["version"]) and
                pkg["file"] in names and pkg["file"].endswith(".deb"), "invalid offline dependency")
    require(len({x["name"] for x in packages}) == len(packages), "duplicate dependency")
    require(all(re.fullmatch(r"[0-9a-f]{64}", p.get(k, "")) for k in ("controller_sha256", "policy_rc_sha256")),
            "pinned controller and guest package-autostart policy required")
    require(re.fullmatch(r"[a-zA-Z0-9:+.TZ-]{15,40}", p.get("expires_at", "")), "expiring console receipt required")
    until = datetime.fromisoformat(p["expires_at"].replace("Z", "+00:00"))
    require(until.tzinfo is not None and 0 < (until - datetime.now(timezone.utc)).total_seconds() <= 3600,
            "stale or unbounded console evidence")
    # For older explicitly staged roles these are optional; the public execution path requires them.
    for field, regex in (("installation_id", UUID), ("volume_id", r"vol-[a-f0-9]{32}"),
                         ("backup_manifest_sha256", SHA), ("host_driver_sha256", SHA),
                         ("fence_authority", r"fence-[a-f0-9]{32}")):
        if p.get(field) is not None:
            require(type(p[field]) is str and re.fullmatch(regex, p[field]), "invalid " + field)
