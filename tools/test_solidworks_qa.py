"""Contract tests for release, evidence, coverage and geometric failure detection."""
import math
from pathlib import Path
import struct
import tempfile
import unittest

from solidworks_qa import engine
from solidworks_qa.reduce import minimize
from solidworks_qa.gear import bitmap
from solidworks_qa.geometry import area, centers, property_checks, verify_pattern, verify_volume, THICKNESS


class OracleTests(unittest.TestCase):
    def test_seeded_properties_and_negative_controls(self):
        self.assertEqual(property_checks(None)["mutations"], 3)
        verify_pattern(list(reversed(centers())))
        with self.assertRaisesRegex(engine.Violation, "Missing or duplicate"):
            verify_pattern([(x + .001, y) for x, y in centers()])
        with self.assertRaises(engine.Violation):
            verify_volume(math.nan, THICKNESS)
        self.assertGreater(area(), 0)
        self.assertLess(area(), math.pi * .06**2)

    def test_bitmap_needs_rendered_inner_region(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "viewport.bmp"
            width = height = 64
            header = (b"BM" + struct.pack("<III", 54 + width * height * 3, 0, 54)
                      + struct.pack("<IiiHHIIIIII", 40, width, height, 1, 24, 0, width * height * 3, 0, 0, 0, 0))
            path.write_bytes(header + bytes(width * height * 3))
            with self.assertRaisesRegex(engine.Violation, "Only 1 colors"):
                bitmap(path)
            colors = bytes((0, 0, 0, 20, 230, 0, 80, 110, 30, 200, 190, 100))
            path.write_bytes(header + colors * (width * height // 4))
            self.assertEqual(bitmap(path)["colors"], 4)


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.policy = {"checks": {"gear": {"required": True, "repeat": {"release": 3},
                                           "max_regression": .20}},
                       "features": {"gear": {"checks": ["gear"]}, "missing": {"checks": []}}}

    def report(self, root, package, sample, status="PASSED"):
        root.mkdir()
        (root / "trace.txt").write_text("raw evidence")
        data = {"schema": engine.SCHEMA, "commit": "commit", "platform": "mac", "profile": "release",
                "clean": True, "policy": engine.sha(engine.POLICY), "created": engine.now(),
                "candidate": {"archives": package, "settings": {"runtime": "reference"}},
                "checks": {"gear": {"status": status, "attempts": [
                    {"status": status, "result": {"rebuild_seconds": sample}} for _ in range(3)]}},
                "evidence": engine.evidence(root)}
        for i, attempt in enumerate(data["checks"]["gear"]["attempts"], 1):
            directory = root / f"gear-{i}"
            directory.mkdir()
            engine.write(directory / "attempt.json", attempt)
        data["evidence"] = engine.evidence(root)
        engine.write(root / "report.json", data)
        return root / "report.json"

    def test_fails_closed_for_evidence_integrity_regression_skips_and_wrong_candidate(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            archives = [root / "v1.dmg", root / "v1.zip"]
            for archive in archives:
                archive.write_bytes(b"candidate")
            hashes = {path.name: engine.sha(path) for path in archives}
            baseline = self.report(root / "baseline", {"old": "digest"}, 10)
            candidate = self.report(root / "pass", hashes, 11)
            slow = self.report(root / "slow", hashes, 14)
            skipped = self.report(root / "skipped", hashes, 14, "NOT TESTED")
            def gate(path, commit="commit"):
                return engine.gate(path, baseline, archives, commit, self.policy)
            self.assertEqual(gate(candidate), [])
            self.assertTrue(any("regressed" in error for error in gate(slow)))
            self.assertTrue(any("required" in error for error in gate(skipped)))
            self.assertTrue(gate(candidate, "different commit"))
            altered = engine.load(candidate)
            altered["checks"]["gear"]["attempts"][0]["result"]["rebuild_seconds"] = 1
            engine.write(candidate, altered)
            self.assertTrue(any("Evidence" in error for error in gate(candidate)))
            (candidate.parent / "trace.txt").write_text("edited")
            self.assertTrue(any("Evidence" in error for error in gate(candidate)))
            archives[0].write_bytes(b"different package")
            self.assertTrue(any("digests differ" in error for error in gate(candidate)))

    def test_differential_rejects_mismatched_results_and_service_packs(self):
        from solidworks_qa.__main__ import compare
        from copy import deepcopy
        snapshot = {"bodies": 1, "instances": 25, "feature_types": ["Boss", "Cut", "CirPattern"],
                    "volume": 8.552243919e-5, "centers": centers()}
        result = {"revision": "33.5.0", "original": snapshot, "changed": snapshot, "reopened": snapshot}
        def document(platform, value):
            return {"platform": platform, "policy": "policy",
                    "candidate": {"template": "part", "settings": {"template_sha256": "part"}},
                    "checks": {"gear": {"status": "PASSED", "attempts": [{"result": value}]}}}
        with tempfile.TemporaryDirectory() as work:
            mac, windows = Path(work) / "mac.json", Path(work) / "windows.json"
            engine.write(mac, document("mac", result))
            engine.write(windows, document("windows", result))
            self.assertEqual(compare(mac, windows)["mode"], "native-windows-differential")
            incorrect = deepcopy(result)
            incorrect["reopened"]["volume"] *= 1.025
            engine.write(windows, document("windows", incorrect))
            with self.assertRaises(engine.Violation):
                compare(mac, windows)
            engine.write(windows, document("windows", {**result, "revision": "33.4.0"}))
            with self.assertRaisesRegex(ValueError, "revisions differ"):
                compare(mac, windows)

    def test_reducer_preserves_only_the_ordered_failure(self):
        def replay(steps):
            return "open" in steps and "rebuild" in steps and steps.index("open") < steps.index("rebuild")
        result, _, complete = minimize(["zoom", "open", "pan", "rebuild", "quit"], replay, 32)
        self.assertEqual(result, ["open", "rebuild"])
        self.assertTrue(complete)
        self.assertEqual(minimize(["open", "zoom", "rebuild"], replay, 1),
                         (["open", "zoom", "rebuild"], 1, False))

    def test_repeat_classification_and_coverage(self):
        self.assertEqual(engine.summarize([{"status": "FAILED", "signature": "a"},
                                           {"status": "PASSED"}]), "FLAKY")
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            scans = [engine.load(self.report(root / "first", {}, 10)),
                     engine.load(self.report(root / "second", {}, 10, "NOT TESTED"))]
            summary = engine.coverage(scans, self.policy)
            self.assertEqual(summary["gear"]["status"], "NOT TESTED")
            self.assertIsNotNone(summary["gear"]["last_pass"])
            self.assertEqual(summary["missing"]["status"], "NOT TESTED")
