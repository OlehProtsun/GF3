"""Disposable Linux authority transport evidence with synthetic physical observations."""
from base64 import b64encode
from contextlib import ExitStack
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import selectors
import shutil
import socket
import subprocess
import sys
import time
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gfctl.adapters import cutover_authority as authority, host_dispatch as jobs
from gfctl.adapters import host_fence_channel as fence, host_operations as driver, qualified_hosts as hosts
from gfctl.cli.host_flow import check_approval, review_digest
from gfctl.contracts import canonical, digest, record
from gfctl.core.hosts import plan_move
from gfctl.core.lab import Blocked, Recovery

UID = 23171
ROOT = jobs.INVENTORY
DRIVER = "1" * 64
EPOCH = "f" * 32
FENCE_ID = "fence-" + "a" * 32
REHEARSAL = "gf-" + "9" * 32
FINAL = "b" * 64
FINAL_COPY = "gf-" + "8" * 32
IDENTITY = ("request_id", "plan_digest", "source_uuid", "destination_uuid",
            "source_volume", "destination_volume", "fence_authority")
ADMISSION_FAILURES = {
    "expired-admission": "admission is stale",
    "foreign-admission": "not for these exact guests, disks and releases",
    "wrong-admission-key": "independent signature was not verified",
}
STAGE_FAILURES = {
    "wrong-key": "independent signature was not verified",
    "stale-stage": "stale, future or out-of-order independent witness",
    "wrong-chain": "unrelated independent stage",
    "foreign-stage": "unrelated independent stage",
}
CASES = ("complete", *STAGE_FAILURES, *ADMISSION_FAILURES)
ROWS = [
    dict(host=f"lab-{name}", uuid=str(UUID(int=n)), run="lab-authority",
         installation_id=name * 32, volume_id=str(UUID(int=n + 2)),
         image_digest="sha256:" + "1" * 64, backup_manifest_sha256="e" * 64,
         fence_authority=FENCE_ID, receipt_sha256=name * 64)
    for n, name in enumerate(("a", "b"), 1)
]


def now():
    return datetime.now(timezone.utc)


def put(path, data, mode):
    with path.open("xb") as stream:
        os.fchmod(stream.fileno(), mode)
        stream.write(data)


def openssl(*args):
    return subprocess.run([str(authority.OPENSSL), *args], capture_output=True,
                          stdin=subprocess.DEVNULL, check=True, timeout=5).stdout


def sign(raw, key):
    message = key.parent / "message"
    message.write_bytes(raw)
    return openssl("pkeyutl", "-sign", "-rawin", "-inkey", str(key), "-in", str(message))


def install_grant(case, key, wrong_key):
    for path in (authority.ADMISSION, authority.SIGNATURE):
        path.unlink(missing_ok=True)
    issued = now() - timedelta(seconds=120 if case == "expired-admission" else 0)
    endpoints = {name: {k: row[k] for k in authority.ROW}
                 for name, row in zip(("source", "destination"), ROWS)}
    if case == "foreign-admission":
        endpoints["destination"]["volume_id"] = str(UUID(int=999))
    raw = canonical(dict(kind="gfctl-disposable-cutover-admission-v1", epoch=EPOCH,
                         scope="dispatch-only-no-writer-rights", driver_sha256=DRIVER,
                         authority=FENCE_ID, controls=list(authority.GATES),
                         issued_at=issued.isoformat(), expires_at=(issued + timedelta(seconds=90)).isoformat(),
                         **endpoints))
    put(authority.ADMISSION, raw, 0o644)
    put(authority.SIGNATURE, sign(raw, wrong_key if case == "wrong-admission-key" else key), 0o644)


