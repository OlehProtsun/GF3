import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import zipfile


MODULE = Path(__file__).resolve().parents[1] / "pipeline/package_review.py"
SPEC = importlib.util.spec_from_file_location("gfctl_archive", MODULE)
pack = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(pack)


class ReviewArchive(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.gallery = self.root / "gallery"
        self.gallery.mkdir()
        (self.gallery / "index.html").write_text("<html>GF DEMO</html>", encoding="utf-8")
        self.revision = "a" * 40
        self.metadata = {"revision": self.revision, "state": "verified clean checkout", "worktree_dirty":False}
        (self.gallery / "revision.json").write_text(json.dumps(self.metadata), encoding="utf-8")
        self.entries = []
        for width, height, count in ((120, 36, 24), (80, 24, 3)):
            for idx in range(count):
                base = f"{width}x{height}-panel-{idx}"
                svg = b"<svg></svg>"
                txt = b"synthetic terminal\n"
                (self.gallery / (base + ".svg")).write_bytes(svg)
                (self.gallery / (base + ".txt")).write_bytes(txt)
                self.entries.append({"file": base + ".svg", "sha256": pack.sha(svg), "text_sha256": pack.sha(txt), "revision":self.revision})
        self.save_entries()

    def save_entries(self):
        (self.gallery / "index.json").write_text(
            json.dumps({"revision": self.revision, "renders": self.entries}), encoding="utf-8")

    def test_strict_source_allowlist_and_sensitive_content(self):
        self.assertTrue(pack.source_allowed("tools/gfctl/gfctl/cli/core.py"))
        for path in ("../../foo.py", "tools/gfctl/.env.py", "tools/gfctl/.git/foo.py",
                     "tools/gfctl/tokens.zip", "tools/gfctl/real.db", "unrelated/run.py"):
            self.assertFalse(pack.source_allowed(path), path)
        with self.assertRaises(ValueError):
            pack.safe_text("synthetic", b"gh" + b"p_" + b"A" * 36)

    def test_checks_wide_and_narrow_and_refuses_mixed_revisions(self):
        files = pack.gallery_entries(self.gallery, self.revision)
        self.assertEqual(len(files), 57)
        with self.assertRaisesRegex(ValueError, "revision"):
            pack.gallery_entries(self.gallery, "b" * 40)

    def test_refuses_draft_even_at_matching_head(self):
        (self.gallery / "revision.json").write_text(
            json.dumps({**self.metadata, "state":"draft", "worktree_dirty":True}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "draft"):
            pack.gallery_entries(self.gallery, self.revision)

    def test_checks_both_render_hashes(self):
        (self.gallery / "80x24-panel-0.txt").write_text("different", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "text render checksum"):
            pack.gallery_entries(self.gallery, self.revision)

    def test_refuses_duplicates_and_external_links(self):
        self.entries[0] = self.entries[1]
        self.save_entries()
        with self.assertRaisesRegex(ValueError, "duplicate"):
            pack.gallery_entries(self.gallery, self.revision)
        (self.gallery / "index.html").write_text(
            '<img src="https://invalid.example/x">', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "external"):
            pack.gallery_entries(self.gallery, self.revision)

    def test_diff_scans_metadata_not_its_own_source(self):
        source = b'diff --git a/archive.py b/archive.py\n+pattern = "GIT binary patch"\n'
        self.assertEqual(pack.checked_patch(source), source)
        for marker in (b"GIT binary patch", b"Binary files a/test and b/test differ"):
            with self.subTest(marker=marker), self.assertRaisesRegex(ValueError, "binary content"):
                pack.checked_patch(b"diff --git a/test b/test\n" + marker + b"\n")

    def test_archive_has_verified_inventory_and_no_overwrite(self):
        output = self.root / "GFCTL-v2-Implementation-Review.zip"
        evidence = pack.write_checked(output, {"README.md": b"synthetic"})
        self.assertEqual(evidence["files"], 2)
        with zipfile.ZipFile(output) as z:
            self.assertEqual(set(z.namelist()), {"README.md", "MANIFEST.json"})
            self.assertEqual(z.testzip(), None)
        with self.assertRaisesRegex(ValueError, "overwrite"):
            pack.write_checked(output, {"README.md": b"overwrite"})
