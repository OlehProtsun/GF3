import argparse
from collections import defaultdict
import json
import os
from pathlib import Path
import subprocess

FRONTEND = Path(__file__).resolve().parents[2]
DATA = Path(__file__).parent
SHARDS = {"webkit-iphone-x": 4, "webkit-laptop": 4, "chromium": 2, "mobile-chrome": 2}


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
    files = defaultdict(lambda: defaultdict(list))
    for key in tests:
        project, path, *_ = json.loads(key)
        files[project][path].append(key)
    if set(files) != set(SHARDS):
        raise ValueError("Full regression requires the four release profiles")
    skips = read(DATA / "intentional-skips.json")
    if not skips.keys() <= tests.keys():
        raise ValueError("Intentional skip inventory contains a removed or renamed test")
    batches = {}
    matrix = []
    for project, count in SHARDS.items():
        totals = [0] * count
        buckets = [[] for _ in range(count)]
        costs = {path: max(1, timings[project].get(path, 10 * len(keys))) for path, keys in files[project].items()}
        for path in sorted(costs, key=lambda path: (-costs[path], path)):
            least_loaded = min(range(count), key=totals.__getitem__)
            buckets[least_loaded].append(path)
            totals[least_loaded] += costs[path]
        for number, paths in enumerate(buckets, 1):
            if not paths:
                raise ValueError(f"Empty shard {project} {number}")
            name = f"{project}-{number}"
            matrix.append({"profile": project, "shard": name, "engine": "webkit" if project.startswith("webkit") else "chromium"})
            (directory / f"{name}.txt").write_text("\n".join(path.removeprefix("e2e/") for path in sorted(paths)) + "\n", encoding="utf-8")
            batches[name] = sorted(key for path in paths for key in files[project][path])
            print(f"{name}: {len(batches[name])} tests, {len(paths)} files, estimated {totals[number - 1] / 60:.1f} min of test time")
    write(directory / "plan.json", {"identity": identity(), "shards": batches})
    if output := os.environ.get("GITHUB_OUTPUT"):
        with open(output, "a", encoding="utf-8") as handle:
            print("matrix=" + json.dumps({"include": matrix}, separators=(",", ":")), file=handle)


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
    if len(expected) != sum(SHARDS.values()):
        raise ValueError("Required shard is absent")
    discovered = inventory(read(plan_dir / "discovery.json"))
    planned = [key for keys in expected.values() for key in keys]
    if len(planned) != len(set(planned)) or set(planned) != set(discovered):
        raise ValueError("Shards do not partition the full discovered test list")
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
                if not reasons or reasons != skips.get(key) or test["expectedStatus"] != "skipped":
                    raise ValueError(f"Unexpected skip {key}: {reasons}")
                seen_skips.add(key)
            elif not passed(test):
                raise ValueError(f"Test did not pass on its only attempt: {key}")
        print(f"{shard}: verified {len(keys)} tests")
    print(f"Verified all {total} tests, with {len(seen_skips)} documented skips")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Assign and verify complete Playwright release shards")
    parser.add_argument("action", choices=("plan", "stamp", "verify", "smoke"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("argument", nargs="?")
    args = parser.parse_args()
    if args.action == "plan":
        plan(args.directory)
    elif args.action == "stamp":
        write(args.directory / "identity.json", {"identity": identity(), "shard": args.argument})
    elif args.action == "smoke":
        verify_smoke(args.directory, Path(args.argument))
    else:
        verify(args.directory, Path(args.argument))
