from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tool_ci import changed_areas, classify


DASHBOARD = "tools/gfctl/tool-ui/dashboard.py"
CORE = "tools/gfctl/tool-core/console.py"
APP = "GF3.WebApi/Startup.cs"


class ToolCI(unittest.TestCase):
    def setUp(self):
        self.repo = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.git("init", "--quiet")
        for key, value in (("user.name", "Tool CI"), ("user.email", "tool-ci@example.invalid"),
                           ("commit.gpgsign", "false"), ("core.autocrlf", "false")):
            self.git("config", key, value)
        self.write(DASHBOARD, "title = 'GF3'")
        self.write(APP, "synthetic APP content")
        self.base = self.commit()

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args], text=True,
                                       stderr=subprocess.DEVNULL).strip()

    def write(self, name, contents):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents, encoding="utf-8")

    def commit(self):
        self.git("add", "--all")
        self.git("commit", "--quiet", "-m", "fixture")
        return self.git("rev-parse", "HEAD")

    def test_ui_edit_and_deletion_use_focused_checks(self):
        self.write(DASHBOARD, "title = 'GF3 Control'")
        one = self.commit()
        (self.repo / DASHBOARD).unlink()
        two = self.commit()
        for base, head in ((one, two), (self.base, two)):
            self.assertEqual(classify(self.repo, base, head), {
                "kind": "gfctl-tool-ci-scope/1", "base": base, "source": head,
                "areas": ["ui"], "tool_checks": "ui", "app_ci_required": False,
            })

    def test_rename_checks_both_old_and_new_paths(self):
        destination = "tools/gfctl/tool-ui/renamed.py"
        self.git("mv", APP, destination)
        value = classify(self.repo, self.base, self.commit())
        self.assertEqual(value["areas"], ["app", "ui"])
        self.assertTrue(value["app_ci_required"])

    def test_range_includes_core_edit_before_ui_only_commit(self):
        self.write(CORE, "api_version = 1")
        one = self.commit()
        self.write(DASHBOARD, "title = 'GF3 Control'")
        two = self.commit()
        result = classify(self.repo, self.base, two)
        self.assertEqual(result["areas"], ["core", "ui"])
        self.assertEqual(result["tool_checks"], "extended")
        self.assertFalse(result["app_ci_required"])
        self.assertEqual(classify(self.repo, one, two)["tool_checks"], "ui")
        self.assertEqual(result, classify(self.repo, self.base, two))

    def test_shared_runtime_workflow_permissions_and_unknown_require_app_ci(self):
        self.write("tools/gfctl/requirements-tui.lock", "dependency pin")
        self.write(".github/workflows/gfctl-tool.yml", "workflow change")
        self.write(".github/gfctl_publisher/policy.py", "policy change")
        self.write("unknown-area/entry.py", "unclassified change")
        result = classify(self.repo, self.base, self.commit())
        self.assertEqual(result["areas"], ["shared", "unknown"])
        self.assertTrue(result["app_ci_required"])
        self.git("update-index", "--chmod=+x", DASHBOARD)
        self.git("commit", "--quiet", "-m", "change file mode")
        self.assertEqual(classify(self.repo, result["source"], self.git("rev-parse", "HEAD"))["areas"],
                         ["shared", "ui"])

    def test_missing_base_or_shallow_history_requires_app_ci(self):
        self.write(DASHBOARD, "title = 'GF3 Control'")
        head = self.commit()
        for base in ("0" * 40, "1" * 40, "HEAD", ""):
            self.assertEqual(classify(self.repo, base, head)["areas"], ["unknown"])
        self.write(".git/shallow", f"{head}\n")
        self.assertEqual(self.git("rev-parse", "--is-shallow-repository"), "true")
        result = classify(self.repo, self.base, head)
        self.assertEqual(result["areas"], ["unknown"])
        self.assertTrue(result["app_ci_required"])

    def test_raw_parser_refuses_truncated_rename(self):
        header = b":100644 100644 " + b"a" * 40 + b" " + b"a" * 40 + b" R100\0"
        with self.assertRaises(ValueError):
            changed_areas(header + b"GF3.WebApi/Startup.cs\0")
