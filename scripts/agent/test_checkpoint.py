import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).with_name("checkpoint.py").resolve()


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name)
        self.git("init", "--initial-branch=main")
        self.write(".gitignore", "/.gf3-agent/\n")
        self.write("feature.txt", "base\n")
        self.write("unrelated.txt", "base\n")
        self.git("add", ".")
        self.git("commit", "-m", "baseline")
        self.initial = {
            "goal": "Finish one bounded task",
            "acceptance_criteria": ["Targeted checks pass"],
            "mode": "B",
            "completed_stages": ["implementation"],
            "changed_files": ["feature.txt"],
            "decisions": ["Use existing entry point"],
            "pending_checks": ["CI"],
            "blockers": [],
            "next_action": "Verify CI",
            "ci_run_id": 450,
        }

    def write(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def git(self, *args):
        return subprocess.run(
            ["git", "-c", "user.name=Checkpoint Test", "-c", "user.email=checkpoint@example.test",
             "-c", "commit.gpgsign=false", *args],
            cwd=self.root, capture_output=True, check=True, text=True,
        ).stdout.strip()

    def run_checkpoint(self, *args, patch=None, code=0):
        response = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), *args],
            input=None if patch is None else json.dumps(patch),
            cwd=self.root, capture_output=True, check=False, text=True,
        )
        self.assertEqual(response.returncode, code, response.stderr or response.stdout)
        return json.loads(response.stdout) if response.stdout else response.stderr

    def save(self, *tests, task_id="example"):
        self.run_checkpoint("save", task_id, patch={**self.initial, "tests": tests})

    def resume(self, *args, code=0):
        return self.run_checkpoint("resume", *args, code=code)

    def test_resume_reuses_recorded_pass_when_dirty_checkout_matches(self):
        self.write("feature.txt", "staged change\n")
        self.git("add", "feature.txt")
        self.write("feature.txt", "staged then edited\n")
        self.write(".gf3-agent/logs/check.txt", "full log is local\n")
        self.save({"id": "targeted", "command": "run targeted check", "result": "passed",
                   "log_paths": [".gf3-agent/logs/check.txt"]})
        saved = self.resume()
        self.assertEqual(saved["status"], "resume")
        self.assertTrue(saved["checkout_matches"])
        checkpoint = saved["checkpoint"]
        self.assertEqual(checkpoint["base_sha"], self.git("rev-parse", "HEAD"))
        self.assertEqual(checkpoint["current_sha"], checkpoint["base_sha"])
        self.assertTrue(checkpoint["worktree"]["dirty"])
        self.assertEqual(checkpoint["completed_stages"], ["implementation"])
        self.assertEqual(checkpoint["pending_checks"], ["CI"])
        self.assertEqual(checkpoint["ci_run_id"], 450)
        self.assertEqual(checkpoint["next_action"], "Verify CI")
        self.assertEqual(saved["checks"], [{"id": "targeted", "rerun_reason": None}])
        self.assertNotIn(".gf3-agent", self.git("status", "--porcelain", "--untracked-files=all"))
        self.assertNotIn("staged then edited", json.dumps(saved))

    def test_same_git_status_with_changed_content_invalidates_test(self):
        self.write("feature.txt", "changed content A\n")
        self.write("private-scratch.txt", "never record these contents\n")
        self.save({"id": "targeted", "command": "run targeted check", "result": "passed"})
        first_status = self.git("status", "--porcelain")
        self.write("private-scratch.txt", "different untracked contents\n")
        self.assertEqual(self.git("status", "--porcelain"), first_status)
        saved = self.resume("example")
        self.assertFalse(saved["checkout_matches"])
        self.assertEqual(saved["checks"][0]["rerun_reason"], "checkout_changed_or_unverified")
        self.assertNotIn("private-scratch.txt", json.dumps(saved))

    def test_staged_bytes_change_under_same_status(self):
        self.write("feature.txt", "staged content A\n")
        self.git("add", "feature.txt")
        self.save({"id": "staged", "command": "run check", "result": "passed"})
        first_status = self.git("status", "--porcelain")
        self.write("feature.txt", "staged content B\n")
        self.git("add", "feature.txt")
        self.assertEqual(self.git("status", "--porcelain"), first_status)
        self.assertFalse(self.resume("example")["checkout_matches"])

    def test_only_declared_unchanged_inputs_and_confirmed_conditions_are_reused(self):
        self.save(
            {"id": "targeted", "command": "run targeted check", "result": "passed",
             "inputs": ["feature.txt"], "conditions": {"runner": "local"}},
            {"id": "whole", "command": "run whole check", "result": "passed"},
            {"id": "failed", "command": "run failed check", "result": "failed"},
        )
        self.write("unrelated.txt", "different content\n")
        self.git("add", "unrelated.txt")
        self.git("commit", "-m", "independent change")
        self.run_checkpoint("save", "example", patch={"mode": "D", "next_action": "Confirm conditions"})
        saved = self.resume("example", "--condition", "runner=local")
        self.assertTrue(saved["checkout_matches"])
        self.assertNotEqual(saved["checkpoint"]["base_sha"], saved["checkpoint"]["current_sha"])
        self.assertEqual(
            [check["rerun_reason"] for check in saved["checks"]],
            [None, "checkout_changed_or_unverified", "previous_result_not_passed"],
        )
        self.assertEqual(self.resume("example")["checks"][0]["rerun_reason"], "conditions_changed_or_unconfirmed")
        self.write("feature.txt", "relevant change\n")
        self.assertEqual(
            self.resume("example", "--condition", "runner=local")["checks"][0]["rerun_reason"],
            "inputs_changed_or_unverified",
        )

    def test_ambiguous_tasks_and_branch_mismatch_do_not_resume(self):
        self.save(task_id="one")
        self.save(task_id="two")
        self.assertEqual(self.resume(code=1), {"status": "select_task", "task_ids": ["one", "two"]})
        self.run_checkpoint("save", "one", patch={"status": "complete"})
        self.assertEqual(self.resume()["checkpoint"]["task_id"], "two")
        self.git("checkout", "-b", "different")
        self.assertEqual(self.resume(code=1)["status"], "no_matching_task")
        self.assertEqual(self.resume("two", code=1)["status"], "branch_mismatch")
        self.assertIn("another branch", self.run_checkpoint("save", "two", patch={}, code=2))

    def test_refuses_unignored_location_and_path_traversal(self):
        self.write(".gitignore", "")
        self.assertIn("Git-ignored", self.run_checkpoint("save", "example", patch=self.initial, code=2))
        self.assertFalse((self.root / ".gf3-agent").exists())
        self.write(".gitignore", "/.gf3-agent/\n")
        patch = {
            **self.initial,
            "tests": [{"id": "unsafe", "command": "unsupported", "result": "passed", "inputs": ["../outside"]}],
        }
        self.assertIn("without traversal", self.run_checkpoint("save", "example", patch=patch, code=2))
        self.assertFalse((self.root / ".gf3-agent").exists())


if __name__ == "__main__":
    unittest.main()
