"""Required non-root single-host qualification; native KVM remains a separate proof."""
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

# The actual Docker CLI witness requires a pinned executable and a private loopback
# namespace. It has a dedicated native qualification; never silently skip it here.
NATIVE_ONLY = {"test_single_host_observation_docker_cli.py"}
REQUIRED = {
    "test_same_host_cache_cleanup.py", "test_storage_ui.py", "test_storage_worker.py",
    "test_production_authority_boundaries.py",
    "test_single_host_backup_history.py", "test_single_host_deploy_tui.py",
    "test_single_host_guard.py", "test_single_host_guard_tui.py",
    "test_single_host_lifecycle.py", "test_single_host_lifecycle_workload.py",
    "test_single_host_observation.py", "test_single_host_rollback_qualification.py",
    "test_single_host_storage_images.py", "test_single_host_tui.py",
}


def main():
    modules = REQUIRED | ({p.name for p in HERE.glob("test_single_host_*.py")} - NATIVE_ONLY)
    if not all((HERE / name).is_file() for name in modules):
        raise SystemExit("required single-host module missing")
    loader = unittest.TestLoader()
    suite = unittest.TestSuite(loader.discover(str(HERE), pattern=name) for name in sorted(modules))
    if suite.countTestCases() == 0:
        raise SystemExit("empty qualification")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.skipped:
        print("Required single-host qualification cannot be skipped", file=sys.stderr)
    return int(not result.wasSuccessful() or bool(result.skipped))


if __name__ == "__main__":
    raise SystemExit(main())
