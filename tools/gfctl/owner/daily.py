#!/usr/bin/env python3
"""Single-owner ordinary release entry. Two trust contexts, never an installer or Deploy."""
import argparse
import configparser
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
         ("SSH_AUTH_SOCK","SSH_CONNECTION","SSH_CLIENT","SSH_TTY","WSL_INTEROP","GITHUB_ACTIONS","CI")),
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
    need(set(cfg) == {"builder","builder_socket","builder_root","clean_socket","clean_root","restore","reader_gid"}
         and type(cfg["reader_gid"]) is int and cfg["reader_gid"] > 0,
         "перевірте окремо встановлену конфігурацію видавця та приватну групу читача")
    for n in ("builder_socket", "clean_socket", "builder_root", "clean_root", "restore"):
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
    home = root / q["target"]; out = home / "material"; gid = cfg["reader_gid"]
    if os.path.lexists(home):
        # No retry of a partial build/import, nor reuse for a different before or CI attempt.
        anchor(home, 0, directory=True)
        for n in MEMBERS:
            anchor(out/n, 0)
        validate_material(out, capture_pin(out), q["before"], q["ci"])
        need(read(home/"ready.pin", 128) == (capture_pin(out)+"\n").encode("ascii"),
             "видавець має незавершений результат; повторно не виконано")
    else:
        home.mkdir(mode=0o700)
        request = home/"incumbent.json"; request.write_bytes(raw)
        invoke("prepare_canonical.py", "--tool", HERE/"stock-tool", "--incumbent", request,
               "--restored-dir", restore, "--baseline-compiled", before/"compiled-catalog.json", "--out", out,
               "--builder", cfg["builder"], "--builder-socket", cfg["builder_socket"], "--builder-root", cfg["builder_root"],
               "--clean-socket", cfg["clean_socket"], "--clean-root", cfg["clean_root"],
               stdout=sys.stderr, timeout=3600)
        pin = capture_pin(out); validate_material(out, pin, q["before"], q["ci"])
        # Expose only completed OCI/evidence to one previously configured local reader group.
        # Neither restored data nor signing keys are copied. Check the final marker last.
        for f in [*(out/n for n in MEMBERS), home/"material.publisher-observation.sha256"]:
            s = f.lstat(); need(stat.S_ISREG(s.st_mode) and s.st_nlink == 1 and s.st_uid == 0,
                               "небезпечний файл у результаті видавця")
            os.chown(f, 0, gid); f.chmod(0o440)
        for f in (out, home):
            os.chown(f, 0, gid); f.chmod(0o710)
        with (home/"ready.pin").open("xb") as f:
            os.fchown(f.fileno(), 0, gid); os.fchmod(f.fileno(), 0o440)
            f.write((pin+"\n").encode("ascii")); f.flush(); os.fsync(f.fileno())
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


def owner(config, *, status=False):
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
    # Save the pin received through the authenticated issuer channel, not a mutable adjacent copy.
    # Exclusive directory inside the private history; prevent starting again after an uncertain effect.
    consent = run/"issuer-review"
    need(not os.path.lexists(consent), "власник уже розпочинав підготовку цього SHA; status, без повтору ефектів")
    # A single local writer only; survives loss of this terminal. Do not clear an
    # uncertain attempt or substitute a new target for it. Server journals remain authoritative.
    with active.open("xb") as f:
        f.write(raw); f.flush(); os.fsync(f.fileno())
    consent.mkdir(mode=0o700)
    local_pin = consent/"observation.sha256"; local_pin.write_bytes((pin+"\n").encode("ascii"))
    print("Точний APP:", q["before"][:12], "→", q["target"][:12], "CI:", q["ci"],
          "\nП’ять окремих рішень власника: видавець → передача → імпорт → site → stage. Це не Deploy.", flush=True)
    try:
        invoke("daily-admission.py","prepare-release","--operator-console","--site",site,"--keys",home/"public-roles",
               "--evidence",out,"--observation-pin-file",local_pin,"--out",review)
    except subprocess.CalledProcessError as e:
        if e.returncode != 4:
            raise
        # The stock console uses 4 ONLY for an explicit publisher/transfer cancellation
        # before the first outward effect. Preserve any local signatures; never retry implicitly.
        need(read(active) == raw and not any(review.glob("intent-*.json")) and not (review/"image-import-result.json").exists(),
             "стан скасування невідомий: не повторюйте дію")
        history = home/"canceled"; history.mkdir(mode=0o700,exist_ok=True)
        archived = Path(tempfile.mkdtemp(prefix="before-transfer-",dir=history))/"local-review"
        run.rename(archived); active.unlink()
        print("Скасовано до першої передачі. Дані на сервері не змінювались. За потреби запустіть daily окремо.")
        raise SystemExit(4)
    ident = stage_result(q,review)
    need(read(active) == raw, "локальний ID активної операції змінився")
    active.unlink()  # only after the stock exact terminal pair and our bound readback
    print("Підготовку завершено; GF3 не розгорнуто. Stage", ident,
          "\nУ перевіреній SSH-сесії: gfctl-v2 → [11] → переглянути план і підтвердити.")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("action", choices=("daily","status","issuer"), nargs="?", default="daily")
    parser.add_argument("--config", type=Path, default=Path.home()/".gfctl-v2"/"daily.json")
    args = parser.parse_args()
    if os.name == "nt" and sys.stderr and not sys.stderr.isatty():
        sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    if args.action == "issuer":
        raw = sys.stdin.buffer.read(16385); need(0 < len(raw) <= 16384, "потрібен один bounded request на stdin")
        q = subject(raw); pin = issuer(raw)
        print(json.dumps({"before":q["before"],"target":q["target"],"ci":q["ci"],"observation_sha256":pin,"deploy_authorized":False}))
    else:
        owner(args.config, status=args.action=="status")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError, EOFError, subprocess.SubprocessError) as err:
        print("HOLD:", str(err) if type(err) == ValueError else type(err).__name__,
              "Жодного автоматичного повтору. Якщо етап уже починався, перевірте квитанцію/status.", file=sys.stderr)
        raise SystemExit(2)
