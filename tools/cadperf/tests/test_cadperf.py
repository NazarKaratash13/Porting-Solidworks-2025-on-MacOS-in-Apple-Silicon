import json
from pathlib import Path
import tempfile
import unittest

from PIL import Image

from cadperf.ab import compare
from cadperf.analysis import cpu_counter_summary, leaf_samples, map_addresses
from cadperf.metal import analyze_metal
from cadperf.rx import read_rx_report
from cadperf.spec import GPU_WEIGHTS, compare_results


class CadPerfTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_rx_report_rejects_zero_core_metrics(self):
        path = self.root / "SWPTResults1.txt"
        report = "\r\nSolidWorks Performance Test\r\n"
        for label in ("Graphics", "Processor", "I/O", "Overall"):
            report += f"\r\n**** SolidWorks Performance Test Results - {label} ****\r\n0.0\r\n"
        report += "\r\n**** RealView Performance ****\r\n-\r\n"
        path.write_bytes(report.encode("utf-16-le"))
        result = read_rx_report(path)
        self.assertEqual(result["status"], "invalid")
        self.assertIsNone(result["scores_seconds"])
        self.assertEqual(result["zero_core_metrics"], ["graphics", "processor", "io", "overall"])
        self.assertIsNone(result["reported_seconds"]["realview"])

    def test_rx_report_returns_positive_scores_and_flags_missing_metrics(self):
        path = self.root / "SWPTResults2.txt"
        report = "SolidWorks Performance Test\n\n"
        for label, seconds in (("Graphics", "16,7"), ("Processor", "21.2"), ("I/O", "17.7")):
            report += f"**** SolidWorks Performance Test Results - {label} ****\n{seconds}\n"
        path.write_text(report, encoding="utf-8")
        result = read_rx_report(path)
        self.assertEqual(result["missing_core_metrics"], ["overall"])
        self.assertIsNone(result["scores_seconds"])
        path.write_text(report + "**** SolidWorks Performance Test Results - Overall ****\n55.7\n",
                        encoding="utf-8")
        result = read_rx_report(path)
        self.assertEqual(result["status"], "reported")
        self.assertEqual(result["scores_seconds"]["graphics"], 16.7)
        self.assertEqual(result["scores_seconds"]["overall"], 55.7)

    def test_cpu_counter_summary_ignores_instruments_placeholder(self):
        path = self.root / "counters.txt"
        path.write_text(
            "212096:1  ├─ Cycles       339,018,277                     n/a\n"
            "212096:1  └─ Useful               n/a  -922,337,203,685.4776%\n"
        )
        result = cpu_counter_summary(path)
        self.assertEqual(result["metrics"]["Cycles"]["total"], 339018277)
        self.assertEqual(result["unavailable"], ["Useful"])

    def test_jit_overlap_retains_ambiguity_and_ignores_parent_sample_weight(self):
        sample = self.root / "sample.txt"
        sample.write_text(
            "Call graph:\n"
            "    + 3 parent  [0x100]\n"
            "    + ! 2 active  [0x114]\n"
            "    + ! 1 active  [0x120]\n"
            "Total number in stack\n"
        )
        self.assertEqual(sum(leaf_samples(sample).values()), 3)
        fex = self.root / "fex.map"
        fex.write_text("0x110 10 game.dll+0x200 (0x110)\n"
                       "0x110 10 game.dll\n"
                       "0x120 10 game.dll+0x204 (0x120)\n"
                       "0x120 10 game.dll+0x208 (0x120)\n")
        report = map_addresses(fex, [0x114, 0x120])
        self.assertEqual(report[0x114]["guest_rva"], "0x200")
        self.assertEqual(report[0x120]["mapping"], "ambiguous")

    def test_metal_uses_pid_and_merges_overlapping_channels(self):
        activity = self.root / "gpu.tsv"
        activity.write_text(
            "Fragment\t00:00.001.000\t2 ms\tActive\t3 ms\tFrame 3\tPass (wine (42)) 0xab\n"
            "Vertex\t00:00.002.000\t3 ms\tActive\t2 ms\tFrame 3\tPass (wine (42)) 0xac\n"
            "Fragment\t00:00.020.000\t90 ms\tActive\t3 ms\tFrame 3\tPass (wine (99)) 0xad\n"
        )
        submissions = self.root / "submissions.tsv"
        submissions.write_text("00:00.000.000\t3\t10\tBuffer\tthread\twine (42)\n")
        report = analyze_metal(activity, submissions, 42)
        self.assertEqual(report["command_buffers"], 1)
        self.assertEqual(report["gpu_active_ms_merged"], 4)
        self.assertEqual(report["unattributed_or_other_process_rows"], 1)

    def test_spec_with_different_coverage_suppresses_delta(self):
        def write(name, models, seconds):
            path = self.root / name
            cases = [f'<TestCase TestType="{kind}"><Name>{model}</Name>'
                     f'<Weighting>1</Weighting><Time>{seconds}</Time></TestCase>'
                     for kind in GPU_WEIGHTS for model in models]
            path.write_text("<Results>" + "".join(cases) + "</Results>")
            return path

        reference = write("reference.xml", ["A", "B"], 1)
        partial = write("partial.xml", ["A"], 2)
        clean = write("clean.xml", ["A", "B"], 4)
        report = compare_results(partial, reference, clean)
        self.assertEqual(report["current"]["gpu_composite"], .5)
        self.assertFalse(report["equal_gpu_cases"])
        self.assertIsNone(report["gpu_composite_change_percent"])

    def test_gate_requires_repeatable_gain_and_detects_one_changed_frame(self):
        plan = {"pairs": 3, "policy": {"primary_metric": "time_ms", "minimum_primary_gain_percent": 5,
                                      "metrics": {"time_ms": {"direction": "lower", "max_regression_percent": 3}},
                                      "pixel_tolerance": 0, "max_bad_pixel_fraction": 0}}
        plan_path = self.root / "plan.json"
        plan_path.write_text(json.dumps(plan))
        conditions = {"workload": "scene", "fixture_sha256": "a" * 64, "viewport_px": [2, 2],
                      "graphics": "maximum", "effects": ["RealView"], "geometry": "full",
                      "motion": "fixed", "scale": 100, "repeats": 1, "runtime_sha256": "b" * 64,
                      "instrumentation": "none"}
        output = self.root / "output"
        self.assertEqual(compare(plan_path, output)["status"], "incomplete")
        for i in range(1, 4):
            for variant, seconds, build in (("A", 100, "a"), ("B", 80, "b")):
                run = output / f"{i:02}-{variant}"
                run.mkdir(parents=True)
                self.save_frame(run / "image.png", "white")
                report = {"version": "0.6.3", "build_sha256": build * 64, "conditions": conditions,
                          "checks": dict.fromkeys(("normal_exit", "graphics_effects", "geometry", "window_workflow"), True),
                          "metrics": {"time_ms": seconds}, "frames": {"scene": "image.png"}}
                (run / "result.json").write_text(json.dumps(report))
        self.assertEqual(compare(plan_path, output)["status"], "accepted")
        self.save_frame(output / "02-B/image.png", "black")
        report = compare(plan_path, output)
        self.assertEqual(report["status"], "regression_or_invalid")
        self.assertEqual(report["worst_bad_pixel_fraction"], 1)

    def save_frame(self, path, color):
        with Image.new("RGB", (2, 2), color) as frame:
            frame.save(path)