def attest(request, index, mode, key, wrong_key):
    installed = request["installed_restore"]
    obs = fence.baseline_gates(FINAL)[index]
    persistence = dict(storage_fence=fence.FENCE, delivery_fence=fence.FENCE)
    restored = dict(restore_event_sha256=installed.get("restore_event_sha256"))
    extras = (
        dict(source_receipt_sha256=request["source_receipt_sha256"],
             destination_receipt_sha256=request["destination_receipt_sha256"],
             hardware_fence_ready=True, restore_role_enrolled=True, rehearsal_backup_id=REHEARSAL),
        dict(**persistence, old_reboot_delivery=False),
        dict(backup_id=FINAL_COPY, snapshot="2" * 64, repository_id="3" * 64,
             captured_at=now().isoformat(), source_disk_uuid=str(UUID(int=5)), storage_vm_uuid=str(UUID(int=6)),
             storage_disk_uuid=str(UUID(int=7)), source_instance="4" * 32, source_disk_fenced=True,
             capture_source="physically-fenced-source", cold_snapshot_verified=True),
        dict(**installed, target_writable=False, target_delivery=False,
             selected_volume_is_staged_primary=True, app_private_smoke=True, outbox_held=True),
        dict(**persistence, reboot_delivery=False, old_boot_fenced=True),
        dict(**persistence, **restored, old_writable=False, old_delivery=False, old_boot_fenced=True,
             target_delivery=False),
        dict(**restored, old_delivery=False, old_boot_fenced=True, only_destination_has_writer_lease=True),
        dict(**restored, old_route_delivery=False, source_remains_physically_fenced=True, reboot_delivery=False,
             delivery_sink="isolated-receipt-only"),
    )
    obs.update(extras[index])
    doc = {k: request[k] for k in (*IDENTITY, "authority_epoch", "stage", "previous_evidence_sha256")}
    stamp = now()
    if index == 5 and mode == "stale-stage":
        stamp -= timedelta(seconds=45)
    if index == 5 and mode == "wrong-chain":
        doc["previous_evidence_sha256"] = "0" * 64
    if index == 5 and mode == "foreign-stage":
        doc["destination_volume"] = str(UUID(int=999))
    raw = canonical(dict(doc, observations=obs, observed_at=stamp.isoformat()))
    sig = sign(raw, wrong_key if index == 5 and mode == "wrong-key" else key)
    return raw, dict(record=b64encode(raw).decode(), signature=b64encode(sig).decode())


class FixtureRestore:
    """Provide deterministic restore-role replies to the real restore validators."""
    selection = None

    def call(self, verb, *, copy=None, request=None, pin=None, payload=None):
        a, b = ROWS
        if verb == "plan":
            selected = dict(source_host=a["host"], source_vm_uuid=a["uuid"], recovery_host=b["host"],
                            recovery_vm_uuid=b["uuid"], image_digest=a["image_digest"])
            if copy == FINAL_COPY:
                # The operator's retained stage-3 bytes contain the exact independently signed point.
                folder = next((ROOT / "host-evidence").iterdir())
                point = authority.unique_json((folder / (fence.STAGES[2] + ".json")).read_bytes())["observations"]
                selected.update({k: point[k] for k in ("snapshot", "repository_id", "source_disk_uuid",
                                "storage_disk_uuid", "storage_vm_uuid", "source_instance", "captured_at")})
                selected.update(backup_id=copy, manifest=FINAL)
                self.selection = selected
            plan = record("OperationPlan", id="lab-restore", host_id=b["host"], environment="lab",
                          action="offsite-restore", current={}, preconditions={}, risks=[], policy={}, consent={},
                          expires_at=(now() + timedelta(seconds=60)).isoformat(),
                          target=dict(host_id=b["host"], backup_id=copy, selection=selected,
                                      manifest=selected.get("manifest", b["backup_manifest_sha256"]),
                                      repository=selected.get("repository_id"),
                                      state="restore-selected-to-fresh-volume", component="independent-storage-recovery"))
            return dict(plan=plan, digest=digest(plan))
        op = "5" * 32
        if verb == "submit":
            assert copy == FINAL_COPY and digest(payload) == pin and self.selection
            self.request_id = request
            return dict(operation_id=op, request_id=request)
        assert verb == "show" and request == self.request_id
        result = dict(action="offsite-restore", backup=FINAL_COPY, snapshot=self.selection["snapshot"],
                      stage="VERIFIED", manifest=FINAL, private_volume="independent-" + op,
                      application_started=False, independent_lab_disk=True, bytes=1, files=1)
        event = dict(result=result, phase="succeeded", checkpoint="observed-effect", operation_id=op,
                     request_id=request)
        return dict(operation_id=op, request_id=request, terminal=True, state="SUCCEEDED", event=event)


