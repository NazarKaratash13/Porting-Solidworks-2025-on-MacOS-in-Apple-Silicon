import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import ansys_student
import install_plan as planner


class CatalogTests(unittest.TestCase):
    def test_budget_boundary(self):
        with patch.object(planner.shutil, "disk_usage") as usage:
            usage.return_value.free = 300
            self.assertTrue(planner.plan(Path.cwd(), 200, 100)["install_budget_met"])
            result = planner.plan(Path.cwd(), 201, 100, probe=10)
            self.assertEqual(result["shortfall_bytes"], 1)
            self.assertTrue(result["probe_budget_met"])
            with self.assertRaises(ValueError):
                planner.plan(Path.cwd(), 1, -1)

    def test_archives_are_never_extracted(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            path = folder / "test.zip"
            with ZipFile(path, "w") as archive:
                for name in ansys_student.REQUIRED:
                    archive.writestr(name, b"x")
            result = planner.inspect("ansys-student-2027r1", path, folder, 0)
            self.assertEqual(result["budget"]["install_bytes"], ansys_student.INSTALL_RESERVE + len(ansys_student.REQUIRED))
            self.assertEqual(list(folder.iterdir()), [path])
            with ZipFile(path, "a") as archive:
                archive.writestr("../test.exe", b"x")
            with self.assertRaises(ValueError):
                planner.inspect("ansys-student-2027r1", path, folder, 0)

    def test_unknown_adapter_and_incomplete_kit(self):
        with tempfile.TemporaryDirectory() as work:
            for app in ("nx", "electrical", "solidworks-2025"):
                with self.assertRaises(ValueError):
                    planner.inspect(app, Path(work), Path(work), 0)
