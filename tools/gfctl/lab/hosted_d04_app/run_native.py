"""Pin stock native QEMU/issuer/bootstrap; add one LAB-only data stage."""
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import sys
import time
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
LAB = "d571ddd27ec9f6216f2840b6970cbb5b92ee861a"
PRODUCT = "94176a04a8a8fa785c90e4ad8591cbc44bf850d3"
APP = "3da3c9d10177e75ceeb9508dcecfe7fd06049492"
OCI = "sha256:4c1b3242a7d09a785451ff86f10f7c2d7f03132a926e11e0309ad3da8e49456d"
BRANCH = "refs/heads/codex/gf3-r4-lab-1221-a7"
CONTROLLER = "tools/gfctl/lab/hosted_guest_pilot/controller.py"
CONTROLLER_BLOB = "097227b9c62a8f87e289c42b865f26c25593c8e1"
LANE = "isolated-app-witness@1"
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
ID = r"[0-9a-f]{32}"
SUM = r"[0-9a-f]{64}"
BACKUP = "gf-" + ID
RUNNER_ROOT = Path("/home/runner/work/_temp")
SMALL_SYNTHETIC = {"manager-name": 512, "manager-password": 512, "fixture.json": 4096}
_host_stage = "LAUNCH"
_GUEST_PHASES = ("GRANT|SEALED|SIGNATURE|MODE|SOURCE_BINDING|READY|FIXTURE_ROOT|"
                 "FIXTURE_NAME|FIXTURE_PASSWORD|FIXTURE_SEED|TLS_PIN|HEALTH|AUTH|SEED|"
                 "CLAIM|POST|APP_READBACK|COPY_READ|EXPORT_CHUNK")
_GUEST_REFUSAL = re.compile(r"gfctl-lab fixed lab request failed [(]rc=3[)]: (GFCTL_ENROLL_DATA_(?:"
    + _GUEST_PHASES + r")_(?:PERMISSION|SUBPROCESS|IO|VERIFICATION)(?::[1-5][0-9]{2})?)")


def guest_refusal(fault):
    # Reuse q.ssh's vetted sentinel only. Never publish exception context, raw input,
    # command lines, API bodies or other output, even on an unknown failure.
    match = _GUEST_REFUSAL.fullmatch(str(fault)) if type(fault) is ValueError else None
    return match[1] if match else None


def need(v, msg):
    if not v:
        raise ValueError(msg)


def matches(regex, value):
    return type(value) is str and re.fullmatch(regex, value) is not None


def sha(data):
    return hashlib.sha256(data).hexdigest()


def raw(obj):
    return (json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n").encode()


def copy_fixture(source, destination):
    """Copy only pinned disposable inputs without serializing host hardlink counts to ISO."""
    root = RUNNER_ROOT
    uid = os.geteuid()
    limit = SMALL_SYNTHETIC.get(source.name)
    need(uid != 0 and Path(os.environ["RUNNER_TEMP"]) == root and root.resolve() == root
         and source.parent == root / "gf3-r3-hosted-input" and destination.parent == root / "gf3-r4-kvm" / "cd"
         and destination.name == source.name and limit is not None, "foreign synthetic fixture staging")
    for directory in (source.parent, destination.parent.parent, destination.parent):
        st = directory.lstat()
        need(directory.resolve() == directory and stat.S_ISDIR(st.st_mode) and st.st_uid == uid
             and stat.S_IMODE(st.st_mode) == 0o700, "untrusted fixture staging directory")

    def snapshot(st):
        return (st.st_dev, st.st_ino, st.st_mode, st.st_uid, st.st_nlink, st.st_size, st.st_mtime_ns, st.st_ctime_ns)

    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    with os.fdopen(os.open(source, flags), "rb") as file:
        st = os.fstat(file.fileno())
        need(stat.S_ISREG(st.st_mode) and st.st_uid == uid and st.st_nlink == 1
             and not st.st_mode & 0o022 and 0 < st.st_size <= limit, "untrusted small synthetic input")
        data = file.read(limit + 1)
        need(len(data) == st.st_size and snapshot(st) == snapshot(os.fstat(file.fileno()))
             == snapshot(source.lstat()), "synthetic input changed during read")
    fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o400)
    with os.fdopen(fd, "wb") as file:
        os.fchmod(file.fileno(), 0o400)
        file.write(data)
        file.flush()
        os.fsync(file.fileno())
    # No credential bytes or their hashes are exported. The independent stock
    # guest still verifies the readonly volume, trusted file metadata and fixture pin.
    with os.fdopen(os.open(destination, flags), "rb") as file:
        st = os.fstat(file.fileno())
        need(stat.S_ISREG(st.st_mode) and st.st_uid == uid and st.st_nlink == 1
             and stat.S_IMODE(st.st_mode) == 0o400 and st.st_size == len(data)
             and file.read(limit + 1) == data and snapshot(st) == snapshot(destination.lstat()),
             "single-link synthetic staging verification failed")


