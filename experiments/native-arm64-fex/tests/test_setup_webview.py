import hashlib
from pathlib import Path
from unittest.mock import Mock, patch
import tempfile
import unittest

import setup_webview as sw


class WebViewSetupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.payload = b"fixture, never executed"
        self.pins = patch.multiple(sw, SIZE=len(self.payload),
                                  SHA256=hashlib.sha256(self.payload).hexdigest())
        self.pins.start()
        self.addCleanup(self.pins.stop)

    def test_bad_download_never_becomes_cache_entry(self):
        def download(command, **_):
            Path(command[command.index("--output") + 1]).write_bytes(b"corrupt")
        with patch.object(sw.sp, "run", side_effect=download):
            with self.assertRaisesRegex(ValueError, "pinned"):
                sw.download(self.root)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_verified_download_is_reused_and_link_is_rejected(self):
        def download(command, **_):
            Path(command[command.index("--output") + 1]).write_bytes(self.payload)
        with patch.object(sw.sp, "run", side_effect=download) as curl:
            file = sw.download(self.root)
            self.assertEqual(sw.download(self.root), file)
            self.assertEqual(curl.call_count, 1)
        link = self.root / "link"
        link.symlink_to(file)
        self.assertFalse(sw.verified(link))

    def test_process_success_requires_installed_runtime(self):
        prefix = self.root / "prefix"
        (prefix / "drive_c").mkdir(parents=True)
        session = Mock()
        session.run.return_value.returncode = 0
        archive = self.root / "cached"
        archive.write_bytes(self.payload)
        with patch.object(sw, "download", return_value=archive):
            with self.assertRaisesRegex(RuntimeError, "did not install"):
                sw.prepare(session, prefix, self.root)
            session.stop.assert_not_called()

    def test_success_uses_supported_runtime_and_drains_own_session(self):
        prefix = self.root / "prefix"
        (prefix / "drive_c").mkdir(parents=True)
        session = Mock()
        archive = self.root / "cached"
        archive.write_bytes(self.payload)

        def install(command, silent, flag, timeout):
            self.assertTrue(command.startswith("C:\\sw-webview2-"))
            self.assertEqual((silent, flag), ("/silent", "/install"))
            path = prefix / f"drive_c/Program Files (x86)/Microsoft/EdgeWebView/Application/{sw.VERSION}/msedgewebview2.exe"
            path.parent.mkdir(parents=True)
            path.touch()
            return Mock(returncode=0)
        session.run.side_effect = install
        with patch.object(sw, "download", return_value=archive) as download:
            sw.prepare(session, prefix, self.root)
            sw.prepare(session, prefix, self.root)
            download.assert_called_once()
        session.stop.assert_called_once()
        session.wait.assert_called_once_with(30)
        self.assertEqual(list(prefix.glob("drive_c/sw-webview2*")), [])
