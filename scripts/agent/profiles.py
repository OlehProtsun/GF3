"""Plan GF3 verification steps using the checkout's existing test entry points."""

import argparse
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys

from ci import RELEASE_CASES, release_jobs, shard_counts


HERE = Path(__file__).resolve().parent
TOOLS = ("scripts/agent/",)
GFCTL = ("tools/gfctl/", "deploy/bootstrap/", "docs/operations/gfctl-v2/")
BACKEND = (
    "GF3.Tests/", "GF3.WebApi/", "BusinessLogicLayer/", "DataAccessLayer/",
    "FrontEnd/src/pages/employee-notifications/model/notificationContract.fixture.json",
    "deploy/security/tests/fixtures/", "Directory.", "NuGet.config", "global.json",
)
FRONTEND = ("FrontEnd/",)
BROWSER = FRONTEND + BACKEND
DOCKER = BROWSER + ("Dockerfile", ".dockerignore", "deploy/")
SHARED_FRONTEND = (
    "FrontEnd/src/app/", "FrontEnd/src/shared/", "FrontEnd/src/test/",
)
UNIT_FILE = re.compile(r".+\.(?:test|spec)\.[cm]?[jt]sx?$")
TOOL_PATHS = (
    "scripts/agent/", ".codex/", "docs/", "AGENTS.md", "AGENT.md", ".gitignore",
)
TEST_MAP = {
    "GF3.WebApi/Controllers/ManagerNotepadController.cs": (
        "GF3.Tests/ManagerNotepadControllerTests.cs", "GF3.Tests/ManagerNotepadEditSessionTests.cs",
    ),
    "GF3.WebApi/Controllers/EmployeeSchedulePdfController.cs": (
        "GF3.Tests/EmployeeSchedulePdfControllerTests.cs",
    ),
}
PUBLIC_UNIT_NAMES = {
    "FrontEnd/src/pages/home/ui/HomePage.test.tsx": (
        "a pending graph correction uses its explicit request ID and refreshes Home without SignalR",
        "Go to schedule uses the existing route and old pending rows remain direct links",
    ),
    "FrontEnd/src/app/providers/PresenceProvider.test.tsx": (
        "choose mode never starts SignalR",
        "PC refreshes both presence lists on start and reconnect",
    ),
}


def repo_path(value):
    normalized = str(value).replace("\\", "/")
    path = PurePosixPath(normalized)
    if path.is_absolute() or ":" in normalized or ".." in path.parts or not path.parts:
        raise ValueError(f"Expected a repository-relative path: {value}")
    return path.as_posix()


def test_type(path):
    name = PurePosixPath(path).name
    if path.startswith("FrontEnd/e2e/") and name.endswith(".spec.ts"):
        return "browser"
    if path.startswith("FrontEnd/") and not path.startswith("FrontEnd/e2e/") and UNIT_FILE.fullmatch(name):
        return "vitest"
    if path.startswith("GF3.Tests/") and re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*Tests?\.cs", name):
        return "backend"
    return None


def select_paths(root, changed):
    """Return precise tests for local changes only when every path is classified."""
    selected = set()
    for path in changed:
        if path.startswith(SHARED_FRONTEND):
            return None
        if path in TEST_MAP:
            existing = [target for target in TEST_MAP[path] if (root / target).is_file()]
            if len(existing) != len(TEST_MAP[path]):
                return None
        elif path.startswith("FrontEnd/src/"):
            source = PurePosixPath(path)
            if test_type(path):
                matches = [path]
            else:
                basename = source.name.removesuffix(".module.css") if source.name.endswith(".module.css") else source.stem
                matches = [str(source.with_name(basename + suffix))
                           for suffix in (".test.tsx", ".test.ts", ".spec.tsx", ".spec.ts")]
            existing = [test for test in matches if (root / test).is_file()]
        elif test_type(path):
            existing = [path] if (root / path).is_file() else []
        else:
            return None
        if not existing:
            return None
        selected.update(existing)
    return sorted(selected) if selected else None


