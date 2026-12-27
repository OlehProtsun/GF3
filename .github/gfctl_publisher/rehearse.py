#!/usr/bin/env python3
"""Run only on an ephemeral, unprivileged GitHub-hosted qualification job. No prod inputs."""

import argparse
import contextlib
import json
import re
import secrets
import sqlite3
import stat
import subprocess as sp
import tempfile
import time
from pathlib import Path

from catalog import history_stamp, read_history, schema_stamp
from publisher import digest, image_row, jload, need, measured_layout


def run(cmd, *, timeout=180):
    return sp.run(cmd, check=True, stdout=sp.PIPE, timeout=timeout).stdout


def docker(*args, timeout=180):
    return run(["docker", *map(str, args)], timeout=timeout)


def local_id(ref, revision):
    info = jload(docker("image", "inspect", ref))[0]
    need(
        info["Config"]["Labels"].get("org.opencontainers.image.revision") == revision
        and re.fullmatch("sha256:[0-9a-f]{64}", info["Id"])
        and info["Os"] == "linux"
        and info["Architecture"] == "amd64",
        "unexpected locally inspected image identity",
    )
    return info


def frame(root, name):
    p = root / name
    p.mkdir(mode=0o755)
    p.chmod(0o777)
    db = p / "SQLite.db"
    db.touch()
    db.chmod(0o666)
    return p


def connect(data, mode):
    path = data / "SQLite.db"
    s = path.lstat()
    need(
        stat.S_ISREG(s.st_mode) and s.st_nlink == 1 and s.st_size < 512 << 20,
        "not an isolated regular bounded SQLite DB",
    )
    for suffix in ("-shm", "-wal", "-journal"):
        side = data / ("SQLite.db" + suffix)
        need(
            not side.is_symlink() and (not side.exists() or stat.S_ISREG(side.stat().st_mode)),
            "unexpected SQLite sidecar",
        )
    db = sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True)
    db.execute("PRAGMA trusted_schema=OFF")
    return db


def probe(data):
    with contextlib.closing(connect(data, "ro")) as d:
        need(
            list(d.execute("PRAGMA integrity_check")) == [("ok",)]
            and not list(d.execute("PRAGMA foreign_key_check")),
            "disposable SQLite integrity or foreign keys failed",
        )
        ids = read_history(d)
        return {"ids": ids, "schema": schema_stamp(d), "history": history_stamp(ids)}


def snapshot(src, dst):
    with contextlib.closing(connect(src, "ro")) as a, contextlib.closing(connect(dst, "rw")) as b:
        a.backup(b)
    need(probe(src) == probe(dst), "restored checkpoint schema/history differs")


def witness(data, token, write=False):
    with contextlib.closing(connect(data, "rw" if write else "ro")) as d:
        if write:
            with d:
                d.execute(
                    "INSERT INTO shop(name,address,description) VALUES(?,?,?)",
                    (token, "disposable qualification", None),
                )
        need(
            d.execute(
                "SELECT count(*) FROM shop WHERE name=? AND address=?",
                (token, "disposable qualification"),
            ).fetchone()
            == (1,),
            "application write did not survive",
        )


