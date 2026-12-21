import argparse
import json
import os
from pathlib import Path
import subprocess

from balance import allocate, audited_files, load_history

FRONTEND = Path(__file__).resolve().parents[2]
DATA = Path(__file__).parent
SHARDS = {"webkit-iphone-x": 4, "webkit-laptop": 4, "chromium": 2, "mobile-chrome": 2}


LAB_BRANCH = "codex/gf3-r4-ci-wall-lab"
LAB_SHARDS = {"webkit-iphone-x": 5, "webkit-laptop": 5, "chromium": 3, "mobile-chrome": 3}


def selected_shards(env=None):
    """The release layout stays literal above; only a specific laboratory dispatch may override it."""
    env = os.environ if env is None else env
    mode = env.get("GF3_WALL_LAB", "off")
    if mode == "off":
        return SHARDS
    if not (mode in ("control", "optimized") and env.get("GITHUB_REPOSITORY_ID") == "1086715477"
            and env.get("GITHUB_REF") == "refs/heads/" + LAB_BRANCH
            and env.get("GITHUB_EVENT_NAME") == "workflow_dispatch" and env.get("GF3_FULL") == "true"):
        raise ValueError("Invalid wall-clock laboratory scope")
    return SHARDS if mode == "control" else LAB_SHARDS


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")


def identity():
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=FRONTEND, text=True).strip()
    expected = os.environ.get("GITHUB_SHA", sha)
    if sha != expected:
        raise ValueError(f"Checkout {sha} differs from expected SHA {expected}")
    return [sha, os.environ.get("GITHUB_RUN_ID", "local"), os.environ.get("GITHUB_RUN_ATTEMPT", "local")]


def inventory(report):
    def walk(suite, groups):
        for spec in suite.get("specs", []):
            for test in spec["tests"]:
                key = [test["projectName"], "e2e/" + spec["file"], *groups, spec["title"]]
                yield json.dumps(key, ensure_ascii=False, separators=(",", ":")), test
        for child in suite.get("suites", []):
            yield from walk(child, [*groups, child["title"]])

    found = {}
    for suite in report["suites"]:
        for key, entry in walk(suite, []):
            if key in found:
                raise ValueError(f"Duplicate test {key}")
            found[key] = entry
    if not found or report["errors"]:
        raise ValueError("Playwright did not discover or report a complete non-empty suite")
    return found


def plan(directory):
    directory.mkdir(parents=True, exist_ok=True)
    discovery = directory / "discovery.json"
    subprocess.run(
        ["node", "node_modules/@playwright/test/cli.js", "test", "--list", "--reporter=json"],
        cwd=FRONTEND, check=True, stdout=subprocess.DEVNULL, env={**os.environ, "PLAYWRIGHT_JSON_OUTPUT_FILE": str(discovery.resolve())},
    )
    timings = read(DATA / "duration-seconds.json")
    tests = inventory(read(discovery))
    history = load_history(DATA / "timing-history.json")
    independent = audited_files(FRONTEND)
    bins, diagnostics = allocate(tests, selected_shards(), history, timings, independent)
    skips = read(DATA / "intentional-skips.json")
    if not skips.keys() <= tests.keys():
        raise ValueError("Intentional skip inventory contains a removed or renamed test")
    batches = {}
    matrix = []
    for project, diag in diagnostics.items():
        peak_ms, unit = diag["largestUnit"]
        print(f"{project}: {len(diag['unknownKeys'])}/{diag['count']} unknown weights, "
              f"largest atomic unit {peak_ms / 60000:.1f}m ({unit})")
    for name, bucket in bins.items():
        project = name.rsplit("-", 1)[0]
        matrix.append({"profile": project, "shard": name, "engine": "webkit" if project.startswith("webkit") else "chromium"})
        (directory / f"{name}.txt").write_text("\n".join(bucket["selectors"]) + "\n", encoding="utf-8")
        batches[name] = bucket["keys"]
        print(f"{name}: {len(bucket['keys'])} tests, estimated {bucket['predictedMs'] / 60000:.1f} test-minutes")
    write(directory / "diagnostics.json", {"profiles": diagnostics, "auditedFiles": sorted(independent),
          "predictedMs": {name: b["predictedMs"] for name, b in bins.items()}})
    write(directory / "plan.json", {"identity": identity(), "shards": batches})
    if output := os.environ.get("GITHUB_OUTPUT"):
        with open(output, "a", encoding="utf-8") as handle:
            print("matrix=" + json.dumps({"include": matrix}, separators=(",", ":")), file=handle)


