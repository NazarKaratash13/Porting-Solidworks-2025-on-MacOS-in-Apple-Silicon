"""Run paired benchmark commands locally and check their recorded measurements."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import statistics
import signal
import subprocess

from PIL import Image, ImageChops

CONDITIONS = {"workload", "fixture_sha256", "viewport_px", "graphics", "effects",
              "geometry", "motion", "scale", "repeats", "runtime_sha256", "instrumentation"}
CHECKS = {"normal_exit", "graphics_effects", "geometry", "window_workflow"}
SHA256 = set("0123456789abcdef")


def read_json(path: Path) -> dict:
    with path.open("rb") as file:
        data = file.read(1_000_001)
    if len(data) > 1_000_000:
        raise ValueError(f"Manifest is larger than 1 MB: {path}")
    result = json.loads(data)
    if not isinstance(result, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return result


def digest(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def valid_sha256(value: object) -> bool:
    return isinstance(value, str) and len(value) == 64 and set(value) <= SHA256


def frame_delta(control: Path, candidate: Path, tolerance: int) -> dict:
    with Image.open(control) as a, Image.open(candidate) as b:
        if a.size != b.size:
            return {"shape_equal": False, "control": a.size, "candidate": b.size}
        if a.width * a.height > 32_000_000:
            raise ValueError("Frame exceeds the 32-megapixel comparison limit.")
        diff = ImageChops.difference(a.convert("RGB"), b.convert("RGB"))
        hist = diff.histogram()
        pixels = a.width * a.height
        r, g, blue = diff.split()
        largest = ImageChops.lighter(ImageChops.lighter(r, g), blue).histogram()
        return {"shape_equal": True, "size": a.size,
                "mean_abs_error": sum(i % 256 * n for i, n in enumerate(hist)) / (3 * pixels),
                "pixel_fraction_over_tolerance": sum(largest[tolerance + 1:]) / pixels}


def load_run(path: Path) -> dict:
    run = read_json(path)
    conditions = run["conditions"]
    if not CONDITIONS <= conditions.keys():
        raise ValueError(f"Missing conditions in {path}: {sorted(CONDITIONS - conditions.keys())}")
    if not all(valid_sha256(conditions[key]) for key in ("fixture_sha256", "runtime_sha256")):
        raise ValueError(f"Missing fixture or runtime fingerprint in {path}")
    if not valid_sha256(run.get("build_sha256")) or not all(conditions[key] for key in CONDITIONS):
        raise ValueError(f"Missing build fingerprint or empty conditions in {path}")
    if not isinstance(conditions["viewport_px"], list) or len(conditions["viewport_px"]) != 2 or not all(
        type(dimension) is int and dimension > 0 for dimension in conditions["viewport_px"]
    ):
        raise ValueError(f"Invalid viewport dimensions in {path}")
    return run


def compare(plan_path: Path, outputs: Path) -> dict:
    plan = read_json(plan_path)
    policy = plan["policy"]
    primary = policy["primary_metric"]
    metrics = policy["metrics"]
    pairs = plan["pairs"]
    tolerance, frame_limit = policy["pixel_tolerance"], policy["max_bad_pixel_fraction"]
    if not (3 <= pairs <= 20 and primary in metrics and type(tolerance) is int and 0 <= tolerance <= 255
            and 0 <= frame_limit <= 1 and 0 < policy["minimum_primary_gain_percent"] < 100):
        raise ValueError("Invalid A/B comparison policy.")
    for name, rules in metrics.items():
        limit = rules["max_regression_percent"]
        if rules["direction"] not in ("lower", "higher") or not 0 <= limit < 100:
            raise ValueError(f"Invalid regression policy for {name}.")
    violations, delta = [], {metric: [] for metric in metrics}
    max_frame_error = 0.0
    shared_conditions = None
    builds = {}
    completed = 0
    for i in range(1, pairs + 1):
        a_path, b_path = (outputs / f"{i:02d}-{variant}" / "result.json" for variant in ("A", "B"))
        if not (a_path.is_file() and b_path.is_file()):
            continue
        completed += 1
        a, b = load_run(a_path), load_run(b_path)
        if shared_conditions is None:
            shared_conditions = a["conditions"]
        if not a["conditions"] == b["conditions"] == shared_conditions:
            violations.append(f"Pair {i}: unequal workload conditions.")
        if shared_conditions.get("instrumentation") != "none":
            violations.append(f"Pair {i}: diagnostic instrumentation in throughput measurements.")
        for variant, run in (("A", a), ("B", b)):
            expected = builds.setdefault(variant, (run["build_sha256"], run.get("variant_settings", {})))
            if expected != (run["build_sha256"], run.get("variant_settings", {})):
                violations.append(f"Pair {i}: {variant} changed across repeats.")
            failed = [check for check in sorted(CHECKS) if run.get("checks", {}).get(check) is not True]
            if failed:
                violations.append(f"Pair {i}: {variant} missing successful checks {failed}.")
        if a.get("version") != "0.6.3":
            violations.append(f"Pair {i}: control is not v0.6.3.")
        if builds["A"] == builds["B"] and not plan.get("aa_validation"):
            violations.append(f"Pair {i}: A and B have identical build and variant settings.")
        if not a.get("frames") or set(a["frames"]) != set(b.get("frames", {})):
            violations.append(f"Pair {i}: absent or unequal reference frame coverage.")
        else:
            for name in sorted(a["frames"]):
                try:
                    checks = frame_delta(a_path.parent / a["frames"][name], b_path.parent / b["frames"][name], tolerance)
                except OSError as error:
                    violations.append(f"Pair {i}, frame {name}: {error}")
                    continue
                if checks["shape_equal"]:
                    max_frame_error = max(max_frame_error, checks["pixel_fraction_over_tolerance"])
                if not checks["shape_equal"] or checks["pixel_fraction_over_tolerance"] > frame_limit:
                    violations.append(f"Pair {i}, frame {name}: visual mismatch {checks}.")
        for metric, rules in metrics.items():
            aa, bb = (obj.get("metrics", {}).get(metric) for obj in (a, b))
            if not all(type(v) in (int, float) and math.isfinite(v) and v > 0 for v in (aa, bb)):
                violations.append(f"Pair {i}: missing or invalid metric {metric}.")
                continue
            ratio = bb / aa if rules["direction"] == "higher" else aa / bb
            delta[metric].append(100 * (ratio - 1))
    outcome = {}
    for metric, values in delta.items():
        if not values:
            continue
        middle = statistics.median(values)
        outcome[metric] = {"median_gain_percent": middle,
                           "worst_pair_gain_percent": min(values), "pair_gains_percent": values}
        if middle < -metrics[metric]["max_regression_percent"]:
            violations.append(f"{metric}: median exceeds the allowed regression.")
    gains = delta[primary]
    enough_wins = sum(x >= policy["minimum_primary_gain_percent"] for x in gains) >= math.ceil(.8 * pairs)
    if violations:
        status = "regression_or_invalid"
    elif completed < pairs:
        status = "incomplete"
    elif enough_wins and not plan.get("aa_validation"):
        status = "accepted"
    else:
        status = "no_reproducible_gain"
    return {"status": status, "complete_pairs": completed, "required_pairs": pairs,
            "metrics": outcome, "failures": violations[:25], "failure_count": len(violations),
            "worst_bad_pixel_fraction": max_frame_error, "conditions": shared_conditions}


def execute(plan_path: Path, outputs: Path) -> dict:
    """Replay local benchmark adapters in alternating pair order."""
    plan = read_json(plan_path)
    if not 3 <= plan["pairs"] <= 20 or not 1 <= plan["timeout_seconds"] <= 3600:
        raise ValueError("Invalid run count or timeout.")
    adapter = plan["adapter"]
    commands = {variant: [*adapter, *plan["variants"][variant]] for variant in ("A", "B")}
    if not all(commands.values()):
        raise ValueError("Missing benchmark adapter command.")
    outputs.mkdir(mode=0o700, parents=True, exist_ok=False)
    (outputs / "plan.json").write_bytes(plan_path.read_bytes())
    for i in range(1, plan["pairs"] + 1):
        for variant in ("AB" if i % 2 else "BA"):
            destination = outputs / f"{i:02d}-{variant}"
            destination.mkdir()
            with (destination / "adapter.log").open("wb") as file:
                argv = [*commands[variant], "--cadperf-output", str(destination.resolve())]
                with subprocess.Popen(argv, cwd=plan_path.parent, stdout=file, stderr=subprocess.STDOUT,
                                      start_new_session=True) as process:
                    try:
                        code = process.wait(timeout=plan["timeout_seconds"])
                    except (subprocess.TimeoutExpired, KeyboardInterrupt):
                        if process.poll() is None:
                            os.killpg(process.pid, signal.SIGINT)
                            try:
                                process.wait(timeout=30)
                            except subprocess.TimeoutExpired:
                                os.killpg(process.pid, signal.SIGKILL)
                                process.wait()
                        raise
                    if code:
                        raise subprocess.CalledProcessError(code, argv)
            load_run(destination / "result.json")
    return compare(outputs / "plan.json", outputs)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("run", "compare"))
    parser.add_argument("plan", type=Path)
    parser.add_argument("outputs", type=Path)
    args = parser.parse_args()
    action = execute if args.action == "run" else compare
    report = action(args.plan.resolve(), args.outputs.resolve())
    print(json.dumps(report, indent=2))
    if report["status"] in ("regression_or_invalid", "incomplete"):
        raise SystemExit(2)