def catalog(image):
    rows = jload(
        docker(
            "run",
            "--rm",
            "--pull",
            "never",
            "--network",
            "none",
            "--read-only",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--pids-limit",
            "192",
            "--memory",
            "1g",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,nodev,size=32m",
            "-e",
            "ASPNETCORE_ENVIRONMENT=GfctlEvidenceLab",
            "-e",
            "DOTNET_ENVIRONMENT=GfctlEvidenceLab",
            image,
            "--gfctl-v2-inspect-ef",
        )
    )
    need(
        rows["format"] == "gfctl-ef/v1"
        and rows["provider"] == "Microsoft.EntityFrameworkCore.Sqlite"
        and rows["hasRuntimeSeed"] is False,
        "unqualified EF provider or startup seed",
    )
    ids = [r["id"] for r in rows["migrations"]]
    need(
        0 < len(ids) <= 4096
        and all(re.fullmatch(r"[0-9]{14}_[A-Za-z0-9_]{1,160}", x) for x in ids)
        and sorted(set(ids)) == ids,
        "invalid compiled EF migrations",
    )
    return ids, digest(
        json.dumps(
            rows, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    )


def startup(image, data, *, marker=None, expected=None, before=None, maintenance=False):
    args = [
        "--pull",
        "never",
        "--network",
        "none",
        "--restart",
        "no",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--pids-limit",
        "192",
        "--memory",
        "1g",
        "--mount",
        f"type=bind,src={data},dst=/data",
    ]
    env = {
        "ASPNETCORE_ENVIRONMENT": "Production",
        "DOTNET_ENVIRONMENT": "Production",
        "ASPNETCORE_URLS": "http://+:8080",
        "AllowedHosts": "localhost;127.0.0.1",
        "ConnectionStrings__Default": "Data Source=/data/SQLite.db",
        "GF3_CONNECTION_STRING": "Data Source=/data/SQLite.db",
        "GF3_TRUSTED_PROXY_CIDR": "172.28.0.0/16",
        "Jwt__SigningKey": secrets.token_hex(48),
        "GF3_ADMIN_DEVELOPER_PASSWORD": "Aa1!" + secrets.token_hex(20),
        "GF3_BOOTSTRAP_MANAGER_PASSWORD": "Aa1!" + secrets.token_hex(20),
        "DatabaseStartup__RequireExistingDatabase": "false" if marker is None else "true",
        "DatabaseStartup__BackupBeforeMigrate": "true",
    }
    if marker is not None:
        for f in ("enrolled-volume", "enrolled-generation"):
            args += ["--mount", f"type=bind,src={marker / f},dst=/run/gfctl/{f},readonly"]
        env.update(
            DatabaseStartup__Generation="v2",
            DatabaseStartup__ExpectedSchemaSha256=expected["schema"],
            DatabaseStartup__BeforeSchemaSha256=before["schema"],
            DatabaseStartup__BeforeHistorySha256=before["history"],
        )
    for k, v in env.items():
        args += ["-e", k + "=" + v]
    if maintenance:
        docker("run", "--rm", *args, image, "--gf3-maintenance-migrate", timeout=240)
        return
    cid = docker("run", "-d", *args, image).decode().strip()
    need(re.fullmatch("[a-f0-9]{64}", cid), "unknown isolated container")
    try:
        deadline = time.monotonic() + 120
        ok = False
        while time.monotonic() < deadline:
            info = jload(docker("container", "inspect", cid))[0]
            need(
                info["State"]["Running"]
                and info["Image"] == image
                and info["HostConfig"]["NetworkMode"] == "none"
                and not info["HostConfig"]["Privileged"],
                "isolated startup failed",
            )
            # Host curl enters only the container's network namespace. The candidate supplies neither curl nor the test client.
            pid = info["State"]["Pid"]
            need(type(pid) is int and pid > 1, "invalid isolated PID")
            cp = sp.run(
                [
                    "sudo",
                    "-n",
                    "nsenter",
                    "-t",
                    str(pid),
                    "-n",
                    "--",
                    "/usr/bin/curl",
                    "--noproxy",
                    "*",
                    "--max-time",
                    "2",
                    "--fail",
                    "--silent",
                    "http://127.0.0.1:8080/api/health",
                ],
                capture_output=True,
                timeout=8,
            )
            if cp.returncode == 0 and 0 < len(cp.stdout) < 65536:
                health = jload(cp.stdout)
                ok = health.get("status") == "ok" and health.get("canConnect") is True
                if ok:
                    break
            time.sleep(2)
        need(ok, "normal startup did not reach actual HTTP/DB health")
        docker("stop", "-t", "25", cid, timeout=40)
        state = jload(docker("container", "inspect", cid))[0]["State"]
        need(state["ExitCode"] == 0 and not state["OOMKilled"], "normal shutdown failed")
    finally:
        docker("rm", "-f", cid)


def rehearse(archive, target_sha, parent_sha, report):
    # OCI checked before conversion to Docker's local store; run only exact config ID, never by tag.
    o = image_row(archive, target_sha, "qualified")
    with measured_layout(archive, o["manifest_digest"]) as src:
        run(["skopeo", "copy", src, "docker-daemon:gf3-qualification:target"], timeout=600)
    target = local_id("gf3-qualification:target", target_sha)
    old = local_id("gf3-qualification:parent", parent_sha)["Id"]
    need(
        target["Id"] == o["config_digest"]
        and digest(json.dumps(target["RootFS"]["Layers"], separators=(",", ":")).encode("ascii"))
        == o["rootfs_sha256"],
        "Docker import changed the qualified filesystem/config",
    )
    image = target["Id"]
    ef, compiled = catalog(image)
    o.update(ef_catalog_sha256=compiled, ef_history_sha256=history_stamp(ef), ef_count=len(ef))
    with tempfile.TemporaryDirectory(prefix="gfctl-synthetic-") as name:
        r = Path(name)
        r.chmod(0o755)
        prior = frame(r, "parent")
        fresh = frame(r, "fresh")
        copy = frame(r, "copy")
        point = frame(r, "checkpoint")
        fallback = frame(r, "fallback")
        startup(old, prior)
        a = secrets.token_hex(16)
        witness(prior, a, True)
        base = probe(prior)
        snapshot(prior, point)
        snapshot(point, copy)
        witness(copy, a)
        startup(image, fresh)
        targetDb = probe(fresh)
        need(
            targetDb["ids"] == ef and ef[: len(base["ids"])] == base["ids"],
            "baseline is not a prefix of actual candidate assembly/schema",
        )
        marker = r / "enrollment"
        marker.mkdir(mode=0o755)
        vol = secrets.token_hex(16) + "\n"
        for path, val in (
            (marker / "enrolled-generation", "v2\n"),
            (marker / "enrolled-volume", vol),
            (copy / ".gfctl-volume-id", vol),
        ):
            with path.open("x") as f:
                f.write(val)
            path.chmod(0o444)
        if base != targetDb:
            startup(image, copy, marker=marker, expected=targetDb, before=base, maintenance=True)
        startup(image, copy, marker=marker, expected=targetDb, before=base)
        need(probe(copy) == targetDb, "exact new runtime schema/history mismatch")
        witness(copy, a)
        b = secrets.token_hex(16)
        witness(copy, b, True)
        snapshot(copy, fallback)
        startup(old, fallback)
        need(probe(fallback) == targetDb, "fallback changed migrated schema/history")
        witness(fallback, a)
        witness(fallback, b)
        witness(point, a)
        need(probe(point) == base, "original checkpoint changed")
    with report.open("x") as fout:
        json.dump(o, fout, sort_keys=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("archive", type=Path)
    p.add_argument("target")
    p.add_argument("parent")
    p.add_argument("report", type=Path)
    a = p.parse_args()
    rehearse(a.archive, a.target, a.parent, a.report)
