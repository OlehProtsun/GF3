"""Scheduling metadata is never proof: only current Playwright discovery defines membership."""
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
from statistics import median

PROFILES = ("webkit-iphone-x", "webkit-laptop", "chromium", "mobile-chrome")
# Source-audited: independent test-scoped fixtures, no shared lifecycle/serial groups or
# cross-test state. A source change (including a future hook) automatically falls back
# to one atomic file pending a new review. Ordinary new specs never require registration.
INDEPENDENT = {
    "e2e/swap-exchange-workflow.spec.ts": "508119c97f534b782df72d0fa41927504769d9870f0130f1ae550c91792b76ae",
}
DELIMITER = " › "  # Literal Playwright 1.65.1 separator; '>' inside a title remains text.


def token(parts):
    return json.dumps(parts, ensure_ascii=False, separators=(",", ":"))


def audited_files(frontend):
    result = set()
    for path, digest in INDEPENDENT.items():
        file = frontend / path
        if file.is_file() and sha256(file.read_text(encoding="utf-8").encode()).hexdigest() == digest:
            result.add(path)
    return result


def file_selector(path):
    if not path.startswith("e2e/"):
        raise ValueError(f"Outside the Playwright testDir: {path}")
    return path.removeprefix("e2e/")


def can_select(titles):
    # The CLI tokenizes and trims Unicode delimiters; never silently approximate.
    return len(titles) == 1 and all(t and t == t.strip() and
                                    not any(c in t for c in ("\r", "\n", "›")) for t in titles)


def allocate(keys, counts, history, legacy, independent):
    files = defaultdict(lambda: defaultdict(list))
    for k in keys:
        profile, path, *titles = json.loads(k)
        files[profile][path].append((k, titles))
    if set(files) != set(counts):
        raise ValueError("Full regression requires the four release profiles")
    out = {}
    diagnostics = {}
    for profile, count in counts.items():
        units = []
        unknown = []
        ix = PROFILES.index(profile)
        for path, members in sorted(files[profile].items()):
            # A nested suite, ambiguous selector or changed audit keeps all dependencies together.
            split = path in independent and all(can_select(t) for _, t in members)
            rows = history.get(path, {})
            known_times = [v[ix] for v in rows.values() if v[ix] is not None and v[ix] > 0]
            default_ms = median(known_times) if known_times else 10000
            legacy_ms = 1000 * legacy.get(profile, {}).get(path, 0)
            weight = 0
            selector = file_selector(path)
            for key, titles in members:
                sample = rows.get(token(titles))
                ms = sample[ix] if sample else None
                if ms is None:
                    unknown.append(key)
                    ms = default_ms
                ms = max(1, round(ms))
                if split:
                    units.append((ms, selector + DELIMITER + titles[0], [key]))
                else:
                    weight += ms
            if not split:
                if not rows:
                    # Preserve a known legacy whole-file estimate on a cold history.
                    weight = legacy_ms or weight
                units.append((weight, selector, [k for k, _ in members]))
        bins = [dict(selectors=[], keys=[], predictedMs=0) for _ in range(count)]
        for cost, selector, group in sorted(units, key=lambda u: (-u[0], u[1])):
            item = min(bins, key=lambda b: b["predictedMs"])
            item["selectors"].append(selector)
            item["keys"].extend(group)
            item["predictedMs"] += cost
        if any(not b["keys"] for b in bins):
            raise ValueError(f"Empty shard for {profile}")
        diagnostics[profile] = {
            "unknownKeys": unknown, "largestUnit": max((u[0], u[1]) for u in units),
            "units": len(units), "count": sum(len(b["keys"]) for b in bins),
        }
        for i, b in enumerate(bins, 1):
            b["keys"].sort()
            b["selectors"].sort()
            out[f"{profile}-{i}"] = b
    return out, diagnostics


def load_history(path):
    if not Path(path).exists():
        return {}
    doc = json.loads(path.read_text(encoding="utf-8"))
    if doc.get("schema") != 1 or tuple(doc["profiles"]) != PROFILES:
        raise ValueError("Unsupported duration history layout")
    return doc["milliseconds"]