def worker(case):
    assert os.geteuid() == UID
    with socket.socket(fileno=os.dup(0)) as conn:
        assert jobs.peer_uid(conn) == UID
        envelope = jobs.frame(conn, 65536, 5)
        plan = envelope["plan"]
        assert envelope == dict(protocol=1, request_id=case, inventory_directory=str(ROOT), plan=plan)
        adm = authority.read_admission(ROWS, DRIVER)
        pin = plan["consent"]["review_digest"]
        assert pin == review_digest(plan) and plan["target"]["controller"]["admission"] == adm
        folder = driver.new_run(ROOT, case)
        jobs.send(conn, dict(status="accepted", request_id=case, plan_digest=pin))
    try:
        result = driver.drive(ROOT, case, plan, FixtureRestore(), folder=folder)
    except (Blocked, Recovery) as exc:
        assert STAGE_FAILURES[case] in str(exc)
        fence.exclusive(folder / "failure.json", canonical(dict(request_id=case, plan_digest=pin,
                        state="RECOVERY_REQUIRED", unlocked=False, replayed=False)))
    else:
        assert case == "complete"
        jobs.finish(ROOT, plan, case, result)


def approval_cases(admission):
    fresh = plan_move("lab-a", "lab-b")
    fresh["current"]["vms"] = ROWS
    fresh["target"].update(source="lab-a", destination="lab-b",
                           controller=dict(admission=admission, driver_sha256=DRIVER))
    fresh["expires_at"] = admission["expires_at"]
    for rejected in ("wrong-digest", "expired-plan", "foreign-plan"):
        plan = deepcopy(fresh)
        if rejected == "expired-plan":
            plan["timestamp"] = (now() - timedelta(seconds=30)).isoformat()
            plan["expires_at"] = (now() - timedelta(seconds=1)).isoformat()
        if rejected == "foreign-plan":
            plan["current"]["vms"][1]["volume_id"] = str(UUID(int=999))
        pin = plan["consent"]["review_digest"] = review_digest(plan)
        try:
            check_approval(plan, fresh, "0" * 64 if rejected == "wrong-digest" else pin)
        except Blocked as exc:
            assert "approval does not match" in str(exc)
        else:
            raise AssertionError("unexpected approval success: " + rejected)
    fresh["consent"]["review_digest"] = review_digest(fresh)
    check_approval(fresh, fresh, fresh["consent"]["review_digest"])
    assert not (ROOT / "host-requests.sqlite").exists()


def operator(case):
    assert os.geteuid() == UID
    try:
        adm = authority.read_admission(ROWS, DRIVER)
    except Blocked as exc:
        assert ADMISSION_FAILURES[case] in str(exc)
        assert not (ROOT / "host-requests.sqlite").exists()
        return
    assert case not in ADMISSION_FAILURES
    if case == "complete":
        approval_cases(adm)
    plan = dict(action="migrate", timestamp=now().isoformat(), current=dict(vms=ROWS), consent={},
                target=dict(source="lab-a", destination="lab-b",
                            controller=dict(admission=adm, driver_sha256=DRIVER)))
    pin = review_digest(plan)
    plan["consent"]["review_digest"] = pin

    def run():
        return hosts.once(ROOT, case, pin, ("lab-a", "lab-b"), lambda: None,
                          lambda: jobs.dispatch(hosts.CUTOVER, ROOT, plan, case))

    if case == "complete":
        assert len(run()["checkpoints"]) == 8
        assert jobs.status(ROOT, case, "lab-a", "lab-b")["state"] == "VERIFIED_COMPLETED"
    else:
        try:
            run()
        except Recovery as exc:
            assert "system worker stopped with incomplete external proof" in str(exc.__cause__)
        else:
            raise AssertionError("unexpected dispatch success")
        status = jobs.status(ROOT, case, "lab-a", "lab-b")
        assert status["state"] == "RECOVERY_REQUIRED" and status["locked_hosts"] == ["lab-a", "lab-b"]
        assert status["last_local_intent"] == fence.STAGES[5] and not status["verified_checkpoints"]
        folder = ROOT / "host-evidence" / case
        assert not (folder / (fence.STAGES[5] + ".json")).exists()
        assert not (folder / (fence.STAGES[6] + ".intent.json")).exists()
        try:
            run()
        except Recovery as exc:
            assert "never replay" in str(exc)
        else:
            raise AssertionError("unexpected replay")


