from copy import deepcopy
import json
from pathlib import Path
import unittest

from archived_dependencies import bootstrap


class PinnedBootstrapTests(unittest.TestCase):
    def setUp(self):
        self.lock=json.loads((Path(__file__).resolve().parents[2]/"package-lock.json").read_bytes())

    def test_isolated_ci_uses_exact_same_tarball_and_version(self):
        p,s=bootstrap(self.lock)
        original=self.lock["packages"]["node_modules/playwright-core"]
        self.assertEqual(p["dependencies"]["playwright-core"],original["version"])
        self.assertEqual(set(s["packages"]),{"","node_modules/playwright-core"})
        self.assertEqual(s["packages"]["node_modules/playwright-core"]["integrity"],original["integrity"])

    def test_changed_distribution_or_transitive_package_requires_review(self):
        for k,v in (("resolved","https://example.invalid/other"),("integrity","no verified tarball"),
                    ("dependencies",{"some-new-runtime-package":"1"}),("hasInstallScript",True)):
            d=deepcopy(self.lock);d["packages"]["node_modules/playwright-core"][k]=v
            with self.subTest(k=k),self.assertRaises(ValueError):bootstrap(d)
