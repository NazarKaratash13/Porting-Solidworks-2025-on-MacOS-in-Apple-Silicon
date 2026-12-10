"""Normalize output from the existing MyCNC harness or SPECapc into a CADPerf A/B run."""

import argparse
import json
from pathlib import Path
import shutil
import statistics
import subprocess

from .ab import digest, read_json
from .spec import compare_results, read_results


def mycnc_metrics(source: Path, expected: dict) -> tuple[dict, dict, dict]:
    result = read_json(source / "result.json")
    quality = read_json(source / "quality-result.json")
    motions = result.get("viewport_measurement", [])
    if not motions or any(row["exit"] != 0 for row in motions):
        raise ValueError("MyCNC did not complete all viewport motions.")
    fps = [row["fps"] for row in motions]
    frame_p95 = [row["frame_time_ms"]["p95"] for row in motions]
    checks = {
        "normal_exit": result.get("cad_exit") == 0 and type(result.get("server_natural_exit")) is int and result["server_natural_exit"] == 0
        and result.get("binary_verified_after") is True,
        "geometry": result.get("assembly_components") == expected["components"]
        and quality.get("full_detail") is True and quality.get("tessellation") == expected["tessellation"],
    }
    metrics = {"viewport_fps": statistics.median(fps), "frame_p95_ms": statistics.median(frame_p95),
               "model_open_ms": result["assembly_open_ms"]}
    return metrics, checks, {"viewport": source / expected["frame"]}


def spec_metrics(source: Path, reference: Path, expected: dict, recipe_dir: Path) -> tuple[dict, dict, dict]:
    results_path = source / "results.xml"
    score = compare_results(results_path, reference, None)["current"]
    cases, _ = read_results(results_path)
    log = (source / "SWBenchLog.txt").read_text(errors="replace")
    matches = score["matched_gpu_cases"]
    comparable_cases, _ = read_results(recipe_dir / expected["control_coverage_xml"])
    same_cases = set(cases) == set(comparable_cases)
    completed = matches == expected["matched_gpu_cases"] and same_cases
    if not completed or score["gpu_composite"] is None:
        raise ValueError("SPECapc result lacks the locked control coverage or a complete graphics composite.")
    metrics = {"gpu_composite": score["gpu_composite"]}
    for kind, row in score["by_test"].items():
        metrics[kind] = row["score"]
    frames = {name: source / rel for name, rel in expected["frames"].items()}
    checks = {"normal_exit": "Ending Test" in log and "Successfully Exited SolidWorks" in log}
    return metrics, checks, frames


def normalize(recipe_path: Path, destination: Path) -> None:
    recipe = read_json(recipe_path)
    if "command" in recipe:
        command = [arg.replace("{output}", str(destination)) for arg in recipe["command"]]
        subprocess.run(command, cwd=recipe_path.parent, check=True)
    source = (recipe_path.parent / recipe["artifacts"].replace("{output}", str(destination))).resolve()
    expected = recipe["expected"]
    if recipe["workload"] == "mycnc":
        metrics, checks, frames = mycnc_metrics(source, expected)
    elif recipe["workload"] == "specapc":
        metrics, checks, frames = spec_metrics(source, recipe_path.parent / recipe["reference"], expected, recipe_path.parent)
    else:
        raise ValueError("Unrecognized CADPerf workload.")
    # The companion probe supplies actual settings (including physical pixels) and window checks.
    # An XML placeholder such as [0,0] does not establish either.
    witness = read_json(source / "correctness.json")
    if not {"viewport_px", "effects", "geometry", "graphics", "scale"} <= witness["observed"].keys():
        raise ValueError("Correctness probe did not measure the required conditions.")
    conditions = recipe["conditions"]
    conditions = {**conditions, "workload": recipe["workload"],
                  "fixture_sha256": digest(recipe_path.parent / recipe["fixture"])}
    matches = {key: observed == conditions.get(key) for key, observed in witness["observed"].items()}
    checks.update(window_workflow=witness.get("window_workflow") is True,
                  graphics_effects=all(matches.get(key) is True for key in ("graphics", "effects", "viewport_px", "scale")))
    checks["geometry"] = checks.get("geometry", True) and matches.get("geometry") is True
    destination.mkdir(parents=True, exist_ok=True)
    copies = {}
    for i, (name, image) in enumerate(sorted(frames.items())):
        dest = destination / f"frame-{i:03d}{image.suffix.lower()}"
        if image.resolve() != dest.resolve():
            shutil.copyfile(image, dest)
        copies[name] = dest.name
    result = {"version": recipe["version"], "build_sha256": digest(recipe_path.parent / recipe["build"]),
              "variant_settings": recipe.get("variant_settings", {}), "conditions": conditions,
              "checks": checks, "metrics": metrics, "frames": copies}
    (destination / "result.json").write_text(json.dumps(result, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recipe", required=True, type=Path)
    parser.add_argument("--cadperf-output", required=True, type=Path)
    args = parser.parse_args()
    normalize(args.recipe.resolve(), args.cadperf_output.resolve())
