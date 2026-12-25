"""A session killed while a module from the overlay was staged in the prefix, then the next launch.

A kill is modelled by leaving the staged_dll context without its exit (the generator is kept
alive and never closed), or by stopping it at a chosen file operation, so the files stay as a
SIGKILL would leave them. Runs on Linux.
"""
import importlib.util
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

LAUNCHER = Path(__file__).resolve().parents[1] / "launch.py"
SPEC = importlib.util.spec_from_file_location("fex_launcher_dll_recovery", LAUNCHER)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class Killed(BaseException):
    pass


class StagedDllRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name).resolve()
        (root / "overlay").mkdir()
        (root / "system32").mkdir()
        self.source = root / "overlay" / "glu32.dll"
        self.source.write_bytes(b"candidate module")
        self.target = root / "system32" / "glu32.dll"
        self.original = self.target.with_name(".swv3-fex-original-glu32.dll")
        self.alive = []  # contexts whose exit never runs

    def tearDown(self):
        for context in self.alive:  # finish them now, quietly, instead of at garbage collection
            try:
                context.gen.close()
            except (Exception, Killed):
                pass
        self.alive.clear()
        self.tmp.cleanup()

    def kill_during_session(self):
        context = MODULE.staged_dll(self.source, self.target)
        context.__enter__()
        self.alive.append(context)  # the process is gone: no exit, no rollback

    def entries(self):
        return sorted(p.name for p in self.target.parent.iterdir())

    def test_a_killed_session_blocks_the_next_launch_without_recovery(self):
        """What the review found: before this change the next start stopped here."""
        self.target.write_bytes(b"windows glu32")
        self.kill_during_session()
        with self.assertRaisesRegex(RuntimeError, "Interrupted module substitution"):
            with mock.patch.object(MODULE, "recover_staged_dll", lambda *args: []):
                with MODULE.staged_dll(self.source, self.target):
                    pass

    def test_the_original_comes_back_and_the_next_session_runs(self):
        self.target.write_bytes(b"windows glu32")
        self.kill_during_session()
        self.assertEqual(self.target.read_bytes(), b"candidate module")
        with MODULE.staged_dll(self.source, self.target):
            self.assertEqual(self.target.read_bytes(), b"candidate module")
        self.assertEqual(self.target.read_bytes(), b"windows glu32")
        self.assertEqual(self.entries(), ["glu32.dll"])

    def test_an_added_module_is_removed_again(self):
        self.kill_during_session()
        self.assertIn(".swv3-fex-added-glu32.dll", self.entries())
        self.assertEqual(MODULE.recover_staged_dll(self.source, self.target), ["removed the added glu32.dll"])
        self.assertEqual(self.entries(), [])

    def test_a_kill_between_link_and_swap_keeps_the_original(self):
        self.target.write_bytes(b"windows glu32")
        real_replace = Path.replace

        def replace(path, other):
            if Path(other) == self.target:
                raise Killed()
            return real_replace(path, other)

        with mock.patch.object(Path, "replace", replace), mock.patch.object(Path, "unlink", lambda *a, **k: None):
            with self.assertRaises(Killed):
                with MODULE.staged_dll(self.source, self.target):
                    pass
        self.assertTrue(self.original.exists())
        self.assertTrue(any(name.startswith(".swv3-stage-") for name in self.entries()))
        MODULE.recover_staged_dll(self.source, self.target)
        self.assertEqual(self.target.read_bytes(), b"windows glu32")
        self.assertEqual(self.entries(), ["glu32.dll"])

    def test_an_unknown_target_is_kept_under_a_new_name(self):
        """After an update the candidate differs; the module in place is set aside, not lost."""
        self.target.write_bytes(b"windows glu32")
        self.kill_during_session()
        self.source.write_bytes(b"newer candidate")
        notes = MODULE.recover_staged_dll(self.source, self.target)
        self.assertEqual(self.target.read_bytes(), b"windows glu32")
        kept = [p for p in self.target.parent.iterdir() if p.name.startswith(".swv3-fex-unknown-glu32.dll-")]
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0].read_bytes(), b"candidate module")
        self.assertIn(kept[0].name, notes[1])

    def test_the_known_original_check_still_runs_after_recovery(self):
        self.target.write_bytes(b"windows glu32")
        self.kill_during_session()
        with self.assertRaisesRegex(RuntimeError, "Unexpected pre-existing"):
            with MODULE.staged_dll(self.source, self.target, original_known="0" * 64):
                pass
        self.assertEqual(self.target.read_bytes(), b"windows glu32")

    def test_unexpected_backup_files_stop_without_changes(self):
        self.target.write_bytes(b"candidate module")
        self.original.mkdir()
        with self.assertRaisesRegex(RuntimeError, "unexpected files"):
            MODULE.recover_staged_dll(self.source, self.target)
        self.assertEqual(self.target.read_bytes(), b"candidate module")
        self.assertTrue(self.original.is_dir())

    def test_a_clean_session_leaves_nothing_behind(self):
        with MODULE.staged_dll(self.source, self.target):
            pass
        self.assertEqual(self.entries(), [])
        self.target.write_bytes(b"windows glu32")
        with MODULE.staged_dll(self.source, self.target):
            pass
        self.assertEqual(self.entries(), ["glu32.dll"])


if __name__ == "__main__":
    unittest.main()
