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

    def test_release_policy_exposes_unimplemented_installer_and_packaged_preview(self):
        policy = engine.load(engine.POLICY)
        for check in ("installer-e2e", "preview-packaged"):
            self.assertTrue(policy["checks"][check]["required"])
            self.assertIn(check, engine.suite("release", [], policy))
        for feature in ("installation.solidworks-2026", "installation.independent-updates", "ui.preview-packaged"):
            self.assertTrue(policy["features"][feature]["release_required"])
            self.assertEqual(engine.coverage([], policy)[feature]["status"], "NOT TESTED")
        with tempfile.TemporaryDirectory() as work:
            report = engine.run("release", "mac", Path(work) / "run", {}, policy,
                                ["installer-e2e", "preview-packaged"], {})
            self.assertEqual(report["checks"]["installer-e2e"]["status"], "NOT TESTED")
            self.assertEqual(report["checks"]["preview-packaged"]["status"], "NOT TESTED")
            coverage = engine.coverage([report], policy)
            for feature in ("installation.solidworks-2026", "installation.independent-updates", "ui.preview-packaged"):
                self.assertEqual(coverage[feature]["status"], "NOT TESTED")

    def test_gate_requires_each_mandatory_feature_stage(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            archives = [root / "v1.dmg", root / "v1.zip"]
            for archive in archives:
                archive.write_bytes(b"candidate")
            hashes = {path.name: engine.sha(path) for path in archives}
            baseline = self.report(root / "baseline", {"old": "digest"}, 10)
            candidate = self.report(root / "candidate", hashes, 11)
            policy = {"checks": {**self.policy["checks"], "installer-e2e": {"required": True}},
                      "features": {"installation.test": {"checks": ["installer-e2e"], "release_required": True,
                          "stages": {"installer-e2e": ["install", "launch", "update"]}}}}
            report = engine.load(candidate)
            attempt = {"status": "PASSED", "steps": {"install": "PASSED", "launch": "PASSED"}}
            report["checks"]["installer-e2e"] = {"status": "PASSED", "attempts": [attempt]}
            directory = candidate.parent / "installer-e2e-1"
            directory.mkdir()
            engine.write(directory / "attempt.json", attempt)
            report["evidence"] = engine.evidence(candidate.parent)
            engine.write(candidate, report)
            failures = engine.gate(candidate, baseline, archives, "commit", policy)
            self.assertTrue(any("installation.test" in failure for failure in failures), failures)
            attempt["steps"]["update"] = "PASSED"
            engine.write(directory / "attempt.json", attempt)
            report["evidence"] = engine.evidence(candidate.parent)
            engine.write(candidate, report)
            self.assertEqual(engine.gate(candidate, baseline, archives, "commit", policy), [])

    def test_feature_stages_cannot_turn_a_failed_attempt_into_a_pass(self):
        policy = {"features": {"installation.test": {"checks": ["installer-e2e"],
                    "stages": {"installer-e2e": ["install"]}}}}
        report = {"created": engine.now(), "commit": "commit", "platform": "mac",
                  "checks": {"installer-e2e": {"status": "FAILED", "attempts": [
                      {"status": "FAILED", "steps": {"install": "PASSED"}}]}}}
        self.assertEqual(engine.coverage([report], policy)["installation.test"]["status"], "PARTIAL")
        report["checks"]["installer-e2e"]["attempts"][0]["steps"]["install"] = "FAILED"
        self.assertEqual(engine.coverage([report], policy)["installation.test"]["status"], "FAILED")
        report["checks"]["installer-e2e"]["attempts"][0]["steps"]["install"] = "NOT TESTED"
        self.assertEqual(engine.coverage([report], policy)["installation.test"]["status"], "NOT TESTED")
        report["checks"]["installer-e2e"]["attempts"][0]["steps"]["install"] = "FLAKY"
        self.assertEqual(engine.coverage([report], policy)["installation.test"]["status"], "FLAKY")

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
        changed = {**snapshot, "volume": snapshot["volume"] * 1.25}
        result = {"revision": "33.5.0", "original": snapshot, "changed": changed, "reopened": changed}
        def document(path, platform, value):
            path.parent.mkdir(exist_ok=True)
            attempt = {"status": "PASSED", "result": value}
            attempt_folder = path.parent / "gear-1"
            attempt_folder.mkdir(exist_ok=True)
            engine.write(attempt_folder / "attempt.json", attempt)
            report = {"schema": engine.SCHEMA, "platform": platform, "policy": "policy",
                      "candidate": {"template": "part", "settings": {"template_sha256": "part"}},
                      "checks": {"gear": {"status": "PASSED", "attempts": [attempt]}}}
            report["evidence"] = engine.evidence(path.parent)
            engine.write(path, report)
        with tempfile.TemporaryDirectory() as work:
            mac = Path(work) / "mac/report.json"
            windows = Path(work) / "windows/report.json"
            document(mac, "mac", result)
            document(windows, "windows", result)
            self.assertEqual(compare(mac, windows)["mode"], "native-windows-differential")
            incorrect = deepcopy(result)
            incorrect["reopened"]["volume"] *= 1.025
            document(windows, "windows", incorrect)
            with self.assertRaises(engine.Violation):
                compare(mac, windows)
            document(windows, "windows", {**result, "revision": "33.4.0"})
            with self.assertRaisesRegex(ValueError, "revisions differ"):
                compare(mac, windows)
            incomplete = deepcopy(result)
            incomplete["original"]["centers"] = []
            document(mac, "mac", incomplete)
            document(windows, "windows", incomplete)
            with self.assertRaises(engine.Violation):
                compare(mac, windows)
            wrong_volume = deepcopy(result)
            wrong_volume["changed"]["volume"] *= 1.025
            document(mac, "mac", wrong_volume)
            document(windows, "windows", wrong_volume)
            with self.assertRaises(engine.Violation):
                compare(mac, windows)
            document(mac, "mac", result)
            modified = engine.load(mac)
            modified["checks"]["gear"]["attempts"][0]["result"]["revision"] = "tampered"
            engine.write(mac, modified)
            with self.assertRaisesRegex(ValueError, "evidence"):
                compare(mac, windows)

    def test_report_integrity_rejects_altered_status_and_missing_attempt(self):
        from solidworks_qa import remediation
        with tempfile.TemporaryDirectory() as work:
            report_path = self.report(Path(work) / "run", {}, 10)
            self.assertEqual(remediation.intact(report_path)["checks"]["gear"]["status"], "PASSED")
            data = engine.load(report_path)
            data["checks"]["gear"]["status"] = "FAILED"
            engine.write(report_path, data)
            with self.assertRaisesRegex(ValueError, "evidence"):
                remediation.intact(report_path)
            data["checks"]["gear"]["status"] = "PASSED"
            data["checks"]["gear"]["attempts"].clear()
            engine.write(report_path, data)
            with self.assertRaisesRegex(ValueError, "evidence"):
                remediation.intact(report_path)

    def test_bisect_treats_incomplete_or_dirty_evidence_as_inconclusive(self):
        from solidworks_qa.__main__ import bisect_verdict
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as work:
            report_path = self.report(Path(work) / "run", {}, 10)
            with patch("solidworks_qa.__main__.engine.git", return_value="commit"):
                self.assertEqual(bisect_verdict(report_path, "gear", "target", Path(work)), 0)
                report = engine.load(report_path)
                report["clean"] = False
                engine.write(report_path, report)
                self.assertEqual(bisect_verdict(report_path, "gear", "target", Path(work)), 125)
                report["clean"] = True
                del report["commit"]
                engine.write(report_path, report)
                self.assertEqual(bisect_verdict(report_path, "gear", "target", Path(work)), 125)

    def test_reducer_preserves_only_the_ordered_failure(self):
        def replay(steps):
            return "open" in steps and "rebuild" in steps and steps.index("open") < steps.index("rebuild")
        result, _, complete = minimize(["zoom", "open", "pan", "rebuild", "quit"], replay, 32)
        self.assertEqual(result, ["open", "rebuild"])
        self.assertTrue(complete)
        self.assertEqual(minimize(["open", "zoom", "rebuild"], replay, 1),
                         (["open", "zoom", "rebuild"], 1, False))

    def test_coverage_counts_identical_reports_once(self):
        from copy import deepcopy
        with tempfile.TemporaryDirectory() as work:
            report = engine.load(self.report(Path(work) / "run", {}, 10))
            copied = deepcopy(report)
            result = engine.coverage([report, copied], self.policy)
            self.assertEqual(len(result["gear"]["history"]), 1)
            self.assertEqual(result["gear"]["status"], "PASSED")
            copied["created"] = "9999-01-01T00:00:00Z"
            result = engine.coverage([report, copied], self.policy)
            self.assertEqual(len(result["gear"]["history"]), 2)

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
