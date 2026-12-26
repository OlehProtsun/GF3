#!/usr/bin/env python3
"""Single-owner ordinary release entry. Two trust contexts, never an installer or Deploy."""
import argparse
import configparser
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
GUEST = Path("/var/lib/gfctl-owner-publisher")
ISSUER = "/opt/gfctl-owner/OWNER/daily.py"
GUEST_CONFIG = Path("/etc/gfctl-owner-publisher.json")
MAINTENANCE_SHA256 = "318b96620fa41a22a83a8ea10f857a09fedae710f202067ceeb22feb8c7c0c28"
FIRST_SOURCE = "1a8d5da3f2a1e874bba2a8e59232fee01cec880f"
MEMBERS = ("compiled-catalog.json", "baseline-compiled-catalog.json", "image.json", "image.oci.tar",
           "installed-oci-config.json", "installed-oci-manifest.json", "canonical-ci.json", "publisher-observation.json")


def need(ok, message):
    if not ok:
        raise ValueError(message)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def pairs(rows):
    d = dict(rows)
    need(len(d) == len(rows), "повторне поле JSON")
    return d


def unpack(raw):
    d = json.loads(raw, object_pairs_hook=pairs)
    need(type(d) is dict, "очікується JSON-об’єкт")
    return d


def read(path, limit=65536):
    s = path.lstat()
    need(stat.S_ISREG(s.st_mode) and not path.is_symlink() and s.st_nlink == 1 and 0 < s.st_size <= limit,
         "потрібен звичайний обмежений файл")
    with path.open("rb") as f:
        need(os.path.samestat(s, os.fstat(f.fileno())), "підмінений вхід")
        raw = f.read(limit + 1)
    now = path.lstat()
    need(os.path.samestat(s, now) and len(raw) == now.st_size == s.st_size and s.st_mtime_ns == now.st_mtime_ns,
         "вхід змінився під час читання")
    return raw


def hexid(v, n):
    return isinstance(v, str) and re.fullmatch(r"[a-f0-9]{%s}" % n, v) and v != "0"*n


def subject(raw, fresh=True):
    q = unpack(raw)
    need(q.get("kind") == "gf3-daily-site-incumbent/1" and q.get("scope") == "read-only-before-publisher-consent"
         and q.get("owner") == "v2" and all(hexid(q.get(k), 40) for k in ("before", "target"))
         and q["before"] != FIRST_SOURCE and q["before"] != q["target"] and hexid(q.get("machine_sha256"), 64)
         and isinstance(q.get("ci"), dict) and set(q["ci"]) == {"run", "attempt"}
         and all(type(v) is int and v > 0 for v in q["ci"].values())
         and type(q.get("observed_utc")) is int and (not fresh or 0 <= time.time()-q["observed_utc"] <= 180),
         "невідомий або прострочений запит; потрібне нове штатне спостереження")
    return q


def anchor(path, uid, *, directory=False):
    """Privileged holder only; no symlink or writable-by-other ancestor."""
    need(path.is_absolute() and path.resolve(strict=True) == path, "неоднозначний системний шлях")
    for p in (path, *path.parents):
        st = p.lstat()
        need(st.st_uid == uid and not st.st_mode & 0o022 and
             (p != path or directory) == stat.S_ISDIR(st.st_mode), "незахищений шлях видавця")
    return path


def invoke(script, *args, **kw):
    """No shell, arbitrary command/config hooks or generated responses to a terminal."""
    return subprocess.run([sys.executable, "-ISB", str(HERE / script), *map(str, args)], check=True, **kw)


