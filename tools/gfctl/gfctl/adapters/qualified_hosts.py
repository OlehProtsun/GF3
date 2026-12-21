"""Host workflow gate on a dedicated Linux controller; no live discovery or user-selectable commands."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import sys
from contextlib import closing
from datetime import datetime, timezone

from gfctl.adapters import cutover_authority, host_fence_channel
from gfctl.contracts import canonical, digest, utc
from gfctl.core.host_inventory import validate_console_proof
from gfctl.core import install_attempt
from gfctl.core.lab import Blocked, Dependency, Recovery, local_candidate, private_path, sync_dir

PACKAGED = Path("/usr/share/gfctl-lab/bootstrap")
ANSIBLE = (Path("/usr/libexec/gfctl-lab/ansible/bin/ansible-playbook"), Path("/usr/bin/ansible-playbook"))
CUTOVER = Path("/usr/libexec/gfctl-lab/host-operations-v1")
MOVE_STAGES = host_fence_channel.STAGES
PUBLIC = ("uuid","run","installation_id","volume_id","backup_manifest_sha256","image_digest","fence_authority")


def source_controller():
    own = Path(__file__).resolve()
    src = own.parents[4] if len(own.parents) >= 5 else None
    checkout = src is not None and (src/"tools/gfctl/gfctl/adapters/qualified_hosts.py") == own
    home = src/"deploy/bootstrap" if checkout else PACKAGED
    path = home/"controller.py"
    if not path.is_file():
        raise Dependency("reviewed bootstrap controller is not installed")
    if not checkout:
        trusted_code(path)
    spec = importlib.util.spec_from_file_location("gfctl_bundled_host_controller", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def trusted_code(path):
    if not sys.platform.startswith("linux") or not path.is_absolute():
        raise Dependency("requires a dedicated unprivileged Linux controller")
    for p in (path, *path.parents):
        st = p.lstat()
        if stat.S_ISLNK(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o022:
            raise Blocked("controller program has a linked or writable root-owned path")
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise Blocked("controller program is not an ordinary reviewed file")
    return path


def mount_type(path, mountinfo):
    """Use the longest enclosing mount, decoding Linux octal fields before comparing paths."""
    from pathlib import PurePosixPath
    p=PurePosixPath(path)
    mount=None
    for line in mountinfo.splitlines():
        left,sep,right=line.partition(" - ")
        if not sep or len(left.split())<5 or not right.split():
            continue
        field=re.sub(re.escape(chr(92))+r"([0-7]{3})",lambda m:chr(int(m.group(1),8)),left.split()[4])
        anchor=PurePosixPath(field)
        if (anchor==p or anchor in p.parents) and (mount is None or len(anchor.parts)>=mount[0]):
            mount=(len(anchor.parts),right.split()[0])
    return mount[1] if mount else None


def inventory_root(value):
    p=local_candidate(value)
    if os.name=="nt" and any(":" in part for part in p.parts[1:]):
        raise Blocked("alternate streams are not an inventory")
    if sys.platform.startswith("linux"):
        # Check native mount metadata before reading any potentially network-backed receipt.
        fs=mount_type(str(p),Path("/proc/self/mountinfo").read_text(encoding="utf-8"))
        if fs not in {"ext2","ext3","ext4","xfs","btrfs","zfs","tmpfs","ramfs","f2fs","overlay"}:
            raise Blocked("proof inventory is not on an identified local controller filesystem")
    for item in [*reversed(p.parents),p]:
        st=item.lstat()
        if stat.S_ISLNK(st.st_mode) or getattr(st,"st_file_attributes",0)&0x400:
            raise Blocked("linked or redirected controller inventory")
    return private_path(p,directory=True)


def proof_path(root, host):
    r = inventory_root(root)
    return private_path(private_path(r / host, directory=True) / "proof.json")


def load_receipt(module, root, host, scenario):
    try:
        p = module.read_private(proof_path(root, host))
        validate_console_proof(host, scenario, p)
        return p
    except (ValueError, KeyError, TypeError, OSError) as exc:
        # Never emit keys, credentials, the raw payload or an arbitrary on-disk filename.
        raise Blocked(f"private console receipt for {host} is missing, invalid, expired or untrusted") from exc


def observe(hosts, scenario, root, inert):
    rows = [{"host":h, **dict.fromkeys(PUBLIC), "receipt_sha256":None} for h in hosts]
    data = {"vms":rows,"adapter":None,"expires_at":None,"blocks":[]}
    if inert or not root:
        data["blocks"].append("example profiles are inert" if inert else "no private disposable controller inventory selected")
        return data
    mod = source_controller()
    proof = [load_receipt(mod, root, h, scenario) for h in hosts]
    until = min(utc(p["expires_at"]) for p in proof)
    data["expires_at"] = until.astimezone(timezone.utc).isoformat()
    for row,p in zip(rows,proof):
        row.update({name:p.get(name) for name in PUBLIC}, receipt_sha256=digest(p))
        if not p.get("volume_id") or not p.get("installation_id"):
            data["blocks"].append("missing independently bound stable volume/installation for " + row["host"])
    if "installed-manifest.json" not in {x["name"] for x in proof[-1]["artifacts"]}:
        data["blocks"].append("an independently signed target install manifest digest is not in the offline pins")
    if scenario != "new" and not proof[-1].get("backup_manifest_sha256"):
        data["blocks"].append("exact independent restore point is not bound to the target")
    if len(hosts) > 1:
        a,b = proof
        if any(a.get(k) is not None and a.get(k) == b.get(k)
               for k in ("uuid","installation_id","volume_id","port","host_key")):
            raise Blocked("source and destination resolve to the same VM, disk, endpoint, or SSH identity")
        if not a.get("fence_authority") or a.get("fence_authority") != b.get("fence_authority"):
            data["blocks"].append("matching independently verified external fencing authority is missing")
        if not a.get("host_driver_sha256") or a.get("host_driver_sha256") != b.get("host_driver_sha256"):
            data["blocks"].append("the dedicated two-VM controller executable is not pinned by both receipts")
        driver = b.get("host_driver_sha256")
        data["adapter"]={"mode":"fenced-cutover-v1","driver_sha256":driver,"admission":None,
                         "required_checkpoints":list(MOVE_STAGES)}
        if not data["blocks"]:
            try:
                # A hash in two operator-owned receipts is not an installed executable
                # or a live independent control plane. Never execute site code to discover it.
                admission = move_admission(rows, driver, mod, root)
                data["adapter"]["admission"] = admission
                data["expires_at"] = min(until, utc(admission["expires_at"])).isoformat()
            except (OSError,ValueError,TypeError,KeyError,RuntimeError,subprocess.SubprocessError):
                data["blocks"].append("pinned physical cutover driver and matching signed independent "
                                      "controller admission unavailable; no host operation is eligible")
    else:
        try:
            bound = mod.plan(hosts[0], scenario, proof[0], installed=True)
            data["adapter"]={"mode":"installed-disposable","controller_plan_digest":bound["digest"],
                             "executor_sha256":proof[0]["controller_sha256"]}
        except FileNotFoundError:
            data["blocks"].append("installed-disposable playbook or receipt verifier is unavailable; staging is not installation")
    return data


def pinned(paths, sha256, module):
    for path in paths:
        try:
            path = trusted_code(path)
        except FileNotFoundError:
            continue
        if os.access(path, os.X_OK) and module.sha(path) == sha256:
            return path
    raise Dependency("approved executable was not found at its fixed trusted path; no executor started")


def move_admission(rows, driver, module, root):
    if not sys.platform.startswith("linux") or os.geteuid() == 0:
        raise Dependency("cutover requires the dedicated unprivileged Linux controller")
    pinned((CUTOVER,), driver, module)
    from gfctl.adapters import host_dispatch
    if inventory_root(root)!=host_dispatch.INVENTORY:
        raise Blocked("cutover requires the managed controller inventory")
    host_dispatch.worker_endpoint()
    host_fence_channel.protected_endpoint()
    trusted_code(Path("/usr/bin/ssh"))
    private_path(proof_path(root,rows[1]["host"]).parent/"id_gfctl_restore_operator")
    return cutover_authority.read_admission(rows, driver)


def verified_move(doc, plan, rid):
    t, rows = plan["target"], plan["current"]["vms"]
    checks = doc.get("checkpoints") if isinstance(doc,dict) else None
    if not isinstance(checks,list) or len(checks)!=len(MOVE_STAGES):
        raise Recovery("no complete independent fenced-cutover proof; do not retry or reopen the old VM")
    for stage,event in zip(MOVE_STAGES,checks):
        if not isinstance(event,dict) or set(event)!={"stage","evidence_sha256"} or event["stage"]!=stage \
                or not re.fullmatch(r"[a-f0-9]{64}", str(event["evidence_sha256"])):
            raise Recovery("cutover evidence is incomplete or out of order")
    if len({event["evidence_sha256"] for event in checks})!=len(checks):
        raise Recovery("distinct cutover checkpoints lack independent evidence")
    expected = {"status":"migrated", "action":"migrate", "request_id":rid, "plan_digest":plan["consent"]["review_digest"],
                "source":t["source"], "destination":t["destination"], "source_uuid":rows[0]["uuid"],
                "destination_uuid":rows[1]["uuid"], "source_volume":rows[0]["volume_id"],
                "destination_volume":rows[1]["volume_id"], "fence_authority":rows[0]["fence_authority"]}
    if any(doc.get(k)!=v for k,v in expected.items()) or not re.fullmatch(r"[a-f0-9]{64}",str(doc.get("final_backup_sha256",""))):
        raise Recovery("reported migration is not bound to this pair of VMs, final point, authority, and request")
    return {**expected,"checkpoints":checks,"final_backup_sha256":doc["final_backup_sha256"]}


def read_move_records(root, plan, rid, receipt):
    """Match each digest to an actual private record; a list of invented hashes is not evidence."""
    root = private_path(private_path(root/"host-evidence", directory=True)/rid, directory=True)
    identity = {"request_id":rid, "plan_digest":plan["consent"]["review_digest"],
                "source_uuid":receipt["source_uuid"], "destination_uuid":receipt["destination_uuid"],
                "source_volume":receipt["source_volume"], "destination_volume":receipt["destination_volume"],
                "fence_authority":receipt["fence_authority"]}
    expected = host_fence_channel.baseline_gates(receipt["final_backup_sha256"])
    admission = plan["target"]["controller"].get("admission")
    if not isinstance(admission,dict) or not re.fullmatch(r"[a-f0-9]{64}", str(admission.get("authority_key_sha256", ""))):
        raise Recovery("no independently enrolled stage signer was bound to this plan")
    previous, previous_hash = None, None
    for event, gate in zip(receipt["checkpoints"], expected):
        path = private_path(root/(event["stage"]+".json"))
        with path.open("rb") as f:
            raw = f.read(16385)
        if len(raw)>16384 or hashlib.sha256(raw).hexdigest()!=event["evidence_sha256"]:
            raise Recovery("cutover evidence does not match the retained record")
        try:
            sigpath = private_path(root/(event["stage"]+".sig"))
            with sigpath.open("rb") as stream:
                sig = stream.read(65)
            cutover_authority.verify_stage(raw, sig, admission)
            doc = cutover_authority.unique_json(raw)
        except (OSError,ValueError,TypeError,RuntimeError,subprocess.SubprocessError) as exc:
            raise Recovery("missing or unverified independent cutover stage attestation") from exc
        if not isinstance(doc, dict) or doc.get("authority_epoch") != admission["authority_epoch"] or \
                "previous_evidence_sha256" not in doc or doc["previous_evidence_sha256"] != previous_hash:
            raise Recovery("independent cutover attestation epoch or evidence chain changed")
        previous_hash = event["evidence_sha256"]
        if not isinstance(doc,dict) or doc.get("stage")!=event["stage"] or any(doc.get(k)!=v for k,v in identity.items()):
            raise Recovery("stage was recorded for a different request, disk or VM")
        stamp = utc(doc.get("observed_at"))
        if stamp < utc(plan["timestamp"]) or (previous and previous > stamp) or stamp > datetime.now(timezone.utc):
            raise Recovery("stage observations have an invalid time or ordering")
        previous=stamp
        obs=doc.get("observations")
        if not isinstance(obs,dict) or any(type(obs.get(k)) is not type(v) or obs.get(k)!=v for k,v in gate.items()):
            raise Recovery("stage is missing required independent observations")
    return receipt


def dispatch_move(exe,root,doc,rid):
    from gfctl.adapters.host_dispatch import dispatch
    return dispatch(exe,root,doc,rid)


def ledger(root):
    path = root/"host-requests.sqlite"
    if path.exists() or path.is_symlink():
        private_path(path)
    else:
        try:
            os.close(os.open(path, os.O_CREAT|os.O_EXCL|os.O_WRONLY, 0o600))
        except FileExistsError:
            private_path(path)
    sync_dir(root)
    c = sqlite3.connect(path, timeout=5)
    c.execute("PRAGMA synchronous=FULL")
    c.execute("CREATE TABLE IF NOT EXISTS operations (id TEXT PRIMARY KEY, digest TEXT NOT NULL, result TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS active_hosts (host TEXT PRIMARY KEY, id TEXT NOT NULL)")
    c.execute("CREATE TABLE IF NOT EXISTS attempt_diagnostics (id TEXT PRIMARY KEY, digest TEXT NOT NULL, detail TEXT NOT NULL)")
    c.execute("CREATE TABLE IF NOT EXISTS bootstrap_bindings (id TEXT PRIMARY KEY, host TEXT NOT NULL, scenario TEXT NOT NULL, proof_digest TEXT NOT NULL)")
    return c


def bootstrap_status(root, rid, host, scenario):
    """Read one consistent ledger snapshot. Never acquire a claim or renew a writer grant."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}",rid) or (host,scenario) not in {
            ("lab-a","new"),("lab-b","disk-loss"),("lab-b","planned-move")}:
        raise Blocked("unknown installation request or host")
    root=inventory_root(root)
    path=root/"host-requests.sqlite"
    result={"request_id":rid,"host":host,"state":"UNKNOWN","writer_status":"not inferred"}
    if not path.exists() and not path.is_symlink():return result
    private_path(path)
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=5)) as db:
        db.execute("BEGIN")
        row=db.execute("SELECT digest,result FROM operations WHERE id=?",(rid,)).fetchone()
        owners=db.execute("SELECT host FROM active_hosts WHERE id=?",(rid,)).fetchall()
        tables={x[0] for x in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        diagnostic=(db.execute("SELECT digest,detail FROM attempt_diagnostics WHERE id=?",(rid,)).fetchone()
                    if "attempt_diagnostics" in tables else None)
        binding=(db.execute("SELECT host,scenario,proof_digest FROM bootstrap_bindings WHERE id=?",(rid,)).fetchone()
                 if "bootstrap_bindings" in tables else None)
    if binding and binding[:2]!=(host,scenario):raise Blocked("different installation host or scenario")
    if not row:
        if owners or diagnostic or binding:raise Recovery("orphan installation evidence")
        return result
    sha,raw=row
    if not re.fullmatch("[a-f0-9]{64}",str(sha)):raise Recovery("invalid approval digest")
    if raw is None:
        if owners!=[(host,)]:raise Recovery("installation claim missing or for another host")
        result.update(state="RECONCILE_OR_STILL_RUNNING",locked_hosts=[host])
        if diagnostic:
            detail=install_attempt.validated(json.loads(diagnostic[1]))
            if diagnostic[0]!=sha or not detail:raise Recovery("invalid diagnostic binding")
            result.update(state="RECOVERY_REQUIRED",diagnostic=detail)
        return result
    if owners or diagnostic:raise Recovery("terminal receipt conflicts with installation evidence")
    mod=source_controller()
    if binding:
        # Only a historical read may use the exact proof previously validated at dispatch.
        proof=mod.read_private(proof_path(root,host))
        if digest(proof)!=binding[2]:raise Recovery("the original console proof has changed")
    else:
        proof=load_receipt(mod,root,host,scenario)
    verified=mod.verified_terminal(json.loads(raw),host,scenario,proof,sha)
    return {**result,"state":"VERIFIED_COMPLETED","receipt":verified,"locked_hosts":[]}


def once(root, rid, sha, hosts, check, execute, *, bootstrap_binding=None):
    with closing(ledger(root)) as c:
        with c:
            c.execute("BEGIN IMMEDIATE")
            row=c.execute("SELECT digest,result FROM operations WHERE id=?",(rid,)).fetchone()
            if row:
                if row[0]!=sha:
                    raise Blocked("request ID already binds another approved plan")
                if row[1] is None:
                    row=c.execute("SELECT detail FROM attempt_diagnostics WHERE id=? AND digest=?",(rid,sha)).fetchone()
                    try:detail=install_attempt.validated(json.loads(row[0])) if row else None
                    except (ValueError,TypeError):detail=None
                    raise Recovery("already dispatched without a terminal receipt; reconcile, never replay"+
                                   ("; "+install_attempt.summary(detail) if detail else ""))
                return json.loads(row[1])
            if any(c.execute("SELECT 1 FROM active_hosts WHERE host=?",(h,)).fetchone() for h in hosts):
                raise Blocked("another host operation is active or awaiting independent reconciliation")
            check()
            c.execute("INSERT INTO operations (id,digest) VALUES (?,?)",(rid,sha))
            c.executemany("INSERT INTO active_hosts VALUES (?,?)",[(h,rid) for h in hosts])
            if bootstrap_binding:
                c.execute("INSERT INTO bootstrap_bindings VALUES (?,?,?,?)",(rid,*bootstrap_binding))
        # Durable claims before external dispatch: no retry after crash or loss of acknowledgement.
        try:
            result = execute()
            with c:
                c.execute("UPDATE operations SET result=? WHERE id=?",(canonical(result),rid))
                c.execute("DELETE FROM active_hosts WHERE id=?",(rid,))
            return result
        except install_attempt.AttemptFailure as exc:
            detail=install_attempt.validated(exc.detail)
            if detail:
                with c:c.execute("INSERT INTO attempt_diagnostics (id,digest,detail) VALUES (?,?,?)",(rid,sha,canonical(detail)))
            raise Recovery("operation dispatched; retain host locks and independently reconcile request "+rid+"; "+install_attempt.summary(detail)) from exc
        except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError,sqlite3.Error,RuntimeError) as exc:
            raise Recovery("operation dispatched or interrupted; retain both host locks and independently reconcile request "+rid) from exc