def plan(root: Path, profile: str, changed: list[str], evidence: Path, focus: str | None = None) -> list[dict]:
    if profile not in {"targeted", "full", "release", "gfctl"}:
        raise ValueError(f"Unknown verification profile: {profile}")
    if focus and profile != "targeted":
        raise ValueError("A focused test requires the targeted profile")
    root = root.resolve()
    evidence = evidence.resolve()
    frontend = root / "FrontEnd"
    steps = []

    def add(name, argv, cwd=root, *, deps, kind="build", report=None, **details):
        steps.append({
            "name": name, "argv": [str(argument) for argument in argv], "cwd": str(cwd),
            "reports": [[report[0], str(report[1])]] if report else [],
            "deps": [*deps, *TOOLS], "kind": kind, **details,
        })

    script = root / "scripts" / "agent" / "profiles.py"
    if profile == "release":
        jobs = release_jobs(root)
        add("exact-push-ci", [sys.executable, root / "scripts" / "agent" / "ci.py", "--release",
                              "--evidence-dir", evidence, "--timeout", "10800"],
            deps=("",), kind="ci", required_jobs=jobs,
            ci_identity={"event": "push", "workflow": "ci.yml"}, timeout=10860)
        return steps

    def gfctl_suite():
        report = evidence / "gfctl-local.xml"
        package = root / "tools" / "gfctl"
        add("gfctl-local", [sys.executable, "-B", script, "unittest", report, "tools/gfctl/tests"],
            deps=GFCTL, kind="test", report=("junit", report), timeout=600,
            env={"PYTHONPATH": str(package), "PYTHONDONTWRITEBYTECODE": "1"})

    if profile == "gfctl":
        gfctl_suite()
        return steps

    gfctl_changed = False
    if focus:
        focus = repo_path(focus)
        if not test_type(focus) or not (root / focus).is_file() or not (root / focus).resolve().is_relative_to(root):
            raise ValueError(f"Unsupported or missing focused test: {focus}")
        selected = [focus]
    elif profile == "targeted":
        normalized = [repo_path(path) for path in changed]
        tools_changed = any(path.startswith(TOOL_PATHS) for path in normalized)
        gfctl_changed = any(path.startswith(GFCTL) for path in normalized)
        product = [path for path in normalized if not path.startswith((*TOOL_PATHS, *GFCTL))]
        selected = select_paths(root, product) if product else ([] if tools_changed or gfctl_changed else None)
    else:
        selected = None

    def backend(path=None):
        label = "backend" if path is None else f"backend-{PurePosixPath(path).stem}"
        report = evidence / f"{label}.trx"
        expression = "Category!=LocalOnly"
        if path:
            expression += f"&FullyQualifiedName~.{PurePosixPath(path).stem}."
        add(label, ["dotnet", "test", "GF3.Tests/GF3.Tests.csproj", "--configuration", "Release",
                    "--filter", expression, "--logger", f"trx;LogFileName={report.name}",
                    "--results-directory", evidence],
            deps=BACKEND, kind="test", report=("trx", report), timeout=1800)

    def vitest(paths):
        report = evidence / "frontend-unit.json"
        add("frontend-unit", [sys.executable, script, "vitest", report, *[path.removeprefix("FrontEnd/") for path in paths]],
            frontend, deps=FRONTEND, kind="test", report=("vitest", report), timeout=1800,
            public_test_names=[name for path in paths for name in PUBLIC_UNIT_NAMES.get(path, ())])

    def browser_prepare():
        add("browser-api-prepare", ["dotnet", "publish", "../GF3.WebApi/WebApi.csproj", "-c", "Release",
                                    "-o", "../GF3.Tests/TestResults/e2e-web"], frontend,
            deps=BROWSER, timeout=1200)

    def browser(label, *args):
        report = evidence / f"{label}.json"
        add(label, [sys.executable, script, "playwright", report, *args],
            frontend, deps=BROWSER, kind="test", report=("playwright", report), timeout=3600,
            public_test_names=[f"[chromium] {title}" for path, title in RELEASE_CASES.values()
                               if args[0] == "focused" and path.removeprefix("FrontEnd/") in args[1:]])

    def browser_regression():
        browser_prepare()
        browser("browser-smoke", "smoke")
        for project, count in shard_counts(root).items():
            for index in range(1, count + 1):
                name = f"{project}-{index}"
                browser(f"browser-{name}", "shard", project, name)

    def junit(label, directory, deps):
        report = evidence / f"{label}.xml"
        add(label, [sys.executable, script, "unittest", report, directory],
            deps=deps, kind="test", report=("junit", report), timeout=600)

    def frontend_checks():
        add("frontend-lint", ["node", "node_modules/eslint/bin/eslint.js", "."], frontend, deps=FRONTEND)
        vitest([])
        add("frontend-types", ["node", "node_modules/typescript/bin/tsc", "-b"], frontend, deps=FRONTEND)

    if profile == "full" or (profile == "targeted" and not focus and tools_changed):
        junit("agent-tools", "scripts/agent", TOOL_PATHS)

    if gfctl_changed or ((root / "tools/gfctl").is_dir() and selected is None):
        gfctl_suite()

    if selected is not None:
        for path in selected:
            if test_type(path) == "backend":
                backend(path)
        units = [path for path in selected if test_type(path) == "vitest"]
        if units:
            vitest(units)
        specs = [path for path in selected if test_type(path) == "browser"]
        if specs:
            browser_prepare()
            browser("browser-focused", "focused", *[path.removeprefix("FrontEnd/") for path in specs])
        return steps

    if profile == "targeted" and product and all(path.startswith("FrontEnd/") for path in product):
        frontend_checks()
        if any(path.startswith(("FrontEnd/e2e/", "FrontEnd/scripts/", "FrontEnd/playwright")) for path in product):
            browser_regression()
        return steps

    if profile == "targeted" and not tools_changed:
        junit("agent-tools", "scripts/agent", TOOL_PATHS)
    backend()
    frontend_checks()
    junit("host-guard", "deploy/security/tests", ("deploy/",))
    junit("browser-evidence", "FrontEnd/scripts/ci-browser", FRONTEND)
    browser_regression()
    docker_host = "npipe:////./pipe/docker_engine" if os.name == "nt" else "unix:///var/run/docker.sock"
    add("docker-local-image", ["docker", "--host", docker_host, "build", "--tag", "gf3-agent:local-verify", "."],
        deps=DOCKER, timeout=3600, env={"DOCKER_CONTEXT": ""})
    return steps


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def complete_vitest(report, filters):
    cli = ["node", "node_modules/vitest/vitest.mjs"]
    discovered = report.with_suffix(".discovery.json")
    subprocess.run([*cli, "list", *filters, "--filesOnly", "--json", str(discovered)], check=True)
    def path_key(name):
        return os.path.normcase(str(Path(name).resolve()))

    expected = [path_key(item["file"]) for item in read_json(discovered)]
    if not expected or len(set(expected)) != len(expected):
        raise ValueError("Vitest discovery is empty or contains duplicate files")
    if filters and set(expected) != {path_key(name) for name in filters}:
        raise ValueError("Vitest discovery differs from the selected test files")
    result = subprocess.run([*cli, "run", *filters, "--maxWorkers=1", "--reporter=default",
                             "--reporter=json", "--outputFile.json", str(report)], check=False)
    if result.returncode:
        return result.returncode
    payload = read_json(report)
    suites = payload["testResults"]
    actual = [path_key(item["name"]) for item in suites]
    if (sorted(expected) != sorted(actual) or any(not item["assertionResults"] for item in suites)
            or sum(len(item["assertionResults"]) for item in suites) != payload["numTotalTests"]):
        raise ValueError("Vitest results omit discovered suites or cases")
    return 0


