"""Opt-in native LAB-A witness: one real GF3 communication + GIF, never a seed edit.

Invoke only in an independently enrolled new disposable A, after the installed
writer is healthy, and before the installed full-dr capture. The future split
harness must stage this reviewed file and opt in via its root-owned console
record. No provider, VM, fixture, SQL, GFCTL or application settings change here.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import runpy
import ssl
import struct
import sys
import uuid

HEX32 = r"[0-9a-f]{32}"
HEX40 = r"[0-9a-f]{40}"
HEX64 = r"[0-9a-f]{64}"
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
LANE = "isolated-app-witness@1"
FIXTURE = Path("/run/gf3-evening-media")
BODY = "Disposable GF3 recovery evidence"
LIST = "/api/communications"
LOOP = b"\x21\xff\x0bNETSCAPE2.0\x03\x01\x00\x00\x00"
MAX_RESPONSE = 3 << 20


class Refused(ValueError):
    def __init__(self, reason, *, http_status=None):
        super().__init__(reason)
        self.http_status = http_status


def need(ok, reason):
    if not ok:
        raise Refused(reason)


def matches(pattern, value):
    return type(value) is str and re.fullmatch(pattern, value) is not None


def sha(data):
    return hashlib.sha256(data).hexdigest()


def pairs(items):
    values = dict(items)
    need(len(values) == len(items), "duplicate JSON field")
    return values


def gif_bytes(run):
    """Two deterministic, distinct 16x16 GIF89a frames; no external media/deps."""
    need(matches(HEX32, run), "wrong lab run")
    bits = [x >> i & 1 for x in hashlib.sha256(bytes.fromhex(run)).digest() for i in range(8)]
    def frame(flip):
        # A clear code before each two-color pixel keeps codes exactly three bits.
        codes = [item for bit in bits for item in (4, bit ^ flip)] + [5]
        packed = sum(code << (3 * i) for i, code in enumerate(codes)).to_bytes((len(codes) * 3 + 7) // 8, "little")
        assert len(packed) < 256
        control = b"\x21\xf9\x04\x04\x08\x00\x00\x00"
        image = b"\x2c" + struct.pack("<HHHHB", 0, 0, 16, 16, 0)
        return control + image + bytes((2, len(packed))) + packed + b"\x00"
    header = b"GIF89a" + struct.pack("<HHBBB", 16, 16, 0x80, 0, 0) + b"\x11\x2f\x57\xed\xf4\xff"
    frames = frame(0) + frame(1) + b"\x3b"
    # GF3 NormalizeGif inserts its loop extension before preserving these frames.
    return header + frames, header + LOOP + frames


def multipart(run, now):
    need(now.utcoffset() == timedelta(0), "UTC clock required")
    upload, stored = gif_bytes(run)
    boundary = "gfctl-r4-d04-" + run
    title = "GF3-LAB-DR-" + run
    parts = {"Title": title, "Body": BODY,
             "VisibleFromUtc": (now - timedelta(minutes=1)).isoformat(),
             "DeadlineAtUtc": (now + timedelta(days=1)).isoformat()}
    data = b"".join((f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n'
                     f"{value}\r\n").encode("ascii") for key, value in parts.items())
    data += (f'--{boundary}\r\nContent-Disposition: form-data; name="File"; filename="gf3-lab.gif"\r\n'
             "Content-Type: image/gif\r\n\r\n").encode("ascii") + upload + f"\r\n--{boundary}--\r\n".encode("ascii")
    return title, f"multipart/form-data; boundary={boundary}", data, stored


def https(ca_pem):
    """Fixed HTTPS, verification required, no redirect, proxy/env or caller host."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_verify_locations(cadata=ca_pem)
    def call(method, route, *, body=None, media=None, token=None):
        headers = {"Host": "localhost", "Connection": "close"}
        if token is not None:
            need(matches(r"[A-Za-z0-9._~-]{1,10000}", token), "invalid private session token")
            headers["Authorization"] = "Bearer " + token
        if media is not None:
            headers["Content-Type"] = media
        conn = http.client.HTTPSConnection("127.0.0.1", 18443, timeout=12, context=ctx)
        try:
            conn.request(method, route, body=body, headers=headers)
            response = conn.getresponse()
            raw = response.read(MAX_RESPONSE + 1)
            if response.status != 200:
                raise Refused("private app request did not confirm", http_status=response.status)
            need(0 < len(raw) <= MAX_RESPONSE, "private app response size not admitted")
            kind = response.getheader("Content-Type", "").partition(";")[0].strip().lower()
            return kind, raw
        finally:
            conn.close()
    return call


def json_api(call, method, route, *, payload=None, token=None, body=None, media=None):
    if payload is not None:
        body, media = json.dumps(payload, separators=(",", ":")).encode(), "application/json"
    kind, response = call(method, route, body=body, media=media, token=token)
    need(kind == "application/json", "unexpected JSON response")
    return json.loads(response, object_pairs_hook=pairs)


