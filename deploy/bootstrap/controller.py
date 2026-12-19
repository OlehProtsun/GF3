"""Offline single-target Ansible controller. By default emits only a deterministic plan; never contacts a host.

This lab-only adapter is not a production SSH/host verifier. The external disposable VM provisioner
must independently attest the console, local port mapping, VM UUID and external-egress prohibition.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
from datetime import datetime, timezone

HERE = Path(__file__).resolve().parent
LABS = {"lab-a", "lab-b"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def trusted_file(path, private=False):
    require(path.is_absolute() and ".." not in path.parts, "ambiguous path")
    for p in (path, *path.parents):
        st = p.lstat()
        require(not stat.S_ISLNK(st.st_mode) and not getattr(st, "st_file_attributes", 0) & 0x400, "links refused")
    st = path.lstat()
    require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1, "unexpected file")
    if os.name == "posix" and private:
        require(st.st_uid == os.getuid() and stat.S_IMODE(st.st_mode) == 0o600, "private file ownership/mode required")
    return path


def read_private(path):
    trusted_file(path, True)
    def unique(pairs):
        require(len(dict(pairs)) == len(pairs), "duplicate input field")
        return dict(pairs)
    with path.open(encoding="utf-8") as f:
        s = f.read(131073)
    require(len(s) <= 131072, "input too large")
    return json.loads(s, object_pairs_hook=unique)


def plan(host, scenario, proof):
    require(host in LABS and scenario in {"new", "disk-loss", "planned-move"}, "inactive or unknown target profile")
    p = proof
    require(p.get("kind") == "gfctl-disposable-vm" and p.get("host") == host, "wrong host receipt")
    require(re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", p.get("uuid", "")) and
            re.fullmatch(r"[0-9a-f]{32}", p.get("run", "")), "invalid VM identity")
    require(p.get("host") in LABS and p.get("independent_console") is True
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
    # Include playbook/roles plus proof in the approval, not just endpoint or logical host ID.
    paths = [HERE / "site.yml", *sorted((HERE / "roles").rglob("*"))]
    sources = {f.relative_to(HERE).as_posix(): sha(trusted_file(f)) for f in paths if f.is_file()}
    doc = {"action": "bootstrap", "host": host, "scenario": scenario, "uuid": p["uuid"], "run": p["run"],
           "port": p["port"], "plan_only_default": True, "activation": "disabled", "expires_at": p["expires_at"],
           "proof_sha256": hashlib.sha256(json.dumps(p, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
           "roles": sources}
    doc["digest"] = hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return doc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True, choices=sorted(LABS))
    parser.add_argument("--scenario", required=True, choices=("new", "disk-loss", "planned-move"))
    parser.add_argument("--proof", required=True, type=Path)
    parser.add_argument("--controller", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--approved-request", type=Path)
    a = parser.parse_args()
    proof = read_private(a.proof)
    d = plan(a.host, a.scenario, proof)
    if not a.apply:
        print(json.dumps(d, indent=2))
        return 0
    require(sys.platform.startswith("linux") and os.geteuid() != 0, "use a dedicated unprivileged Linux controller")
    require(a.controller and sha(trusted_file(a.controller)) == proof["controller_sha256"], "pinned controller missing")
    if a.approved_request:
        req = read_private(a.approved_request)
        require(req == {"action":"bootstrap", "host":a.host, "run":d["run"], "plan_digest":d["digest"],
                        "expires_at":d["expires_at"]}, "noninteractive approval does not match exact current plan")
    else:
        require(sys.stdin.isatty() and input("Type the full current plan digest to apply to " + a.host + ": ") == d["digest"],
                "explicit typed approval missing")
    # Recheck expiry and role tree after the operator may have spent time reviewing the prompt.
    require(plan(a.host, a.scenario, read_private(a.proof))["digest"] == d["digest"], "plan changed during approval")
    key = trusted_file(a.proof.parent / "id_gfctl_lab", True)
    with tempfile.TemporaryDirectory(prefix="gfctl-isolated-controller-") as temp:
        t = Path(temp)
        known = t / "known_hosts"
        known.write_text(f"[127.0.0.1]:{proof['port']} {proof['host_key']}\n")
        known.chmod(0o600)
        cfg = t / "ansible.cfg"
        cfg.write_text("[defaults]\nretry_files_enabled=False\nhost_key_checking=True\nroles_path=" + str(HERE / "roles")
                       + "\n[ssh_connection]\nssh_args=-o ControlMaster=no -o StrictHostKeyChecking=yes -o BatchMode=yes"
                       + " -o IdentityAgent=none -o IdentitiesOnly=yes -o ProxyCommand=none -o ProxyJump=none -F /dev/null"
                       + " -o GlobalKnownHostsFile=/dev/null -o UserKnownHostsFile=" + str(known) + "\n")
        inventory = t / "hosts.json"
        inventory.write_text(json.dumps({"all":{"children":{"gfctl_disposable":{"hosts":{a.host:{
            "ansible_connection":"ssh","ansible_host":"127.0.0.1","ansible_port":proof["port"],
            "ansible_user":"gfctl-lab","ansible_ssh_private_key_file":str(key)}}}}}}))
        variables = t / "vars.json"
        variables.write_text(json.dumps({"gfctl_apply":True, "gfctl_host_id":a.host, "gfctl_scenario":a.scenario,
            "gfctl_console_receipt":a.host+":"+d["uuid"]+":"+d["run"], "gfctl_vm_uuid":d["uuid"],
            "gfctl_run_id":d["run"], "gfctl_plan_hash":d["digest"], "gfctl_external_egress_denied":True,
            "gfctl_image_digest":proof["image_digest"], "gfctl_offline_artifacts":proof["artifacts"],
            "gfctl_offline_packages":proof.get("packages", []), "gfctl_policy_rc_sha256":proof["policy_rc_sha256"]}))
        env={"HOME":temp,"TMPDIR":temp,"PATH":"/usr/bin:/bin","LANG":"C.UTF-8","ANSIBLE_CONFIG":str(cfg),
             "ANSIBLE_LOCAL_TEMP":str(t/"ansible-tmp"),"ANSIBLE_HOST_KEY_CHECKING":"True"}
        return subprocess.run([str(a.controller), "-i", str(inventory), str(HERE / "site.yml"),
                               "--extra-vars", "@"+str(variables)], cwd=t, env=env, shell=False, timeout=1800).returncode


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, KeyError, OSError) as exc:
        print("BLOCKED: " + str(exc), file=sys.stderr)
        raise SystemExit(2)
