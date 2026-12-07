import importlib.util
from pathlib import Path
import tempfile
import unittest

LAUNCHER = Path(__file__).resolve().parents[1] / "launch.py"
SPEC = importlib.util.spec_from_file_location("fex_launcher", LAUNCHER)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class InterruptedProfileTests(unittest.TestCase):
    def test_completed_or_unrelated_paths_do_not_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            drive = Path(tmp)
            (drive / "some-other-backup").mkdir()
            MODULE.require_no_interrupted_profile(drive)

    def test_interrupted_transaction_retains_exact_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            txn = Path(tmp) / "SWV3Profile-test"
            txn.mkdir()
            backup = txn / "current.reg"
            backup.write_bytes(b"synthetic registry backup")
            with self.assertRaises(RuntimeError) as failure:
                MODULE.require_no_interrupted_profile(Path(tmp))
            self.assertIn(str(backup), str(failure.exception))
            self.assertEqual(backup.read_bytes(), b"synthetic registry backup")

    def test_incomplete_transaction_blocks_too(self):
        with tempfile.TemporaryDirectory() as tmp:
            txn = Path(tmp) / "SWV3Profile-empty"
            txn.mkdir()
            with self.assertRaises(RuntimeError) as failure:
                MODULE.require_no_interrupted_profile(Path(tmp))
            self.assertIn(str(txn), str(failure.exception))
            self.assertTrue(txn.is_dir())


if __name__ == "__main__":
    unittest.main()
