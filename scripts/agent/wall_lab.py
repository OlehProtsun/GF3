"""Bounded CI-only producer/consumer for measuring historical image build overlap.

Only a dedicated, read-only workflow_dispatch branch can use this experiment.
Never reuse builds or accept artifacts from another run, SHA, job or attempt.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

REF = "refs/heads/codex/gf3-r4-ci-wall-lab"
SOURCE = Path(__file__).resolve().parents[2]
PREPARE = SOURCE / "deploy/security/tests/rehearse_release.py"
TIMEOUT = 25 * 60


def check(q, why):
    if not q:
        raise ValueError(why)


def identity(env, root):
    check(sys.platform == "linux" and env.get("GITHUB_ACTIONS") == "true", "requires a hosted Linux CI runner")
    check(env.get("GITHUB_REPOSITORY_ID") == "1086715477" and env.get("GITHUB_REF") == REF
          and env.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
          and env.get("GF3_WALL_LAB") in ("control", "optimized")
          and env.get("GITHUB_JOB") == "docker" and env.get("GF3_FULL") == "true", "not the allowlisted full laboratory dispatch")
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    check(re.fullmatch(r"[a-f0-9]{40}", revision) and env.get("GITHUB_SHA") == revision, "checkout is not the event SHA")
    for field in ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT"):
        check(re.fullmatch(r"[1-9][0-9]*", env[field]), "invalid run identity")
    return [revision, env["GITHUB_RUN_ID"], env["GITHUB_RUN_ATTEMPT"], env["GITHUB_JOB"], env["GF3_WALL_LAB"]]


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def publish(path, data):
    temporary = path.with_suffix(".writing")
    with temporary.open("x", encoding="utf-8") as f:
        json.dump(data, f, sort_keys=True)
    temporary.replace(path)


def start(root, stamp):
    root.mkdir(mode=0o700, exist_ok=False)
    (root / "hist").mkdir()
    publish(root / "identity.json", stamp)
    # GitHub keeps its worker process tree through the final job step. Do not mask
    # RUNNER_TRACKING_ID: cancellation/job teardown must still kill our process.
    with (root / "worker.log").open("xb") as log:
        proc = subprocess.Popen([sys.executable, "-u", str(Path(__file__).resolve()), "_worker"],
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, close_fds=True, start_new_session=True)
    publish(root / "start.json", {"identity": stamp, "pid": proc.pid, "monotonic_ns": time.monotonic_ns()})


def worker(root, stamp):
    check(read(root / "identity.json") == stamp, "wrong worker identity")
    began = time.monotonic_ns()
    result = 1
    try:
        # Unmodified eight pinned historical builds, sequential with respect to each other.
        env = dict(os.environ, GF3_R4_BUILD_EVIDENCE=str(root / "hist"), BUILDX_METADATA_PROVENANCE="max")
        result = subprocess.run([sys.executable, "-u", str(PREPARE), "--prepare-images"], cwd=SOURCE, env=env,
                                timeout=TIMEOUT - 10, check=False).returncode
    finally:
        publish(root / "done.json", {"identity": stamp, "returncode": result, "duration_ns": time.monotonic_ns() - began})
    return result


def validated(result, stamp):
    check(result.get("identity") == stamp and type(result.get("returncode")) is int
          and result["returncode"] == 0 and type(result.get("duration_ns")) is int
          and result["duration_ns"] > 0, "missing, stale or unsuccessful historical image producer")


def join(root, stamp):
    begin = read(root / "start.json")
    check(read(root / "identity.json") == begin["identity"] == stamp, "wrong join identity")
    deadline = begin["monotonic_ns"] + TIMEOUT * 1_000_000_000
    while not (root / "done.json").is_file() and time.monotonic_ns() < deadline:
        time.sleep(1)
    log = root / "worker.log"
    if log.exists():
        # Keep the canonical BuildKit output on GitHub (but no remote secrets/host data).
        with log.open("r", encoding="utf-8", errors="replace") as stream:
            for line in stream: print(line, end="")
    check((root / "done.json").is_file(), "historical image producer timed out")
    result = read(root / "done.json")
    validated(result, stamp)
    print("All historical image builds completed in %.1f seconds." % (result["duration_ns"] / 1e9))


def materials_only(materials):
    check(isinstance(materials, list) and 0 < len(materials) <= 24, "missing or excessive Docker build materials")
    selected = []
    for material in materials:
        uri = material.get("uri", "")
        if not uri.startswith("pkg:docker/"):
            continue
        sha = material.get("digest", {}).get("sha256", "")
        check(len(uri) < 768 and re.fullmatch(r"[a-f0-9]{64}", sha), "invalid base material digest")
        selected.append({"uri":uri,"digest":{"sha256":sha}})
    check(selected and len({m["uri"] for m in selected}) == len(selected), "missing or duplicate base material")
    return selected


def inventory(root, stamp):
    import importlib.util
    spec = importlib.util.spec_from_file_location("gf3_rehearse_for_wall_lab", PREPARE)
    rehearsal = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rehearsal)
    expected = [
      (rehearsal.HISTORICAL_PRIOR, "gf3-web:maintenance-prior"),
      (rehearsal.HISTORICAL_TARGET, rehearsal.HISTORICAL_TARGET_IMAGE),
      (rehearsal.maintenance.NOTEPAD_RELEASE_BASELINE, rehearsal.NOTEPAD_BASELINE_IMAGE),
      (rehearsal.CORRECTION_BASELINE, rehearsal.CORRECTION_BASELINE_IMAGE),
      (rehearsal.maintenance.WORKFLOW_RELEASE_BASELINE, rehearsal.WORKFLOW_BASELINE_IMAGE),
      (rehearsal.maintenance.ACTIVITY_BASELINE, rehearsal.ACTIVITY_BASELINE_IMAGE),
      (rehearsal.HERO_BASELINE, rehearsal.HERO_BASELINE_IMAGE),
      (rehearsal.HERO_TARGET, rehearsal.HERO_TARGET_IMAGE),
    ]
    check(len(set(rev for rev, _ in expected)) == len({tag for _,tag in expected}) == 8, "historical inventory changed")
    check(set(p.name for p in (root / "hist").iterdir()) == {rev + ".json" for rev,_ in expected},
          "incomplete historical build evidence")
    cases=[]
    for rev, tag in [*expected, (stamp[0], rehearsal.CANDIDATE_IMAGE)]:
        raw = json.loads(subprocess.check_output(["docker", "image", "inspect", tag], text=True))
        check(len(raw)==1 and raw[0]["Config"]["Labels"]["org.opencontainers.image.revision"]==rev, "stale image "+tag)
        check(raw[0]["Os"]=="linux" and raw[0]["Architecture"]=="amd64" and
              re.fullmatch(r"sha256:[0-9a-f]{64}",raw[0]["Id"]), "unexpected image platform or ID")
        if tag == rehearsal.CANDIDATE_IMAGE:
            compact = os.environ["GF3_R4_CANDIDATE_MATERIALS"]
            check(len(compact.encode("utf-8")) <= 24*1024, "oversized candidate build materials")
            materials = materials_only(json.loads(compact))
        else:
            meta = read(root / "hist" / (rev + ".json"))
            materials = materials_only(meta.get("buildx.build.provenance", {}).get("materials", []))
        cases.append({"source":rev, "tag":tag, "id":raw[0]["Id"],
             "tree":subprocess.check_output(["git","rev-parse",rev+"^{tree}"],cwd=SOURCE,text=True).strip(),
             "platform":"linux/amd64", "materials":materials})
    publish(root / "inputs.json", {"identity":stamp,"images":cases,
       "allMaterialsPresent":all(x["materials"] for x in cases),
       "note":"Compare resolved build materials across attempts before attributing elapsed differences."})


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("verb", choices=["start", "_worker", "join", "inventory"])
    verb = cli.parse_args(argv).verb
    stamp = identity(os.environ, SOURCE)
    root = Path(os.environ["RUNNER_TEMP"]) / "gf3-wall-lab"
    return {"start": start, "_worker": worker, "join": join, "inventory": inventory}[verb](root, stamp)


if __name__ == "__main__":
    sys.exit(main())
