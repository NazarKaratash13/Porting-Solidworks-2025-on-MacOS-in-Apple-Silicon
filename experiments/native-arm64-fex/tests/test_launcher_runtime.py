from datetime import datetime
import fcntl
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from launch import RELEASE_MODULES, WINE_MODULES, WINE_SERVER, Registry, digest, module_path, release_tree, select_language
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

    def make_release(self, root):
        """A fake signed runtime and a flat release package rebuilding every RELEASE_MODULES entry."""
        stock = root / "stock/Contents"
        for relative in ("MacOS/wine", "Info.plist", "lib/wine/aarch64-unix/wineserver.so",
                         "lib/wine/aarch64-windows/kernel32.dll"):
            (stock / relative).parent.mkdir(parents=True, exist_ok=True)
            (stock / relative).write_text("stock " + relative)
        package = root / "package"
        package.mkdir()
        manifest = {}
        for name, key in RELEASE_MODULES.items():
            path = module_path(name)
            (stock / path).parent.mkdir(parents=True, exist_ok=True)
            (stock / path).write_text("stock " + name)
            (package / Path(name).name).write_text("rebuilt " + name)
            manifest[f"stock_{key}_sha256"] = digest(stock / path)
            manifest[f"{key}_sha256"] = digest(package / Path(name).name)
        return stock, package, manifest

    def test_release_tree_replaces_the_rebuilt_ntdll(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            stock, package, manifest = self.make_release(root)
            tree = release_tree(package, manifest, stock, root / "cache") / "Contents"
            self.assertEqual((tree / WINE_MODULES / "ntdll.so").read_text(), "rebuilt ntdll.so")
            self.assertFalse((tree / WINE_MODULES / "ntdll.so").is_symlink())
            self.assertEqual((tree / WINE_MODULES / "wineserver.so").read_text(),
                             "stock lib/wine/aarch64-unix/wineserver.so")
            # The signed runtime itself is never changed.
            self.assertEqual((stock / WINE_MODULES / "ntdll.so").read_text(), "stock ntdll.so")

    def test_release_tree_replaces_the_server_next_to_the_loader(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            stock, package, manifest = self.make_release(root)
            (stock / "bin").symlink_to("MacOS")
            (stock / "MacOS/widl").write_text("stock tool")
            tree = release_tree(package, manifest, stock, root / "cache") / "Contents"
            self.assertEqual((tree / WINE_SERVER).read_text(), "rebuilt wineserver")
            self.assertFalse((tree / WINE_SERVER).is_symlink())
            # Both ways to the server reach the rebuilt one, the other tools stay links.
            self.assertEqual((tree / "bin/wineserver").resolve(), (tree / WINE_SERVER).resolve())
            self.assertTrue((tree / "MacOS/widl").is_symlink())
            self.assertEqual((stock / WINE_SERVER).read_text(), "stock wineserver")
            # A runtime tree of the previous release is another one, not changed in place.
            manifest["wineserver_sha256"] = digest(stock / WINE_SERVER)
            (package / "wineserver").write_text("stock wineserver")
            other = release_tree(package, manifest, stock, root / "cache") / "Contents"
            self.assertNotEqual(other, tree)
            self.assertEqual((tree / WINE_SERVER).read_text(), "rebuilt wineserver")

    def test_release_tree_refuses_a_package_without_ntdll_or_another_runtime(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            stock, package, manifest = self.make_release(root)
            old = {key: value for key, value in manifest.items() if "ntdll" not in key}
            with self.assertRaises(KeyError):
                release_tree(package, old, stock, root / "cache")
            (stock / WINE_MODULES / "ntdll.so").write_text("another MetalSharp build")
            with self.assertRaisesRegex(RuntimeError, "ntdll.so differs"):
                release_tree(package, manifest, stock, root / "cache")
