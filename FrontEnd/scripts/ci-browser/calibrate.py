"""Offline: build timing hints from complete successful, single-worker PROD2 push artifacts.
See README.md. Reads archived proof, never supplies or replaces a current-run proof."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
from statistics import median

from balance import PROFILES, token
from shards import SHARDS, inventory, passed, read


def collect(directory):
    run = read(directory / "run.json")
    if (run["status"], run["conclusion"], run["event"], run["headBranch"]) != (
            "completed", "success", "push", "PROD2"):
        raise ValueError(f"{directory}: not a successful completed PROD2 push")
    run_id, attempt = str(run["databaseId"]), str(run["attempt"])
    identity = [run["headSha"], run_id, attempt]
    plan_dir = directory / f"browser-plan-{attempt}"
    manifest = read(plan_dir / "plan.json")
    expected = manifest["shards"]
    shard_names = {f"{p}-{n}" for p, count in SHARDS.items() for n in range(1, count + 1)}
    if manifest["identity"] != identity or set(expected) != shard_names:
        raise ValueError("Invalid history plan identity or shard set")
    expected_reports = {f"browser-report-{attempt}-{s}" for s in expected}
    if {p.name for p in directory.glob("browser-report-*")} != expected_reports:
        raise ValueError("Invalid history report set")
    discovery = inventory(read(plan_dir / "discovery.json"))
    values = {}
    actual_sums = {}
    for shard, planned in expected.items():
        report = directory / f"browser-report-{attempt}-{shard}"
        if read(report / "identity.json") != {"identity": identity, "shard": shard}:
            raise ValueError("Mismatched timing report identity")
        doc = read(report / "results.json")
        if (doc["config"].get("version"), doc["config"].get("workers")) != ("1.65.1", 1):
            raise ValueError("History version/worker count is not comparable")
        actual = inventory(doc)
        if set(planned) != set(actual) or len(planned) != len(actual) or actual.keys() & values.keys():
            raise ValueError("Historical shard omitted or duplicated tests")
        elapsed = 0
        for key, test in actual.items():
            if json.loads(key)[0] != shard.rsplit("-", 1)[0]:
                raise ValueError("Historical test in wrong profile")
            if not passed(test):
                if not (test["status"] == test["expectedStatus"] == "skipped"
                        and len(test["results"]) == 1 and test["results"][0]["status"] == "skipped"
                        and any(a.get("type") == "skip" and a.get("description") for a in test["annotations"])):
                    raise ValueError("Skipped without reason, incomplete, failed or retried timing sample")
            duration = test["results"][0]["duration"]
            if not isinstance(duration, (int, float)) or not 0 <= duration < float("inf"):
                raise ValueError("Invalid duration sample")
            values[key] = round(duration)
            elapsed += duration
        actual_sums[shard] = (elapsed, doc["stats"]["duration"])
    if values.keys() != discovery.keys():
        raise ValueError("Archived coverage is not a full discovery partition")
    return identity, values, actual_sums


def generate(directories, output):
    history = defaultdict(lambda: defaultdict(list))
    sources = []
    for directory in directories:
        identity, values, _ = collect(directory)
        if any(s[1] == identity[1] for s in sources):
            raise ValueError("Duplicate run in history")
        sources.append(identity)
        for key, value in values.items():
            profile, path, *titles = json.loads(key)
            history[path][(token(titles), profile)].append(value)
    if len(sources) < 2:
        raise ValueError("Provide at least two comparable full runs")
    # Keep one human-readable row per test; release profiles share test titles.
    def dump(v):
        return json.dumps(v, ensure_ascii=False, separators=(",", ":"))
    lines = ['{', '  "schema":1,', '  "profiles":' + dump(PROFILES) + ',',
             '  "sources":' + dump(sorted(sources, key=lambda x: int(x[1]))) + ',', '  "milliseconds":{']
    blocks = []
    for path, rows in sorted(history.items()):
        entries = []
        for title in sorted({k[0] for k in rows}):
            costs = [round(median(rows[title, p])) if rows.get((title, p)) else None for p in PROFILES]
            entries.append("      " + dump(title) + ":" + dump(costs))
        blocks.append("    " + dump(path) + ":{\n" + ",\n".join(entries) + "\n    }")
    lines += [",\n".join(blocks), "  }", "}"]
    output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{len(sources)} complete runs -> {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("run_directories", type=Path, nargs="+")
    args = parser.parse_args()
    generate(args.run_directories, args.out)
