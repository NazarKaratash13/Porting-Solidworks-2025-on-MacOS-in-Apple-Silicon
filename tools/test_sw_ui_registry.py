"""Regression tests for the laboratory Win32 component identity."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().with_name("solidworks-bench")))
from ui_registry import collect, normalized_title


class RegistryTests(unittest.TestCase):
    def test_recreated_windows_with_different_handles_and_scale(self):
        registry = {}
        for state, parent, scale, name in (
            ("first", 200, 1, "Plate.SLDPRT"),
            ("restart", 790, 2, "Copy.SLDPRT *"),
        ):
            nodes = [
                {"hwnd": parent, "class": f"Afx:{parent}:8", "title": name},
                {"hwnd": parent + 1, "parent": parent, "class": "Button",
                 "control_id": 11, "title": f"Open {name}",
                 "frame_relative_bounds": [0, 0, 20 * scale, 20 * scale]},
                {"hwnd": parent + 2, "parent": parent, "class": "Button",
                 "control_id": 12, "title": f"Open {name}",
                 "frame_relative_bounds": [0, 30 * scale, 20 * scale, 50 * scale]},
            ]
            collect(registry, state, "win32", nodes[::1 if scale == 1 else -1], "hwnd")
        self.assertEqual(len(registry), 3)
        for component in registry.values():
            self.assertEqual([entry["state"] for entry in component["observations"]], ["first", "restart"])

    def test_distinct_text_and_cycles(self):
        self.assertEqual(normalized_title(" New   Part… "), "new part…")
        self.assertNotEqual(normalized_title("part.sldprt.bak"), "<document>")
        with self.assertRaisesRegex(ValueError, "unreachable"):
            collect({}, "invalid", "win32", [{"hwnd": 1, "parent": 1}], "hwnd")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            collect({}, "invalid", "win32", [{"hwnd": 1}, {"hwnd": 1}], "hwnd")


if __name__ == "__main__":
    unittest.main()
