#!/usr/bin/env python3
"""Save progress locally and check which recorded test results can be reused."""

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import stat
import subprocess
import sys
import tempfile


RUNTIME_DIR = Path(".gf3-agent/checkpoints")
TASK_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
LIST_FIELDS = ("completed_stages", "changed_files", "decisions", "pending_checks", "blockers")
REQUIRED_FIELDS = ("goal", "acceptance_criteria", "mode", "next_action")
PATCH_FIELDS = set(LIST_FIELDS + REQUIRED_FIELDS + ("ci_run_id", "status", "tests"))
TEST_FIELDS = {"id", "command", "result", "conditions", "inputs", "log_paths"}


def git(root, *args, allowed_codes=(0,)):
    result = subprocess.run(
        ["git", "--no-optional-locks", "-C", str(root), *args],
        capture_output=True,
        check=False,
    )
    if result.returncode not in allowed_codes:
        raise ValueError(f"Git {args[0]} failed with exit code {result.returncode}.")
    return result.returncode, result.stdout


def repository():
    _, stdout = git(Path.cwd(), "rev-parse", "--show-toplevel")
    return Path(os.fsdecode(stdout.rstrip(b"\n\r"))).resolve()


def relative_path(value):
    if not isinstance(value, str) or not value:
        raise ValueError("Supply nonempty repository-relative paths.")
    posix = PurePosixPath(value)
    if (
        "\\" in value
        or PureWindowsPath(value).drive
        or posix.is_absolute()
        or ".." in posix.parts
        or not posix.parts
        or any(part.rstrip(" .").lower() == ".git" for part in posix.parts)
        or (os.name == "nt" and ":" in value)
    ):
        raise ValueError("Supply repository-relative paths without traversal or Git internals.")
    return posix


def reparse_point(info):
    return bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def file_fingerprint(root, relative):
    file_path = root.joinpath(*relative.parts)
    # Hash symlink text. Never follow a symlink or junction to read external data.
    for parent in reversed(file_path.parents):
        if parent == root or not parent.is_relative_to(root):
            continue
        try:
            info = parent.lstat()
        except FileNotFoundError:
            return b"missing"
        if not stat.S_ISDIR(info.st_mode) or reparse_point(info):
            return None
    try:
        info = file_path.lstat()
    except FileNotFoundError:
        return b"missing"
    if stat.S_ISLNK(info.st_mode):
        return b"symlink:" + hashlib.sha256(os.fsencode(os.readlink(file_path))).digest()
    if not stat.S_ISREG(info.st_mode) or reparse_point(info):
        return None
    digest = hashlib.sha256()
    with file_path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return f"file:{stat.S_IMODE(info.st_mode)}:".encode() + digest.digest()


def worktree(root):
    _, head = git(root, "rev-parse", "--verify", "HEAD")
    detached, branch = git(root, "symbolic-ref", "--quiet", "HEAD", allowed_codes=(0, 1))
    _, porcelain = git(
        root, "status", "--porcelain=v1", "-z", "--untracked-files=all",
        "--no-renames", "--ignore-submodules=none",
    )
    _, index = git(root, "ls-files", "--stage", "-z")
    digest = hashlib.sha256(porcelain + b"\0" + index)
    entries = porcelain.split(b"\0")[:-1]
    complete = True
    for entry in entries:
        relative = relative_path(os.fsdecode(entry[3:]).rstrip("/"))
        fingerprint = file_fingerprint(root, relative)
        if fingerprint is None:
            complete = False
        else:
            digest.update(fingerprint + b"\0")
    return {
        "branch": None if detached else os.fsdecode(branch.strip()),
        "current_sha": head.decode("ascii").strip(),
        "worktree": {
            "dirty": bool(entries),
            "changed_entry_count": len(entries),
            "fingerprint": digest.hexdigest(),
            "complete": complete,
        },
    }


def inputs_fingerprint(root, inputs):
    if not inputs:
        return None
    digest = hashlib.sha256()
    for value in sorted(inputs):
        path = relative_path(value)
        fingerprint = file_fingerprint(root, path)
        if fingerprint is None or fingerprint.startswith(b"symlink:"):
            return None
        digest.update(os.fsencode(value) + b"\0" + fingerprint + b"\0")
    return digest.hexdigest()


