"""Boundary and controlled-defect tests for the Compatibility Laboratory."""
from importlib.util import find_spec
import json
from pathlib import Path
import tempfile
import unittest

from tools.compat_lab import controls, dashboard, visual
from tools.compat_lab.capture import sha


@unittest.skipUnless(find_spec("PIL"), "Pillow is required for compositor controls")
class InspectorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.reference = self.capture("reference")

    def capture(self, name, damages=(False, False), *, kind="live", clipped=False, blocked=False, empty=False,
                hidden=False, stable=True):
        from PIL import Image, ImageDraw

        folder = self.root / name
        folder.mkdir()
        frames = []
        for number, missing in enumerate(damages):
            image = Image.new("RGB", (240, 160), (245, 245, 245))
            draw = ImageDraw.Draw(image)
            draw.rectangle((0, 0, 240, 21), fill="#273c59")
            draw.rectangle((110, 30, 240, 159), fill="#7fa1bc")
            if not missing:
                draw.line((28, 63, 42, 75, 58, 52), fill="#0c832b", width=5)
            path = folder / f"{number}.png"
            image.save(path)
            rect = [20, 45, 70, 87]
            frames.append({
                "file": path.name, "sha256": sha(path), "frame_rect": [0, 0, 240, 160],
                "window": {"bounds": [2, 10, 122, 90], "id": 1 if name == "reference" else 2}, "dpi": 192,
                "stable": stable, "controls": {"command": {
                    "logic": "logically-hidden" if hidden else "expected-visible", "hwnd": 374,
                    "enabled": True, "hit": not blocked, "rect": [20, 45, 20, 87] if empty else rect,
                    "clip": [20, 45, 34, 87] if clipped else rect}}})
        path = folder / "capture.json"
        path.write_text(json.dumps({"schema": 1, "application": "lab-control", "revision": "1", "locale": "en",
                                    "scenario": "example", "origin": "wine-macos", "kind": kind,
                                    "functional_status": "PASSED", "frames": frames}), encoding="utf-8")
        return path

    def state(self, capture, status):
        result = visual.inspect(self.reference, capture, self.root / "result")
        self.assertEqual(result["targets"]["command"]["state"], status)
        return result

    def test_compositor_positive(self):
        self.assertEqual(self.state(self.capture("candidate"), "VISUAL_MATCH")["status"], "PASSED")

    def test_retina_required_on_both_mac_samples(self):
        for i, patch in enumerate(({"dpi": 96}, {"frame_rect": [0, 0, 120, 80]},
                                   {"window": {"bounds": [2, 10, 242, 170]}},
                                   {"window": {"bounds": [2, 10, 122, 170]}})):
            path = self.capture(f"candidate-{i}")
            data = json.loads(path.read_text())
            data["frames"][1].update(patch)
            path.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, "Retina"):
                visual.inspect(self.reference, path, self.root / f"result-{i}")

    def test_native_windows_reference_has_no_mac_scale(self):
        data = json.loads(self.reference.read_text())
        data["origin"] = "native-windows"
        for frame in data["frames"]:
            frame["window"]["bounds"] = [0, 0, 240, 160]
        self.reference.write_text(json.dumps(data))
        self.assertEqual(self.state(self.capture("candidate"), "VISUAL_MATCH")["status"], "PASSED")

    def test_deterministic_missing_glyph_leaves_live_window(self):
        candidate = self.capture("candidate", (True, True), kind="negative-control")
        report = self.state(candidate, "MISSING_RENDER")
        self.assertEqual(report["status"], "FAILED")
        self.assertEqual(report["kind"], "negative-control")

    def test_selftest_mutates_copies_and_preserves_input(self):
        candidate = self.capture("candidate")
        original = sha(candidate.parent / "0.png")
        self.assertTrue(controls.omission(self.reference, candidate, "command", self.root / "control"))
        self.assertEqual(sha(candidate.parent / "0.png"), original)

    def test_single_missing_sample_remains_inconclusive(self):
        self.state(self.capture("candidate", (True, False)), "INCONCLUSIVE")

    def test_clipped_target_cannot_prove_missing_pixels(self):
        self.state(self.capture("candidate", (True, True), clipped=True), "INCONCLUSIVE")

    def test_overlapping_window_cannot_prove_missing_pixels(self):
        self.state(self.capture("candidate", (True, True), blocked=True), "INCONCLUSIVE")

    def test_zero_area_has_separate_layout_status(self):
        self.state(self.capture("candidate", empty=True), "LAYOUT_EMPTY")

    def test_logical_hidden_has_separate_status(self):
        self.state(self.capture("candidate", hidden=True), "LOGICALLY_HIDDEN")

    def test_unstable_win32_state_cannot_prove_missing_pixels(self):
        self.state(self.capture("candidate", (True, True), stable=False), "INCONCLUSIVE")

    def test_same_observation_cannot_verify_itself(self):
        with self.assertRaisesRegex(ValueError, "separate observations"):
            visual.inspect(self.reference, self.reference, self.root / "result")

    def test_frame_tampering_is_rejected(self):
        path = self.capture("candidate")
        (path.parent / "1.png").write_bytes(b"replaced")
        with self.assertRaisesRegex(ValueError, "fingerprint"):
            visual.inspect(self.reference, path, self.root / "result")


class SummaryTests(unittest.TestCase):
    def test_report_does_not_promote_input_cohorts_or_synthetic_findings(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            old, control = folder / "api.json", folder / "ui.json"
            old.write_text(json.dumps({"cohort": "v0.7.2", "audit": {}, "inventory": {"statistics": {}},
                                       "risks": [], "observation_runs": []}))
            control.write_text(json.dumps({"schema": 1, "application": "fixture", "scenario": "<localized>",
                                           "revision": "1", "kind": "negative-control", "reference_origin": "wine-macos",
                                           "status": "FAILED", "targets": {"button": {"state": "MISSING_RENDER"}}}))
            report = dashboard.aggregate(folder / "out", [], [old], [control])
            self.assertEqual(report["qa"], [])
            self.assertEqual(report["api"][0]["cohort"], "v0.7.2")
            self.assertEqual(report["ui"][0]["kind"], "negative-control")
            self.assertIn("&lt;localized&gt;", (folder / "out/dashboard.html").read_text())


if __name__ == "__main__":
    unittest.main()
