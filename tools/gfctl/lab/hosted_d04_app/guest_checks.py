"""Fixed native LAB admin witness; ordinary backup/verify remains stock CLI."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import sqlite3
import stat
import subprocess
import sys
import uuid
from contextlib import closing

LANE = "isolated-app-witness@1"
PRODUCT = "94176a04a8a8fa785c90e4ad8591cbc44bf850d3"
APP = "3da3c9d10177e75ceeb9508dcecfe7fd06049492"
OCI = "sha256:4c1b3242a7d09a785451ff86f10f7c2d7f03132a926e11e0309ad3da8e49456d"


def need(ok):
    if not ok:
        raise ValueError("unapproved native data witness")


PHASES = frozenset(("GRANT", "SEALED", "SIGNATURE", "MODE", "SOURCE_BINDING", "READY", "FIXTURE_ROOT",
                    "FIXTURE_NAME", "FIXTURE_PASSWORD", "FIXTURE_SEED", "TLS_PIN", "HEALTH", "AUTH",
                    "SEED", "CLAIM", "POST", "APP_READBACK", "COPY_READ", "EXPORT_CHUNK"))
_current_phase = "GRANT"


def phase(name):
    global _current_phase
    need(name in PHASES)
    _current_phase = name


def refusal(fault):
    kind = ("PERMISSION" if isinstance(fault, PermissionError) else
            "SUBPROCESS" if isinstance(fault, subprocess.SubprocessError) else
            "IO" if isinstance(fault, OSError) else "VERIFICATION")
    tag = "GFCTL_ENROLL_DATA_" + _current_phase + "_" + kind
    status = getattr(fault, "http_status", None)
    if type(status) is int and 100 <= status <= 599:
        tag += ":" + str(status)
    return tag


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def matches(p, s):
    return type(s) is str and re.fullmatch(p, s) is not None


def load_host():
    need(sys.platform == "linux" and os.geteuid() == 0 and not os.path.lexists("/opt/gf"))
    program = Path("/usr/libexec/gfctl-lab/installed_host.py")
    for p in (program, *program.parents):
        st = p.lstat()
        need(st.st_uid == 0 and not st.st_mode & 0o022 and
             (stat.S_ISDIR(st.st_mode) if p != program else stat.S_ISREG(st.st_mode) and st.st_nlink == 1))
    return runpy.run_path(str(program), run_name="gfctl_reviewed_host")


def check_grant(box):
    body, data, sig, admin = (box[k] for k in ("body", "grant", "signature", "admin"))
    need(all(type(b) is bytes and 0 < len(b) <= n for b,n in zip((body,data,sig,admin),(32768,4096,16384,32768))))
    phase("SEALED")
    h = load_host()
    m = h["guest"]()
    c = h["doc"](h["CONSOLE"])
    h["sealed"](m)
    h["enrolled_writer"](m)
    cid = h["c_id"](m)
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    expected = {"kind": LANE, "vm_uuid": m["vm_uuid"], "run_id": m["run_id"], "instance": m["instance"],
                "boot_id": boot, "release": APP, "image_digest": OCI, "container_id": cid,
                "enrollment_manifest_sha256": sha((h["MEDIA"] / h["MANIFEST"]).read_bytes()),
                "script_sha256": sha(body), "admin_sha256": sha(admin), "tool_sha": PRODUCT}
    signed = json.loads(data, object_pairs_hook=h["pairs"])
    if "portable_recipient" in signed:
        peer = signed["portable_recipient"]
        need(type(peer) is dict and set(peer) == {"vm_uuid","public_sha256"}
             and matches("[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}",peer["vm_uuid"])
             and peer["vm_uuid"] != m["vm_uuid"] and matches("[a-f0-9]{64}",peer["public_sha256"]))
        expected["portable_recipient"] = peer
    need(m["host_id"] == "lab-a" and m["scenario"] == "new" and m["release"] == APP and m["image_digest"] == OCI
         and c.get("r4_recovery_data_lane") == LANE and not c.get("r4_release_lane") and signed == expected)
    # Verify a separate destination/boot/code-bound signed opt-in with the
    # already-enrolled one-use publisher. No private key leaves the runner.
    phase("SIGNATURE")
    fds = []
    try:
        for b in (sig, data):
            fd = os.memfd_create("gfctl-disposable-grant", os.MFD_CLOEXEC)
            fds.append(fd)
            need(os.write(fd, b) == len(b))
            os.lseek(fd, 0, os.SEEK_SET)
        trust = h["TRUST"]
        got = subprocess.run(["/usr/bin/gpgv", "--homedir", str(trust), "--keyring", str(trust / "publisher.gpg"),
              "--status-fd", "1", *(f"/proc/self/fd/{fd}" for fd in fds)],
              pass_fds=fds, stdin=subprocess.DEVNULL, capture_output=True, timeout=12, env=h["ENV"], check=True)
        h["verified_signature"](got.stdout.decode("ascii"), m["signer"])
    finally:
        for fd in fds:
            os.close(fd)
    return h, expected


def prove_rows(db, report):
    need(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
         and not db.execute("PRAGMA foreign_key_check").fetchall()
         and db.execute('SELECT COUNT(*) FROM "__EFMigrationsHistory"').fetchone() == (90,))
    for which in ("seed", "new"):
        fact = report[which]
        rows = db.execute("SELECT title, gif_attachment_json FROM communication_message WHERE id=?", (fact["row_id"],)).fetchall()
        need(len(rows) == 1 and sha(rows[0][0].encode()) == fact["title_sha256"])
        image = {k.casefold(): v for k,v in json.loads(rows[0][1]).items()}
        need(fact["member"] == "communication-gifs/" + uuid.UUID(image["key"]).hex + ".gif"
             and fact["size"] == image["size"] and image["contenttype"] == "image/gif")


def inspect_copy(witness, host, grant, report, backup_id, pin, *, chunk=None):
    need(matches("gf-[0-9a-f]{32}", backup_id) and matches("[0-9a-f]{64}", pin))
    for k in ("vm_uuid", "run_id", "boot_id", "release", "image_digest", "container_id"):
        need(report[k] == grant[k])
    claim = host["doc"](host["BASE"] / grant["run_id"] / "r4-dr-app-witness-intent.json")
    need(claim == {k: grant[k] for k in ("run_id", "boot_id", "vm_uuid", "release")} |
         {"title_sha256": report["new"]["title_sha256"]})
    base = Path("/var/lib/gfctl-lab")
    vault = base / ("gfctl-lab-" + grant["instance"]) / "work" / "installed-vault" / backup_id
    import pwd
    owner = pwd.getpwnam("gfctl-runner").pw_uid
    for p in (vault, *tuple(x for x in vault.parents if x.is_relative_to(base) and x != base)):
        st = p.lstat()
        need(stat.S_ISDIR(st.st_mode) and st.st_uid == owner and stat.S_IMODE(st.st_mode) == 0o700 and p.resolve() == p)
    def member(name, limit):
        p = vault / name
        fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        with os.fdopen(fd, "rb") as file:
            st = os.fstat(file.fileno())
            need(stat.S_ISREG(st.st_mode) and st.st_uid == owner and st.st_nlink == 1
                 and stat.S_IMODE(st.st_mode) == 0o600 and 0 < st.st_size <= limit and p.resolve() == p)
            blob = file.read(limit + 1)
            need(len(blob) == st.st_size and os.path.samestat(p.lstat(), st))
        return p, blob
    _, manifest = member("manifest.json", 1 << 20)
    need(sha(manifest) == pin)
    doc = json.loads(manifest, object_pairs_hook=host["pairs"])
    need(doc.get("backup_id") == backup_id)
    witnessed = witness["verify_manifest"](doc, report)
    db, sqlite_bytes = member("SQLite.db", 16 << 20)
    db_entry = next(x for x in doc["files"] if x["name"] == "SQLite.db")
    need(len(sqlite_bytes) == db_entry["size"] and sha(sqlite_bytes) == db_entry["sha256"]
         and not any(os.path.lexists(db.with_name(db.name + suffix)) for suffix in ("-wal", "-shm", "-journal")))
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro&immutable=1", uri=True)) as sql:
        prove_rows(sql, report)
    blobs = {"manifest":manifest,"sqlite":sqlite_bytes}
    for k in ("seed", "new"):
        fact = report[k]
        _, gif = member(fact["member"], 3 << 20)
        need(len(gif) == fact["size"] and sha(gif) == fact["sha256"])
        blobs[k] = gif
    if chunk is not None:
        part, offset = chunk
        block = 46 << 10  # stays below stock qualification SSH's fixed 64 KiB response bound, including base64
        need(set(f["name"] for f in doc["files"]) == {"SQLite.db",report["seed"]["member"],report["new"]["member"]}
             and len(doc["files"]) == 3 and sum(map(len, blobs.values())) <= (5 << 20) + (128 << 10)
             and type(part) is str and part in blobs and type(offset) is int
             and 0 <= offset < len(blobs[part]) and offset % block == 0)
        data = blobs[part]
        return {"format":"gfctl-r4-d04-sealed-chunk/1","part":part,"offset":offset,"total":len(data),
                "bytes":base64.b64encode(data[offset:offset+block]).decode("ascii")}
    return {**witnessed, "verified_manifest": pin, "files": len(doc["files"]), "original_and_new_db_rows": True}


def main(box):
    phase("GRANT")
    h, g = check_grant(box)
    phase("MODE")
    witness = {"__name__": "reviewed_d04_app_witness"}
    exec(compile(box["body"], "source_app_witness.py", "exec"), witness)
    if box["mode"] == "write":
        need(set(box) == {"body", "grant", "signature", "admin", "mode"})
        witness["main"](g["run_id"], g["boot_id"], g["vm_uuid"], g["release"], phase=phase)
    else:
        expected = {"body", "grant", "signature", "admin", "mode", "report", "backup_id", "manifest_sha256"}
        if box["mode"] == "read-copy":
            need(set(box) == expected)
            phase("COPY_READ")
            part = None
        else:
            need(box["mode"] == "export-chunk" and "portable_recipient" in g
                 and set(box) == expected | {"part","offset"}
                 and box["part"] in ("manifest","sqlite","seed","new") and type(box["offset"]) is int)
            phase("EXPORT_CHUNK")
            part = (box["part"],box["offset"])
        print(json.dumps(inspect_copy(witness, h, g, box["report"], box["backup_id"], box["manifest_sha256"], chunk=part),
                         sort_keys=True))


if __name__ == "__main__":
    try:
        main(ENVELOPE)
    except Exception as fault:
        # Fixed category only; do not dump SQL values, credentials or shell command lines.
        print(refusal(fault), file=sys.stderr)
        raise SystemExit(3)
