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

HERE = Path(__file__).resolve().parent
# The read-only source checkout and the packaged CLI consume the same scenario/receipt contract.
_SOURCE = HERE.parents[1] / "tools" / "gfctl"
if str(_SOURCE) not in sys.path and (_SOURCE / "gfctl" / "core" / "host_schema.py").is_file():
    sys.path.insert(0, str(_SOURCE))
from gfctl.core.host_schema import SCENARIOS
from gfctl.core import install_attempt
from gfctl.core.host_inventory import validate_console_proof
from gfctl.core.lab import HOSTS as LABS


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


def plan(host, scenario, proof, *, installed=False):
    validate_console_proof(host, scenario, proof)
    p = proof
    # Include playbook/roles plus proof in the approval, not just endpoint or logical host ID.
    entry = HERE / ("installed-lab.yml" if installed else "site.yml")
    trusted_file(entry)  # No substitute playbook; missing installed role is a dependency, not success.
    paths = [entry, HERE / "controller.py", *sorted((HERE / "roles").rglob("*"))]
    if installed:
        hook = HERE / "callback_plugins" / "gfctl_attestation.py"
        paths.append(trusted_file(hook))
    sources = {f.relative_to(HERE).as_posix(): sha(trusted_file(f)) for f in paths if f.is_file()}
    doc = {"action": "bootstrap", "host": host, "scenario": scenario, "uuid": p["uuid"], "run": p["run"],
           "port": p["port"], "plan_only_default": True, "mode": "installed-disposable" if installed else "stage-only",
           "activation": "disabled", "expires_at": p["expires_at"],
           "proof_sha256": hashlib.sha256(json.dumps(p, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
           "roles": sources}
    doc["digest"] = hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return doc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True, choices=sorted(LABS))
    parser.add_argument("--scenario", required=True, choices=SCENARIOS)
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
    return _ansible(a.host, a.scenario, a.proof, a.controller, d)


def _ansible(host, scenario, proof_path, executable, d, *, installed=False, request_id=None, approval=None):
    """Fixed playbook, one attested loopback endpoint, no controlling terminal/agent/ambient HOME."""
    require(sys.platform.startswith("linux") and os.geteuid() != 0, "use a dedicated unprivileged Linux controller")
    proof = read_private(proof_path)
    require(plan(host, scenario, proof, installed=installed)["digest"] == d["digest"], "stale controller plan")
    require(sha(trusted_file(executable)) == proof["controller_sha256"], "controller executable changed")
    if installed:
        require(proof.get("installation_id") and proof.get("volume_id"), "stable install/disk identity missing")
        require("installed-manifest.json" in {x["name"] for x in proof["artifacts"]}, "signed installation manifest is not pinned")
        require(scenario == "new" or proof.get("backup_manifest_sha256"), "exact independent backup required")
        require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", request_id or "") and
                re.fullmatch(r"[a-f0-9]{64}", approval or ""), "exact public request required")
    key = trusted_file(proof_path.parent / "id_gfctl_lab", True)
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
        inventory.write_text(json.dumps({"all":{"children":{"gfctl_disposable":{"hosts":{host:{
            "ansible_connection":"ssh","ansible_host":"127.0.0.1","ansible_port":proof["port"],
            "ansible_user":"gfctl-lab","ansible_ssh_private_key_file":str(key)}}}}}}))
        variables = t / "vars.json"
        variables_document = {"gfctl_apply":True, "gfctl_host_id":host, "gfctl_scenario":scenario,
            "gfctl_console_receipt":host+":"+d["uuid"]+":"+d["run"], "gfctl_vm_uuid":d["uuid"],
            "gfctl_run_id":d["run"], "gfctl_plan_hash":d["digest"], "gfctl_external_egress_denied":True,
            "gfctl_image_digest":proof["image_digest"], "gfctl_offline_artifacts":proof["artifacts"],
            "gfctl_offline_packages":proof.get("packages", []), "gfctl_policy_rc_sha256":proof["policy_rc_sha256"]}
        if installed:
            variables_document.update(gfctl_install_mode="installed-disposable",
                gfctl_installation_id=proof["installation_id"], gfctl_volume_id=proof["volume_id"],
                gfctl_backup_manifest_sha256=proof.get("backup_manifest_sha256"),
                gfctl_request_id=request_id, gfctl_approved_plan_sha256=approval)
        variables.write_text(json.dumps(variables_document))
        env={"HOME":temp,"TMPDIR":temp,"PATH":"/usr/bin:/bin","LANG":"C.UTF-8","ANSIBLE_CONFIG":str(cfg),
             "ANSIBLE_LOCAL_TEMP":str(t/"ansible-tmp"),"ANSIBLE_HOST_KEY_CHECKING":"True"}
        if installed:
            env.update(ANSIBLE_STDOUT_CALLBACK="gfctl_attestation", ANSIBLE_CALLBACK_PLUGINS=str(HERE/"callback_plugins"),
                       GFCTL_ATTEST_PATH=str(t/"attestation.json"), GFCTL_ATTEST_HOST=host,
                       GFCTL_FAILURE_VOCAB=json.dumps({"stages":install_attempt.STAGES,"units":install_attempt.UNITS,"reasons":install_attempt.REASONS}))
        rc = subprocess.run([str(executable), "-i", str(inventory), str(HERE / ("installed-lab.yml" if installed else "site.yml")),
                               "--extra-vars", "@"+str(variables)], cwd=t, env=env, shell=False, timeout=1800,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL if installed else None,
                               stderr=subprocess.DEVNULL if installed else None).returncode
        if not installed:
            return rc
        from gfctl.core.lab import Recovery
        if rc or not (t/"attestation.json").is_file() or (t/"attestation.json.duplicate").exists():
            failure=t/"attestation.json.failure"
            if failure.exists():
                try:detail=install_attempt.validated(read_private(failure))
                except (OSError,ValueError,TypeError):detail=None
                if detail:raise install_attempt.AttemptFailure(detail)
            raise Recovery("installation was dispatched; changed state is possible; no verified terminal receipt")
        receipt = read_private(t/"attestation.json")
        return verified_terminal(receipt,host,scenario,proof,approval)


