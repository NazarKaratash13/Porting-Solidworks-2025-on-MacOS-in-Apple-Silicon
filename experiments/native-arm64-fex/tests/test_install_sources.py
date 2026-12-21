from pathlib import Path
import tempfile
import unittest

import disk_budget
import install_sources


class InstallSourcesTests(unittest.TestCase):
    def test_the_manifest_is_sound(self):
        components = install_sources.load()
        self.assertEqual(install_sources.shipped(components), ["engine"])
        for item in components:
            if any(word in item["what"] for word in ("SOLIDWORKS", "Toolbox", "Microsoft", "Office", "Arial")):
                self.assertNotEqual(item["source"], "release", item["id"])
        self.assertEqual(sorted(install_sources.pending(components)), ["caladea", "carlito", "liberation-fonts"])

    def test_check_refuses_bad_entries(self):
        bad = {"components": [
            {"id": "a", "source": "somewhere"},
            {"id": "a", "source": "release"},
            {"id": "f", "source": "free_download", "licence": "OFL", "project": "https://x", "url": "https://x/f.zip"},
            {"id": "g", "source": "free_download", "licence": "OFL", "project": "https://x",
             "url": "http://x/g.zip", "sha256": "0" * 64},
            {"id": "h", "source": "free_download"}]}
        problems = install_sources.check(bad)
        self.assertEqual(len(problems), 5, problems)


class DiskBudgetTests(unittest.TestCase):
    def test_plan_keeps_the_reserve(self):
        gib = disk_budget.GIB
        self.assertTrue(disk_budget.plan("/", 10 * gib, free=40 * gib)["ok"])
        short = disk_budget.plan("/", 10 * gib, free=30 * gib)
        self.assertEqual((short["ok"], short["short_by"]), (False, 5 * gib))
        self.assertIn("free 5.0 GiB more", disk_budget.describe(short))
        self.assertIn("stays free", disk_budget.describe(disk_budget.plan("/", gib, free=40 * gib)))

    def test_plan_of_a_folder_not_made_yet(self):
        with tempfile.TemporaryDirectory() as root:
            result = disk_budget.plan(Path(root) / "a/b/c", 0, reserve=0)
            self.assertTrue(result["ok"])

    def test_folder_size_counts_files_not_links(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            (root / "a").mkdir()
            (root / "a/one").write_bytes(b"x" * 100_000)
            (root / "link").symlink_to(root / "a/one")
            size = disk_budget.folder_size(root)
            self.assertGreaterEqual(size, 100_000)
            self.assertLess(size, 200_000)
            self.assertGreater(disk_budget.folder_size(root, limit=10), 10)


if __name__ == "__main__":
    unittest.main()