def validate_material(folder, pin, before=None, run=None):
    raw = read(folder / "publisher-observation.json", 8 << 20)
    o = unpack(raw)
    ci = unpack(read(folder / "canonical-ci.json"))
    need(hexid(pin, 64) and digest(raw) == pin and o.get("kind") == "gf3-publisher-observation/1"
         and o.get("scope") == ci.get("scope") == "publisher-canonical"
         and o.get("canonical_push_verified") is ci.get("canonical_push_verified") is True
         and ci.get("kind") == "gf3-publisher-ci-subject/1" and ci.get("repository") == "OlehProtsun/GF3"
         and ci.get("branch") == "PROD2" and ci.get("event") == "push"
         and o.get("target") == ci.get("target") == folder.parent.name and hexid(o["target"], 40)
         and (before is None or o.get("before") == before)
         and all(type(ci.get(k)) is int and ci[k] > 0 for k in ("run_id", "attempt"))
         and (run is None or {"run":ci["run_id"], "attempt":ci["attempt"]} == run)
         and digest(read(folder / "canonical-ci.json")) == o.get("canonical_ci_sha256")
         and digest(read(folder / "compiled-catalog.json", 16 << 20)) == o.get("compiled_sha256"),
         "issuer, попередній EF, SHA або спроба CI не збігаються; не готуйте Deploy")
    return o


def capture_pin(folder):
    return read(folder.parent / "material.publisher-observation.sha256", 128).decode("ascii").strip()


def issuer(raw):
    """Installed only in the independently prepared, keyless local Linux publisher."""
    need(sys.platform == "linux" and os.getuid() == os.geteuid() == 0 and
         socket.gethostname().split(".")[0].lower() != "gf-prod-01" and not any(os.environ.get(k) for k in
         ("SSH_AUTH_SOCK","SSH_CONNECTION","SSH_CLIENT","SSH_TTY","WSL_INTEROP","GITHUB_ACTIONS","CI","GITHUB_RUN_ID","RUNNER_ENVIRONMENT","GF3_BRIDGE_LAB","DOCKER_HOST","DOCKER_CONTEXT")),
         "потрібен окремий локальний Linux-видавець без ключів та agent forwarding")
    if "microsoft" in Path("/proc/sys/kernel/osrelease").read_text().lower():
        conf = configparser.ConfigParser(); conf.read(anchor(Path("/etc/wsl.conf"), 0))
        need(not conf.getboolean("interop", "enabled", fallback=True) and
             not conf.getboolean("automount", "enabled", fallback=True) and "drvfs" not in Path("/proc/self/mountinfo").read_text()
             and not any(p.read_text().startswith("enabled") for p in Path("/proc/sys/fs/binfmt_misc").glob("WSLInterop*")),
             "WSL-видавець не ізольовано від Windows; не запускаю підготовку")
    anchor(HERE, 0, directory=True)
    for n in ("daily.py", "prepare_canonical.py", "publisher_image.py"):
        anchor(HERE/n, 0)
    cfg = unpack(read(anchor(GUEST_CONFIG, 0)))
    need(set(cfg) == {"builder","builder_socket","builder_root","receiver","restore","reader_gid"} and cfg["receiver"]=="per-request-private-v1"
         and type(cfg["reader_gid"]) is int and cfg["reader_gid"] > 0,
         "перевірте окремо встановлену конфігурацію видавця та приватну групу читача")
    for n in ("builder_socket", "builder_root", "restore"):
        need(isinstance(cfg[n], str) and Path(cfg[n]).is_absolute(), "потрібні точні локальні шляхи")
    q = subject(raw); root = anchor(GUEST/"releases", 0, directory=True)
    before = root / q["before"] / "material"
    anchor(before, 0, directory=True)
    validate_material(before, capture_pin(before))
    # A previous published catalog alone is not a restore. Check the actual manifest and data
    # of the commissioned, offline restored copy using the exact frozen APP verifier.
    checker = anchor(HERE/"stock-tool/deploy/security/gf3_maintenance.py", 0)
    source = read(checker, 1 << 20)
    need(digest(source) == MAINTENANCE_SHA256, "невідомий валідатор запасної копії")
    restore = Path(cfg["restore"]); need(restore.resolve(strict=True) == restore and restore.is_dir()
        and str(restore) != "/data" and not str(restore).startswith(("/var/lib/docker/","/opt/gf/","/data/")),
        "потрібна ізольована відновлена копія, не робочий том")
    ns = {"__name__":"gf3_frozen_maintenance", "__file__":str(checker)}
    exec(compile(source, str(checker), "exec"), ns)
    try:
        ns["verify_backup_bundle"](restore)
    except ns["MaintenanceError"]:
        raise ValueError("не пройдено перевірку SQLite/GIF/backup-manifest у відновленій копії") from None
    # Serialize both issuer processes and the separately running child. A parent crash cannot
    # race finalization against an in-flight child that inherited this same open-file-description.
    import fcntl
    fd=os.open(root,os.O_DIRECTORY|os.O_NOFOLLOW|os.O_RDONLY)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        return issue_locked(q,raw,root,before,restore,cfg,fd)
    finally:os.close(fd)


