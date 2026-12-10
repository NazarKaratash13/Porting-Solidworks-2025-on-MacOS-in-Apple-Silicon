from datetime import datetime
import fcntl
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from launch import Registry, select_language
from launcher_runtime import (SESSION_FILE, daily_usage, publish_session, save_usage,
                              session_bridge, temporary_registry_value)


class FakeRegistry:
    def __init__(self, value):
        self.data = value

    def entry(self, key, name, missing=False):
        return self.data

    def run(self, action, key, *args, missing=False):
        self.data = None if action == "delete" else (args[args.index("/t") + 1], args[args.index("/d") + 1])


class LauncherRuntimeTests(unittest.TestCase):
    def test_auto_selects_an_installed_locale_in_preference_order(self):
        self.assertEqual(select_language(["uk-UA", "ru-US", "en-US"], {"english", "russian"}), "russian")
        self.assertEqual(select_language(["zh-Hant-HK"], {"chinese-simplified", "chinese"}), "chinese")
        self.assertEqual(select_language(["zh-Hans"], {"chinese-simplified"}), "chinese-simplified")
        self.assertEqual(select_language(["uk-UA"], {"english"}), "english")
        self.assertIsNone(select_language(["uk-UA"], {"french"}))

    def test_registry_uses_typed_multi_string_and_restores_it(self):
        original = ("REG_MULTI_SZ", r"en-US\0de-DE")
        reg = FakeRegistry(original)
        with self.assertRaises(RuntimeError):
            with temporary_registry_value(reg, "desk", "language", "REG_MULTI_SZ", "ru-RU"):
                self.assertEqual(reg.data, ("REG_MULTI_SZ", "ru-RU"))
                raise RuntimeError("launch failed")
        self.assertEqual(reg.data, original)

    def test_registry_preserves_missing_and_user_edits(self):
        reg = FakeRegistry(None)
        with temporary_registry_value(reg, "general", "language", "REG_DWORD", "0x0"):
            self.assertEqual(reg.data, ("REG_DWORD", "0x0"))
        self.assertIsNone(reg.data)
        with temporary_registry_value(reg, "general", "language", "REG_DWORD", "0x0"):
            reg.data = ("REG_DWORD", "0x1")
        self.assertEqual(reg.data, ("REG_DWORD", "0x1"))

    def test_registry_parses_dword_and_multi_string(self):
        reg = Registry(Path("wine"), {})
        for kind, value in [("REG_DWORD", "0x1"), ("REG_MULTI_SZ", r"en-US\0fr-FR"), ("REG_MULTI_SZ", "")]:
            with patch.object(reg, "run", return_value=f"\nHKEY_DUMMY\n    Language    {kind}    {value}\n"):
                self.assertEqual(reg.entry("test", "Language"), (kind, value))

    def test_finder_uses_only_the_live_bridge_of_the_locked_prefix(self):
        with tempfile.TemporaryDirectory() as root:
            prefix = Path(root)
            lock = prefix / ".swv3-fex.lock"
            bridge = prefix / "drive_c" / "CADNativeUI-test"
            bridge.mkdir(parents=True)
            with lock.open("w") as file, publish_session(prefix, lock, SimpleNamespace(pid=4321), bridge):
                record = json.loads((prefix / SESSION_FILE).read_text())
                self.assertIsNone(session_bridge(prefix, lock, "bridge.exe"))
                fcntl.flock(file, fcntl.LOCK_EX)
                outputs = [
                    ("9999 C:\\\\Program Files\\\\SOLIDWORKS\\\\SLDWORKS.exe", None),
                    (f"{record['owner']} Wine", None),
                    (f"{record['owner']} C:\\\\Program Files\\\\SOLIDWORKS\\\\SLDWORKS.exe",
                     bridge / "bridge.exe"),
                ]
                for stdout, expected in outputs:
                    with self.subTest(stdout=stdout), patch("launcher_runtime.sp.run", return_value=SimpleNamespace(stdout=stdout)):
                        self.assertEqual(session_bridge(prefix, lock, "bridge.exe"), expected)
            self.assertFalse((prefix / SESSION_FILE).exists())

    def test_usage_crosses_midnight_and_accumulates(self):
        end = datetime(2026, 12, 11, 0, 0, 20).timestamp()
        self.assertEqual(dict(daily_usage(end, 30)), {"2026-12-10": 10, "2026-12-11": 20})
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "usage.json"
            save_usage(path, end, 30)
            save_usage(path, end + 10, 10)
            save_usage(path, end, 0)
            self.assertEqual(json.loads(path.read_text()), {"2026-12-10": 10, "2026-12-11": 30})
