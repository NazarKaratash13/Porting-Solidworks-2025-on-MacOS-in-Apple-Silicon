"""A session killed inside graphics_profile, then the next launch.

The fake below stands in for `wine reg` (query, add, delete, export, import) with an in-memory
registry and a C: drive in a temporary folder, so this runs on Linux. A kill is modelled by making
every registry command after it fail with Killed, so the rollback in graphics_profile never happens
and the registry and SWV3Profile-* folder stay as a SIGKILL or power cut would leave them.
"""
import copy
import importlib.util
import json
from pathlib import Path, PureWindowsPath
import tempfile
import unittest

LAUNCHER = Path(__file__).resolve().parents[1] / "launch.py"
SPEC = importlib.util.spec_from_file_location("fex_launcher_recovery", LAUNCHER)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

HIVE = "HKEY_CURRENT_USER"


class Killed(BaseException):
    """The launcher process ended here; nothing after it runs."""


def long_key(key):
    return HIVE + key[len("HKCU"):] if key.startswith("HKCU") else key


class FakeWineRegistry(MODULE.Registry):
    def __init__(self, drive, keys):
        super().__init__("wine", {})
        self.drive, self.keys = drive, keys
        self.dead = False
        self.kill_before = None  # a predicate on the command; True kills the launcher before it runs

    def path(self, guest):
        parts = PureWindowsPath(guest).parts
        assert parts[0].upper() == "C:\\", guest
        return self.drive.joinpath(*parts[1:])

    def subkeys(self, key):
        key = long_key(key).lower()
        return sorted(k for k in self.keys if k.lower() == key or k.lower().startswith(key + "\\"))

    def dump(self, key):
        lines = []
        for name in self.subkeys(key):
            lines.append(name)
            for value, (kind, data) in sorted(self.keys[name].items()):
                lines.append(f"    {value}    {kind}    {data}")
            lines.append("")
        return "\n".join(lines) + "\n"

    def run(self, *args, missing=False):
        if self.dead:
            raise Killed(args)
        if self.kill_before and self.kill_before(args):
            self.dead = True
            raise Killed(args)
        command, key, rest = args[0], args[1], list(args[2:])
        if command == "query":
            found = self.subkeys(key)
            if not found:
                return self.missing(missing, args)
            if "/v" in rest:
                name = rest[rest.index("/v") + 1]
                values = self.keys[found[0]]
                if name not in values:
                    return self.missing(missing, args)
                kind, data = values[name]
                return f"{found[0]}\n    {name}    {kind}    {data}\n\n"
            return self.dump(key)
        if command == "add":
            name, kind, data = (rest[rest.index(flag) + 1] for flag in ("/v", "/t", "/d"))
            self.keys.setdefault(long_key(key), {})[name] = (kind, data)
            return ""
        if command == "delete":
            found = self.subkeys(key)
            if not found:
                return self.missing(missing, args)
            if "/v" in rest:
                name = rest[rest.index("/v") + 1]
                if name not in self.keys[found[0]]:
                    return self.missing(missing, args)
                del self.keys[found[0]][name]
            else:
                for name in found:
                    del self.keys[name]
            return ""
        if command == "export":
            found = self.subkeys(key)
            if not found:
                return self.missing(missing, args)
            lines = ["Windows Registry Editor Version 5.00", ""]
            for name in found:
                lines.append(f"[{name}]")
                lines += [f'"{value}"="{kind}:{data}"' for value, (kind, data) in sorted(self.keys[name].items())]
                lines.append("")
            # Wine writes reg exports as UTF-16 with a byte-order mark and CRLF line ends.
            self.path(rest[0]).write_bytes("\r\n".join(lines).encode("utf-16"))
            return ""
        if command == "import":
            text = MODULE.registry_export_text(self.path(key)).replace("\r\n", "\n")
            current = None
            for line in text.split("\n")[1:]:
                if line.startswith("["):
                    current = line[1:-1]
                    self.keys.setdefault(current, {})
                elif line.startswith('"'):
                    value, data = line.split("=", 1)
                    kind, data = data.strip('"').split(":", 1)
                    self.keys[current][value.strip('"')] = (kind, data)
            return ""
        raise AssertionError(args)

    @staticmethod
    def missing(missing, args):
        if missing:
            return None
        raise RuntimeError(f"Wine registry command failed: {args[0]} (1)")