def verified_terminal(receipt,host,scenario,proof,approval):
    from gfctl.core.lab import Recovery
    expected={"host_id":host,"run_id":proof["run"],"installation_id":proof["installation_id"],
              "volume_id":proof["volume_id"],"image_digest":proof["image_digest"],"service":"gfctl-lab.socket",
              "generation":"v2","approved_plan_sha256":approval}
    if host=="lab-a" and scenario=="new":
        expected.update(status="installed",private_healthy=True,proxy_healthy=True)
    elif host=="lab-b" and scenario in ("planned-move","disk-loss") and re.fullmatch(r"[a-f0-9]{64}",str(proof.get("backup_manifest_sha256",""))):
        expected.update(status="staged-restore-only",scenario=scenario,backup_manifest_sha256=proof["backup_manifest_sha256"],
                        application_started=False,writer_enabled=False,restore_completed=False)
    else:
        raise Recovery("wrong host, scenario or backup for the bootstrap receipt")
    if (type(receipt) is not dict or set(receipt)!=set(expected)|{"container_id"} or
        any(type(receipt.get(k)) is not type(v) or receipt[k]!=v for k,v in expected.items()) or
        type(receipt.get("container_id")) is not str or not re.fullmatch(r"[a-f0-9]{64}",receipt["container_id"])):
        raise Recovery("bootstrap receipt does not identify this approved host, disk, image, plan and scope")
    return {**expected,"container_id":receipt["container_id"]}



if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, KeyError, OSError) as exc:
        print("BLOCKED: " + str(exc), file=sys.stderr)
        raise SystemExit(2)
