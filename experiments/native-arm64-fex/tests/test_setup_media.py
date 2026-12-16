from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from programs import Problem, install, protect_profile_folders
from setup_media import MediaError, inspect, vendor_failure


class SetupMediaTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.media = self.root / "SOLIDWORKS équipe 2025"
        for name in ("SETUP.EXE", "sldIM/SLDIM.EXE", "swwi/data/SolidWorks.Msi", "swwi/data/data1.cab"):
            item = self.media / name
            item.parent.mkdir(parents=True, exist_ok=True)
            item.write_bytes(b"fixture")
        (self.media / "swdata99.id").write_text("SOLIDWORKS 2025 SP05\r\n")

    def test_select_top_level_launcher_or_media_folder(self):
        file = self.media / "SETUP.EXE"
        for selection in (file, self.media):
            media = inspect(selection, 2025)
            self.assertEqual((media.setup, media.year, media.service_pack), (file, 2025, "5"))

    def test_reject_bootstrap_and_incomplete_kit(self):
        with self.assertRaisesRegex(MediaError, "setup.exe"):
            inspect(self.media / "sldIM/SLDIM.EXE", 2025)
        (self.media / "swwi/data/SolidWorks.Msi").unlink()
        with self.assertRaisesRegex(MediaError, "solidworks.msi"):
            inspect(self.media, 2025)

    def test_wrong_version_and_service_pack(self):
        with self.assertRaisesRegex(MediaError, "you selected 2026"):
            inspect(self.media, 2026)
        (self.media / "swdata99.id").write_text("SOLIDWORKS 2025 SP04", encoding="utf-16")
        with self.assertRaisesRegex(MediaError, "SP4"):
            inspect(self.media, 2025)

    def test_reject_missing_cabinet_and_symlinked_media(self):
        cabinet = self.media / "swwi/data/data1.cab"
        cabinet.unlink()
        with self.assertRaisesRegex(MediaError, "cabinet"):
            inspect(self.media, 2025)
        manager = self.media / "sldIM/SLDIM.EXE"
        manager.unlink()
        manager.symlink_to(self.media / "SETUP.EXE")
        with self.assertRaisesRegex(MediaError, "sldim.exe"):
            inspect(self.media, 2025)

    def test_fresh_install_cannot_overwrite_or_nest_under_existing_prefix(self):
        used = self.root / "previous"
        used.mkdir()
        (used / "system.reg").write_text("protected")
        (used / "drive_c").mkdir()
        for target in (used, used / "subdirectory"):
            with patch("programs.Wine") as wine, self.assertRaises(Problem):
                # If the existing-target check happens after Wine construction,
                # that constructor still cannot dispatch a guest process.
                install({}, self.root, self.root, target, self.media / "SETUP.EXE", new_prefix=True)
            wine.return_value.run.assert_not_called()
        self.assertEqual((used / "system.reg").read_text(), "protected")
        self.assertFalse((used / "subdirectory").exists())

    def test_protect_host_documents_without_following_symlinks(self):
        p = self.root / "prefix"
        guest = p / "drive_c/users/user"
        guest.mkdir(parents=True)
        host = self.root / "my documents"
        host.mkdir()
        item = host / "part.sldprt"
        item.write_bytes(b"untouched")
        (guest / "Documents").symlink_to(host, target_is_directory=True)
        keep = guest / "Pictures"
        keep.mkdir()
        (guest / "Music").symlink_to(keep, target_is_directory=True)
        protect_profile_folders(p)
        self.assertFalse((guest / "Documents").is_symlink())
        self.assertTrue((guest / "Documents").is_dir())
        self.assertTrue((guest / "Music").is_symlink())
        self.assertEqual(item.read_bytes(), b"untouched")

    def test_reports_webview_controller_error_from_utf16_log(self):
        p = self.root / "prefix"
        logs = p / "drive_c/users/user/AppData/Roaming/SOLIDWORKS/Installation Logs/2025 SP5/Other Logs"
        logs.mkdir(parents=True)
        log = logs / "sldIMLog_test.txt"
        log.write_text("WebView2 component is not found", encoding="utf-16")
        self.assertIsNone(vendor_failure(p))
        log.write_text("Failed to create WebViewController", encoding="utf-16")
        self.assertEqual(vendor_failure(p)[0], "webView")

        log.write_text("Failed to create WebViewController\nOnNavigationCompleted: Success = Yes", encoding="utf-16")
        self.assertIsNone(vendor_failure(p))