def splice(source):
    """Add bounded fixture staging and a fresh issuer flag to the isolated job.
    Input must be the exact stock Git blob; no checkout file is rewritten.
    """
    prefix = b"blob " + str(len(source)).encode() + b"\0"
    need(hashlib.sha1(prefix + source).hexdigest() == CONTROLLER_BLOB, "different native harness bytes")
    text = source.decode("utf-8")
    anchors = [
        ("        if src.is_dir():shutil.copytree(src,i/n)\n        else:os.link(src,i/n)\n",
         '        if n in ("manager-name","manager-password","fixture.json"):__d04_copy_fixture(src,i/n)\n'
         "        elif src.is_dir():shutil.copytree(src,i/n)\n        else:os.link(src,i/n)\n"),
        ('                ident=json.loads((state/\'identity.json\').read_bytes())\n',
         '                ident=json.loads((state/\'identity.json\').read_bytes())\n'
         '                __d04_enable(state,ident)\n'),
        ("                if not five:stages.append(('watch-over-two-ssh','watch-terminal.json'))\n",
         "                require(not five,'D04 cannot run on the other native matrices')\n"),
        ("                if five:\n                    shutil.copyfile(state/'native-slots.json',d/'native-slots.json')",
         "                __d04_stage(d,state,proof(b1))\n                return\n"
         "                if five:\n                    shutil.copyfile(state/'native-slots.json',d/'native-slots.json')"),
    ]
    for old, new in anchors:
        need(text.count(old) == 1, "native insertion anchor changed")
        text = text.replace(old, new)
    return text