def auth_token(call, credentials):
    logged = json_api(call, "POST", "/api/auth/login", payload=credentials)
    def session(response, mode=None):
        user = response["session"]
        need(user.get("role") == "manager" and user.get("isSystemManager") is False
             and (mode is None or user.get("workspaceMode") == mode)
             and matches(r"[A-Za-z0-9._~-]{1,10000}", response.get("accessToken")), "fixture manager not authorized")
        return response["accessToken"]
    return session(json_api(call, "POST", "/api/auth/manager-mode", payload={"mode": "pc"}, token=session(logged)), "pc")


def gif_record(row):
    att = row["gif"]
    need(type(row.get("id")) is int and row["id"] > 0 and type(row.get("title")) is str
         and type(row.get("body")) is str and matches(UUID, att.get("key"))
         and int(uuid.UUID(att["key"])) != 0 and att.get("contentType") == "image/gif"
         and type(att.get("size")) is int and 0 < att["size"] <= MAX_RESPONSE, "invalid GF3 GIF metadata")
    return row["id"], row["title"], row["body"], att["key"], att["size"]


def gif_read(call, token, info):
    msg, _, _, key, size = info
    kind, raw = call("GET", f"{LIST}/{msg}/gif/{key}", token=token)
    need(kind == "image/gif" and len(raw) == size and raw[:6] in (b"GIF87a", b"GIF89a"), "invalid served GF3 GIF")
    return raw


def api_witness(call, claim, credentials, run, seed_sha, *, utc=lambda: datetime.now(timezone.utc), phase=lambda _: None):
    """Claim the single mutation before POST. Caller supplies only guarded local transport."""
    title, media, upload, normalized = multipart(run, utc())
    need(matches(HEX64, seed_sha), "fixture seed hash required")
    phase("HEALTH")
    need(json_api(call, "GET", "/api/health") == {"status": "ok", "canConnect": True}, "GF3/SQLite not healthy")
    phase("AUTH")
    token = auth_token(call, credentials)
    phase("SEED")
    before = json_api(call, "GET", LIST, token=token)
    need(type(before) is list and all(type(r) is dict and r.get("title") != title for r in before),
         "duplicate or invalid pre-existing marker")
    seeded = [gif_record(row) for row in before if row.get("gif")]
    need(len(seeded) == 1, "exact original seeded GIF required")
    seed, = seeded
    need(sha(gif_read(call, token, seed)) == seed_sha, "original seed does not match fixture")
    # Exclusive durable claim precedes the only business POST. Never replay if
    # the network receipt is lost. No PUT/DELETE and no retry on ambiguity.
    phase("CLAIM")
    claim({"run_id": run, "title_sha256": sha(title.encode("ascii"))})
    phase("POST")
    created = gif_record(json_api(call, "POST", LIST + "/with-gif", token=token, body=upload, media=media))
    need(created[0] != seed[0] and created[1:3] == (title, BODY) and created[3] != seed[3],
         "new coordinate not independently assigned")
    phase("APP_READBACK")
    after = json_api(call, "GET", LIST, token=token)
    need(type(after) is list and all(type(r) is dict for r in after), "invalid independent GF3 readback")
    selected = [gif_record(r) for r in after if r.get("title") == title or r.get("id") in (seed[0], created[0])]
    need(len(selected) == 2 and seed in selected and created in selected, "seed changed or new marker absent/duplicated")
    got = gif_read(call, token, created)
    need(got == normalized and sha(gif_read(call, token, seed)) == seed_sha, "stored GIF bytes differ or seed changed")
    def media_evidence(rec, digest):
        return {"row_id": rec[0], "title_sha256": sha(rec[1].encode()),
                "member": "communication-gifs/" + uuid.UUID(rec[3]).hex + ".gif",
                "size": rec[4], "sha256": digest}
    return {"readback_at": utc().isoformat(), "new": media_evidence(created, sha(got)),
            "seed": media_evidence(seed, seed_sha), "one_confirmed_business_post": True,
            "seed_unchanged": True, "application_readback": True}