CURRENT = long_key(MODULE.CURRENT)
VENDOR = long_key(MODULE.VENDOR)


def observed_adapter():
    return {CURRENT: {"Vendor": ("REG_SZ", "WineMetalGL"),
                      "Renderer": ("REG_SZ", "Apple M4 (WineMetalGL)"),
                      "Workarounds": ("REG_DWORD", "0x30008")}}


class KilledSessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.drive = Path(self.tmp.name)
        self.before = observed_adapter()
        self.reg = FakeWineRegistry(self.drive, copy.deepcopy(self.before))

    def tearDown(self):
        self.tmp.cleanup()

    def kill_while_solidworks_runs(self):
        with self.assertRaises(Killed):
            with MODULE.graphics_profile(self.reg, self.drive):
                # SOLIDWORKS writes its own adapter notes while it runs.
                self.reg.keys[CURRENT]["Workarounds"] = ("REG_DWORD", "0x1")
                self.reg.dead = True
                raise Killed("SIGKILL")
        self.reg.dead = False  # the next launch

    def test_a_killed_session_blocks_every_later_launch_before_recovery(self):
        """The reported failure: after a kill the launcher refuses with this message."""
        self.kill_while_solidworks_runs()
        self.assertEqual(self.reg.keys[VENDOR], {"Workarounds": ("REG_DWORD", "0")})
        with self.assertRaisesRegex(RuntimeError, "Interrupted graphics-profile transaction"):
            MODULE.require_no_interrupted_profile(self.drive)

    def test_recovery_restores_the_registry_and_the_next_session_starts(self):
        self.kill_while_solidworks_runs()
        recovered = MODULE.recover_interrupted_profile(self.reg, self.drive)
        self.assertEqual(len(recovered), 1)
        self.assertEqual(self.reg.keys, self.before)
        self.assertEqual(list(self.drive.iterdir()), [])
        MODULE.require_no_interrupted_profile(self.drive)
        with MODULE.graphics_profile(self.reg, self.drive):
            self.assertEqual(self.reg.keys[VENDOR], {"Workarounds": ("REG_DWORD", "0")})
        self.assertEqual(self.reg.keys, self.before)

    def test_an_existing_vendor_key_keeps_its_other_values(self):
        self.before[VENDOR] = {"Other": ("REG_SZ", "kept")}
        self.reg.keys = copy.deepcopy(self.before)
        self.kill_while_solidworks_runs()
        MODULE.recover_interrupted_profile(self.reg, self.drive)
        self.assertEqual(self.reg.keys, self.before)

    def test_a_kill_during_the_backup_changed_nothing(self):
        def partial_export(args):
            if args[0] == "export":
                txn = next(self.drive.glob("SWV3Profile-*"))
                (txn / "current.reg").write_bytes("Windows Registry Editor Version 5.00\r\n\r\n[HKEY_CU".encode("utf-16"))
                return True
            return False
        self.reg.kill_before = partial_export
        with self.assertRaises(Killed):
            with MODULE.graphics_profile(self.reg, self.drive):
                self.fail("the session must not start")
        self.reg.dead, self.reg.kill_before = False, None
        recovered = MODULE.recover_interrupted_profile(self.reg, self.drive)
        self.assertEqual(len(recovered), 1)
        self.assertTrue(recovered[0].endswith(": nothing had changed"))
        self.assertEqual(self.reg.keys, self.before)
        self.assertEqual(list(self.drive.iterdir()), [])

    def test_a_kill_during_the_rollback_is_finished(self):
        # Killed after the vendor value was removed and the Current key deleted, before the import.
        self.reg.kill_before = lambda args: args[0] == "import"
        with self.assertRaises(Killed):
            with MODULE.graphics_profile(self.reg, self.drive):
                self.reg.keys[CURRENT]["Workarounds"] = ("REG_DWORD", "0x1")
        self.assertNotIn(CURRENT, self.reg.keys)
        self.reg.dead, self.reg.kill_before = False, None
        MODULE.recover_interrupted_profile(self.reg, self.drive)
        self.assertEqual(self.reg.keys, self.before)

    def test_a_kill_during_recovery_is_recovered_by_the_next_launch(self):
        self.kill_while_solidworks_runs()
        self.reg.kill_before = lambda args: args[0] == "import"
        with self.assertRaises(Killed):
            MODULE.recover_interrupted_profile(self.reg, self.drive)
        self.reg.dead, self.reg.kill_before = False, None
        MODULE.recover_interrupted_profile(self.reg, self.drive)
        self.assertEqual(self.reg.keys, self.before)
        self.assertEqual(list(self.drive.iterdir()), [])

    def test_an_older_launchers_transaction_restores_current_and_leaves_the_vendor_value(self):
        self.kill_while_solidworks_runs()
        txn = next(self.drive.glob("SWV3Profile-*"))
        (txn / MODULE.PROFILE_JOURNAL).unlink()  # older launchers kept only current.reg
        recovered = MODULE.recover_interrupted_profile(self.reg, self.drive)
        self.assertIn("vendor Workarounds left as found", recovered[0])
        self.assertEqual(self.reg.keys[CURRENT], self.before[CURRENT])
        self.assertEqual(self.reg.keys[VENDOR], {"Workarounds": ("REG_DWORD", "0")})

    def test_unexpected_contents_stop_the_launch_and_change_nothing(self):
        self.kill_while_solidworks_runs()
        txn = next(self.drive.glob("SWV3Profile-*"))
        (txn / "notes.txt").write_text("mine")
        crashed = copy.deepcopy(self.reg.keys)
        with self.assertRaisesRegex(RuntimeError, "Unexpected files"):
            MODULE.recover_interrupted_profile(self.reg, self.drive)
        self.assertEqual(self.reg.keys, crashed)
        self.assertTrue((txn / "current.reg").is_file())

    def test_an_unreadable_journal_keeps_the_backup(self):
        self.kill_while_solidworks_runs()
        txn = next(self.drive.glob("SWV3Profile-*"))
        (txn / MODULE.PROFILE_JOURNAL).write_text("{not json")
        crashed = copy.deepcopy(self.reg.keys)
        with self.assertRaisesRegex(RuntimeError, "Unreadable graphics-profile journal"):
            MODULE.recover_interrupted_profile(self.reg, self.drive)
        self.assertEqual(self.reg.keys, crashed)
        self.assertTrue((txn / "current.reg").is_file())

    def test_a_failed_check_keeps_both_states(self):
        self.kill_while_solidworks_runs()
        txn = next(self.drive.glob("SWV3Profile-*"))
        state = json.loads((txn / MODULE.PROFILE_JOURNAL).read_text())
        state["baseline"] = "something else"
        (txn / MODULE.PROFILE_JOURNAL).write_text(json.dumps(state))
        with self.assertRaisesRegex(RuntimeError, "Could not verify"):
            MODULE.recover_interrupted_profile(self.reg, self.drive)
        self.assertTrue((txn / "current.reg").is_file())
        self.assertIn("0x1", MODULE.registry_export_text(txn / "before-recovery.reg"))

    def test_a_clean_session_leaves_no_transaction(self):
        with MODULE.graphics_profile(self.reg, self.drive):
            pass
        self.assertEqual(list(self.drive.iterdir()), [])
        self.assertEqual(self.reg.keys, self.before)


if __name__ == "__main__":
    unittest.main()