def apply(root, doc, rid, *, recheck):
    if not sys.platform.startswith("linux") or os.geteuid()==0:
        raise Dependency("run the installed command as the unprivileged operator on the dedicated Linux controller; nothing dispatched")
    root = inventory_root(root)
    mod = source_controller()
    a = doc["target"]["controller"]
    t = doc["target"]
    names = [row["host"] for row in doc["current"]["vms"]]
    if doc["action"]=="migrate":
        exe = pinned((CUTOVER,), a["driver_sha256"], mod)
        admission = cutover_authority.read_admission(doc["current"]["vms"], a["driver_sha256"])
        if a.get("admission") != admission:
            raise Blocked("external controller admission changed; no operation was dispatched")
        work = lambda: dispatch_move(exe,root,doc,rid)
    else:
        host = names[0]
        exe = pinned(ANSIBLE,a["executor_sha256"],mod)
        path = proof_path(root,host)
        proof = load_receipt(mod,root,host,t["scenario"])
        cur = mod.plan(host,t["scenario"],proof,installed=True)
        if cur["digest"] != a["controller_plan_digest"]:
            raise Blocked("installed playbook or scoped console proof changed")
        mod.trusted_file(path.parent / "id_gfctl_lab", True)
        work = lambda: mod._ansible(host,t["scenario"],path,exe,cur,installed=True,request_id=rid,
                                    approval=doc["consent"]["review_digest"])
        return once(root,rid,doc["consent"]["review_digest"],names,recheck,work,
                    bootstrap_binding=(host,t["scenario"],digest(proof)))
    return once(root,rid,doc["consent"]["review_digest"],names,recheck,work)
