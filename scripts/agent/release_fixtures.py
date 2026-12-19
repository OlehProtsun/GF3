"""Bind only this CI run's synthetic EF rehearsal files to their immutable artifact."""
import argparse
import hashlib
import json
from pathlib import Path

from release_proof import github_identity


MANIFEST = "ci-fixtures.json"
# Reviewed EF prefix counts are independent of what a test or upload happened to emit.
PREFIX_COUNTS = {".": 8, "notepad": 3, "workflow-activity": 5, "workflow-direct": 6, "app-activity": 2,
                 "employee-hero": 2}


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def inventory(root):
    # Rehearsal independently checks every historical DB, prefix, migration and media.
    # This envelope additionally rejects missing/extra/changed payload after transfer.
    expected = {root / "app-activity" / "migration-window.json"}
    for family, count in PREFIX_COUNTS.items():
        base = root / family
        gifs = set((base / "communication-gifs").glob("*.gif"))
        if not gifs:
            raise ValueError(f"Missing synthetic media for {family}.")
        expected.update(gifs)
        expected.add(base / "SQLite.db")
        expected.update(base / "prefixes" / f"prefix-{i}.db" for i in range(count))
    actual = set()
    for item in root.rglob("*"):
        if item.is_symlink():
            raise ValueError("Unexpected symlink in synthetic fixtures.")
        if item.is_file() and item != root / MANIFEST:
            actual.add(item)
    if actual != expected or any(not item.stat().st_size for item in actual):
        raise ValueError("Synthetic fixture families, prefixes or files are incomplete or unexpected.")
    files = {item.relative_to(root).as_posix(): digest(item) for item in actual}
    return {"version": 1, "identity": list(github_identity()), "files": files}


def check(root, *, seal):
    receipt = root / MANIFEST
    if receipt.is_symlink():
        raise ValueError("Invalid fixture manifest.")
    expected = inventory(root)
    if seal:
        with receipt.open("x", encoding="utf-8") as file:
            json.dump(expected, file, sort_keys=True, separators=(",", ":"))
            file.write("\n")
    elif not receipt.is_file() or json.loads(receipt.read_text(encoding="utf-8")) != expected:
        raise ValueError("Fixture identity or file inventory differs from this attempt's producer.")
    print(f"{'Sealed' if seal else 'Verified'} {len(expected['files'])} synthetic fixture files.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["seal", "verify"])
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    check(args.root, seal=args.mode == "seal")
