import json
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import unittest
import zipfile

import ansys_student as ansys


class AnsysStudentMediaTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.zip = self.folder / "Student.zip"

    def write(self, extras=(), omitted=()):
        with zipfile.ZipFile(self.zip, "w") as archive:
            for name in sorted(ansys.REQUIRED.difference(omitted)):
                archive.writestr(name, b"fixture")
            for name in extras:
                archive.writestr(name, b"fixture")

    def test_setup_preview_leaves_out_payloads_and_prerequisite_installers(self):
        self.write(("util/7zip/7z.exe", "fluidsone/WINX64.7z"))
        with zipfile.ZipFile(self.zip) as archive:
            preview = ansys.chosen(ansys.entries(archive), True)
            target = self.folder / "setup-only"
            ansys.copy_media(archive, preview, target)
        self.assertTrue((target / "setup.exe").is_file())
        self.assertTrue((target / "util/7zip/7z.exe").is_file())
        for name in ("student", "solver", "corewb", "prereq", "fluidsone"):
            self.assertFalse((target / name).exists())

    def test_invalid_archive_cannot_extract_outside_media_or_overwrite_a_member(self):
        for name in ("../setup.exe", "a/../setup.exe", "/setup.exe", "C:setup.exe", "SETUP.EXE", "setup.exe/child"):
            with self.subTest(name=name):
                self.write((name,))
                with zipfile.ZipFile(self.zip) as archive, self.assertRaises(ValueError):
                    ansys.entries(archive)

    def test_archive_missing_prerequisite_is_rejected(self):
        self.write(omitted={"prereq/vcredist.x86.exe"})
        with zipfile.ZipFile(self.zip) as archive, self.assertRaisesRegex(ValueError, "vcredist.x86.exe"):
            ansys.entries(archive)

    def test_full_install_rechecks_budget_before_extracting_or_running(self):
        self.write()
        data = self.folder / "ANSYS"
        base = [sys.executable, "-B", ansys.__file__]
        opts = ["--root", data, "--runtime", self.folder, "--runner", "/usr/bin/false", "--archive", self.zip,
                "--limit", str(5 * ansys.GB), "--budget-root", self.folder]
        result = sp.run([*base, "inspect", *opts], check=True, text=True, capture_output=True)
        inventory = json.loads(result.stdout)
        self.assertGreater(inventory["available"], inventory["probeRequired"])
        self.assertLess(inventory["available"], inventory["required"])
        result = sp.run([*base, "install", *opts], check=False, text=True, capture_output=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("storage budget", json.loads(result.stdout)["error"])
        self.assertEqual(list(data.glob("setup-media-*")), [])
        self.assertFalse((data / "student").exists())


if __name__ == "__main__":
    unittest.main()