def enable(state, identity):
    # Used only before stock assemble; additive to independently transferred console.
    expected = {"run", "volume_id", "installation_id", "instance", "signer", "operator_keys"}
    st = state.lstat()
    path = state / "identity.json"
    ps = path.lstat()
    need(state.parent == Path("/home/runner/work/_temp") and state.resolve() == state
         and state.name.startswith("gf3-r4-issuer-") and stat.S_ISDIR(st.st_mode)
         and st.st_uid == os.getuid() and stat.S_IMODE(st.st_mode) == 0o700
         and stat.S_ISREG(ps.st_mode) and ps.st_uid == os.getuid() and ps.st_nlink == 1
         and stat.S_IMODE(ps.st_mode) == 0o600 and set(identity) == expected
         and json.loads(path.read_bytes()) == identity
         and not any((state / p).exists() for p in ("media", "console.json", "installed.iso")),
         "already assembled, unapproved, or foreign issuer state")
    tmp = state / "identity-with-d04.tmp"
    with tmp.open("xb") as file:
        file.write(raw({**identity, "r4_recovery_data_lane": LANE}))
        file.flush()
        os.fsync(file.fileno())
    # Only the fresh ephemeral identity record owned by this exact runner.
    current = path.lstat()
    same = ("st_dev", "st_ino", "st_mode", "st_nlink", "st_uid", "st_size", "st_mtime_ns")
    need(all(getattr(current, k) == getattr(ps, k) for k in same), "fresh issuer identity changed")
    os.replace(tmp, path)
    directory = os.open(state, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def verify_install(c, m, f, proof, terminal):
    run, boot, vm, instance = c["run"], f["boot_id"], proof["vm_uuid"], c["instance"]
    need(matches(ID, run) and matches(ID, instance) and matches(UUID, boot) and matches(UUID, vm)
         and c.get("r4_recovery_data_lane") == LANE and not c.get("r4_release_lane")
         and proof.get("boot_id") == boot and m["boot_id"] == boot and m["vm_uuid"] == vm
         and m.get("tool_sha") == PRODUCT and m.get("app_sha") == APP and m["oci_platform_digest"] == OCI
         and matches(SUM, m.get("manifest_sha256")) and matches(SUM, m.get("wheel_sha256"))
         and terminal.get("run_id") == run and terminal.get("installation_id") == c["installation_id"]
         and terminal.get("volume_id") == c["volume_id"] and terminal.get("image_digest") == OCI
         and terminal.get("status") == "installed" and terminal.get("host_id") == "lab-a"
         and terminal.get("private_healthy") is True and terminal.get("proxy_healthy") is True
         and matches(SUM, terminal.get("approved_plan_sha256")) and matches(SUM, terminal.get("container_id")),
         "not the same exact terminal installed synthetic A")
    return run, boot, vm, instance


def get_job(client, checkpoint, want, rid, clock=time.monotonic, delay=time.sleep):
    rc, p = client(["backup", "create"])
    plan = p.get("plan", {})
    selected = plan.get("target", {}).get("source_identity", {})
    need(rc == 0 and p.get("mode") == "plan-only" and matches(SUM, p.get("digest"))
         and p["digest"] == sha(raw(plan).rstrip(b"\n")) and plan.get("action") == "backup"
         and plan.get("host_id") == "lab-a" and all(selected.get(k) == v for k, v in want.items()),
         "no exact independently bound backup plan, no submission")
    checkpoint({"plan_sha256": p["digest"], "request_id": rid})
    rc, yes = client(["backup", "create", "--request-id", rid, "--confirm", p["digest"]], raw(p))
    op = yes.get("operation_id")
    need(rc == 0 and matches(ID, op), "no acknowledged backup job, do not replay")
    end = clock() + 210
    while clock() < end:
        rc, last = client(["ops", "show", op])
        need(rc in (0, 7) and last.get("request_id") == rid and last.get("operation_id") == op,
             "backup attachment unavailable, do not replay")
        if last.get("terminal") or last.get("state") in {"FAILED_NO_EFFECT", "RECOVERY_REQUIRED", "RECONCILED"}:
            break
        delay(2)
    else:
        raise ValueError("backup still unverified, do not replay")
    need(rc == 0 and last.get("terminal") is True and last.get("state") == "SUCCEEDED"
         and last["event"].get("boot_id") == want["boot_id"], "no successful durable backup receipt")
    out = last["event"]["result"]
    bid, pin = out.get("backup"), out.get("manifest_digest")
    need(matches(BACKUP, bid) and matches(SUM, pin) and out.get("stage") == "CREATED"
         and out.get("full_media") is True and out.get("offsite") is False and out.get("restore_tested") is False,
         "unexpected backup proof")
    rc, verified = client(["backup", "verify", bid])
    need(rc == 0 and verified.get("backup") == bid and verified.get("verified_manifest") == pin
         and verified.get("restore_tested") is False and type(verified.get("files")) is int and verified["files"] >= 3,
         "stock verifier did not re-read the exact sealed full copy")
    return bid, pin, op, p["digest"], verified["files"]


def prepare_portable(cwd):
    """No new data path without explicit, privately supplied disposable B custody."""
    flag = os.environ.get("GFCTL_D04_PORTABLE")
    if flag is None:
        return None
    need(flag == "1", "unknown portable LAB request")
    sys.path.insert(0, str(cwd / "product/tools/gfctl"))
    sys.path.insert(0, str(HERE))
    import portable_handoff as handoff
    import hosted_delivery as delivery
    from gfctl.core.backup_fs import private
    selection = delivery.authorizing_checkout(Path(os.environ["GITHUB_WORKSPACE"])/"lane", cwd/"product")
    need(selection is not None, "no current one-shot owner publication authorization")
    data,intent=selection
    inputs = private(RUNNER_ROOT / "gf3-r4-d04-portable-input", True)
    need(set(p.name for p in inputs.iterdir()) == {"recipient.json","recipient.pem","restic-test","arm-receipt.json"},
         "incomplete staged public B enrollment or arm receipt")
    armed = json.loads(handoff.read_limited(private(inputs/"arm-receipt.json"),4096),object_pairs_hook=handoff.pairs)
    need(armed == {"format":delivery.READY,"product_sha":PRODUCT,"head_sha":os.environ["GITHUB_SHA"],
                   "run_id":os.environ["GITHUB_RUN_ID"],"attempt":1,"approval":delivery.APPROVAL,
                   "intent_sha256":sha(data["intent.json"]),"public_sha256":intent["recipient_pem_sha256"],
                   "b_custody_receipt_sha256":intent["b_custody_receipt_sha256"],"expires_utc":intent["expires_utc"]},
         "current receipt differs from the one-shot owner approval")
    binary = inputs / "restic-test"
    handoff.binary_pin(binary)
    public = handoff.read_limited(inputs / "recipient.pem", 16384)
    pub_binding = handoff.read_limited(inputs/"recipient.json",4096)
    need(public==data["recipient.pem"] and pub_binding==data["recipient.json"],"different staged B public input")
    binding = json.loads(pub_binding,object_pairs_hook=handoff.pairs)
    handoff.recipient(public, binding)
    dirs = tuple(RUNNER_ROOT / n for n in ("gf3-r4-d04-portable-work","gf3-r4-d04-portable-transport","gf3-r4-d04-portable-escrow"))
    need(not any(os.path.lexists(p) for p in dirs), "portable LAB run already started")
    return handoff,binary,public,binding,dirs


def stage(job, state, observed, *, portable=None):
    global _host_stage
    _host_stage = "QMP_READBACK"
    # The pinned stock qualification module itself revalidates the QMP,
    # exact media, issuer, checkout, target identities and pinned SSH.
    import kvm_installed_qualification as q
    a = SimpleNamespace(state=state, qmp_proof=job / "host-proof.json", guest_facts=job / "volume-facts.json")
    s, proof, f, c, media = q.original(a)
    need(observed["vm_uuid"] == proof["vm_uuid"] and observed["boot_id"] == proof["boot_id"]
         and observed["disks"] == proof["disks"], "QMP did not confirm the same VM and disks after stock bootstrap")
    _host_stage = "INSTALLED_RECEIPT"
    installed = q.m.readj(s / "bootstrap-terminal.json")
    run, boot, vm, instance = verify_install(c, media, f, proof, installed)
    expectation = {"boot_id": boot, "vm_uuid": vm, "run_id": run, "release": APP, "image_digest": OCI,
                   "container_id": installed["container_id"]}
    body = (HERE / "source_app_witness.py").read_bytes()
    admin = (HERE / "guest_checks.py").read_bytes()
    need(0 < len(body) <= 32768 and 0 < len(admin) <= 32768, "unbounded guest witness")
    grant = {**expectation, "kind": LANE, "instance": instance, "script_sha256": sha(body),
             "admin_sha256": sha(admin), "enrollment_manifest_sha256": media["manifest_sha256"],
             "tool_sha": PRODUCT}
    if portable is not None:
        _,_,_,binding,_ = portable
        need(binding["vm_uuid"] != vm,"same source and recovery guest")
        # No export-chunk authority exists on the default source-only run.
        grant["portable_recipient"] = {"vm_uuid":binding["vm_uuid"],"public_sha256":binding["public_sha256"]}
    _host_stage = "SIGNED_GRANT"
    q.m.put(s / "d04-data-started.json", raw({"run": run, "boot": boot, "may_have_posted": True}))
    private_grant = s / "d04-grant.json"
    signature = s / "d04-grant.json.sig"
    q.m.put(private_grant, raw(grant))
    q.m.keytool(s, "--local-user", c["signer"], "--digest-algo", "SHA256",
               "--detach-sign", "--output", signature, private_grant)
    sig = signature.read_bytes()
    # Only facts, public signed authorization, and source code cross this fixed
    # already-authenticated local admin SSH. Manager inputs stay on readonly GF3TEST.
    def guest(mode, **extra):
        payload = ("ENVELOPE = " + repr({"grant": raw(grant), "signature": sig, "body": body, "admin": admin, "mode": mode, **extra})
                   + "\nexec(compile(ENVELOPE['admin'], '<d04-admin>', 'exec'))\n").encode("utf-8")
        return json.loads(q.ssh(proof, s, "gfctl-lab", "sudo -n /usr/bin/python3 -IB -", stdin=payload, timeout=160))
    start = time.monotonic()
    _host_stage = "SOURCE_SSH"
    report = guest("write")
    _host_stage = "SOURCE_RECEIPT"
    need(all(report.get(k) == v for k, v in expectation.items()) and report.get("format") == "gfctl-lab-application-data-witness/1"
         and report.get("seed_unchanged") is True and report.get("one_confirmed_business_post") is True
         and report.get("application_readback") is True, "application did not independently confirm the exact witness")
    posted = time.monotonic()
    def client(words, blob=None):
        need(all(matches(r"[a-z0-9-]{1,80}", w) for w in words), "unmanaged local CLI token")
        cmd = "LC_ALL=C /usr/local/bin/gfctl-v2 --json " + " ".join(map(shlex.quote, words))
        ans = q.ssh(proof, s, "gfctl-backup-operator", cmd + "; rc=$?; printf '\\nGFCTL_RC:%s\\n' \"$rc\"", stdin=blob, timeout=55)
        doc, sep, n = ans.rpartition(b"\nGFCTL_RC:")
        need(sep and re.fullmatch(rb"[0-9]{1,3}\n", n), "not an authenticated installed CLI response")
        return int(n), json.loads(doc)
    rid = "native-d04-full-" + run
    want = {k: expectation[k] for k in ("boot_id", "run_id", "release", "image_digest", "container_id")}
    want.update({k: f[k] for k in ("db_device", "db_inode", "mount_device", "mount_inode") if k in f})
    # Backup source vocabulary is mount_device/inode; independently attested VM uses volume_device/inode.
    want.update(mount_device=f["volume_device"], mount_inode=f["volume_inode"])
    _host_stage = "BACKUP"
    bid, pin, op, plan_pin, count = get_job(client, lambda claim: q.m.put(s / "d04-backup-send.json", raw(claim)), want, rid)
    _host_stage = "COPY_SSH"
    read = guest("read-copy", report=report, backup_id=bid, manifest_sha256=pin)
    _host_stage = "FINAL_RECEIPT"
    need(read.get("verified_manifest") == pin and read.get("backup_id") == bid and read.get("files") == count
         and read.get("original_and_new_db_rows") is True and read.get("witness_media_verified") == 2,
         "independent sealed media or SQLite readback missing")
    out = {"format": "gfctl-r4-native-d04-source/1", "tool_sha": PRODUCT, "harness_sha": LAB,
           "app_sha": APP, "oci_platform_digest": OCI, "wheel_sha256": media["wheel_sha256"],
           "enrollment_manifest_sha256": media["manifest_sha256"], "lane_signature_verified": True,
           "vm_uuid": vm, "boot_id": boot, "synthetic_run_id": run, "app_post_count": 1,
           "auth_http_get_and_seed_unchanged": True, "local_full_dr_backup": True, "independent_sqlite_and_gif_readback": True,
           "backup_operation_id": op, "backup_manifest_sha256": pin, "backup_plan_sha256": plan_pin,
           "files_in_sealed_copy": count, "witness_media_sha256": [report[key]["sha256"] for key in ("seed", "new")],
           "app_post_readback_s": round(posted-start, 3), "backup_verify_readback_s": round(time.monotonic()-posted, 3),
           "restic_upload": False, "external_fault_domain": False, "restore": False, "release_eligible": False}
    scope = Path(os.environ["RUNNER_TEMP"]) / "gf3-r4-d04-data"
    scope.mkdir(mode=0o700)
    q.m.put(scope / "native-data-receipt.json", raw(out))
    print("GFCTL_R4_NATIVE_D04_SOURCE: one actual GF3 marker/GIF, stock installed full backup and independent readback", flush=True)
    if portable is not None:
        _host_stage = "PORTABLE_HANDOFF"
        handoff,binary,public,binding,dirs = portable
        for directory in dirs:
            directory.mkdir(mode=0o700)
        source = {"tool_sha":PRODUCT,"app_sha":APP,"image_digest":OCI,"vm_uuid":vm,"boot_id":boot,
                  "synthetic_run_id":run,"enrollment_manifest_sha256":media["manifest_sha256"],
                  "backup_id":bid,"manifest_sha256":pin,
                  "media":{k:{f:report[k][f] for f in ("member","size","sha256")} for k in ("seed","new")}}
        def pull(part, offset):
            return guest("export-chunk", report=report, backup_id=bid, manifest_sha256=pin, part=part, offset=offset)
        evidence = handoff.build(*dirs,binary,public,binding,source,pull)
        q.m.put(scope / "portable-handoff-proof.json", raw(evidence))
        print("GFCTL_R4_NATIVE_D04_PORTABLE: encrypted synthetic handoff only; no external transfer or restoration", flush=True)


def main():
    need(sys.platform == "linux" and os.geteuid() != 0 and os.environ.get("GITHUB_REPOSITORY") == "OlehProtsun/GF3"
         and os.environ.get("GITHUB_REF") == BRANCH and os.environ.get("GITHUB_ACTIONS") == "true"
         and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted" and not Path("/opt/gf").exists()
         and os.environ.get("GITHUB_WORKFLOW_REF") == "OlehProtsun/GF3/.github/workflows/r4-d04-native-app-backup.yml@" + BRANCH
         and os.environ.get("GF3_NATIVE_TOOL_SOURCE") == PRODUCT and not os.environ.get("GF3_FIVE_RELEASES")
         and sys.argv[1:] == ["--mode", "installed-a"], "dedicated GitHub LAB lane required")
    cwd = Path.cwd()
    def git(work, *argv):
        return subprocess.check_output(["git", "-C", str(work), *argv], timeout=30)
    need(git(cwd, "rev-parse", "HEAD").decode().strip() == LAB
         and git(cwd / "product", "rev-parse", "HEAD").decode().strip() == PRODUCT
         and not git(cwd, "status", "--porcelain", "--untracked-files=all", "--", "tools/gfctl/lab/hosted_guest_pilot",
                     "tools/gfctl/lab/hosted_clean_r3", "deploy/bootstrap")
         and not git(cwd / "product", "status", "--porcelain", "--untracked-files=all", "--", "tools/gfctl", "deploy/bootstrap"),
         "untested stock harness or product drift")
    parent = cwd / CONTROLLER
    source = git(cwd, "show", LAB + ":" + CONTROLLER)
    need(source == parent.read_bytes(), "pinned stock controller is not the raw checkout")
    sys.path.insert(0, str(cwd / "product/tools/gfctl/lab"))
    portable = prepare_portable(cwd)
    def data_stage(job, state, observed):
        return stage(job, state, observed, portable=portable)
    exec(compile(splice(source), str(parent), "exec"),
         {"__name__": "__main__", "__file__": str(parent), "__d04_enable": enable, "__d04_stage": data_stage,
          "__d04_copy_fixture": copy_fixture})


if __name__ == "__main__":
    try:
        main()
    except Exception as fault:
        # Never echo credential-bearing argv/guest input or raw authority records.
        print("GFCTL_R4_NATIVE_D04_REFUSED", _host_stage, type(fault).__name__,
              guest_refusal(fault) if _host_stage in {"SOURCE_SSH", "COPY_SSH", "PORTABLE_HANDOFF"} else None, file=sys.stderr)
        raise SystemExit(3)