def issue_locked(q,raw,root,before,restore,cfg,fd):
    home=root/q["target"];out=home/"material";gid=cfg["reader_gid"]
    if not os.path.lexists(home):
        # Do not publish even an empty target directory before validation. Only the child, at
        # the boundary immediately preceding build_once, is allowed to create the claim.
        with tempfile.TemporaryDirectory(prefix="request-",dir=GUEST) as td:
            request=Path(td)/"incumbent.json";request.write_bytes(raw)
            invoke("prepare_canonical.py","--tool",HERE/"stock-tool","--incumbent",request,
                   "--restored-dir",restore,"--baseline-compiled",before/"compiled-catalog.json","--out",out,
                   "--builder",cfg["builder"],"--builder-socket",cfg["builder_socket"],"--builder-root",cfg["builder_root"],
                   "--owner-managed-receiver",stdout=sys.stderr,timeout=3600,pass_fds=(fd,),
                   env={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","HOME":"/root","LANG":"C.UTF-8","LC_ALL":"C"})
    # Missing/partial build or final observation: no retry, do not delete the claim. Complete
    # pinned bytes after clean receiver teardown may be finalized without building or importing again.
    anchor(home,0,directory=True);anchor(out,0,directory=True)
    for n in MEMBERS:anchor(out/n,0)
    anchor(home/"material.publisher-observation.sha256",0)
    pin=capture_pin(out);validate_material(out,pin,q["before"],q["ci"])
    if not os.path.lexists(home/"ready.pin"):
        retirement=unpack(read(anchor(home/"receiver-retired.json",0)))
        need(retirement=={"kind":"gf3-owner-qualification-closed/1","target":q["target"],"before":q["before"],"ci":q["ci"],
            "observation_sha256":pin,"receiver_retired":True,"site_effects":False} and
            retirement["receiver_retired"] is True and retirement["site_effects"] is False,"немає квитанції завершення приватного receiver")
        for f in [*(out/n for n in MEMBERS),home/"material.publisher-observation.sha256"]:
            s=f.lstat();need(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and s.st_uid==0,"небезпечний файл у результаті видавця")
            os.chown(f,0,gid);f.chmod(0o440)
        for f in (out,home):os.chown(f,0,gid);f.chmod(0o710)
        with (home/"ready.pin").open("xb") as f:
            os.fchown(f.fileno(),0,gid);os.fchmod(f.fileno(),0o440);f.write((pin+"\n").encode("ascii"));f.flush();os.fsync(f.fileno())
    anchor(home/"ready.pin",0)
    need(read(home/"ready.pin",128)==(pin+"\n").encode("ascii"),"видавець не підтвердив результат; без повтору")
    return capture_pin(out)


def owner_terminal():
    need(sys.stdin.isatty() and sys.stdout.isatty() and not any(os.environ.get(k) for k in
         ("SSH_CONNECTION","SSH_CLIENT","SSH_TTY","GITHUB_ACTIONS","CI")) and
         socket.gethostname().split(".")[0].lower() != "gf-prod-01",
         "запустіть у локальному інтерактивному терміналі власника, не на сервері або в CI")
    if os.name == "nt":
        import ctypes
        need(not ctypes.windll.shell32.IsUserAnAdmin(), "не запускайте під адміністратором")
    else:
        need(os.getuid() == os.geteuid() != 0, "не запускайте під root/sudo")


def publisher_view(policy):
    mode = policy.get("publisher")
    if set(policy) == {"publisher","results"} and mode == "split" and os.name == "posix":
        return anchor(Path(policy["results"]), 0, directory=True), None
    if set(policy) == {"publisher","distribution"} and mode == "wsl2" and os.name == "nt":
        import ctypes
        distro = policy["distribution"]
        need(isinstance(distro, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,62}", distro)
             and not distro.casefold().startswith("docker-desktop"),
             "невідомий дистрибутив WSL")
        buf = ctypes.create_unicode_buffer(32768)
        n = ctypes.windll.kernel32.GetSystemDirectoryW(buf, len(buf)); need(0 < n < len(buf), "Windows System32 недоступний")
        wsl = Path(buf.value)/"wsl.exe"; need(wsl.is_file(), "потрібні погоджені WSL2 і локальний видавець")
        listed = subprocess.run([str(wsl), "--list", "--quiet"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=15, check=True).stdout
        need(len(listed) <= 8192, "невідомий список WSL")
        names = listed.decode("utf-16-le" if b"\0" in listed else "utf-8-sig").lstrip("\ufeff").splitlines()
        need(distro in names, "погоджений окремий WSL-видавець не зареєстрований; до сервера не зверталися")
        return Path("//wsl.localhost/"+distro+"/var/lib/gfctl-owner-publisher/releases"), [
            str(wsl), "--distribution", distro, "--user", "root", "--cd", "/", "--exec",
            "/usr/bin/python3", "-ISB", ISSUER, "issuer"]
    raise ValueError("невідомий режим видавця для цього ПК; потрібен підготовлений локальний WSL2 або split на Linux")


def stage_result(q, review):
    approval = unpack(read(review/"stage/stage-approval.json"))
    result = unpack(read(review/"stage/stage-result.json"))
    status = unpack(read(review/"stage/stage-status.json"))
    profile = unpack(read(review/"site/profile.json"))
    files = ("qualification.json", "qualification.json.sig", "profile.json", "profile.json.sig")
    signed_pair = {n:digest(read(review/"site"/n)) for n in files}
    need(approval.get("next") == result.get("installed_pair") == signed_pair and
         result.get("installation_grants_other_than_profile") is False,
         "стадійовано не той підписаний комплект")
    need(approval.get("request") == result.get("request") == status.get("request") and hexid(status.get("request"),32)
         and all(rec.get("target") == q["target"] for rec in (approval, result, status, profile))
         and approval.get("machine_sha256") == profile.get("machine_sha256") == q["machine_sha256"]
         and approval.get("ci") == q["ci"] and profile.get("before") == q["before"]
         and type(profile.get("expires")) is int and profile["expires"] > time.time()
         and result.get("kind") == "gf3-daily-stage-result/1" and result.get("deployment_performed") is False
         and result.get("approval_sha256") == digest(read(review/"stage/stage-approval.json"))
         and status.get("kind") == "gf3-daily-stage-status/1" and status.get("state") == "EXACT_COMPLETED_CURRENT_PAIR"
         and status.get("pending") is False and status.get("ready") is status.get("completed_receipt") is True
         and status.get("pair") == "exact-new" and status.get("deployment_performed") is False,
         "немає точного свіжого terminal readback; НЕ виконуйте [11], не повторюйте apply")
    return status["request"]


def owner(config, *, status=False, reconcile=False):
    owner_terminal()
    home = config.absolute().parent
    need(home.resolve(strict=True) == home and not str(home).startswith(("//", "\\\\")),
         "налаштування власника мають бути на локальному приватному диску")
    if os.name != "nt":
        need(home.stat().st_uid == os.getuid() and not home.stat().st_mode & 0o077 and
             config.lstat().st_uid == os.getuid() and not config.lstat().st_mode & 0o022,
             "домашній каталог gfctl має бути приватний (0700); конфігурація тільки власника")
    policy = unpack(read(config)); site = home/"site.json"; enrolled = unpack(read(site))
    need(set(enrolled) == {"host","machine_sha256"} and hexid(enrolled["machine_sha256"],64), "не встановлено site identity")
    current = home/"last-request.json"
    active = home/"active-admission.json"
    if status:return owner_session(home,site,enrolled,current,active,policy,status=True,reconcile=False)
    # Compare-and-retire is never raced by another normal/reconcile launcher on this PC.
    # A terminated child may only release a no-transfer exit or exact terminal receipt, not an intent.
    with session_lock(home):return owner_session(home,site,enrolled,current,active,policy,status=False,reconcile=reconcile)


@contextlib.contextmanager
def session_lock(home):
    name=home/"daily-session.lock"
    fd=os.open(name,os.O_CREAT|os.O_RDWR|getattr(os,"O_NOFOLLOW",0)|getattr(os,"O_BINARY",0),0o600)
    try:
        st=os.fstat(fd);need(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and not name.is_symlink() and
             os.path.samestat(name.lstat(),st) and (os.name=="nt" or (st.st_uid==os.getuid() and not st.st_mode&0o077)),
             "неоднозначний локальний замок; HOLD")
        if os.name=="nt":
            import msvcrt
            os.lseek(fd,0,os.SEEK_SET);msvcrt.locking(fd,msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield
    finally:os.close(fd)


def expected_no_transfer(raw,q):
    return {"kind":"gf3-owner-no-transfer-exit/1","subject_sha256":digest(raw),"target":q["target"],
            "machine_sha256":q["machine_sha256"],"any_outward_effect":False}


def sync_dirs(*paths):
    # POSIX directory entries, not just file data, must be durable before an outward operation.
    # Windows uses a non-replacing write-through move for the global active marker.
    if os.name!="nt":
        for path in paths:
            fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            try:os.fsync(fd)
            finally:os.close(fd)


def write_review_pin(run,pin):
    # Inert, distinct, retained local review only. A partial write is not a request or a lock.
    # Never replace or treat a pre-existing, legacy fixed review as safe after a crash.
    need(not os.path.lexists(run/"issuer-review"),"наявний старий розгляд; HOLD, не повторюйте ефекти")
    review=Path(tempfile.mkdtemp(prefix="issuer-review-",dir=run));out=review/"observation.sha256"
    raw=(pin+"\n").encode("ascii")
    with out.open("xb") as f:f.write(raw);f.flush();os.fsync(f.fileno())
    need(read(out,128)==raw,"пошкоджено локальний pin; підготовку не запускали")
    sync_dirs(review,run,run.parent,run.parent.parent)
    return out


def publish_active(active,raw):
    # This function is called inside the exclusive owner session as the last action before spawn.
    # Prepared file is complete, private and durable before its name can become globally active.
    fd,tmp=tempfile.mkstemp(prefix=".admission-",suffix=".pending",dir=active.parent);tmp=Path(tmp)
    ident=os.fstat(fd);published=False
    def owned(path):return os.path.lexists(path) and os.path.samestat(path.lstat(),ident)
    try:
        with os.fdopen(fd,"wb") as f:f.write(raw);f.flush();os.fsync(f.fileno())
        need(read(tmp,16384)==raw,"не вдалося підтвердити локальний запит")
        if os.name=="nt":
            import ctypes
            from ctypes import wintypes as w
            k=ctypes.WinDLL("kernel32.dll",use_last_error=True,winmode=0x800)
            k.MoveFileExW.argtypes=[w.LPCWSTR,w.LPCWSTR,w.DWORD];k.MoveFileExW.restype=w.BOOL
            if not k.MoveFileExW(str(tmp),str(active),0x8):raise OSError("не вдалося ексклюзивно записати active")
            published=True
        else:
            os.link(tmp,active,follow_symlinks=False);published=True;tmp.unlink()
        sync_dirs(active.parent)
        need(owned(active) and read(active,16384)==raw,"невідома локальна активна операція; HOLD")
    except BaseException:
        # Positive local knowledge: the child cannot have been invoked by this call. Never retire
        # a pre-existing/concurrent/different file. An unrepairable filesystem itself remains HOLD.
        try:
            if published and owned(active):active.unlink();sync_dirs(active.parent)
        finally:
            if owned(tmp):tmp.unlink()
        raise


def close_active(active,raw):
    need(read(active,16384)==raw,"локальний активний запит змінився; HOLD")
    active.unlink();sync_dirs(active.parent)


def local_record(file,doc):
    raw=(json.dumps(doc,sort_keys=True,separators=(",",":"),allow_nan=False)+"\n").encode("ascii")
    # Fail closed on partial/local unknown. Re-running reconciliation may confirm a previously written exact record.
    if os.path.lexists(file):need(read(file)==raw,"інша квитанція завершення; HOLD");return
    with file.open("xb") as f:f.write(raw);f.flush();os.fsync(f.fileno())
    if os.name!="nt":
        fd=os.open(file.parent,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(fd)
        finally:os.close(fd)


def retire_pretransfer(home,run,active,q,raw):
    history=home/"closed-before-transfer";history.mkdir(mode=0o700,exist_ok=True)
    need(history==history.resolve(strict=True),"неоднозначний архів; HOLD")
    base=history/digest(raw);src=run if os.path.lexists(run) else base
    need(src.resolve(strict=True)==src and not (src==run and os.path.lexists(base)),"неоднозначна локальна історія; HOLD")
    review=src/"admission"
    proof=unpack(read(review/"no-transfer-exit.json"))
    need(proof==expected_no_transfer(raw,q) and proof.get("any_outward_effect") is False and not any(
         os.path.lexists(review/n) for n in ("intent-transfer.json","intent-import.json","intent-stage.json","image-import-result.json","stage-issued.json","stage")),
         "немає позитивної квитанції зупинки до передачі; без повтору")
    need(read(active)==raw,"локальний запит змінився")
    if src==run:run.rename(base)
    sync_dirs(history,run.parent,home)
    close_active(active,raw)
    print("Підтверджено вихід до першої передачі; локальну історію збережено. Тільки нова команда daily почне новий розгляд.")


def reconcile_only(home,enrolled,active):
    raw=read(active);q=subject(raw,fresh=False);run=home/"runs"/q["target"];review=run/"admission"
    need(q["machine_sha256"]==enrolled["machine_sha256"],"ідентичність хоста змінилася")
    if os.path.lexists(review/"no-transfer-exit.json") or os.path.lexists(home/"closed-before-transfer"/digest(raw)):
        return retire_pretransfer(home,run,active,q,raw)
    # All other paths require a real ID-bound positive terminal from the authenticated site now.
    # No remote effect/signature/approval is reissued. A partial import/transfer or missing receipt is not enough.
    intent=unpack(read(review/"intent-stage.json"));rid=intent.get("identity");prof=unpack(read(review/"site/profile.json"))
    issued_raw=read(review/"stage-issued.json");plan=unpack(issued_raw)
    pair={n:digest(read(review/"site"/n)) for n in ("qualification.json","qualification.json.sig","profile.json","profile.json.sig")}
    need(hexid(rid,32) and intent=={"kind":"stage","target":q["target"],"identity":rid,"state":"intent-not-a-receipt"} and
         plan.get("request")==rid and plan.get("next")==pair and plan.get("ci")==q["ci"] and
         plan.get("kind")=="gf3-single-host-daily-site-stage-v1/1" and plan.get("scope")=="stage-four-startup-documents-only;no-deploy" and
         type(q.get("generation")) is int and q["generation"]>0 and hexid(q.get("review"),64) and isinstance(q.get("boot"),str) and
         all(k in q and k in prof and plan.get(k)==prof[k]==q[k] for k in ("before","target","machine_sha256","owner","boot","generation","review")) and
         type(prof.get("expires")) is int and prof["expires"]>time.time(),"план/хост/покоління/пара не збігаються; HOLD")
    ans=invoke("daily-admission.py","stage-status","--host",enrolled["host"],"--machine-sha256",enrolled["machine_sha256"],
               "--keys",home/"public-roles","--profile",review/"site","--request",rid,stdout=subprocess.PIPE,timeout=420).stdout
    need(isinstance(ans,bytes) and 0<len(ans)<=16384,"відсутній обмежений stage-status")
    answer=unpack(ans);terminal={"kind":"gf3-daily-stage-result/1","request":rid,"target":q["target"],"approval_sha256":digest(issued_raw),
        "installed_pair":pair,"deployment_performed":False,"installation_grants_other_than_profile":False}
    need(answer=={"kind":"gf3-daily-stage-status/1","request":rid,"target":q["target"],"state":"EXACT_COMPLETED_CURRENT_PAIR",
        "ready":True,"pending":False,"completed_receipt":True,"pair":"exact-new","deployment_performed":False,"terminal":terminal} and
        all(type(answer[k]) is bool for k in ("ready","pending","completed_receipt","deployment_performed")) and
        all(type(answer["terminal"][k]) is bool for k in ("deployment_performed","installation_grants_other_than_profile")) and
        read(active)==raw and read(review/"stage-issued.json")==issued_raw and prof["expires"]>time.time(),
        "відсутнє точне поточне підтвердження; active залишено, не повторюйте apply")
    local_record(review/"reconciled-terminal.json",{"kind":"gf3-owner-reconciled-stage/1","subject_sha256":digest(raw),"readback":answer})
    close_active(active,raw);print("Незалежно перечитано точну квитанцію stage; локальну операцію закрито. Deploy не виконувався. [11] окремо перевірить стан і план.")


def owner_session(home,site,enrolled,current,active,policy,*,status,reconcile):
    if reconcile:return reconcile_only(home,enrolled,active)
    if status:
        q = subject(read(active if os.path.lexists(active) else current), fresh=False); review = home/"runs"/q["target"]/"admission"
        need(q["machine_sha256"] == enrolled["machine_sha256"], "ідентичність хоста змінилася")
        if not (review/"site").is_dir():
            for kind in ("transfer", "import"):
                f = review/("intent-"+kind+".json")
                if f.is_file():
                    item = unpack(read(f))
                    if item.get("target") == q["target"] and hexid(item.get("identity"),64):
                        print(kind, "exact ID:", item["identity"], "(намір, НЕ квитанція)")
            raise ValueError("немає підписаного site profile для stage-status; потрібен readback за ID, не повторюйте transfer/import")
        args = ["stage-status","--host",enrolled["host"],"--machine-sha256",enrolled["machine_sha256"],
                "--keys",home/"public-roles","--profile",review/"site"]
        ap = review/"stage/stage-approval.json"
        if ap.is_file():
            request = unpack(read(ap)).get("request"); need(hexid(request,32), "невідомий ID stage")
            args += ["--request",request]
        elif (review/"intent-stage.json").is_file():
            intent = unpack(read(review/"intent-stage.json"))
            need(intent.get("kind") == "stage" and intent.get("target") == q["target"] and hexid(intent.get("identity"),32), "неоднозначний stage intent")
            args += ["--request",intent["identity"]]
        invoke("daily-admission.py", *args)
        return
    need(not os.path.lexists(active), "попередня операція не має закритого readback; спочатку status, не auto-replay")
    root, bridge = publisher_view(policy)
    with tempfile.TemporaryDirectory(prefix="request-", dir=home) as tmp:
        request = Path(tmp)/"incumbent.json"
        invoke("daily-admission.py", "publisher-request","--site",site,"--out",request)
        raw = read(request,16384); q = subject(raw)
        need(q["machine_sha256"] == enrolled["machine_sha256"], "невідомий хост видавця")
        run = home/"runs"/q["target"]; run.mkdir(mode=0o700,parents=True,exist_ok=True)
        need(run == run.resolve(strict=True), "неоднозначний каталог попередньої операції")
        review = run/"admission"
        need(not os.path.lexists(review), "для цього target вже починали підпис/передачу; виконайте status, не auto-replay")
        # Pointer to a READ-ONLY observation, never to a grant, key, build or effect request.
        os.replace(request, current)
    out = root/q["target"]/"material"
    if bridge is not None:
        # Fixed system WSL program, fixed root-owned guest entry; stdin is the bounded observation only.
        # No shell, WSLENV, agent or signing credentials are passed into the publisher.
        env = {k:v for k,v in os.environ.items() if k.upper() in ("SYSTEMROOT","WINDIR","SYSTEMDRIVE","LOCALAPPDATA","USERPROFILE","TEMP","TMP")}
        w = subprocess.run(bridge, input=raw, stdout=subprocess.PIPE, timeout=3650, env=env, check=True)
        proof = unpack(w.stdout)
        need(set(proof) == {"observation_sha256","target","ci","before","deploy_authorized"} and
             proof["target"] == q["target"] and proof["before"] == q["before"] and proof["ci"] == q["ci"]
             and proof["deploy_authorized"] is False, "одержано не той результат від локального видавця")
        pin = proof["observation_sha256"]
    else:
        if not os.path.lexists(out.parent/"ready.pin"):
            raise ValueError("свіжий last-request.json готовий. Запустіть issuer на ізольованому видавці; потім ще раз daily. Нічого не передано.")
        for p in (out, out.parent/"ready.pin", out.parent/"material.publisher-observation.sha256",
                  out/"publisher-observation.json", out/"compiled-catalog.json", out/"canonical-ci.json"):
            anchor(p, 0, directory=(p == out))
        pin = read(out.parent/"ready.pin",128).decode("ascii").strip()
    need(hexid(pin,64) and capture_pin(out) == pin, "не підтверджено pin справжнього publisher result")
    validate_material(out,pin,q["before"],q["ci"])
    # Keep the authenticated pin evidence local. No global claim exists for pin/console/dir errors.
    local_pin=write_review_pin(run,pin)
    print("Точний APP:", q["before"][:12], "→", q["target"][:12], "CI:", q["ci"],
          "\nП’ять окремих рішень власника: видавець → передача → імпорт → site → stage. Це не Deploy.", flush=True)
    args=("daily-admission.py","prepare-release","--operator-console","--site",site,"--keys",home/"public-roles",
          "--evidence",out,"--observation-pin-file",local_pin,"--out",review,"--active-observation",active)
    publish_active(active,raw)
    try:
        invoke(*args)
    except subprocess.CalledProcessError as e:
        if e.returncode != 4:
            raise
        # The stock console uses 4 ONLY for an explicit publisher/transfer cancellation
        # before the first outward effect. Preserve any local signatures; never retry implicitly.
        need(read(active) == raw and not any(review.glob("intent-*.json")) and not (review/"image-import-result.json").exists(),
             "стан скасування невідомий: не повторюйте дію")
        history = home/"canceled"; history.mkdir(mode=0o700,exist_ok=True)
        archived = Path(tempfile.mkdtemp(prefix="before-transfer-",dir=history))/"local-review"
        run.rename(archived);sync_dirs(archived.parent,history,run.parent,home);close_active(active,raw)
        print("Скасовано до першої передачі. Дані на сервері не змінювались. За потреби запустіть daily окремо.")
        raise SystemExit(4)
    ident = stage_result(q,review)
    need(read(active) == raw, "локальний ID активної операції змінився")
    close_active(active,raw)  # only after the stock exact terminal pair and our bound readback
    print("Підготовку завершено; GF3 не розгорнуто. Stage", ident,
          "\nУ перевіреній SSH-сесії: gfctl-v2 → [11] → переглянути план і підтвердити.")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("action", choices=("daily","status","reconcile","issuer"), nargs="?", default="daily")
    parser.add_argument("--config", type=Path, default=Path.home()/".gfctl-v2"/"daily.json")
    args = parser.parse_args()
    if os.name == "nt" and sys.stderr and not sys.stderr.isatty():
        sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    if args.action == "issuer":
        raw = sys.stdin.buffer.read(16385); need(0 < len(raw) <= 16384, "потрібен один bounded request на stdin")
        q = subject(raw); pin = issuer(raw)
        print(json.dumps({"before":q["before"],"target":q["target"],"ci":q["ci"],"observation_sha256":pin,"deploy_authorized":False}))
    else:
        owner(args.config, status=args.action=="status",reconcile=args.action=="reconcile")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError, EOFError, subprocess.SubprocessError) as err:
        print("HOLD:", str(err) if type(err) == ValueError else type(err).__name__,
              "Жодного автоматичного повтору. Якщо етап уже починався, перевірте квитанцію/status.", file=sys.stderr)
        raise SystemExit(2)
