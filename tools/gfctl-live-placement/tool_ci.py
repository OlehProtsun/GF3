"""Classify an exact Git range for the independent, unprivileged TOOL check."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess


SHA = re.compile(r"[0-9a-f]{40}")
CHANGE = re.compile(rb":([0-7]{6}) ([0-7]{6}) [0-9a-f]{40} [0-9a-f]{40} ((?:[ACDMRT])\d{0,3})")
REGULAR = {b"100644", b"100755"}
UI = "tools/gfctl/tool-ui/"
CORE = "tools/gfctl/tool-core/"
APP = ("BusinessLogicLayer/", "DataAccessLayer/", "FrontEnd/", "GF3.Launcher/",
       "GF3.Tests/", "GF3.WebApi/")


def area(path):
    if path == "tools/gfctl/tests/test_tool_dashboard.py" or (
        path.startswith(UI) and path.endswith((".py", ".tcss"))
    ):
        return "ui"
    if path == "tools/gfctl/tests/test_tool_console.py" or (
        path.startswith(CORE) and path.endswith(".py")
    ):
        return "core"
    if path.startswith(APP) or path in {"GF3.sln", "Dockerfile"}:
        return "app"
    if path.startswith(("tools/gfctl-live-placement/", "tools/gfctl-existing-v1/",
                        "tools/gfctl-managed-hooks/", "tools/gfctl-operator/",
                        "tools/gfctl/", ".github/", "deploy/")) or path in {
        ".gitattributes", ".gitmodules", ".gitignore",
    }:
        return "shared"
    return "unknown"


def changed_areas(raw):
    fields = iter(raw.split(b"\0"))
    areas = set()
    for header in fields:
        if not header:
            if next(fields, None) is not None:
                raise ValueError("unexpected diff terminator")
            return areas
        match = CHANGE.fullmatch(header)
        if match is None:
            raise ValueError("unrecognized Git diff record")
        previous, current, status = match.groups()
        action = status[:1]
        modes = {previous, current} - {b"000000"}
        if not modes <= REGULAR or len(modes) > 1 or action == b"T":
            areas.add("shared")
        for _ in range(2 if action in (b"R", b"C") else 1):
            name = next(fields, b"")
            if not name:
                raise ValueError("missing Git diff path")
            areas.add(area(os.fsdecode(name)))
    raise ValueError("incomplete Git diff")


def classify(repository, base, head):
    def git(*args):
        return subprocess.check_output(
            ["git", "-C", os.fspath(repository), *args], stderr=subprocess.DEVNULL,
            env={**os.environ, "GIT_NO_REPLACE_OBJECTS": "1", "GIT_NO_LAZY_FETCH": "1"},
            timeout=30,
        )

    areas = {"unknown"}
    if (SHA.fullmatch(base) and SHA.fullmatch(head)
            and base != "0" * 40 and head != "0" * 40):
        try:
            if (git("rev-parse", "--is-shallow-repository") == b"false\n"
                    and git("rev-parse", "HEAD").strip().decode("ascii") == head):
                git("merge-base", "--is-ancestor", base, head)
                raw = git("diff", "--raw", "-z", "--no-abbrev", "--no-ext-diff",
                          "--find-renames", "--find-copies-harder", base, head, "--")
                areas = changed_areas(raw)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    app_required = bool(areas & {"app", "shared", "unknown"})
    return {
        "kind": "gfctl-tool-ci-scope/1", "base": base, "source": head,
        "areas": sorted(areas), "tool_checks": "ui" if areas == {"ui"} else "extended",
        "app_ci_required": app_required,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--repository", type=Path, default=Path("."))
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    args = parser.parse_args()
    scope = classify(args.repository, args.base, args.head)
    print(json.dumps(scope, sort_keys=True))
    if output := os.environ.get("GITHUB_OUTPUT"):
        with open(output, "a", encoding="utf-8") as file:
            file.write(f"tool_checks={scope['tool_checks']}\n")
            file.write(f"app_ci_required={str(scope['app_ci_required']).lower()}\n")


if __name__ == "__main__":
    main()