def process(role, case, stdin=subprocess.DEVNULL):
    return subprocess.Popen([sys.executable, "-I", "-S", "-B", __file__, role, case],
                            stdin=stdin, user=UID, group=UID, extra_groups=[], cwd="/run", umask=0o077)


def listen(path, stack):
    path.parent.mkdir(mode=0o755)
    sock = stack.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
    sock.bind(str(path))
    os.chown(path, 0, UID)
    path.chmod(0o660)
    sock.listen(4)
    return sock


def run_case(case, sel, key, wrong_key):
    ROOT.mkdir(mode=0o700)
    os.chown(ROOT, UID, UID)
    install_grant(case, key, wrong_key)
    child = process("operator", case)
    job = None
    actions = []
    hashes = []
    try:
        deadline = time.monotonic() + 30
        while child.poll() is None:
            assert time.monotonic() < deadline
            for entry, _ in sel.select(0.1):
                conn, _ = entry.fileobj.accept()
                with conn:
                    assert jobs.peer_uid(conn) == UID
                    if entry.data == "jobs":
                        assert job is None and case not in ADMISSION_FAILURES
                        job = process("worker", case, conn)
                    else:
                        index = len(actions)
                        request = jobs.frame(conn, 16384, 5)
                        assert request["request_id"] == case and request["scope"] == "disposable-two-vm"
                        assert request["stage"] == fence.STAGES[index] and request["action"] == fence.ACTIONS[index]
                        assert request["authority_epoch"] == EPOCH and request["fence_authority"] == FENCE_ID
                        assert request["admission_sha256"] == authority.sha(authority.ADMISSION.read_bytes())
                        assert request["previous_evidence_sha256"] == (hashes[-1] if hashes else None)
                        raw, answer = attest(request, index, case, key, wrong_key)
                        jobs.send(conn, answer)
                        actions.append(request["action"])
                        hashes.append(authority.sha(raw))
        assert child.returncode == 0
        count = 8 if case == "complete" else 0 if case in ADMISSION_FAILURES else 6
        assert actions == list(fence.ACTIONS[:count])
        assert job is None if count == 0 else job.wait(timeout=5) == 0
        return dict(case=case, outcome="verified-completed" if count == 8 else "refused",
                    actions=actions, verified_stage_count=8 if count == 8 else 0,
                    release_requested=fence.ACTIONS[6] in actions)
    finally:
        for proc in (child, job):
            if proc is not None and proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
        shutil.rmtree(ROOT)


def lab(candidate):
    assert os.getpid() == 1 and os.geteuid() == 0 and socket.gethostname() == "gfctl-authority"
    assert {name for _, name in socket.if_nameindex()} == {"lo"}
    assert all(not path.exists() for path in (ROOT, authority.POLICY, fence.ENDPOINT.parent, jobs.JOBS.parent))
    private = Path("/run/authority-private")
    private.mkdir(mode=0o700)
    key, wrong_key = private / "one", private / "two"
    for path in (key, wrong_key):
        openssl("genpkey", "-algorithm", "ED25519", "-out", str(path))
    authority.POLICY.mkdir(mode=0o755)
    put(authority.PUBLIC_KEY, openssl("pkey", "-in", str(key), "-pubout"), 0o644)
    with ExitStack() as stack:
        sel = stack.enter_context(selectors.DefaultSelector())
        sel.register(listen(fence.ENDPOINT, stack), selectors.EVENT_READ, "fence")
        sel.register(listen(jobs.JOBS, stack), selectors.EVENT_READ, "jobs")
        checks = [run_case(case, sel, key, wrong_key) for case in CASES]
    print(canonical(dict(candidate=candidate, evidence="linux-protected-signed-authority",
                         scope="synthetic restore, storage, network delivery and writer effects",
                         separate_root_authority=True, protected_policy=True, unix_peercred=True,
                         sealed_memfd_verification=True, approval_refusals=["wrong-digest","expired-plan","foreign-plan"],
                         cases=checks)).decode())


if __name__ == "__main__":
    if len(sys.argv) == 2:
        lab(sys.argv[1])
    else:
        {"operator": operator, "worker": worker}[sys.argv[1]](sys.argv[2])
