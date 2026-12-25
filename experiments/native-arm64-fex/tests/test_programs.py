import argparse
import contextlib
import fcntl
import io
import json
import os
from pathlib import Path
import struct
import subprocess as sp
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

import programs
import launch
from product import Product


def module(version):
    """A 64-bit Windows module with nothing but a version resource."""
    fixed = struct.pack("<13I", 0xFEEF04BD, 0x10000, version[0] << 16 | version[1], version[2] << 16, *[0] * 9)
    block = b"\0" * 40 + fixed
    directory = lambda name, target: struct.pack("<IIHHHHII", 0, 0, 0, 0, 0, 1, name, target)
    resources = (directory(16, 0x80000000 | 24) + directory(1, 0x80000000 | 48) + directory(1033, 72)
                 + struct.pack("<IIII", 0x1000 + 88, len(block), 0, 0) + block)
    optional = struct.pack("<H", 0x20B) + b"\0" * 110 + b"\0" * 16 + struct.pack("<II", 0x1000, len(resources))
    header = b"MZ" + b"\0" * 58 + struct.pack("<I", 64)
    header += b"PE\0\0" + struct.pack("<HHIIIHH", 0x8664, 1, 0, 0, 0, len(optional), 0) + optional
    start = len(header) + 40
    header += struct.pack("<8sIIIIIIHHI", b".rsrc", len(resources), 0x1000, len(resources), start, 0, 0, 0, 0, 0)
    return header + resources


class InstallerDriveTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.drives = self.root / "dosdevices"
        self.drives.mkdir()
        self.media = self.root / "установщик and spaces"
        self.media.mkdir()

    def test_device_link_and_existing_drive_are_not_replaced(self):
        (self.drives / "d::").symlink_to("/dev/example")
        (self.drives / "e:").symlink_to("/Volumes/old")
        with programs.installer_drive(self.drives, self.media) as drive:
            self.assertEqual(drive, "F:")
            self.assertEqual((self.drives / "f:").resolve(), self.media)
            self.assertEqual(os.readlink(self.drives / "d::"), "/dev/example")
            self.assertEqual(os.readlink(self.drives / "e:"), "/Volumes/old")
        self.assertFalse(os.path.lexists(self.drives / "f:"))

    def test_cleanup_on_error_and_preserves_a_replaced_mapping(self):
        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            with programs.installer_drive(self.drives, self.media):
                raise RuntimeError("interrupted")
        self.assertFalse(os.path.lexists(self.drives / "d:"))
        with programs.installer_drive(self.drives, self.media):
            (self.drives / "d:").unlink()
            (self.drives / "d:").symlink_to("/Volumes/new")
        self.assertEqual(os.readlink(self.drives / "d:"), "/Volumes/new")

    def test_refuses_when_no_letter_is_available(self):
        for letter in "defgijklmnopqrstuvwxy":
            (self.drives / (letter + "::")).symlink_to("/dev/example")
        with self.assertRaises(programs.Problem):
            with programs.installer_drive(self.drives, self.media):
                self.fail("must not allocate a mapped device")

    def test_independent_prefixes_can_use_the_same_letter(self):
        other = self.root / "other-dosdevices"
        other.mkdir()
        with programs.installer_drive(self.drives, self.media) as first:
            with programs.installer_drive(other, self.root) as second:
                self.assertEqual((first, second), ("D:", "D:"))
                self.assertEqual((self.drives / "d:").resolve(), self.media)
                self.assertEqual((other / "d:").resolve(), self.root)

    def test_installer_refuses_every_lock_used_by_same_prefix(self):
        prefix = self.root / "prefix"
        drives = prefix / "dosdevices"
        drives.mkdir(parents=True)
        (prefix / "system.reg").touch()
        (drives / "z:").symlink_to("/")
        installer = self.media / "setup.exe"
        installer.touch()
        external = [self.root / "first.lock", self.root / "second.lock"]
        config = {"prefix": str(prefix), "lock": str(external[0]), "programs": [
            {"prefix": str(prefix), "lock": str(external[1])}]}
        real_lock = launch.lock

        class FakeWine:
            def __init__(self, _cfg, _release, _cache, prefix):
                self.env = {"WINEPREFIX": str(prefix)}

            def run(self, *args, **kwargs):
                raise AssertionError("Wine.run called while a prefix lock is held")

            def import_registry(self, *args):
                raise AssertionError("Wine.import_registry called while a prefix lock is held")

            def stop(self):
                raise AssertionError("Wine.stop called while a prefix lock is held")

        for held_path in [prefix / ".swv3-fex.lock", *external]:
            with self.subTest(held=str(held_path)), open(held_path, "w") as held:
                fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with patch.object(programs, "Wine", FakeWine), \
                     patch.object(launch, "lock", lambda path: real_lock(path, patience=0)), \
                     contextlib.redirect_stdout(io.StringIO()), self.assertRaises(RuntimeError):
                    programs.install(config, self.root, self.root, prefix, installer)
                self.assertEqual(os.readlink(drives / "z:"), "/")
                self.assertFalse(os.path.lexists(drives / "d:"))
                self.assertFalse(os.path.lexists(drives / "h:"))

    def test_installer_holds_matching_locks_until_cleanup_and_ignores_other_prefix(self):
        prefix = self.root / "prefix"
        drives = prefix / "dosdevices"
        drives.mkdir(parents=True)
        (prefix / "system.reg").touch()
        (drives / "z:").symlink_to("/")
        installer = self.media / "setup.exe"
        installer.touch()
        alias = self.root / "alias"
        alias.symlink_to(self.root, target_is_directory=True)
        external = self.root / "shared.lock"
        external.touch()
        other = self.root / "other.lock"
        config = {"prefix": str(prefix), "lock": str(external), "programs": [
            {"prefix": str(prefix), "lock": str(alias / external.name)},
            {"prefix": str(self.root / "different-prefix"), "lock": str(other)}]}
        locks = [prefix / ".swv3-fex.lock", external]
        seen = []
        test = self
        real_lock = launch.lock

        class FakeWine:
            def __init__(self, _cfg, _release, _cache, prefix):
                self.env = {"WINEPREFIX": str(prefix)}

            def check(self, operation):
                seen.append(operation)
                for path in locks:
                    with test.assertRaises(RuntimeError), real_lock(path, patience=0):
                        test.fail("a launch lock was released before cleanup")

            def import_registry(self, _lines):
                self.check("registry")

            def run(self, *args, **kwargs):
                self.check("installer")
                return SimpleNamespace(returncode=0)

            def wait(self, _timeout=None):
                self.check("wait")

            def stop(self):
                self.check("stop")

        with open(other, "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with patch.object(launch, "lock", lambda path: real_lock(path, patience=0)), \
                 patch.object(programs, "Wine", FakeWine), patch.object(programs, "installed", return_value=[]), \
                 patch.object(programs.Path, "home", return_value=self.root), contextlib.redirect_stdout(io.StringIO()):
                programs.install(config, self.root, self.root, prefix, installer)
        self.assertEqual(seen, ["registry", "installer", "wait", "stop"])
        self.assertEqual(os.readlink(drives / "z:"), "/")
        for path in locks:
            with launch.lock(path, patience=0):
                pass

    def test_refuses_distinct_hard_linked_locks_before_wine(self):
        prefix = self.root / "prefix"
        prefix.mkdir()
        first, second = self.root / "first.lock", self.root / "second.lock"
        first.touch()
        os.link(first, second)
        config = {"prefix": str(prefix), "lock": str(first), "programs": [
            {"prefix": str(prefix), "lock": str(second)}]}
        with self.assertRaisesRegex(RuntimeError, "same file"):
            programs.prefix_lock_paths(config, prefix)

    def test_configured_lock_symlink_is_not_followed(self):
        prefix = self.root / "prefix"
        prefix.mkdir()
        target = self.root / "user-file"
        target.write_text("keep")
        link = self.root / "external.lock"
        link.symlink_to(target)
        config = {"prefix": str(prefix), "lock": str(link)}
        paths = programs.prefix_lock_paths(config, prefix)
        self.assertIn(link, paths)
        with self.assertRaises(OSError), launch.lock(link, patience=0):
            self.fail("must not follow a lock-file symlink")
        self.assertEqual(target.read_text(), "keep")

    def test_prefix_and_default_lock_expand_home(self):
        prefix = self.root / "prefix"
        prefix.mkdir()
        with patch.dict(os.environ, {"HOME": str(self.root)}):
            self.assertEqual(programs.prefix_lock_paths({"prefix": "~/prefix"}, prefix),
                             [prefix / ".swv3-fex.lock"])

    def test_component_copy_refuses_all_source_prefix_locks(self):
        source = self.root / "source"
        source.mkdir()
        target = self.root / "target"
        installer = self.media / "setup.exe"
        installer.touch()
        locks = [self.root / "first.lock", self.root / "second.lock"]
        config = {"prefix": str(source), "lock": str(locks[0]), "programs": [
            {"prefix": str(source), "lock": str(locks[1])}]}

        class FakeWine:
            def __init__(self, _cfg, _release, _cache, prefix):
                self.env = {"WINEPREFIX": str(prefix)}

            def run(self, *args, **kwargs):
                raise AssertionError("Wine must not start")

        for held_path in [source / ".swv3-fex.lock", *locks]:
            with self.subTest(held=str(held_path)), open(held_path, "w") as held:
                fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with patch.object(programs, "Wine", FakeWine), \
                     patch.object(programs, "copy_setup", side_effect=AssertionError("must not copy")), \
                     contextlib.redirect_stdout(io.StringIO()), self.assertRaises(programs.Problem) as failure:
                    programs.install(config, self.root, self.root, target, installer, source)
                self.assertEqual(failure.exception.code, "busy")
                self.assertFalse(target.exists())

    def test_installer_waits_for_another_process_using_configured_lock(self):
        prefix = self.root / "prefix"
        drives = prefix / "dosdevices"
        drives.mkdir(parents=True)
        (prefix / "system.reg").touch()
        (drives / "z:").symlink_to("/")
        installer = self.media / "setup.exe"
        installer.touch()
        external = self.root / "process.lock"
        entered = threading.Event()
        errors = []

        class FakeWine:
            def __init__(self, _cfg, _release, _cache, prefix):
                self.env = {"WINEPREFIX": str(prefix)}

            def import_registry(self, _lines):
                entered.set()

            def run(self, *args, **kwargs):
                return SimpleNamespace(returncode=0)

            def wait(self, _timeout=None):
                pass

            def stop(self):
                pass

        blocker = sp.Popen([sys.executable, "-c", "import fcntl,sys; f=open(sys.argv[1],'w'); "
                            "fcntl.flock(f,fcntl.LOCK_EX); print('ready',flush=True); sys.stdin.readline()",
                            str(external)], stdin=sp.PIPE, stdout=sp.PIPE, text=True)
        self.addCleanup(lambda: blocker.poll() is None and blocker.kill())
        self.assertEqual(blocker.stdout.readline().strip(), "ready")

        def install():
            try:
                programs.install({"prefix": str(prefix), "lock": str(external)}, self.root, self.root,
                                 prefix, installer)
            except BaseException as error:
                errors.append(error)

        with patch.object(programs, "Wine", FakeWine), patch.object(programs, "installed", return_value=[]), \
             patch.object(programs.Path, "home", return_value=self.root), contextlib.redirect_stdout(io.StringIO()):
            worker = threading.Thread(target=install)
            worker.start()
            try:
                self.assertFalse(entered.wait(0.3), "installation entered while another process held the lock")
            finally:
                blocker.stdin.write("release\n")
                blocker.stdin.flush()
                blocker.wait(timeout=5)
                worker.join(timeout=5)
            self.assertFalse(worker.is_alive(), "installation did not resume after lock release")
            self.assertFalse(errors, repr(errors))
            self.assertTrue(entered.is_set())
        blocker.stdin.close()
        blocker.stdout.close()
        self.assertEqual(os.readlink(drives / "z:"), "/")

    def test_installer_dispatch_uses_free_drive_and_media_working_directory(self):
        prefix = self.root / "prefix"
        drives = prefix / "dosdevices"
        drives.mkdir(parents=True)
        (prefix / "system.reg").touch()
        (drives / "d::").symlink_to("/dev/example")
        (drives / "d:").symlink_to("/Volumes/existing")
        (drives / "h:").symlink_to(self.root)
        (drives / "z:").symlink_to("/")
        calls = []

        class FakeWine:
            def __init__(self, _cfg, _release, _cache, prefix):
                self.env = {"WINEPREFIX": str(prefix)}

            def import_registry(self, _lines):
                pass

            def wait(self, _timeout=None):
                pass

            def stop(self):
                pass

            def run(self, *args, **options):
                calls.append((args, options))
                self_test.assertEqual((drives / "e:").resolve(), self_test.media)
                self_test.assertEqual(os.readlink(drives / "d:"), "/Volumes/existing")
                self_test.assertEqual((drives / "h:").resolve(), self_test.root)
                self_test.assertFalse(os.path.lexists(drives / "z:"))
                return SimpleNamespace(returncode=0)

        self_test = self
        for suffix, expected in (("exe", (r"E:\setup.exe",)),
                                 ("msi", ("msiexec", "/i", r"E:\setup.msi"))):
            installer = self.media / ("setup." + suffix)
            installer.touch()
            with self.subTest(suffix=suffix), patch.object(programs, "Wine", FakeWine), \
                 patch.object(programs, "installed", return_value=[]), \
                 patch.object(programs.Path, "home", return_value=self.root), contextlib.redirect_stdout(io.StringIO()):
                programs.install({}, self.root, self.root, prefix, installer)
            self.assertEqual(calls[-1], (expected, {"cwd": self.media}))
            self.assertFalse(os.path.lexists(drives / "e:"))
            self.assertEqual(os.readlink(drives / "d::"), "/dev/example")
            self.assertEqual((drives / "h:").resolve(), self.root)
            self.assertEqual(os.readlink(drives / "z:"), "/")

    def test_temporarily_unmap_does_not_replace_a_new_mapping(self):
        path = self.drives / "z:"
        path.symlink_to("/old")
        with self.assertRaises(programs.Problem):
            with programs.temporarily_unmap(path):
                path.symlink_to("/new")
        self.assertEqual(os.readlink(path), "/new")
        path.unlink()
        path.write_text("user data")
        with self.assertRaises(programs.Problem):
            with programs.temporarily_unmap(path):
                self.fail("must not remove a regular file")
        self.assertEqual(path.read_text(), "user data")

    def test_raw_home_device_does_not_get_overwritten(self):
        prefix = self.root / "prefix"
        drives = prefix / "dosdevices"
        drives.mkdir(parents=True)
        (prefix / "system.reg").touch()
        (drives / "h::").symlink_to("/dev/device")
        installer = self.media / "setup.exe"
        installer.touch()

        class FakeWine:
            def __init__(self, _cfg, _release, _cache, prefix):
                self.env = {"WINEPREFIX": str(prefix)}

            def import_registry(self, _lines):
                pass

            def stop(self):
                pass

            def run(self, *args, **options):
                raise AssertionError("must refuse before running the installer")

        with patch.object(programs, "Wine", FakeWine), contextlib.redirect_stdout(io.StringIO()), \
             self.assertRaises(programs.Problem):
            programs.install({}, self.root, self.root, prefix, installer)
        self.assertEqual(os.readlink(drives / "h::"), "/dev/device")
        self.assertFalse(os.path.lexists(drives / "h:"))

    def test_existing_home_mapping_survives_refusal(self):
        prefix = self.root / "prefix"
        drives = prefix / "dosdevices"
        drives.mkdir(parents=True)
        (prefix / "system.reg").touch()
        (drives / "h:").symlink_to("/Volumes/keep")
        (drives / "z:").symlink_to("/")
        installer = self.media / "setup.exe"
        installer.touch()
        events = []

        class FakeWine:
            def __init__(self, _cfg, _release, _cache, prefix):
                self.env = {"WINEPREFIX": str(prefix)}

            def import_registry(self, _lines):
                pass

            def stop(self):
                events.append("stopped")

            def run(self, *args, **options):
                raise AssertionError("must refuse before running the installer")

        with patch.object(programs, "Wine", FakeWine), patch.object(programs.Path, "home", return_value=self.root), \
             contextlib.redirect_stdout(io.StringIO()), self.assertRaises((RuntimeError, programs.Problem)):
            programs.install({}, self.root, self.root, prefix, installer)
        self.assertEqual(events, ["stopped"])
        self.assertEqual(os.readlink(drives / "h:"), "/Volumes/keep")
        self.assertEqual(os.readlink(drives / "z:"), "/")

    def test_failed_installer_stops_server_before_restoring_drives(self):
        prefix = self.root / "prefix"
        drives = prefix / "dosdevices"
        drives.mkdir(parents=True)
        (prefix / "system.reg").touch()
        (drives / "h:").symlink_to(self.root)
        (drives / "z:").symlink_to("/")
        installer = self.media / "setup.exe"
        installer.touch()
        events = []

        class FakeWine:
            def __init__(self, _cfg, _release, _cache, prefix):
                self.env = {"WINEPREFIX": str(prefix)}

            def import_registry(self, _lines):
                pass

            def stop(self):
                events.append((os.path.lexists(drives / "d:"), os.path.lexists(drives / "z:")))

            def run(self, *args, **options):
                raise OSError("installer launch failed")

        with patch.object(programs, "Wine", FakeWine), patch.object(programs, "installed", return_value=[]), \
             patch.object(programs.Path, "home", return_value=self.root), contextlib.redirect_stdout(io.StringIO()), \
             self.assertRaisesRegex(OSError, "installer launch failed"):
            programs.install({}, self.root, self.root, prefix, installer)
        self.assertEqual(events, [(True, False)])
        self.assertFalse(os.path.lexists(drives / "d:"))
        self.assertEqual((drives / "h:").resolve(), self.root)
        self.assertEqual(os.readlink(drives / "z:"), "/")

    def test_nonzero_installer_status_is_not_reported_as_finished(self):
        for index, (suffix, status) in enumerate((("exe", 67), ("msi", 194), ("exe", -9))):
            prefix = self.root / f"prefix-{index}"
            drives = prefix / "dosdevices"
            drives.mkdir(parents=True)
            (prefix / "system.reg").touch()
            (drives / "z:").symlink_to("/")
            installer = self.media / f"setup-{index}.{suffix}"
            installer.touch()
            events = []

            class FakeWine:
                def __init__(self, _cfg, _release, _cache, prefix):
                    self.env = {"WINEPREFIX": str(prefix)}

                def import_registry(self, _lines):
                    pass

                def run(self, *args, **options):
                    return SimpleNamespace(returncode=status)

                def wait(self, _timeout=None):
                    events.append("wait")

                def stop(self):
                    events.append("stop")

            output = io.StringIO()
            with self.subTest(suffix=suffix, status=status), patch.object(programs, "Wine", FakeWine), \
                 patch.object(programs, "installed", return_value=[]) as scan, \
                 patch.object(programs.Path, "home", return_value=self.root), contextlib.redirect_stdout(output), \
                 self.assertRaises(programs.Problem) as failure:
                programs.install({}, self.root, self.root, prefix, installer)
            self.assertIn(str(status), failure.exception.detail)
            self.assertEqual(events, ["wait", "stop"])
            self.assertEqual(scan.call_count, 1)
            self.assertNotIn('"finished": true', output.getvalue())
            self.assertFalse(os.path.lexists(drives / "d:"))
            self.assertEqual(os.readlink(drives / "z:"), "/")

    def test_failed_server_stop_preserves_mappings_for_running_processes(self):
        installer = self.media / "setup.exe"
        installer.touch()
        failures = (OSError("server still running"), sp.TimeoutExpired("wineserver", 20))
        for index, stop_error in enumerate(failures):
            prefix = self.root / f"prefix-{index}"
            drives = prefix / "dosdevices"
            drives.mkdir(parents=True)
            (prefix / "system.reg").touch()
            (drives / "z:").symlink_to("/")

            class FakeWine:
                def __init__(self, _cfg, _release, _cache, prefix):
                    self.env = {"WINEPREFIX": str(prefix)}

                def import_registry(self, _lines):
                    pass

                def stop(self):
                    raise stop_error

                def run(self, *args, **options):
                    raise OSError("installer launch failed")

            with self.subTest(stop_error=type(stop_error).__name__), patch.object(programs, "Wine", FakeWine), \
                 patch.object(programs, "installed", return_value=[]), \
                 patch.object(programs.Path, "home", return_value=self.root), contextlib.redirect_stdout(io.StringIO()), \
                 self.assertRaises(type(stop_error)):
                programs.install({}, self.root, self.root, prefix, installer)
            self.assertEqual((drives / "d:").resolve(), self.media)
            self.assertEqual((drives / "h:").resolve(), self.root)
            self.assertFalse(os.path.lexists(drives / "z:"))


class ServerStopTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.server = self.root / "server"
        self.wine = object.__new__(programs.Wine)
        self.wine.server = self.server
        self.wine.env = {"WINEPREFIX": str(self.root), "PATH": "/usr/bin:/bin"}

    def script(self, body):
        self.server.write_text("#!/bin/sh\n" + body + "\n")
        self.server.chmod(0o700)

    def test_unexpected_server_exit_is_reported(self):
        self.script("exit 7")
        with self.assertRaises(programs.Problem):
            self.wine.stop()

    def test_server_command_timeout_is_reported(self):
        self.script("exec /bin/sleep 10")
        with patch.object(programs, "SERVER_STOP_TIMEOUT", 0.25), self.assertRaises(sp.TimeoutExpired):
            self.wine.stop()

    def test_available_timeout_diagnostic_is_forwarded(self):
        failure = sp.TimeoutExpired("wineserver", 20, stderr=b"before timeout\n")
        with patch.object(programs.sp, "run", side_effect=failure), \
             contextlib.redirect_stderr(io.StringIO()) as output, self.assertRaises(sp.TimeoutExpired):
            self.wine.stop()
        self.assertIn("before timeout", output.getvalue())

    def test_server_absent_exit_does_not_count_as_failure(self):
        self.script("exit 1")
        self.wine.stop()

    def test_server_error_message_is_reported_even_with_ambiguous_exit(self):
        self.script("printf 'server error\\n' >&2; exit 1")
        with contextlib.redirect_stderr(io.StringIO()) as output, self.assertRaises(programs.Problem):
            self.wine.stop()
        self.assertIn("server error", output.getvalue())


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


class ProgramTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.config = self.root / "config.json"
        self.prefix = self.root / "old" / "prefix"
        folder = self.prefix / "drive_c/Program Files/SOLIDWORKS"
        (folder / "lang").mkdir(parents=True)
        (folder / "SLDWORKS.exe").write_bytes(module((33, 5, 0)))
        (folder / "lang/й.txt").write_text("text")
        (folder / "tool").write_text("#!/bin/sh\n")
        (folder / "tool").chmod(0o755)
        (self.prefix / "inside").symlink_to(folder / "lang")
        (self.prefix / "relative").symlink_to("drive_c")
        (self.prefix / "outside").symlink_to("/usr/bin/true")
        self.other = self.root / "new"
        self.other.mkdir()
        self.lock = self.root / "main.lock"
        self.save({"prefix": str(self.prefix), "runtime_app": str(self.root / "Wine.app"), "lock": str(self.lock),
                   "programs": [{"id": "solidworks-2024", "year": 2024, "prefix": str(self.prefix / "nested")}]})

    def save(self, config):
        self.config.write_text(json.dumps(config))

    def read(self):
        return json.loads(self.config.read_text())

    def call(self, function, *arguments):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            function(*arguments)
        return [json.loads(line) for line in output.getvalue().splitlines()]

    def check_moved(self, target):
        self.assertFalse(self.prefix.exists())
        config = self.read()
        self.assertEqual(config["prefix"], str(target))
        self.assertEqual(config["programs"][0]["prefix"], str(target / "nested"))
        self.assertEqual(config["runtime_app"], str(self.root / "Wine.app"))
        self.assertNotIn(programs.MOVING, config)
        self.assertEqual((target / "inside").resolve(), (target / "drive_c/Program Files/SOLIDWORKS/lang").resolve())
        self.assertEqual(os.readlink(target / "relative"), "drive_c")
        self.assertEqual(os.readlink(target / "outside"), "/usr/bin/true")
        self.assertEqual((target / "inside/й.txt").read_text(), "text")
        self.assertTrue(os.access(target / "drive_c/Program Files/SOLIDWORKS/tool", os.X_OK))

    def test_finds_the_installed_versions(self):
        newer = self.prefix / "drive_c/Program Files/SOLIDWORKS Corp/SOLIDWORKS"
        newer.mkdir(parents=True)
        (newer / "SLDWORKS.exe").write_bytes(module((35, 0, 0)))
        (self.prefix / "drive_c/Program Files/Old").mkdir()
        (self.prefix / "drive_c/Program Files/Old/SLDWORKS.exe").write_bytes(module((20, 0, 0)))
        (self.prefix / "drive_c/Program Files/Bad").mkdir()
        (self.prefix / "drive_c/Program Files/Bad/SLDWORKS.exe").write_bytes(b"not a module")
        self.assertEqual(programs.installed(self.prefix), [
            {"year": 2027, "version": "35.0", "program": "drive_c/Program Files/SOLIDWORKS Corp/SOLIDWORKS/SLDWORKS.exe"},
            {"year": 2025, "version": "33.5", "program": "drive_c/Program Files/SOLIDWORKS/SLDWORKS.exe"}])

    def test_moves_on_the_same_disk(self):
        messages = self.call(programs.move, self.config, self.prefix, self.other, "SOLIDWORKS 2025")
        self.assertEqual(messages[-1], {"finished": True, "path": str(self.other / "SOLIDWORKS 2025"), "left": None})
        self.check_moved(self.other / "SOLIDWORKS 2025")

    def disk(self, system):
        image, mount = self.root / "disk.dmg", self.root / "disk"
        mount.mkdir()
        sp.run(["hdiutil", "create", "-quiet", "-size", "1200m", "-type", "SPARSE", "-fs", system, "-volname", "SWTEST",
                image], check=True)
        sp.run(["hdiutil", "attach", "-quiet", "-nobrowse", "-mountpoint", mount, f"{image}.sparseimage"], check=True)
        self.addCleanup(sp.run, ["hdiutil", "detach", "-quiet", "-force", mount])
        return mount.resolve()

    def test_moves_to_another_disk(self):
        mount = self.disk("APFS")
        messages = self.call(programs.move, self.config, self.prefix, mount, "SOLIDWORKS 2025")
        self.assertEqual(messages[-1]["path"], str(mount / "SOLIDWORKS 2025"))
        self.check_moved(mount / "SOLIDWORKS 2025")

    def test_a_damaged_copy_changes_nothing(self):
        mount, before = self.disk("APFS"), self.read()
        copy = programs.copy

        def damaged(source, target):
            copy(source, target)
            (target / "drive_c/Program Files/SOLIDWORKS/lang/й.txt").write_text("tExt")

        with patch("programs.copy", damaged), self.assertRaises(programs.Problem) as caught:
            self.call(programs.move, self.config, self.prefix, mount)
        self.assertEqual(caught.exception.code, "verify")
        self.assertEqual(self.read(), before)
        self.assertTrue((self.prefix / "inside/й.txt").is_file())
        self.assertEqual([item.name for item in mount.iterdir() if not item.name.startswith(".fsev")], [])

    def test_refuses_a_disk_without_links(self):
        mount = self.disk("ExFAT")
        with self.assertRaises(programs.Problem) as caught:
            self.call(programs.move, self.config, self.prefix, mount)
        self.assertEqual(caught.exception.code, "disk")
        self.assertTrue(self.prefix.is_dir())

    def test_a_failed_configuration_brings_the_folder_back(self):
        before, write, calls = self.read(), programs.write_json, []

        def failing(path, value):
            calls.append(value)
            if len(calls) == 2:
                raise OSError("disk full")
            write(path, value)

        with patch("programs.write_json", failing), self.assertRaises(OSError):
            self.call(programs.move, self.config, self.prefix, self.other)
        self.assertEqual(self.read(), before)
        self.assertEqual((self.prefix / "inside/й.txt").read_text(), "text")

    def test_refusals(self):
        (self.other / "prefix").mkdir()
        for folder, code in ((self.other, "exists"), (self.prefix / "drive_c", "inside"), (Path("/Applications"), "place")):
            with self.subTest(code=code), self.assertRaises(programs.Problem) as caught:
                self.call(programs.move, self.config, self.prefix, folder)
            self.assertEqual(caught.exception.code, code)
        with self.lock.open("w") as file:
            fcntl.flock(file, fcntl.LOCK_EX)
            with self.assertRaises(programs.Problem) as caught:
                self.call(programs.move, self.config, self.prefix, self.root)
            self.assertEqual(caught.exception.code, "busy")
        self.assertTrue(self.prefix.is_dir())

    def toolbox(self, kit, setting=r"C:\\SOLIDWORKS Data", year=2025):
        """Runs `toolbox` on a prefix with the given setting; returns its messages and the registry lines."""
        prefix = self.root / "toolbox"
        data = prefix / "drive_c/SOLIDWORKS Data"
        (data / "lang/english").mkdir(parents=True, exist_ok=True)
        (data / "lang/english/swbrowser.sldedb").touch()
        (prefix / "dosdevices").mkdir(exist_ok=True)
        if not (prefix / "dosdevices/c:").is_symlink():
            (prefix / "dosdevices/c:").symlink_to("../drive_c")
        (prefix / "user.reg").write_text(
            "[Software\\\\SolidWorks\\\\SOLIDWORKS 2025\\\\General] 179\n#time=1\n"
            f'"Other"=dword:00000001\n"Toolbox Data Location"="{setting}"\n\n[Software\\\\Wine] 1\n')
        lines, output = [], io.StringIO()
        with patch.object(programs, "Wine") as wine, contextlib.redirect_stdout(output):
            wine.return_value.import_registry = lines.extend
            programs.toolbox({"prefix": str(prefix), "year": year, "runtime_app": "/"}, None, None, prefix, kit)
        return data / "browser", [json.loads(line) for line in output.getvalue().splitlines()], lines

    def kit(self, release="20250-40500-110"):
        folder = self.root / f"SW {release[:4]}"
        (folder / "Toolbox").mkdir(parents=True)
        with zipfile.ZipFile(folder / "Toolbox/iso.zip", "w") as archive:
            archive.writestr("ISO/bolts/bolt.sldprt", b"model")
            archive.writestr("../../outside.sldprt", b"bad")
            archive.writestr("ISO\\nuts\\nut.sldprt", b"nut")
        (folder / "CheckFile_Toolbox_iso.exe.dat").write_bytes(f"Release = {release}\r\n".encode("utf-16"))
        return folder

    def test_toolbox_models(self):
        kit, program = self.kit(), {"year": 2025, "program": "drive_c/Program Files/SOLIDWORKS/SLDWORKS.exe"}
        self.assertFalse(programs.toolbox_ready(self.prefix, program))
        browser, messages, lines = self.toolbox(kit)
        self.assertTrue(programs.toolbox_ready(self.root / "toolbox", program))
        self.assertEqual((browser / "ISO/bolts/bolt.sldprt").read_bytes(), b"model")
        self.assertEqual((browser / "ISO/nuts/nut.sldprt").read_bytes(), b"nut")
        self.assertFalse(list(self.root.rglob("outside.sldprt")))
        self.assertEqual((messages[-1]["finished"], messages[-1]["count"]), (True, 2))
        self.assertIn("Toolbox Browser", lines[0])
        self.assertFalse([line for line in lines if "Data Location" in line])
        # A model with the user's sizes stays, the list of an empty folder goes.
        (browser / "ISO/bolts/bolt.sldprt").write_bytes(b"with sizes")
        (browser / "ISO/nuts/nut.sldprt").unlink()
        (browser / "ToolboxFiles.index").write_text("empty")
        _, messages, _ = self.toolbox(kit.parent)
        self.assertEqual(messages[-1]["count"], 1)
        self.assertEqual((browser / "ISO/bolts/bolt.sldprt").read_bytes(), b"with sizes")
        self.assertFalse((browser / "ToolboxFiles.index").exists())

    def test_toolbox_repairs_a_relative_folder(self):
        browser, _, lines = self.toolbox(self.kit() / "Toolbox", setting="SOLIDWORKS Data")
        self.assertTrue((browser / "ISO/bolts/bolt.sldprt").exists())
        self.assertIn('"Toolbox Data Location"="C:\\\\SOLIDWORKS Data"', lines)

    def test_toolbox_refusals(self):
        for kit, code in ((self.kit("20240-40500-100"), "toolboxYear"), (self.root, "toolboxYear")):
            with self.subTest(kit=kit), self.assertRaises(programs.Problem) as problem:
                self.toolbox(kit)
            self.assertEqual((problem.exception.code, problem.exception.detail), (code, "SOLIDWORKS 2024"))
        empty = self.root / "empty"
        empty.mkdir()
        with self.assertRaises(programs.Problem) as problem:
            self.toolbox(empty)
        self.assertEqual(problem.exception.code, "toolboxKit")

    def second_disk(self):
        """Another file system: a disk image on the Mac, the memory disk elsewhere."""
        if sys.platform == "darwin":
            return self.disk("APFS")
        memory = Path("/dev/shm")
        if not memory.is_dir() or memory.stat().st_dev == self.root.stat().st_dev:
            self.skipTest("no second file system")
        self.enterContext(patch("programs.copy", lambda source, target: sp.run(["cp", "-a", source, target], check=True)))
        self.enterContext(patch("programs.contents", lambda path: Path(path).read_bytes()))
        return Path(self.enterContext(tempfile.TemporaryDirectory(dir=memory))).resolve()

    def keep(self):
        """Moves the prefix to another disk with the old folder kept; returns the new place."""
        (self.prefix / "system.reg").write_text("WINE REGISTRY")
        target = self.second_disk() / "SOLIDWORKS 2025"
        messages = self.call(programs.move, self.config, self.prefix, target.parent, target.name, True)
        self.assertEqual(messages[-1], {"finished": True, "path": str(target), "left": str(self.prefix)})
        return target

    def test_the_old_folder_stays_until_it_is_discarded(self):
        target = self.keep()
        config = self.read()
        self.assertEqual((config["prefix"], config["programs"][0]["prefix"]), (str(target), str(target / "nested")))
        self.assertEqual([(item["from"], item["to"]) for item in config[programs.MOVED]], [(str(self.prefix), str(target))])
        self.assertEqual((self.prefix / "inside/й.txt").read_text(), "text")
        messages = self.call(programs.discard, self.config, self.prefix)
        self.assertEqual(messages[-1], {"finished": True, "path": str(target), "left": None})
        self.check_moved(target)
        self.assertNotIn(programs.MOVED, self.read())

    def test_returns_to_the_old_folder(self):
        before, target = self.read(), self.keep()
        self.call(programs.restore, self.config, self.prefix)
        config = self.read()
        left = config.pop(programs.MOVED)
        self.assertEqual(config, before)
        self.assertEqual([(item["from"], item["to"]) for item in left], [(str(target), str(self.prefix))])
        self.call(programs.discard, self.config, target)
        self.assertFalse(target.exists())
        self.assertEqual(self.read(), before)
        self.assertTrue((self.prefix / "inside/й.txt").is_file())

    def test_returns_when_the_new_disk_is_gone(self):
        before, target = self.read(), self.keep()
        target.rename(target.with_name("elsewhere"))
        with self.assertRaises(programs.Problem):  # the old folder is the only copy at hand
            self.call(programs.discard, self.config, self.prefix)
        self.assertTrue((self.prefix / "inside/й.txt").is_file())
        self.call(programs.restore, self.config, self.prefix)
        self.assertEqual(self.read(), before)

    def test_deletes_only_the_folder_it_left(self):
        target = self.keep()
        for path in (self.other, target, self.root):
            with self.subTest(path=path), self.assertRaises(programs.Problem):
                self.call(programs.discard, self.config, path)
        self.prefix.rename(self.root / "aside")
        self.prefix.mkdir()  # another folder at the old place
        (self.prefix / "mine.txt").write_text("mine")
        self.call(programs.discard, self.config, self.prefix)
        self.assertEqual((self.prefix / "mine.txt").read_text(), "mine")
        self.assertNotIn(programs.MOVED, self.read())

    def test_a_kept_folder_in_use_is_not_deleted(self):
        target = self.keep()
        config = self.read()
        self.save(config | {"local_workspace": str(self.prefix / "drive_c")})
        with self.assertRaises(programs.Problem) as caught:
            self.call(programs.discard, self.config, self.prefix)
        self.assertEqual(caught.exception.code, "inside")
        self.save(config)
        for path in (self.lock, target / ".swv3-fex.lock", self.prefix / ".swv3-fex.lock"):
            for command in (programs.discard, programs.restore):
                with self.subTest(path=path, command=command.__name__), path.open("w") as file:
                    fcntl.flock(file, fcntl.LOCK_EX)
                    with self.assertRaises(programs.Problem) as caught:
                        self.call(command, self.config, self.prefix)
                    self.assertEqual(caught.exception.code, "busy")
        self.assertEqual(self.read(), config)
        self.assertTrue((self.prefix / "inside/й.txt").is_file())

    def test_a_later_move_keeps_track_of_the_old_folder(self):
        target = self.keep()
        self.call(programs.move, self.config, target, target.parent, "Renamed", True)
        record, = self.read()[programs.MOVED]
        self.assertEqual((record["from"], record["to"]), (str(self.prefix), str(target.with_name("Renamed"))))
        self.call(programs.discard, self.config, self.prefix)
        self.check_moved(target.with_name("Renamed"))

    def test_recovers_a_move_cut_off_before_the_configuration(self):
        before, target = self.read(), self.keep()
        self.save(before | {programs.MOVING: {"from": str(self.prefix), "to": str(target)}})
        self.call(programs.recover, self.config)
        config = self.read()
        self.assertEqual(config["prefix"], str(target))
        self.assertEqual(config[programs.MOVED][0]["from"], str(self.prefix))
        self.assertTrue((self.prefix / "inside/й.txt").is_file())

    def test_recovers_an_interrupted_move(self):
        target = self.other / "SOLIDWORKS 2025"
        before = self.read()
        self.save(before | {programs.MOVING: {"from": str(self.prefix), "to": str(target)}})
        self.call(programs.recover, self.config)  # cut off before the folder moved
        self.assertEqual(self.read(), before)
        self.save(before | {programs.MOVING: {"from": str(self.prefix), "to": str(target)}})
        self.prefix.rename(target)  # cut off after it
        self.call(programs.recover, self.config)
        self.check_moved(target)



class RunProgramTests(unittest.TestCase):
    """Running a program of the user's with the generic profile (programs.py run)."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.prefix = self.root / "prefix"
        (self.prefix / "drive_c/Games").mkdir(parents=True)
        (self.prefix / "dosdevices").mkdir()
        (self.prefix / "system.reg").write_text("WINE REGISTRY")
        self.inside = self.prefix / "drive_c/Games/game.exe"
        self.inside.write_bytes(b"MZ")
        self.outside = self.root / "Downloads" / "tool.exe"
        self.outside.parent.mkdir()
        self.outside.write_bytes(b"MZ")
        self.overlay = self.root / "overlay"
        self.overlay.mkdir()
        self.session = SimpleNamespace(run=lambda *a, **k: SimpleNamespace(returncode=0), wait=lambda: None, stop=lambda: None)
        self.calls = []

    def run_program(self, program, prefix=None):
        def fake(*command, **options):
            self.calls.append((command, options, sorted(p.name for p in (self.prefix / "dosdevices").iterdir())))
            return SimpleNamespace(returncode=3)
        self.session.run = fake
        with (patch("launch.verify_overlay"), patch("launch.lock", contextlib.nullcontext),
              patch.object(programs, "Wine", return_value=self.session) as wine,
              patch.object(programs, "prefix_lock_paths", return_value=[]),
              contextlib.redirect_stdout(io.StringIO()) as out):
            programs.run_program({}, self.root, self.root, self.overlay, prefix or self.prefix, program)
        self.wine = wine
        return [json.loads(line) for line in out.getvalue().splitlines()]

    def test_a_program_inside_drive_c_starts_where_it_is(self):
        messages = self.run_program(self.inside)
        self.assertEqual(self.calls[0][0], ("C:\\Games\\game.exe",))
        self.assertEqual(self.calls[0][1]["cwd"], self.inside.parent)
        self.assertEqual(messages[-1], {"finished": True, "status": 3})

    def test_any_other_program_gets_a_drive_of_its_own_folder_only_while_it_runs(self):
        self.run_program(self.outside)
        command, options, drives = self.calls[0]
        self.assertEqual(command, ("D:\\tool.exe",))
        self.assertEqual(options["cwd"], self.outside.parent)
        self.assertIn("d:", drives)
        self.assertEqual(list((self.prefix / "dosdevices").iterdir()), [])

    def test_the_generic_profile_has_no_solidworks_compatibility(self):
        self.run_program(self.inside)
        self.assertIn("overlay", self.wine.call_args.kwargs)
        self.assertNotIn("CADNATIVEUI_SW_COMPAT", programs.GENERIC_PROFILE)
        self.assertNotIn("CADNATIVEUI_NATIVE_MENU", programs.GENERIC_PROFILE)

    def test_the_language_reaches_the_wine_session_and_is_checked(self):
        with (patch("launch.verify_overlay"), patch("launch.lock", contextlib.nullcontext),
              patch.object(programs, "Wine", return_value=self.session) as wine,
              patch.object(programs, "prefix_lock_paths", return_value=[]),
              contextlib.redirect_stdout(io.StringIO())):
            programs.run_program({}, self.root, self.root, self.overlay, self.prefix, self.inside, "de_DE")
        self.assertEqual(wine.call_args.kwargs["locale"], "de_DE")
        self.assertEqual(programs.locale_name("ru_RU"), "ru_RU")
        for bad in ("ru", "ru_ru", "ru_RU; rm", "../x", ""):
            with self.assertRaises(argparse.ArgumentTypeError):
                programs.locale_name(bad)

    def test_refuses_what_is_not_a_program_or_a_prefix(self):
        text = self.root / "notes.txt"
        text.write_text("x")
        with self.assertRaises(programs.Problem) as error:
            self.run_program(text)
        self.assertEqual(error.exception.code, "program")
        with self.assertRaises(programs.Problem) as error:
            self.run_program(self.outside, prefix=self.root / "Downloads")
        self.assertEqual(error.exception.code, "prefix")

    def test_a_stopped_program_stops_the_wine_session(self):
        stopped = []
        self.session.stop = lambda: stopped.append(True)
        def interrupted(*command, **options):
            raise KeyboardInterrupt
        with (patch("launch.verify_overlay"), patch("launch.lock", contextlib.nullcontext),
              patch.object(programs, "Wine", return_value=SimpleNamespace(run=interrupted, wait=lambda: None, stop=self.session.stop)),
              patch.object(programs, "prefix_lock_paths", return_value=[]),
              contextlib.redirect_stdout(io.StringIO())):
            with self.assertRaises(KeyboardInterrupt):
                programs.run_program({}, self.root, self.root, self.overlay, self.prefix, self.inside)
        self.assertEqual(stopped, [True])


if __name__ == "__main__":
    unittest.main()