def string_list(value):
    return isinstance(value, list) and all(isinstance(item, str) and item.strip() for item in value)


def string_map(value):
    return isinstance(value, dict) and all(
        isinstance(v, str) and k.strip() and v.strip() for k, v in value.items()
    )


def record_tests(root, old_tests, tests, current):
    if not isinstance(tests, list):
        raise ValueError("tests must be a list.")
    updated = {test["id"]: test for test in old_tests}
    seen = set()
    for test in tests:
        if not isinstance(test, dict) or set(test) - TEST_FIELDS:
            raise ValueError("Each test must use the documented test fields.")
        name, command, result = (test.get(key) for key in ("id", "command", "result"))
        if not isinstance(name, str) or not name.strip() or name in seen:
            raise ValueError("Each test update requires a distinct nonempty id.")
        if not isinstance(command, str) or not command.strip():
            raise ValueError("Each test update requires a nonempty command.")
        if result not in ("passed", "failed", "skipped"):
            raise ValueError("Each test result must be passed, failed or skipped.")
        inputs = test.get("inputs", [])
        logs = test.get("log_paths", [])
        conditions = test.get("conditions", {})
        if not string_list(inputs) or not string_list(logs) or not string_map(conditions):
            raise ValueError("Test inputs and log_paths must be path lists and conditions a string map.")
        for path in inputs + logs:
            relative_path(path)
        seen.add(name)
        updated[name] = {
            **test,
            "inputs": inputs,
            "log_paths": logs,
            "conditions": conditions,
            "basis": current,
            "inputs_fingerprint": inputs_fingerprint(root, inputs),
        }
    return list(updated.values())


def checkpoint_path(root, task_id):
    if not TASK_ID.fullmatch(task_id) or PureWindowsPath(task_id).is_reserved():
        raise ValueError("Task IDs must be 1–64 ASCII letters, digits, hyphens or underscores.")
    return root / RUNTIME_DIR / f"{task_id}.json"


def check_runtime_location(root, path):
    for candidate in (root / RUNTIME_DIR.parent, root / RUNTIME_DIR, path):
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or reparse_point(info):
            raise ValueError("Checkpoint paths cannot use symlinks or junctions.")


def read_checkpoint(root, path):
    check_runtime_location(root, path)
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or value.get("version") != 1 or value.get("task_id") != path.stem:
        raise ValueError(f"Unsupported checkpoint format for task {path.stem}.")
    return value


