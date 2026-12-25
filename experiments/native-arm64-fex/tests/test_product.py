import os
from pathlib import Path
import tempfile
import unittest

import launch
from product import Product


class ProductTests(unittest.TestCase):
    def test_the_tested_release_is_the_default(self):
        product = Product({})
        self.assertEqual((product.name, product.tested), ("SOLIDWORKS 2025", True))
        self.assertEqual(product.guest, r"C:\Program Files\SOLIDWORKS\SLDWORKS.exe")
        self.assertEqual(product.key, r"HKCU\Software\SolidWorks\SOLIDWORKS 2025")

    def test_another_release_has_its_own_names(self):
        product = Product({"year": 2019, "program": "drive_c/Program Files/SOLIDWORKS Corp/SOLIDWORKS/SLDWORKS.exe"})
        self.assertEqual((product.name, product.tested), ("SOLIDWORKS 2019", False))
        self.assertEqual(product.guest, r"C:\Program Files\SOLIDWORKS Corp\SOLIDWORKS\SLDWORKS.exe")
        self.assertEqual(product.file_key, r"HKEY_CURRENT_USER\Software\SolidWorks\SOLIDWORKS 2019")

    def test_entities_light_up_under_the_pointer(self):
        product = Product({"year": 2024})
        self.assertEqual(launch.highlight_lines(product, {}),
                         [r"[HKEY_CURRENT_USER\Software\SolidWorks\SOLIDWORKS 2024\Edges]",
                          '"Dynamic Highlight"=dword:00000001', ""])
        self.assertEqual(launch.highlight_lines(product, {"hover_highlight": False}), [])

    def recovery(self, values, cfg={}, users=("ehm",)):
        """recovery_lines in a prefix with these values in General and SOLIDWORKS's own folder for each user."""
        prefix = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        for age, user in enumerate(users):
            own = prefix / "drive_c/users" / user / "AppData/Local/Temp/SWBackupDirectory/swxauto2025"
            own.mkdir(parents=True)
            os.utime(own, (1000 - age, 1000 - age))
        if users:
            (prefix / "drive_c/users/a link").symlink_to(users[0])  # another name for the same profile
        head = r"[Software\\SolidWorks\\SOLIDWORKS 2025"
        (prefix / "user.reg").write_text("\n".join([
            "WINE REGISTRY Version 2", "", head + r"\\General\\Other] 1", r'"Backup directory"="C:\\other"', "",
            head + "\\\\General] 1766620000 1", "#time=1db0000", *values, "",
            head + r"\\Later] 1", r'"Backup directory"="C:\\later"', ""]))
        return launch.recovery_lines(Product({}), cfg, prefix)

    def test_auto_recover_gets_the_folder_it_refuses_to_go_without(self):
        filled = [r"[HKEY_CURRENT_USER\Software\SolidWorks\SOLIDWORKS 2025\General]",
                  r'"Backup directory"="C:\\users\\ehm\\AppData\\Local\\Temp\\SWBackupDirectory"']
        empty = '"Backup directory"=""'
        self.assertEqual(self.recovery([empty]), filled + [""])
        self.assertEqual(self.recovery([]), filled + [""])
        self.assertEqual(self.recovery([empty], users=("ehm", "older")), filled + [""])
        gave_up = ['"AutoRecover Mode"=dword:00000000', '"AutoRecoverModeChanged"=dword:00000001']
        self.assertEqual(self.recovery([empty, *gave_up]), filled + [
            '"AutoRecover Mode"=dword:00000001', '"AutoRecoverModeChanged"=dword:00000000', ""])

    def test_auto_recover_settings_of_the_user_stay(self):
        empty, off = '"Backup directory"=""', ['"AutoRecover Mode"=dword:00000000', '"AutoRecoverModeChanged"=dword:00000000']
        self.assertEqual(self.recovery([r'"Backup directory"="D:\\Copies"', '"AutoRecoverModeChanged"=dword:00000001']), [])
        self.assertFalse([line for line in self.recovery([empty, *off]) if line.startswith('"AutoRecover')])
        self.assertEqual(self.recovery([empty], {"recovery_folder": False}), [])
        self.assertEqual(self.recovery([empty], users=()), [])          # before the first start of SOLIDWORKS
        self.assertEqual(self.recovery([empty], users=("Назар",)), [])  # the import file is ASCII

    def test_auto_recover_without_a_registry_file(self):
        prefix = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.assertEqual(launch.recovery_lines(Product({}), {}, prefix), [])

    def test_an_unchanged_model_is_kept_unless_the_config_says_no(self):
        self.assertEqual(launch.graphics_flags({}), launch.FLAGS | {"WINEMETALGL_SCENE_REUSE": "1"})
        self.assertEqual(launch.graphics_flags({"scene_reuse": False}), launch.FLAGS | {"WINEMETALGL_SCENE_REUSE": "0"})

    def test_refuses_what_is_not_solidworks(self):
        for cfg in ({"year": 2018}, {"year": "2025"}, {"year": True}, {"program": "drive_c/../../bin/SLDWORKS.exe"},
                    {"program": "drive_c/windows/notepad.exe"}, {"program": "/Applications/SLDWORKS.exe"}):
            with self.subTest(cfg=cfg), self.assertRaises(RuntimeError):
                Product(cfg)


class LockTests(unittest.TestCase):
    def test_a_lock_that_is_a_link_is_not_followed(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        target, link = root / "user-file", root / "external.lock"
        target.write_text("keep")
        link.symlink_to(target)
        with self.assertRaises(OSError), launch.lock(link, patience=0):
            self.fail("must not follow a lock-file symlink")
        self.assertEqual(target.read_text(), "keep")