def audit_lists(directory):
    """Optional offline preflight: enumerate the exact same test-list selectors CI runs."""
    from tempfile import TemporaryDirectory
    manifest = read(directory / "plan.json")
    if manifest["identity"] != identity():
        raise ValueError("Wrong checkout/run for list audit")
    expected = manifest["shards"]
    all_ids = []
    with TemporaryDirectory() as temp:
        for name, keys in expected.items():
            output = Path(temp) / (name + ".json")
            # Exercise npm's real script/CLI; --list does not start the web server or run tests.
            subprocess.run(
                ["npm.cmd" if os.name == "nt" else "npm", "run", "test:e2e", "--", "--project",
                 name.rsplit("-", 1)[0], "--test-list", str((directory / f"{name}.txt").resolve()),
                 "--workers=1", "--reporter=json", "--list"],
                cwd=FRONTEND, check=True, stdout=subprocess.DEVNULL,
                env={**os.environ, "PLAYWRIGHT_JSON_OUTPUT_FILE": str(output)})
            selected = inventory(read(output))
            if set(selected) != set(keys):
                raise ValueError(f"{name}: CLI selected unexpected tests: {selected.keys() ^ set(keys)}")
            all_ids.extend(selected)
            print(f"{name}: {len(selected)} exact CLI identities", flush=True)
    full = inventory(read(directory / "discovery.json"))
    if len(all_ids) != len(set(all_ids)) or set(all_ids) != set(full):
        raise ValueError("CLI selections did not partition full discovery")
    print(f"Verified the exact {len(expected)} test lists against {len(full)} current discovered identities")


def passed(test):
    return (test["status"] == "expected" and test["expectedStatus"] == "passed"
            and len(test["results"]) == 1 and test["results"][0]["status"] == "passed")


def verify_smoke(discovery, report):
    expected = inventory(read(discovery))
    actual = inventory(read(report))
    if set(actual) != set(expected) or not all(passed(test) for test in actual.values()):
        raise ValueError("Critical smoke tests are incomplete or unsuccessful")
    print(f"Verified all {len(actual)} critical smoke cases")


def verify(plan_dir, report_dir):
    current = identity()
    manifest = read(plan_dir / "plan.json")
    if manifest["identity"] != current:
        raise ValueError("Test plan belongs to another commit, run or attempt")
    expected = manifest["shards"]
    names = {f"{profile}-{n}" for profile, count in selected_shards().items() for n in range(1, count + 1)}
    if set(expected) != names:
        raise ValueError("Required shard is absent or replaced")
    discovered = inventory(read(plan_dir / "discovery.json"))
    planned = [key for keys in expected.values() for key in keys]
    if len(planned) != len(set(planned)) or set(planned) != set(discovered):
        raise ValueError("Shards do not partition the full discovered test list")
    if any(not keys or any(json.loads(key)[0] != shard.rsplit("-", 1)[0] for key in keys)
           for shard, keys in expected.items()):
        raise ValueError("Empty shard or wrong execution profile")
    diag = plan_dir / "diagnostics.json"
    estimates = read(diag)["predictedMs"] if diag.exists() else {}
    skips = read(DATA / "intentional-skips.json")
    total = len(planned)
    seen_skips = set()
    reports = sorted(path.name for path in report_dir.iterdir())
    if reports != sorted(f"browser-report-{current[2]}-{shard}" for shard in expected):
        raise ValueError("Downloaded report artifacts differ from the planned shards")
    for shard, keys in expected.items():
        directory = report_dir / f"browser-report-{current[2]}-{shard}"
        if read(directory / "identity.json") != {"identity": current, "shard": shard}:
            raise ValueError(f"Wrong commit, run or attempt in {shard}")
        if len(list(directory.glob("blob/*.zip"))) != 1:
            raise ValueError(f"{shard} has no unique merged-report input")
        actual = inventory(read(directory / "results.json"))
        if set(actual) != set(keys):
            raise ValueError(f"Unexpected, omitted or duplicated tests in {shard}: {set(actual) ^ set(keys)}")
        for key, test in actual.items():
            if test["status"] == "skipped":
                reasons = sorted({a.get("description", "") for a in test["annotations"] if a["type"] == "skip"})
                if (not reasons or reasons != skips.get(key) or test["expectedStatus"] != "skipped"
                        or len(test["results"]) != 1 or test["results"][0]["status"] != "skipped"):
                    raise ValueError(f"Unexpected skip {key}: {reasons}")
                seen_skips.add(key)
            elif not passed(test):
                raise ValueError(f"Test did not pass on its only attempt: {key}")
        actual_ms = sum(r.get("duration", 0) for test in actual.values() for r in test["results"])
        predicted = estimates.get(shard)
        print(f"{shard}: verified {len(keys)} tests; actual {actual_ms / 60000:.1f} test-minutes"
              + (f" vs estimated {predicted / 60000:.1f}" if predicted is not None else ""))
    print(f"Verified all {total} tests, with {len(seen_skips)} documented skips")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Assign and verify complete Playwright release shards")
    parser.add_argument("action", choices=("plan", "stamp", "verify", "smoke", "audit-lists"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("argument", nargs="?")
    args = parser.parse_args()
    if args.action == "plan":
        plan(args.directory)
    elif args.action == "audit-lists":
        audit_lists(args.directory)
    elif args.action == "stamp":
        write(args.directory / "identity.json", {"identity": identity(), "shard": args.argument})
    elif args.action == "smoke":
        verify_smoke(args.directory, Path(args.argument))
    else:
        verify(args.directory, Path(args.argument))