def save(root, task_id, patch):
    if not isinstance(patch, dict) or set(patch) - PATCH_FIELDS:
        raise ValueError("Supply one JSON object with the documented checkpoint fields.")
    path = checkpoint_path(root, task_id)
    check_runtime_location(root, path)
    try:
        record = read_checkpoint(root, path)
    except FileNotFoundError:
        record = {
            "version": 1,
            "task_id": task_id,
            **{field: [] for field in LIST_FIELDS},
            "status": "in_progress",
            "tests": [],
            "ci_run_id": None,
        }
    if git(root, "check-ignore", "-q", "--", path.relative_to(root).as_posix(), allowed_codes=(0, 1))[0]:
        raise ValueError("The checkpoint location must be Git-ignored before saving.")
    current = worktree(root)
    if "branch" in record and record["branch"] != current["branch"]:
        raise ValueError("The saved task belongs to another branch or detached checkout.")
    changes = {key: value for key, value in patch.items() if key != "tests"}
    record = {
        **record,
        **changes,
        **current,
        "base_sha": record.get("base_sha", current["current_sha"]),
    }
    if any(field not in record for field in REQUIRED_FIELDS):
        raise ValueError("The first save requires goal, acceptance_criteria, mode and next_action.")
    if not isinstance(record["goal"], str) or not record["goal"].strip():
        raise ValueError("goal must be a nonempty string.")
    if not isinstance(record["next_action"], str) or not record["next_action"].strip():
        raise ValueError("next_action must be a nonempty string.")
    if record["mode"] not in ("A", "B", "C", "D"):
        raise ValueError("mode must be A, B, C or D.")
    if record["status"] not in ("in_progress", "complete"):
        raise ValueError("status must be in_progress or complete.")
    if not record["acceptance_criteria"] or not all(
        string_list(record[field]) for field in LIST_FIELDS + ("acceptance_criteria",)
    ):
        raise ValueError("Stage, file, decision, check, blocker and criteria fields must be string lists.")
    for value in record["changed_files"]:
        relative_path(value)
    run_id = record["ci_run_id"]
    if run_id is not None and (type(run_id) is not int or run_id < 1):
        raise ValueError("ci_run_id must be a positive integer or null.")
    record["tests"] = record_tests(root, record["tests"], patch.get("tests", []), current)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(record, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return {"task_id": task_id, "status": record["status"], "path": path.relative_to(root).as_posix()}


def matches_checkout(record, current):
    return (
        record["branch"] == current["branch"]
        and record["current_sha"] == current["current_sha"]
        and record["worktree"]["complete"]
        and current["worktree"]["complete"]
        and record["worktree"]["fingerprint"] == current["worktree"]["fingerprint"]
    )


def reuse_reason(root, test, current, conditions):
    if test["result"] != "passed":
        return "previous_result_not_passed"
    if any(conditions.get(key) != value for key, value in test["conditions"].items()):
        return "conditions_changed_or_unconfirmed"
    basis = test["basis"]
    if basis["branch"] != current["branch"] or (
        current["branch"] is None and basis["current_sha"] != current["current_sha"]
    ):
        return "branch_changed"
    if test["inputs"]:
        original = test["inputs_fingerprint"]
        if original is None or original != inputs_fingerprint(root, test["inputs"]):
            return "inputs_changed_or_unverified"
    elif not matches_checkout(basis, current):
        return "checkout_changed_or_unverified"
    return None


def resume(root, task_id, conditions):
    current = worktree(root)
    if task_id is None:
        check_runtime_location(root, root / RUNTIME_DIR / "unused.json")
        # Select by branch metadata before loading progress into the agent context.
        candidates = [
            record
            for path in sorted((root / RUNTIME_DIR).glob("*.json"))
            if TASK_ID.fullmatch(path.stem)
            for record in [read_checkpoint(root, path)]
            if record["status"] == "in_progress"
            and record["branch"] == current["branch"]
            and (current["branch"] is not None or record["current_sha"] == current["current_sha"])
        ]
        if len(candidates) != 1:
            return {
                "status": "select_task" if candidates else "no_matching_task",
                "task_ids": [record["task_id"] for record in candidates],
            }, 1
        record = candidates[0]
    else:
        record = read_checkpoint(root, checkpoint_path(root, task_id))
        if record["status"] != "in_progress":
            return {"status": "task_complete", "task_id": task_id}, 1
    branch_matches = (
        record["branch"] == current["branch"]
        and (current["branch"] is not None or record["current_sha"] == current["current_sha"])
    )
    checks = [
        {"id": test["id"], "rerun_reason": reuse_reason(root, test, current, conditions)}
        for test in record["tests"]
    ]
    return {
        "status": "resume" if branch_matches else "branch_mismatch",
        "checkpoint": record,
        "current": current,
        "checkout_matches": matches_checkout(record, current),
        "checks": checks,
    }, 0 if branch_matches else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    writer = commands.add_parser("save", help="Patch one checkpoint from a sanitized JSON object on stdin.")
    writer.add_argument("task_id")
    reader = commands.add_parser("resume", help="Recover one unfinished task and assess check freshness.")
    reader.add_argument("task_id", nargs="?")
    reader.add_argument("--condition", action="append", default=[], metavar="KEY=VALUE")
    args = parser.parse_args()
    try:
        root = repository()
        if args.action == "save":
            result = save(root, args.task_id, json.loads(sys.stdin.buffer.read()))
            code = 0
        else:
            conditions = {}
            for item in args.condition:
                key, _, value = item.partition("=")
                if key in conditions or not string_map({key: value}):
                    raise ValueError("Each condition needs a distinct nonempty KEY=VALUE.")
                conditions[key] = value
            result, code = resume(root, args.task_id, conditions)
    except (OSError, ValueError, KeyError) as error:
        print(f"Checkpoint error: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=True, separators=(",", ":")))
    return code


if __name__ == "__main__":
    sys.exit(main())