def verify_manifest(doc, receipt):
    """After the stock sealed-manifest verifier, ensure the app witnesses are included."""
    def stamp(value):
        t = datetime.fromisoformat(value.replace("Z", "+00:00"))
        need(t.utcoffset() == timedelta(0), "capture clock is not UTC")
        return t
    need(doc.get("kind") == "BackupManifest" and doc.get("schema_version") == 2
         and doc.get("backup_type") == "full-dr" and matches("gf-" + HEX32, doc.get("backup_id"))
         and stamp(doc["captured_at"]) >= stamp(receipt["readback_at"]), "not a full capture after app readback")
    compatibility = doc["compatibility"]
    need(compatibility.get("release") == receipt["release"] and compatibility.get("image_digest") == receipt["image_digest"],
         "capture belongs to a different workload")
    entries = doc["files"]
    need(type(entries) is list and 3 <= len(entries) <= 100000, "invalid manifest inventory")
    found = {f["name"]: f for f in entries}
    need(len(found) == len(entries), "duplicate manifest member")
    need(type(found.get("SQLite.db", {}).get("size")) is int and found["SQLite.db"]["size"] > 0
         and found["SQLite.db"].get("mode") == "0600" and matches(HEX64, found["SQLite.db"].get("sha256")),
         "missing sealed SQLite member")
    need(receipt["new"]["member"] != receipt["seed"]["member"], "ambiguous media coordinate")
    for value in (receipt["new"], receipt["seed"]):
        name = value["member"]
        need(matches("communication-gifs/" + HEX32 + r"\.gif", name) and type(value["size"]) is int
             and value["size"] > 0 and matches(HEX64, value["sha256"])
             and found.get(name) == {"name": name, "size": value["size"], "sha256": value["sha256"], "mode": "0600"},
             "captured media does not match application readback")
    return {"backup_id": doc["backup_id"], "witness_media_verified": 2, "fresh_full_dr": True}


def main(run, boot, vm, release, *, phase=lambda _: None):
    phase("SOURCE_BINDING")
    need(sys.platform == "linux" and os.geteuid() == 0 and not os.path.lexists("/opt/gf")
         and matches(HEX32, run) and matches(UUID, boot) and matches(UUID, vm)
         and matches(HEX40, release), "native disposable source only")
    program = Path("/usr/libexec/gfctl-lab/installed_host.py")
    # Reuse the installed signed-VM admission rather than duplicating or weakening it.
    import stat
    for p in (program, *program.parents):
        st = p.lstat()
        need(st.st_uid == 0 and not st.st_mode & 0o022 and
             (stat.S_ISDIR(st.st_mode) if p != program else stat.S_ISREG(st.st_mode) and st.st_nlink == 1),
             "untrusted installed verifier")
    host = runpy.run_path(str(program), run_name="gfctl_witness_host")
    m = host["guest"]()
    c = host["doc"](host["CONSOLE"])
    need((m["host_id"], m["scenario"], m["run_id"], m["vm_uuid"], m["release"]) == ("lab-a", "new", run, vm, release)
         and c.get("r4_recovery_data_lane") == LANE
         and Path("/proc/sys/kernel/random/boot_id").read_text().strip() == boot
         and not os.path.lexists(host["ETC"] / "release-active.json"), "wrong signed source, boot, or opt-in")
    host["enrolled_writer"](m)
    phase("READY")
    # Stock cli() prints the receipt and returns an exit code; main() returns
    # the same checked receipt, without polluting the signed witness stdout.
    ready = host["main"](["ready"])
    need(type(ready) is dict and ready.get("status") == "installed" and ready.get("private_healthy") is True
         and ready.get("proxy_healthy") is True and ready.get("run_id") == run, "source not installed or healthy")
    phase("FIXTURE_ROOT")
    host["trusted"](FIXTURE, directory=True)
    cred = {}
    for filename, key, label in (("manager-name", "username", "FIXTURE_NAME"),
                                 ("manager-password", "password", "FIXTURE_PASSWORD")):
        phase(label)
        path = FIXTURE / filename
        host["trusted"](path, bounded=512)
        val = path.read_text().strip()
        need(0 < len(val) <= 128 and val.isprintable(), "invalid synthetic manager input")
        cred[key] = val
    phase("FIXTURE_SEED")
    seed = host["doc"](FIXTURE / "fixture.json")["original_gif_sha256"]
    phase("TLS_PIN")
    cert = host["ETC"] / "lab-tls.crt"
    host["trusted"](cert, bounded=8192)
    raw_cert = cert.read_bytes()
    need(sha(raw_cert) == m["files"]["lab-tls.crt"], "TLS pin not in signed source")
    state = host["BASE"] / run
    marker = state / "r4-dr-app-witness-intent.json"
    def claim(point):
        host["enrolled_writer"](m)
        need(not os.path.lexists(marker), "existing intent: reconcile without re-POST")
        host["creation"](marker, {**point, "boot_id": boot, "vm_uuid": vm, "release": release})
    out = api_witness(https(raw_cert.decode("ascii")), claim, cred, run, seed, phase=phase)
    out.update(format="gfctl-lab-application-data-witness/1", run_id=run, vm_uuid=vm, boot_id=boot,
               release=release, image_digest=m["image_digest"], container_id=ready["container_id"])
    print(json.dumps(out, sort_keys=True))


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except Exception as error:
        # Never disclose credentials, token-bearing requests, response bodies, or input paths.
        print("GFCTL_DR_APP_WITNESS_REFUSED", type(error).__name__, file=sys.stderr)
        raise SystemExit(3)
