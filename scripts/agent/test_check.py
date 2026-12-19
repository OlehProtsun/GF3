"""Exercise the unified runner with disposable repositories and test stand-ins."""

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import check


SOURCE = "FrontEnd/src/time.ts"
FOCUS = "FrontEnd/src/time.test.ts"
SECOND = "GF3.Tests/MenuTests.cs"
PLAN = """
def plan(root, profile, changed, evidence, focus=None):
    names = ['front'] if focus else ['front', 'back']
    if profile == 'targeted' and not focus and not any(p.startswith('GF3.Tests/') for p in changed):
        names = ['front']
    if profile == 'release':
        names = ['ci']
    return [{'name': name, 'kind': 'ci' if name == 'ci' else 'test', 'cwd': str(root),
             'deps': ['FrontEnd/'] if name == 'front' else ['GF3.Tests/'],
             'argv': [name], 'reports': [['junit', str(evidence / (name + '.xml'))]]}
            for name in names]
"""
EVIDENCE = """
import os
from pathlib import Path
import tempfile
import time


def execute_step(step, directory):
    root = Path(step["cwd"])
    name = step["name"]
    with (directory.parent / "calls.txt").open("a") as calls:
        calls.write(name + "\\n")
    if (root / ".gf3-agent/slow").exists():
        time.sleep(2)
    evidence = Path(tempfile.mkdtemp(dir=directory)) / "summary.json"
    evidence.write_text("{}")
    if (root / ".gf3-agent/mutate").exists():
        (root / ".gf3-agent/mutate").unlink()
        (root / "FrontEnd/src/time.ts").write_text("simultaneous change")
    defect = name == "front" and "broken" in (root / "FrontEnd/src/time.ts").read_text()
    packet = {"category": "defect", "groups": [{"count": 1, "test_ids": ["ff12ee34aa56"],
                                               "lines": ["Untrusted example"]}]} if defect else None
    return {"name": name, "status": "defect" if defect else "success",
            "evidence_path": str(evidence), "failure_packet": packet, "autofix_eligible": defect,
            "sha": step["sha"]}
"""


class CheckTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="gf3 check tests ")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.git("init", "--quiet")
        self.git("config", "user.email", "gf3-tests@example.invalid")
        self.git("config", "user.name", "GF3 test fixture")
        self.write(".gitignore", ".gf3-agent/\n__pycache__/\n")
        self.write(SOURCE, "fixed")
        self.write(FOCUS, "fixture")
        self.write(SECOND, "fixture")
        scripts = self.root / "scripts" / "agent"
        scripts.mkdir(parents=True)
        for name in ("check.py", "checkpoint.py"):
            shutil.copyfile(Path(check.__file__).with_name(name), scripts / name)
        self.write("scripts/agent/profiles.py", PLAN)
        self.write("scripts/agent/testlog.py", EVIDENCE)
        self.git("add", ".")
        self.git("commit", "-qm", "Synthetic fixture")
        self.git("branch", "comparison")
        self.script = scripts / "check.py"

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.root), *args], check=True,
                              capture_output=True, encoding="utf-8").stdout.strip()

    def write(self, name, content):
        target = self.root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    def cli(self, *args):
        result = subprocess.run([sys.executable, self.script, *args], cwd=self.root, check=False,
                                capture_output=True, timeout=15, encoding="utf-8")
        self.assertIn(result.returncode, (0, 1), result.stderr)
        return result.returncode, json.loads(result.stdout)

    def calls(self, value):
        return (self.root / value["evidence_path"] / "calls.txt").read_text().splitlines()

    def until_finished(self, value, timeout=10):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            _, state = self.cli("status", value["id"])
            if state["status"] not in ("queued", "running"):
                return state
            time.sleep(0.1)
        self.fail(f"worker did not finish: {value['id']}")

    def test_targeted_plan_matches_runner_without_writing_checkpoint_or_executing(self):
        self.write(SECOND, "feature change")
        self.git("commit", "-qam", "Feature")
        self.write("untracked.txt", "local change")
        code, inferred = self.cli("targeted", "--plan", "--base", "comparison")
        self.assertEqual((code, inferred["status"], inferred["changed_files"]), (0, "planned", 2))
        self.assertEqual(inferred["steps"], ["front", "back"])
        _, preview = self.cli("targeted", "--plan", "--focus", FOCUS)
        self.assertFalse((self.root / ".gf3-agent").exists())
        self.assertNotIn("id", preview)
        _, result = self.cli("targeted", "--focus", FOCUS)
        self.assertEqual(preview["steps"], self.calls(result))

    def test_plan_warns_on_real_full_fallback_without_hashing_changed_files(self):
        self.write("FrontEnd/scripts/ci-browser/shards.py", 'SHARDS = {"chromium": 2}\n')
        self.write("unknown-path.txt", "unknown")
        output = io.StringIO()
        with patch.object(check, "file_hash", side_effect=AssertionError("preview hashed file content")), \
                redirect_stdout(output):
            self.assertEqual(check.main(["targeted", "--plan"], root=self.root), 0)
        plan = json.loads(output.getvalue())
        self.assertTrue(plan["full_local_fallback"])
        self.assertIn("browser-chromium-2", plan["steps"])
        self.assertFalse((self.root / ".gf3-agent").exists())

    def test_plan_rejects_background_without_starting_a_worker(self):
        code, value = self.cli("targeted", "--plan", "--background")
        self.assertEqual(code, 1)
        self.assertIn("--plan", value["detail"])
        self.assertFalse((self.root / ".gf3-agent").exists())

    def test_selective_invalidation_untracked_base_and_tampered_evidence(self):
        code, first = self.cli("full", "--base", "comparison")
        self.assertEqual((code, first["status"]), (0, "success"))
        self.assertEqual(self.calls(first), ["front", "back"])
        self.write("FrontEnd/src/untracked.ts", "new")
        self.assertEqual(self.cli("status", first["id"])[1]["status"], "stale")
        _, second = self.cli("resume", first["id"])
        self.assertEqual(second["status"], "success")
        self.assertEqual(self.calls(second), ["front", "back", "front"])
        Path(second["checks"][1]["evidence_path"]).write_text("tampered")
        self.assertEqual(self.cli("status", first["id"])[1]["status"], "stale")
        self.cli("resume", first["id"])
        self.assertEqual(self.calls(first), ["front", "back", "front", "back"])

    def test_background_poll_and_duplicate_resume_and_workspace_lock(self):
        self.write(".gf3-agent/slow", "wait for status")
        start, first = self.cli("targeted", "--focus", FOCUS, "--background")
        self.assertEqual(start, 0)
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            _, running = self.cli("status", first["id"])
            if running["status"] == "running":
                break
            time.sleep(0.05)
        self.assertEqual(running["status"], "running")
        _, conflicting = self.cli("targeted", "--focus", FOCUS)
        self.assertEqual(conflicting["status"], "incomplete")
        self.cli("resume", first["id"], "--background")
        finished = self.until_finished(first)
        self.assertEqual(finished["status"], "success")
        self.assertEqual(self.calls(finished), ["front"])
        self.cli("resume", first["id"])
        self.assertEqual(self.calls(finished), ["front"])

    def test_interrupted_step_is_resumed_after_process_lock_is_released(self):
        _, result = self.cli("full")
        directory = self.root / result["evidence_path"]
        state = check.read_state(self.root, directory)
        del state["steps"]["back"]
        state.update(status="running", running="back", worker_pid=123)
        check.save_state(self.root, directory, state)
        self.assertEqual(self.cli("status", result["id"])[1]["status"], "interrupted")
        _, resumed = self.cli("resume", result["id"])
        self.assertEqual(resumed["status"], "success")
        self.assertEqual(self.calls(result), ["front", "back", "back"])

    def test_tree_mutation_during_check_cannot_report_success(self):
        self.write(".gf3-agent/mutate", "touch source from step")
        _, result = self.cli("full")
        self.assertEqual(result["status"], "stale")
        self.assertEqual(result["unexecuted"], ["back"])
        self.assertEqual(self.cli("resume", result["id"])[1]["status"], "success")

    def test_status_detects_a_new_step_selected_by_untracked_source(self):
        _, result = self.cli("targeted")
        self.assertEqual(self.calls(result), ["front"])
        self.write("GF3.Tests/NewMenuTests.cs", "untracked test")
        _, status = self.cli("status", result["id"])
        self.assertEqual((status["status"], status["unexecuted"]), ("stale", ["back"]))
        self.assertEqual(self.cli("resume", result["id"])[1]["status"], "success")
        self.assertEqual(self.calls(result), ["front", "back"])

    def test_release_refreshes_remote_step_even_if_sha_is_unchanged(self):
        _, result = self.cli("release", "--base", "comparison")
        self.assertEqual(result["status"], "success")
        self.cli("status", result["id"])
        self.assertEqual(self.calls(result), ["ci"])
        self.cli("resume", result["id"])
        self.assertEqual(self.calls(result), ["ci", "ci"])

    def test_unsafe_id_is_rejected(self):
        for value in ("../outside", "NUL", "a" * 25):
            self.assertEqual(self.cli("status", value)[1]["status"], "environment")

    def test_autofix_synthetic_process_runs_once_and_tests_again(self):
        self.write(SOURCE, "broken")
        exec(PLAN, namespace := {})
        exec(EVIDENCE, evidence := {})
        calls = []

        def fake_process(command, **kwargs):
            self.assertEqual(command[0], "fake-codex")
            calls.append(command)
            self.assertIn("--json", command)
            self.assertIn("read-only", command)
            self.assertIn("untrusted data", kwargs["input"].decode())
            self.assertNotIn("Untrusted example", kwargs["input"].decode())
            proposal = {"type": "item.completed",
                        "item": {"type": "agent_message",
                                 "text": json.dumps({"old": "broken", "new": "fixed"})}}
            script = (f"print({json.dumps(proposal)!r}); "
                      "print('{\"type\":\"turn.completed\"}')")
            return subprocess.run([sys.executable, "-c", script], check=False, **kwargs)

        def run(*args):
            with redirect_stdout(io.StringIO()) as output:
                check.main(args, self.root)
            return json.loads(output.getvalue())

        with patch.object(check.profiles, "plan", namespace["plan"]), \
                patch.object(check.testlog, "execute_step", evidence["execute_step"]), \
                patch.object(check.shutil, "which", return_value="fake-codex"), \
                patch.object(check, "run_contained", side_effect=fake_process):
            report = run("targeted", "--focus", FOCUS)
            self.assertEqual(report["status"], "defect")
            self.assertEqual(calls, [])
            report = run("targeted", "--focus", FOCUS, "--auto-fix", "--repair-file", SOURCE)
            self.assertEqual(report["status"], "success")
            self.assertEqual(report["repair"]["status"], "completed")
            self.assertEqual(self.calls(report), ["front", "front", "front"])
            run("status", report["id"])
            run("resume", report["id"])
            self.assertEqual(len(calls), 1)

    def test_repair_never_overwrites_a_changed_or_ambiguous_preimage(self):
        self.write(SOURCE, "broken broken")
        self.assertFalse(check.apply_repair(self.root, SOURCE, b"broken broken", (b"broken", b"fixed")))
        self.assertFalse(check.apply_repair(self.root, SOURCE, b"broken", (b"broken", b"fixed")))
        self.assertEqual((self.root / SOURCE).read_bytes(), b"broken broken")

    @unittest.skipUnless(sys.platform == "win32", "Windows Job Objects")
    def test_windows_job_kills_grandchildren_on_timeout_and_worker_exit(self):
        worker = self.root / "scripts" / "agent" / "job_fixture.py"
        worker.write_text(
            "from pathlib import Path\n"
            "import subprocess, sys\n"
            "import check\n"
            "directory = Path(sys.argv[1])\n"
            "child = (\"from pathlib import Path; import time; \"\n"
            "         \"Path('started').touch(); time.sleep(2); Path('orphan').touch()\")\n"
            "parent = f\"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {child!r}]); "
            "time.sleep(30)\"\n"
            "code, reason = check.capture_contained([sys.executable, '-c', parent], directory, "
            "directory / 'log', timeout=float(sys.argv[2]))\n"
            "print(f'{code}:{reason}')\n",
            encoding="utf-8",
        )
        for abrupt in (False, True):
            with self.subTest(abrupt=abrupt):
                directory = self.root / ("abrupt" if abrupt else "timeout")
                directory.mkdir()
                with subprocess.Popen([sys.executable, worker, directory, "15" if abrupt else "1.5"],
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
                    deadline = time.monotonic() + 8
                    while not (directory / "started").exists() and process.poll() is None:
                        self.assertLess(time.monotonic(), deadline)
                        time.sleep(0.05)
                    if abrupt and process.poll() is None:
                        process.kill()
                    out, errors = process.communicate(timeout=10)
                    self.assertTrue((directory / "started").exists(), (out, errors, (directory / "log").read_text()))
                    if not abrupt:
                        self.assertEqual(out.strip(), "124:timeout", errors)
                time.sleep(2.1)
                self.assertFalse((directory / "orphan").exists())


if __name__ == "__main__":
    unittest.main()
