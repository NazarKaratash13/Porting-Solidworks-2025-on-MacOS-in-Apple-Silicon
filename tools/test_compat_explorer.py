"""Tests for command selection and evidence classification, with no licensed inputs."""
import json
from pathlib import Path
import tempfile
import unittest

from tools.api_compat import image
from tools.compat_lab import dashboard, explorer, explorer_evidence


class ExplorerTests(unittest.TestCase):
    def test_selects_installed_commands_and_never_uses_an_unknown_command(self):
        names = {"swCommands_Front": 161, "swCommands_Wireframe": 334, "swCommands_Measure": 92,
                 "swCommands_DebugSomething": 980002}
        plan = explorer.plan(names, ["part", "sketch"], 20)
        self.assertIn(("part", "swCommands_Measure", "panel"), plan)
        self.assertNotIn(("sketch", "swCommands_Measure", "panel"), plan)
        self.assertNotIn("swCommands_DebugSomething", [name for _, name, _ in plan])
        with self.assertRaises(ValueError):
            explorer.plan(names, ["part"], 1, "swCommands_DebugSomething")

    def test_hidden_mass_output_cannot_confirm_volume(self):
        row = {"hwnd": 40, "visible": False, "content": "Volume = 10.00 cubic millimeters"}
        self.assertEqual(explorer.compare_volume([row], 1e-8)["status"], "NOT TESTED")
        row["visible"] = True
        self.assertEqual(explorer.compare_volume([row], 1.00001e-8)["status"], "MATCH")
        self.assertEqual(explorer.compare_volume([row], 1.5e-8)["status"], "MISMATCH")

    def test_unobserved_targets_stay_separate(self):
        audit = [{"status": "STUB", "detail": "{}", "dll": "user32.dll", "symbol": x}
                 for x in ("First", "Second", "Third")]
        ledger = explorer_evidence.classify(audit, {"user32.dll!First", "user32.dll!Second"},
                                            explorer.Counter({"user32.dll!First": 2}), explorer.Counter(), {}, {})
        self.assertEqual([x["runtime_status"] for x in ledger],
                         ["OBSERVED_IN_CAD", "TRACED_UNOBSERVED", "NOT_TRACED"])

    def test_cocoa_bounds_are_a_candidate_not_an_identity(self):
        main = {"kind": "window", "parent": 0, "visible": True, "hwnd": 123, "rect": [0, 0, 1600, 1200]}
        child = {"kind": "window", "parent": 0, "visible": True, "hwnd": 124, "rect": [200, 200, 600, 400]}
        cocoa = {"windows": [{"layer": 0, "id": 10, "bounds": [10, 10, 810, 610]},
                             {"layer": 0, "id": 11, "bounds": [110, 110, 310, 210]}]}
        rows = explorer_evidence.projected_windows([main, child], cocoa)
        self.assertEqual(rows[1]["cocoa_ids"], [11])
        self.assertEqual(rows[1]["status"], "MATCHING_BOUNDS")

    def test_legacy_ne_is_not_a_pe_parse_failure(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "legacy.dll"
            header = bytearray(160)
            header[:2] = b"MZ"
            header[60:64] = (96).to_bytes(4, "little")
            header[96:98] = b"NE"
            path.write_bytes(header)
            self.assertTrue(image.is_legacy_ne(path))
            header[96:98] = b"PE"
            path.write_bytes(header)
            self.assertFalse(image.is_legacy_ne(path))

    def test_byte_identical_reports_count_once(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            first, copy = root / "report.json", root / "report-copy.json"
            first.write_text(json.dumps({"cohort": "v0.7.5", "audit": {}, "inventory": {"statistics": {}},
                                         "risks": [], "observation_runs": []}))
            copy.write_bytes(first.read_bytes())
            result = dashboard.aggregate(root / "out", [], [first, copy], [])
            self.assertEqual(result["duplicates_removed"]["api"], 1)
            self.assertEqual(len(result["api"]), 1)


if __name__ == "__main__":
    unittest.main()