def load_browser_shards(frontend):
    helper = frontend / "scripts" / "ci-browser" / "shards.py"
    spec = importlib.util.spec_from_file_location("gf3_browser_shards", helper)
    shards = importlib.util.module_from_spec(spec)
    # The shard planner uses a sibling module, like its direct CI entrypoint.
    sys.path.insert(0, str(helper.parent))
    try:
        spec.loader.exec_module(shards)
    finally:
        sys.path.pop(0)
    return helper, shards


def complete_playwright(report, mode, selection):
    helper, shards = load_browser_shards(Path.cwd())
    cli = ["node", "node_modules/@playwright/test/cli.js", "test"]
    env = {**os.environ, "GF3_FULL": "true", "GF3_E2E_PREBUILT": "0", "CI": "1"}
    if mode == "shard":
        project, shard = selection
        directory = report.with_suffix(".plan")
        for name in ("GITHUB_OUTPUT", "GITHUB_SHA", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT"):
            env.pop(name, None)
        subprocess.run([sys.executable, str(helper), "plan", str(directory)], env=env, check=True)
        expected = set(read_json(directory / "plan.json")["shards"][shard])
        options = ["--project", project, "--test-list", str(directory / f"{shard}.txt")]
    else:
        options = (["--config", "playwright.smoke.config.ts"] if mode == "smoke" else
                   [*[re.escape(name) + "$" for name in selection], "--project", "chromium"])
        discovery = report.with_suffix(".discovery.json")
        env["PLAYWRIGHT_JSON_OUTPUT_FILE"] = str(discovery)
        subprocess.run([*cli, *options, "--list", "--reporter=json"], env=env, check=True)
        expected = set(shards.inventory(read_json(discovery)))
        if mode == "focused" and {json.loads(key)[1] for key in expected} != set(selection):
            raise ValueError("Browser discovery differs from the selected specs")
    env["PLAYWRIGHT_JSON_OUTPUT_FILE"] = str(report)
    result = subprocess.run([*cli, *options, "--workers=1", "--reporter=line,json"], env=env, check=False)
    if result.returncode:
        return result.returncode
    actual = shards.inventory(read_json(report))
    if not expected or set(actual) != expected:
        raise ValueError("Browser results omit expected cases")
    if mode == "smoke":
        shards.verify_smoke(discovery, report)
    elif mode == "shard":
        intentional = read_json(helper.with_name("intentional-skips.json"))
        for key, test in actual.items():
            reasons = sorted({row.get("description", "") for row in test["annotations"] if row["type"] == "skip"})
            if not (shards.passed(test) or
                    (test["status"] == test["expectedStatus"] == "skipped" and reasons and reasons == intentional.get(key))):
                raise ValueError(f"Browser shard {shard} contains an unsuccessful or unapproved skipped case")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runner", choices=("vitest", "playwright", "unittest"))
    parser.add_argument("report", type=Path)
    parser.add_argument("selection", nargs="*")
    args = parser.parse_args(argv)
    report = args.report.resolve()
    report.parent.mkdir(parents=True, exist_ok=True)
    try:
        if args.runner == "vitest":
            return complete_vitest(report, args.selection)
        if args.runner == "playwright":
            mode, *selection = args.selection
            return complete_playwright(report, mode, selection)
        from unittest_junit import run
        return run(report, args.selection[0])
    except subprocess.CalledProcessError as error:
        return error.returncode or 1
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"Incomplete verification evidence: {error}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
