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

    KIT = ("manifest/winx64/student.xml", "student/winx64.7z")

    def write(self, extras=(), omitted=(), kit=KIT):
        with zipfile.ZipFile(self.zip, "w") as archive:
            for name in sorted(ansys.REQUIRED.difference(omitted)):
                archive.writestr(name, b"fixture")
            for name in (*kit, *extras):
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

    def test_any_edition_of_ansys_is_accepted(self):
        self.write(kit=("manifest/winx64/academic_research.xml", "mechanical/WINX64.7z", "fluent/WINX64.7z"))
        with zipfile.ZipFile(self.zip) as archive:
            self.assertGreater(len(ansys.entries(archive)), 3)

    def test_incomplete_archive_is_rejected(self):
        for omitted, kit, message in (
            ({"setup.exe"}, self.KIT, "setup.exe"),
            ({"instcore/winx64.7z"}, self.KIT, "instcore"),
            (set(), ("student/winx64.7z",), "manifest"),
            (set(), ("manifest/winx64/student.xml",), "product archives"),
        ):
            with self.subTest(message=message):
                self.write(omitted=omitted, kit=kit)
                with zipfile.ZipFile(self.zip) as archive, self.assertRaisesRegex(ValueError, message):
                    ansys.entries(archive)

    def test_locale_reaches_the_guest_and_is_checked(self):
        self.assertIsNone(ansys.locale_environment(None))
        environment = ansys.locale_environment("ru_RU")
        self.assertEqual((environment["LANG"], environment["LC_ALL"]), ("ru_RU.UTF-8", "ru_RU.UTF-8"))
        with self.assertRaises(ValueError):
            ansys.locale_environment("ru; rm -rf")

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
