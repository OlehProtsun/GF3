"""Run GFCTL's packaged local Python tests or synthetic TUI without an original checkout."""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import time
import unittest


def run(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("test", "demo"))
    parser.add_argument("--verbose", action="store_true", help="show local test diagnostics; not included in evidence")
    args = parser.parse_args(argv)
    if not sys.flags.isolated or not sys.dont_write_bytecode:
        parser.error("invoke with python -I -B to ignore ambient PYTHONPATH and user site")
    pkg = Path(__file__).resolve().parents[1]
    root = pkg.parents[1]
    if not (root / ".github/workflows/ci.yml").is_file() or not (root / "deploy/security/gf3_maintenance.py").is_file():
        parser.error("incomplete replay tree; never fall back to another checkout")
    os.chdir(root)
    sys.path.insert(0, str(pkg))
    os.environ.update({"PIP_NO_INDEX":"1", "PIP_DISABLE_PIP_VERSION_CHECK":"1", "PYTHONDONTWRITEBYTECODE":"1",
                       "PYTHONNOUSERSITE":"1", "GIT_CONFIG_NOSYSTEM":"1", "GIT_CONFIG_GLOBAL":os.devnull,
                       "GIT_CEILING_DIRECTORIES":str(root.parent), "GIT_TERMINAL_PROMPT":"0"})
    for key in ("PYTHONPATH", "PYTHONHOME", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE",
                "DOCKER_HOST", "DOCKER_CONTEXT", "SSH_AUTH_SOCK", "GH_TOKEN", "GITHUB_TOKEN"):
        os.environ.pop(key, None)
    import gfctl
    if not Path(gfctl.__file__).resolve().is_relative_to(pkg):
        raise SystemExit("refusing GFCTL code external to the replay tree")
    if args.command == "demo":
        from gfctl.cli import main
        return main(["demo"])
    diag = io.StringIO()
    start = time.monotonic()
    with contextlib.redirect_stdout(diag), contextlib.redirect_stderr(diag):
        suite = unittest.defaultTestLoader.discover(str(pkg / "tests"), pattern="test_*.py")
        result = unittest.TextTestRunner(stream=diag, verbosity=2 if args.verbose else 1).run(suite)
    if args.verbose:
        print(diag.getvalue(), file=sys.stderr)
    import_paths = [m.__file__ for name, m in sys.modules.items()
                    if (name == "gfctl" or name.startswith("gfctl.")) and getattr(m, "__file__", None)]
    bad = [p for p in import_paths if not Path(p).resolve().is_relative_to(pkg)]
    ok = result.wasSuccessful() and not bad and result.testsRun > 0
    skipped = [{"id": t.id(), "reason": str(reason)[:300]} for t, reason in result.skipped]
    code = "FAIL" if not ok else "PASS_WITH_SKIPS" if skipped or result.expectedFailures else "PASS"
    failures = [t.id() for t, trace in result.failures]
    errors = [t.id() for t, trace in result.errors]
    print(json.dumps({"schema":1,"scope":"packaged Python discovery only; not installed/lab/production acceptance",
                      "status":code,"python":sys.version.split()[0],"platform":sys.platform,
                      "tests":result.testsRun, "failures":failures, "errors":errors,
                      "skips":skipped, "expected_failures":[t.id() for t,_ in result.expectedFailures],
                      "unexpected_successes":[t.id() for t in result.unexpectedSuccesses],
                      "gfctl_imports_within_staged_package":not bool(bad),
                      "elapsed_s":round(time.monotonic()-start,2)}, sort_keys=True))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(run())
