from datetime import datetime
import fcntl
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from threading import Timer
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

from launch import (FONT_REPLACEMENTS, NEW_UNITS, mapped_drive, RELEASE_MODULES, SESSION_OVER, VENDOR, WINE_MODULES, WINE_SERVER, Registry, digest, lock, module_path,
                    realview_profile, release_tree, select_language, wait_for_exit)
from launcher_runtime import (SESSION_FILE, LaunchSteps, daily_usage, publish_session, save_usage,
                              session_bridge, temporary_registry_value)


class FakeRegistry:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def entry(self, key, name, missing=False):
        return self.values.get((key, name))

    def run(self, action, key, *args, missing=False):
        entry = key, args[args.index("/v") + 1]
        if action == "query":
            return str(self.values[entry]) if entry in self.values else None
        if action == "delete":
            self.values.pop(entry, None)
        elif action == "add":
            self.values[entry] = args[args.index("/t") + 1], args[args.index("/d") + 1]


class LauncherRuntimeTests(unittest.TestCase):
    def test_auto_selects_an_installed_locale_in_preference_order(self):
        self.assertEqual(select_language(["uk-UA", "ru-US", "en-US"], {"english", "russian"}), "russian")
        self.assertEqual(select_language(["zh-Hant-HK"], {"chinese-simplified", "chinese"}), "chinese")
        self.assertEqual(select_language(["zh-Hans"], {"chinese-simplified"}), "chinese-simplified")
        self.assertEqual(select_language(["uk-UA"], {"english"}), "english")
        self.assertIsNone(select_language(["uk-UA"], {"french"}))

    def test_the_launcher_offers_the_units_the_engine_knows(self):
        engine = (Path(__file__).parents[1] / "launcher/Sources/Engine.swift").read_text()
        offered = re.search(r"enum NewUnits:.*?case template, ([a-z, ]+)\n", engine, re.S).group(1)
        self.assertEqual(sorted(offered.split(", ")), sorted(NEW_UNITS))

    def test_registry_uses_typed_multi_string_and_restores_it(self):
        original = ("REG_MULTI_SZ", r"en-US\0de-DE")
        reg = FakeRegistry({("desk", "language"): original})
        with self.assertRaises(RuntimeError):
            with temporary_registry_value(reg, "desk", "language", "REG_MULTI_SZ", "ru-RU"):
                self.assertEqual(reg.entry("desk", "language"), ("REG_MULTI_SZ", "ru-RU"))
                raise RuntimeError("launch failed")
        self.assertEqual(reg.entry("desk", "language"), original)

    def test_registry_preserves_missing_and_user_edits(self):
        reg = FakeRegistry()
        with temporary_registry_value(reg, "general", "language", "REG_DWORD", "0x0"):
            self.assertEqual(reg.entry("general", "language"), ("REG_DWORD", "0x0"))
        self.assertIsNone(reg.entry("general", "language"))
        with temporary_registry_value(reg, "general", "language", "REG_DWORD", "0x0"):
            reg.values["general", "language"] = ("REG_DWORD", "0x1")
        self.assertEqual(reg.entry("general", "language"), ("REG_DWORD", "0x1"))

    def test_registry_parses_dword_and_multi_string(self):
        reg = Registry(Path("wine"), {})
        for kind, value in [("REG_DWORD", "0x1"), ("REG_MULTI_SZ", r"en-US\0fr-FR"), ("REG_MULTI_SZ", "")]:
            with patch.object(reg, "run", return_value=f"\nHKEY_DUMMY\n    Language    {kind}    {value}\n"):
                self.assertEqual(reg.entry("test", "Language"), (kind, value))

    def test_realview_profile_uses_the_m1_pro_key_and_cleans_up_on_failure(self):
        registry = FakeRegistry()
        reg = Mock(wraps=registry)
        key = r"HKCU\Software\SolidWorks\AllowList\Gl2Shaders\Other\M1 Pro (WineMetalGL)"
        with self.assertRaisesRegex(RuntimeError, "launch failed"):
            with realview_profile(reg, Path("overlay"), {"WINEMETALGL_RENDERER": "M1 Pro (WineMetalGL)"}):
                self.assertEqual(registry.entry(key, "Workarounds"), ("REG_DWORD", "0x32408"))
                self.assertEqual(registry.entry(VENDOR, "Workarounds"), ("REG_DWORD", "0x0"))
                raise RuntimeError("launch failed")
        self.assertEqual(registry.values, {})
        self.assertEqual(reg.run.call_args_list, [
            call("query", VENDOR, "/v", "Workarounds", missing=True),
            call("add", VENDOR, "/v", "Workarounds", "/t", "REG_DWORD", "/d", "0x0", "/f"),
            call("query", key, "/v", "Workarounds", missing=True),
            call("add", key, "/v", "Workarounds", "/t", "REG_DWORD", "/d", "0x32408", "/f"),
            call("delete", key, "/v", "Workarounds", "/f", missing=True),
            call("delete", VENDOR, "/v", "Workarounds", "/f", missing=True),
        ])

    def test_realview_profile_uses_an_unfamiliar_driver_name_on_a_new_prefix(self):
        registry = FakeRegistry()
        reg = Mock(wraps=registry)
        library = Mock()
        library.wmgl_renderer_string.return_value = "A99 Édition (WineMetalGL)".encode()
        key = r"HKCU\Software\SolidWorks\AllowList\Gl2Shaders\Other\A99 Édition (WineMetalGL)"
        with patch("launch.CDLL", return_value=library) as load:
            with realview_profile(reg, Path("overlay"), {}):
                self.assertEqual(registry.entry(key, "Workarounds"), ("REG_DWORD", "0x32408"))
                self.assertEqual(registry.entry(VENDOR, "Workarounds"), ("REG_DWORD", "0x0"))
        load.assert_called_once_with("overlay/aarch64-unix/libcadmetalgl.dylib")
        reg.entry.assert_any_call(key, "Workarounds")
        self.assertEqual(registry.values, {})

    def test_realview_profile_preserves_manual_workarounds(self):
        key = r"HKCU\Software\SolidWorks\AllowList\Gl2Shaders\Other\M1 Pro (WineMetalGL)"
        original = {(VENDOR, "Workarounds"): ("REG_DWORD", "0x80"), (key, "Workarounds"): ("REG_DWORD", "0x100")}
        registry = FakeRegistry(original)
        reg = Mock(wraps=registry)
        with realview_profile(reg, Path("overlay"), {"WINEMETALGL_RENDERER": "M1 Pro (WineMetalGL)"}):
            self.assertEqual(registry.values, original)
        self.assertEqual(registry.values, original)
        self.assertEqual(reg.run.call_args_list, [
            call("query", VENDOR, "/v", "Workarounds", missing=True),
            call("query", key, "/v", "Workarounds", missing=True),
        ])
        reg.entry.assert_not_called()

    def test_realview_profile_skips_invalid_or_unavailable_renderers(self):
        for env in ({}, {"WINEMETALGL_RENDERER": r"invalid\renderer (WineMetalGL)"},
                    {"WINEMETALGL_RENDERER": "invalid\nrenderer"}, {"WINEMETALGL_RENDERER": " "},
                    {"WINEMETALGL_RENDERER": "M4 (WineMetalGL)", "WINEMETALGL_VENDOR": "AMD"},
                    {"WINEMETALGL_RENDERER": "M4 (WineMetalGL)", "WINEMETALGL_DEV_MAX_VERSION": "4.6"}):
            with self.subTest(env=env), patch("launch.CDLL", side_effect=OSError):
                reg = Mock()
                with realview_profile(reg, Path("overlay"), env):
                    pass
                self.assertEqual(reg.mock_calls, [])

    def test_finder_uses_only_the_live_bridge_of_the_locked_prefix(self):
        with tempfile.TemporaryDirectory() as root:
            prefix = Path(root)
            lock = prefix / ".swv3-fex.lock"
            bridge = prefix / "drive_c" / "CADNativeUI-test"
            bridge.mkdir(parents=True)
            with lock.open("w") as file, publish_session(prefix, lock, SimpleNamespace(pid=4321), bridge):
                record = json.loads((prefix / SESSION_FILE).read_text())
                self.assertIsNone(session_bridge(prefix, lock, "bridge.exe", r"C:\Program Files\SOLIDWORKS\SLDWORKS.exe"))
                fcntl.flock(file, fcntl.LOCK_EX)
                outputs = [
                    ("9999 C:\\\\Program Files\\\\SOLIDWORKS\\\\SLDWORKS.exe", None),
                    (f"{record['owner']} Wine", None),
                    (f"{record['owner']} C:\\\\Program Files\\\\SOLIDWORKS\\\\SLDWORKS.exe",
                     bridge / "bridge.exe"),
                ]
                for stdout, expected in outputs:
                    with self.subTest(stdout=stdout), patch("launcher_runtime.sp.run", return_value=SimpleNamespace(stdout=stdout)):
                        self.assertEqual(session_bridge(prefix, lock, "bridge.exe", r"C:\Program Files\SOLIDWORKS\SLDWORKS.exe"), expected)
            self.assertFalse((prefix / SESSION_FILE).exists())

    def exit_of(self, program, bridge_code, patience=1):
        run = lambda code: subprocess.Popen([sys.executable, "-c", code])
        return wait_for_exit(run(program), run(f"raise SystemExit({bridge_code})"), patience=patience, pause=0.2)

    def test_a_session_waits_for_the_one_before_it(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "prefix.lock"
            with path.open("w") as last:
                fcntl.flock(last, fcntl.LOCK_EX)
                with self.assertRaisesRegex(RuntimeError, "Another SOLIDWORKS session"):
                    with lock(path, patience=0.05, pause=0.01):
                        pass
                Timer(0.2, fcntl.flock, (last, fcntl.LOCK_UN)).start()
                with lock(path, patience=5, pause=0.01):
                    pass

    def test_an_idle_program_without_a_window_is_ended(self):
        self.assertEqual(self.exit_of("import time; time.sleep(60)", SESSION_OVER), 0)

    def test_a_program_that_still_works_or_has_lost_only_its_bridge_is_left_alone(self):
        busy = "import time\nend = time.time() + 8\nwhile time.time() < end: pass\nraise SystemExit(7)"
        # Three seconds: a Mac with other work gives the program less than a core.
        self.assertEqual(self.exit_of(busy, SESSION_OVER, patience=3), 7)
        self.assertEqual(self.exit_of("import time; time.sleep(3); raise SystemExit(7)", 1), 7)

    def steps_of(self, *lines):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "steps.jsonl"
            path.write_text('{"ts": 1, "step": "ready", "state": "ok"}\n')  # of the session before
            steps = LaunchSteps(path)
            steps.write("start", "running")
            steps.follow(lines)
            return [(item["step"], item["state"]) for item in map(json.loads, path.read_text().splitlines())]

    def test_the_steps_of_a_start_follow_the_bridge(self):
        begin = [("session", "started"), ("start", "running")]
        attached = [("start", "ok"), ("finish_start", "running")]
        self.assertEqual(self.steps_of("attached\n", "ready\r\n", "ready\n"),
                         begin + attached + [("finish_start", "ok"), ("ready", "ok")])
        # A bridge that ends early never makes the start look finished.
        self.assertEqual(self.steps_of("attached\n"), begin + attached + [("ready", "skipped")])
        self.assertEqual(self.steps_of(), begin + [("ready", "skipped")])

    def test_steps_that_cannot_be_written_do_not_stop_the_start(self):
        LaunchSteps(None).follow(["attached", "ready"])
        with patch("builtins.print") as told:
            LaunchSteps("/nonexistent/steps.jsonl").follow(["attached", "ready"])
        told.assert_called_once()

    def test_the_bridge_and_the_launcher_know_the_same_steps(self):
        root = Path(__file__).parents[1]
        bridge = (root / "ui-lab/CADNativeUI/cadnativeui_bridge.c").read_text()
        self.assertEqual(re.findall(r'report\("(\w+)"\)', bridge), ["ready", "attached"])
        shown = json.loads((root / "launcher2/locales/en.json").read_text())
        for step in ("environment", "start", "finish_start", "ready"):
            self.assertIn(f"log.step.{step}", shown)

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

    def test_release_tree_takes_ntdll_dll_only_from_a_package_that_lists_it(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            stock, package, manifest = self.make_release(root)
            ntdll_dll = module_path("aarch64-windows/ntdll.dll")
            (stock / ntdll_dll).write_text("stock ntdll.dll")
            # A package without ntdll.dll (0.7.2 and older) keeps the signed one.
            tree = release_tree(package, manifest, stock, root / "cache") / "Contents"
            self.assertTrue((tree / ntdll_dll).is_symlink())
            self.assertEqual((tree / ntdll_dll).read_text(), "stock ntdll.dll")
            (package / "ntdll.dll").write_text("rebuilt ntdll.dll")
            manifest.update(stock_ntdll_pe_sha256=digest(stock / ntdll_dll), ntdll_pe_sha256=digest(package / "ntdll.dll"))
            other = release_tree(package, manifest, stock, root / "cache") / "Contents"
            self.assertNotEqual(other, tree)
            self.assertFalse((other / ntdll_dll).is_symlink())
            self.assertEqual((other / ntdll_dll).read_text(), "rebuilt ntdll.dll")
            self.assertEqual((other / WINE_MODULES / "ntdll.so").read_text(), "rebuilt ntdll.so")
            self.assertEqual((stock / ntdll_dll).read_text(), "stock ntdll.dll")
            manifest["ntdll_pe_sha256"] = "0" * 64
            with self.assertRaisesRegex(RuntimeError, "ntdll.dll differs from the release checksum"):
                release_tree(package, manifest, stock, root / "cache")

    def test_release_tree_takes_the_faster_opening_modules_when_listed(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            stock, package, manifest = self.make_release(root)
            for key in ("windowscodecs", "kernelbase"):
                path = module_path(f"aarch64-windows/{key}.dll")
                (stock / path).write_text(f"stock {key}")
                (package / f"{key}.dll").write_text(f"rebuilt {key}")
            before = release_tree(package, manifest, stock, root / "cache") / "Contents"
            for key in ("windowscodecs", "kernelbase"):
                path = module_path(f"aarch64-windows/{key}.dll")
                self.assertTrue((before / path).is_symlink())
                manifest.update({f"stock_{key}_sha256": digest(stock / path),
                                 f"{key}_sha256": digest(package / f"{key}.dll")})
            tree = release_tree(package, manifest, stock, root / "cache") / "Contents"
            for key in ("windowscodecs", "kernelbase"):
                path = module_path(f"aarch64-windows/{key}.dll")
                self.assertFalse((tree / path).is_symlink())
                self.assertEqual((tree / path).read_text(), f"rebuilt {key}")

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

class RootDriveAndFontsTests(unittest.TestCase):
    def test_the_whole_mac_is_a_drive_while_the_session_runs_and_goes_afterwards(self):
        with tempfile.TemporaryDirectory() as folder:
            prefix = Path(folder).resolve()
            (prefix / "dosdevices").mkdir()
            with mapped_drive(prefix, "Z", Path("/")):
                self.assertEqual((prefix / "dosdevices/z:").resolve(), Path("/"))
            self.assertFalse((prefix / "dosdevices/z:").is_symlink())
            (prefix / "dosdevices/z:").symlink_to("/")  # Wine's own default: kept
            with mapped_drive(prefix, "Z", Path("/")):
                pass
            self.assertTrue((prefix / "dosdevices/z:").is_symlink())

    def test_windows_fonts_missing_on_the_mac_map_to_arial(self):
        self.assertEqual(FONT_REPLACEMENTS[0], r"[HKEY_CURRENT_USER\Software\Wine\Fonts\Replacements]")
        self.assertIn('"Segoe UI"="Arial"', FONT_REPLACEMENTS)
        self.assertEqual(FONT_REPLACEMENTS[-1], "")

